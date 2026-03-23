"""
config.py — Configuración central del sistema de Competitive Intelligence
Decisión de diseño: centralizar toda la config aquí para que el equipo
pueda ajustar scope, productos y direcciones sin tocar código de scraping.
"""

from dataclasses import dataclass, field
from typing import List, Dict

# ─────────────────────────────────────────────────────────────────────────────
# PRODUCTOS A COMPARAR
# Decisión: usamos 3 productos canónicos con mapeo explícito por plataforma.
# Esto evita comparaciones erróneas por diferencias de nombre.
# ─────────────────────────────────────────────────────────────────────────────

CANONICAL_PRODUCTS = {
    "big_mac": {
        "display_name": "Big Mac",
        "category": "fast_food",
        "restaurant": "McDonald's",
        "platform_names": {
            "rappi":     ["Big Mac", "BigMac"],
            "ubereats":  ["Big Mac", "Big Mac®"],
            "didi":      ["Big Mac", "Big Mac®"],
        }
    },
    "nuggets_10": {
        "display_name": "McNuggets 10 piezas",
        "category": "fast_food",
        "restaurant": "McDonald's",
        "platform_names": {
            "rappi":     ["McNuggets 10 piezas", "Nuggets 10 Pzas", "10 McNuggets"],
            "ubereats":  ["Chicken McNuggets® 10 piezas", "10 Piezas McNuggets", "McNuggets 10"],
            "didi":      ["McNuggets 10 piezas", "Nuggets 10 piezas"],
        }
    },
    "mcflurry": {
        "display_name": "McFlurry",
        "category": "fast_food",
        "restaurant": "McDonald's",
        "platform_names": {
            "rappi":     ["McFlurry", "McFlurry Oreo", "Mc Flurry"],
            "ubereats":  ["McFlurry", "McFlurry®", "Mc Flurry"],
            "didi":      ["McFlurry", "McFlurry Oreo", "Mc Flurry"],
        }
    },
    "coca_cola_500": {
        "display_name": "Coca-Cola 500ml",
        "category": "retail_beverage",
        "restaurant": None,
        "platform_names": {
            "rappi":     ["Coca-Cola 500ml", "Coca-Cola 500 ml", "Coca Cola 500ml"],
            "ubereats":  ["Coca-Cola 500ml", "Coca Cola® 500ml"],
            "didi":      ["Coca-Cola 500ml", "Coca Cola 500ml"],
        }
    },
    "leche_1lt": {
        "display_name": "Leche 1 lt",
        "category": "retail_grocery",
        "restaurant": None,
        "platform_names": {
            "rappi":     ["Leche 1 lt", "Leche 1L", "Leche 1 litro"],
            "ubereats":  ["Leche 1 lt", "Leche 1L", "Leche 1 litro"],
            "didi":      ["Leche 1 lt", "Leche 1L", "Leche 1 litro"],
        }
    },
    "ibuprofeno_400mg": {
        "display_name": "Ibuprofeno 400mg",
        "category": "pharmacy",
        "restaurant": None,
        "platform_names": {
            "rappi":     ["Ibuprofeno 400mg", "Ibuprofeno 400 mg"],
            "ubereats":  ["Ibuprofeno 400mg", "Ibuprofeno 400 mg"],
            "didi":      ["Ibuprofeno 400mg", "Ibuprofeno 400 mg"],
        }
    },
    "alcohol_etilico": {
        "display_name": "Alcohol etílico",
        "category": "pharmacy",
        "restaurant": None,
        "platform_names": {
            "rappi":     ["Alcohol etílico", "Alcohol etilico", "Alcohol 70"],
            "ubereats":  ["Alcohol etílico", "Alcohol etilico", "Alcohol 70"],
            "didi":      ["Alcohol etílico", "Alcohol etilico", "Alcohol 70"],
        }
    },
}

# ─────────────────────────────────────────────────────────────────────────────
# DIRECCIONES (20 estratégicas de México)
# Cobertura: zonas premium, periferia densa y ciudades clave del país para
# benchmarking competitivo multi-región.
# ─────────────────────────────────────────────────────────────────────────────

@dataclass
class Address:
    id: str
    city: str
    zone_type: str          # centro_alto / periferia_medio / ciudad_media
    street: str
    lat: float
    lng: float
    notes: str = ""

ADDRESSES: List[Address] = [
    Address(
        id="cdmx_centro",
        city="Ciudad de México",
        zone_type="centro_alto",
        street="Av. Presidente Masaryk 61, Polanco, CDMX",
        lat=19.4326,
        lng=-99.1932,
        notes="Zona premium. Alta densidad de restaurantes. NSE A/B. "
              "Referencia baseline competitivo."
    ),
    Address(
        id="cdmx_periferia",
        city="Ciudad de México",
        zone_type="periferia_medio",
        street="Av. Tláhuac 3900, Iztapalapa, CDMX",
        lat=19.3467,
        lng=-99.0671,
        notes="Zona de expansión. NSE C/D. Crítico para medir competitividad "
              "en zonas donde Rappi compite con apps locales."
    ),
    Address(
        id="guadalajara",
        city="Guadalajara",
        zone_type="centro_alto",
        street="Av. Patria 700, Zapopan, Guadalajara",
        lat=20.6596,
        lng=-103.4296,
        notes="2ª ciudad del país. NSE B/C. Evaluar si el pricing difiere "
              "vs CDMX en mismos restaurantes."
    ),
    Address(
        id="monterrey",
        city="Monterrey",
        zone_type="centro_alto",
        street="Av. Garza Sada 2501, Monterrey, NL",
        lat=25.6866,
        lng=-100.3161,
        notes="Norte. NSE A/B. Alta penetración de Uber Eats. "
              "Benchmarking clave para fees."
    ),
    Address(
        id="queretaro",
        city="Querétaro",
        zone_type="ciudad_media",
        street="Av. Constituyentes 20, Querétaro, QRO",
        lat=20.5888,
        lng=-100.3899,
        notes="Ciudad media en expansión. Mix NSE B/C. "
              "Representativo del crecimiento regional de Rappi."
    ),
    Address(
        id="cdmx_santa_fe",
        city="Ciudad de México",
        zone_type="centro_alto",
        street="Av. Vasco de Quiroga 3800, Santa Fe, CDMX",
        lat=19.3619,
        lng=-99.2728,
        notes="Corredor corporativo premium. Alto ticket y alta frecuencia."
    ),
    Address(
        id="cdmx_coyoacan",
        city="Ciudad de México",
        zone_type="ciudad_media",
        street="Av. Universidad 1000, Coyoacán, CDMX",
        lat=19.3494,
        lng=-99.1625,
        notes="Zona mixta residencial-estudiantil para sensibilidad de precios."
    ),
    Address(
        id="edomex_naucalpan",
        city="Naucalpan",
        zone_type="periferia_medio",
        street="Av. Lomas Verdes 1200, Naucalpan, EDOMEX",
        lat=19.4957,
        lng=-99.2392,
        notes="Periferia metropolitana de alta demanda y competencia de fees."
    ),
    Address(
        id="puebla_angelopolis",
        city="Puebla",
        zone_type="centro_alto",
        street="Blvd. del Niño Poblano 2510, Puebla, PUE",
        lat=19.0269,
        lng=-98.2420,
        notes="Macrozona premium de Puebla con alto uso de delivery."
    ),
    Address(
        id="toluca_centro",
        city="Toluca",
        zone_type="ciudad_media",
        street="Paseo Tollocan 600, Toluca, EDOMEX",
        lat=19.2826,
        lng=-99.6557,
        notes="Mercado de ciudad intermedia para contraste CDMX-Valle de México."
    ),
    Address(
        id="leon_centro",
        city="León",
        zone_type="ciudad_media",
        street="Blvd. Adolfo López Mateos 1902, León, GTO",
        lat=21.1226,
        lng=-101.6840,
        notes="Bajío industrial con crecimiento consistente en apps de delivery."
    ),
    Address(
        id="san_luis_potosi",
        city="San Luis Potosí",
        zone_type="ciudad_media",
        street="Av. Salvador Nava 3125, San Luis Potosí, SLP",
        lat=22.1565,
        lng=-100.9855,
        notes="Nodo logístico del Bajío para evaluar estructura de tarifas."
    ),
    Address(
        id="aguascalientes_norte",
        city="Aguascalientes",
        zone_type="ciudad_media",
        street="Blvd. a Zacatecas 849, Aguascalientes, AGS",
        lat=21.9153,
        lng=-102.2916,
        notes="Ciudad compacta con tiempos de entrega usualmente competitivos."
    ),
    Address(
        id="merida_norte",
        city="Mérida",
        zone_type="centro_alto",
        street="Calle 60 346, Mérida, YUC",
        lat=20.9754,
        lng=-89.6169,
        notes="Sureste premium con patrones de demanda distintos al centro del país."
    ),
    Address(
        id="cancun_hotelera",
        city="Cancún",
        zone_type="centro_alto",
        street="Blvd. Kukulcán Km 12.5, Cancún, QROO",
        lat=21.1216,
        lng=-86.7520,
        notes="Demanda turística y picos horarios; útil para estrés operativo."
    ),
    Address(
        id="tijuana_zona_rio",
        city="Tijuana",
        zone_type="centro_alto",
        street="Paseo de los Héroes 10000, Tijuana, BC",
        lat=32.5149,
        lng=-117.0382,
        notes="Plaza frontera de alto volumen y fuerte competencia digital."
    ),
    Address(
        id="mexicali_centro",
        city="Mexicali",
        zone_type="ciudad_media",
        street="Calz. Independencia 1200, Mexicali, BC",
        lat=32.6245,
        lng=-115.4523,
        notes="Mercado norteño para observar dispersión de fees fuera de MTY."
    ),
    Address(
        id="chihuahua_norte",
        city="Chihuahua",
        zone_type="ciudad_media",
        street="Perif. de la Juventud 6100, Chihuahua, CHIH",
        lat=28.6700,
        lng=-106.0889,
        notes="Ciudad extensa; sensible a distancias y tiempos de entrega."
    ),
    Address(
        id="hermosillo_colosio",
        city="Hermosillo",
        zone_type="ciudad_media",
        street="Blvd. Luis Donaldo Colosio 400, Hermosillo, SON",
        lat=29.0729,
        lng=-110.9559,
        notes="Noroeste con densidad media; benchmark de cobertura comercial."
    ),
    Address(
        id="culiacan_tres_rios",
        city="Culiacán",
        zone_type="ciudad_media",
        street="Blvd. Enrique Sánchez Alonso 2249, Culiacán, SIN",
        lat=24.7994,
        lng=-107.3940,
        notes="Zona urbana dinámica para comparar surtido y promociones."
    ),
]

# ─────────────────────────────────────────────────────────────────────────────
# PLATAFORMAS
# ─────────────────────────────────────────────────────────────────────────────

PLATFORMS = ["rappi", "ubereats", "didi"]

# ─────────────────────────────────────────────────────────────────────────────
# PARÁMETROS DE SCRAPING
# Decisión: delays conservadores para no saturar servidores (ética + evitar bans)
# ─────────────────────────────────────────────────────────────────────────────

SCRAPING_CONFIG = {
    "min_delay_seconds": 3.0,       # Entre acciones dentro de una misma página
    "max_delay_seconds": 7.0,       # Variación aleatoria para parecer humano
    "between_requests_seconds": 5.0,# Entre plataformas / direcciones
    "page_load_timeout_ms": 30_000, # Timeout de carga de página
    "retry_attempts": 3,            # Reintentos ante error temporal
    "retry_delay_seconds": 10.0,    # Espera entre reintentos
    "headless": True,               # False para debug visual
    "browser_engine": "chromium",  # chromium / webkit / firefox
    "manual_login_confirmation": False,  # En headful: espera Enter tras login manual
    "didi_login_wait_seconds": 180,  # Espera para login manual auto-detect en DiDi
    "screenshot_on_error": True,    # Captura screenshot si falla un paso
    "viewport_width": 1366,
    "viewport_height": 768,
}

# ─────────────────────────────────────────────────────────────────────────────
# OUTPUT
# ─────────────────────────────────────────────────────────────────────────────

OUTPUT_CONFIG = {
    "csv_path": "output/competitive_data.csv",
    "screenshots_dir": "output/screenshots",
    "log_path": "output/scraping.log",
    "csv_encoding": "utf-8-sig", 
}
