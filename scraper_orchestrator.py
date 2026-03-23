"""
scraper_orchestrator.py — Punto de entrada del sistema de Competitive Intelligence
Uso: python scraper_orchestrator.py [--platforms rappi ubereats didi] [--addresses all]
                                     [--headful] [--dry-run]

Decisión de diseño:
  - Ejecución secuencial por defecto (no paralela) para respetar rate limits
    y evitar bans por múltiples requests simultáneos desde el mismo IP.
  - Con flag --concurrent se puede habilitar ejecución paralela por plataforma
    (una instancia de browser por plataforma al mismo tiempo).
  - El output CSV es incremental: cada fila se escribe en tiempo real.
"""

import argparse
import asyncio
import logging
import sys
import uuid
from datetime import datetime
from pathlib import Path

from config import ADDRESSES, PLATFORMS, OUTPUT_CONFIG, SCRAPING_CONFIG
from models import OutputWriter
from scrapers.rappi_scraper import RappiScraper
from scrapers.ubereats_scraper import UberEatsScraper
from scrapers.didi_scraper import DiDiScraper

# ─────────────────────────────────────────────────────────────────────────────
# Setup de logging
# Decisión: loguru-style manual (sin depender de loguru para reducir deps)
# Log a archivo Y consola simultáneamente
# ─────────────────────────────────────────────────────────────────────────────

def setup_logging(log_path: str, verbose: bool = False):
    Path(log_path).parent.mkdir(parents=True, exist_ok=True)
    
    level = logging.DEBUG if verbose else logging.INFO
    
    formatter = logging.Formatter(
        "%(asctime)s | %(levelname)-8s | %(name)-20s | %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S"
    )
    
    # Console handler
    import io
    console = logging.StreamHandler(io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace"))
    console.setLevel(level)
    console.setFormatter(formatter)
    
    # File handler
    file_handler = logging.FileHandler(log_path, encoding="utf-8")
    file_handler.setLevel(logging.DEBUG)  # Siempre verbose en archivo
    file_handler.setFormatter(formatter)
    
    root = logging.getLogger()
    root.setLevel(logging.DEBUG)
    root.addHandler(console)
    root.addHandler(file_handler)
    
    # Silenciar logs ruidosos de playwright
    logging.getLogger("playwright").setLevel(logging.WARNING)


logger = logging.getLogger(__name__)

SCRAPER_MAP = {
    "rappi": RappiScraper,
    "ubereats": UberEatsScraper,
    "didi": DiDiScraper,
}


async def run_scraper_for_platform(
    platform: str,
    addresses: list,
    run_id: str,
    writer: OutputWriter,
    dry_run: bool = False
):
    """Ejecuta el scraper de una plataforma para todas las direcciones."""
    
    if dry_run:
        logger.info(f"[DRY RUN] Plataforma: {platform} | {len(addresses)} direcciones")
        return
    
    scraper_class = SCRAPER_MAP[platform]
    
    async with scraper_class(run_id=run_id, writer=writer) as scraper:
        for i, address in enumerate(addresses, 1):
            logger.info(
                f"{'='*60}\n"
                f"  Plataforma: {platform.upper()}\n"
                f"  Dirección {i}/{len(addresses)}: {address.id} - {address.street}\n"
                f"{'='*60}"
            )
            
            try:
                results = await scraper.scrape_address(address)
                
                success = sum(1 for r in results if r.scrape_status == "success")
                partial = sum(1 for r in results if r.scrape_status == "partial")
                failed = sum(1 for r in results if r.scrape_status == "failed")
                
                logger.info(
                    f"  Resultados {address.id}: "
                    f"OK {success} exitosos | "
                    f"!! {partial} parciales | "
                    f"XX {failed} fallidos"
                )
                
                # Delay entre direcciones
                if i < len(addresses):
                    delay = SCRAPING_CONFIG["between_requests_seconds"]
                    logger.info(f"  Esperando {delay}s antes de siguiente dirección...")
                    await asyncio.sleep(delay)
                    
            except Exception as e:
                logger.error(f"  Error crítico en {address.id}: {e}", exc_info=True)


async def main(
    platforms: list,
    address_ids: list,
    run_id: str,
    dry_run: bool,
    concurrent: bool,
    headful: bool,
    browser: str,
    manual_login: bool,
):
    """Función principal del orquestador."""
    
    # Ajustar config según flags CLI
    if headful:
        SCRAPING_CONFIG["headless"] = False
        logger.info("Modo headful activado (browser visible)")

    SCRAPING_CONFIG["browser_engine"] = browser
    logger.info(f"Browser engine: {browser}")

    SCRAPING_CONFIG["manual_login_confirmation"] = manual_login
    if manual_login:
        logger.info("Modo login manual: se esperará Enter para continuar")
    
    # Filtrar direcciones según solicitud
    if address_ids == ["all"]:
        addresses = ADDRESSES
    else:
        addresses = [a for a in ADDRESSES if a.id in address_ids]
        if not addresses:
            logger.error(f"No se encontraron las direcciones: {address_ids}")
            sys.exit(1)
    
    logger.info(
        f"\n{'#'*60}\n"
        f"  Rappi Competitive Intelligence Scraper\n"
        f"  Run ID: {run_id}\n"
        f"  Inicio: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}\n"
        f"  Plataformas: {', '.join(platforms)}\n"
        f"  Direcciones: {len(addresses)}\n"
        f"  Modo: {'DRY RUN' if dry_run else 'LIVE'} | "
        f"{'Concurrent' if concurrent else 'Sequential'}\n"
        f"  Output: {OUTPUT_CONFIG['csv_path']}\n"
        f"{'#'*60}\n"
    )
    
    with OutputWriter(
        csv_path=OUTPUT_CONFIG["csv_path"],
        screenshots_dir=OUTPUT_CONFIG["screenshots_dir"]
    ) as writer:
        
        if concurrent and not dry_run:
            # Ejecutar todas las plataformas en paralelo
            # Decisión: usar asyncio.gather para paralelismo entre plataformas,
            # no dentro de cada plataforma (para respetar rate limits por sitio)
            logger.info("Ejecutando plataformas en paralelo...")
            tasks = [
                run_scraper_for_platform(p, addresses, run_id, writer, dry_run)
                for p in platforms
            ]
            await asyncio.gather(*tasks, return_exceptions=True)
        else:
            # Ejecución secuencial
            for platform in platforms:
                logger.info(f"\nIniciando scraper: {platform.upper()}")
                await run_scraper_for_platform(
                    platform, addresses, run_id, writer, dry_run
                )
                
                # Delay entre plataformas (excepto la última)
                if platform != platforms[-1] and not dry_run:
                    inter_delay = SCRAPING_CONFIG["between_requests_seconds"] * 2
                    logger.info(f"Esperando {inter_delay}s antes de siguiente plataforma...")
                    await asyncio.sleep(inter_delay)
    
    logger.info(
        f"\n{'#'*60}\n"
        f"  Scraping completado\n"
        f"  CSV: {OUTPUT_CONFIG['csv_path']}\n"
        f"  Screenshots: {OUTPUT_CONFIG['screenshots_dir']}\n"
        f"  Log: {OUTPUT_CONFIG['log_path']}\n"
        f"{'#'*60}\n"
    )


def parse_args():
    address_options = " ".join(a.id for a in ADDRESSES)
    parser = argparse.ArgumentParser(
        description="Rappi Competitive Intelligence Scraper",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Ejemplos:
  # Scrape completo (todas las plataformas y direcciones)
  python scraper_orchestrator.py

  # Solo Rappi y Uber Eats
  python scraper_orchestrator.py --platforms rappi ubereats

  # Solo CDMX Centro
  python scraper_orchestrator.py --addresses cdmx_centro

  # Dry run para verificar configuración
  python scraper_orchestrator.py --dry-run

  # Modo headful (ver el browser) para debug
  python scraper_orchestrator.py --headful --addresses cdmx_centro --platforms rappi
        """
    )
    
    parser.add_argument(
        "--platforms",
        nargs="+",
        choices=["rappi", "ubereats", "didi"],
        default=["rappi", "ubereats", "didi"],
        help="Plataformas a scrapear (default: todas)"
    )
    parser.add_argument(
        "--addresses",
        nargs="+",
        default=["all"],
        help="IDs de direcciones a usar (default: all). "
             f"Opciones: {address_options}"
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Mostrar configuración sin ejecutar scraping real"
    )
    parser.add_argument(
        "--headful",
        action="store_true",
        help="Mostrar browser durante el scraping (útil para debug)"
    )
    parser.add_argument(
        "--concurrent",
        action="store_true",
        help="Ejecutar plataformas en paralelo (más rápido, más riesgo de ban)"
    )
    parser.add_argument(
        "--verbose",
        action="store_true",
        help="Logging detallado en consola"
    )
    parser.add_argument(
        "--browser",
        choices=["chromium", "webkit", "firefox"],
        default="chromium",
        help="Motor de browser para Playwright (default: chromium)"
    )
    parser.add_argument(
        "--manual-login",
        action="store_true",
        help="En modo headful, permite logeo manual y continúa al presionar Enter"
    )
    parser.add_argument(
        "--run-id",
        default=None,
        help="ID de corrida personalizado (default: UUID generado automáticamente)"
    )
    
    return parser.parse_args()


if __name__ == "__main__":
    args = parse_args()
    
    run_id = args.run_id or str(uuid.uuid4())[:8]
    
    # Setup logging antes de cualquier otra cosa
    setup_logging(OUTPUT_CONFIG["log_path"], verbose=args.verbose)
    
    logger.info(f"Run ID: {run_id}")
    
    # Validar plataformas
    invalid = [p for p in args.platforms if p not in SCRAPER_MAP]
    if invalid:
        logger.error(f"Plataformas inválidas: {invalid}")
        sys.exit(1)
    
    # Ejecutar
    asyncio.run(main(
        platforms=args.platforms,
        address_ids=args.addresses,
        run_id=run_id,
        dry_run=args.dry_run,
        concurrent=args.concurrent,
        headful=args.headful,
        browser=args.browser,
        manual_login=args.manual_login,
    ))