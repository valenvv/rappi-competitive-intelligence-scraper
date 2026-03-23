# Rappi Competitive Intelligence System

> Sistema automatizado de scraping para monitorear precios, tiempos de entrega y promociones de **Rappi vs Uber Eats vs DiDi Food** en México, con un dashboard interactivo y generación de insights accionables.

**Rol:** AI / Data Engineer — Proceso de selección Rappi  
**Cobertura real:** 22 direcciones · 3 plataformas · 7 productos · 17 ciudades  
**Registros obtenidos:** 340 filas · 82.9% success rate  
**Output:** CSV estructurado + screenshots de evidencia + log detallado + dashboard Streamlit

---

## Índice

1. [Arquitectura del sistema](#arquitectura-del-sistema)
2. [Scope y decisiones de diseño](#scope-y-decisiones-de-diseño)
3. [Cobertura geográfica](#cobertura-geográfica)
4. [Productos rastreados](#productos-rastreados)
5. [Setup e instalación](#setup-e-instalación)
6. [Uso del scraper](#uso-del-scraper)
7. [Dashboard interactivo](#dashboard-interactivo)
8. [Estructura del output](#estructura-del-output)
9. [Resultados obtenidos](#resultados-obtenidos)
10. [Limitaciones conocidas](#limitaciones-conocidas)
11. [Consideraciones éticas](#consideraciones-éticas)

---

## Arquitectura del sistema

```
scraper_orchestrator.py        ← Punto de entrada CLI con flags completos
├── config.py                  ← Configuración central (productos, direcciones, params)
├── models.py                  ← Modelos de datos + escritura incremental de CSV
├── scrapers/
│   ├── base_scraper.py        ← Clase base: retry logic, lifecycle de browser, fee inference
│   ├── rappi_scraper.py       ← Scraper Rappi MX (Playwright + DOM navigation)
│   ├── ubereats_scraper.py    ← Scraper Uber Eats MX (Playwright + SPA handling)
│   └── didi_scraper.py        ← Scraper DiDi Food MX (anti-bot, localStorage injection)
├── utils/
│   └── anti_detection.py      ← Stealth: UA rotation, delays, screenshot utils, parsers
├── generate_demo_data.py      ← Generador de datos de demo/backup para presentación
└── dashboard_streamlit.py     ← Dashboard interactivo + integración Gemini AI
```

### Decisiones técnicas

| Decisión | Alternativas consideradas | Motivo |
|----------|--------------------------|--------|
| **Playwright** sobre Selenium | Requests, Scrapy | Las 3 plataformas son SPAs que requieren JS real |
| **Scrapers modulares** por plataforma | Scraper genérico | Navegación y DOM radicalmente distintos; aislamiento reduce fallos cruzados |
| **CSV incremental** (flush por fila) | JSON al final | Si falla a mitad de una corrida, los datos ya scrapeados se preservan |
| **Ejecución secuencial** por defecto | Paralela | Menor riesgo de ban; respeta rate limits por IP |
| **Snapshot caching** por dirección | Re-navegar por producto | Un solo browser session por restaurante; reduce tiempo y detección |
| **Retry con backoff exponencial** | Sin retry | El scraping falla. Este diseño lo asume desde el inicio |
| **Anti-detección** (UA rotation, delays, init scripts) | Sin stealth | Rotación de UA + delays humanos + ocultar `navigator.webdriver` reduce bloqueos |
| **`generate_demo_data.py`** como plan B | Depender del live scraping | Las demos en vivo son riesgosas; los datos pre-scrapeados garantizan una presentación exitosa |

---

## Scope y decisiones de diseño

### ¿Por qué 5 direcciones activas en lugar de las 22 configuradas?

El principio del caso es claro: *"mejor 5 direcciones bien scrapeadas que 50 a medias"*. El sistema tiene **20 direcciones configuradas** con justificación NSE y estratégica, pero la corrida principal se ejecutó sobre un subconjunto representativo para garantizar calidad de datos, no solo volumen.

El scope configurado permite escalar fácilmente:
```bash
# Corrida sobre las 20 direcciones completas (puede tomar 2-4 horas)
python scraper_orchestrator.py --addresses all
```

### ¿Por qué McDonald's como restaurante de referencia?

- Presencia **en las 3 plataformas** con el mismo menú base
- Productos **estandarizados y comparables** (Big Mac, McNuggets, McFlurry)
- Permite detectar diferencias de precio inter-plataforma para el **mismo producto exacto**
- Elimina el sesgo de comparar productos distintos con nombres similares

### ¿Por qué 3 verticales?

Se scrapearon **fast food, retail (bebidas/lácteos) y farmacia** para cubrir el bonus solicitado y porque los patrones de pricing difieren significativamente entre verticales. DiDi Food está limitado a fast food (ver Limitaciones).

---

## Cobertura geográfica

20 direcciones configuradas en `config.py`, seleccionadas para cubrir variabilidad de NSE, tamaño de ciudad y región geográfica:

| ID | Ciudad | Tipo de zona | Justificación estratégica |
|----|--------|--------------|--------------------------|
| `cdmx_centro` | CDMX | NSE A/B — Polanco | Baseline premium; alta densidad competitiva |
| `cdmx_periferia` | CDMX | NSE C/D — Iztapalapa | Zona de expansión; pricing diferencial clave |
| `cdmx_santa_fe` | CDMX | NSE A/B — Santa Fe | Corredor corporativo; alto ticket |
| `cdmx_coyoacan` | CDMX | Mixta — Coyoacán | Residencial-estudiantil; sensibilidad a precio |
| `guadalajara` | Guadalajara | NSE B/C — Zapopan | 2ª ciudad; benchmark regional |
| `monterrey` | Monterrey | NSE A/B — Tecnológico | Alta penetración Uber Eats; fees benchmark |
| `queretaro` | Querétaro | Ciudad media | Ciudad en expansión; crecimiento regional |
| `edomex_naucalpan` | Naucalpan | Periferia metropolitana | Alta demanda; competencia de fees |
| `puebla_angelopolis` | Puebla | NSE A/B | Macrozona premium; alto uso de delivery |
| `toluca_centro` | Toluca | Ciudad media | Contraste CDMX-Valle de México |
| `leon_centro` | León | Ciudad media | Bajío industrial; crecimiento consistente |
| `san_luis_potosi` | San Luis Potosí | Ciudad media | Nodo logístico del Bajío |
| `aguascalientes_norte` | Aguascalientes | Ciudad media | Ciudad compacta; ETAs competitivos |
| `merida_norte` | Mérida | NSE A/B | Sureste premium; patrones distintos al centro |
| `cancun_hotelera` | Cancún | Turística | Demanda turística; picos horarios |
| `tijuana_zona_rio` | Tijuana | NSE A/B | Frontera; alta competencia digital |
| `mexicali_centro` | Mexicali | Ciudad media | Norte fuera de MTY; dispersión de fees |
| `chihuahua_norte` | Chihuahua | Ciudad media | Ciudad extensa; sensible a distancias |
| `hermosillo_colosio` | Hermosillo | Ciudad media | Noroeste; benchmark de cobertura |
| `culiacan_tres_rios` | Culiacán | Ciudad media | Zona urbana dinámica; variedad de promos |

---

## Productos rastreados

### Fast Food (McDonald's) — en las 3 plataformas

| ID | Producto | Categoría | Rango de precio observado |
|----|----------|-----------|--------------------------|
| `big_mac` | Big Mac | fast_food | $103–$230 MXN (varía por plataforma) |
| `nuggets_10` | McNuggets 10 piezas | fast_food | ~$100–$200 MXN |
| `mcflurry` | McFlurry | fast_food | ~$60–$170 MXN |

### Retail — Rappi y Uber Eats

| ID | Producto | Categoría |
|----|----------|-----------|
| `coca_cola_500` | Coca-Cola 500ml | retail_beverage |
| `leche_1lt` | Leche 1 litro | retail_grocery |

### Farmacia — Rappi y Uber Eats

| ID | Producto | Categoría |
|----|----------|-----------|
| `ibuprofeno_400mg` | Ibuprofeno 400mg | pharmacy |
| `alcohol_etilico` | Alcohol etílico 70% | pharmacy |

> **Nota:** DiDi Food solo tiene categoría restaurantes vía web (sin retail ni farmacia). Ver [Limitaciones](#limitaciones-conocidas).

---

## Setup e instalación

### Prerrequisitos

- Python 3.11+
- ~500MB disco (Playwright descarga Chromium)

### Instalación

```bash
# 1. Clonar el repositorio
git clone <repo-url>
cd rappi-scraper

# 2. Crear entorno virtual (recomendado)
python -m venv venv
source venv/bin/activate        # Linux/Mac
# venv\Scripts\activate         # Windows

# 3. Instalar dependencias Python
pip install -r requirements.txt

# 4. Instalar browser de Playwright
playwright install chromium

# 5. Verificar instalación
python scraper_orchestrator.py --dry-run
```

### Variables de entorno (opcional)

Copiar `.env.example` y configurar:

```bash
cp .env.example .env
```

| Variable | Descripción | Requerida |
|----------|-------------|-----------|
| `GEMINI_API_KEY` | API key de Google Gemini para insights IA en el dashboard | No |

> Sin `GEMINI_API_KEY`, el dashboard genera insights automáticos locales. Con la key, los insights son generados por Gemini 2.5 Flash.

---

## Uso del scraper

### Comando principal

```bash
python scraper_orchestrator.py [opciones]
```

### Flags disponibles

| Flag | Descripción | Default |
|------|-------------|---------|
| `--platforms rappi ubereats didi` | Plataformas a scrapear | Todas |
| `--addresses all \| cdmx_centro ...` | IDs de direcciones | `all` |
| `--dry-run` | Validar config sin ejecutar | — |
| `--headful` | Browser visible (debug) | headless |
| `--concurrent` | Plataformas en paralelo | sequential |
| `--verbose` | Log detallado en consola | — |
| `--manual-login` | Pausa para login manual (DiDi) | — |
| `--browser chromium\|webkit\|firefox` | Motor de Playwright | chromium |
| `--run-id ABC` | ID de corrida personalizado | UUID auto |

### Ejemplos de uso

```bash
# Corrida completa (todas las plataformas, todas las direcciones)
python scraper_orchestrator.py

# Solo CDMX Centro — ideal para demo rápida (≈5 minutos)
python scraper_orchestrator.py --addresses cdmx_centro --headful

# Rappi vs Uber Eats, 5 ciudades principales
python scraper_orchestrator.py --platforms rappi ubereats \
  --addresses cdmx_centro cdmx_periferia guadalajara monterrey queretaro

# Solo DiDi con login manual habilitado
python scraper_orchestrator.py --platforms didi --headful --manual-login

# Generar datos de demo (sin depender de conectividad)
python generate_demo_data.py
```

### Tests

```bash
# Tests unitarios (parsing de precios, modelos de datos, generación de demo)
python -m pytest tests/ -v
```

---

## Dashboard interactivo

```bash
# Con insights automáticos
streamlit run dashboard_streamlit.py

# Con insights IA (requiere GEMINI_API_KEY en .env)
GEMINI_API_KEY=tu_api_key streamlit run dashboard_streamlit.py
```

### Funcionalidades del dashboard

- **Filtros interactivos:** plataforma, ciudad, zona NSE, vertical, producto
- **KPIs en tiempo real:** precio total promedio, ETA promedio, tasa de descuentos
- **Análisis comparativo estructurado:** tabla resumen con métricas por plataforma
- **Gráficos incluidos:**
  - Posicionamiento de precio por producto y plataforma (barras agrupadas)
  - Diferencias de tiempo de entrega (boxplot con outliers)
  - Descuentos activos por plataforma (barras)
  - Variabilidad geográfica del precio total (heatmap por zona NSE)
  - Competitividad por ciudad (barras agrupadas)
- **Top 5 insights accionables:** automáticos o generados por Gemini AI
- **Exportación:** reporte HTML descargable con todos los gráficos e insights

---

## Estructura del output

### CSV — `output/competitive_data.csv`

| Columna | Tipo | Descripción |
|---------|------|-------------|
| `scrape_timestamp` | datetime | ISO 8601 |
| `run_id` | string | UUID de la corrida |
| `address_id` | string | ID de la dirección (ej: `cdmx_centro`) |
| `city` | string | Ciudad |
| `zone_type` | string | `centro_alto` / `periferia_medio` / `ciudad_media` |
| `platform` | string | `rappi` / `ubereats` / `didi` |
| `canonical_product_id` | string | `big_mac` / `nuggets_10` / etc. |
| `product_price` | float | Precio del producto en MXN |
| `delivery_fee` | float | Costo de envío (antes de descuentos) |
| `service_fee` | float | Comisión de la plataforma |
| `total_price` | float | Precio + fees − descuentos |
| `delivery_time_min` | int | Minutos mínimos estimados |
| `delivery_time_max` | int | Minutos máximos estimados |
| `discount_active` | bool | Si hay promoción activa |
| `discount_description` | string | Texto de la promo visible |
| `free_delivery_promo` | bool | Si el envío es gratis |
| `scrape_status` | string | `success` / `partial` / `failed` |
| `screenshot_path` | string | Ruta a la captura de evidencia |
| `error_notes` | string | Descripción del blocker si aplica |

### Screenshots — `output/screenshots/`

Nomenclatura: `{plataforma}_{dirección}_{producto}_{tipo}_{timestamp}.png`

| Tipo | Descripción |
|------|-------------|
| `listing` | Página del restaurante al cargarse |
| `menu` | Estado del menú con precios cargados |
| `product` | Elemento del producto encontrado |
| `final` | Full-page al terminar |
| `error` | Captura cuando hay un fallo (diagnóstico) |

### Log — `output/scraping.log`

Log estructurado con timestamps, éxitos, errores, retries y métricas por dirección.

---

## Resultados obtenidos

### Corrida de producción (22 marzo 2026)

| Métrica | Valor |
|---------|-------|
| Total de registros | 340 |
| Tasa de éxito | **82.9%** |
| Plataformas | Rappi (140), Uber Eats (140), DiDi (60) |
| Ciudades cubiertas | 17 |
| Cobertura de precio | 82.6% |
| Cobertura de tiempo de entrega | 90.3% |

### Hallazgo clave — precio del Big Mac por plataforma

| Plataforma | Precio promedio Big Mac |
|------------|------------------------|
| DiDi Food | $103.9 MXN |
| Uber Eats | $131.8 MXN |
| **Rappi** | **$230.2 MXN** |

> **Nota de interpretación:** La brecha de precio de Rappi en McDonald's puede reflejar que Rappi accede a una sucursal de mayor ticket (ej: Polanco) mientras DiDi carga el precio de otra sucursal. El scraping de precios de fast food es sensible a qué sucursal geolocaliza cada plataforma. Este tipo de variabilidad es en sí mismo un hallazgo operacional relevante.

### Tiempo de entrega promedio

| Plataforma | ETA promedio |
|------------|-------------|
| Uber Eats | 13.3 min |
| Rappi | 24.0 min |
| DiDi Food | 31.0 min |

---

## Limitaciones conocidas

| Limitación | Causa | Impacto | Mitigación |
|------------|-------|---------|------------|
| **DiDi Food:** solo CDMX / solo fast food | La web de DiDi requiere sesión activa; retail y farmacia no disponibles vía web | Cobertura asimétrica (60 vs 140 registros) | Anotar en análisis; usar API móvil reversa como next step |
| **Service fee = 100% nulo** | Los fees solo se muestran en el checkout, no en el menú | No se puede comparar el costo total real de la plataforma | Documentado en limitaciones; simulación de carrito como next step |
| **Delivery fee = 63% nulo** | No siempre visible en la página del restaurante antes de seleccionar dirección | Comparativa de precio total estimada (producto + fees_capturados) | Backfill inference desde `total_price` cuando está disponible |
| **Geolocalización variable** | Cada plataforma puede asignar una sucursal distinta a la misma dirección | Precios de "mismo restaurante" pueden venir de sucursales diferentes | Capturar `store_name` y filtrar por sucursal en el análisis |
| **Variabilidad temporal** | Los precios y promos cambian durante el día | Un solo scrape = snapshot puntual | Programar múltiples corridas con cron job |

---

## Consideraciones éticas

- ✅ Se respeta el robots.txt cuando es posible
- ✅ Rate limiting conservador: 3–7s entre acciones, 5s entre direcciones
- ✅ No se sobrecargan los servidores (ejecución secuencial por defecto)
- ✅ User-Agents reales y rotados (no UAs de bots)
- ✅ No se usa credential stuffing ni se abusan endpoints privados
- ✅ Los datos recolectados son exclusivamente de información pública y visible para cualquier usuario
- ⚠️ Este sistema es para fines de análisis competitivo e investigación. En un entorno productivo, consultar con Legal antes de implementación sistemática

---

## Stack tecnológico

| Capa | Tecnología | Motivo |
|------|-----------|--------|
| Scraping | Playwright 1.40 (Chromium) | SPAs que requieren JS; mejor soporte para anti-detección |
| Anti-detección | UA rotation, init scripts, delays aleatorios | Reducir false positives de bot detection |
| Datos | Python + Pandas | Pipeline de análisis estándar |
| Dashboard | Streamlit + Plotly | Despliegue rápido de dashboard interactivo |
| AI Insights | Google Gemini 2.5 Flash | Generación de insights accionables en lenguaje natural |
| Testing | pytest | Tests unitarios de parsers y modelos |
| Formato de salida | CSV (UTF-8 BOM) + PNG screenshots + HTML report | Compatibilidad máxima con Excel, Sheets y browsers |