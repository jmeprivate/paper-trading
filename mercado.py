from __future__ import annotations

import json
import re
import threading
import urllib.parse
import urllib.request
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal, ROUND_HALF_UP
from typing import Callable
from urllib.error import HTTPError, URLError

from comun import UTC, Cotizacion, ErrorMercado, ErrorValidacion, ahora_utc

URL_BASE = "https://query1.finance.yahoo.com/v8/finance/chart/"
RANGOS = {"1d": "5m", "5d": "15m", "1mo": "1d", "6mo": "1d", "1y": "1d", "5y": "1wk"}
INDICES = (("^IBEX", "IBEX 35"), ("^GSPC", "S&P 500"), ("^IXIC", "Nasdaq Composite"))
SIMBOLO_CAMBIO = "EURUSD=X"
RE_SIMBOLO = re.compile(r"^\^?[A-Z0-9][A-Z0-9.=\-]{0,19}$")
MAX_BYTES = 2_000_000


@dataclass(frozen=True)
class Serie:
    simbolo: str
    rango: str
    divisa: str
    puntos: tuple[tuple[datetime, Decimal], ...]
    cotizacion: Cotizacion


def normalizar_simbolo(simbolo: object) -> str:
    if not isinstance(simbolo, str):
        raise ErrorValidacion("Símbolo no válido")
    s = simbolo.strip().upper()
    if not RE_SIMBOLO.fullmatch(s):
        raise ErrorValidacion(f"Símbolo no válido: «{s}»")
    return s


def construir_url(simbolo: str, rango: str) -> str:
    return URL_BASE + urllib.parse.quote(simbolo, safe=".-=") + f"?range={rango}&interval={RANGOS[rango]}"


def descargar_http(url: str) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0", "Accept": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=10) as respuesta:
            cuerpo = respuesta.read(MAX_BYTES + 1)
    except HTTPError as e:
        if e.code == 404:
            cuerpo = e.read(MAX_BYTES)
        else:
            raise ErrorMercado(f"Yahoo respondió con el código {e.code}") from None
    except (URLError, TimeoutError, OSError):
        raise ErrorMercado("No se pudo conectar con Yahoo Finance") from None
    if len(cuerpo) > MAX_BYTES:
        raise ErrorMercado("Respuesta de Yahoo demasiado grande")
    return cuerpo


def analizar(contenido: bytes, simbolo: str, rango: str, ahora: datetime) -> Serie:
    try:
        datos = json.loads(contenido.decode("utf-8"), parse_float=Decimal)
    except Exception:
        raise ErrorMercado(f"Respuesta de Yahoo no válida para {simbolo}") from None
    if not isinstance(datos, dict) or not isinstance(datos.get("chart"), dict):
        raise ErrorMercado(f"Respuesta de Yahoo no válida para {simbolo}")
    chart = datos["chart"]
    error = chart.get("error")
    if isinstance(error, dict):
        raise ErrorMercado(f"Yahoo no tiene datos de {simbolo}: {error.get('description', '')}")
    resultado = chart.get("result")
    if not isinstance(resultado, list) or not resultado:
        raise ErrorMercado(f"Yahoo no tiene datos de {simbolo}")
    primero = resultado[0]
    meta = primero.get("meta") or {}
    precio = meta.get("regularMarketPrice")
    if isinstance(precio, bool) or not isinstance(precio, (Decimal, int)) or precio <= 0:
        raise ErrorMercado(f"Respuesta de Yahoo sin precio para {simbolo}")
    hora = meta.get("regularMarketTime")
    if not isinstance(hora, int) or isinstance(hora, bool):
        raise ErrorMercado(f"Respuesta de Yahoo sin hora para {simbolo}")
    fecha = datetime.fromtimestamp(hora, UTC)
    divisa = meta.get("currency") or "desconocida"
    divisor = Decimal(100) if divisa in ("GBp", "GBX") else Decimal(1)
    tipo = str(meta.get("instrumentType") or "desconocido")
    ph = meta.get("priceHint")
    if isinstance(ph, bool) or not isinstance(ph, int) or not 0 <= ph <= 8:
        ph = 4 if tipo == "CURRENCY" else 2
    decimales = ph + 2 if divisor == Decimal(100) else ph
    cuant = Decimal(1).scaleb(-decimales)
    if divisor == Decimal(100):
        divisa = "GBP"
    precio = (Decimal(precio) / divisor).quantize(cuant, rounding=ROUND_HALF_UP)
    if precio <= 0:
        raise ErrorMercado(f"Respuesta de Yahoo sin precio para {simbolo}")
    regular = (meta.get("currentTradingPeriod") or {}).get("regular") or {}
    start, end = regular.get("start"), regular.get("end")
    abierto = isinstance(start, int) and isinstance(end, int) and start <= int(ahora.timestamp()) < end
    nombre = str(meta.get("shortName") or meta.get("longName") or simbolo).strip()[:80]
    tiempos = primero.get("timestamp") or []
    cierres = (((primero.get("indicators") or {}).get("quote") or [{}])[0].get("close")) or []
    puntos = []
    for t, cierre in zip(tiempos, cierres):
        if cierre is None or isinstance(cierre, bool) or not isinstance(cierre, (Decimal, int)) or cierre <= 0:
            continue
        punto = (Decimal(cierre) / divisor).quantize(cuant, rounding=ROUND_HALF_UP)
        if punto > 0:
            puntos.append((datetime.fromtimestamp(t, UTC), punto))
    cot = Cotizacion(simbolo, nombre, precio, divisa, tipo, fecha, abierto)
    return Serie(simbolo, rango, divisa, tuple(puntos), cot)


class Yahoo:
    def __init__(self, descargar: Callable[[str], bytes] = descargar_http,
                 reloj: Callable[[], datetime] = ahora_utc, intervalo_minimo: int = 60) -> None:
        self._descargar = descargar
        self._reloj = reloj
        self._intervalo = intervalo_minimo
        self._cache: dict[tuple[str, str], tuple[datetime, Serie | ErrorMercado]] = {}
        self._candados: dict[tuple[str, str], threading.Lock] = {}
        self._candado = threading.Lock()

    def serie(self, simbolo: str, rango: str) -> Serie:
        s = normalizar_simbolo(simbolo)
        if rango not in RANGOS:
            raise ErrorValidacion("Rango no válido: use 1d, 5d, 1mo, 6mo, 1y o 5y")
        clave = (s, rango)
        with self._candado:
            lock = self._candados.setdefault(clave, threading.Lock())
        with lock:
            ahora = self._reloj()
            with self._candado:
                entrada = self._cache.get(clave)
            if entrada is not None and (ahora - entrada[0]).total_seconds() < self._intervalo:
                if isinstance(entrada[1], ErrorMercado):
                    raise entrada[1]
                return entrada[1]
            try:
                r: Serie | ErrorMercado = analizar(self._descargar(construir_url(s, rango)), s, rango, ahora)
            except ErrorMercado as e:
                r = e
            with self._candado:
                self._cache[clave] = (ahora, r)
            if isinstance(r, ErrorMercado):
                raise r
            return r

    def cotizacion(self, simbolo: str) -> Cotizacion:
        s = normalizar_simbolo(simbolo)
        ahora = self._reloj()
        with self._candado:
            recientes = [(momento, valor) for (sim, _), (momento, valor) in self._cache.items()
                         if sim == s and isinstance(valor, Serie) and
                         (ahora - momento).total_seconds() < self._intervalo]
        if recientes:
            return max(recientes, key=lambda x: x[0])[1].cotizacion
        return self.serie(s, "1d").cotizacion

    def cambio_eurusd(self) -> Cotizacion:
        c = self.cotizacion(SIMBOLO_CAMBIO)
        if c.divisa != "USD":
            raise ErrorMercado("Tipo de cambio EUR/USD no válido")
        return c
