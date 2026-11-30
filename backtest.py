"""BACKTEST de las reglas de Peter con compra de CALL/PUT modeladas.

Cómo se modela la opción (no hay histórico gratis de primas reales):
  - IV = max(15 %, volatilidad histórica 20d × 1.15)   (la IV suele cotizar sobre la HV)
  - prima con Black-Scholes, strike en la grilla real más cercana a delta 0.60, 45 días
  - costos: 3 % de spread al entrar + 3 % al salir + $0.65 de comisión por contrato y lado
  - IV constante durante la operación (no captura caídas de IV tras earnings → resultado optimista
    alrededor de resultados; por eso la regla de salida antes de earnings es obligatoria en real)
  - si el stop y el objetivo se tocan el mismo día, se asume STOP (conservador)
Sesgos conocidos: lista de Warren de HOY aplicada al pasado (sesgo de supervivencia/anticipación);
por eso se recomienda correrlo también con --universo amplio.

Uso:
  python3 backtest.py [--tickers MU,ADBE] [--universo amplio] [--anios 3] [--optimizar]
Escribe state/backtest.json
"""
import argparse, math, sys, time, itertools
from datetime import datetime
from common import daily_bars, indicators, bs_price, bs_delta, save, load
import strategy
from strategy import signal
P = strategy.P

AMPLIO = ("AAPL MSFT NVDA AMZN META GOOGL AVGO TSLA JPM V UNH XOM LLY HD PG COST MRK ABBV CVX KO PEP ADBE CRM "
          "AMD NFLX TMO WMT MCD CSCO INTC QCOM TXN CAT DE GS BA IBM GE HON NKE SBUX MU MPC CF LULU").split()
SPREAD = 0.03
COMM = float(((load("config.json", {}) or {}).get("comision_por_contrato_usd", 0.65)))


def grid(S):
    return 1 if S < 50 else 2.5 if S < 100 else 5 if S < 500 else 10


def pick_strike(S, T, iv, kind, delta):
    g = grid(S); base = round(S / g) * g
    best = None
    for k in range(-15, 16):
        K = base + k * g
        if K <= 0: continue
        d = abs(bs_delta(S, K, T, iv, kind=kind))
        if best is None or abs(d - delta) < best[0]:
            best = (abs(d - delta), K)
    return best[1]


def ddays(a, b):
    return (datetime.strptime(b, "%Y-%m-%d") - datetime.strptime(a, "%Y-%m-%d")).days


def simulate(sym, bars, ind, p, start_i):
    trades, i, busy_until = [], start_i, -1
    while i < len(bars) - 2:
        if i <= busy_until:
            i += 1; continue
        s = signal(bars, ind, i, p)
        if not s:
            i += 1; continue
        j = i + 1; b = bars[j]; kind = s["tipo"]
        if kind == "call" and b["h"] >= s["entrada"]:
            S0 = max(b["o"], s["entrada"])
        elif kind == "put" and b["l"] <= s["entrada"]:
            S0 = min(b["o"], s["entrada"])
        else:
            i += 1; continue
        iv = max(0.15, (ind["hv20"][i] or 0.3) * 1.15)
        T0 = p["dte_target"] / 365
        K = pick_strike(S0, T0, iv, kind, p["delta"])
        prem0 = bs_price(S0, K, T0, iv, kind=kind) * (1 + SPREAD) + COMM / 100
        if prem0 <= 0.05:
            i += 1; continue
        st, tgt, be = s["stop"], s["objetivo"], False
        reason, Sx, k = None, None, j
        for k in range(j, min(len(bars), j + p["max_days"] + 1)):
            bk = bars[k]; dt = ddays(b["t"], bk["t"]); T = max(1e-4, (p["dte_target"] - dt) / 365)
            if kind == "call":
                if bk["l"] <= st:
                    Sx = st if k == j else min(bk["o"], st); reason = "breakeven" if be else "stop subyacente"; break
                if bk["h"] >= tgt and k > j or (k == j and bk["c"] >= tgt):
                    Sx = max(bk["o"], tgt) if k > j else tgt; reason = "objetivo"; break
            else:
                if bk["h"] >= st:
                    Sx = st if k == j else max(bk["o"], st); reason = "breakeven" if be else "stop subyacente"; break
                if bk["l"] <= tgt and k > j or (k == j and bk["c"] <= tgt):
                    Sx = min(bk["o"], tgt) if k > j else tgt; reason = "objetivo"; break
            v = bs_price(bk["c"], K, T, iv, kind=kind)
            r = v * (1 - SPREAD) / prem0 - 1
            if r <= p["opt_stop"]:
                Sx = bk["c"]; reason = "stop prima −50 %"; break
            if r >= p["be_trigger"] and not be:
                be = True; st = S0
            if k - j >= p["max_days"] or (p["dte_target"] - dt) <= p["min_dte_exit"]:
                Sx = bk["c"]; reason = "tiempo"; break
        if Sx is None:
            Sx = bars[k]["c"]; reason = "fin de datos"
        dt = ddays(b["t"], bars[k]["t"]); T = max(1e-4, (p["dte_target"] - dt) / 365)
        vx = bs_price(Sx, K, T, iv, kind=kind) * (1 - SPREAD) - COMM / 100
        ret = max(-1.0, vx / prem0 - 1)
        uR = ((Sx - S0) if kind == "call" else (S0 - Sx)) / s["riesgo_accion"]
        trades.append({"ticker": sym, "setup": s["setup"], "entrada_fecha": b["t"], "salida_fecha": bars[k]["t"],
                       "dias": k - j, "S0": round(S0, 2), "Sx": round(Sx, 2), "K": K, "iv": round(iv, 3),
                       "prima0": round(prem0, 2), "primaX": round(vx, 2), "ret_pct": round(ret * 100, 1),
                       "R_subyacente": round(uR, 2), "motivo": reason})
        busy_until = k; i = k + 1
    return trades


def stats(tr, cap0=10000.0, p=P):
    if not tr:
        return {"operaciones": 0}
    r = [t["ret_pct"] / 100 for t in tr]
    w = [x for x in r if x > 0]; l = [x for x in r if x <= 0]
    eq, peak, mdd = cap0, cap0, 0.0
    for t in sorted(tr, key=lambda t: t["salida_fecha"]):
        spend = min(eq * p["risk_pct"] / -p["opt_stop"], eq * p["prem_pct"])
        eq += spend * t["ret_pct"] / 100
        peak = max(peak, eq); mdd = max(mdd, (peak - eq) / peak)
    srt = sorted(r)
    by = lambda key: {k: {"n": len(v), "ret_prom_pct": round(sum(v) / len(v) * 100, 1),
                          "aciertos_pct": round(sum(1 for x in v if x > 0) / len(v) * 100, 1)}
                      for k, v in _group(tr, key).items()}
    rs = sorted(r); sin = rs[:-1]
    w2 = [x for x in sin if x > 0]; l2 = [x for x in sin if x <= 0]
    return {"operaciones": len(r), "aciertos_pct": round(len(w) / len(r) * 100, 1),
            "ret_prom_sin_mejor_pct": round(sum(sin) / len(sin) * 100, 1) if sin else None,
            "profit_factor_sin_mejor": round(sum(w2) / -sum(l2), 2) if l2 and sum(l2) < 0 else None,
            "mejor_op_pct": round(rs[-1] * 100, 1),
            "ret_prom_por_op_pct": round(sum(r) / len(r) * 100, 1), "ret_mediano_pct": round(srt[len(srt) // 2] * 100, 1),
            "ganancia_prom_pct": round(sum(w) / len(w) * 100, 1) if w else 0,
            "perdida_prom_pct": round(sum(l) / len(l) * 100, 1) if l else 0,
            "profit_factor": round(sum(w) / -sum(l), 2) if l and sum(l) < 0 else None,
            "ops_con_20pct_o_mas": round(sum(1 for x in r if x >= 0.2) / len(r) * 100, 1),
            "R_subyacente_prom": round(sum(t["R_subyacente"] for t in tr) / len(tr), 2),
            "capital_inicial": cap0, "capital_final": round(eq, 2), "max_drawdown_pct": round(mdd * 100, 1),
            "por_setup": by("setup"), "por_motivo_salida": by("motivo"), "por_ticker": by("ticker")}


def _group(tr, key):
    g = {}
    for t in tr:
        g.setdefault(t[key], []).append(t["ret_pct"] / 100)
    return g


def diagnose(s, target=20.0):
    if not s.get("operaciones"):
        return ["Sin operaciones: las reglas no se activaron en el periodo. Revisar universo o filtros."]
    d = []
    avg = s["ret_prom_por_op_pct"]; pf = s.get("profit_factor") or 0; sm = s.get("ret_prom_sin_mejor_pct")
    ok = [avg >= target, pf >= 1.5, (sm or 0) > 0]
    d.append(f"Las 3 metas de la firma: promedio {avg}% (meta ≥ {target}%) {'✔' if ok[0] else '✘'} · "
             f"profit factor {pf} (meta ≥ 1.5) {'✔' if ok[1] else '✘'} · "
             f"promedio sin la mejor operación {sm}% (meta > 0) {'✔' if ok[2] else '✘'} → "
             + ("CUMPLE." if all(ok) else "NO CUMPLE."))
    if ok[0] and not ok[2]:
        d.append(f"El promedio depende de una sola operación (+{s.get('mejor_op_pct')}%): sin ella no hay ventaja. Es suerte hasta que se repita.")
    if s["operaciones"] < 30:
        d.append(f"Solo {s['operaciones']} operaciones: muestra pequeña, cualquier conclusión es frágil.")
    if s["R_subyacente_prom"] <= 0:
        d.append("La señal técnica pierde incluso en el subyacente (R promedio ≤ 0): el problema es la señal, no la opción.")
    elif avg < 0:
        d.append("El subyacente gana en R pero la opción pierde: theta, spread y comisiones se comen la ventaja → "
                 "más delta, menos días, o entrar solo con mayor recorrido esperado.")
    m = s["por_motivo_salida"]
    t = m.get("tiempo", {}).get("n", 0)
    if t / s["operaciones"] > 0.35:
        d.append(f"{t} de {s['operaciones']} salen por tiempo: los movimientos son lentos para opciones; "
                 "exigir ADX más alto o setups de ruptura.")
    sp = m.get("stop prima −50 %", {}).get("n", 0) + m.get("stop subyacente", {}).get("n", 0)
    if sp / s["operaciones"] > 0.5:
        d.append("Más de la mitad termina en stop: entradas demasiado tempranas o stops muy ajustados para la volatilidad.")
    for k, v in s["por_setup"].items():
        if v["n"] >= 8 and v["ret_prom_pct"] < 0:
            d.append(f"El setup {k} pierde en promedio ({v['ret_prom_pct']}% en {v['n']} ops): candidato a eliminar o endurecer.")
    if s["max_drawdown_pct"] > 25:
        d.append(f"Drawdown máximo {s['max_drawdown_pct']}%: demasiado para una firma; bajar el riesgo por operación.")
    return d


def run(tickers, anios, p):
    data, all_tr = {}, []
    for sym in tickers:
        try:
            bars, _ = daily_bars(sym.replace(".", "-"), "5y")
            data[sym] = (bars, indicators(bars)); time.sleep(0.3)
        except Exception as e:
            print(f"[backtest] {sym}: sin datos ({e})", file=sys.stderr)
    for sym, (bars, ind) in data.items():
        start = max(205, len(bars) - int(252 * anios))
        all_tr += simulate(sym, bars, ind, p, start)
    return data, all_tr


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--tickers"); ap.add_argument("--universo", choices=["warren", "amplio"], default="warren")
    ap.add_argument("--anios", type=float, default=3); ap.add_argument("--optimizar", action="store_true")
    ap.add_argument("--objetivo", type=float, default=20.0)
    ap.add_argument("--setups", help="lista separada por comas; por defecto todos")
    a = ap.parse_args()
    if a.tickers:
        tk = a.tickers.split(",")
    elif a.universo == "amplio":
        tk = AMPLIO
    else:
        tk = [r["ticker"] for r in (load("warren.json", {}) or {}).get("lista", [])] or AMPLIO
    global P
    if a.setups:
        P = dict(P, setups=tuple(a.setups.split(",")))
    data, tr = run(tk, a.anios, P)
    s = stats(tr)
    out = {"fecha": datetime.now().isoformat(timespec="minutes"), "universo": tk, "anios": a.anios,
           "reglas": P, "resultado": s, "diagnostico": diagnose(s, a.objetivo), "operaciones": tr}
    if a.optimizar:
        # Prueba variantes en la primera mitad (entrenamiento) y valida en la segunda (prueba) para no sobreajustar
        grid_ = {"target_r": [1.5, 2.0, 3.0], "delta": [0.5, 0.6, 0.7], "max_days": [5, 10, 15], "adx_min": [20, 25]}
        res = []
        for combo in itertools.product(*grid_.values()):
            q = dict(P, **dict(zip(grid_.keys(), combo)))
            tr_all = []
            for sym, (bars, ind) in data.items():
                start = max(205, len(bars) - int(252 * a.anios))
                tr_all += simulate(sym, bars, ind, q, start)
            tr_all.sort(key=lambda t: t["entrada_fecha"])
            h = len(tr_all) // 2
            tr_in, tr_out = tr_all[:h], tr_all[h:]
            si, so = stats(tr_in), stats(tr_out)
            if si.get("operaciones", 0) >= 15:
                res.append({"params": dict(zip(grid_.keys(), combo)), "entreno_ret_pct": si["ret_prom_por_op_pct"],
                            "prueba_ret_pct": so.get("ret_prom_por_op_pct"), "ops_prueba": so.get("operaciones"),
                            "prueba_aciertos_pct": so.get("aciertos_pct")})
        res.sort(key=lambda r: r["entreno_ret_pct"], reverse=True)
        out["optimizacion"] = {"nota": "Ordenado por el periodo de entrenamiento; lo que cuenta es 'prueba'. "
                                       "Si una variante solo brilla en entrenamiento, es sobreajuste.", "top": res[:10]}
    pth = save("backtest.json", out)
    print(f"[backtest] → {pth}", file=sys.stderr)
    import json
    print(json.dumps({k: v for k, v in s.items() if k != "por_ticker"}, indent=1, ensure_ascii=False))
    print("\n".join("• " + x for x in out["diagnostico"]))
    if a.optimizar:
        for r in out["optimizacion"]["top"]:
            print(r)


if __name__ == "__main__":
    main()
