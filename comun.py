from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal, ROUND_HALF_UP, InvalidOperation

UTC = timezone.utc
CENTIMO = Decimal("0.01")
MAX_EDAD_SEGUNDOS = 1200          # 20 minutos
FUENTE_YAHOO = "Yahoo Finance (API no documentada)"


class ErrorValidacion(Exception):
    """Dato del usuario incorrecto -> HTTP 400."""


class ErrorMercado(Exception):
    """Fuente de datos no disponible -> HTTP 503."""


def a_decimal(valor: object) -> Decimal:
    if isinstance(valor, bool):
        raise TypeError("Tipo no admitido para número: bool")
    if isinstance(valor, float):
        raise TypeError("float no permitido para dinero o cantidades")
    if isinstance(valor, Decimal):
        resultado = valor
    elif isinstance(valor, int):
        resultado = Decimal(valor)
    elif isinstance(valor, str):
        try:
            resultado = Decimal(valor.strip())
        except InvalidOperation:
            raise ErrorValidacion(f"Número no válido: «{valor}»") from None
    else:
        raise TypeError(f"Tipo no admitido para número: {type(valor).__name__}")
    if not resultado.is_finite():
        raise ErrorValidacion(f"Número no válido: «{valor}»")
    return resultado


def centimos(valor: Decimal) -> Decimal:
    return valor.quantize(CENTIMO, rounding=ROUND_HALF_UP)


def ahora_utc() -> datetime:
    return datetime.now(UTC).replace(microsecond=0)


def iso(momento: datetime) -> str:
    if momento.tzinfo is None:
        raise ValueError("Fecha sin zona horaria")
    return momento.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def desde_iso(texto: str) -> datetime:
    return datetime.strptime(texto, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC)


def texto_numero(valor: Decimal, min_decimales: int = 2) -> str:
    exponente = valor.as_tuple().exponent
    if exponente in ("F", "n") or exponente > -min_decimales:
        valor = valor.quantize(Decimal(1).scaleb(-min_decimales), rounding=ROUND_HALF_UP)
    s = format(valor, "f")
    signo = "-" if s.startswith("-") and valor != 0 else ""
    if s.startswith("-"):
        s = s[1:]
    entero, _, decimales = s.partition(".")
    grupos = []
    while entero:
        grupos.append(entero[-3:])
        entero = entero[:-3]
    entero_agrupado = ".".join(reversed(grupos))
    return signo + entero_agrupado + (("," + decimales) if decimales else "")


def texto_eur(valor: Decimal) -> str:
    return texto_numero(centimos(valor)) + " EUR"


@dataclass(frozen=True)
class Cotizacion:
    simbolo: str
    nombre: str
    precio: Decimal
    divisa: str
    tipo: str
    fecha: datetime
    abierto: bool
    fuente: str = FUENTE_YAHOO

    def __post_init__(self) -> None:
        if not isinstance(self.precio, Decimal) or self.precio <= 0:
            raise ValueError("Precio no válido")
        if self.fecha.tzinfo is None:
            raise ValueError("Fecha sin zona horaria")


def edad_segundos(cot: Cotizacion, ahora: datetime) -> int:
    return int((ahora - cot.fecha).total_seconds())


def minutos_arriba(segundos: int) -> int:
    return math.ceil(segundos / 60)


def estado_dato(cot: Cotizacion | None, ahora: datetime) -> str:
    if cot is None:
        return "no_disponible"
    if not cot.abierto:
        return "cerrado"
    edad = edad_segundos(cot, ahora)
    if edad < -60 or edad > MAX_EDAD_SEGUNDOS:
        return "retrasado"
    return "en_hora"


def a_json(obj):
    if isinstance(obj, Decimal):
        return format(obj, "f")
    if isinstance(obj, datetime):
        return iso(obj)
    if isinstance(obj, dict):
        return {clave: a_json(valor) for clave, valor in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [a_json(valor) for valor in obj]
    return obj
