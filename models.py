"""
models.py — Modelos de datos del sistema
Decisión: usar dataclasses con tipos explícitos en lugar de dicts sueltos.
Esto garantiza un schema consistente en el CSV y facilita la detección de
campos faltantes durante el desarrollo.
"""

from dataclasses import dataclass, field, asdict
from typing import Optional, List
from datetime import datetime
import csv
import os


@dataclass
class ScrapedProduct:
    """
    Representa un producto scrapeado en una plataforma para una dirección.
    Todos los precios en MXN. None indica que el dato no pudo obtenerse.
    """
    # Metadata de la ejecución
    scrape_timestamp: str = ""          # ISO 8601
    run_id: str = ""                    # UUID de la corrida

    # Identificación
    address_id: str = ""
    city: str = ""
    zone_type: str = ""
    platform: str = ""                  # rappi / ubereats / didi

    # Producto
    canonical_product_id: str = ""      # big_mac / nuggets_10 / coca_cola_500
    canonical_product_name: str = ""
    product_name_on_platform: str = ""  # Nombre exacto como aparece en la app
    category: str = ""                  # fast_food / retail_beverage

    # Restaurante / tienda
    store_name: str = ""
    store_available: Optional[bool] = None  # True=abierto, False=cerrado, None=no encontrado

    # Precios (MXN)
    product_price: Optional[float] = None       # Precio base del producto
    delivery_fee: Optional[float] = None        # Costo de envío antes de descuentos
    service_fee: Optional[float] = None         # Comisión de la plataforma
    total_price: Optional[float] = None         # Lo que realmente paga el usuario

    # Tiempo de entrega
    delivery_time_min: Optional[int] = None     # Minutos mínimos estimados
    delivery_time_max: Optional[int] = None     # Minutos máximos estimados
    delivery_time_display: str = ""             # Texto exacto como lo muestra la app

    # Descuentos / promociones
    discount_active: bool = False
    discount_description: str = ""             # Texto de la promo
    discount_amount: Optional[float] = None    # MXN de descuento si es calculable
    free_delivery_promo: bool = False

    # Evidencia
    screenshot_path: str = ""

    # Control de calidad
    scrape_status: str = "success"     # success / partial / failed
    error_notes: str = ""              # Descripción de qué falló si aplica

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def csv_headers(cls) -> List[str]:
        return list(cls.__dataclass_fields__.keys())


class OutputWriter:
    """
    Maneja la escritura incremental del CSV.
    Decisión: escribir fila por fila (no al final) para no perder datos
    si el scraper se interrumpe a mitad de la corrida.
    """

    def __init__(self, csv_path: str, screenshots_dir: str):
        self.csv_path = csv_path
        self.screenshots_dir = screenshots_dir
        os.makedirs(os.path.dirname(csv_path), exist_ok=True)
        os.makedirs(screenshots_dir, exist_ok=True)
        self._file = None
        self._writer = None
        self._initialized = False

    def __enter__(self):
        self._file = open(self.csv_path, "w", newline="", encoding="utf-8-sig")
        self._writer = csv.DictWriter(
            self._file,
            fieldnames=ScrapedProduct.csv_headers(),
            extrasaction="ignore"
        )
        self._writer.writeheader()
        self._initialized = True
        return self

    def __exit__(self, *args):
        if self._file:
            self._file.flush()
            self._file.close()

    def write(self, product: ScrapedProduct):
        if not self._initialized:
            raise RuntimeError("OutputWriter must be used as context manager")
        self._writer.writerow(product.to_dict())
        self._file.flush()   # Flush inmediato: si crashea, no perdemos datos

    def screenshot_path(self, platform: str, address_id: str, product_id: str, suffix: str = "") -> str:
        """Genera path consistente para screenshots de evidencia."""
        ts = datetime.now().strftime("%Y%m%d_%H%M%S")
        filename = f"{platform}_{address_id}_{product_id}"
        if suffix:
            filename += f"_{suffix}"
        filename += f"_{ts}.png"
        return os.path.join(self.screenshots_dir, filename)
