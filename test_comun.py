import unittest
from datetime import datetime, timedelta, timezone
from decimal import Decimal

from comun import (
    Cotizacion, ErrorValidacion, a_decimal, a_json, centimos, desde_iso,
    estado_dato, iso, minutos_arriba, texto_eur, texto_numero,
)

T0 = datetime(2026, 12, 8, 15, 0, 0, tzinfo=timezone.utc)


def cotizacion(fecha=T0, abierto=True, precio=Decimal("1")):
    return Cotizacion("SAN.MC", "Santander", precio, "EUR", "EQUITY", fecha, abierto)


class TestComun(unittest.TestCase):
    def test_c1_a_c5_a_decimal(self):
        with self.assertRaises(TypeError):
            a_decimal(1.5)
        with self.assertRaises(TypeError):
            a_decimal(True)
        self.assertEqual(a_decimal("4.50"), Decimal("4.50"))
        with self.assertRaisesRegex(ErrorValidacion, "Número no válido: «abc»"):
            a_decimal("abc")
        with self.assertRaises(ErrorValidacion):
            a_decimal("NaN")

    def test_c6_centimos(self):
        self.assertEqual(centimos(Decimal("2.505")), Decimal("2.51"))

    def test_c7_a_c12_formato(self):
        self.assertEqual(texto_numero(Decimal("1234567.5")), "1.234.567,50")
        self.assertEqual(texto_numero(Decimal("-0.5")), "-0,50")
        self.assertEqual(texto_numero(Decimal("4.1234")), "4,1234")
        self.assertEqual(texto_numero(Decimal("999")), "999,00")
        self.assertEqual(texto_numero(Decimal("-0.00")), "0,00")
        self.assertEqual(texto_eur(Decimal("100000")), "100.000,00 EUR")

    def test_c13_fechas(self):
        self.assertEqual(iso(T0), "2026-12-08T15:00:00Z")
        self.assertEqual(desde_iso("2026-12-08T15:00:00Z"), T0)

    def test_c14_minutos_arriba(self):
        self.assertEqual(minutos_arriba(1201), 21)
        self.assertEqual(minutos_arriba(1200), 20)

    def test_c15_a_c17_estado(self):
        self.assertEqual(estado_dato(cotizacion(T0 - timedelta(seconds=1200)), T0), "en_hora")
        self.assertEqual(estado_dato(cotizacion(T0 - timedelta(seconds=1201)), T0), "retrasado")
        self.assertEqual(estado_dato(cotizacion(abierto=False), T0), "cerrado")
        self.assertEqual(estado_dato(None, T0), "no_disponible")

    def test_c18_a_json(self):
        self.assertEqual(
            a_json({"a": Decimal("1.50"), "b": [T0]}),
            {"a": "1.50", "b": ["2026-12-08T15:00:00Z"]},
        )

    def test_c19_precio_no_valido(self):
        with self.assertRaises(ValueError):
            cotizacion(precio=Decimal("0"))


if __name__ == "__main__":
    unittest.main()
