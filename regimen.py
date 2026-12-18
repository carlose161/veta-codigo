"""Régimen de mercado (decisión de Carlos, 18 dic 2026).

El filtro de tendencia de cada ticker usa medias de 50 y 200 días y reacciona tarde a un giro general del mercado.
Este módulo mira el mercado entero con una media corta:

  ALCISTA : SPY y QQQ cierran SOBRE su media de 20 días
  BAJISTA : SPY y QQQ cierran BAJO su media de 20 días
  MIXTO   : uno arriba y otro abajo (o sin datos)

Se usa el cierre de la sesión ANTERIOR (sin mirar el futuro), igual en el backtest y en vivo.
Uso: python3 regimen.py   → imprime el régimen de hoy y de las últimas sesiones
"""
from common import daily_bars, indicators, now_ny

INDICES = ("SPY", "QQQ")
_cache = {}


def _serie(sym):
    if sym not in _cache:
        bars, _ = daily_bars(sym, "2y")
        ind = indicators(bars)
        _cache[sym] = {b["t"]: (ind["c"][i], ind["sma20"][i]) for i, b in enumerate(bars)}
    return _cache[sym]


def por_fecha():
    """{fecha: régimen al CIERRE de esa fecha}."""
    series = [_serie(s) for s in INDICES]
    fechas = sorted(set(series[0]) & set(series[1]))
    out = {}
    for d in fechas:
        arriba = []
        for s in series:
            c, m = s[d]
            arriba.append(None if m is None else c > m)
        if None in arriba:
            out[d] = "MIXTO"
        elif all(arriba):
            out[d] = "ALCISTA"
        elif not any(arriba):
            out[d] = "BAJISTA"
        else:
            out[d] = "MIXTO"
    return out


def para_sesion(fecha, tabla=None):
    """Régimen vigente DURANTE la sesión `fecha` = el del último cierre anterior a esa fecha."""
    tabla = tabla or por_fecha()
    prev = [d for d in tabla if d < fecha]
    return tabla[max(prev)] if prev else "MIXTO"


def hoy():
    return para_sesion(now_ny().strftime("%Y-%m-%d"))


if __name__ == "__main__":
    t = por_fecha()
    for d in sorted(t)[-10:]:
        print(d, t[d])
    print("Régimen para hoy (cierre anterior):", hoy())
