"""
scrapers/ubereats_scraper.py — Scraper para Uber Eats México

Flujo:
  1. Ir a ubereats.com/mx
  2. Aceptar cookies (banner visible en screenshot)
  3. Hacer clic en "Ingresa la dirección de entrega"
  4. Tipear la dirección → seleccionar del autocomplete
  5. Buscar McDonald's → entrar al restaurante → extraer producto
"""

import logging
import re
from typing import Optional

from playwright.async_api import BrowserContext, Page

from config import Address
from models import ScrapedProduct
from scrapers.base_scraper import BaseScraper
from utils.anti_detection import (
    random_delay, human_scroll, safe_screenshot,
    parse_price_mxn, parse_delivery_time
)

logger = logging.getLogger(__name__)

UBEREATS_BASE = "https://www.ubereats.com"


def extract_price_from_text_window(text: str, product_id: str) -> tuple[Optional[str], Optional[float]]:
    """Extrae precio por producto usando ventanas de texto y múltiples formatos de moneda."""
    rules = {
        "big_mac": {
            "must_any": ["big mac", "bigmac"],
            "avoid": ["combo", "trio", "doble", "grand"],
            "min": 50,
            "max": 450,
        },
        "nuggets_10": {
            "must_any": ["nuggets", "mcnuggets"],
            "must_one": ["10", "10 p", "10p", "10 piezas", "10pz", "10 pz"],
            "avoid": ["6", "20", "40", "combo"],
            "min": 40,
            "max": 380,
        },
        "coca_cola_500": {
            "must_any": ["coca", "coca-cola", "coca cola"],
            "must_one": ["500", "500ml", "500 ml"],
            "avoid": ["600", "355", "1.35", "2 l", "2l", "pack", "combo", "results", "resultado", "para \""],
            "min": 12,
            "max": 250,
        },
        "leche_1lt": {
            "must_any": ["leche"],
            "must_one": ["1l", "1 l", "1lt", "1 lt", "1 litro"],
            "avoid": ["deslactosada", "en polvo", "evaporada", "results", "resultado"],
            "min": 10,
            "max": 160,
        },
        "ibuprofeno_400mg": {
            "must_any": ["ibuprofeno"],
            "must_one": ["400", "400mg", "400 mg"],
            "avoid": ["gel", "suspension", "suspensión", "jarabe", "800", "results", "resultado"],
            "min": 10,
            "max": 350,
        },
        "alcohol_etilico": {
            "must_any": ["alcohol"],
            "must_one": ["etil", "etilico", "etílico", "70"],
            "avoid": ["gel antibacterial", "toallitas", "results", "resultado"],
            "min": 10,
            "max": 300,
        },
    }
    rule = rules.get(product_id)
    if not rule:
        return None, None

    lines = [line.strip() for line in text.split("\n") if line.strip()]
    for index, line in enumerate(lines):
        clean = re.sub(r"[®©™]", "", line).lower()
        if not any(token in clean for token in rule["must_any"]):
            continue
        must_one = rule.get("must_one")
        if must_one and not any(token in clean for token in must_one):
            continue
        if any(token in clean for token in rule["avoid"]):
            continue

        window = lines[index:min(index + 6, len(lines))]
        for candidate in window:
            patterns = [
                r"\$\s*([\d,]+\.?\d*)",
                r"mxn\s*([\d,]+\.?\d*)",
                r"([\d]{2,4}[\.,]\d{1,2})",
            ]
            if product_id != "coca_cola_500":
                patterns.append(r"\b([1-9]\d{1,3})\b")
            for pattern in patterns:
                match = re.search(pattern, candidate, re.IGNORECASE)
                if not match:
                    continue
                raw = match.group(1).replace(",", "")
                try:
                    value = float(raw)
                except ValueError:
                    continue
                if rule["min"] <= value <= rule["max"]:
                    return line, value

    return None, None


def extract_store_metrics_from_text(text: str) -> tuple[Optional[float], Optional[float], Optional[str], Optional[int], Optional[int]]:
    """Extrae delivery fee, service fee y ETA desde texto completo del store."""
    lines = [line.strip() for line in text.split("\n") if line.strip()]
    delivery_fee = None
    service_fee = None
    time_display = None
    time_min = None
    time_max = None

    for line in lines[:140]:
        lower = line.lower()

        if time_display is None:
            range_match = re.search(r"(\d+)\s*[-–]\s*(\d+)\s*min", lower)
            single_match = re.search(r"(\d+)\s*min", lower)
            if range_match:
                time_min = int(range_match.group(1))
                time_max = int(range_match.group(2))
                time_display = f"{time_min}-{time_max} min"
            elif single_match:
                time_min = int(single_match.group(1))
                time_max = time_min
                time_display = f"{time_min} min"

        if delivery_fee is None:
            if re.search(r"env[ií]o\s*gratis|gratis.*env[ií]o", lower):
                delivery_fee = 0.0
            elif any(token in lower for token in ["delivery fee", "costo de envio", "costo de envío", "envio", "envío"]):
                fee = parse_price_mxn(line)
                if fee is not None and 0 <= fee < 220:
                    delivery_fee = fee

        if service_fee is None:
            if any(token in lower for token in ["service fee", "tarifa de servicio", "comision", "comisión"]):
                fee = parse_price_mxn(line)
                if fee is not None and 0 <= fee < 220:
                    service_fee = fee

    return delivery_fee, service_fee, time_display, time_min, time_max


class UberEatsScraper(BaseScraper):
    platform_name = "ubereats"

    def __init__(self, run_id: str, writer):
        super().__init__(run_id, writer)
        self._mcd_store_url_by_address: dict[str, str] = {}
        self._mcd_snapshot_by_address: dict[str, dict] = {}
        self._retail_store_url_by_address: dict[str, str] = {}

    @staticmethod
    def _retail_segment(product_id: str) -> str:
        return "pharmacy" if product_id in {"ibuprofeno_400mg", "alcohol_etilico"} else "grocery"

    async def _scrape_product(
        self,
        context: BrowserContext,
        address: Address,
        product_id: str,
        product_config: dict,
        base_result: ScrapedProduct
    ) -> ScrapedProduct:

        result = base_result
        page = await context.new_page()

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

    # ─────────────────────────────────────────────────────────────────────────
    # PASO 1: Aceptar cookies
    # ─────────────────────────────────────────────────────────────────────────
    async def _accept_cookies(self, page: Page):
        """
        Cierra el banner de cookies visible en el screenshot.
        Botón "Aceptar" en la esquina inferior derecha.
        """
        cookie_selectors = [
            'button:has-text("Aceptar")',
            'button[data-testid="cookie-banner-accept"]',
            '[class*="cookie"] button:has-text("Aceptar")',
            '[class*="Cookie"] button:has-text("Aceptar")',
            'button:has-text("Accept")',
            'button:has-text("Accept all")',
        ]
        for sel in cookie_selectors:
            try:
                btn = await page.wait_for_selector(sel, timeout=4000)
                if btn:
                    await btn.click()
                    await random_delay(0.8, 1.5)
                    logger.info("[ubereats] Banner de cookies aceptado")
                    return True
            except Exception:
                continue
        return False

    # ─────────────────────────────────────────────────────────────────────────
    # PASO 2: Ingresar dirección de entrega
    # ─────────────────────────────────────────────────────────────────────────
    async def _set_delivery_address(self, page: Page, address: Address) -> bool:
        """
        Hace clic en 'Ingresa la dirección de entrega' y tipea la dirección.
        El header de Uber Eats muestra este botón cuando no hay dirección seteada.
        """
        # Selectores del botón/campo de dirección en el header
        address_trigger_selectors = [
            # Texto visible en el screenshot
            'button:has-text("Ingresa la dirección de entrega")',
            '[data-testid="address-input"]',
            'input[placeholder*="dirección"]',
            'input[placeholder*="Dirección"]',
            'input[placeholder*="Address"]',
            # A veces es un div clicable con el texto de la dirección actual
            '[class*="AddressInput"]',
            '[class*="address-input"]',
            # Botón en el header
            'header button:has-text("Ingresa")',
            'nav button:has-text("Ingresa")',
        ]

        clicked = False
        for sel in address_trigger_selectors:
            try:
                el = await page.wait_for_selector(sel, timeout=5000)
                if el:
                    await el.click()
                    await random_delay(1, 2)
                    clicked = True
                    logger.info(f"[ubereats] Campo de dirección abierto via: {sel}")
                    break
            except Exception:
                continue

        if not clicked:
            logger.warning("[ubereats] No se encontró el campo de dirección")
            return False

        # Ahora debería aparecer un input de texto para tipear la dirección
        input_selectors = [
            'input[placeholder*="dirección"]',
            'input[placeholder*="Dirección"]',
            'input[placeholder*="Busca"]',
            'input[placeholder*="busca"]',
            'input[type="text"][autofocus]',
            '[role="combobox"]',
            'input[data-testid*="address"]',
            # Modal de dirección
            '[role="dialog"] input',
            '[class*="modal"] input',
        ]

        address_input = None
        for sel in input_selectors:
            try:
                el = await page.wait_for_selector(sel, timeout=5000)
                if el:
                    address_input = el
                    logger.info(f"[ubereats] Input de dirección encontrado: {sel}")
                    break
            except Exception:
                continue

        if not address_input:
            logger.warning("[ubereats] No se encontró input para tipear dirección")
            return False

        # Tipear la dirección
        await address_input.click()
        await random_delay(0.5, 1)
        await address_input.fill(address.street)
        await random_delay(2, 3)

        # Esperar y seleccionar del autocomplete
        suggestion_selectors = [
            '[data-testid*="suggestion"]',
            '[class*="suggestion"]',
            '[role="option"]',
            '[role="listbox"] li',
            '[class*="autocomplete"] li',
            '[class*="Autocomplete"] li',
            'ul[role="listbox"] li',
        ]

        for sel in suggestion_selectors:
            try:
                suggestion = await page.wait_for_selector(sel, timeout=6000)
                if suggestion:
                    await suggestion.click()
                    await random_delay(2, 3)
                    logger.info(f"[ubereats] Dirección seleccionada del autocomplete")
                    return True
            except Exception:
                continue

        # Fallback: presionar Enter si no apareció autocomplete
        await page.keyboard.press("Enter")
        await random_delay(2, 3)
        logger.info("[ubereats] Dirección confirmada con Enter")
        return True

    # ─────────────────────────────────────────────────────────────────────────
    # PASO 3: Navegar a McDonald's
    # ─────────────────────────────────────────────────────────────────────────
    async def _navigate_to_mcdonalds(self, page: Page) -> bool:
        """
        Busca McDonald's en Uber Eats y navega al restaurante.
        """
        # Intentar barra de búsqueda
        search_selectors = [
            'input[placeholder*="Buscar"]',
            'input[placeholder*="buscar"]',
            'input[placeholder*="Search"]',
            'input[data-testid*="search"]',
            '[class*="SearchInput"] input',
            'input[type="search"]',
        ]

        search_done = False
        for sel in search_selectors:
            try:
                el = await page.wait_for_selector(sel, timeout=5000)
                if el:
                    await el.click()
                    await random_delay(0.5, 1)
                    await el.fill("McDonald's")
                    await page.keyboard.press("Enter")
                    await random_delay(3, 5)
                    search_done = True
                    logger.info(f"[ubereats] Búsqueda de McDonald's realizada")
                    break
            except Exception:
                continue

        if not search_done:
            # URL de búsqueda directa
            try:
                await page.goto(
                    f"{UBEREATS_BASE}/mx/category/mcdonalds",
                    timeout=30000,
                    wait_until="domcontentloaded"
                )
                await random_delay(2, 4)
            except Exception:
                pass

        # Hacer clic en el resultado de McDonald's
        mcdonalds_selectors = [
            'a[href*="mcdonald"]',
            'a[href*="mcdonalds"]',
            '[data-testid*="store-card"]:has-text("McDonald")',
            '[class*="StoreCard"]:has-text("McDonald")',
            '[class*="store-card"]:has-text("McDonald")',
            'h3:has-text("McDonald\'s")',
            'h2:has-text("McDonald\'s")',
            '[class*="restaurantName"]:has-text("McDonald")',
        ]

        for sel in mcdonalds_selectors:
            try:
                el = await page.wait_for_selector(sel, timeout=7000)
                if el:
                    await el.click()
                    await random_delay(3, 5)
                    logger.info(f"[ubereats] Entró a McDonald's via: {sel}")
                    return True
            except Exception:
                continue

        # Fallback
        try:
            els = await page.query_selector_all("a, [role='link']")
            for el in els:
                try:
                    text = await el.inner_text()
                    if "mcdonald" in text.lower() and len(text.strip()) < 60:
                        await el.click()
                        await random_delay(3, 5)
                        return True
                except Exception:
                    continue
        except Exception:
            pass

        logger.warning(f"[ubereats] No pudo navegar a McDonald's. URL: {page.url}")
        return False

    async def _navigate_to_retail_store(self, page: Page, address: Address, product_id: str) -> bool:
        """Entra a una tienda tipo convenience/super/farmacia para buscar productos retail."""
        await page.goto(f"{UBEREATS_BASE}/mx", timeout=30000, wait_until="domcontentloaded")
        await random_delay(2, 3)
        await self._accept_cookies(page)
        await random_delay(0.5, 1)
        await self._set_delivery_address(page, address)
        await random_delay(2, 3)

        search_selectors = [
            'input[placeholder*="Buscar"]',
            'input[placeholder*="buscar"]',
            'input[type="search"]',
            'input[data-testid*="search"]',
        ]
        if product_id in {"ibuprofeno_400mg", "alcohol_etilico"}:
            store_terms = ["farmacia", "Farmacias del Ahorro", "San Pablo", "Guadalajara"]
            must_terms = ["farmacia", "pharma", "farmacias"]
        else:
            store_terms = ["OXXO", "7-Eleven", "Circle K", "Kiosko", "supermercado"]
            must_terms = ["oxxo", "7-eleven", "circle", "kiosko", "super", "mart", "tienda"]
        store_card_selectors = [
            '[data-testid*="store-card"]',
            '[class*="StoreCard"]',
            '[class*="store-card"]',
            'a[href*="/store/"]',
        ]

        for term in store_terms:
            searched = False
            for sel in search_selectors:
                try:
                    el = await page.wait_for_selector(sel, timeout=5000)
                    if el:
                        await el.click()
                        await random_delay(0.3, 0.7)
                        await el.fill(term)
                        await page.keyboard.press("Enter")
                        await random_delay(3, 5)
                        searched = True
                        break
                except Exception:
                    continue
            if not searched:
                continue

            for card_sel in store_card_selectors:
                try:
                    cards = await page.query_selector_all(card_sel)
                    for card in cards:
                        text = (await card.inner_text() or "").lower()
                        href = (await card.get_attribute("href") or "").lower()
                        if "mcdonald" in text or "mcdonald" in href:
                            continue
                        if not any(k in text for k in must_terms):
                            continue
                        await card.click()
                        await random_delay(3, 5)
                        if "/store/" in page.url:
                            logger.info(f"[ubereats] Retail store abierta: {page.url}")
                            segment = self._retail_segment(product_id)
                            self._retail_store_url_by_address[f"{address.id}:{segment}"] = page.url
                            return True
                except Exception:
                    continue

        return False

    # ─────────────────────────────────────────────────────────────────────────
    # SCRAPE PRINCIPAL
    # ─────────────────────────────────────────────────────────────────────────
    async def _scrape_mcdonalds(
        self, page: Page, address: Address,
        product_id: str, product_config: dict,
        result: ScrapedProduct
    ) -> ScrapedProduct:

        try:
            snapshot = self._mcd_snapshot_by_address.get(address.id)

            if snapshot:
                full_text = snapshot.get("full_text", "")
                result.store_name = snapshot.get("store_name", "McDonald's")
                result.store_available = True
                result.delivery_fee = snapshot.get("delivery_fee")
                result.service_fee = snapshot.get("service_fee")
                result.delivery_time_display = snapshot.get("delivery_time_display", "")
                result.delivery_time_min = snapshot.get("delivery_time_min")
                result.delivery_time_max = snapshot.get("delivery_time_max")
                result.discount_active = snapshot.get("discount_active", False)
                result.discount_description = snapshot.get("discount_description", "")
                result.discount_amount = snapshot.get("discount_amount")
                result.free_delivery_promo = snapshot.get("free_delivery_promo", False)
                result.screenshot_path = snapshot.get("screenshot_path", "")
            else:
                cached_store_url = self._mcd_store_url_by_address.get(address.id)
                if cached_store_url:
                    await page.goto(cached_store_url, timeout=30000, wait_until="domcontentloaded")
                    await random_delay(2, 3)
                    logger.info(f"[ubereats] Reutilizando tienda: {cached_store_url}")
                else:
                # 1. Cargar Uber Eats MX
                    await page.goto(
                        f"{UBEREATS_BASE}/mx",
                        timeout=30000,
                        wait_until="domcontentloaded"
                    )
                    await random_delay(3, 5)

                    await self._accept_cookies(page)
                    await random_delay(1, 2)

                    ss_init = self._build_screenshot_path(address.id, product_id, "inicio")
                    await safe_screenshot(page, ss_init)
                    result.screenshot_path = ss_init

                    await self._set_delivery_address(page, address)
                    await random_delay(2, 3)

                    ss_after_addr = self._build_screenshot_path(address.id, product_id, "direccion")
                    await safe_screenshot(page, ss_after_addr)

                    await self._navigate_to_mcdonalds(page)
                    if "/store/" in page.url:
                        self._mcd_store_url_by_address[address.id] = page.url

                ss_listing = self._build_screenshot_path(address.id, product_id, "listing")
                await safe_screenshot(page, ss_listing)
                result.screenshot_path = ss_listing

                result.store_name = "McDonald's"
                result.store_available = True

                for sel in ['h1', '[data-testid="store-name"]', '[class*="storeName"]',
                            '[class*="StoreName"]']:
                    try:
                        el = await page.query_selector(sel)
                        if el:
                            text = (await el.inner_text()).strip()
                            if text and len(text) < 80:
                                result.store_name = text
                                break
                    except Exception:
                        continue

                time_selectors = [
                    '[data-testid="store-eta"]',
                    '[class*="etaRange"]',
                    '[class*="ETA"]',
                    '[class*="deliveryTime"]',
                    '[class*="eta"]',
                ]
                for sel in time_selectors:
                    try:
                        el = await page.query_selector(sel)
                        if el:
                            text = await el.inner_text()
                            if text and ("min" in text.lower() or any(c.isdigit() for c in text)):
                                result.delivery_time_display = text.strip()
                                result.delivery_time_min, result.delivery_time_max = parse_delivery_time(text)
                                break
                    except Exception:
                        continue

                for sel in ['[data-testid="delivery-fee"]', '[class*="deliveryFee"]',
                            '[class*="DeliveryFee"]', '[class*="fee"]']:
                    try:
                        el = await page.query_selector(sel)
                        if el:
                            text = await el.inner_text()
                            fee = parse_price_mxn(text)
                            if fee is not None and 0 <= fee < 200:
                                result.delivery_fee = fee
                                break
                    except Exception:
                        continue

                full_text = await page.inner_text("body")
                delivery_fee, service_fee, eta_display, eta_min, eta_max = extract_store_metrics_from_text(full_text)
                if result.delivery_fee is None and delivery_fee is not None:
                    result.delivery_fee = delivery_fee
                if result.service_fee is None and service_fee is not None:
                    result.service_fee = service_fee
                if not result.delivery_time_display and eta_display:
                    result.delivery_time_display = eta_display
                    result.delivery_time_min = eta_min
                    result.delivery_time_max = eta_max

                for _ in range(6):
                    await human_scroll(page, steps=2)
                    await random_delay(0.8, 1.5)

                ss_menu = self._build_screenshot_path(address.id, product_id, "menu")
                await safe_screenshot(page, ss_menu)

                await self._extract_promos(page, result)

                self._mcd_snapshot_by_address[address.id] = {
                    "full_text": full_text,
                    "store_name": result.store_name,
                    "delivery_fee": result.delivery_fee,
                    "service_fee": result.service_fee,
                    "delivery_time_display": result.delivery_time_display,
                    "delivery_time_min": result.delivery_time_min,
                    "delivery_time_max": result.delivery_time_max,
                    "discount_active": result.discount_active,
                    "discount_description": result.discount_description,
                    "discount_amount": result.discount_amount,
                    "free_delivery_promo": result.free_delivery_promo,
                    "screenshot_path": result.screenshot_path,
                }

            # 7. Buscar el producto
            product_names = product_config["platform_names"]["ubereats"]
            product_found = False

            item_selectors = [
                '[data-testid="menu-item"]',
                '[class*="MenuItem"]',
                '[class*="menuItem"]',
                '[class*="FoodItem"]',
                '[class*="food-item"]',
                'li[class*="item"]',
                '[class*="catalog-item"]',
            ]

            for sel in item_selectors:
                if product_found:
                    break
                try:
                    items = await page.query_selector_all(sel)
                    for item in items:
                        try:
                            item_text = await item.inner_text()
                            if not item_text.strip():
                                continue
                            for product_name in product_names:
                                if product_name.lower() in item_text.lower():
                                    result.product_name_on_platform = product_name
                                    prices = re.findall(r'\$\s*[\d,]+\.?\d*', item_text)
                                    if prices:
                                        result.product_price = parse_price_mxn(prices[0])
                                        product_found = True
                                        try:
                                            ss_prod = self._build_screenshot_path(
                                                address.id, product_id, "product"
                                            )
                                            await item.screenshot(path=ss_prod)
                                            result.screenshot_path = ss_prod
                                        except Exception:
                                            pass
                                        logger.info(
                                            f"[ubereats] '{product_name}' → ${result.product_price}"
                                        )
                                        break
                        except Exception:
                            continue
                        if product_found:
                            break
                except Exception:
                    continue

            # Fallback: texto completo
            if not product_found:
                try:
                    full_text = await page.inner_text("body")
                    for product_name in product_names:
                        pat = re.escape(product_name) + r'[^$\n]{0,30}\$\s*([\d,]+\.?\d*)'
                        m = re.search(pat, full_text, re.IGNORECASE)
                        if m:
                            result.product_name_on_platform = product_name
                            result.product_price = parse_price_mxn(m.group(1))
                            product_found = True
                            logger.info(
                                f"[ubereats] '{product_name}' (fallback) → ${result.product_price}"
                            )
                            break
                except Exception:
                    pass

            if not product_found:
                try:
                    full_text = await page.inner_text("body")
                    inferred_name, inferred_price = extract_price_from_text_window(full_text, product_id)
                    if inferred_name and inferred_price is not None:
                        result.product_name_on_platform = inferred_name[:120]
                        result.product_price = inferred_price
                        product_found = True
                        logger.info(f"[ubereats] '{inferred_name}' (kw) → ${inferred_price}")
                except Exception:
                    pass

            self._backfill_fees_and_total_from_text(result, full_text)

            if result.product_price is not None and result.total_price is None:
                delivery = result.delivery_fee or 0
                service = result.service_fee or 0
                discount = result.discount_amount or 0
                result.total_price = result.product_price + delivery + service - discount

            if not product_found:
                result.scrape_status = "partial"
                result.error_notes = (
                    f"'{product_config['display_name']}' no encontrado. URL: {page.url}"
                )
                ss_diag = self._build_screenshot_path(address.id, product_id, "diagnostico")
                if not snapshot:
                    await safe_screenshot(page, ss_diag, full_page=True)
                result.screenshot_path = ss_diag

            if not snapshot:
                ss_final = self._build_screenshot_path(address.id, product_id, "final")
                await safe_screenshot(page, ss_final, full_page=True)

            logger.info(
                f"[ubereats] {address.id}/{product_id}: precio={result.product_price}, "
                f"delivery={result.delivery_fee}, tiempo={result.delivery_time_display}, "
                f"status={result.scrape_status}"
            )

        except Exception as e:
            result.scrape_status = "partial"
            result.error_notes = str(e)[:300]
            ss_err = self._build_screenshot_path(address.id, product_id, "error")
            await safe_screenshot(page, ss_err)
            result.screenshot_path = ss_err
            logger.error(f"[ubereats] Error en {product_id}: {e}", exc_info=True)

        return result

    async def _scrape_retail(
        self, page: Page, address: Address,
        product_id: str, product_config: dict,
        result: ScrapedProduct
    ) -> ScrapedProduct:
        """Productos retail/farmacia en Uber Eats."""

        try:
            segment = self._retail_segment(product_id)
            cache_key = f"{address.id}:{segment}"
            cached_store_url = self._retail_store_url_by_address.get(cache_key)
            if cached_store_url:
                await page.goto(cached_store_url, timeout=30000, wait_until="domcontentloaded")
                await random_delay(2, 3)
                logger.info(f"[ubereats] Reutilizando retail store: {cached_store_url}")
            else:
                reached = await self._navigate_to_retail_store(page, address, product_id)
                if not reached:
                    result.scrape_status = "partial"
                    result.error_notes = "No se encontró tienda retail en Uber Eats"
                    ss_diag = self._build_screenshot_path(address.id, product_id, "diagnostico")
                    await safe_screenshot(page, ss_diag, full_page=True)
                    result.screenshot_path = ss_diag
                    return result

            result.store_available = True
            for sel in ['h1', '[data-testid="store-name"]', '[class*="storeName"]', '[class*="StoreName"]']:
                try:
                    store_el = await page.query_selector(sel)
                    if store_el:
                        store_text = (await store_el.inner_text()).strip()
                        if store_text:
                            result.store_name = store_text[:120]
                            break
                except Exception:
                    continue

            # Buscar producto retail/farmacia
            search_query = product_config["platform_names"]["ubereats"][0]
            search_selectors = [
                'input[placeholder*="Buscar"]',
                'input[placeholder*="buscar"]',
                'input[type="search"]',
                'input[data-testid*="search"]',
            ]
            for sel in search_selectors:
                try:
                    el = await page.wait_for_selector(sel, timeout=5000)
                    if el:
                        await el.click()
                        await el.fill(search_query)
                        await page.keyboard.press("Enter")
                        await random_delay(3, 4)
                        break
                except Exception:
                    continue

            full_text = await page.inner_text("body")
            delivery_fee, service_fee, eta_display, eta_min, eta_max = extract_store_metrics_from_text(full_text)
            if delivery_fee is not None:
                result.delivery_fee = delivery_fee
            if service_fee is not None:
                result.service_fee = service_fee
            if eta_display:
                result.delivery_time_display = eta_display
                result.delivery_time_min = eta_min
                result.delivery_time_max = eta_max

            ss_search = self._build_screenshot_path(address.id, product_id, "search")
            await safe_screenshot(page, ss_search)
            result.screenshot_path = ss_search

            for _ in range(3):
                await human_scroll(page, steps=2)
                await random_delay(0.5, 1)

            full_text = await page.inner_text("body")

            product_found = False
            for sel in ['[data-testid="menu-item"]', '[class*="MenuItem"]',
                        '[class*="item"]', '[class*="catalog"]']:
                if product_found:
                    break
                try:
                    items = await page.query_selector_all(sel)
                    for item in items:
                        try:
                            text = await item.inner_text()
                            inferred_name, inferred_price = extract_price_from_text_window(text, product_id)
                            if inferred_name and inferred_price is not None:
                                result.product_name_on_platform = inferred_name[:100]
                                result.product_price = inferred_price
                                result.store_available = True
                                product_found = True
                                ss_prod = self._build_screenshot_path(address.id, product_id, "product")
                                await safe_screenshot(page, ss_prod)
                                result.screenshot_path = ss_prod
                                break
                        except Exception:
                            continue
                except Exception:
                    continue

            await self._extract_promos(page, result)
            self._backfill_fees_and_total_from_text(result, full_text)

            if not product_found:
                inferred_name, inferred_price = extract_price_from_text_window(full_text, product_id)
                if inferred_name and inferred_price is not None:
                    result.product_name_on_platform = inferred_name[:120]
                    result.product_price = inferred_price
                    result.store_available = True
                    product_found = True
                    ss_prod = self._build_screenshot_path(address.id, product_id, "product")
                    await safe_screenshot(page, ss_prod)
                    result.screenshot_path = ss_prod

            if result.product_price is not None and result.total_price is None:
                delivery = result.delivery_fee or 0
                service = result.service_fee or 0
                result.total_price = result.product_price + delivery + service

            if not product_found:
                result.scrape_status = "partial"
                result.error_notes = f"{product_config['display_name']} no encontrado en Uber Eats"
                ss_diag = self._build_screenshot_path(address.id, product_id, "diagnostico")
                await safe_screenshot(page, ss_diag, full_page=True)
                result.screenshot_path = ss_diag

        except Exception as e:
            result.scrape_status = "partial"
            result.error_notes = str(e)[:300]

        return result

    async def _extract_promos(self, page: Page, result: ScrapedProduct):
        """Extrae promociones y envío gratis visibles."""
        try:
            for sel in ['[class*="promotion"]', '[class*="Promotion"]',
                        '[class*="deal"]',      '[class*="Deal"]',
                        '[class*="offer"]',     '[class*="badge"]']:
                elements = await page.query_selector_all(sel)
                for el in elements:
                    try:
                        text = (await el.inner_text()).strip()
                        if not text or len(text) < 3:
                            continue
                        result.discount_active = True
                        result.discount_description = text[:200]
                        if "gratis" in text.lower() and "env" in text.lower():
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