"""
utils/anti_detection.py — Utilidades de stealth para scraping ético
Decisión de diseño: concentrar toda la lógica anti-detección aquí para:
  1. No duplicar código en cada scraper
  2. Facilitar ajustes cuando una plataforma cambia sus heurísticas
  3. Mantener un registro centralizado de qué técnicas se usan

ÉTICA: Usamos técnicas para parecer un browser normal (no bot).
No usamos credential stuffing, no abusamos endpoints, respetamos rate limits.
"""

import asyncio
import random
import logging
from typing import Optional
from playwright.async_api import Page, BrowserContext, Browser, async_playwright

logger = logging.getLogger(__name__)

# ─────────────────────────────────────────────────────────────────────────────
# Pool de User-Agents reales (Chrome en Windows/Mac — los más comunes)
# Decisión: no usar UAs de bots ni versiones muy antiguas
# ─────────────────────────────────────────────────────────────────────────────
USER_AGENTS = [
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/119.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/119.0.0.0 Safari/537.36",
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
]

# Headers adicionales que tiene un browser real
REALISTIC_HEADERS = {
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8",
    "Accept-Language": "es-MX,es;q=0.9,en;q=0.8",
    "Accept-Encoding": "gzip, deflate, br",
    "DNT": "1",
    "Upgrade-Insecure-Requests": "1",
    "Sec-Fetch-Dest": "document",
    "Sec-Fetch-Mode": "navigate",
    "Sec-Fetch-Site": "none",
    "Sec-Fetch-User": "?1",
}


async def random_delay(min_s: float = 2.0, max_s: float = 5.0):
    """Delay aleatorio para simular comportamiento humano."""
    delay = random.uniform(min_s, max_s)
    logger.debug(f"Delay: {delay:.2f}s")
    await asyncio.sleep(delay)


async def human_scroll(page: Page, steps: int = 3):
    """Scroll incremental para activar lazy loading y parecer humano."""
    for _ in range(steps):
        scroll_amount = random.randint(200, 500)
        try:
            await page.mouse.wheel(0, scroll_amount)
        except Exception:
            await page.evaluate("(delta) => window.scrollBy(0, delta)", scroll_amount)
        await asyncio.sleep(random.uniform(0.3, 0.8))


async def human_type(page: Page, selector: str, text: str, clear_first: bool = True):
    """Tipeo humano con delays variables entre caracteres."""
    element = await page.wait_for_selector(selector, timeout=10000)
    if clear_first:
        await element.triple_click()
        await asyncio.sleep(0.2)
    for char in text:
        await page.type(selector, char, delay=random.randint(50, 150))
    await asyncio.sleep(random.uniform(0.3, 0.7))


async def create_stealth_context(
    browser: Browser,
    user_agent: Optional[str] = None,
    geolocation: Optional[dict] = None,
    storage_state_path: Optional[str] = None,
    extra_context_options: Optional[dict] = None,
    viewport_width: int = 1366,
    viewport_height: int = 768,
) -> BrowserContext:
    """
    Crea un contexto de browser con configuración anti-detección.
    
    Decisión: usar contextos en lugar de páginas sueltas para aislar
    cookies/sesiones entre plataformas y evitar fingerprinting cruzado.
    """
    ua = user_agent or random.choice(USER_AGENTS)
    
    context_options = {
        "user_agent": ua,
        "viewport": {"width": viewport_width, "height": viewport_height},
        "extra_http_headers": REALISTIC_HEADERS,
        "locale": "es-MX",
        "timezone_id": "America/Mexico_City",
        "color_scheme": "light",
    }
    
    if geolocation:
        context_options["geolocation"] = geolocation
        context_options["permissions"] = ["geolocation"]

    if storage_state_path:
        context_options["storage_state"] = storage_state_path

    if extra_context_options:
        context_options.update(extra_context_options)
    
    context = await browser.new_context(**context_options)
    
    # Inyectar script para ocultar webdriver flag (detección básica de bots)
    await context.add_init_script("""
        Object.defineProperty(navigator, 'webdriver', {
            get: () => undefined
        });
        Object.defineProperty(navigator, 'plugins', {
            get: () => [1, 2, 3, 4, 5]
        });
        Object.defineProperty(navigator, 'languages', {
            get: () => ['es-MX', 'es', 'en-US', 'en']
        });
        window.chrome = { runtime: {} };
    """)
    
    return context


async def safe_screenshot(page: Page, path: str, full_page: bool = False) -> bool:
    """
    Captura screenshot con manejo de errores.
    Returns True si fue exitoso.
    """
    try:
        await page.screenshot(path=path, full_page=full_page)
        logger.info(f"Screenshot guardado: {path}")
        return True
    except Exception as e:
        logger.warning(f"No se pudo capturar screenshot {path}: {e}")
        return False


async def wait_for_price(page: Page, price_selectors: list, timeout_ms: int = 15000) -> Optional[str]:
    """
    Espera a que aparezca un elemento de precio usando múltiples selectores.
    Decisión: intentar múltiples selectores porque los apps cambian su DOM
    con frecuencia y un solo selector frágil rompe todo el scraper.
    """
    for selector in price_selectors:
        try:
            element = await page.wait_for_selector(selector, timeout=timeout_ms)
            if element:
                text = await element.inner_text()
                if text and "$" in text or any(c.isdigit() for c in text):
                    return text
        except Exception:
            continue
    return None


def parse_price_mxn(raw_text: str) -> Optional[float]:
    """
    Parsea un string de precio a float en MXN.
    Maneja formatos: '$123.00', '$1,234.00', '123', 'MX$45.50'
    """
    if not raw_text:
        return None
    
    import re
    # Eliminar símbolos de moneda, espacios y texto
    cleaned = re.sub(r'[^\d.,]', '', raw_text.strip())
    # Manejar separador de miles con coma: "1,234.50"
    if ',' in cleaned and '.' in cleaned:
        cleaned = cleaned.replace(',', '')
    elif ',' in cleaned and '.' not in cleaned:
        # Podría ser separador decimal en formato europeo
        cleaned = cleaned.replace(',', '.')
    
    try:
        return float(cleaned)
    except (ValueError, TypeError):
        logger.warning(f"No se pudo parsear precio: '{raw_text}' -> '{cleaned}'")
        return None


def parse_delivery_time(raw_text: str) -> tuple[Optional[int], Optional[int]]:
    """
    Parsea tiempo de entrega a (min_minutos, max_minutos).
    Maneja formatos: '25-35 min', '30 min', '~40 min', '20 a 30 min'
    """
    if not raw_text:
        return None, None
    
    import re
    
    # Formato rango: "25-35 min" o "20 a 30 min"
    range_match = re.search(r'(\d+)\s*[-–a]\s*(\d+)', raw_text)
    if range_match:
        return int(range_match.group(1)), int(range_match.group(2))
    
    # Formato simple: "30 min" o "~40 min"
    single_match = re.search(r'(\d+)', raw_text)
    if single_match:
        val = int(single_match.group(1))
        return val, val
    
    return None, None
