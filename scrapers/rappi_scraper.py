"""
scrapers/rappi_scraper.py — Scraper Rappi Mexico

Estrategia:

1. Entrar a la home de Rappi
2. Ingresar direccion en el input visible
3. Buscar McDonald's desde el DOM (barra de busqueda + resultados)
4. Esperar a que aparezcan precios en la pagina (señal de que el menu cargo)
5. Extraer con inner_text() + regex multilinea

"""

import asyncio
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

RAPPI_BASE = "https://www.rappi.com.mx"


# ─────────────────────────────────────────────────────────────────────────────
# Funciones de extraccion
# ─────────────────────────────────────────────────────────────────────────────

def extract_price_from_page_text(
    full_text: str, product_names: list
) -> tuple[Optional[str], Optional[float]]:
    """
    Busca el producto en el texto plano de la pagina.
    Maneja: nombres con ®/©, precios en linea siguiente, $XX.XX y $ XX.XX
    """
    lines = [l.strip() for l in full_text.split('\n') if l.strip()]

    for i, line in enumerate(lines):
        clean_line = re.sub(r'[®©™]', '', line).strip()
        for name in product_names:
            clean_name = re.sub(r'[®©™]', '', name).strip()
            if clean_name.lower() in clean_line.lower():
                # Buscar precio en las 3 lineas siguientes (incluyendo la actual)
                window = lines[i:min(i + 4, len(lines))]
                for wline in window:
                    m = re.search(r'\$\s*([\d,]+\.?\d*)', wline)
                    if m:
                        price = float(m.group(1).replace(',', ''))
                        if 5 < price < 5000:
                            return name, price
    return None, None


def extract_price_from_page_text_by_product_id(
    full_text: str, product_id: str
) -> tuple[Optional[str], Optional[float]]:
    """Extracción más robusta por keywords para fast_food en Rappi."""
    keyword_map = {
        "big_mac": {
            "must": ["big", "mac"],
            "avoid": ["mc trio", "combo", "doble", "grand"],
            "min": 40,
            "max": 300,
        },
        "nuggets_10": {
            "must_any": ["nuggets", "mcnuggets"],
            "must_one_of": ["10", "10p", "10 p", "10pz", "10 pz", "10 piezas"],
            "avoid": ["6", "20", "40", "combo"],
            "min": 40,
            "max": 350,
        },
    }
    rules = keyword_map.get(product_id)
    if not rules:
        return None, None

    lines = [line.strip() for line in full_text.split("\n") if line.strip()]
    for index, line in enumerate(lines):
        normalized = re.sub(r"[®©™]", "", line).lower()

        if product_id == "big_mac":
            has_match = all(token in normalized for token in rules["must"])
        else:
            has_main = any(token in normalized for token in rules["must_any"])
            has_qty = any(token in normalized for token in rules["must_one_of"])
            has_match = has_main and has_qty

        if not has_match:
            continue
        if any(token in normalized for token in rules["avoid"]):
            continue

        window = lines[index:min(index + 5, len(lines))]
        for candidate in window:
            match = re.search(r"\$\s*([\d,]+\.?\d*)", candidate)
            if not match:
                continue
            price = float(match.group(1).replace(",", ""))
            if rules["min"] <= price <= rules["max"]:
                return line, price

    return None, None


def extract_delivery_info(
    text: str
) -> tuple[Optional[float], Optional[str], Optional[int], Optional[int]]:
    """
    Extrae delivery fee y tiempo de entrega del texto del header del restaurante.
    """
    lines = [l.strip() for l in text.split('\n') if l.strip()]
    delivery_fee = None
    time_display = None
    time_min = None
    time_max = None

    for line in lines[:40]:
        # Tiempo de entrega
        if not time_display:
            m = re.search(r'(\d+)\s*[-–]\s*(\d+)\s*min', line, re.I)
            if m:
                time_min, time_max = int(m.group(1)), int(m.group(2))
                time_display = f"{time_min}-{time_max} min"
                continue
            m2 = re.search(r'(\d+)\s*min', line, re.I)
            if m2:
                time_min = time_max = int(m2.group(1))
                time_display = f"{time_min} min"

        # Delivery fee
        if delivery_fee is None:
            if re.search(
                r'env[íi]o\s*gratis|gratis.*env[íi]o|free.*delivery',
                line, re.I
            ):
                delivery_fee = 0.0
            elif any(
                k in line.lower()
                for k in ['envío', 'envio', 'delivery', 'shipping', 'costo de env']
            ):
                m = re.search(r'\$\s*([\d,]+\.?\d*)', line)
                if m:
                    fee = float(m.group(1).replace(',', ''))
                    if 0 <= fee < 200:
                        delivery_fee = fee

    return delivery_fee, time_display, time_min, time_max


def extract_service_fee(text: str) -> Optional[float]:
    """Extrae comisión/tarifa de servicio cuando esté visible en la página."""
    lines = [l.strip() for l in text.split('\n') if l.strip()]
    for line in lines[:120]:
        lower = line.lower()
        if any(token in lower for token in ["tarifa de servicio", "service fee", "comisión", "comision"]):
            match = re.search(r'\$\s*([\d,]+\.?\d*)', line)
            if match:
                value = float(match.group(1).replace(',', ''))
                if 0 <= value < 200:
                    return value
    return None


def extract_retail_price_from_page_text(
    full_text: str, product_id: str
) -> tuple[Optional[str], Optional[float]]:
    rules = {
        "coca_cola_500": {
            "must_all": ["coca", "500"],
            "avoid": ["600", "355", "1.35", "1.5l", "2 l", "2l", "3l", "pack", "combo"],
            "min": 5,
            "max": 220,
        },
        "leche_1lt": {
            "must_any": ["leche"],
            "must_one": ["1l", "1 l", "1lt", "1 lt", "1 litro"],
            "avoid": ["deslactosada", "en polvo", "evaporada"],
            "min": 10,
            "max": 120,
        },
        "ibuprofeno_400mg": {
            "must_any": ["ibuprofeno"],
            "must_one": ["400", "400mg", "400 mg"],
            "avoid": ["gel", "suspension", "suspensión", "jarabe", "800"],
            "min": 10,
            "max": 300,
        },
        "alcohol_etilico": {
            "must_any": ["alcohol"],
            "must_one": ["etil", "etilico", "etílico", "70"],
            "avoid": ["toallitas", "gel antibacterial"],
            "min": 10,
            "max": 250,
        },
    }
    rule = rules.get(product_id)
    if not rule:
        return None, None

    lines = [line.strip() for line in full_text.split("\n") if line.strip()]
    for index, line in enumerate(lines):
        normalized = re.sub(r"[®©™]", "", line).lower()

        must_all = rule.get("must_all")
        if must_all and not all(token in normalized for token in must_all):
            continue

        must_any = rule.get("must_any")
        if must_any and not any(token in normalized for token in must_any):
            continue

        must_one = rule.get("must_one")
        if must_one and not any(token in normalized for token in must_one):
            continue

        if any(token in normalized for token in rule.get("avoid", [])):
            continue

        window = lines[index:min(index + 5, len(lines))]
        for candidate in window:
            match = re.search(r'\$\s*([\d,]+\.?\d*)', candidate)
            if not match:
                continue
            price = float(match.group(1).replace(',', ''))
            if rule["min"] <= price <= rule["max"]:
                return line, price

    return None, None


# ─────────────────────────────────────────────────────────────────────────────

class RappiScraper(BaseScraper):
    platform_name = "rappi"

    def __init__(self, run_id: str, writer):
        super().__init__(run_id, writer)
        self._mcd_store_url_by_address: dict[str, str] = {}
        self._mcd_snapshot_by_address: dict[str, dict] = {}

    @staticmethod
    def _normalize_text(text: str) -> str:
        lowered = text.lower()
        replacements = {
            "á": "a", "é": "e", "í": "i", "ó": "o", "ú": "u", "ñ": "n"
        }
        for source, target in replacements.items():
            lowered = lowered.replace(source, target)
        return lowered

    def _address_city_hints(self, address: Address) -> tuple[list[str], list[str]]:
        normalized_city = self._normalize_text(address.city)
        normalized_street = self._normalize_text(address.street)

        if "ciudad de mexico" in normalized_city:
            include = ["cdmx", "ciudad de mexico", "polanco", "masaryk", "reforma", "iztapalapa"]
            exclude = ["chihuahua", "monterrey", "guadalajara", "queretaro", "zapopan", "puebla"]
            return include, exclude
        if "guadalajara" in normalized_city:
            include = ["guadalajara", "zapopan", "jalisco"]
            exclude = ["chihuahua", "monterrey", "cdmx", "ciudad de mexico", "queretaro"]
            return include, exclude
        if "monterrey" in normalized_city:
            include = ["monterrey", "nuevo leon", "san pedro"]
            exclude = ["chihuahua", "guadalajara", "cdmx", "ciudad de mexico", "queretaro"]
            return include, exclude
        if "queretaro" in normalized_city:
            include = ["queretaro", "qro"]
            exclude = ["chihuahua", "monterrey", "guadalajara", "cdmx", "ciudad de mexico"]
            return include, exclude

        dynamic_hint = normalized_street.split(",")[-1].strip()
        include = [dynamic_hint] if dynamic_hint else []
        exclude = ["chihuahua", "monterrey", "guadalajara", "cdmx", "ciudad de mexico"]
        return include, exclude

    async def _ensure_mcd_menu_page(self, page: Page, address: Address) -> bool:
        """Si cae en la landing de cadena, intenta abrir un local con menú."""
        try:
            text = await page.inner_text("body")
            price_count = len(re.findall(r'\$\s*\d+', text))
            if price_count >= 3 and "/restaurantes/" in page.url and "/delivery/" not in page.url:
                self._mcd_store_url_by_address[address.id] = page.url
                return True
        except Exception:
            pass

        if "/delivery/" not in page.url:
            return False

        logger.info("[rappi] En landing de cadena; intentando abrir un local")
        include_hints, exclude_hints = self._address_city_hints(address)

        selectors = [
            'a[href*="/restaurantes/"]:has-text("McDonald")',
            'a[href*="/restaurantes/"]',
            '[class*="store"] a[href*="/restaurantes/"]',
            '[class*="restaurant"] a[href*="/restaurantes/"]',
        ]
        for selector in selectors:
            try:
                elements = await page.query_selector_all(selector)
                for element in elements:
                    href = (await element.get_attribute("href")) or ""
                    card_text = self._normalize_text((await element.inner_text() or "") + " " + href)
                    if "/delivery/" in href:
                        continue
                    if "/restaurantes/" not in href:
                        continue
                    if any(h in card_text for h in exclude_hints):
                        continue
                    if include_hints and not any(h in card_text for h in include_hints):
                        continue
                    await element.click()
                    await random_delay(3, 5)
                    logger.info(f"[rappi] Local abierto desde landing: {page.url}")
                    if "/restaurantes/" in page.url and "/delivery/" not in page.url:
                        self._mcd_store_url_by_address[address.id] = page.url
                    return True
            except Exception:
                continue

        return False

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
                result = await self._scrape_mcdonalds_product(
                    page, address, product_id, product_config, result
                )
            else:
                result = await self._scrape_retail_product(
                    page, address, product_id, product_config, result
                )
        finally:
            await page.close()
        return result

    async def _navigate_to_mcdonalds_from_dom(self, page: Page, address: Address) -> bool:
        """Entra a McDonald's usando solo navegación por DOM (sin URLs fijas)."""
        await page.goto(RAPPI_BASE, timeout=30000, wait_until="domcontentloaded")
        await random_delay(2, 3)

        entered = await self._enter_address(page, address)
        logger.info(f"[rappi] Dirección ingresada: {entered} | URL: {page.url}")

        search_selectors = [
            'input[placeholder*="Buscar"]',
            'input[placeholder*="restaurantes"]',
            'input[placeholder*="Comida"]',
            'input[type="search"]',
            '[class*="search"] input',
            '[class*="Search"] input',
        ]

        searched = False
        for sel in search_selectors:
            try:
                el = await page.wait_for_selector(sel, timeout=5000)
                if el and await el.is_visible():
                    await el.click()
                    await random_delay(0.4, 0.8)
                    await el.fill("")
                    await el.type("McDonald's", delay=60)
                    await page.keyboard.press("Enter")
                    await random_delay(3, 5)
                    searched = True
                    logger.info(f"[rappi] Búsqueda McDonald's con selector: {sel}")
                    break
            except Exception:
                continue

        if not searched:
            logger.warning("[rappi] No se encontró barra de búsqueda")
            return False

        result_selectors = [
            'a[href*="mcdonald"]',
            '[class*="restaurant"]:has-text("McDonald")',
            '[class*="store"]:has-text("McDonald")',
            '[class*="card"]:has-text("McDonald")',
            'h3:has-text("McDonald")',
            'h2:has-text("McDonald")',
        ]
        for sel in result_selectors:
            try:
                el = await page.wait_for_selector(sel, timeout=7000)
                if el and await el.is_visible():
                    await el.click()
                    await random_delay(3, 5)
                    logger.info(f"[rappi] Entró a McDonald's via: {sel} | URL: {page.url}")
                    return True
            except Exception:
                continue

        try:
            links = await page.query_selector_all("a")
            for link in links:
                try:
                    href = (await link.get_attribute("href")) or ""
                    text = (await link.inner_text() or "").strip()
                    if "mcdonald" in href.lower() or "mcdonald" in text.lower():
                        await link.click()
                        await random_delay(3, 5)
                        logger.info(f"[rappi] McDonald's fallback | URL: {page.url}")
                        return True
                except Exception:
                    continue
        except Exception:
            pass

        logger.warning(f"[rappi] No se pudo abrir McDonald's desde resultados | URL: {page.url}")
        return False

    async def _enter_address(self, page: Page, address: Address) -> bool:
        """
        Ingresa la direccion en el input visible de la pagina.
        Retorna True si logro seleccionar una sugerencia.
        """
        # En muchos flujos de Rappi primero hay que abrir el modal de ubicación
        for trigger_sel in [
            'button:has-text("Ingresa tu dirección")',
            'button:has-text("Agregar dirección")',
            'button:has-text("Cambiar")',
            '[data-qa="address-input-button"]',
            '[class*="address"] button',
        ]:
            try:
                trigger = await page.wait_for_selector(trigger_sel, timeout=1800)
                if trigger and await trigger.is_visible():
                    await trigger.click()
                    await random_delay(0.5, 1)
                    break
            except Exception:
                continue

        input_selector = (
            'input[placeholder*="recibir tu pedido"], '
            'input[placeholder*="Dónde quieres"], '
            'input[placeholder*="Donde quieres"], '
            'input[placeholder*="direccion"], '
            'input[placeholder*="dirección"], '
            'input[placeholder*="Escribe tu dirección"], '
            'input[placeholder*="ubicación"], '
            'input[placeholder*="Buscar dirección"], '
            'input[aria-label*="dirección"], '
            'input[aria-label*="direccion"]'
        )
        try:
            el = await page.wait_for_selector(input_selector, timeout=6000)
            if not el or not await el.is_visible():
                return False

            await el.click()
            await random_delay(0.5, 1)
            await el.fill("")
            await el.type(address.street, delay=70)
            await random_delay(2.5, 3.5)

            # Seleccionar primera sugerencia del autocomplete
            for sel in [
                ".pac-item",                    # Google Places
                '[class*="pac-item"]',
                '[role="option"]',
                '[role="listbox"] li',
                '[class*="suggestion"]',
                '[class*="autocomplete"] li',
            ]:
                try:
                    sug = await page.wait_for_selector(sel, timeout=4000)
                    if sug and await sug.is_visible():
                        txt = (await sug.inner_text())[:60]
                        logger.info(f"[rappi] Sugerencia: '{txt}'")
                        await sug.click()
                        await random_delay(3, 5)
                        return True
                except Exception:
                    continue

            # Sin sugerencias visibles: Enter y, si hay CTA de confirmar, clic
            await page.keyboard.press("Enter")
            for confirm_sel in [
                'button:has-text("Confirmar")',
                'button:has-text("Guardar")',
                'button:has-text("Usar esta dirección")',
                'button:has-text("Continuar")',
            ]:
                try:
                    cta = await page.wait_for_selector(confirm_sel, timeout=1500)
                    if cta and await cta.is_visible():
                        await cta.click()
                        break
                except Exception:
                    continue
            await random_delay(3, 4)
            return True

        except Exception as e:
            logger.debug(f"[rappi] No se encontro input de direccion: {e}")
            return False

    async def _wait_for_menu(self, page: Page, timeout_s: int = 20) -> bool:
        """
        Espera hasta que aparezca al menos un precio en la pagina.
        Esto indica que el menu cargo correctamente.
        """
        logger.info("[rappi] Esperando que cargue el menu...")
        for _ in range(timeout_s // 2):
            await asyncio.sleep(2)
            text = await page.inner_text("body")
            # Buscar al menos 3 precios (señal de que hay productos cargados)
            prices = re.findall(r'\$\s*\d+', text)
            if len(prices) >= 3:
                logger.info(f"[rappi] Menu cargado ({len(prices)} precios detectados)")
                return True
        logger.warning("[rappi] Timeout esperando el menu")
        return False

    async def _scrape_mcdonalds_product(
        self, page: Page, address: Address,
        product_id: str, product_config: dict,
        result: ScrapedProduct
    ) -> ScrapedProduct:

        try:
            snapshot = self._mcd_snapshot_by_address.get(address.id)
            menu_loaded = True

            if snapshot:
                full_text = snapshot.get("full_text", "")
                result.store_name = snapshot.get("store_name", "McDonald's")
                result.store_available = True
                result.delivery_fee = snapshot.get("delivery_fee")
                result.delivery_time_display = snapshot.get("delivery_time_display", "")
                result.delivery_time_min = snapshot.get("delivery_time_min")
                result.delivery_time_max = snapshot.get("delivery_time_max")
                result.service_fee = snapshot.get("service_fee")
                result.discount_active = snapshot.get("discount_active", False)
                result.discount_description = snapshot.get("discount_description", "")
                result.discount_amount = snapshot.get("discount_amount")
                result.free_delivery_promo = snapshot.get("free_delivery_promo", False)
                result.screenshot_path = snapshot.get("screenshot_path", "")
            else:
                cached_store_url = self._mcd_store_url_by_address.get(address.id)
                if cached_store_url:
                    logger.info(f"[rappi] Reutilizando local McDonald's: {cached_store_url}")
                    await page.goto(cached_store_url, timeout=30000, wait_until="domcontentloaded")
                    await random_delay(2, 3)
                else:
                    reached = await self._navigate_to_mcdonalds_from_dom(page, address)
                    if not reached:
                        result.scrape_status = "partial"
                        result.error_notes = f"No se pudo abrir McDonald's desde el DOM. URL: {page.url}"
                        ss_fail = self._build_screenshot_path(address.id, product_id, "mcd_not_found")
                        await safe_screenshot(page, ss_fail, full_page=True)
                        result.screenshot_path = ss_fail
                        return result

                await self._ensure_mcd_menu_page(page, address)

                ss_init = self._build_screenshot_path(address.id, product_id, "listing")
                await safe_screenshot(page, ss_init)
                result.screenshot_path = ss_init

                ss_after = self._build_screenshot_path(address.id, product_id, "after_address")
                await safe_screenshot(page, ss_after)

                for _ in range(5):
                    await human_scroll(page, steps=2)
                    await random_delay(0.8, 1.2)

                menu_loaded = await self._wait_for_menu(page)

                ss_menu = self._build_screenshot_path(address.id, product_id, "menu")
                await safe_screenshot(page, ss_menu)

                full_text = await page.inner_text("body")

                result.store_name = "McDonald's"
                result.store_available = True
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
                service_fee = extract_service_fee(full_text)
                if service_fee is not None:
                    result.service_fee = service_fee

                await self._extract_discounts(page, result)

                self._mcd_snapshot_by_address[address.id] = {
                    "full_text": full_text,
                    "store_name": result.store_name,
                    "delivery_fee": result.delivery_fee,
                    "delivery_time_display": result.delivery_time_display,
                    "delivery_time_min": result.delivery_time_min,
                    "delivery_time_max": result.delivery_time_max,
                    "service_fee": result.service_fee,
                    "discount_active": result.discount_active,
                    "discount_description": result.discount_description,
                    "discount_amount": result.discount_amount,
                    "free_delivery_promo": result.free_delivery_promo,
                    "screenshot_path": result.screenshot_path,
                }

            # Precio del producto
            product_names = product_config["platform_names"]["rappi"]
            name, price = extract_price_from_page_text(full_text, product_names)
            if not (name and price) and product_id in {"big_mac", "nuggets_10"}:
                name, price = extract_price_from_page_text_by_product_id(full_text, product_id)

            if name and price:
                result.product_name_on_platform = name
                result.product_price = price
                logger.info(f"[rappi] OK '{name}' -> ${price}")

                # Screenshot del producto (captura de pantalla con el precio visible)
                ss_prod = self._build_screenshot_path(address.id, product_id, "product")
                await safe_screenshot(page, ss_prod)
                result.screenshot_path = ss_prod
            else:
                result.scrape_status = "partial"
                result.error_notes = (
                    f"'{product_config['display_name']}' no encontrado. "
                    f"URL: {page.url} | "
                    f"Menu cargado: {menu_loaded} | "
                    f"Precios en pagina: {len(re.findall(r'\\$\\s*\\d+', full_text))}"
                )
                ss_diag = self._build_screenshot_path(address.id, product_id, "diagnostico")
                if not snapshot:
                    await safe_screenshot(page, ss_diag, full_page=True)
                result.screenshot_path = ss_diag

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
                f"[rappi] {address.id}/{product_id}: "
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
            logger.error(f"[rappi] Error: {e}", exc_info=True)

        return result

    async def _scrape_retail_product(
        self, page: Page, address: Address,
        product_id: str, product_config: dict,
        result: ScrapedProduct
    ) -> ScrapedProduct:
        """Retail/Farmacia vía búsqueda en Rappi."""
        try:
            await page.goto(RAPPI_BASE, timeout=25000, wait_until="domcontentloaded")
            await random_delay(2, 4)

            search_query = product_config["platform_names"]["rappi"][0]

            # Buscar en la barra de busqueda
            for sel in [
                'input[placeholder*="Buscar en Rappi"]',
                'input[placeholder*="Comida, restaurantes"]',
                'input[placeholder*="Buscar"]',
            ]:
                try:
                    el = await page.wait_for_selector(sel, timeout=5000)
                    if el and await el.is_visible():
                        await el.click()
                        await el.type(search_query, delay=50)
                        await page.keyboard.press("Enter")
                        await random_delay(3, 5)
                        break
                except Exception:
                    continue

            for _ in range(3):
                await human_scroll(page, steps=2)
                await random_delay(0.5, 1)

            ss_s = self._build_screenshot_path(address.id, product_id, "search")
            await safe_screenshot(page, ss_s)
            result.screenshot_path = ss_s

            full_text = await page.inner_text("body")

            fee, time_d, t_min, t_max = extract_delivery_info(full_text)
            if fee is not None:
                result.delivery_fee = fee
            if time_d:
                result.delivery_time_display = time_d
                result.delivery_time_min = t_min
                result.delivery_time_max = t_max
            service_fee = extract_service_fee(full_text)
            if service_fee is not None:
                result.service_fee = service_fee

            name, price = extract_retail_price_from_page_text(full_text, product_id)
            product_found = bool(name and price)
            if product_found:
                result.product_name_on_platform = name[:100]
                result.product_price = price
                result.store_name = "Rappi Retail"
                result.store_available = True
                logger.info(f"[rappi] {product_id} -> ${price}")
                ss_p = self._build_screenshot_path(address.id, product_id, "product")
                await safe_screenshot(page, ss_p)
                result.screenshot_path = ss_p

            await self._extract_discounts(page, result)
            self._backfill_fees_and_total_from_text(result, full_text)

            if result.product_price is not None and result.total_price is None:
                result.total_price = (
                    result.product_price
                    + (result.delivery_fee or 0)
                    + (result.service_fee or 0)
                    - (result.discount_amount or 0)
                )

            if not product_found:
                result.scrape_status = "partial"
                result.error_notes = f"{product_config['display_name']} no encontrado en Rappi"
                ss_d = self._build_screenshot_path(address.id, product_id, "diagnostico")
                await safe_screenshot(page, ss_d, full_page=True)
                result.screenshot_path = ss_d

        except Exception as e:
            result.scrape_status = "partial"
            result.error_notes = str(e)[:300]
        return result

    async def _extract_discounts(self, page: Page, result: ScrapedProduct):
        try:
            for sel in ['[class*="discount"]', '[class*="Discount"]',
                        '[class*="promo"]', '[class*="Promo"]',
                        '[class*="offer"]', '[class*="badge"]']:
                for el in await page.query_selector_all(sel):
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