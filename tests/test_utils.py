"""
tests/test_utils.py — Tests básicos del sistema
Cubre: parseo de precios, parseo de tiempos, modelos de datos
"""

import sys
import os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pytest
from utils.anti_detection import parse_price_mxn, parse_delivery_time
from models import ScrapedProduct


class TestParsePriceMXN:
    def test_simple_price(self):
        assert parse_price_mxn("$125.00") == 125.00

    def test_price_with_thousands(self):
        assert parse_price_mxn("$1,250.50") == 1250.50

    def test_price_no_symbol(self):
        assert parse_price_mxn("89") == 89.0

    def test_mx_prefix(self):
        assert parse_price_mxn("MX$45.50") == 45.50

    def test_none_input(self):
        assert parse_price_mxn(None) is None

    def test_empty_string(self):
        assert parse_price_mxn("") is None

    def test_non_numeric(self):
        assert parse_price_mxn("Gratis") is None

    def test_price_with_spaces(self):
        result = parse_price_mxn("$ 99.90 ")
        assert result == 99.90


class TestParseDeliveryTime:
    def test_range_format(self):
        min_t, max_t = parse_delivery_time("25-35 min")
        assert min_t == 25
        assert max_t == 35

    def test_single_value(self):
        min_t, max_t = parse_delivery_time("30 min")
        assert min_t == 30
        assert max_t == 30

    def test_spanish_range(self):
        min_t, max_t = parse_delivery_time("20 a 40 min")
        assert min_t == 20
        assert max_t == 40

    def test_with_tilde(self):
        min_t, max_t = parse_delivery_time("~45 min")
        assert min_t == 45

    def test_none_input(self):
        min_t, max_t = parse_delivery_time(None)
        assert min_t is None
        assert max_t is None

    def test_empty_string(self):
        min_t, max_t = parse_delivery_time("")
        assert min_t is None


class TestScrapedProduct:
    def test_csv_headers_not_empty(self):
        headers = ScrapedProduct.csv_headers()
        assert len(headers) > 0

    def test_to_dict_has_all_fields(self):
        p = ScrapedProduct(
            platform="rappi",
            address_id="cdmx_centro",
            canonical_product_id="big_mac",
            product_price=125.00,
        )
        d = p.to_dict()
        assert d["platform"] == "rappi"
        assert d["product_price"] == 125.00
        assert "delivery_fee" in d
        assert "service_fee" in d
        assert "total_price" in d

    def test_optional_fields_default_none(self):
        p = ScrapedProduct()
        assert p.product_price is None
        assert p.delivery_fee is None
        assert p.service_fee is None

    def test_scrape_status_default(self):
        p = ScrapedProduct()
        assert p.scrape_status == "success"


class TestDemoDataGeneration:
    def test_generates_correct_count(self):
        """Registros = direcciones × plataformas × productos configurados."""
        import sys, os
        sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
        from generate_demo_data import generate_demo_data
        from config import ADDRESSES, CANONICAL_PRODUCTS
        import tempfile
        
        with tempfile.NamedTemporaryFile(suffix=".csv", delete=False) as f:
            path = f.name
        
        records, _ = generate_demo_data(output_path=path)
        expected = len(ADDRESSES) * 3 * len(CANONICAL_PRODUCTS)
        assert len(records) == expected

    def test_all_prices_positive(self):
        from generate_demo_data import generate_demo_data
        import tempfile
        
        with tempfile.NamedTemporaryFile(suffix=".csv", delete=False) as f:
            path = f.name
        
        records, _ = generate_demo_data(output_path=path)
        for r in records:
            if r.product_price is not None:
                assert r.product_price > 0, f"Precio negativo en {r.platform}/{r.canonical_product_id}"
            if r.delivery_fee is not None:
                assert r.delivery_fee >= 0

    def test_all_platforms_represented(self):
        from generate_demo_data import generate_demo_data
        import tempfile
        
        with tempfile.NamedTemporaryFile(suffix=".csv", delete=False) as f:
            path = f.name
        
        records, _ = generate_demo_data(output_path=path)
        platforms = {r.platform for r in records}
        assert platforms == {"rappi", "ubereats", "didi"}
