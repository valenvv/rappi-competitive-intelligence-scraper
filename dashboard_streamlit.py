from __future__ import annotations

import json
import os
import re
import tempfile
import warnings
from datetime import datetime
from io import BytesIO
from pathlib import Path

import pandas as pd
import plotly.express as px
import streamlit as st
from dotenv import load_dotenv

from config import OUTPUT_CONFIG


PROJECT_ROOT = Path(__file__).resolve().parent
load_dotenv(PROJECT_ROOT / ".env")

warnings.filterwarnings(
    "ignore",
    message=r"When grouping with a length-1 list-like, you will need to pass a length-1 tuple to get_group",
    category=FutureWarning,
    module=r"plotly\.express\._core",
)


PLATFORM_LABELS = {
    "rappi": "Rappi",
    "ubereats": "Uber Eats",
    "didi": "DiDi Food",
}

PLATFORM_COLORS = {
    "rappi": "#FF441F",
    "ubereats": "#06C167",
    "didi": "#FF6900",
}

ZONE_LABELS = {
    "centro_alto": "Centro (NSE A/B)",
    "periferia_medio": "Periferia (NSE C/D)",
    "ciudad_media": "Ciudad Media",
}


def _build_dashboard_like_pdf(
    summary_table: pd.DataFrame,
    insights: list[dict[str, str]],
    filters: dict[str, list[str] | str],
    kpis: dict[str, str],
    charts: dict[str, object],
) -> bytes | None:
    try:
        from playwright.sync_api import sync_playwright
    except Exception:
        return None

    def fig_html(fig: object) -> str:
        if fig is None:
            return "<div class='chart-card'><p>Sin gráfico disponible</p></div>"
        try:
            return fig.to_html(full_html=False, include_plotlyjs=False, config={"displayModeBar": False})
        except Exception:
            return "<div class='chart-card'><p>No se pudo renderizar gráfico</p></div>"

    html_doc = _build_dashboard_html(
        summary_table=summary_table,
        insights=insights,
        filters=filters,
        kpis=kpis,
        charts=charts,
    )

    try:
        with tempfile.TemporaryDirectory() as tmp_dir:
            html_path = Path(tmp_dir) / "dashboard_report.html"
            html_path.write_text(html_doc, encoding="utf-8")

            with sync_playwright() as p:
                browser = p.chromium.launch(headless=True)
                page = browser.new_page(viewport={"width": 1400, "height": 2200})
                page.goto(html_path.as_uri(), wait_until="networkidle")
                page.wait_for_timeout(1800)
                pdf_bytes = page.pdf(
                    format="A4",
                    print_background=True,
                    margin={"top": "8mm", "right": "8mm", "bottom": "10mm", "left": "8mm"},
                )
                browser.close()
                return pdf_bytes
    except Exception as exc:
        print(f"[dashboard] HTML->PDF no disponible: {exc}")
        return None


def _html_to_pdf_bytes(html_content: str) -> bytes | None:
    try:
        from playwright.sync_api import sync_playwright
    except Exception:
        return None

    try:
        with tempfile.TemporaryDirectory() as tmp_dir:
            html_path = Path(tmp_dir) / "dashboard_report.html"
            html_path.write_text(html_content, encoding="utf-8")

            with sync_playwright() as p:
                browser = p.chromium.launch(headless=True)
                page = browser.new_page(viewport={"width": 1400, "height": 2200})
                page.goto(html_path.as_uri(), wait_until="networkidle")
                page.wait_for_timeout(1800)
                pdf_bytes = page.pdf(
                    format="A4",
                    print_background=True,
                    margin={"top": "8mm", "right": "8mm", "bottom": "10mm", "left": "8mm"},
                )
                browser.close()
                return pdf_bytes
    except Exception as exc:
        print(f"[dashboard] Error convirtiendo HTML a PDF: {exc}")
        return None


def _build_dashboard_html(
    summary_table: pd.DataFrame,
    insights: list[dict[str, str]],
    filters: dict[str, list[str] | str],
    kpis: dict[str, str],
    charts: dict[str, object],
) -> str:
    def fig_html(fig: object) -> str:
        if fig is None:
            return "<div class='chart-card'><p>Sin gráfico disponible</p></div>"
        try:
            return fig.to_html(full_html=False, include_plotlyjs=False, config={"displayModeBar": False})
        except Exception:
            return "<div class='chart-card'><p>No se pudo renderizar gráfico</p></div>"

    filters_html = "".join(
        f"<li><b>{key}:</b> {', '.join(value) if isinstance(value, list) else value}</li>"
        for key, value in filters.items()
    )
    kpis_html = "".join(f"<div class='kpi'><div class='kpi-title'>{k}</div><div class='kpi-value'>{v}</div></div>" for k, v in kpis.items())
    summary_html = summary_table.round(2).to_html(index=False, border=0, classes="summary-table")
    insights_html = "".join(
        (
            f"<div class='insight'>"
            f"<h4>{ins.get('title', '')}</h4>"
            f"<p><b>Finding:</b> {ins.get('finding', '')}</p>"
            f"<p><b>Impacto:</b> {ins.get('impact', '')}</p>"
            f"<p><b>Recomendación:</b> {ins.get('recommendation', '')}</p>"
            f"</div>"
        )
        for idx, ins in enumerate(insights[:5], start=1)
    )

    html_doc = f"""
<!doctype html>
<html lang="es">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>Reporte Competitivo Rappi</title>
  <script src="https://cdn.plot.ly/plotly-2.30.0.min.js"></script>
  <style>
    @import url('https://fonts.googleapis.com/css2?family=Poppins:wght@400;500;600;700&display=swap');
    body {{ font-family: 'Poppins', sans-serif; margin: 24px; color: #1f2937; background: #fff; }}
    h1 {{ margin: 0 0 6px 0; font-size: 28px; }}
    h2 {{ font-size: 20px; margin: 22px 0 10px; }}
    .meta {{ color: #6b7280; font-size: 12px; margin-bottom: 12px; }}
    .kpis {{ display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 10px; margin-bottom: 14px; }}
    .kpi {{ border: 1px solid #e5e7eb; border-radius: 8px; padding: 10px; background: #f9fafb; }}
    .kpi-title {{ font-size: 11px; color: #6b7280; }}
    .kpi-value {{ font-size: 16px; font-weight: 600; color: #111827; }}
    ul {{ margin: 0 0 0 18px; padding: 0; }}
    li {{ margin-bottom: 4px; font-size: 12px; }}
    .summary-table {{ width: 100%; border-collapse: collapse; font-size: 11px; }}
    .summary-table th, .summary-table td {{ border: 1px solid #e5e7eb; padding: 6px; text-align: left; }}
    .summary-table th {{ background: #f3f4f6; }}
    .charts {{ display: grid; grid-template-columns: 1fr; gap: 16px; }}
    .chart-card {{ border: 1px solid #e5e7eb; border-radius: 10px; padding: 8px; background: #fff; page-break-inside: avoid; }}
    .insight {{ border: 1px solid #e5e7eb; border-left: 4px solid #FF441F; border-radius: 8px; padding: 10px; margin-bottom: 8px; page-break-inside: avoid; }}
    .insight h4 {{ margin: 0 0 6px; font-size: 14px; }}
    .insight p {{ margin: 0 0 4px; font-size: 12px; line-height: 1.45; }}
  </style>
</head>
<body>
  <h1>Competitive Intelligence Dashboard</h1>
  <div class="meta">Generado: {datetime.now().strftime('%Y-%m-%d %H:%M')}</div>

  <h2>KPIs</h2>
  <div class="kpis">{kpis_html}</div>

  <h2>Filtros aplicados</h2>
  <ul>{filters_html}</ul>

  <h2>Análisis Comparativo Estructurado</h2>
  {summary_html}

  <h2>Gráficos</h2>
  <div class="charts">
    <div class="chart-card">{fig_html(charts.get('fig_price'))}</div>
    <div class="chart-card">{fig_html(charts.get('fig_delivery'))}</div>
    <div class="chart-card">{fig_html(charts.get('fig_promo'))}</div>
    <div class="chart-card">{fig_html(charts.get('fig_zone'))}</div>
        <div class="chart-card">{fig_html(charts.get('fig_city'))}</div>
  </div>

  <h2>Top 5 Findings Accionables</h2>
  {insights_html}
</body>
</html>
"""
    return html_doc


def _build_pdf_report(
    summary_table: pd.DataFrame,
    insights: list[dict[str, str]],
    filters: dict[str, list[str] | str],
    kpis: dict[str, str],
    charts: dict[str, object],
) -> bytes:
    from reportlab.lib.pagesizes import letter
    from reportlab.lib.utils import ImageReader
    from reportlab.pdfgen import canvas

    buffer = BytesIO()
    pdf = canvas.Canvas(buffer, pagesize=letter)
    page_width, page_height = letter

    margin_x = 40
    y = page_height - 45
    chart_width = page_width - (2 * margin_x)

    def ensure_space_pixels(pixels_needed: int = 40) -> None:
        nonlocal y
        if y - pixels_needed < 40:
            pdf.showPage()
            y = page_height - 45

    def ensure_space(lines_needed: int = 1) -> None:
        ensure_space_pixels(60 + (lines_needed * 12))

    def write_line(text: str, font: str = "Helvetica", size: int = 10, step: int = 14) -> None:
        nonlocal y
        ensure_space(1)
        pdf.setFont(font, size)
        safe_text = (text or "").replace("\n", " ")
        pdf.drawString(margin_x, y, safe_text[:130])
        y -= step

    def write_wrapped(text: str, font: str = "Helvetica", size: int = 10, width_chars: int = 100, step: int = 13) -> None:
        import textwrap

        lines = textwrap.wrap((text or "").replace("\n", " "), width=width_chars) or [""]
        for line in lines:
            write_line(line, font=font, size=size, step=step)

    def draw_separator() -> None:
        nonlocal y
        ensure_space_pixels(24)
        y -= 6
        pdf.setStrokeColorRGB(0.88, 0.88, 0.9)
        pdf.line(margin_x, y, page_width - margin_x, y)
        y -= 12

    def draw_chart(title: str, fig: object) -> None:
        nonlocal y
        if fig is None:
            return
        try:
            png_bytes = fig.to_image(format="png", width=1400, height=800, scale=1)
            image = ImageReader(BytesIO(png_bytes))
            chart_height = 230
            ensure_space_pixels(chart_height + 34)
            write_line(title, font="Helvetica-Bold", size=11, step=14)
            pdf.drawImage(
                image,
                margin_x,
                y - chart_height,
                width=chart_width,
                height=chart_height,
                preserveAspectRatio=True,
                anchor="n",
            )
            y -= chart_height + 12
        except Exception:
            write_line(f"{title}: no se pudo renderizar gráfico en PDF.", size=9, step=12)

    pdf.setTitle("Reporte Competitivo Rappi")

    write_line("Reporte Competitivo - Dashboard", font="Helvetica-Bold", size=15, step=18)
    write_line(f"Generado: {datetime.now().strftime('%Y-%m-%d %H:%M')}", size=9, step=16)

    draw_separator()
    write_line("KPIs principales", font="Helvetica-Bold", size=11, step=15)
    for key, value in kpis.items():
        write_line(f"- {key}: {value}", size=10, step=13)

    draw_separator()
    write_line("Filtros aplicados", font="Helvetica-Bold", size=11, step=15)
    for key, value in filters.items():
        if isinstance(value, list):
            display = ", ".join(str(item) for item in value) if value else "Todos"
        else:
            display = str(value)
        write_wrapped(f"- {key}: {display}", size=9, width_chars=98, step=12)

    draw_separator()
    write_line("Resumen comparativo", font="Helvetica-Bold", size=11, step=15)
    if summary_table.empty:
        write_line("Sin datos para resumen.", size=9, step=12)
    else:
        columns = [
            "platform",
            "precio_producto_prom",
            "precio_total_prom",
            "tiempo_entrega_prom",
            "tasa_descuento",
        ]
        headers = ["Plataforma", "Precio Prod", "Precio Total", "Entrega (min)", "Descuento %"]
        write_line(" | ".join(headers), font="Helvetica-Bold", size=9, step=12)
        write_line("-" * 120, size=8, step=10)
        summary_rows = summary_table.round(2).to_dict(orient="records")
        for row in summary_rows:
            values = [str(row.get(col, "")) for col in columns]
            write_wrapped(" | ".join(values), size=9, width_chars=102, step=11)

    draw_separator()
    write_line("Gráficos del dashboard", font="Helvetica-Bold", size=11, step=15)
    draw_chart("1) Posicionamiento de precio por producto", charts.get("fig_price"))
    draw_chart("2) Diferencias de tiempo de entrega", charts.get("fig_delivery"))
    draw_chart("3) Descuentos activos por plataforma", charts.get("fig_promo"))
    draw_chart("4) Variabilidad geográfica de precio total", charts.get("fig_zone"))
    draw_chart("5) Competitividad por ciudad", charts.get("fig_city"))

    draw_separator()
    write_line("Top 5 Findings Accionables", font="Helvetica-Bold", size=11, step=15)
    if not insights:
        write_line("Sin insights disponibles.", size=9, step=12)
    else:
        for index, insight in enumerate(insights[:5], start=1):
            title = insight.get("title", f"Finding {index}")
            finding = insight.get("finding", "")
            impact = insight.get("impact", "")
            action = insight.get("recommendation", "")

            write_wrapped(f"Finding {index}: {title}", font="Helvetica-Bold", size=10, width_chars=96, step=13)
            write_wrapped(f"Descripcion: {finding} {impact}", size=9, width_chars=98, step=12)
            write_wrapped(f"Accion: {action}", size=9, width_chars=98, step=13)
            y -= 2

    pdf.save()
    buffer.seek(0)
    return buffer.getvalue()


def _map_vertical(category: str) -> str:
    if not isinstance(category, str):
        return "retail"
    category_lower = category.lower()
    if "fast_food" in category_lower:
        return "restaurant"
    if "pharmacy" in category_lower:
        return "pharmacy"
    return "retail"


def _available_csv_paths() -> list[str]:
    candidates = []
    configured_path = OUTPUT_CONFIG.get("csv_path")
    if configured_path:
        candidates.append(Path(configured_path))

    candidates.extend(
        [
            Path("output/final_competitive_data_rappi_uber.csv"),
            Path("output/competitive_data.csv"),
            Path("competitive_data.csv"),
        ]
    )

    candidates.extend(sorted(Path("output").glob("*.csv")))
    candidates.extend(sorted(Path(".").glob("*.csv")))

    unique_existing = []
    seen = set()
    for path in candidates:
        resolved = str(path)
        if resolved in seen:
            continue
        seen.add(resolved)
        if path.exists() and path.is_file():
            unique_existing.append(resolved)
    return unique_existing


@st.cache_data(show_spinner=False)
def load_data(csv_path: str) -> pd.DataFrame:
    df = pd.read_csv(csv_path)

    numeric_cols = [
        "product_price",
        "total_price",
        "discount_amount",
        "delivery_time_min",
        "delivery_time_max",
    ]
    for col in numeric_cols:
        if col in df.columns:
            df[col] = pd.to_numeric(df[col], errors="coerce")

    bool_cols = ["discount_active", "store_available"]
    for col in bool_cols:
        if col in df.columns:
            if df[col].dtype == object:
                df[col] = df[col].astype(str).str.lower().isin(["true", "1", "yes"])

    if {"delivery_time_min", "delivery_time_max"}.issubset(df.columns):
        df["delivery_time_avg"] = (df["delivery_time_min"] + df["delivery_time_max"]) / 2
    else:
        df["delivery_time_avg"] = pd.NA

    if "category" in df.columns:
        df["vertical"] = df["category"].apply(_map_vertical)
    else:
        df["vertical"] = "retail"

    return df


def compute_insights(df: pd.DataFrame) -> list[dict[str, str]]:
    insights: list[dict[str, str]] = []
    if df.empty:
        return insights

    totals = df.groupby("platform")["total_price"].mean().dropna()
    if not totals.empty:
        winner = totals.idxmin()
        winner_value = totals.min()
        loser = totals.idxmax()
        loser_value = totals.max()
        gap = loser_value - winner_value
        insights.append(
            {
                "title": "Posicionamiento de precio total",
                "finding": (
                    f"{PLATFORM_LABELS.get(winner, winner)} tiene el ticket total promedio más bajo "
                    f"(${winner_value:.1f}) y {PLATFORM_LABELS.get(loser, loser)} el más alto (${loser_value:.1f})."
                ),
                "impact": (
                    f"La brecha de ${gap:.1f} por pedido afecta conversión y preferencia cuando el usuario compara apps."
                ),
                "recommendation": (
                    "Ajustar fees o promociones en los SKUs de mayor rotación para cerrar la brecha perceptual de precio final."
                ),
            }
        )

    times = df.groupby("platform")["delivery_time_avg"].mean().dropna()
    if not times.empty:
        fastest = times.idxmin()
        slowest = times.idxmax()
        gap_minutes = times.max() - times.min()
        insights.append(
            {
                "title": "Velocidad de entrega entre plataformas",
                "finding": (
                    f"{PLATFORM_LABELS.get(fastest, fastest)} muestra el menor tiempo promedio "
                    f"({times.min():.1f} min) y {PLATFORM_LABELS.get(slowest, slowest)} el mayor ({times.max():.1f} min)."
                ),
                "impact": (
                    f"Una diferencia de {gap_minutes:.1f} minutos impacta recompra, NPS y abandono del checkout."
                ),
                "recommendation": (
                    "Priorizar campañas de adquisición resaltando ETA competitivo y reforzar cobertura logística en zonas lentas."
                ),
            }
        )

    promo_rates = df.groupby("platform")["discount_active"].mean().dropna() * 100
    if not promo_rates.empty:
        best_promo = promo_rates.idxmax()
        insights.append(
            {
                "title": "Intensidad promocional",
                "finding": (
                    f"{PLATFORM_LABELS.get(best_promo, best_promo)} tiene la mayor tasa de descuentos activos "
                    f"({promo_rates.max():.1f}%)."
                ),
                "impact": (
                    "Mayor exposición promocional mejora conversión en usuarios sensibles a precio, pero puede erosionar margen."
                ),
                "recommendation": (
                    "Mover a promociones segmentadas por zona y producto en lugar de descuentos masivos para proteger unit economics."
                ),
            }
        )

    zone_prices = df.groupby(["zone_type", "platform"])["total_price"].mean().reset_index()
    if not zone_prices.empty:
        spread = (
            zone_prices.groupby("platform")["total_price"].agg(lambda values: values.max() - values.min()).dropna()
        )
        if not spread.empty:
            least_variable = spread.idxmin()
            most_variable = spread.idxmax()
            insights.append(
                {
                    "title": "Variabilidad geográfica de precios",
                    "finding": (
                        f"{PLATFORM_LABELS.get(most_variable, most_variable)} presenta mayor dispersión de precio entre zonas "
                        f"(${spread.max():.1f}), mientras {PLATFORM_LABELS.get(least_variable, least_variable)} es más consistente "
                        f"(${spread.min():.1f})."
                    ),
                    "impact": (
                        "Alta dispersión debilita consistencia de marca y puede reducir retención en zonas periféricas."
                    ),
                    "recommendation": (
                        "Definir bandas máximas de fee por zona y monitorear semanalmente la desviación por ciudad y vertical."
                    ),
                }
            )

    product_prices = (
        df.groupby(["canonical_product_name", "platform"])["product_price"]
        .mean()
        .reset_index()
    )
    if not product_prices.empty:
        spread_by_product = (
            product_prices.groupby("canonical_product_name")["product_price"]
            .agg(lambda values: values.max() - values.min())
            .sort_values(ascending=False)
        )
        if not spread_by_product.empty:
            top_product = spread_by_product.index[0]
            top_gap = float(spread_by_product.iloc[0])
            insights.append(
                {
                    "title": "Brecha competitiva por producto",
                    "finding": (
                        f"El producto con mayor dispersión de precio entre plataformas es {top_product} "
                        f"con una brecha promedio de ${top_gap:.1f}."
                    ),
                    "impact": (
                        "Las brechas amplias en productos comparables aceleran el cambio de app en usuarios sensibles a precio."
                    ),
                    "recommendation": (
                        "Rappi debería definir una estrategia de price parity para SKUs ancla y monitorearla semanalmente."
                    ),
                }
            )

    return insights[:5]


def _completion_insights(df: pd.DataFrame) -> list[dict[str, str]]:
    extra: list[dict[str, str]] = []

    city_perf = (
        df.groupby(["city", "platform"])["delivery_time_avg"]
        .mean()
        .reset_index()
    )
    if not city_perf.empty:
        city_avg = city_perf.groupby("city")["delivery_time_avg"].mean().dropna()
        if not city_avg.empty:
            slowest_city = city_avg.idxmax()
            slowest_value = city_avg.max()
            extra.append(
                {
                    "title": "Priorización por ciudad",
                    "finding": f"{slowest_city} muestra el mayor tiempo promedio agregado ({slowest_value:.1f} min).",
                    "impact": "Esta fricción reduce recompra y eleva abandono en etapas de alta intención.",
                    "recommendation": "Rappi debería priorizar un plan operativo de reducción de ETA en esa ciudad con metas semanales.",
                }
            )

    discount_mean = df["discount_active"].mean() * 100 if "discount_active" in df.columns else 0
    extra.append(
        {
            "title": "Estrategia de incentivos",
            "finding": f"La cobertura promedio de descuentos en el corte actual es de {discount_mean:.1f}%.",
            "impact": "Una política de incentivos no segmentada puede canibalizar margen sin elevar LTV sostenible.",
            "recommendation": "Rappi debería segmentar descuentos por propensión de recompra y por sensibilidad al precio en cada vertical.",
        }
    )

    return extra


def _extract_json_array(raw_text: str) -> list[dict[str, str]]:
    cleaned = (raw_text or "").strip()
    if not cleaned:
        raise ValueError("Respuesta vacía del modelo")

    fenced = re.search(r"```(?:json)?\s*([\s\S]*?)\s*```", cleaned, flags=re.IGNORECASE)
    if fenced:
        cleaned = fenced.group(1).strip()

    def _to_array(parsed: object) -> list[dict[str, str]]:
        if isinstance(parsed, list):
            return parsed
        if isinstance(parsed, dict):
            for key in ["insights", "data", "items", "result"]:
                value = parsed.get(key)
                if isinstance(value, list):
                    return value
        raise ValueError("Respuesta JSON sin arreglo de insights")

    try:
        parsed_direct = json.loads(cleaned)
        return _to_array(parsed_direct)
    except Exception:
        pass

    object_match = re.search(r"\{[\s\S]*\}", cleaned)
    if object_match:
        try:
            parsed_object = json.loads(object_match.group(0))
            return _to_array(parsed_object)
        except Exception:
            pass

    array_match = re.search(r"\[[\s\S]*\]", cleaned)
    if array_match:
        try:
            parsed_array = json.loads(array_match.group(0))
            return _to_array(parsed_array)
        except Exception:
            pass

    raise ValueError("Respuesta sin JSON parseable")


def _normalize_insights(raw_items: list[dict[str, str]]) -> list[dict[str, str]]:
    def _force_rappi_recommendation(text: str) -> str:
        recommendation = (text or "").strip()
        if not recommendation:
            return "Rappi debería definir una iniciativa concreta por ciudad, vertical y segmento para mejorar conversión y retención."

        lower_text = recommendation.lower()
        if any(lower_text.startswith(prefix) for prefix in [
            "rappi deber", "rappi debe", "rappi podr", "rappi puede", "para rappi"
        ]):
            return recommendation

        return f"Rappi debería {recommendation[0].lower() + recommendation[1:] if len(recommendation) > 1 else recommendation.lower()}"

    normalized: list[dict[str, str]] = []
    for item in raw_items[:5]:
        if not isinstance(item, dict):
            continue
        title = str(item.get("title", "")).strip()
        finding = str(item.get("finding", "")).strip()
        impact = str(item.get("impact", "")).strip()
        recommendation = _force_rappi_recommendation(str(item.get("recommendation", "")))
        if not (title and finding and impact and recommendation):
            continue
        normalized.append(
            {
                "title": title,
                "finding": finding,
                "impact": impact,
                "recommendation": recommendation,
            }
        )
    return normalized


def _clean_text(text: str) -> str:
    cleaned = (text or "").strip()
    cleaned = re.sub(r"\*{1,3}", "", cleaned)
    cleaned = re.sub(r"^[-•\d\.)\s]+", "", cleaned).strip()
    return re.sub(r"\s+", " ", cleaned)


def _is_low_quality_text(text: str) -> bool:
    lowered = _clean_text(text).lower()
    bad_patterns = [
        "aquí tienes",
        "aqui tienes",
        "---",
    ]
    return any(pattern in lowered for pattern in bad_patterns)


def _is_high_quality_insight(item: dict[str, str]) -> bool:
    title = _clean_text(str(item.get("title", "")))
    finding = _clean_text(str(item.get("finding", "")))
    impact = _clean_text(str(item.get("impact", "")))
    recommendation = _clean_text(str(item.get("recommendation", "")))

    if not (title and finding and impact and recommendation):
        return False
    # Relaxed minimum lengths
    if len(title) < 5 or len(finding) < 20 or len(impact) < 15 or len(recommendation) < 15:
        return False
    if _is_low_quality_text(finding) or _is_low_quality_text(impact):
        return False
    # Accept "rappi deber", "rappi debe", "rappi puede", "para rappi", or any rappi mention in recommendation
    rec_lower = recommendation.lower()
    if not any(kw in rec_lower for kw in ["rappi deber", "rappi debe", "rappi podr", "rappi puede", "para rappi", "rappi debería"]):
        return False
    return True


def _validate_insight_batch(items: list[dict[str, str]]) -> list[dict[str, str]]:
    cleaned_items: list[dict[str, str]] = []
    seen_titles: set[str] = set()
    for item in items:
        normalized_item = {
            "title": _clean_text(str(item.get("title", ""))),
            "finding": _clean_text(str(item.get("finding", ""))),
            "impact": _clean_text(str(item.get("impact", ""))),
            "recommendation": _clean_text(str(item.get("recommendation", ""))),
        }
        title_key = normalized_item["title"].lower()
        if not title_key or title_key in seen_titles:
            continue
        if not _is_high_quality_insight(normalized_item):
            continue
        seen_titles.add(title_key)
        cleaned_items.append(normalized_item)

    return cleaned_items[:5]


def _response_to_text(response: object) -> str:
    text_value = getattr(response, "text", "")
    if isinstance(text_value, str) and text_value.strip():
        return text_value.strip()

    chunks: list[str] = []
    candidates = getattr(response, "candidates", None)
    if not candidates:
        return ""

    for candidate in candidates:
        content = getattr(candidate, "content", None)
        parts = getattr(content, "parts", None) if content is not None else None
        if not parts:
            continue
        for part in parts:
            part_text = getattr(part, "text", None)
            if isinstance(part_text, str) and part_text.strip():
                chunks.append(part_text.strip())
    return "\n".join(chunks).strip()


def _parse_prose_insights(raw_text: str) -> list[dict[str, str]]:
    text = (raw_text or "").strip()
    if not text:
        return []

    normalized_text = text.replace("\r\n", "\n")
    blocks = re.split(r"\n\s*(?:\d+\.|Insight\s*\d+[:\-])\s+", normalized_text, flags=re.IGNORECASE)
    if len(blocks) <= 1:
        blocks = re.split(r"\n\s*[-*]\s+", normalized_text)

    items: list[dict[str, str]] = []
    for block in blocks:
        snippet = block.strip()
        if len(snippet) < 40:
            continue

        title_match = re.search(r"(?:t[ií]tulo|title)\s*:\s*(.+)", snippet, flags=re.IGNORECASE)
        finding_match = re.search(r"(?:finding|hallazgo)\s*:\s*([\s\S]*?)(?=\n\s*(?:impacto|impact|recomendaci[oó]n|recommendation)\s*:|$)", snippet, flags=re.IGNORECASE)
        impact_match = re.search(r"(?:impacto|impact)\s*:\s*([\s\S]*?)(?=\n\s*(?:recomendaci[oó]n|recommendation)\s*:|$)", snippet, flags=re.IGNORECASE)
        recommendation_match = re.search(r"(?:recomendaci[oó]n|recommendation)\s*:\s*([\s\S]*?)$", snippet, flags=re.IGNORECASE)

        item = {
            "title": title_match.group(1).strip() if title_match else snippet.split("\n", 1)[0][:120].strip(" -:*"),
            "finding": finding_match.group(1).strip() if finding_match else snippet[:260],
            "impact": impact_match.group(1).strip() if impact_match else "Impacto relevante en conversión, margen y retención.",
            "recommendation": recommendation_match.group(1).strip() if recommendation_match else "Rappi debería priorizar una acción concreta por equipo para capturar esta oportunidad.",
        }
        items.append(item)
        if len(items) >= 5:
            break

    return _normalize_insights(items)


def _parse_loose_paragraph_insights(raw_text: str) -> list[dict[str, str]]:
    text = (raw_text or "").strip()
    if not text:
        return []

    paragraphs = [p.strip() for p in re.split(r"\n\s*\n+", text) if p.strip()]
    if not paragraphs:
        return []

    items: list[dict[str, str]] = []
    for index, paragraph in enumerate(paragraphs[:5], start=1):
        sentence_chunks = [s.strip() for s in re.split(r"(?<=[\.!?])\s+", paragraph) if s.strip()]
        finding = sentence_chunks[0] if sentence_chunks else paragraph[:260]
        impact = sentence_chunks[1] if len(sentence_chunks) > 1 else "Impacto relevante para conversión, margen y retención."
        recommendation = sentence_chunks[2] if len(sentence_chunks) > 2 else "priorizar esta oportunidad con plan por ciudad y vertical"
        items.append(
            {
                "title": f"Insight estratégico {index}",
                "finding": finding,
                "impact": impact,
                "recommendation": recommendation,
            }
        )

    return _normalize_insights(items)


def _build_ai_context(df: pd.DataFrame) -> dict:
    platform_summary = (
        df.groupby("platform")
        .agg(
            registros=("platform", "count"),
            precio_producto_prom=("product_price", "mean"),
            precio_total_prom=("total_price", "mean"),
            tiempo_entrega_prom=("delivery_time_avg", "mean"),
            tasa_descuento=("discount_active", "mean"),
        )
        .reset_index()
    )
    platform_summary["tasa_descuento"] = platform_summary["tasa_descuento"] * 100

    zone_summary = (
        df.groupby(["zone_type", "platform"])["total_price"]
        .mean()
        .reset_index()
    )

    product_summary = (
        df.groupby(["canonical_product_name", "platform"])["product_price"]
        .mean()
        .reset_index()
    )
    # Limit to top 20 products to avoid oversized context that truncates Gemini response
    product_summary = product_summary.head(20)

    return {
        "records": int(len(df)),
        "platforms": sorted(df["platform"].dropna().unique().tolist()),
        "cities": sorted(df["city"].dropna().unique().tolist()),
        "verticals": sorted(df["vertical"].dropna().unique().tolist()),
        "platform_summary": platform_summary.round(2).to_dict(orient="records"),
        "zone_summary": zone_summary.round(2).to_dict(orient="records"),
        "product_summary": product_summary.round(2).to_dict(orient="records"),
    }


def _merge_insights(primary: list[dict[str, str]], backup: list[dict[str, str]], limit: int = 5) -> list[dict[str, str]]:
    merged: list[dict[str, str]] = []
    seen_titles: set[str] = set()

    for collection in [primary, backup]:
        for item in collection:
            title = str(item.get("title", "")).strip().lower()
            if not title or title in seen_titles:
                continue
            seen_titles.add(title)
            merged.append(item)
            if len(merged) >= limit:
                return merged
    return merged


def generate_gemini_insights(df: pd.DataFrame, api_key: str) -> tuple[list[dict[str, str]], str | None]:
    try:
        import google.generativeai as genai
    except Exception:
        return [], "No se encontró el paquete `google-generativeai`. Instálalo con `pip install -r requirements.txt`."

    if not api_key:
        return [], "Falta `GEMINI_API_KEY`."

    try:
        genai.configure(api_key=api_key)
        context_payload = _build_ai_context(df)

        prompt = f"""Eres un analista de competitive intelligence para Rappi México.
Analiza estos datos y genera exactamente 5 insights accionables en español.

IMPORTANTE: Responde ÚNICAMENTE con un array JSON válido. Sin explicaciones, sin markdown, sin texto adicional.

Formato exacto de respuesta:
[
  {{
    "title": "Título corto del insight",
    "finding": "Hallazgo concreto con datos numéricos del contexto",
    "impact": "Impacto en el negocio de Rappi",
    "recommendation": "Rappi debería tomar acción concreta aquí"
  }}
]

Datos del análisis competitivo:
{json.dumps(context_payload, ensure_ascii=False, indent=2)}

Responde SOLO con el JSON array, nada más."""

        model = genai.GenerativeModel("gemini-2.5-flash")
        response = model.generate_content(
            prompt,
            generation_config={
                "temperature": 0.2,
                "max_output_tokens": 8000,
            },
        )
        raw_text = _response_to_text(response)
        print(f"[dashboard] Gemini raw response (primeros 500 chars): {raw_text[:500]}")

        if not raw_text.strip():
            finish_reason = None
            try:
                finish_reason = response.candidates[0].finish_reason if response.candidates else None
            except Exception:
                pass
            return [], f"Gemini devolvió respuesta vacía (finish_reason={finish_reason}). Verifica que el modelo no esté bloqueando el contenido."

        # Try to repair truncated JSON: if it ends mid-string, close it properly
        text_to_parse = raw_text.strip()
        if not text_to_parse.rstrip().endswith("]"):
            # Find the last complete object ending with }
            last_brace = text_to_parse.rfind("}")
            if last_brace != -1:
                text_to_parse = text_to_parse[: last_brace + 1] + "]"
                print(f"[dashboard] JSON truncado detectado, reparado hasta último objeto completo.")

        parsed = _extract_json_array(text_to_parse)
        normalized = _normalize_insights(parsed)
        valid_batch = _validate_insight_batch(normalized)

        if valid_batch:
            return valid_batch[:5], None

        # If validation rejects all, return normalized without strict validation
        if normalized:
            return normalized[:5], None

        return [], "Gemini respondió pero los insights no pasaron la normalización."

    except Exception as exc:
        return [], f"Error llamando Gemini: {exc}"



def main() -> None:
    st.set_page_config(page_title="Rappi - Competitive Intelligence Dashboard", page_icon="rappi-logo.png", layout="wide")
    
    st.markdown(
        """
        <style>
            @import url('https://fonts.googleapis.com/css2?family=Poppins:wght@400;500;600;700&display=swap');

            .block-container {padding-top: 1.4rem; padding-bottom: 1.2rem;}
            .stApp {
                font-family: 'Poppins', sans-serif;
            }
            .stApp p, .stApp div, .stApp label, .stApp input, .stApp textarea,
            .stApp button, .stApp li, .stApp a, .stApp small, .stApp strong,
            .stApp em, .stApp h1, .stApp h2, .stApp h3, .stApp h4, .stApp h5, .stApp h6 {
                font-family: 'Poppins', sans-serif !important;
            }
            .material-icons,
            .material-icons-round,
            .material-icons-outlined,
            .material-symbols-rounded,
            .material-symbols-outlined {
                font-family: 'Material Icons', 'Material Symbols Rounded', sans-serif !important;
            }
            h1 {font-size: 1.95rem !important; line-height: 1.2 !important;}
            h2 {font-size: 1.45rem !important; line-height: 1.25 !important;}
            h3 {font-size: 1.2rem !important; line-height: 1.3 !important;}
            .insight-card {
                background: #f7f9fc;
                border: 1px solid #e8edf5;
                border-left: 5px solid #FF441F;
                border-radius: 8px;
                padding: 0.9rem 1rem;
                margin-bottom: 0.7rem;
            }
        </style>
        """,
        unsafe_allow_html=True,
    )

    st.title("Competitive Intelligence Dashboard")
    st.caption("Análisis interactivo de pricing, tiempos, promociones y variación geográfica por vertical.")

    csv_options = _available_csv_paths()
    if not csv_options:
        st.error("No se encontraron archivos CSV en el workspace.")
        return

    default_index = 0
    for i, option in enumerate(csv_options):
        if "final_competitive_data_rappi_uber.csv" in option:
            default_index = i
            break

    with st.sidebar:
        logo_path = PROJECT_ROOT / "rappi-texto.svg"
        if logo_path.exists():
            st.image(str(logo_path), width=95)
        st.header("Filtros")
        selected_csv = st.selectbox("Fuente de datos", csv_options, index=default_index)
        insight_mode = st.radio(
            "Tipo de insights",
            ["Insights automáticos", "Insights IA"],
            index=0,
            help="Elige si quieres ver insights generados por reglas automáticas o por IA"
        )

    df_raw = load_data(selected_csv)
    if df_raw.empty:
        st.warning("El CSV seleccionado no contiene registros.")
        return

    vertical_options = sorted(df_raw["vertical"].dropna().unique().tolist())
    default_verticals = vertical_options.copy()

    with st.sidebar:
        selected_verticals = st.multiselect("Vertical", vertical_options, default=default_verticals)

    if not selected_verticals:
        st.warning("Selecciona al menos una vertical para continuar.")
        return

    df = df_raw[df_raw["vertical"].isin(selected_verticals)].copy()

    if "restaurant" not in selected_verticals:
        df = df[df["platform"] != "didi"]

    platform_options = sorted(df["platform"].dropna().unique().tolist())
    with st.sidebar:
        selected_platforms = st.multiselect(
            "Plataforma",
            platform_options,
            default=platform_options,
            format_func=lambda value: PLATFORM_LABELS.get(value, value),
        )

        city_options = sorted(df["city"].dropna().unique().tolist())
        selected_cities = st.multiselect("Ciudad", city_options, default=city_options)

        zone_options = sorted(df["zone_type"].dropna().unique().tolist())
        selected_zones = st.multiselect(
            "Zona",
            zone_options,
            default=zone_options,
            format_func=lambda value: ZONE_LABELS.get(value, value),
        )

        product_options = sorted(df["canonical_product_id"].dropna().unique().tolist())
        selected_products = st.multiselect("Producto", product_options, default=product_options)

    df = df[
        df["platform"].isin(selected_platforms)
        & df["city"].isin(selected_cities)
        & df["zone_type"].isin(selected_zones)
        & df["canonical_product_id"].isin(selected_products)
    ].copy()

    if df.empty:
        st.warning("No hay datos con la combinación de filtros seleccionada.")
        return

    col1, col2, col3, col4 = st.columns(4)
    col1.metric("Registros", f"{len(df):,}")
    col2.metric("Precio total promedio", f"${df['total_price'].mean():.1f}")
    col3.metric("Tiempo entrega promedio", f"{df['delivery_time_avg'].mean():.1f} min")
    col4.metric("Tasa con descuento", f"{(df['discount_active'].mean() * 100):.1f}%")

    kpis = {
        "Registros": f"{len(df):,}",
        "Precio total promedio": f"${df['total_price'].mean():.1f}",
        "Tiempo entrega promedio": f"{df['delivery_time_avg'].mean():.1f} min",
        "Tasa con descuento": f"{(df['discount_active'].mean() * 100):.1f}%",
    }

    st.markdown("## Análisis Comparativo Estructurado")

    summary_table = (
        df.groupby("platform")
        .agg(
            precio_producto_prom=("product_price", "mean"),
            precio_total_prom=("total_price", "mean"),
            tiempo_entrega_prom=("delivery_time_avg", "mean"),
            tasa_descuento=("discount_active", "mean"),
        )
        .reset_index()
    )

    summary_table["platform"] = summary_table["platform"].map(lambda value: PLATFORM_LABELS.get(value, value))
    summary_table["tasa_descuento"] = summary_table["tasa_descuento"] * 100
    st.dataframe(summary_table.round(2), width="stretch", hide_index=True)

    chart_col1, chart_col2 = st.columns(2)

    with chart_col1:
        price_by_product = (
            df.groupby(["canonical_product_name", "platform"])["product_price"]
            .mean()
            .reset_index()
        )
        fig_price = px.bar(
            price_by_product,
            x="canonical_product_name",
            y="product_price",
            color="platform",
            barmode="group",
            color_discrete_map=PLATFORM_COLORS,
            labels={"canonical_product_name": "Producto", "product_price": "Precio promedio (MXN)", "platform": "Plataforma"},
            title="Posicionamiento de precio por producto y plataforma",
        )
        fig_price.update_layout(legend_title_text="Plataforma")
        st.plotly_chart(fig_price, width="stretch")

    with chart_col2:
        fig_delivery = px.box(
            df,
            x="platform",
            y="delivery_time_avg",
            color="platform",
            color_discrete_map=PLATFORM_COLORS,
            labels={"platform": "Plataforma", "delivery_time_avg": "Tiempo promedio (min)"},
            title="Diferencias de tiempo de entrega por plataforma",
            points="outliers",
        )
        st.plotly_chart(fig_delivery, width="stretch")

    chart_col3, chart_col4 = st.columns(2)

    with chart_col3:
        promo_stats = (
            df.groupby("platform")
            .agg(tasa_descuento=("discount_active", "mean"))
            .reset_index()
        )
        promo_stats["porcentaje"] = promo_stats["tasa_descuento"] * 100

        fig_promo = px.bar(
            promo_stats,
            x="platform",
            y="porcentaje",
            color="platform",
            labels={"platform": "Plataforma", "porcentaje": "% de registros"},
            title="Diferencias de descuentos activos por plataforma",
            color_discrete_map=PLATFORM_COLORS,
        )
        st.plotly_chart(fig_promo, width="stretch")

    with chart_col4:
        zone_price = (
            df.groupby(["zone_type", "platform"])["total_price"]
            .mean()
            .reset_index()
            .pivot(index="zone_type", columns="platform", values="total_price")
        )
        zone_price = zone_price.rename(index=ZONE_LABELS)
        fig_zone = px.imshow(
            zone_price.round(2),
            aspect="auto",
            labels={"x": "Plataforma", "y": "Zona", "color": "Precio total (MXN)"},
            title="Variabilidad geográfica del precio total",
            text_auto=True,
            color_continuous_scale="Blues",
        )
        st.plotly_chart(fig_zone, width="stretch")

    city_comp = (
        df.groupby(["city", "platform"])
        .agg(
            precio_total_prom=("total_price", "mean"),
            tiempo_entrega_prom=("delivery_time_avg", "mean"),
            tasa_descuento=("discount_active", "mean"),
        )
        .reset_index()
    )
    city_comp["tasa_descuento"] = city_comp["tasa_descuento"] * 100

    fig_city = px.bar(
        city_comp,
        x="city",
        y="precio_total_prom",
        color="platform",
        barmode="group",
        color_discrete_map=PLATFORM_COLORS,
        labels={
            "city": "Ciudad",
            "precio_total_prom": "Precio total promedio (MXN)",
            "platform": "Plataforma",
        },
        title="Competitividad por ciudad (precio total promedio)",
    )
    fig_city.update_layout(legend_title_text="Plataforma")
    st.plotly_chart(fig_city, width="stretch")

    st.markdown("## Top 5 Insights Accionables")

    insights: list[dict[str, str]] = []
    gemini_api_key = os.getenv("GEMINI_API_KEY", "")
    local_insights = compute_insights(df)

    if insight_mode == "Insights IA" and gemini_api_key:
        with st.spinner("Generando insights IA (Gemini)..."):
            insights, gemini_error = generate_gemini_insights(df, gemini_api_key)
        if gemini_error or len(insights) != 5:
            print(f"[dashboard] Gemini no utilizable: {gemini_error}")
            insights = _merge_insights(local_insights, _completion_insights(df), limit=5)
    else:
        insights = _merge_insights(local_insights, _completion_insights(df), limit=5)

    if not insights:
        st.info("No hay suficientes datos para generar insights accionables.")
    else:
        for insight in insights:
            st.markdown(
                (
                    '<div class="insight-card">'
                    f"<b>{insight['title']}</b><br>"
                    f"<b>Finding:</b> {insight['finding']}<br>"
                    f"<b>Impacto:</b> {insight['impact']}<br>"
                    f"<b>Recomendación:</b> {insight['recommendation']}"
                    "</div>"
                ),
                unsafe_allow_html=True,
            )

    st.markdown("---")

    html_report = _build_dashboard_html(
        summary_table=summary_table,
        insights=insights,
        kpis=kpis,
        charts={
            "fig_price": fig_price,
            "fig_delivery": fig_delivery,
            "fig_promo": fig_promo,
            "fig_zone": fig_zone,
            "fig_city": fig_city,
        },
        filters={
            "Fuente": selected_csv,
            "Vertical": selected_verticals,
            "Plataforma": selected_platforms,
            "Ciudad": selected_cities,
            "Zona": selected_zones,
            "Producto": selected_products,
        },
    )

    timestamp = datetime.now().strftime('%Y%m%d_%H%M')
    html_report_name = f"reporte_competitivo_{timestamp}.html"
    if html_report is None:
        st.error("No se pudo generar el reporte descargable. Por favor revisa los datos e intenta de nuevo.")
    else:
        st.download_button(
            "Descargar reporte",
            data=html_report.encode("utf-8"),
            file_name=html_report_name,
            mime="text/html",
            width="stretch",
        )


if __name__ == "__main__":
    main()