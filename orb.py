"""PETER — decisión de las 10:00: rango de apertura (9:30–10:00) en CALL y en PUT, con backtest de 59 sesiones.

Regla (igual para el backtest y para hoy):
  rango   = máximo y mínimo de las velas de 5 min entre 9:30 y 10:00 (hora de Nueva York)
  CALL    : una vela de 5 min CIERRA sobre el máximo del rango, por encima del VWAP del día,
            y la tendencia diaria NO es bajista, o el RÉGIMEN de mercado es ALCISTA   → entrada = cierre de esa vela
  PUT     : una vela CIERRA bajo el mínimo del rango, por debajo del VWAP,
            y la tendencia diaria NO es alcista, o el RÉGIMEN de mercado es BAJISTA   → entrada = cierre de esa vela
  Régimen (regimen.py, decisión de Carlos 18 dic): SPY y QQQ sobre su media de 20 días = ALCISTA; ambos bajo = BAJISTA.
  stop    = punto medio del rango (mínimo 0.25 ATR diario de distancia)
  objetivo= entrada ± el mayor entre 2 × riesgo (2R) y 1 ATR diario (para que la opción tenga recorrido)
  velas   : la ruptura se confirma solo con velas YA CERRADAS; la vela en curso no abre señales (decisión de Carlos, 17 dic 2026)
  horizonte: el resto del día y hasta 3 sesiones más (las opciones se compran a 14–45 días, no son day trading)
Backtest: la misma regla en cada una de las ~59 sesiones anteriores (solo la primera ruptura del día, ventana 10:00–14:00).
Evidencia por ticker y lado: n, % objetivo primero, % stop primero, R promedio. Larry la usa para su veredicto.

Uso: python3 orb.py [--tickers SPY,IBIT] [--hasta HH:MM]   → state/orb.json (mismo formato que peter.json)
"""
import argparse, sys, time
from datetime import datetime, timezone, timedelta
from common import get_json, daily_bars, indicators, save, load, now_ny
from strategy import trend, P
import regimen

try:
    from zoneinfo import ZoneInfo
    NY = ZoneInfo("America/New_York")
except Exception:
    NY = timezone(timedelta(hours=-5))

OR_END = (10, 0)       # el rango termina a las 10:00
LAST_ENTRY = (14, 0)   # no se buscan rupturas después de las 14:00
HOLD_SESSIONS = 4      # el día de entrada + 3 sesiones


def bars5(sym):
    d = get_json(f"https://query2.finance.yahoo.com/v8/finance/chart/{sym}?range=60d&interval=5m")["chart"]["result"][0]
    q = d["indicators"]["quote"][0]
    out = []
    for i, ts in enumerate(d.get("timestamp") or []):
        if q["close"][i] is None or q["high"][i] is None:
            continue
        t = datetime.fromtimestamp(ts, NY)
        if (t.hour, t.minute) < (9, 30) or (t.hour, t.minute) >= (16, 0):
            continue
        out.append({"t": t, "d": t.strftime("%Y-%m-%d"), "hm": (t.hour, t.minute), "o": q["open"][i], "h": q["high"][i],
                    "l": q["low"][i], "c": q["close"][i], "v": q["volume"][i] or 0})
    return out, d["meta"]


def cerrada(b, ahora=None):
    """True si la vela de 5 min ya terminó. Yahoo entrega la vela en curso, a veces con la hora del último trato (p. ej. 10:04)."""
    ahora = ahora or now_ny()
    if b["d"] < ahora.strftime("%Y-%m-%d"):
        return True
    return b["t"].minute % 5 == 0 and b["t"].second == 0 and b["t"] + timedelta(minutes=5) <= ahora


def by_day(bars):
    days = {}
    for b in bars:
        days.setdefault(b["d"], []).append(b)
    return days


def scan_day(day, side_filter, atr, ahora=None):
    """Primera ruptura válida del día. Devuelve dict o None, y el rango."""
    rng = [b for b in day if b["hm"] < OR_END]
    if len(rng) < 5:
        return None, None
    hi, lo = max(b["h"] for b in rng), min(b["l"] for b in rng)
    mid = (hi + lo) / 2
    pv = vol = 0.0
    for b in rng:
        tp = (b["h"] + b["l"] + b["c"]) / 3; pv += tp * b["v"]; vol += b["v"]
    for b in day:
        if b["hm"] < OR_END:
            continue
        if not cerrada(b, ahora):
            break  # la vela en curso no confirma rupturas
        tp = (b["h"] + b["l"] + b["c"]) / 3; pv += tp * b["v"]; vol += b["v"]
        vwap = pv / vol if vol else b["c"]
        if b["hm"] >= LAST_ENTRY:
            break
        risk_min = 0.25 * atr if atr else 0
        if "call" in side_filter and b["c"] > hi and b["c"] > vwap:
            r = max(b["c"] - mid, risk_min)
            return {"tipo": "call", "t": b["t"], "entrada": b["c"], "stop": b["c"] - r, "objetivo": b["c"] + max(2 * r, atr or 0), "r": r, "vwap": vwap}, (hi, lo)
        if "put" in side_filter and b["c"] < lo and b["c"] < vwap:
            r = max(mid - b["c"], risk_min)
            return {"tipo": "put", "t": b["t"], "entrada": b["c"], "stop": b["c"] + r, "objetivo": b["c"] - max(2 * r, atr or 0), "r": r, "vwap": vwap}, (hi, lo)
    return None, (hi, lo)


def outcome(sig, later_bars):
    """Recorre las velas posteriores: objetivo o stop primero (si ambos en la misma vela, stop). Devuelve (resultado, R)."""
    up = sig["tipo"] == "call"
    last = sig["entrada"]
    for b in later_bars:
        if up:
            if b["l"] <= sig["stop"]: return "stop", -1.0
            if b["h"] >= sig["objetivo"]: return "objetivo", round((sig["objetivo"] - sig["entrada"]) / sig["r"], 2)
        else:
            if b["h"] >= sig["stop"]: return "stop", -1.0
            if b["l"] <= sig["objetivo"]: return "objetivo", round((sig["entrada"] - sig["objetivo"]) / sig["r"], 2)
        last = b["c"]
    R = ((last - sig["entrada"]) if up else (sig["entrada"] - last)) / sig["r"]
    return "ninguno", round(R, 2)


def daily_context(sym):
    db, _ = daily_bars(sym, "2y")
    ind = indicators(db)
    tr = {}
    for i, b in enumerate(db):
        tr[b["t"]] = (trend(ind, i - 1) if i > 0 else "SIN DATOS", ind["atr"][i - 1] if i > 0 else None)
    return db, ind, tr


def allowed(tend, reg="MIXTO"):
    """Lados permitidos. La tendencia del ticker filtra, pero el régimen del mercado puede reabrir el lado bloqueado
    (p. ej. un ticker aún bajista en un mercado que ya giró al alza: se permiten CALL)."""
    lados = []
    if tend != "BAJISTA" or reg == "ALCISTA": lados.append("call")
    if tend != "ALCISTA" or reg == "BAJISTA": lados.append("put")
    return tuple(lados)


def analyze(sym):
    bars, meta = bars5(sym)
    days = by_day(bars)
    dates = sorted(days)
    db, ind, tr = daily_context(sym)
    today = now_ny().strftime("%Y-%m-%d")
    try:
        regs = regimen.por_fecha()
    except Exception:
        regs = {}
    reg_de = lambda d: regimen.para_sesion(d, regs) if regs else "MIXTO"
    # ---- backtest en sesiones anteriores
    stats = {"call": [], "put": []}
    for k, d in enumerate(dates):
        if d == today:
            continue
        tend, atr = tr.get(d, ("SIN DATOS", None))
        sig, _ = scan_day(days[d], allowed(tend, reg_de(d)), atr)
        if not sig:
            continue
        later = [b for b in days[d] if b["t"] > sig["t"]]
        for d2 in dates[k + 1:k + HOLD_SESSIONS]:
            later += days[d2]
        res, R = outcome(sig, later)
        stats[sig["tipo"]].append({"fecha": d, "resultado": res, "R": R, "regimen": reg_de(d), "tendencia": tend})
    ev = {}
    for side, lst in stats.items():
        n = len(lst)
        ev[side] = {"n": n,
                    "objetivo_pct": round(100 * sum(1 for x in lst if x["resultado"] == "objetivo") / n, 1) if n else None,
                    "stop_pct": round(100 * sum(1 for x in lst if x["resultado"] == "stop") / n, 1) if n else None,
                    "R_prom": round(sum(x["R"] for x in lst) / n, 2) if n else None}
    # ---- hoy
    tend, atr = tr.get(today, (trend(ind, len(ind["c"]) - 1), ind["atr"][-1]))
    reg = reg_de(today)
    row = {"ticker": sym, "precio": round(meta.get("regularMarketPrice") or bars[-1]["c"], 2), "vela_analizada": today,
           "tendencia": tend, "regimen": reg, "atr": round(atr or 0, 2), "evidencia": ev, "senal": None,
           "casos": stats}
    td = days.get(today)
    if not td:
        row["que_esperar"] = "Sin velas de hoy todavía (mercado cerrado o antes de la apertura)."
        return row
    sig, rng = scan_day(td, allowed(tend, reg), atr)
    if rng:
        row["rango_alto"], row["rango_bajo"] = round(rng[0], 2), round(rng[1], 2)
        row["max_20d"], row["min_20d"] = round(rng[0], 2), round(rng[1], 2)  # para el monitor: niveles a vigilar
    if not sig:
        if not rng:
            row["que_esperar"] = "El rango de apertura (9:30–10:00) aún no termina."
        else:
            lados = " o ".join({"call": f"CALL si cierra una vela de 5 min sobre {rng[0]:.2f} y sobre el VWAP",
                                "put": f"PUT si cierra bajo {rng[1]:.2f} y bajo el VWAP"}[s] for s in allowed(tend, reg))
            row["que_esperar"] = f"Sin ruptura todavía. Tendencia diaria {tend.lower()}, régimen {reg.lower()}: {lados}."
        return row
    side = sig["tipo"]
    s = {"fecha": today, "setup": f"ORB-{side.upper()}", "tipo": side, "tendencia": tend, "regimen": reg,
         "hora_ruptura": sig["t"].strftime("%H:%M"), "entrada": round(sig["entrada"], 2), "stop": round(sig["stop"], 2),
         "objetivo": round(sig["objetivo"], 2), "riesgo_accion": round(sig["r"], 2), "atr": round(atr or sig["r"], 2),
         "vwap": round(sig["vwap"], 2), "rsi": None, "adx": None}
    later = [b for b in td if b["t"] > sig["t"]]
    res, R = outcome(sig, later)
    s["hasta_ahora"] = res
    px = row["precio"]
    if res == "stop":
        s["estado"] = "INVALIDADA (ya tocó el stop)"
    elif res == "objetivo":
        s["estado"] = "CUMPLIDA (ya llegó al objetivo: tarde para entrar)"
    else:
        ext = abs(px - s["entrada"]) / s["riesgo_accion"] if s["riesgo_accion"] else 0
        s["estado"] = "ACTIVADA" + (f" (el precio ya corrió {ext:.1f}R desde la entrada)" if ext > 0.5 else "")
    e = ev[side]
    apto = e["n"] >= 12 and (e["R_prom"] or 0) > 0.2
    s["estado_setup"] = "APTO" if apto else "SOLO PAPEL"
    s["evidencia_lado"] = e
    row["senal"] = s
    return row


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--tickers")
    a = ap.parse_args()
    cfg = load("config.json", {}) or {}
    tickers = a.tickers.split(",") if a.tickers else cfg.get("universo") or []
    capital = cfg.get("capital", 10000)
    from peter import pick_option
    from common import next_earnings
    out = []
    for sym in tickers:
        try:
            row = analyze(sym)
            s = row.get("senal")
            if s and s["estado"].startswith("ACTIVADA"):
                earn = next_earnings(sym)
                s["opcion"] = pick_option(sym, s, row["precio"], earn, capital)
                if s["opcion"].get("contratos_sugeridos") == 0:
                    alt = pick_option(sym, s, row["precio"], earn, capital, target_delta=0.35)
                    alt["nota"] = "Con delta 0.60 la prima excede el máximo por operación; alternativa delta ~0.35."
                    s["opcion_economica"] = alt
            out.append(row)
        except Exception as e:
            out.append({"ticker": sym, "error": f"{type(e).__name__}: {e}"})
        time.sleep(0.5)
    res = {"fecha": str(now_ny()), "origen": "ORB", "capital": capital, "analisis": out}
    save("orb.json", res)
    for r in out:
        if r.get("error"):
            print(f"{r['ticker']:5} ERROR {r['error']}"); continue
        s = r.get("senal")
        ev = r["evidencia"]
        evs = f"hist CALL n{ev['call']['n']} R{ev['call']['R_prom']} | PUT n{ev['put']['n']} R{ev['put']['R_prom']}"
        if s:
            o = s.get("opcion") or {}
            if o.get("contratos_sugeridos") == 0 and s.get("opcion_economica"): o = s["opcion_economica"]
            print(f"{r['ticker']:5} {s['setup']:8} {s['estado'][:9]} {s['hora_ruptura']} ent {s['entrada']} stop {s['stop']} obj {s['objetivo']} [{s['estado_setup']}] {evs} | "
                  + (f"{o.get('contrato')} ask {o.get('ask')} x{o.get('contratos_sugeridos')}" if o.get("contrato") else str(o.get("error", ""))))
        else:
            print(f"{r['ticker']:5} {r['tendencia']:8} rango {r.get('rango_bajo')}–{r.get('rango_alto')} | {evs} | {r.get('que_esperar')}")


if __name__ == "__main__":
    main()
