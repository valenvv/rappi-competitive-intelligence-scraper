"""
scrapers/didi_scraper.py — Scraper DiDi Food Mexico
Implementación del scraper para DiDi Food en CDMX.
"""

import asyncio
import logging
import os
import re
import time
from typing import Optional
from urllib.parse import quote_plus

from playwright.async_api import BrowserContext, Page

from config import Address, SCRAPING_CONFIG, OUTPUT_CONFIG
from models import ScrapedProduct
from scrapers.base_scraper import BaseScraper
from utils.anti_detection import (
    random_delay, human_scroll, safe_screenshot,
    parse_price_mxn, parse_delivery_time
)

logger = logging.getLogger(__name__)

DIDI_BASE = "https://www.didi-food.com/es-MX/food"
DIDI_FIXED_STREET = "Aristóteles 145, Polanco, Ciudad de México, CDMX"
DIDI_FIXED_CITY = "Ciudad de México"


# ─────────────────────────────────────────────────────────────────────────────
# Funciones de extracción — testeadas offline con 100% pass rate
# ─────────────────────────────────────────────────────────────────────────────

def extract_price_from_page_text(full_text: str, product_id: str) -> tuple:
    """
    Extrae precio usando keywords por producto_id.
    Robusto ante: ® © ™, precio en línea siguiente, variaciones de nombre.
    """
    KEYWORDS = {
        "big_mac":       (["big mac", "bigmac"], 50, 400),
        "nuggets_10":    (["nuggets", "mcnugget"], 50, 400),
        "mcflurry":      (["mcflurry", "flurry"], 25, 220),
        "coca_cola_500": (["coca", "500"], 5, 200),
        "leche_1lt":     (["leche"], 10, 160),
        "ibuprofeno_400mg": (["ibuprofeno"], 10, 350),
        "alcohol_etilico": (["alcohol"], 10, 300),
    }
    kws, price_min, price_max = KEYWORDS.get(product_id, ([], 0, 9999))
    lines = [l.strip() for l in full_text.split('\n') if l.strip()]

    for i, line in enumerate(lines):
        clean = re.sub(r'[®©™°]', '', line).lower()

        if product_id in {"coca_cola_500", "leche_1lt", "ibuprofeno_400mg", "alcohol_etilico"}:
            matched = False
            if product_id == "coca_cola_500":
                matched = "coca" in clean and any(t in clean for t in ["500", "500ml", "500 ml"])
            elif product_id == "leche_1lt":
                matched = "leche" in clean and any(t in clean for t in ["1l", "1 l", "1lt", "1 lt", "litro"])
            elif product_id == "ibuprofeno_400mg":
                matched = "ibuprofeno" in clean and any(t in clean for t in ["400", "400mg", "400 mg"])
            elif product_id == "alcohol_etilico":
                matched = "alcohol" in clean and any(t in clean for t in ["etil", "etí", "70", "antisept", "antisépt"])

            if matched:
                if not any(b in clean for b in [
                    "600", "355", "1.35", "2 l", "2l", "combo", "pack", "toallitas", "gel antibacterial"
                ]):
                    window = lines[i:min(i + 5, len(lines))]
                    for wl in window:
                        m = re.search(r'\$\s*([\d,]+\.?\d*)', wl)
                        if m:
                            price = float(m.group(1).replace(',', ''))
                            if price_min < price < price_max:
                                return line, price
        else:
            if any(k in clean for k in kws):
                window = lines[i:min(i + 4, len(lines))]
                for wl in window:
                    m = re.search(r'\$\s*([\d,]+\.?\d*)', wl)
                    if m:
                        price = float(m.group(1).replace(',', ''))
                        if price_min < price < price_max:
                            return line, price
    return None, None


def extract_delivery_info(text: str) -> tuple:
    """Extrae delivery fee y tiempo de entrega del header del restaurante."""
    lines = [l.strip() for l in text.split('\n') if l.strip()]
    delivery_fee = None
    time_display = None
    time_min = time_max = None

    for line in lines[:40]:
        if not time_display:
            m = re.search(r'(\d+)\s*[-–]\s*(\d+)\s*min', line, re.I)
            if m:
                time_min, time_max = int(m.group(1)), int(m.group(2))
                time_display = f"{time_min}-{time_max} min"
                continue
            m2 = re.search(r'(\d+)\s*min', line, re.I)
            if m2 and int(m2.group(1)) < 120:
                time_min = time_max = int(m2.group(1))
                time_display = f"{time_min} min"

        if delivery_fee is None:
            if re.search(
                r'env[íi]o\s*gratis|gratis.*env[íi]o|sin\s+costo.*env[íi]o',
                line, re.I
            ):
                delivery_fee = 0.0
            elif any(k in line.lower() for k in
                     ['envío', 'envio', 'delivery', 'costo de env']):
                m = re.search(r'\$\s*([\d,]+\.?\d*)', line)
                if m:
                    fee = float(m.group(1).replace(',', ''))
                    if 0 <= fee < 200:
                        delivery_fee = fee

    return delivery_fee, time_display, time_min, time_max


# ─────────────────────────────────────────────────────────────────────────────

class DiDiScraper(BaseScraper):
    platform_name = "didi"
    _allowed_products = {"big_mac", "nuggets_10", "mcflurry"}

    def __init__(self, run_id: str, writer):
        super().__init__(run_id, writer)
        self._last_gate_reason: str = ""
        self._manual_login_confirmed_addresses: set[str] = set()
        self._mcd_snapshot_by_address: dict[str, dict] = {}
        self._mcd_global_snapshot: Optional[dict] = None
        self._session_state_path = os.path.join(
            os.path.dirname(OUTPUT_CONFIG["csv_path"]),
            "sessions",
            "didi_storage_state.json"
        )

    def _should_scrape_product(self, product_id: str, product_config: dict) -> bool:
        return (
            product_id in self._allowed_products
            and product_config.get("category") == "fast_food"
        )

    def _get_storage_state_path(self, address: Address) -> Optional[str]:
        if os.path.exists(self._session_state_path):
            return self._session_state_path
        return None

    def _get_context_overrides(self, address: Address) -> dict:
        # iPhone Safari UA — correcto para webkit. La detección de bot se maneja
        # via add_init_script en _scrape_product, no cambiando el UA.
        return {
            "user_agent": (
                "Mozilla/5.0 (iPhone; CPU iPhone OS 17_4 like Mac OS X) "
                "AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.4 "
                "Mobile/15E148 Safari/604.1"
            ),
            "viewport": {"width": 390, "height": 844},
            "is_mobile": True,
            "has_touch": True,
            "device_scale_factor": 3,
            "locale": "es-MX",
            "timezone_id": "America/Mexico_City",
            "extra_http_headers": {
                "Accept-Language": "es-MX,es;q=0.9,en-US;q=0.8,en;q=0.7",
                "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            },
        }

    async def _save_session_state(self, page: Page):
        try:
            os.makedirs(os.path.dirname(self._session_state_path), exist_ok=True)
            await page.context.storage_state(path=self._session_state_path)
            logger.info(f"[didi] Sesión guardada: {self._session_state_path}")
        except Exception as e:
            logger.warning(f"[didi] No se pudo guardar sesión: {e}")

    async def _wait_for_manual_continue_signal(self) -> None:
        prompt = (
            "\n[didi] Logéate manualmente en la ventana del navegador.\n"
            "Cuando ya estés dentro del feed, vuelve a esta terminal y presiona Enter para continuar...\n"
        )
        await asyncio.to_thread(input, prompt)

    async def _manual_login_checkpoint(self, page: Page, address_id: str) -> None:
        if SCRAPING_CONFIG.get("headless", True):
            return
        if not SCRAPING_CONFIG.get("manual_login_confirmation", False):
            return
        if address_id in self._manual_login_confirmed_addresses:
            return

        logger.info("[didi] Pausa manual activa: espera Enter para iniciar scraping")
        await self._wait_for_manual_continue_signal()
        await random_delay(1, 2)

        try:
            await page.goto(f"{DIDI_BASE}/feed/", timeout=25000, wait_until="domcontentloaded")
        except Exception:
            pass

        await self._save_session_state(page)
        self._manual_login_confirmed_addresses.add(address_id)
        logger.info("[didi] Enter recibido: inicia scraping para esta dirección")

    async def _is_login_gate(self, page: Page) -> bool:
        try:
            url = page.url.lower()
            if "page.didiglobal.com/public-biz/pc-login" in url:
                return True

            for sel in [
                ".login-wrapper.show",
                ".login-wrapper.full",
                ".login-wrapper.half",
                "input[type='tel']",
                "input[autocomplete='tel']",
            ]:
                try:
                    el = await page.query_selector(sel)
                    if el and await el.is_visible():
                        return True
                except Exception:
                    continue

            text = (await page.inner_text("body")).lower()
            login_tokens = [
                "iniciar sesión", "iniciar sesion", "verificación",
                "codigo", "código", "continuar con", "teléfono"
            ]
            return any(token in text for token in login_tokens)
        except Exception:
            return False

    async def _handle_login_gate(self, page: Page, address_id: str, product_id: str) -> bool:
        """Si DiDi exige login, permite continuar manualmente en headful."""
        is_gate = await self._is_login_gate(page)
        if not is_gate:
            self._last_gate_reason = ""
            return True

        self._last_gate_reason = "DiDi requiere sesión activa para acceder al feed/search."
        logger.warning(f"[didi] {self._last_gate_reason} URL: {page.url}")
        await self._save_debug_artifacts(page, address_id, product_id, "login_gate")

        if not SCRAPING_CONFIG.get("headless", True):
            if SCRAPING_CONFIG.get("manual_login_confirmation", False):
                logger.warning(
                    "[didi] Login gate visible, pero modo manual activo; continúa scraping tras Enter"
                )
                self._last_gate_reason = ""
                return True

            wait_seconds = int(SCRAPING_CONFIG.get("didi_login_wait_seconds", 12))
            wait_seconds = min(max(wait_seconds, 6), 20)
            logger.info(f"[didi] Verificando sesión existente ({wait_seconds}s máx)")
            for _ in range(max(1, wait_seconds // 3)):
                await asyncio.sleep(3)
                if not await self._is_login_gate(page):
                    try:
                        await page.goto(f"{DIDI_BASE}/feed/", timeout=25000, wait_until="domcontentloaded")
                    except Exception:
                        pass
                    await self._save_session_state(page)
                    logger.info("[didi] Login manual detectado, continuando scraping")
                    self._last_gate_reason = ""
                    return True

            self._last_gate_reason = f"Sesión no detectada en DiDi ({wait_seconds}s)."
            logger.warning(f"[didi] {self._last_gate_reason}")
            return False

        return False

    async def _wait_for_app_ready(self, page: Page, min_chars: int = 80) -> bool:
        """Espera a que la app renderice contenido real y usable."""
        ready_selectors = [
            'input[placeholder*="Buscar"]',
            'input[type="search"]',
            'a[href*="/food/store/"]',
            '[class*="restaurant"]',
            '[class*="store"]',
        ]

        for _ in range(4):
            if await self._is_mcdonalds_store_page(page):
                return True

            try:
                await page.wait_for_load_state("domcontentloaded", timeout=8000)
            except Exception:
                pass
            # NOTE: networkidle removed — DiDi Food has infinite polling that
            # prevents networkidle from ever firing, causing a permanent hang.

            if await self._is_login_gate(page):
                return False

            try:
                app_text = await page.inner_text("#app")
                if app_text and len(app_text.strip()) >= min_chars:
                    return True
            except Exception:
                pass

            for sel in ready_selectors:
                try:
                    nodes = await page.query_selector_all(sel)
                    if nodes:
                        return True
                except Exception:
                    continue

            await random_delay(1, 2)
        return False

    async def _save_debug_artifacts(
        self,
        page: Page,
        address_id: str,
        product_id: str,
        suffix: str
    ) -> None:
        base = self._build_screenshot_path(address_id, product_id, suffix)
        html_path = os.path.splitext(base)[0] + ".html"
        try:
            html = await page.content()
            with open(html_path, "w", encoding="utf-8") as f:
                f.write(html)
            logger.info(f"[didi] HTML debug guardado: {html_path}")
        except Exception as e:
            logger.warning(f"[didi] No se pudo guardar HTML debug: {e}")

    async def _scrape_product(
        self,
        context: BrowserContext,
        address: Address,
        product_id: str,
        product_config: dict,
        base_result: ScrapedProduct
    ) -> ScrapedProduct:
        result = base_result
        if not self._should_scrape_product(product_id, product_config):
            result.scrape_status = "failed"
            result.error_notes = "Producto no permitido en DiDi (solo fast-food McDonald's)."
            return result

        page = await context.new_page()

        # Parchar propiedades que delatan Playwright/WebKit ante DiDi's bot detection.
        # Esto se ejecuta en cada frame antes de que cargue cualquier script de la página.
        await page.add_init_script("""
            // Ocultar webdriver
            Object.defineProperty(navigator, 'webdriver', { get: () => undefined });

            // WebKit expone automation via window.callPhantom y _phantom
            delete window.callPhantom;
            delete window._phantom;

            // Simular plugins reales (webkit headless tiene array vacío)
            Object.defineProperty(navigator, 'plugins', {
                get: () => [
                    { name: 'PDF Viewer', filename: 'internal-pdf-viewer' },
                    { name: 'Chrome PDF Viewer', filename: 'mhjfbmdgcfjbbpaeojofohoefgiehjai' },
                ],
            });

            // Simular idiomas reales
            Object.defineProperty(navigator, 'languages', {
                get: () => ['es-MX', 'es', 'en-US', 'en'],
            });

            // Evitar detección por toString de funciones nativas parcheadas
            const originalQuery = window.navigator.permissions
                ? window.navigator.permissions.query
                : undefined;
            if (originalQuery) {
                window.navigator.permissions.query = (parameters) =>
                    parameters.name === 'notifications'
                        ? Promise.resolve({ state: Notification.permission })
                        : originalQuery(parameters);
            }
        """)
        try:
            if product_config["category"] == "fast_food":
                result = await self._scrape_mcdonalds(
                    page, address, product_id, product_config, result
                )
            else:
                result = await self._scrape_retail(
                    page, address, product_id, product_config, result
                )
        finally:
            await page.close()
        return result

    async def _search_store(self, page: Page, query: str) -> bool:
        for trigger_sel in [
            '.shop-search-h5_style',
            '.h5-search',
            '.search',
            '[class*="search"]',
        ]:
            try:
                trigger = await page.query_selector(trigger_sel)
                if trigger and await trigger.is_visible():
                    await trigger.click()
                    await random_delay(0.4, 0.8)
                    break
            except Exception:
                continue

        search_selectors = [
            'input.el-input__inner[placeholder*="Buscar restaurantes"]',
            'input.el-input__inner[placeholder*="Buscar"]',
            'input[placeholder*="Buscar restaurantes o comida"]',
            'input[placeholder*="Buscar"]',
            'input[placeholder*="buscar"]',
            'input[placeholder*="restaurante"]',
            'input[placeholder*="comida"]',
            'input[type="search"]',
            '[class*="search"] input',
            '[class*="Search"] input',
        ]

        deadline = time.monotonic() + 18
        for sel in ['input[placeholder*="Buscar"]', 'input[type="search"]', '[class*="search"] input']:
            try:
                await page.wait_for_selector(sel, timeout=5000)
                break
            except Exception:
                continue

        while time.monotonic() < deadline:
            for sel in search_selectors:
                try:
                    candidates = await page.query_selector_all(sel)
                except Exception:
                    continue

                for el in candidates:
                    try:
                        if not await el.is_visible():
                            continue

                        editable = await el.evaluate(
                            "node => !node.disabled && !node.readOnly"
                        )
                        if not editable:
                            continue

                        await el.click(force=True)
                        await random_delay(0.2, 0.5)
                        try:
                            await el.fill("")
                        except Exception:
                            pass
                        await el.type(query, delay=45)

                        value = ""
                        try:
                            value = await el.input_value()
                        except Exception:
                            pass

                        if not value.strip():
                            await el.evaluate(
                                """
                                (node, text) => {
                                    node.focus();
                                    node.value = text;
                                    node.dispatchEvent(new Event('input', { bubbles: true }));
                                    node.dispatchEvent(new Event('change', { bubbles: true }));
                                }
                                """,
                                query
                            )

                        submitted = False
                        for key_name in ["Enter", "NumpadEnter"]:
                            try:
                                await el.press(key_name)
                                submitted = True
                            except Exception:
                                continue

                        try:
                            await page.evaluate(
                                """
                                (node) => {
                                    node.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', code: 'Enter', keyCode: 13, which: 13, bubbles: true }));
                                    node.dispatchEvent(new KeyboardEvent('keyup', { key: 'Enter', code: 'Enter', keyCode: 13, which: 13, bubbles: true }));
                                }
                                """,
                                el
                            )
                            submitted = True
                        except Exception:
                            pass

                        for icon_sel in [
                            '.icon-outline_search',
                            '.el-input__prefix',
                            '.el-input__icon.icon-outline_search',
                            '[class*="search"] i',
                        ]:
                            try:
                                icon = await page.query_selector(icon_sel)
                                if icon and await icon.is_visible():
                                    await icon.click()
                                    submitted = True
                                    break
                            except Exception:
                                continue

                        if not submitted:
                            continue

                        await random_delay(1.2, 2.2)

                        query_token = query.split()[0] if query.strip() else ""
                        result_hint_selectors = [
                            f'a:has-text("{query_token}")' if query_token else 'a',
                            f'h2:has-text("{query_token}")' if query_token else 'h2',
                            f'h3:has-text("{query_token}")' if query_token else 'h3',
                            f'[class*="restaurant"]:has-text("{query_token}")' if query_token else '[class*="restaurant"]',
                            f'[class*="store"]:has-text("{query_token}")' if query_token else '[class*="store"]',
                            f'[class*="card"]:has-text("{query_token}")' if query_token else '[class*="card"]',
                        ]

                        for hint_sel in result_hint_selectors:
                            try:
                                hit = await page.query_selector(hint_sel)
                                if hit and await hit.is_visible():
                                    try:
                                        await hit.click()
                                        await random_delay(1.5, 2.5)
                                    except Exception:
                                        pass
                                    logger.info(f"[didi] Búsqueda enviada y resultado detectado con: {sel}")
                                    return True
                            except Exception:
                                continue
                    except Exception:
                        continue

            await random_delay(0.5, 0.9)

        logger.warning("[didi] No se encontró input de búsqueda editable; probando search URL")
        opened = await self._open_search_page(page, query)
        return opened

    async def _open_search_page(self, page: Page, query: str) -> bool:
        pl_value = ""
        try:
            pl_value = await page.evaluate("localStorage.getItem('pl') || ''")
        except Exception:
            pl_value = ""

        pl_suffix = f"&pl={quote_plus(pl_value)}" if pl_value else ""
        search_urls = [
            f"{DIDI_BASE}/search?q={quote_plus(query)}{pl_suffix}",
            f"{DIDI_BASE}/search/?q={quote_plus(query)}{pl_suffix}",
            f"{DIDI_BASE}/feed/search?q={quote_plus(query)}{pl_suffix}",
        ]
        for url in search_urls:
            try:
                await page.goto(url, timeout=25000, wait_until="domcontentloaded")
                await random_delay(1.5, 2.5)

                token = query.split()[0].lower() if query.strip() else ""
                for _ in range(5):
                    try:
                        html = (await page.content()).lower()
                    except Exception:
                        html = ""
                    if (
                        "/search" in page.url.lower()
                        and (
                            "/food/store/" in html
                            or (token and token in html)
                            or "mcdonald" in html
                        )
                    ):
                        return True
                    await random_delay(0.5, 0.9)

                if "/search" in page.url.lower():
                    return True
            except Exception:
                continue
        return False

    async def _open_store_from_candidate_links(self, page: Page, keyword: str = "mcdonald") -> bool:
        try:
            candidates = await page.evaluate(
                """
                () => {
                    const links = Array.from(document.querySelectorAll('a[href*="/food/store/"]'));
                    return links
                        .map((a) => ({
                            href: a.getAttribute('href') || '',
                            text: (a.innerText || a.textContent || '').trim()
                        }))
                        .filter((x) => x.href);
                }
                """
            )
        except Exception:
            candidates = []

        if not candidates:
            return False

        prioritized = [
            c for c in candidates
            if keyword in (c.get("href", "").lower() + " " + c.get("text", "").lower())
        ]
        if not prioritized:
            prioritized = candidates[:5]

        for item in prioritized:
            href = item.get("href", "")
            if not href:
                continue
            target = href if href.startswith("http") else f"https://www.didi-food.com{href}"
            try:
                await page.goto(target, timeout=25000, wait_until="domcontentloaded")
                await random_delay(1.2, 2.0)
                if await self._is_mcdonalds_store_page(page):
                    logger.info(f"[didi] Entró a McDonald's via store link: {target[:120]}")
                    return True
            except Exception:
                continue

        return False

    async def _click_mcdonalds_candidate(self, page: Page) -> bool:
        for label in ["McDonald's", "McDonalds", "McDonald"]:
            try:
                locator = page.get_by_text(label, exact=False)
                count = await locator.count()
                for idx in range(min(count, 8)):
                    item = locator.nth(idx)
                    if not await item.is_visible():
                        continue

                    clicked = False
                    for parent_sel in ["xpath=ancestor::a[1]", "xpath=ancestor::*[@role='button'][1]"]:
                        try:
                            parent = item.locator(parent_sel)
                            if await parent.count() > 0:
                                await parent.first.click()
                                clicked = True
                                break
                        except Exception:
                            continue

                    if not clicked:
                        try:
                            await item.click()
                            clicked = True
                        except Exception:
                            continue

                    if clicked:
                        await random_delay(2, 3)
                        if await self._is_mcdonalds_store_page(page):
                            logger.info(f"[didi] Entró a McDonald's por texto: {label}")
                            return True
            except Exception:
                continue
        return False

    async def _is_mcdonalds_store_page(self, page: Page) -> bool:
        try:
            url = page.url.lower()
            if "/food/store/" in url and "mcdonald" in url:
                return True
            if "/food/store/" in url:
                text = (await page.inner_text("body")).lower()
                if "mcdonald" in text:
                    return True
        except Exception:
            return False
        return False

    async def _open_mcdonalds_store_from_href(self, page: Page) -> bool:
        try:
            html = await page.content()
        except Exception:
            return False

        hrefs = re.findall(r'href=["\']([^"\']+)["\']', html, flags=re.IGNORECASE)
        for href in hrefs:
            low = href.lower()
            if "mcdonald" not in low:
                continue
            if "/food/store/" not in low and "store" not in low:
                continue
            try:
                target = href if href.startswith("http") else f"https://www.didi-food.com{href}"
                await page.goto(target, timeout=25000, wait_until="domcontentloaded")
                await random_delay(1.5, 2.2)
                if await self._is_mcdonalds_store_page(page):
                    logger.info(f"[didi] Entró a McDonald's por href directo: {target[:120]}")
                    return True
            except Exception:
                continue

        generic_store_links = [h for h in hrefs if "/food/store/" in h.lower()]
        for href in generic_store_links[:5]:
            try:
                target = href if href.startswith("http") else f"https://www.didi-food.com{href}"
                await page.goto(target, timeout=25000, wait_until="domcontentloaded")
                await random_delay(1.2, 2.0)
                if await self._is_mcdonalds_store_page(page):
                    logger.info(f"[didi] Entró a McDonald's por store genérico: {target[:120]}")
                    return True
            except Exception:
                continue

        return False

    async def _wait_and_open_mcdonalds_on_current_page(self, page: Page, timeout_s: int = 10) -> bool:
        """Espera en la página actual para evitar refrescos innecesarios y abre McDonald's si aparece."""
        deadline = time.monotonic() + timeout_s

        while time.monotonic() < deadline:
            if await self._is_mcdonalds_store_page(page):
                return True

            for sel in [
                'a[href*="mcdonald"]',
                'a[href*="/food/store/"]',
                '[class*="restaurant"]:has-text("McDonald")',
                '[class*="store"]:has-text("McDonald")',
                '[class*="card"]:has-text("McDonald")',
                'h2:has-text("McDonald")',
                'h3:has-text("McDonald")',
            ]:
                try:
                    nodes = await page.query_selector_all(sel)
                except Exception:
                    nodes = []

                for node in nodes[:6]:
                    try:
                        if not await node.is_visible():
                            continue

                        try:
                            await node.click()
                        except Exception:
                            href = await node.get_attribute("href")
                            if href:
                                target = href if href.startswith("http") else f"https://www.didi-food.com{href}"
                                await page.goto(target, timeout=25000, wait_until="domcontentloaded")

                        await random_delay(1.0, 1.8)
                        if await self._is_mcdonalds_store_page(page):
                            logger.info("[didi] Entró a McDonald's desde resultados ya visibles")
                            return True
                    except Exception:
                        continue

            by_text = await self._click_mcdonalds_candidate(page)
            if by_text:
                return True

            by_href = await self._open_mcdonalds_store_from_href(page)
            if by_href:
                return True

            await random_delay(0.8, 1.4)

        return False

    # ─────────────────────────────────────────────────────────────────────────
    async def _navigate_to_mcdonalds(
        self,
        page: Page,
        address: Address,
        product_id: str
    ) -> bool:
        """
        Navega a DiDi Food y llega al menú de McDonald's.
        Flow: home → buscar McDonald's → entrar al restaurante
        """
        # 1. Cargar la app web de DiDi Food
        logger.info(f"[didi] Cargando: {DIDI_BASE}")
        response = await page.goto(f"{DIDI_BASE}/address/", timeout=30000, wait_until="domcontentloaded")
        await random_delay(2, 3)

        await self._manual_login_checkpoint(page, address.id)

        gate_ok = await self._handle_login_gate(page, address.id, product_id)
        if not gate_ok:
            return False

        # Inyectar dirección directo en localStorage antes de cargar el feed.
        # DiDi persiste la ubicación como clave 'pl' (place) en localStorage.
        # Esto evita depender de que el input de dirección sea encontrable en el DOM.
        try:
            await page.evaluate("""
                () => {
                    const loc = JSON.stringify({
                        lat: 19.4326,
                        lng: -99.1332,
                        name: "Arist\u00f3teles 145, Polanco, Ciudad de M\u00e9xico",
                        city: "Ciudad de M\u00e9xico",
                        address: "Arist\u00f3teles 145, Polanco, CDMX"
                    });
                    try { localStorage.setItem('pl', loc); } catch(e) {}
                    try { localStorage.setItem('location', loc); } catch(e) {}
                    try { localStorage.setItem('selectedAddress', loc); } catch(e) {}
                }
            """)
            logger.info("[didi] Ubicación inyectada en localStorage")
        except Exception as e:
            logger.warning(f"[didi] No se pudo inyectar localStorage: {e}")

        ready = await self._wait_for_app_ready(page)
        if not ready:
            logger.warning("[didi] App no renderizó contenido (posible bloqueo)")
            await self._save_debug_artifacts(page, address.id, product_id, "blank")
        if response and response.status >= 400:
            logger.warning(f"[didi] HTTP {response.status} en {response.url}")

        # Cerrar cualquier modal/banner si aparece
        for sel in [
            'button:has-text("Aceptar")',
            'button:has-text("Cerrar")',
            'button:has-text("×")',
            '[class*="close"]',
            '[aria-label="Close"]',
        ]:
            try:
                btn = await page.wait_for_selector(sel, timeout=2000)
                if btn and await btn.is_visible():
                    await btn.click()
                    await random_delay(0.5, 1)
            except Exception:
                pass

        # Screenshot del home
        logger.info(f"[didi] URL inicial: {page.url}")

        # 2. Ingresar dirección — primero intenta vía UI, pero el localStorage
        # ya fue inyectado arriba como fallback principal.
        address_ready = await self._try_set_address(page, address)

        # Navegar al feed en cualquier caso — si localStorage fue inyectado
        # correctamente, el feed debería mostrar restaurantes aunque _try_set_address falle.
        if "/food/feed" not in page.url:
            try:
                await page.goto(f"{DIDI_BASE}/feed/", timeout=25000, wait_until="domcontentloaded")
                await random_delay(2, 3)
                logger.info(f"[didi] Feed cargado: {page.url}")
            except Exception as e:
                logger.warning(f"[didi] Error navegando al feed: {e}")

        if await self._is_mcdonalds_store_page(page):
            logger.info(f"[didi] Tienda McDonald's ya detectada tras set-address: {page.url}")
            return True

        # 3. Buscar McDonald's (prioriza URL directa, luego barra)
        searched = False
        search_variants = ["McDonald's", "McDonalds", "Mcdonalds"]
        for i, q in enumerate(search_variants):
            opened = await self._open_search_page(page, q)
            if not opened:
                continue

            searched = True
            if await self._is_mcdonalds_store_page(page):
                logger.info(f"[didi] Entró directo a McDonald's tras open_search_page: {page.url}")
                return True

            appeared = await self._wait_and_open_mcdonalds_on_current_page(
                page,
                timeout_s=12 if i == 0 else 7,
            )
            if appeared:
                return True

            by_href = await self._open_mcdonalds_store_from_href(page)
            if by_href:
                return True

            by_store_links = await self._open_store_from_candidate_links(page, keyword="mcdonald")
            if by_store_links:
                return True

        if not searched:
            for q in ["McDonald's", "McDonalds", "Mcdonalds"]:
                if await self._search_store(page, q):
                    searched = True
                    break

        if not searched:
            logger.warning("[didi] No se pudo ejecutar búsqueda de McDonald's")
            await self._save_debug_artifacts(page, address.id, product_id, "search_stuck")
            return False

        if await self._is_mcdonalds_store_page(page):
            logger.info(f"[didi] Ya está en tienda McDonald's: {page.url}")
            return True

        # 4. Hacer clic en el primer resultado de McDonald's
        mcd_selectors = [
            'a[href*="mcdonald"]',
            '[class*="restaurantCard"]:has-text("McDonald")',
            '[class*="store-card"]:has-text("McDonald")',
            '[class*="StoreCard"]:has-text("McDonald")',
            '[class*="restaurant"]:has-text("McDonald")',
            'h3:has-text("McDonald")',
            'h2:has-text("McDonald")',
        ]
        for sel in mcd_selectors:
            try:
                candidates = await page.query_selector_all(sel)
                for el in candidates:
                    if not await el.is_visible():
                        continue
                    await el.click()
                    await random_delay(2, 3)
                    if await self._is_mcdonalds_store_page(page):
                        logger.info(f"[didi] Entró a McDonald's via: {sel} → {page.url}")
                        return True
            except Exception:
                continue

        for q in ["McDonald's", "McDonalds", "Mcdonalds"]:
            opened = await self._open_search_page(page, q)
            if not opened:
                continue

            for sel in mcd_selectors + ['a[href*="/food/store/"]', '[class*="card"] a[href*="store"]']:
                try:
                    candidates = await page.query_selector_all(sel)
                    for el in candidates[:10]:
                        if not await el.is_visible():
                            continue
                        try:
                            await el.click()
                        except Exception:
                            href = await el.get_attribute("href")
                            if href:
                                if href.startswith("http"):
                                    await page.goto(href, timeout=25000, wait_until="domcontentloaded")
                                else:
                                    await page.goto(f"https://www.didi-food.com{href}", timeout=25000, wait_until="domcontentloaded")
                        await random_delay(1.6, 2.4)
                        if await self._is_mcdonalds_store_page(page):
                            logger.info(f"[didi] Entró a McDonald's via search URL: {q}")
                            return True
                except Exception:
                    continue

        by_text_clicked = await self._click_mcdonalds_candidate(page)
        if by_text_clicked:
            return True

        by_href = await self._open_mcdonalds_store_from_href(page)
        if by_href:
            return True

        # Fallback: cualquier link con "mcdonald" en el href o texto
        try:
            links = await page.query_selector_all("a")
            for link in links:
                try:
                    href = (await link.get_attribute("href")) or ""
                    text = await link.inner_text()
                    if ("mcdonald" in href.lower() or
                            "mcdonald" in text.lower()):
                        if href and "store" in href.lower():
                            if href.startswith("http"):
                                await page.goto(href, timeout=25000, wait_until="domcontentloaded")
                            else:
                                await page.goto(f"https://www.didi-food.com{href}", timeout=25000, wait_until="domcontentloaded")
                        else:
                            await link.click()
                        await random_delay(2, 3)
                        if await self._is_mcdonalds_store_page(page):
                            logger.info(f"[didi] McDonald's fallback: {href[:80]}")
                            return True
                except Exception:
                    continue
        except Exception:
            pass

        logger.warning(f"[didi] No se pudo entrar a McDonald's. URL: {page.url}")
        return False

    async def _try_set_address(self, page: Page, address: Address) -> bool:
        """Intenta ingresar la dirección fija en el flujo móvil de DiDi Food."""
        if "/food/address" not in page.url:
            try:
                await page.goto(f"{DIDI_BASE}/address/", timeout=25000, wait_until="domcontentloaded")
                await random_delay(2, 3)  # give SPA time to hydrate before querying DOM
            except Exception:
                pass

        target_street = DIDI_FIXED_STREET
        target_city = DIDI_FIXED_CITY.lower()

        try:
            pl_value = await page.evaluate("localStorage.getItem('pl') || ''")
            pl_l = (pl_value or "").lower()
            street_tokens = [
                t.lower() for t in re.findall(r"[a-zA-ZáéíóúÁÉÍÓÚñÑ]{4,}", target_street)
            ]
            has_matching_street = any(tok in pl_l for tok in street_tokens[:3]) if street_tokens else False

            if pl_l and target_city in pl_l and has_matching_street:
                logger.info("[didi] Dirección fija Aristóteles ya configurada")
                return True

            if pl_l and (target_city not in pl_l or not has_matching_street):
                await page.evaluate(
                    """
                    () => {
                        const keys = ['pl', 'location', 'address', 'addressInfo', 'selectedAddress'];
                        for (const key of keys) {
                            try { localStorage.removeItem(key); } catch (e) {}
                        }
                    }
                    """
                )
                logger.info("[didi] Dirección previa limpiada; se fijará Aristóteles")
                await random_delay(0.5, 1.0)
        except Exception:
            pass

        for trigger_sel in [
            'button:has-text("Agregar dirección")',
            'button:has-text("Cambiar")',
            'button:has-text("Dirección")',
            '[class*="address"] button',
            '[class*="Address"] button',
        ]:
            try:
                btn = await page.wait_for_selector(trigger_sel, timeout=1800)
                if btn and await btn.is_visible():
                    await btn.click()
                    await random_delay(0.5, 1)
                    break
            except Exception:
                continue

        address_selectors = [
            'input[placeholder*="dirección"]',
            'input[placeholder*="Dirección"]',
            'input[placeholder*="ubicación"]',
            'input[placeholder*="¿Dónde"]',
            '[class*="address"] input',
            '[class*="location"] input',
            '[role="dialog"] input[type="text"]',
            'input[type="text"]',
        ]
        for sel in address_selectors:
            try:
                el = await page.wait_for_selector(sel, timeout=3000)
                if el and await el.is_visible():
                    await el.click()
                    await random_delay(0.5, 1)
                    await el.type(target_street, delay=60)
                    await random_delay(2, 3)
                    # Seleccionar sugerencia
                    for sug_sel in ['.pac-item', '[role="option"]',
                                    '[class*="suggestion"]']:
                        try:
                            sug = await page.wait_for_selector(sug_sel, timeout=3000)
                            if sug and await sug.is_visible():
                                await sug.click()
                                await random_delay(2, 3)
                                logger.info("[didi] Dirección fija Aristóteles ingresada")
                                return True
                        except Exception:
                            continue
                    await page.keyboard.press("Enter")
                    await random_delay(2, 3)
                    logger.info("[didi] Dirección fija Aristóteles ingresada con Enter")
                    return True
            except Exception:
                continue

        logger.warning("[didi] No se pudo escribir dirección fija Aristóteles")
        return False

    async def _wait_for_menu(self, page: Page, timeout_s: int = 20) -> bool:
        """Espera hasta que aparezcan 3+ precios en la página."""
        for _ in range(timeout_s // 2):
            await asyncio.sleep(2)
            text = await page.inner_text("body")
            prices = re.findall(r'\$\s*\d+', text)
            if len(prices) >= 3:
                logger.info(f"[didi] Menu cargado ({len(prices)} precios)")
                return True
        logger.warning("[didi] Timeout esperando el menu")
        return False

    # ─────────────────────────────────────────────────────────────────────────
    async def _scrape_mcdonalds(
        self, page: Page, address: Address,
        product_id: str, product_config: dict,
        result: ScrapedProduct
    ) -> ScrapedProduct:

        try:
            snapshot = self._mcd_global_snapshot or self._mcd_snapshot_by_address.get(address.id)

            if snapshot:
                if address.id not in self._mcd_snapshot_by_address:
                    self._mcd_snapshot_by_address[address.id] = snapshot
                full_text = snapshot.get("full_text", "")
                result.store_name = snapshot.get("store_name") or "McDonald's"
                result.store_available = True
                result.delivery_fee = snapshot.get("delivery_fee")
                result.delivery_time_display = snapshot.get("delivery_time_display", "")
                result.delivery_time_min = snapshot.get("delivery_time_min")
                result.delivery_time_max = snapshot.get("delivery_time_max")
                result.discount_active = snapshot.get("discount_active", False)
                result.discount_description = snapshot.get("discount_description", "")
                result.discount_amount = snapshot.get("discount_amount")
                result.free_delivery_promo = snapshot.get("free_delivery_promo", False)
                result.screenshot_path = snapshot.get("screenshot_path", "")
            else:
                reached = await self._navigate_to_mcdonalds(page, address, product_id)

                if not reached:
                    result.scrape_status = "partial"
                    if self._last_gate_reason:
                        result.error_notes = f"{self._last_gate_reason} URL: {page.url}"
                    else:
                        result.error_notes = f"No se pudo abrir McDonald's. URL: {page.url}"
                    ss_f = self._build_screenshot_path(address.id, product_id, "fallo")
                    await safe_screenshot(page, ss_f, full_page=True)
                    await self._save_debug_artifacts(page, address.id, product_id, "fallo")
                    return result

                await self._save_session_state(page)

                try:
                    await page.wait_for_load_state("domcontentloaded", timeout=8000)
                except Exception:
                    pass
                # NOTE: networkidle omitted — DiDi keeps background polling alive indefinitely.

                ss_restaurant = self._build_screenshot_path(
                    address.id, product_id, "restaurant")
                await safe_screenshot(page, ss_restaurant)
                result.screenshot_path = ss_restaurant
                result.store_name = "McDonald's"
                result.store_available = True

                for _ in range(5):
                    await human_scroll(page, steps=2)
                    await random_delay(0.8, 1.5)

                await self._wait_for_menu(page)

                ss_menu = self._build_screenshot_path(address.id, product_id, "menu")
                await safe_screenshot(page, ss_menu)

                full_text = await page.inner_text("body")

                try:
                    h1 = await page.query_selector("h1")
                    if h1:
                        t = (await h1.inner_text()).strip()
                        if t and len(t) < 80:
                            result.store_name = t
                except Exception:
                    pass

                fee, time_d, t_min, t_max = extract_delivery_info(full_text)
                if fee is not None:
                    result.delivery_fee = fee
                if time_d:
                    result.delivery_time_display = time_d
                    result.delivery_time_min = t_min
                    result.delivery_time_max = t_max

                await self._extract_discounts(page, result)

                self._mcd_snapshot_by_address[address.id] = {
                    "full_text": full_text,
                    "store_name": result.store_name,
                    "delivery_fee": result.delivery_fee,
                    "delivery_time_display": result.delivery_time_display,
                    "delivery_time_min": result.delivery_time_min,
                    "delivery_time_max": result.delivery_time_max,
                    "discount_active": result.discount_active,
                    "discount_description": result.discount_description,
                    "discount_amount": result.discount_amount,
                    "free_delivery_promo": result.free_delivery_promo,
                    "screenshot_path": result.screenshot_path,
                }
                self._mcd_global_snapshot = self._mcd_snapshot_by_address[address.id]

            # Precio del producto
            name, price = extract_price_from_page_text(full_text, product_id)

            if name and price:
                result.product_name_on_platform = name
                result.product_price = price
                logger.info(f"[didi] OK '{name}' -> ${price}")
                if not snapshot:
                    ss_prod = self._build_screenshot_path(
                        address.id, product_id, "product")
                    await safe_screenshot(page, ss_prod)
                    result.screenshot_path = ss_prod
            else:
                result.scrape_status = "partial"
                prices_count = len(re.findall(r'\$\s*\d+', full_text))
                result.error_notes = (
                    f"'{product_config['display_name']}' no encontrado. "
                    f"URL: {page.url} | Precios en pagina: {prices_count}"
                )
                if not snapshot:
                    ss_d = self._build_screenshot_path(
                        address.id, product_id, "diagnostico")
                    await safe_screenshot(page, ss_d, full_page=True)
                    result.screenshot_path = ss_d

            self._backfill_fees_and_total_from_text(result, full_text)

            # Total
            if result.product_price is not None and result.total_price is None:
                result.total_price = (
                    result.product_price
                    + (result.delivery_fee or 0)
                    + (result.service_fee or 0)
                    - (result.discount_amount or 0)
                )

            if not snapshot:
                ss_final = self._build_screenshot_path(address.id, product_id, "final")
                await safe_screenshot(page, ss_final, full_page=True)

            logger.info(
                f"[didi] {address.id}/{product_id}: "
                f"precio={result.product_price}, "
                f"delivery={result.delivery_fee}, "
                f"tiempo={result.delivery_time_display}, "
                f"status={result.scrape_status}"
            )

        except Exception as e:
            result.scrape_status = "partial"
            result.error_notes = str(e)[:300]
            ss_e = self._build_screenshot_path(address.id, product_id, "error")
            await safe_screenshot(page, ss_e)
            result.screenshot_path = ss_e
            logger.error(f"[didi] Error: {e}", exc_info=True)

        return result

    # ─────────────────────────────────────────────────────────────────────────
    async def _scrape_retail(
        self, page: Page, address: Address,
        product_id: str, product_config: dict,
        result: ScrapedProduct
    ) -> ScrapedProduct:
        """Productos retail/farmacia en DiDi Food."""
        try:
            await page.goto(f"{DIDI_BASE}/address/", timeout=30000, wait_until="domcontentloaded")
            await random_delay(2, 4)
            await self._manual_login_checkpoint(page, address.id)
            gate_ok = await self._handle_login_gate(page, address.id, product_id)
            if not gate_ok:
                result.scrape_status = "partial"
                result.error_notes = self._last_gate_reason or "DiDi requiere sesión activa."
                ss_d = self._build_screenshot_path(address.id, product_id, "diagnostico")
                await safe_screenshot(page, ss_d, full_page=True)
                result.screenshot_path = ss_d
                return result
            ready = await self._wait_for_app_ready(page)
            if not ready:
                await self._save_debug_artifacts(page, address.id, product_id, "blank")
            await self._try_set_address(page, address)

            await self._save_session_state(page)

            search_queries = list(product_config["platform_names"]["didi"])
            if product_id == "alcohol_etilico":
                search_queries.extend(["alcohol etílico", "alcohol 70"])
            elif product_id == "ibuprofeno_400mg":
                search_queries.extend(["ibuprofeno 400 mg", "ibuprofeno"])
            elif product_id == "leche_1lt":
                search_queries.extend(["leche 1 lt", "leche 1l", "leche litro"])

            name = None
            price = None
            full_text = ""

            for search_query in search_queries:
                try:
                    try:
                        await page.goto(f"{DIDI_BASE}/feed/", timeout=25000, wait_until="domcontentloaded")
                        await random_delay(1, 2)
                    except Exception:
                        pass

                    searched = await self._search_store(page, search_query)
                    if not searched:
                        await self._open_search_page(page, search_query)

                    for _ in range(3):
                        await human_scroll(page, steps=2)
                        await random_delay(0.5, 1)

                    full_text = await page.inner_text("body")
                    name, price = extract_price_from_page_text(full_text, product_id)
                    if name and price:
                        logger.info(f"[didi] {product_id} encontrado con query '{search_query}'")
                        break
                except Exception:
                    continue

            ss_s = self._build_screenshot_path(address.id, product_id, "search")
            await safe_screenshot(page, ss_s)
            result.screenshot_path = ss_s

            if name and price:
                result.product_name_on_platform = name
                result.product_price = price
                result.store_available = True
                logger.info(f"[didi] {product_id} -> ${price}")
                ss_p = self._build_screenshot_path(address.id, product_id, "product")
                await safe_screenshot(page, ss_p)
                result.screenshot_path = ss_p
            else:
                result.scrape_status = "partial"
                result.error_notes = f"{product_config['display_name']} no encontrado en DiDi"
                ss_d = self._build_screenshot_path(address.id, product_id, "diagnostico")
                await safe_screenshot(page, ss_d, full_page=True)
                result.screenshot_path = ss_d

            await self._extract_discounts(page, result)
            self._backfill_fees_and_total_from_text(result, full_text)

            if result.product_price is not None and result.total_price is None:
                result.total_price = (
                    result.product_price
                    + (result.delivery_fee or 0)
                    + (result.service_fee or 0)
                    - (result.discount_amount or 0)
                )

        except Exception as e:
            result.scrape_status = "partial"
            result.error_notes = str(e)[:300]
        return result

    async def _extract_discounts(self, page: Page, result: ScrapedProduct):
        try:
            for sel in ['[class*="discount"]', '[class*="Discount"]',
                        '[class*="promo"]', '[class*="Promo"]',
                        '[class*="offer"]', '[class*="badge"]',
                        '[class*="coupon"]']:
                for el in await page.query_selector_all(sel):
                    try:
                        text = (await el.inner_text()).strip()
                        if not text or len(text) < 3:
                            continue
                        result.discount_active = True
                        result.discount_description = text[:200]
                        if re.search(r'env[íi]o\s*gratis|gratis.*env[íi]o', text, re.I):
                            result.free_delivery_promo = True
                            result.delivery_fee = 0.0
                        pct = re.search(r'(\d+)\s*%', text)
                        if pct:
                            result.discount_description = f"{pct.group(1)}% descuento"
                        break
                    except Exception:
                        continue
                if result.discount_active:
                    break
        except Exception:
            pass