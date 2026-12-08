from __future__ import annotations

import argparse
import json
import os
import re
import secrets
import sys
import threading
import traceback
from datetime import date
from decimal import Decimal
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from comun import (ErrorMercado, ErrorValidacion, a_json, ahora_utc, centimos,
                   edad_segundos, estado_dato, iso, minutos_arriba)
import mercado
from mercado import Yahoo
from motor import Motor

HOST = "127.0.0.1"
PUERTO = 8765
MAX_CUERPO = 10_000


class ServidorHTTP(ThreadingHTTPServer):
    allow_reuse_address = False


CARPETA_WEB = Path(__file__).resolve().parent / "web"
ESTATICOS = {"/": ("index.html", "text/html; charset=utf-8"),
             "/index.html": ("index.html", "text/html; charset=utf-8"),
             "/app.js": ("app.js", "text/javascript; charset=utf-8"),
             "/style.css": ("style.css", "text/css; charset=utf-8")}
AVISO = "SIMULACIÓN: dinero ficticio, sin conexión con ningún bróker. No es una recomendación de inversión."
AVISO_COMPARATIVA = ("Patrimonio en EUR; ^IBEX en EUR, ^GSPC e ^IXIC en USD sin convertir. "
                     "Los índices son de precio (sin dividendos). Base 100 = primer día con foto del patrimonio.")
CSP = ("default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self'; connect-src 'self'; "
       "base-uri 'none'; form-action 'none'; frame-ancestors 'none'")
RE_ID = re.compile(r"^[0-9]{1,9}$")

DESCRIPCION_API = {
    "nombre": "Paper Trading API",
    "version": "1",
    "descripcion": "API para operar con el simulador de bolsa. Dinero ficticio, sin conexión con ningún bróker.",
    "autenticacion": "Cabecera Authorization: Bearer <token>",
    "endpoints": [
        {"metodo": "GET", "ruta": "/api/", "descripcion": "Descripción de la API y endpoints disponibles"},
        {"metodo": "GET", "ruta": "/api/cuenta", "descripcion": "Estado de la cuenta: efectivo, invertido, patrimonio, resultado"},
        {"metodo": "GET", "ruta": "/api/posiciones", "descripcion": "Posiciones abiertas con valoración de mercado actual"},
        {"metodo": "GET", "ruta": "/api/cotizacion?simbolo=X", "descripcion": "Cotización actual de un símbolo (ej. AAPL, SAN.MC)"},
        {"metodo": "GET", "ruta": "/api/serie?simbolo=X&rango=R", "descripcion": "Serie histórica de precios; rangos: 1d, 5d, 1mo, 6mo, 1y, 5y"},
        {"metodo": "GET", "ruta": "/api/ordenes", "descripcion": "Lista de órdenes (últimas 200)"},
        {"metodo": "GET", "ruta": "/api/orden/<id>", "descripcion": "Detalle de una orden por su id"},
        {"metodo": "GET", "ruta": "/api/movimientos", "descripcion": "Libro de movimientos (últimos 500)"},
        {"metodo": "GET", "ruta": "/api/panel", "descripcion": "Panel completo con índices y tipo de cambio (vista web)"},
        {"metodo": "GET", "ruta": "/api/comparativa", "descripcion": "Comparativa base 100 del patrimonio frente a índices"},
        {"metodo": "POST", "ruta": "/api/ordenes", "descripcion": "Crear orden de compra o venta",
         "cuerpo": {"simbolo": "AAPL", "lado": "compra|venta", "tipo": "mercado|limitada",
                    "cantidad": "10", "limite": "150.00 (solo si tipo=limitada)"}},
        {"metodo": "POST", "ruta": "/api/ordenes/vista-previa", "descripcion": "Previsualizar orden sin crearla (mismo cuerpo que crear)"},
        {"metodo": "POST", "ruta": "/api/ordenes/<id>/cancelar", "descripcion": "Cancelar una orden pendiente", "cuerpo": "{}"},
    ]
}


def describir(cot, ahora):
    edad = edad_segundos(cot, ahora)
    return {"precio": cot.precio, "divisa": cot.divisa, "fecha": cot.fecha,
            "edad_minutos": max(0, minutos_arriba(edad)), "estado": estado_dato(cot, ahora),
            "fuente": cot.fuente}


class App:
    def __init__(self, motor: Motor, mercado_proveedor, reloj=ahora_utc, api_token=None) -> None:
        self.motor = motor
        self.mercado = mercado_proveedor
        self.reloj = reloj
        self.api_token = api_token

    def _cot(self, simbolo):
        try:
            return self.mercado.cotizacion(simbolo), None
        except (ErrorMercado, ErrorValidacion) as e:
            return None, str(e)

    def _cambio(self):
        try:
            return self.mercado.cambio_eurusd(), None
        except (ErrorMercado, ErrorValidacion) as e:
            return None, str(e)

    def valoracion(self):
        posiciones = self.motor.valorar({})["posiciones"]
        precios, detalles = {}, {}
        cambio_pedido = False
        cambio = None
        for posicion in posiciones:
            s = posicion["simbolo"]
            cot, err = self._cot(s)
            if cot is None:
                precios[s] = None
            elif cot.divisa == "EUR":
                precios[s] = (cot.precio, Decimal(1))
            elif cot.divisa == "USD":
                if not cambio_pedido:
                    cambio, _ = self._cambio()
                    cambio_pedido = True
                precios[s] = (cot.precio, cambio.precio) if cambio else None
            else:
                precios[s] = None
            detalles[s] = {"mercado": describir(cot, self.reloj()) if cot else None, "error": err}
        return self.motor.valorar(precios), detalles

    def ciclo(self):
        self.motor.caducar_vencidas()
        for o in self.motor.ordenes_pendientes():
            try:
                cot, _ = self._cot(o["simbolo"])
                cambio = self._cambio()[0] if o["divisa"] == "USD" else None
                self.motor.evaluar_orden(o["id"], cot, cambio)
            except Exception:
                traceback.print_exc(file=sys.stderr)
        try:
            v, _ = self.valoracion()
            self.motor.guardar_foto(v)
        except Exception:
            traceback.print_exc(file=sys.stderr)

    def bucle(self, parar: threading.Event, intervalo: int = 60):
        while True:
            try:
                self.ciclo()
            except Exception:
                traceback.print_exc(file=sys.stderr)
            if parar.wait(intervalo):
                break

    def preparar_orden(self, datos):
        if not isinstance(datos, dict):
            raise ErrorValidacion("Se esperaba un objeto JSON")
        s = self.motor.normalizar_simbolo(datos.get("simbolo"))
        try:
            cot = self.mercado.cotizacion(s)
            cambio = self.mercado.cambio_eurusd() if cot.divisa == "USD" else None
        except ErrorMercado as e:
            raise ErrorMercado(f"No se puede crear la orden: {e}") from e
        return {"simbolo": s, "lado": datos.get("lado"), "tipo": datos.get("tipo"),
                "cantidad": datos.get("cantidad"), "limite": datos.get("limite"), "cot": cot, "cambio": cambio}

    def vista_previa(self, datos):
        return self.motor.previsualizar(**self.preparar_orden(datos))

    def crear_orden(self, datos):
        args = self.preparar_orden(datos)
        oid = self.motor.crear_orden(**args)
        self.motor.evaluar_orden(oid, args["cot"], args["cambio"])
        return {"orden": self.motor.orden(oid)}

    def cancelar(self, oid: int):
        return {"orden": self.motor.cancelar_orden(oid)}

    def panel(self):
        valor, detalles = self.valoracion()
        cuenta = {k: v for k, v in valor.items() if not isinstance(v, (list, dict))}
        posiciones = []
        for p in valor["posiciones"]:
            posiciones.append({**p, **detalles.get(p["simbolo"], {"mercado": None, "error": None})})
        indices = []
        for s, nombre in mercado.INDICES:
            try:
                cot = self.mercado.cotizacion(s)
                indices.append({"simbolo": s, "nombre": nombre, "mercado": describir(cot, self.reloj()), "error": None})
            except (ErrorMercado, ErrorValidacion) as e:
                indices.append({"simbolo": s, "nombre": nombre, "mercado": None, "error": str(e)})
        cambio, err = self._cambio()
        return {"aviso": AVISO, "generado": self.reloj(), "cuenta": cuenta,
                "faltan": valor["faltan"], "posiciones": posiciones, "indices": indices,
                "cambio": {"simbolo": mercado.SIMBOLO_CAMBIO, "nombre": "EUR/USD",
                           "mercado": describir(cambio, self.reloj()) if cambio else None, "error": err}}

    def cotizacion(self, simbolo):
        s = mercado.normalizar_simbolo(simbolo)
        cot = self.mercado.cotizacion(s)
        try:
            self.motor.normalizar_simbolo(s)
            motivo = self.motor.motivo_no_operable(s, cot)
        except ErrorValidacion as e:
            motivo = str(e)
        return {"simbolo": s, "nombre": cot.nombre, "tipo": cot.tipo,
                "mercado": describir(cot, self.reloj()), "operable": motivo is None,
                "motivo_no_operable": motivo}

    def serie(self, simbolo, rango):
        serie = self.mercado.serie(simbolo, rango)
        return {"simbolo": serie.simbolo, "rango": serie.rango, "divisa": serie.divisa,
                "puntos": [[fecha, precio] for fecha, precio in serie.puntos],
                "mercado": describir(serie.cotizacion, self.reloj())}

    def comparativa(self):
        fotos = self.motor.fotos_diarias()
        if not fotos:
            return {"aviso": AVISO_COMPARATIVA, "base": None, "series": [],
                    "mensaje": "Aún no hay fotos diarias del patrimonio."}
        base = fotos[0][0]
        dias = (self.reloj().date() - date.fromisoformat(base)).days
        rango = "1mo" if dias <= 25 else "6mo" if dias <= 175 else "1y" if dias <= 360 else "5y"

        def normalizar(puntos):
            puntos = [(d, v) for d, v in puntos if d >= base]
            if not puntos:
                return []
            b = puntos[0][1]
            return [[d, format(centimos(v * 100 / b), "f")] for d, v in puntos]

        series = [{"simbolo": "PATRIMONIO", "nombre": "Cartera simulada (EUR)",
                   "puntos": normalizar(fotos), "error": None}]
        for s, nombre in mercado.INDICES:
            try:
                datos = self.mercado.serie(s, rango)
                por_dia = {}
                for fecha, valor in datos.puntos:
                    por_dia[fecha.date().isoformat()] = valor
                series.append({"simbolo": s, "nombre": nombre,
                               "puntos": normalizar(list(por_dia.items())), "error": None})
            except (ErrorMercado, ErrorValidacion) as e:
                series.append({"simbolo": s, "nombre": nombre, "puntos": [], "error": str(e)})
        return {"aviso": AVISO_COMPARATIVA, "base": base, "series": series, "mensaje": None}

    def cuenta(self):
        valor, _ = self.valoracion()
        return {k: v for k, v in valor.items() if k != "posiciones"}

    def posiciones(self):
        valor, detalles = self.valoracion()
        posiciones = []
        for p in valor["posiciones"]:
            posiciones.append({**p, **detalles.get(p["simbolo"], {"mercado": None, "error": None})})
        return {"posiciones": posiciones}

    def orden_detalle(self, oid):
        return {"orden": self.motor.orden(oid)}


def crear_manejador(app):
    class Manejador(BaseHTTPRequestHandler):
        def log_message(self, fmt, *args):
            pass

        def _respuesta(self, codigo, contenido, tipo="application/json; charset=utf-8"):
            self.send_response(codigo)
            self.send_header("Content-Type", tipo)
            self.send_header("Content-Length", str(len(contenido)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("Content-Security-Policy", CSP)
            self.end_headers()
            self.wfile.write(contenido)

        def _json(self, codigo, obj):
            self._respuesta(codigo, json.dumps(a_json(obj), ensure_ascii=False).encode("utf-8"))

        def _error(self, codigo, texto):
            self._json(codigo, {"error": texto})

        def _es_agente(self):
            auth = self.headers.get("Authorization", "")
            if auth.startswith("Bearer ") and app.api_token:
                return secrets.compare_digest(auth[7:], app.api_token)
            return False

        def _host(self):
            p = self.server.server_address[1]
            if self.headers.get("Host") not in (f"127.0.0.1:{p}", f"localhost:{p}"):
                self._error(403, "Host no permitido")
                return False
            return True

        def do_GET(self):
            if not self._host():
                return
            partes = urlsplit(self.path)
            if partes.path in ESTATICOS:
                nombre, tipo = ESTATICOS[partes.path]
                try:
                    contenido = (CARPETA_WEB / nombre).read_bytes()
                except OSError:
                    self._error(404, "Ruta no encontrada")
                    return
                self._respuesta(200, contenido, tipo)
                return
            try:
                if partes.path == "/api/" or partes.path == "/api":
                    resultado = DESCRIPCION_API
                elif partes.path == "/api/cuenta":
                    resultado = app.cuenta()
                elif partes.path == "/api/posiciones":
                    resultado = app.posiciones()
                elif partes.path == "/api/panel":
                    resultado = app.panel()
                elif partes.path == "/api/ordenes":
                    resultado = {"ordenes": app.motor.ordenes()}
                elif partes.path == "/api/movimientos":
                    resultado = {"movimientos": app.motor.movimientos()}
                elif partes.path in ("/api/cotizacion", "/api/serie"):
                    q = parse_qs(partes.query, max_num_fields=5)
                    simbolos = q.get("simbolo")
                    if not simbolos:
                        raise ErrorValidacion("Falta el parámetro simbolo")
                    if partes.path == "/api/cotizacion":
                        resultado = app.cotizacion(simbolos[0])
                    else:
                        resultado = app.serie(simbolos[0], (q.get("rango") or ["1mo"])[0])
                elif partes.path == "/api/comparativa":
                    resultado = app.comparativa()
                else:
                    m = re.fullmatch(r"/api/orden/([0-9]{1,9})", partes.path)
                    if m:
                        resultado = app.orden_detalle(int(m.group(1)))
                    else:
                        self._error(404, "Ruta no encontrada")
                        return
                self._json(200, resultado)
            except ErrorValidacion as e:
                self._error(400, str(e))
            except ErrorMercado as e:
                self._error(503, str(e))
            except Exception:
                traceback.print_exc(file=sys.stderr)
                self._error(500, "Error interno")

        def do_POST(self):
            if not self._host():
                return
            agente = self._es_agente()
            if not agente:
                p = self.server.server_address[1]
                if "Origin" in self.headers and self.headers.get("Origin") not in (f"http://127.0.0.1:{p}", f"http://localhost:{p}"):
                    self._error(403, "Origen no permitido")
                    return
                if self.headers.get("X-Paper-Trading") != "1":
                    self._error(403, "Falta la cabecera X-Paper-Trading")
                    return
            if not (self.headers.get("Content-Type") or "").lower().startswith("application/json"):
                self._error(415, "El cuerpo debe ser JSON (Content-Type: application/json)")
                return
            raw_len = self.headers.get("Content-Length")
            if raw_len is None:
                self._error(411, "Falta Content-Length")
                return
            try:
                longitud = int(raw_len)
                if longitud < 0:
                    raise ValueError
            except ValueError:
                self._error(400, "Content-Length no válido")
                return
            if longitud > MAX_CUERPO:
                self.close_connection = True
                self._error(413, "Cuerpo demasiado grande (máximo 10000 bytes)")
                return
            try:
                cuerpo = self.rfile.read(longitud)
                if len(cuerpo) != longitud:
                    raise ValueError
                datos = json.loads(cuerpo.decode("utf-8"), parse_float=Decimal)
            except Exception:
                self._error(400, "JSON no válido")
                return
            try:
                if self.path == "/api/ordenes/vista-previa":
                    resultado, codigo = app.vista_previa(datos), 200
                elif self.path == "/api/ordenes":
                    resultado, codigo = app.crear_orden(datos), 201
                else:
                    m = re.fullmatch(r"/api/ordenes/([0-9]{1,9})/cancelar", self.path)
                    if not m:
                        self._error(404, "Ruta no encontrada")
                        return
                    resultado, codigo = app.cancelar(int(m.group(1))), 200
                self._json(codigo, resultado)
            except ErrorValidacion as e:
                self._error(400, str(e))
            except ErrorMercado as e:
                self._error(503, str(e))
            except Exception:
                traceback.print_exc(file=sys.stderr)
                self._error(500, "Error interno")

    return Manejador


def crear_servidor(app, puerto=PUERTO):
    error_libro = app.motor.verificar_libro()
    if error_libro is not None:
        raise RuntimeError(f"El libro de movimientos no es correcto: falla la huella del movimiento {error_libro}")
    servidor = ServidorHTTP((HOST, puerto), crear_manejador(app))
    servidor.daemon_threads = True
    return servidor


def dentro_del_repo(ruta):
    inicio = Path(__file__).resolve().parent
    repo = next((p for p in (inicio, *inicio.parents) if (p / ".git").exists()), None)
    if repo is None:
        return False
    objetivo = Path(ruta).resolve()
    try:
        objetivo.relative_to(repo.resolve())
        return True
    except ValueError:
        return False


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--puerto", type=int, default=8765)
    parser.add_argument("--datos", type=Path, default=Path(os.environ.get("USERPROFILE", Path.home())) / "paper-trading-datos")
    parser.add_argument("--capital", default="100000.00")
    parser.add_argument("--comision-pct", default="0")
    parser.add_argument("--comision-min", default="1.00")
    parser.add_argument("--api-token", default=None,
                        help="Token para autenticar agentes externos; si no se da, se genera uno automáticamente")
    args = parser.parse_args()
    if dentro_del_repo(args.datos):
        print("La base de datos no puede estar dentro del repositorio", file=sys.stderr)
        sys.exit(2)
    args.datos.mkdir(parents=True, exist_ok=True)
    api_token = args.api_token or secrets.token_urlsafe(32)
    motor = Motor(args.datos / "cuenta.sqlite3", capital_inicial=args.capital,
                  comision_pct=args.comision_pct, comision_min=args.comision_min)
    app = App(motor, Yahoo(), api_token=api_token)
    servidor = crear_servidor(app, args.puerto)
    parar = threading.Event()
    hilo = threading.Thread(target=app.bucle, args=(parar,), daemon=True)
    hilo.start()
    puerto = servidor.server_address[1]
    print(f"Paper trading (simulación) en http://127.0.0.1:{puerto}/  -  Ctrl+C para parar")
    print(f"API token para agentes: {api_token}")
    try:
        servidor.serve_forever()
    except KeyboardInterrupt:
        parar.set()
        servidor.shutdown()
        servidor.server_close()


if __name__ == "__main__":
    main()
