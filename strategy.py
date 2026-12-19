"""Reglas de Peter (compartidas por peter.py, backtest.py y el libro). Solo COMPRA de CALL o PUT.

Tendencia (vela diaria i, al cierre):
  ALCISTA  : cierre > SMA50 > SMA200 y SMA50 subiendo (vs. hace 10 días)
  BAJISTA  : cierre < SMA50 < SMA200 y SMA50 bajando
  LATERAL  : cualquier otra cosa  → no se opera
  Fuerza   : ADX(14) ≥ 20 obligatorio para operar

Setups (señal al cierre; la entrada se activa al día siguiente solo si el precio rompe el disparador):
  CALL-PULLBACK : tendencia alcista, el mínimo tocó la SMA20 (±0.5 ATR) en los últimos 3 días,
                  RSI 40-60, vela alcista (cierre > apertura) → disparador = máximo del día + 0.05 ATR
  CALL-BREAKOUT : tendencia alcista, cierre > máximo de 20 días previos, volumen > 1.3× promedio,
                  RSI < 75 → disparador = máximo del día + 0.05 ATR
  PUT-REBOTE    : espejo de CALL-PULLBACK en tendencia bajista (el máximo tocó la SMA20, vela bajista)
  PUT-RUPTURA   : espejo de CALL-BREAKOUT (cierre < mínimo de 20 días, volumen > 1.3×, RSI > 25)

Niveles del subyacente:
  stop    = extremo de las últimas 5 velas ∓ 0.2 ATR, con distancia forzada entre 1.0 y 2.5 ATR
  objetivo= entrada ± 2 × riesgo (2R)

Gestión de la opción (idéntica en backtest y libro):
  - vencimiento 30-60 días (ideal 45), delta entre 0.35 y 0.60; todo el rango pesa igual (Carlos, 19 dic 2026).
    P["delta"] = 0.60 queda solo para los backtests con opción modelada.
  - SALIDA OBJETIVO : el subyacente toca el objetivo
  - SALIDA STOP     : el subyacente toca el stop, o la prima cae −50 %
  - BREAKEVEN       : si la prima llega a +40 %, el stop del subyacente pasa al precio de entrada
  - SALIDA EARNINGS : se cierra al cierre de la sesión previa a la fecha de resultados (no se apuesta al evento)
  - SALIDA TIEMPO   : 10 sesiones sin resolverse, o quedan ≤ 21 días al vencimiento
  - Tamaño: pérdida máx. por operación = 2 % del capital (prima × 50 %); prima total ≤ 5 % del capital
"""
P = dict(adx_min=20, rsi_pb=(40, 60), vol_mult=1.3, breakout_n=20, stop_min_atr=1.0, stop_max_atr=2.5,
         target_r=2.0, dte_target=45, dte_min=30, dte_max=60, delta=0.60, opt_stop=-0.50, be_trigger=0.40,
         max_days=10, min_dte_exit=21, risk_pct=0.02, prem_pct=0.05, prem_pct_apto=0.10, risk_pct_apto=0.05, exposicion_max=0.30,
         delta_min=0.35, delta_max=0.60,  # rango permitido del contrato (decisión del dueño, 5 dic; veto automático, 19 dic)
         setups=("CALL-BREAKOUT", "CALL-PULLBACK", "PUT-RUPTURA", "PUT-REBOTE"))

try:  # la revisión semanal puede ajustar parámetros en state/config.json → "parametros"
    from common import load as _load
    P.update({k: v for k, v in ((_load("config.json", {}) or {}).get("parametros") or {}).items() if k in P})
except Exception:
    pass

# Estado de cada setup según la evidencia (lo actualiza la revisión semanal tras cada backtest):
#   APTO       = backtest positivo en la lista de Warren y en el universo amplio → se puede recomendar con dinero real
#   SOLO PAPEL = sin evidencia suficiente o negativa → la mesa lo opera solo en el libro de papel
# Sin preferencia fija por ningún lado (decisión de Carlos, 5 dic 2026): todo empieza en SOLO PAPEL y la revisión
# semanal lo recalcula con la MISMA regla para los 4 setups (actualizar_estados).
ESTADO_SETUPS_DEFECTO = {"CALL-BREAKOUT": "SOLO PAPEL", "PUT-RUPTURA": "SOLO PAPEL",
                         "CALL-PULLBACK": "SOLO PAPEL", "PUT-REBOTE": "SOLO PAPEL",
                         "TENDENCIA-CALL": "SOLO PAPEL", "TENDENCIA-PUT": "SOLO PAPEL"}  # tendencia: 18 dic, solo papel
REGLA_APTO = "APTO si en los dos backtests (universo de Carlos y universo amplio) tiene n ≥ 10 y retorno promedio > 0 %"


def estado_setup(name):
    try:
        from common import load
        return ((load("config.json", {}) or {}).get("estado_setups") or ESTADO_SETUPS_DEFECTO).get(name, "SOLO PAPEL")
    except Exception:
        return ESTADO_SETUPS_DEFECTO.get(name, "SOLO PAPEL")


def trend(ind, i):
    c, s50, s200 = ind["c"][i], ind["sma50"][i], ind["sma200"][i]
    if None in (s50, s200) or i < 10 or ind["sma50"][i - 10] is None:
        return "SIN DATOS"
    if c > s50 > s200 and s50 > ind["sma50"][i - 10]:
        return "ALCISTA"
    if c < s50 < s200 and s50 < ind["sma50"][i - 10]:
        return "BAJISTA"
    return "LATERAL"


def signal(bars, ind, i, p=P):
    """Devuelve dict con la señal del día i o None."""
    if i < 205:
        return None
    t = trend(ind, i)
    a, r, adx = ind["atr"][i], ind["rsi"][i], ind["adx"][i]
    if t not in ("ALCISTA", "BAJISTA") or None in (a, r, adx) or adx < p["adx_min"]:
        return None
    b = bars[i]; s20 = ind["sma20"][i]; v20 = ind["vol20"][i] or 0
    setup = None
    if t == "ALCISTA":
        touched = any(bars[k]["l"] <= ind["sma20"][k] + 0.5 * ind["atr"][k] for k in range(i - 2, i + 1))
        hi20 = max(x["h"] for x in bars[i - p["breakout_n"]:i])
        if b["c"] > hi20 and b["v"] > p["vol_mult"] * v20 and r < 75:
            setup = "CALL-BREAKOUT"
        elif touched and p["rsi_pb"][0] <= r <= p["rsi_pb"][1] and b["c"] > b["o"] and b["c"] > s20:
            setup = "CALL-PULLBACK"
        if not setup or setup not in p["setups"]: return None
        entry = b["h"] + 0.05 * a
        raw_stop = min(x["l"] for x in bars[i - 4:i + 1]) - 0.2 * a
        dist = min(max(entry - raw_stop, p["stop_min_atr"] * a), p["stop_max_atr"] * a)
        stop = entry - dist; target = entry + p["target_r"] * dist; kind = "call"
    else:
        touched = any(bars[k]["h"] >= ind["sma20"][k] - 0.5 * ind["atr"][k] for k in range(i - 2, i + 1))
        lo20 = min(x["l"] for x in bars[i - p["breakout_n"]:i])
        if b["c"] < lo20 and b["v"] > p["vol_mult"] * v20 and r > 25:
            setup = "PUT-RUPTURA"
        elif touched and p["rsi_pb"][0] <= r <= p["rsi_pb"][1] and b["c"] < b["o"] and b["c"] < s20:
            setup = "PUT-REBOTE"
        if not setup or setup not in p["setups"]: return None
        entry = b["l"] - 0.05 * a
        raw_stop = max(x["h"] for x in bars[i - 4:i + 1]) + 0.2 * a
        dist = min(max(raw_stop - entry, p["stop_min_atr"] * a), p["stop_max_atr"] * a)
        stop = entry + dist; target = entry - p["target_r"] * dist; kind = "put"
    return {"fecha": b["t"], "setup": setup, "tipo": kind, "tendencia": t, "entrada": round(entry, 2),
            "stop": round(stop, 2), "objetivo": round(target, 2), "riesgo_accion": round(dist, 2),
            "atr": round(a, 2), "rsi": round(r, 1), "adx": round(adx, 1)}


def watch_note(bars, ind, i):
    """Qué esperaría Peter si hoy no hay señal."""
    t = trend(ind, i); c = ind["c"][i]; s20 = ind["sma20"][i]; a = ind["atr"][i]; adx = ind["adx"][i] or 0
    if t == "LATERAL":
        return "Sin tendencia clara (precio entre medias). No se opera hasta que defina dirección."
    if t == "SIN DATOS":
        return "Historial insuficiente para SMA200."
    if adx < P["adx_min"]:
        return f"Tendencia {t.lower()} pero débil (ADX {adx:.0f} < 20). Esperar a que gane fuerza."
    hi20 = max(x["h"] for x in bars[i - 20:i]); lo20 = min(x["l"] for x in bars[i - 20:i])
    if t == "ALCISTA":
        return (f"Tendencia alcista. Esperar retroceso a la SMA20 (~{s20:.2f}) con vela alcista, "
                f"o cierre sobre el máximo de 20 días ({hi20:.2f}) con volumen.")
    return (f"Tendencia bajista. Esperar rebote a la SMA20 (~{s20:.2f}) con vela bajista, "
            f"o cierre bajo el mínimo de 20 días ({lo20:.2f}) con volumen.")


def delta_fuera_de_rango(o):
    """Veto automático de delta (decisión de Carlos, 19 dic 2026): devuelve el motivo si el contrato
    tiene delta fuera de delta_min–delta_max (0.35–0.60), o None si está en regla. Sin delta, no se puede comprobar."""
    d = (o or {}).get("delta")
    lo, hi = P["delta_min"], P["delta_max"]
    if d is None:
        return f"contrato sin delta: no se puede comprobar la regla {lo:.2f}–{hi:.2f}"
    d = abs(d)
    if d < lo or d > hi:
        return f"delta {d:.2f} fuera de la regla {lo:.2f}–{hi:.2f}"
    return None


def topes(estado=None):
    """Riesgo escalonado (decisión de Carlos, 5 dic 2026): tamaño normal para todo setup, y hasta el doble
    solo para un setup APTO (evidencia positiva y suficiente). Devuelve (riesgo_pct, prima_pct)."""
    if estado == "APTO":
        return P.get("risk_pct_apto", P["risk_pct"]), P.get("prem_pct_apto", P["prem_pct"])
    return P["risk_pct"], P["prem_pct"]


def actualizar_estados(n_min=10):
    """Recalcula APTO / SOLO PAPEL de los 4 setups con la misma regla para CALL y PUT y lo guarda en config."""
    from common import load, save, now_ny
    bw = (load("backtest_warren.json") or {}).get("resultado", {}).get("por_setup", {})
    ba = (load("backtest_amplio.json") or {}).get("resultado", {}).get("por_setup", {})
    nuevo, filas = {}, []
    for s in P["setups"]:
        w, a = bw.get(s, {}), ba.get(s, {})
        ok = all((x.get("n") or 0) >= n_min and (x.get("ret_prom_pct") or 0) > 0 for x in (w, a))
        nuevo[s] = "APTO" if ok else "SOLO PAPEL"
        filas.append(f"{s:14} lista n={w.get('n')} {w.get('ret_prom_pct')} % | amplio n={a.get('n')} {a.get('ret_prom_pct')} % → {nuevo[s]}")
    cfg = load("config.json", {}) or {}
    antes = cfg.get("estado_setups")
    # conserva los estados que esta regla no calcula (TENDENCIA-*); corregido el 19 dic 2026
    nuevo = {**ESTADO_SETUPS_DEFECTO, **(antes or {}), **nuevo}
    cfg["estado_setups"] = nuevo
    cfg["estado_setups_regla"] = REGLA_APTO
    cfg["estado_setups_fecha"] = now_ny().isoformat(timespec="minutes")
    save("config.json", cfg)
    print("Estados de setups (misma regla para CALL y PUT):")
    print("\n".join(filas))
    if antes != nuevo:
        print(f"CAMBIO: antes {antes}")
    return nuevo


if __name__ == "__main__" and len(__import__("sys").argv) > 1 and __import__("sys").argv[1] == "estados":
    actualizar_estados()
