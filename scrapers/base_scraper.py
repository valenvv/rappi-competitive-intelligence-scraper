"""
scrapers/base_scraper.py — Clase base para todos los scrapers
Decisión: herencia sobre composición aquí porque los scrapers comparten
exactamente el mismo lifecycle (init browser → navegar → parsear → screenshot → cleanup)
y solo difieren en la lógica de navegación/parseo de cada plataforma.
"""

import asyncio
import logging
import uuid
import re
from abc import ABC, abstractmethod
from datetime import datetime
from typing import List, Optional

from playwright.async_api import async_playwright, Browser, BrowserContext, Page

from config import Address, SCRAPING_CONFIG, CANONICAL_PRODUCTS
from models import ScrapedProduct, OutputWriter
from utils.anti_detection import (
    create_stealth_context, random_delay, safe_screenshot,
    parse_price_mxn, parse_delivery_time
)

logger = logging.getLogger(__name__)


class BaseScraper(ABC):
    """
    Clase base para scrapers. Define el ciclo de vida y obliga a implementar
    la lógica específica de cada plataforma vía métodos abstractos.
    """

    platform_name: str = ""  # Cada subclase define su nombre

    def __init__(self, run_id: str, writer: OutputWriter):
        self.run_id = run_id
        self.writer = writer
        self.browser: Optional[Browser] = None
        self.playwright = None

    async def __aenter__(self):
        self.playwright = await async_playwright().start()
        engine = SCRAPING_CONFIG.get("browser_engine", "chromium").lower()
        browser_launcher = getattr(self.playwright, engine, self.playwright.chromium)

        launch_options = {
            "headless": SCRAPING_CONFIG["headless"],
        }
        if engine == "chromium":
            launch_options["args"] = [
                "--no-sandbox",
                "--disable-blink-features=AutomationControlled",
                "--disable-dev-shm-usage",
                "--disable-extensions",
            ]

        self.browser = await browser_launcher.launch(**launch_options)
        logger.info(f"[{self.platform_name}] Browser iniciado")
        return self

    async def __aexit__(self, *args):
        if self.browser:
            try:
                await self.browser.close()
            except Exception as e:
                logger.warning(f"[{self.platform_name}] Error cerrando browser: {e}")
        if self.playwright:
            try:
                await self.playwright.stop()
            except Exception as e:
                logger.warning(f"[{self.platform_name}] Error cerrando playwright: {e}")
        logger.info(f"[{self.platform_name}] Browser cerrado")

    async def scrape_address(self, address: Address) -> List[ScrapedProduct]:
        """
        Scrape todos los productos para una dirección.
        Retorna lista de ScrapedProduct (uno por producto canónico).
        """
        results = []
        storage_state_path = self._get_storage_state_path(address)
        extra_context_options = self._get_context_overrides(address)
        context = await create_stealth_context(
            self.browser,
            geolocation={"latitude": address.lat, "longitude": address.lng},
            storage_state_path=storage_state_path,
            extra_context_options=extra_context_options,
            viewport_width=SCRAPING_CONFIG["viewport_width"],
            viewport_height=SCRAPING_CONFIG["viewport_height"],
        )
        
        try:
            for product_id, product_config in CANONICAL_PRODUCTS.items():
                result = await self._scrape_with_retry(
                    context, address, product_id, product_config
                )
                results.append(result)
                self.writer.write(result)
                
                # Delay entre productos para no saturar
                await random_delay(
                    SCRAPING_CONFIG["min_delay_seconds"],
                    SCRAPING_CONFIG["max_delay_seconds"]
                )
        finally:
            try:
                await context.close()
            except Exception as e:
                logger.warning(f"[{self.platform_name}] Error cerrando contexto: {e}")
        
        return results

    async def _scrape_with_retry(
        self,
        context: BrowserContext,
        address: Address,
        product_id: str,
        product_config: dict
    ) -> ScrapedProduct:
        """Wrapper de retry con backoff exponencial."""
        
        base = ScrapedProduct(
            scrape_timestamp=datetime.now().isoformat(),
            run_id=self.run_id,
            address_id=address.id,
            city=address.city,
            zone_type=address.zone_type,
            platform=self.platform_name,
            canonical_product_id=product_id,
            canonical_product_name=product_config["display_name"],
            category=product_config["category"],
        )

        last_error = ""
        for attempt in range(1, SCRAPING_CONFIG["retry_attempts"] + 1):
            try:
                logger.info(
                    f"[{self.platform_name}] {address.id} / {product_id} "
                    f"(intento {attempt}/{SCRAPING_CONFIG['retry_attempts']})"
                )
                result = await self._scrape_product(
                    context, address, product_id, product_config, base
                )
                self._enforce_minimum_metrics(result, minimum_metrics=4)
                if not result.scrape_status:
                    result.scrape_status = "success"
                elif result.scrape_status not in {"partial", "failed"}:
                    result.scrape_status = "success"
                return result

            except (Exception, asyncio.CancelledError) as e:
                last_error = str(e)
                logger.warning(
                    f"[{self.platform_name}] Error en intento {attempt}: {e}"
                )
                if attempt < SCRAPING_CONFIG["retry_attempts"]:
                    wait = SCRAPING_CONFIG["retry_delay_seconds"] * attempt
                    logger.info(f"Reintentando en {wait}s...")
                    await asyncio.sleep(wait)

        # Todos los intentos fallaron
        base.scrape_status = "failed"
        base.error_notes = last_error[:500]
        logger.error(
            f"[{self.platform_name}] FALLÓ {address.id}/{product_id}: {last_error}"
        )
        return base

    def _get_storage_state_path(self, address: Address) -> Optional[str]:
        """Permite que una subclase cargue sesión persistida por plataforma/dirección."""
        return None

    def _get_context_overrides(self, address: Address) -> dict:
        """Permite a subclases ajustar el contexto (ej. emulación móvil)."""
        return {}

    def _should_scrape_product(self, product_id: str, product_config: dict) -> bool:
        """Permite a subclases filtrar productos por plataforma."""
        return True

    def _enforce_minimum_metrics(self, result: ScrapedProduct, minimum_metrics: int = 4):
        """Marca resultado como parcial si no alcanza el mínimo de métricas requeridas."""
        metrics_count = 0

        if result.product_price is not None:
            metrics_count += 1
        if result.delivery_fee is not None:
            metrics_count += 1
        if result.service_fee is not None:
            metrics_count += 1
        if result.delivery_time_display or result.delivery_time_min is not None or result.delivery_time_max is not None:
            metrics_count += 1
        if result.store_available is not None:
            metrics_count += 1
        if result.total_price is not None:
            metrics_count += 1
        metrics_count += 1

        if metrics_count < minimum_metrics and result.scrape_status != "failed":
            result.scrape_status = "partial"
            note = f"Métricas capturadas: {metrics_count}/{minimum_metrics}."
            result.error_notes = f"{result.error_notes} | {note}".strip(" |")

    def _extract_fee_from_text(self, text: str, keywords: list[str]) -> Optional[float]:
        lines = [line.strip() for line in text.splitlines() if line.strip()]
        for line in lines:
            low = line.lower()
            if not any(keyword in low for keyword in keywords):
                continue

            if re.search(r"gratis|sin\s*costo|sin\s*cargo|incluido", low):
                return 0.0

            match = re.search(r"\$\s*([\d,]+\.?\d*)", line)
            if match:
                value = parse_price_mxn(match.group(1))
                if value is not None and 0 <= value < 500:
                    return value
        return None

    def _extract_total_from_text(self, text: str) -> Optional[float]:
        patterns = [
            r"total\s*(?:a\s*pagar|pedido)?\s*[:\-]?\s*\$\s*([\d,]+\.?\d*)",
            r"\$\s*([\d,]+\.?\d*)\s*(?:mxn)?\s*total",
        ]
        for pattern in patterns:
            match = re.search(pattern, text, re.IGNORECASE)
            if not match:
                continue
            value = parse_price_mxn(match.group(1))
            if value is not None and 0 <= value < 5000:
                return value
        return None

    def _backfill_fees_and_total_from_text(self, result: ScrapedProduct, text: str):
        if not text:
            return

        if result.delivery_fee is None:
            result.delivery_fee = self._extract_fee_from_text(text, [
                "envío", "envio", "delivery", "costo de envío", "cargo de envío", "shipping"
            ])

        if result.service_fee is None:
            result.service_fee = self._extract_fee_from_text(text, [
                "servicio", "service fee", "tarifa de servicio", "cargo por servicio", "cuota de servicio"
            ])

        if result.total_price is None:
            total_hint = self._extract_total_from_text(text)
            if total_hint is not None:
                result.total_price = total_hint

        if result.product_price is not None and result.total_price is not None:
            discount = result.discount_amount or 0.0
            if result.service_fee is None and result.delivery_fee is not None:
                inferred_service = result.total_price - result.product_price - result.delivery_fee + discount
                if 0 <= inferred_service < 500:
                    result.service_fee = round(inferred_service, 2)
            elif result.delivery_fee is None and result.service_fee is not None:
                inferred_delivery = result.total_price - result.product_price - result.service_fee + discount
                if 0 <= inferred_delivery < 500:
                    result.delivery_fee = round(inferred_delivery, 2)

        if result.total_price is None and result.product_price is not None:
            if result.delivery_fee is not None or result.service_fee is not None or result.discount_amount is not None:
                result.total_price = (
                    result.product_price
                    + (result.delivery_fee or 0)
                    + (result.service_fee or 0)
                    - (result.discount_amount or 0)
                )

    @abstractmethod
    async def _scrape_product(
        self,
        context: BrowserContext,
        address: Address,
        product_id: str,
        product_config: dict,
        base_result: ScrapedProduct
    ) -> ScrapedProduct:
        """
        Implementar en cada subclase.
        Debe rellenar todos los campos de base_result y retornarlo.
        Si no puede obtener un campo, dejarlo en None (no lanzar excepción).
        """
        ...

    def _build_screenshot_path(self, address_id: str, product_id: str, suffix: str = "") -> str:
        return self.writer.screenshot_path(
            self.platform_name, address_id, product_id, suffix
        )
