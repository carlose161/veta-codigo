"""PETER + LARRY — la regla de las 10:00 medida con una OPCIÓN modelada, y prueba en paralelo de salidas más largas.

Decisión de Carlos, 19 dic 2026 (propuestas de la revisión semanal). SOLO MEDICIÓN: no cambia orb.py, ni el libro,
ni ninguna decisión.

1. Backtest con opción: las 3 metas de la firma sobre la regla que de verdad decide (~59 sesiones de velas de 5 min).
2. Prueba en paralelo: cada ruptura se sigue con las salidas actuales y con tres variantes. Lo que cuenta son los
   casos NUEVOS, desde INICIO (21 dic 2026): las variantes se eligieron mirando los datos anteriores.

Variantes (misma entrada, misma opción):
  actual        : stop de orb.py, objetivo de orb.py (2R o 1 ATR, el mayor), día de entrada + 3 sesiones
  2 ATR         : mismo stop, objetivo a 2 ATR (o el actual si es mayor), día de entrada + 4 sesiones
  2 ATR, stop x2: stop al doble de distancia, objetivo a 2 ATR (o el actual si es mayor), día de entrada + 4 sesiones
Modelo: Black-Scholes, 21 días, delta 0.50, IV = HV20 del cierre anterior × 1.15 (mínimo 15 %) constante, spread de 3 %
por lado, stop de la prima −50 % (al cierre de cada vela). Stop y objetivo en la misma vela = stop. Los saltos de apertura salen al precio de apertura.
Límites: no hay primas históricas reales; Yahoo guarda ~60 sesiones de 5 min, así que los casos del 21 dic se pierden hacia
mediados de marzo de 2027. Un caso cuenta cuando pasan sus 5 sesiones; los demás se listan aparte.

Uso: python3 orb_opcion.py [--tickers A,B] [--muestra C,D]   → state/orb_opcion.json (y texto)
  --tickers: universo que decide (por defecto config.universo) · --muestra: muestra amplia adicional
"""
import argparse, sys, time
from common import load, save, now_ny, bs_price
from backtest import pick_strike, stats
from orb import bars5, by_day, daily_context, allowed, scan_day
import regimen

INICIO = "2026-12-21"
DIAS, DELTA, SPREAD = 21, 0.50, 0.03
VARIANTES = {  # nombre: (objetivo mínimo en ATR o None = el de orb.py, multiplicador del stop, sesiones)
    "actual": (None, 1, 4),
    "2 ATR": (2, 1, 5),
    "2 ATR, stop x2": (2, 2, 5),
}


def simular(sig, atr, iv, sesiones, objetivo_atr, mult_stop, n_ses):
    """sesiones = lista de listas de velas (la primera, solo las posteriores a la entrada)."""
    S0, kind = sig["entrada"], sig["tipo"]
    g = 1 if kind == "call" else -1
    stop = S0 - g * sig["r"] * mult_stop
    dist = abs(sig["objetivo"] - S0)
    if objetivo_atr:
        dist = max(dist, objetivo_atr * atr)
    obj = S0 + g * dist
    T0 = DIAS / 365
    K = pick_strike(S0, T0, iv, kind, DELTA)
    p0 = bs_price(S0, K, T0, iv, kind=kind) * (1 + SPREAD)
    if p0 <= 0.05:
        return None

    def venta(S, t):
        T = max(1e-4, T0 - (t - sig["t"]).total_seconds() / 86400 / 365)
        return bs_price(S, K, T, iv, kind=kind) * (1 - SPREAD)

    Sx, t, motivo = S0, sig["t"], None
    for b in (b for ses in sesiones[:n_ses] for b in ses):
        t, Sx = b["t"], b["c"]
        if g * ((b["l"] if g > 0 else b["h"]) - stop) <= 0:
            Sx = min(b["o"], stop) if g > 0 else max(b["o"], stop); motivo = "stop subyacente"; break
        if g * ((b["h"] if g > 0 else b["l"]) - obj) >= 0:
            Sx = max(b["o"], obj) if g > 0 else min(b["o"], obj); motivo = "objetivo"; break
        if venta(b["c"], t) / p0 - 1 <= -0.50:
            motivo = "stop prima −50 %"; break
    if motivo is None:
        motivo = "tiempo" if len(sesiones) >= n_ses else "abierta"
    return {"salida_fecha": t.strftime("%Y-%m-%d"), "ret_pct": round((venta(Sx, t) / p0 - 1) * 100, 1),
            "R_subyacente": round(g * (Sx - S0) / sig["r"], 2), "motivo": motivo}


def casos(tickers):
    regs = regimen.por_fecha()
    hoy = now_ny()
    cerrada_hoy = (hoy.hour, hoy.minute) >= (16, 5)
    out = []
    for sym in tickers:
        try:
            bars, _ = bars5(sym); days = by_day(bars)
            db, ind, tr = daily_context(sym)
        except Exception as e:
            print(f"{sym}: sin datos ({type(e).__name__}: {e})", file=sys.stderr); continue
        fechas = [d for d in sorted(days) if d < hoy.strftime("%Y-%m-%d") or cerrada_hoy]  # solo sesiones terminadas
        hv = {b["t"]: ind["hv20"][i - 1] for i, b in enumerate(db) if i}
        for k, d in enumerate(fechas):
            tend, atr = tr.get(d, ("SIN DATOS", None))
            if not atr:
                continue
            reg = regimen.para_sesion(d, regs)
            sig, _ = scan_day(days[d], allowed(tend, reg), atr)
            if not sig:
                continue
            iv = max(0.15, (hv.get(d) or 0.30) * 1.15)
            ses = [[b for b in days[d] if b["t"] > sig["t"]]] + [days[x] for x in fechas[k + 1:k + 5]]
            res = {v: simular(sig, atr, iv, ses, *q) for v, q in VARIANTES.items()}
            if None in res.values():
                continue
            out.append({"ticker": sym, "setup": f"ORB-{sig['tipo'].upper()}", "tipo": sig["tipo"], "entrada_fecha": d,
                        "hora": sig["t"].strftime("%H:%M"), "regimen": reg, "completo": len(ses) >= 5, "res": res})
        time.sleep(0.3)
    return out


def medir(lst, variante):
    tr = [{**{k: c[k] for k in ("ticker", "setup", "entrada_fecha")}, **c["res"][variante]} for c in lst]
    s = stats(tr)
    if not tr:
        return {"n": 0}
    return {"n": s["operaciones"], "aciertos_pct": s["aciertos_pct"], "ret_prom_pct": s["ret_prom_por_op_pct"],
            "ret_mediano_pct": s["ret_mediano_pct"], "profit_factor": s["profit_factor"],
            "ret_prom_sin_mejor_pct": s["ret_prom_sin_mejor_pct"], "ganancia_prom_pct": s["ganancia_prom_pct"],
            "perdida_prom_pct": s["perdida_prom_pct"], "R_subyacente_prom": s["R_subyacente_prom"],
            "por_motivo_salida": s["por_motivo_salida"]}


def tabla(lst):
    """Comparación pareada: solo los casos con el plazo completo (5 sesiones). Contar antes los que ya tocaron su stop
    sesgaría el resultado, porque los stops se resuelven más rápido que los objetivos lejanos."""
    fin = [c for c in lst if c["completo"]]
    t = {v: {lado: medir([c for c in fin if lado == "total" or c["tipo"] == lado], v) for lado in ("total", "call", "put")}
         for v in VARIANTES}
    return {"terminados": len(fin), "sin_terminar": len(lst) - len(fin), "variantes": t}


def candidata(nuevos, muestra, v):
    """Regla fijada ANTES de ver los casos nuevos (19 dic 2026). Aun si cumple, decide Carlos."""
    a, b = nuevos["variantes"]["actual"], nuevos["variantes"][v]
    if b["total"]["n"] < 30:
        return False, f"faltan {30 - b['total']['n']} casos nuevos terminados"
    if not (b["total"]["ret_prom_pct"] >= a["total"]["ret_prom_pct"] + 5 and b["total"]["ret_prom_pct"] > 0):
        return False, "no mejora el promedio en ≥ 5 puntos con promedio positivo"
    if any(b[l]["n"] >= 10 and b[l]["ret_prom_pct"] < a[l]["ret_prom_pct"] for l in ("call", "put")):
        return False, "empeora un lado con ≥ 10 casos"
    if muestra and muestra["variantes"][v]["total"]["n"] \
            and muestra["variantes"][v]["total"]["ret_prom_pct"] <= muestra["variantes"]["actual"]["total"]["ret_prom_pct"]:
        return False, "no mejora en la muestra amplia"
    return True, "cumple la regla: la decide Carlos"


def imprimir(titulo, t):
    print(f"\n{titulo}: {t['terminados']} casos terminados, {t['sin_terminar']} sin terminar")
    if not t["terminados"]:
        return
    print(f"  {'':16}{'lado':6}{'n':>5}{'% ac':>7}{'ret %':>7}{'PF':>7}{'sin mejor':>10}{'R sub':>7}")
    for v, lados in t["variantes"].items():
        for lado, r in lados.items():
            if r["n"]:
                print(f"  {v:16}{lado:6}{r['n']:>5}{r['aciertos_pct']:>7}{r['ret_prom_pct']:>7}{str(r['profit_factor']):>7}"
                      f"{str(r['ret_prom_sin_mejor_pct']):>10}{r['R_subyacente_prom']:>7}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--tickers"); ap.add_argument("--muestra")
    a = ap.parse_args()
    lista = lambda s: [t.strip().upper() for t in s.split(",") if t.strip()]
    uni = lista(a.tickers) if a.tickers else (load("config.json", {}) or {}).get("universo") or []
    extra = [t for t in lista(a.muestra or "") if t not in uni]
    todos = casos(list(dict.fromkeys(uni + extra)))
    propios = [c for c in todos if c["ticker"] in uni]
    nuevo = lambda l: [c for c in l if c["entrada_fecha"] >= INICIO]
    out = {"fecha": now_ny().isoformat(timespec="minutes"), "universo": uni, "muestra": uni + extra, "inicio_prueba": INICIO,
           "modelo": {"dias": DIAS, "delta": DELTA, "spread_por_lado": SPREAD},
           "backtest_universo": tabla(propios), "backtest_muestra": tabla(todos) if extra else None,
           "paralelo_universo": tabla(nuevo(propios)), "paralelo_muestra": tabla(nuevo(todos)) if extra else None,
           "detalle_paralelo": nuevo(propios)}
    b = out["backtest_universo"]["variantes"]["actual"]["total"]
    if b["n"]:
        metas = [b["ret_prom_pct"] >= 20, (b["profit_factor"] or 0) >= 1.5, (b["ret_prom_sin_mejor_pct"] or 0) > 0]
        out["metas"] = {"promedio": metas[0], "profit_factor": metas[1], "sin_mejor": metas[2], "cumple": all(metas)}
    out["veredicto"] = {v: dict(zip(("candidata", "motivo"), candidata(out["paralelo_universo"], out["paralelo_muestra"], v)))
                        for v in VARIANTES if v != "actual"}
    save("orb_opcion.json", out)
    print("Regla de las 10:00 con opción modelada (solo medición)")
    if out.get("metas"):
        marca = lambda x: "✔" if x else "✘"
        print(f"3 metas, regla actual: promedio {b['ret_prom_pct']} % {marca(metas[0])} · PF {b['profit_factor']} {marca(metas[1])} · "
              f"sin la mejor {b['ret_prom_sin_mejor_pct']} % {marca(metas[2])} | ganancia media {b['ganancia_prom_pct']} %, "
              f"pérdida media {b['perdida_prom_pct']} %")
    imprimir("Backtest, universo (incluye los datos con que se eligieron las variantes)", out["backtest_universo"])
    if extra:
        imprimir("Backtest, muestra amplia", out["backtest_muestra"])
    imprimir(f"PRUEBA EN PARALELO desde {INICIO}, universo (lo que cuenta)", out["paralelo_universo"])
    if extra:
        imprimir(f"PRUEBA EN PARALELO desde {INICIO}, muestra amplia", out["paralelo_muestra"])
    for c in out["detalle_paralelo"]:
        print(f"  {c['entrada_fecha']} {c['hora']} {c['ticker']:5}{c['setup']:9}"
              + " | ".join(f"{v}: {r['ret_pct']:+} % ({r['motivo']})" for v, r in c["res"].items()))
    for v, r in out["veredicto"].items():
        print(f"Larry · {v}: {'CANDIDATA' if r['candidata'] else 'sigue en observación'} — {r['motivo']}")


if __name__ == "__main__":
    main()
