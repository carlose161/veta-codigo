"""PETER — setup de TENDENCIA (decisión de Carlos, 18 dic 2026). SOLO PAPEL hasta que la evidencia diga otra cosa.

Idea: la regla de las 10:00 busca movimientos de horas o pocos días. Este setup busca tendencias de semanas:
comprar el RETROCESO dentro de una tendencia que va a favor del mercado, y dejar correr la ganancia.

Regla (velas diarias; igual en el backtest y en vivo):
  TENDENCIA-CALL (régimen de mercado ALCISTA, ver regimen.py):
    - el ticker cierra sobre su media de 20 días y la media de 20 sube (vs. hace 5 días)
    - retroceso: el mínimo de ayer tocó la zona de la media de 10 días (≤ media10 × 1.01)
    - disparador: hoy el precio supera el máximo de ayer → entrada = máximo de ayer (o la apertura si abrió por encima)
  TENDENCIA-PUT (régimen BAJISTA): espejo exacto.
  stop inicial = mínimo de los 2 últimos días (CALL) / máximo de los 2 últimos días (PUT)
  stop dinámico: cada día se mueve al mínimo (CALL) o máximo (PUT) de los 2 últimos días cerrados, solo a favor
  sin objetivo fijo: se deja correr; salida por stop dinámico o a las 15 sesiones
  opción: vencimiento 30–60 días (ideal 45), delta 0.35–0.60 (todo el rango pesa igual); stop de la prima −50 %

Uso:
  python3 tendencia.py hoy [--tickers A,B] [--extra X,Y]   → state/tendencia.json (formato de peter.json)
  python3 tendencia.py backtest [--tickers A,B]            → state/tendencia_bt.json (+ texto), con entrenamiento/prueba
"""
import argparse, sys, time
from common import daily_bars, indicators, next_earnings, save, load, now_ny
import regimen

MAX_SES = 15
ZONA = 1.01


def sma(x, n, i):
    if i + 1 < n or any(v is None for v in x[i - n + 1:i + 1]):
        return None
    return sum(x[i - n + 1:i + 1]) / n


def condiciones(bars, ind, i, reg):
    """Señal preparada al CIERRE de la sesión i (para operar en la sesión i+1). reg = régimen de la sesión i+1."""
    if i < 25 or ind["sma20"][i] is None or ind["sma20"][i - 5] is None:
        return None
    c = [b["c"] for b in bars]
    m10 = sma(c, 10, i)
    b = bars[i]; s20 = ind["sma20"][i]; sube = s20 > ind["sma20"][i - 5]; baja = s20 < ind["sma20"][i - 5]
    lo2 = min(bars[i]["l"], bars[i - 1]["l"]); hi2 = max(bars[i]["h"], bars[i - 1]["h"])
    if reg == "ALCISTA" and b["c"] > s20 and sube and b["l"] <= m10 * ZONA:
        return {"tipo": "call", "setup": "TENDENCIA-CALL", "disparador": b["h"], "stop": lo2}
    if reg == "BAJISTA" and b["c"] < s20 and baja and b["h"] >= m10 / ZONA:
        return {"tipo": "put", "setup": "TENDENCIA-PUT", "disparador": b["l"], "stop": hi2}
    return None


def simular(bars, i, s):
    """Sesión i+1 en adelante. Devuelve dict con resultado o None si no se disparó."""
    if i + 1 >= len(bars):
        return None
    d = bars[i + 1]; up = s["tipo"] == "call"
    if up and d["h"] <= s["disparador"]: return None
    if not up and d["l"] >= s["disparador"]: return None
    ent = max(d["o"], s["disparador"]) if up else min(d["o"], s["disparador"])
    stop = s["stop"]; r = abs(ent - stop)
    if r <= 0:
        return None
    for k in range(i + 1, min(len(bars), i + 1 + MAX_SES)):
        b = bars[k]
        if k > i + 1:  # stop dinámico con los 2 días cerrados anteriores
            nuevo = min(bars[k - 1]["l"], bars[k - 2]["l"]) if up else max(bars[k - 1]["h"], bars[k - 2]["h"])
            stop = max(stop, nuevo) if up else min(stop, nuevo)
        if (up and b["l"] <= stop) or (not up and b["h"] >= stop):
            sal = min(b["o"], stop) if up else max(b["o"], stop)
            return {"R": round(((sal - ent) if up else (ent - sal)) / r, 2), "sesiones": k - i, "salida": "stop dinámico"}
    k = min(len(bars), i + 1 + MAX_SES) - 1
    sal = bars[k]["c"]
    abierta = k == len(bars) - 1 and k - i < MAX_SES
    return {"R": round(((sal - ent) if up else (ent - sal)) / r, 2), "sesiones": k - i,
            "salida": "abierta" if abierta else "tiempo"}


def resumen(lst):
    n = len(lst)
    if not n:
        return {"n": 0}
    g = [x for x in lst if x["R"] > 0]
    return {"n": n, "ganadoras_pct": round(100 * len(g) / n, 1), "R_prom": round(sum(x["R"] for x in lst) / n, 2),
            "R_total": round(sum(x["R"] for x in lst), 1), "sesiones_prom": round(sum(x["sesiones"] for x in lst) / n, 1)}


def backtest(tickers):
    regs = regimen.por_fecha()
    casos = []
    for sym in tickers:
        try:
            bars, _ = daily_bars(sym.replace(".", "-"), "2y")
        except Exception as e:
            print(f"{sym}: sin datos ({e})", file=sys.stderr); continue
        ind = indicators(bars)
        hoy = now_ny().strftime("%Y-%m-%d")
        bars = [b for b in bars if b["t"] < hoy] if bars and bars[-1]["t"] == hoy else bars
        ind = indicators(bars)
        i = 25
        while i < len(bars) - 1:
            reg = regimen.para_sesion(bars[i + 1]["t"], regs)
            s = condiciones(bars, ind, i, reg)
            res = simular(bars, i, s) if s else None
            if res and res["salida"] != "abierta":
                casos.append({"ticker": sym, "fecha": bars[i + 1]["t"], "tipo": s["tipo"], "regimen": reg, **res})
                i += res["sesiones"]  # una posición a la vez por ticker
            else:
                i += 1
        time.sleep(0.3)
    casos.sort(key=lambda x: x["fecha"])
    corte = casos[int(len(casos) * 2 / 3)]["fecha"] if casos else None
    ent = [c for c in casos if corte and c["fecha"] < corte]; pru = [c for c in casos if corte and c["fecha"] >= corte]
    tabla = {}
    for nombre, lst in (("todos", casos), ("entrenamiento", ent), ("prueba", pru)):
        tabla[nombre] = {"total": resumen(lst), "CALL": resumen([c for c in lst if c["tipo"] == "call"]),
                         "PUT": resumen([c for c in lst if c["tipo"] == "put"])}
    out = {"fecha": str(now_ny()), "tickers": tickers, "corte_prueba": corte, "tabla": tabla,
           "regla_de_larry": "APTO solo si el periodo de PRUEBA tiene ≥ 20 casos y R promedio > 0.2 en el lado evaluado; "
                             "R mide el subyacente (no incluye spread, theta ni IV).",
           "detalle": casos}
    save("tendencia_bt.json", out)
    print(f"Setup de TENDENCIA — {len(casos)} casos en {len(tickers)} tickers (~2 años). Corte entrenamiento/prueba: {corte}")
    print(f"{'':16}{'n':>5}{'% gan':>8}{'R prom':>8}{'R total':>9}{'ses':>6}")
    for nombre in ("todos", "entrenamiento", "prueba"):
        for lado in ("total", "CALL", "PUT"):
            r = tabla[nombre][lado]
            if r.get("n"):
                print(f"{nombre[:7]+' '+lado:16}{r['n']:>5}{r['ganadoras_pct']:>8}{r['R_prom']:>8}{r['R_total']:>9}{r['sesiones_prom']:>6}")
    return out


def hoy(tickers, capital):
    from peter import pick_option
    reg = regimen.hoy()
    fecha = now_ny().strftime("%Y-%m-%d")
    out = []
    for sym in tickers:
        ys = sym.replace(".", "-")
        try:
            bars, meta = daily_bars(ys, "1y")
            spot = meta.get("regularMarketPrice") or bars[-1]["c"]
            hist = [b for b in bars if b["t"] < fecha]  # solo sesiones cerradas
            ind = indicators(hist)
            i = len(hist) - 1
            s = condiciones(hist, ind, i, reg)
            row = {"ticker": sym, "precio": round(spot, 2), "vela_analizada": hist[i]["t"], "regimen": reg, "senal": None}
            if not s:
                row["que_esperar"] = f"Sin retroceso en tendencia (régimen {reg.lower()})."
                out.append(row); continue
            up = s["tipo"] == "call"
            ent = s["disparador"]; r = abs(ent - s["stop"])
            sig = {"fecha": fecha, "setup": s["setup"], "tipo": s["tipo"], "regimen": reg, "entrada": round(ent, 2),
                   "stop": round(s["stop"], 2), "objetivo": round(ent + 3 * r if up else ent - 3 * r, 2),
                   "riesgo_accion": round(r, 2), "atr": round(ind["atr"][i] or r, 2), "salida": "stop dinámico (sin objetivo fijo)",
                   "estado_setup": "SOLO PAPEL"}
            act = spot > ent if up else spot < ent
            inval = spot <= s["stop"] if up else spot >= s["stop"]
            sig["estado"] = "INVALIDADA (ya en stop)" if inval else ("ACTIVADA" if act else "PENDIENTE (esperar que rompa el disparador)")
            if act and not inval:
                sig["opcion"] = pick_option(ys, sig, spot, next_earnings(ys), capital)
            row["senal"] = sig
            out.append(row)
        except Exception as e:
            out.append({"ticker": sym, "error": f"{type(e).__name__}: {e}"})
        time.sleep(0.4)
    res = {"fecha": str(now_ny()), "origen": "TENDENCIA", "regimen": reg, "capital": capital, "analisis": out}
    save("tendencia.json", res)
    print(f"Régimen de mercado: {reg}")
    for r in out:
        if r.get("error"):
            print(f"{r['ticker']:6} ERROR {r['error']}"); continue
        s = r["senal"]
        if s:
            o = s.get("opcion") or {}
            print(f"{r['ticker']:6} {s['setup']:15} {s['estado'][:10]} disparador {s['entrada']} stop {s['stop']} | "
                  + (f"{o.get('contrato')} ask {o.get('ask')} x{o.get('contratos_sugeridos')}" if o.get("contrato") else str(o.get("error", ""))))
        else:
            print(f"{r['ticker']:6} {r['que_esperar']}")
    return res


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("modo", choices=["hoy", "backtest"])
    ap.add_argument("--tickers"); ap.add_argument("--extra", help="tickers adicionales (p. ej. del escáner de fuerza relativa)")
    a = ap.parse_args()
    cfg = load("config.json", {}) or {}
    base = a.tickers.split(",") if a.tickers else list(cfg.get("universo") or []) + list(cfg.get("universo_tendencia_extra") or [])
    if a.extra:
        base += [t for t in a.extra.split(",") if t]
    tickers = list(dict.fromkeys(t.strip().upper() for t in base if t.strip()))
    if a.modo == "backtest":
        backtest(tickers)
    else:
        hoy(tickers, cfg.get("capital", 10000))


if __name__ == "__main__":
    main()
