import unittest
import threading
from datetime import datetime, timedelta
from decimal import Decimal

import mercado
from comun import UTC, ErrorMercado, ErrorValidacion

T0 = datetime(2026, 12, 8, 15, 0, tzinfo=UTC)
T0E = 1796742000
ERROR_404 = b'{"chart":{"result":null,"error":{"code":"Not Found","description":"No data found, symbol may be delisted"}}}'


def respuesta(simbolo, precio, divisa="USD", tipo="EQUITY", hora=T0E - 120,
              inicio=T0E - 3600, fin=T0E + 3600, tiempos=(), cierres=(), hint=None):
    hint_json = ',"priceHint":%d' % hint if hint is not None else ""
    return ('{"chart":{"result":[{"meta":{"currency":"%s","symbol":"%s","instrumentType":"%s",'
            '"regularMarketPrice":%s,"regularMarketTime":%d,"shortName":"Nombre %s"%s,'
            '"currentTradingPeriod":{"regular":{"start":%d,"end":%d}}},'
            '"timestamp":[%s],"indicators":{"quote":[{"close":[%s]}]}}],"error":null}}'
            % (divisa, simbolo, tipo, precio, hora, simbolo, hint_json, inicio, fin,
               ",".join(str(t) for t in tiempos), ",".join(cierres))).encode()


class Falso:
    def __init__(self, respuestas):
        self.respuestas = respuestas
        self.llamadas = []

    def __call__(self, url):
        self.llamadas.append(url)
        valor = self.respuestas[url]
        if isinstance(valor, Exception):
            raise valor
        return valor


class TestMercado(unittest.TestCase):
    def preparar(self, simbolo, contenido):
        url = mercado.construir_url(simbolo, "1d")
        falso = Falso({url: contenido})
        reloj = [T0]
        return mercado.Yahoo(descargar=falso, reloj=lambda: reloj[0]), falso, reloj

    def test_y1_cotizacion(self):
        yahoo, falso, _ = self.preparar("AAPL", respuesta("AAPL", "242.84"))
        c = yahoo.cotizacion("aapl")
        self.assertEqual(c.precio, Decimal("242.84"))
        self.assertIsInstance(c.precio, Decimal)
        self.assertEqual((c.divisa, c.tipo), ("USD", "EQUITY"))
        self.assertEqual(c.fecha, datetime(2026, 12, 8, 14, 58, tzinfo=UTC))
        self.assertTrue(c.abierto)
        self.assertEqual(c.nombre, "Nombre AAPL")
        self.assertEqual(c.fuente, "Yahoo Finance (API no documentada)")
        self.assertEqual(falso.llamadas, [mercado.URL_BASE + "AAPL?range=1d&interval=5m"])

    def test_y2_gbp_pence_and_gaps(self):
        contenido = respuesta("VOD.L", "72.5", "GBp", tiempos=(T0E-7200, T0E-3600, T0E), cierres=("72.0", "null", "73.0"))
        yahoo, _, _ = self.preparar("VOD.L", contenido)
        s = yahoo.serie("VOD.L", "1d")
        self.assertEqual((s.cotizacion.precio, s.divisa), (Decimal("0.725"), "GBP"))
        self.assertEqual(s.puntos, ((T0-timedelta(hours=2), Decimal("0.720")), (T0, Decimal("0.730"))))

    def test_y3_indice(self):
        yahoo, falso, _ = self.preparar("^IBEX", respuesta("^IBEX", "11850.3", "EUR", "INDEX"))
        self.assertEqual(yahoo.cotizacion("^IBEX").tipo, "INDEX")
        self.assertEqual(falso.llamadas[0], mercado.URL_BASE + "%5EIBEX?range=1d&interval=5m")

    def test_y4_cambio(self):
        yahoo, falso, _ = self.preparar("EURUSD=X", respuesta("EURUSD=X", "1.0843", "USD", "CURRENCY"))
        self.assertEqual(yahoo.cambio_eurusd().precio, Decimal("1.0843"))
        self.assertEqual(falso.llamadas[0], mercado.URL_BASE + "EURUSD=X?range=1d&interval=5m")

    def test_y5_cerrado(self):
        yahoo, _, _ = self.preparar("AAPL", respuesta("AAPL", "10", inicio=T0E+3600, fin=T0E+7200))
        self.assertFalse(yahoo.cotizacion("AAPL").abierto)

    def test_y6_404(self):
        yahoo, _, _ = self.preparar("ZZZZ", ERROR_404)
        with self.assertRaisesRegex(ErrorMercado, "Yahoo no tiene datos de ZZZZ: No data found, symbol may be delisted"):
            yahoo.cotizacion("ZZZZ")

    def test_y7_json_invalido(self):
        yahoo, _, _ = self.preparar("AAPL", b"<html>")
        with self.assertRaisesRegex(ErrorMercado, "Respuesta de Yahoo no válida para AAPL"):
            yahoo.cotizacion("AAPL")

    def test_y8_precio_cero(self):
        yahoo, _, _ = self.preparar("AAPL", respuesta("AAPL", "0"))
        with self.assertRaisesRegex(ErrorMercado, "Respuesta de Yahoo sin precio para AAPL"):
            yahoo.cotizacion("AAPL")

    def test_y9_cache_59_y_60(self):
        yahoo, falso, reloj = self.preparar("AAPL", respuesta("AAPL", "10"))
        yahoo.cotizacion("AAPL")
        reloj[0] += timedelta(seconds=59)
        yahoo.cotizacion("AAPL")
        self.assertEqual(len(falso.llamadas), 1)
        reloj[0] += timedelta(seconds=1)
        yahoo.cotizacion("AAPL")
        self.assertEqual(len(falso.llamadas), 2)

    def test_y10_cachea_errores(self):
        err = ErrorMercado("No se pudo conectar con Yahoo Finance")
        yahoo, falso, reloj = self.preparar("AAPL", err)
        for delta in (0, 30):
            reloj[0] = T0 + timedelta(seconds=delta)
            with self.assertRaisesRegex(ErrorMercado, "No se pudo conectar con Yahoo Finance"):
                yahoo.cotizacion("AAPL")
        self.assertEqual(len(falso.llamadas), 1)

    def test_y11_reutiliza_cualquier_rango(self):
        url = mercado.construir_url("AAPL", "1mo")
        falso = Falso({url: respuesta("AAPL", "10")})
        reloj = [T0]
        yahoo = mercado.Yahoo(descargar=falso, reloj=lambda: reloj[0])
        yahoo.serie("AAPL", "1mo")
        reloj[0] += timedelta(seconds=10)
        yahoo.cotizacion("AAPL")
        self.assertEqual(falso.llamadas, [url])
        self.assertIn("range=1mo&interval=1d", falso.llamadas[0])

    def test_y12_rango(self):
        yahoo, falso, _ = self.preparar("AAPL", b"")
        with self.assertRaisesRegex(ErrorValidacion, "Rango no válido: use 1d, 5d, 1mo, 6mo, 1y o 5y"):
            yahoo.serie("AAPL", "2y")
        self.assertEqual(falso.llamadas, [])

    def test_y13_simbolo_invalido(self):
        yahoo, falso, _ = self.preparar("AAPL", b"")
        with self.assertRaisesRegex(ErrorValidacion, "Símbolo no válido: «A B»"):
            yahoo.cotizacion("a b")
        self.assertEqual(falso.llamadas, [])

    def test_y14_divisa_cambio_incorrecta(self):
        yahoo, _, _ = self.preparar("EURUSD=X", respuesta("EURUSD=X", "1.08", "EUR"))
        with self.assertRaisesRegex(ErrorMercado, "Tipo de cambio EUR/USD no válido"):
            yahoo.cambio_eurusd()

    def test_y15_default_descargar(self):
        yahoo = mercado.Yahoo()
        self.assertIs(yahoo._descargar, mercado.descargar_http)

    def test_y16_price_hint_redondea_cotizacion(self):
        yahoo, _, _ = self.preparar("AAPL", respuesta("AAPL", "238.10000610351562", hint=2))
        self.assertEqual(str(yahoo.cotizacion("AAPL").precio), "238.10")

    def test_y17_price_hint_redondea_serie(self):
        contenido = respuesta("AAPL", "10", hint=2, tiempos=(T0E,), cierres=("4.499999809265137",))
        yahoo, _, _ = self.preparar("AAPL", contenido)
        self.assertEqual(yahoo.serie("AAPL", "1d").puntos[0][1], Decimal("4.50"))

    def test_y18_divisa_sin_hint(self):
        yahoo, _, _ = self.preparar("EURUSD=X", respuesta("EURUSD=X", "1.08432102203369", "USD", "CURRENCY"))
        self.assertEqual(str(yahoo.cotizacion("EURUSD=X").precio), "1.0843")

    def test_y19_gbp_pence_price_hint(self):
        yahoo, _, _ = self.preparar("VOD.L", respuesta("VOD.L", "72.5", "GBp", hint=2))
        self.assertEqual(str(yahoo.cotizacion("VOD.L").precio), "0.7250")

    def test_y20_precio_se_redondea_a_cero(self):
        yahoo, _, _ = self.preparar("AAPL", respuesta("AAPL", "0.001", hint=2))
        with self.assertRaisesRegex(ErrorMercado, "Respuesta de Yahoo sin precio para AAPL"):
            yahoo.cotizacion("AAPL")

    def test_cache_con_escrituras_y_lecturas_concurrentes(self):
        respuestas = {}
        for i in range(40):
            s = f"T{i}"
            respuestas[mercado.construir_url(s, "1d")] = respuesta(s, "10")
        yahoo = mercado.Yahoo(descargar=lambda url: respuestas[url], intervalo_minimo=3600)
        errores = []
        inicio = threading.Barrier(9)
        def escritor(i):
            inicio.wait()
            try:
                yahoo.serie(f"T{i}", "1d")
                yahoo.cotizacion("T0")
            except BaseException as e:
                errores.append(e)
        hilos = [threading.Thread(target=escritor, args=(i,)) for i in range(8)]
        for h in hilos: h.start()
        inicio.wait()
        for _ in range(500):
            try: yahoo.cotizacion("T0")
            except ErrorMercado: pass
        for h in hilos: h.join()
        self.assertEqual(errores, [])


if __name__ == "__main__":
    unittest.main()
