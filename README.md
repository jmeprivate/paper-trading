# Paper trading

## Qué es
Simulación de operaciones con dinero ficticio. No se conecta con ningún bróker ni ofrece recomendaciones de inversión.

## Arrancar
Ejecuta `python servidor.py` y abre `http://127.0.0.1:8765/`.
La base de datos queda en `~/paper-trading-datos/cuenta.sqlite3` (en Windows, dentro de tu perfil de usuario).
Puedes cambiarla con `--datos RUTA`, el puerto con `--puerto 8765`, el capital con `--capital 100000.00`,
y las comisiones con `--comision-pct 0` y `--comision-min 1.00`.

## Pruebas
Desde esta carpeta ejecuta `python -m unittest -v`.

## Qué no hace
No modela dividendos, splits ni festivos; no opera GBP ni ETF; no admite varios usuarios, cortos ni fracciones de acciones.

## Límites de la fuente
Yahoo Finance usa una API no documentada que puede cambiar o dejar de responder. Los datos pueden estar retrasados.
El uso es personal; no se simulan horquilla de compra/venta ni deslizamiento.
