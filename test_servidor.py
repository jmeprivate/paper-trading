"""Pruebas de aceptación del paquete servidor; requieren motor.py y mercado.py."""
import http.client
import json
import tempfile
import threading
import unittest
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path

import mercado
import servidor
from comun import Cotizacion, ErrorMercado
from motor import Motor

T0 = datetime(2026, 12, 8, 15, 0, tzinfo=timezone.utc)


class ProveedorFalso:
    def __init__(self):
        self.cotizaciones = {}
        self.series = {}
        self.llamadas = []
        self.caido = False

    def _fallo(self):
        if self.caido:
            raise ErrorMercado("No se pudo conectar con Yahoo Finance")

    def cotizacion(self, simbolo):
        self.llamadas.append(simbolo)
        self._fallo()
        if simbolo not in self.cotizaciones:
            raise ErrorMercado(f"Yahoo no tiene datos de {simbolo}")
        valor = self.cotizaciones[simbolo]
        if isinstance(valor, Exception):
            raise valor
        return valor

    def cambio_eurusd(self):
        self.llamadas.append(mercado.SIMBOLO_CAMBIO)
        self._fallo()
        if mercado.SIMBOLO_CAMBIO not in self.cotizaciones:
            raise ErrorMercado(f"Yahoo no tiene datos de {mercado.SIMBOLO_CAMBIO}")
        valor = self.cotizaciones[mercado.SIMBOLO_CAMBIO]
        if isinstance(valor, Exception):
            raise valor
        return valor

    def serie(self, simbolo, rango):
        self.llamadas.append(simbolo)
        self._fallo()
        valor = self.series.get((simbolo, rango))
        if isinstance(valor, Exception):
            raise valor
        if valor is None:
            raise ErrorMercado(f"Yahoo no tiene datos de {simbolo}")
        return valor


class ServidorTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.reloj = [T0]
        self.motor = Motor(Path(self.tmp.name) / "cuenta.sqlite3", reloj=lambda: self.reloj[0])
        self.proveedor = ProveedorFalso()
        self.proveedor.cotizaciones["SAN.MC"] = Cotizacion(
            "SAN.MC", "Nombre SAN.MC", Decimal("4.50"), "EUR", "EQUITY", T0-timedelta(seconds=60), True)
        for s, _ in mercado.INDICES:
            self.proveedor.cotizaciones[s] = Cotizacion(s, s, Decimal("100"), "EUR", "INDEX", T0, True)
        self.app = servidor.App(self.motor, self.proveedor, reloj=lambda: self.reloj[0])
        self.httpd = servidor.crear_servidor(self.app, 0)
        self.hilo = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.hilo.start()
        self.puerto = self.httpd.server_address[1]

    def tearDown(self):
        self.httpd.shutdown()
        self.httpd.server_close()
        self.hilo.join(timeout=2)
        self.tmp.cleanup()

    def request(self, method, path, body=None, headers=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.puerto)
        conn.request(method, path, body=body, headers=headers or {})
        response = conn.getresponse()
        raw = response.read()
        result = (response.status, response.getheader("Content-Type"), response.getheaders(), raw)
        conn.close()
        return result

    def post_json(self, path, objeto, extra=None):
        headers = {"Content-Type": "application/json", "X-Paper-Trading": "1"}
        headers.update(extra or {})
        return self.request("POST", path, json.dumps(objeto), headers)

    def test_estatico_y_cabeceras_seguras(self):
        status, tipo, headers, _ = self.request("GET", "/")
        self.assertEqual(status, 200)
        self.assertEqual(tipo, "text/html; charset=utf-8")
        self.assertEqual(dict(headers)["Content-Security-Policy"], servidor.CSP)
        self.assertEqual(dict(headers)["Cache-Control"], "no-store")

    def test_segundo_bind_del_puerto_falla_y_libro_invalido_no_arranca(self):
        puerto = self.httpd.server_address[1]
        with self.assertRaises(OSError):
            servidor.crear_servidor(self.app, puerto)
        with self.motor._transaccion() as con:
            con.execute("DROP TRIGGER mov_sin_update")
            con.execute("UPDATE movimientos SET importe_eur='1.00' WHERE tipo='deposito'")
        with self.assertRaisesRegex(RuntimeError, "movimiento 1"):
            servidor.crear_servidor(self.app, 0)

    def test_validacion_host_origen_y_cabecera_de_orden(self):
        status, _, _, raw = self.request("GET", "/api/panel", headers={"Host": "ejemplo.com"})
        self.assertEqual((status, json.loads(raw)), (403, {"error": "Host no permitido"}))
        self.assertEqual(self.post_json("/api/ordenes", {}, {"Origin": "http://ejemplo.com"})[0], 403)
        r = self.request("POST", "/api/ordenes", "{}", {"Content-Type": "application/json"})
        self.assertEqual(json.loads(r[3]), {"error": "Falta la cabecera X-Paper-Trading"})

    def test_cuerpo_y_rutas_no_publicadas(self):
        r = self.request("POST", "/api/ordenes", "{}", {"Content-Type": "text/plain", "X-Paper-Trading": "1"})
        self.assertEqual(r[0], 415)
        r = self.request("POST", "/api/ordenes", "{no json", {"Content-Type": "application/json", "X-Paper-Trading": "1"})
        self.assertEqual((r[0], json.loads(r[3])), (400, {"error": "JSON no válido"}))
        for path in ("/motor.py", "/../motor.py", "/web/"):
            self.assertEqual(self.request("GET", path)[0], 404)

    def test_longitud_sin_cuerpo_demasiado_grande(self):
        conn = http.client.HTTPConnection("127.0.0.1", self.puerto)
        conn.putrequest("POST", "/api/ordenes")
        conn.putheader("Content-Type", "application/json")
        conn.putheader("X-Paper-Trading", "1")
        conn.putheader("Content-Length", "20000")
        conn.endheaders()
        response = conn.getresponse()
        self.assertEqual((response.status, json.loads(response.read())),
                         (413, {"error": "Cuerpo demasiado grande (máximo 10000 bytes)"}))
        conn.close()

    def test_post_sin_content_length(self):
        conn = http.client.HTTPConnection("127.0.0.1", self.puerto)
        conn.putrequest("POST", "/api/ordenes")
        conn.putheader("Content-Type", "application/json")
        conn.putheader("X-Paper-Trading", "1")
        conn.endheaders()
        response = conn.getresponse()
        self.assertEqual(response.status, 411)
        conn.close()

    def test_previsualizar_y_crear_orden(self):
        datos = {"simbolo": "SAN.MC", "lado": "compra", "tipo": "mercado", "cantidad": "10"}
        r = self.post_json("/api/ordenes/vista-previa", datos)
        self.assertEqual(r[0], 200)
        self.assertEqual(json.loads(r[3])["reserva_eur"], "48.25")
        r = self.post_json("/api/ordenes", datos)
        self.assertEqual(r[0], 201)
        self.assertEqual(json.loads(r[3])["orden"]["estado"], "ejecutada")
        panel = json.loads(self.request("GET", "/api/panel")[3])
        self.assertEqual(panel["cuenta"]["efectivo"], "99954.00")
        self.assertEqual(panel["cuenta"]["patrimonio"], "99999.00")
        self.assertEqual(panel["cuenta"]["no_realizado"], "-1.00")

    def test_panel_tras_creacion_captura_caida_de_cotizacion(self):
        datos = {"simbolo": "SAN.MC", "lado": "compra", "tipo": "mercado", "cantidad": "10"}
        self.assertEqual(self.post_json("/api/ordenes", datos)[0], 201)
        self.proveedor.caido = True
        r = self.request("GET", "/api/panel")
        self.assertEqual(r[0], 200)
        panel = json.loads(r[3])
        self.assertIsNone(panel["cuenta"]["patrimonio"])
        self.assertEqual(panel["faltan"], ["SAN.MC"])
        self.assertIsNone(panel["posiciones"][0]["mercado"])

    def test_cantidad_decimal_json_rechazada(self):
        r = self.post_json("/api/ordenes", {"simbolo": "SAN.MC", "lado": "compra", "tipo": "mercado", "cantidad": 1.5})
        self.assertEqual((r[0], json.loads(r[3])), (400, {"error": "La cantidad debe ser un número entero de acciones entre 1 y 1000000"}))

    def test_orden_sin_cotizacion_devuelve_503(self):
        del self.proveedor.cotizaciones["SAN.MC"]
        r = self.post_json("/api/ordenes", {"simbolo": "SAN.MC", "lado": "compra", "tipo": "mercado", "cantidad": "10"})
        self.assertEqual((r[0], json.loads(r[3])), (503, {"error": "No se puede crear la orden: Yahoo no tiene datos de SAN.MC"}))

    def test_cancelar_orden_limitada_y_repetir(self):
        r = self.post_json("/api/ordenes", {"simbolo": "SAN.MC", "lado": "compra", "tipo": "limitada", "cantidad": "10", "limite": "4.40"})
        self.assertEqual((r[0], json.loads(r[3])["orden"]["estado"]), (201, "pendiente"))
        r = self.post_json("/api/ordenes/1/cancelar", {})
        self.assertEqual((r[0], json.loads(r[3])["orden"]["estado"]), (200, "cancelada"))
        r = self.post_json("/api/ordenes/1/cancelar", {})
        self.assertEqual((r[0], json.loads(r[3])), (400, {"error": "La orden 1 no está pendiente (estado: cancelada)"}))

    def test_ciclo_ejecuta_orden_pendiente_y_guarda_foto(self):
        self.proveedor.cotizaciones["SAN.MC"] = replace(self.proveedor.cotizaciones["SAN.MC"], abierto=False)
        r = self.post_json("/api/ordenes", {"simbolo": "SAN.MC", "lado": "compra", "tipo": "mercado", "cantidad": "10"})
        self.assertEqual(json.loads(r[3])["orden"]["estado"], "pendiente")
        self.proveedor.cotizaciones["SAN.MC"] = replace(self.proveedor.cotizaciones["SAN.MC"], abierto=True, fecha=T0-timedelta(seconds=60))
        self.app.ciclo()
        self.assertEqual(self.motor.orden(1)["estado"], "ejecutada")
        self.assertEqual(len(self.motor.fotos_diarias()), 1)

    def test_comparativa_normaliza_fotos_e_indices(self):
        fechas = [datetime(2026, 12, d, 20, tzinfo=timezone.utc) for d in (1, 2, 3)]
        for fecha, patrimonio in zip(fechas, ("100000.00", "101000.00", "99000.00")):
            self.reloj[0] = fecha
            self.motor.guardar_foto({"patrimonio": Decimal(patrimonio), "efectivo": Decimal(patrimonio), "invertido": Decimal(0)})
        self.reloj[0] = fechas[-1]
        def serie(simbolo, valores):
            cot = self.proveedor.cotizaciones[simbolo]
            puntos = tuple((datetime.fromisoformat(d + "T08:00:00+00:00"), Decimal(v)) for d, v in valores)
            return mercado.Serie(simbolo, "1mo", cot.divisa, puntos, cot)
        self.proveedor.series[("^IBEX", "1mo")] = serie("^IBEX", [("2026-12-01", "10000"), ("2026-12-02", "10100"), ("2026-12-03", "9950")])
        self.proveedor.series[("^GSPC", "1mo")] = serie("^GSPC", [("2026-12-02", "6000"), ("2026-12-03", "6060")])
        self.proveedor.series[("^IXIC", "1mo")] = ErrorMercado("x")
        r = self.request("GET", "/api/comparativa")
        self.assertEqual(r[0], 200)
        datos = json.loads(r[3])
        self.assertEqual(datos["base"], "2026-12-01")
        por_simbolo = {s["simbolo"]: s for s in datos["series"]}
        self.assertEqual(por_simbolo["PATRIMONIO"]["puntos"], [["2026-12-01", "100.00"], ["2026-12-02", "101.00"], ["2026-12-03", "99.00"]])
        self.assertEqual(por_simbolo["^IBEX"]["puntos"], [["2026-12-01", "100.00"], ["2026-12-02", "101.00"], ["2026-12-03", "99.50"]])
        self.assertEqual(por_simbolo["^GSPC"]["puntos"], [["2026-12-02", "100.00"], ["2026-12-03", "101.00"]])
        self.assertEqual((por_simbolo["^IXIC"]["puntos"], por_simbolo["^IXIC"]["error"]), ([], "x"))

    def test_cotizacion_de_indice_no_es_operable(self):
        r = self.request("GET", "/api/cotizacion?simbolo=%5EIBEX")
        self.assertEqual(r[0], 200)
        ficha = json.loads(r[3])
        self.assertFalse(ficha["operable"])
        self.assertEqual(ficha["motivo_no_operable"], "Ticker no válido: «^IBEX»")

    def test_panel_captura_caida_de_mercado(self):
        self.proveedor.caido = True
        r = self.request("GET", "/api/panel")
        self.assertEqual(r[0], 200)
        panel = json.loads(r[3])
        self.assertEqual(panel["cuenta"]["patrimonio"], "100000.00")
        self.assertTrue(all(i["mercado"] is None for i in panel["indices"]))

    def test_S22_panel_usa_reloj_para_describir_cotizacion(self):
        cotizacion = self.proveedor.cotizaciones["SAN.MC"]
        oid = self.motor.crear_orden("SAN.MC", "compra", "mercado", 1, None, cotizacion, None)
        self.motor.evaluar_orden(oid, cotizacion, None)
        r = self.request("GET", "/api/panel")
        self.assertEqual(r[0], 200)
        posicion = json.loads(r[3])["posiciones"][0]
        self.assertEqual(posicion["mercado"]["edad_minutos"], 1)
        self.assertEqual(posicion["mercado"]["estado"], "en_hora")

    def test_ticker_invalido_no_consulta_proveedor(self):
        r = self.post_json("/api/ordenes", {"simbolo": "^IBEX"})
        self.assertEqual(r[0], 400)
        self.assertEqual(json.loads(r[3])["error"], "Ticker no válido: «^IBEX»")
        self.assertEqual(self.proveedor.llamadas, [])

    def test_dentro_del_repo(self):
        self.assertTrue(servidor.dentro_del_repo(Path(servidor.__file__).parent / "x"))
        self.assertFalse(servidor.dentro_del_repo(Path(self.tmp.name)))


if __name__ == "__main__":
    unittest.main()
