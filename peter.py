"""PETER — análisis técnico y plan de opciones (solo COMPRA de CALL o PUT).
Lee state/warren.json (o --tickers) y escribe state/peter.json.
Uso: python3 peter.py [--tickers MU,ADBE] [--capital 10000]
"""
import argparse, math, sys, time
from datetime import datetime, timezone, date, timedelta
from common import daily_bars, indicators, option_chain, next_earnings, bs_price, bs_delta, save, load, now_ny, opt_quote
from strategy import signal, trend, watch_note, P, estado_setup, topes


def completed_index(bars):
    n = now_ny()
    if bars and bars[-1]["t"] == n.strftime("%Y-%m-%d") and (n.hour, n.minute) < (16, 5):
        return len(bars) - 2  # la vela de hoy aún no cerró
    return len(bars) - 1


def pick_option(sym, sig, spot, earn, capital, target_delta=None):
    """Elige el contrato (decisión de Carlos, 19 dic 2026): busca en todo el rango de delta 0.35–0.60 y todas las
    deltas del rango pesan igual; la delta ya no se usa para ordenar. Entre los contratos del rango gana, en este orden:
    1) que quepa en los topes de la cuenta (prima y pérdida al stop de −50 %), 2) spread (sin castigo hasta 5 %)
    y vencimiento cercano a 45 días, 3) más open interest. target_delta se ignora (se deja por compatibilidad)."""
    lo, hi = P["delta_min"], P["delta_max"]
    r_pct0, p_pct0 = topes(sig.get("estado_setup"))
    ch = option_chain(sym)
    today = now_ny().date()
    exps = []
    for e in ch.get("expirationDates", []):
        dte = (datetime.fromtimestamp(e, timezone.utc).date() - today).days
        if P["dte_min"] <= dte <= P["dte_max"]:
            exps.append((abs(dte - P["dte_target"]), dte, e))
    if not exps:
        return {"error": "no hay vencimientos entre 30 y 60 días"}
    exps.sort()
    best = None
    for _, dte, e in exps[:3]:
        c = option_chain(sym, e); time.sleep(0.3)
        rows = (c.get("options") or [{}])[0].get("calls" if sig["tipo"] == "call" else "puts", [])
        T = dte / 365
        for o in rows:
            q = opt_quote(o, spot, T, sig["tipo"])
            oi = o.get("openInterest") or 0
            if not q or q["spread"] > 0.15 or oi < (100 if q["estimado"] else 50):
                continue
            iv, spr, mid = q["iv"], q["spread"], (q["bid"] + q["ask"]) / 2
            d = abs(bs_delta(spot, o["strike"], T, iv, kind=sig["tipo"]))
            if not (lo <= round(d, 2) <= hi):
                continue  # fuera del rango permitido de delta
            prima = q["ask"] * 100
            cabe = prima <= capital * p_pct0 and prima * -P["opt_stop"] <= capital * r_pct0
            score = (0 if cabe else 1, round(max(0, spr - 0.05) + abs(dte - P["dte_target"]) / 300, 4), -oi)
            if best is None or score < best[0]:
                best = (score, dict(o, bid=q["bid"], ask=q["ask"], _est=q["estimado"]), dte, iv, d, spr, mid)
    if not best:
        return {"error": f"ningún contrato con delta {lo:.2f}–{hi:.2f}, spread ≤ 15 % y open interest ≥ 50"}
    _, o, dte, iv, d, spr, mid = best
    K, T, ask, bid = o["strike"], dte / 365, o["ask"], o["bid"]
    hold = max(3, min(P["max_days"], round(2 * sig["riesgo_accion"] / max(sig["atr"], 1e-9))))
    cal = hold * 1.4 / 365
    exit_haircut = 1 - spr / 2
    v_tgt = bs_price(sig["objetivo"], K, T - cal, iv * 0.95, kind=sig["tipo"]) * exit_haircut
    v_stp = bs_price(sig["stop"], K, T - cal / 2, iv, kind=sig["tipo"]) * exit_haircut
    v_stp = max(v_stp, ask * (1 + P["opt_stop"]))  # el stop de −50 % de la prima limita la pérdida
    risk_ct = ask * 100 * min(1 - v_stp / ask, -P["opt_stop"])
    r_pct, p_pct = topes(sig.get("estado_setup"))  # 5 % normal, hasta 10 % solo si el setup es APTO
    n_risk = math.floor(capital * r_pct / max(risk_ct, 1e-9))
    n_prem = math.floor(capital * p_pct / (ask * 100))
    n = max(0, min(n_risk, n_prem))
    exp_date = (now_ny().date() + timedelta(days=dte)).isoformat()
    earn_in_life = bool(earn and now_ny().date().isoformat() <= earn <= exp_date)
    earn_in_hold = bool(earn and earn <= (now_ny().date() + timedelta(days=int(hold * 1.4) + 1)).isoformat())
    return {"contrato": o["contractSymbol"], "tipo": sig["tipo"].upper(), "strike": K, "vencimiento": exp_date,
            "dte": dte, "bid": bid, "ask": ask, "spread_pct": round(spr * 100, 1), "iv_pct": round(iv * 100, 1),
            "delta": round(d, 2), "open_interest": o.get("openInterest"), "volumen": o.get("volume"),
            "prima_por_contrato": round(ask * 100, 2), "dias_estimados": hold,
            "escenario_objetivo_pct": round((v_tgt / ask - 1) * 100, 1),
            "escenario_stop_pct": round((v_stp / ask - 1) * 100, 1),
            "contratos_sugeridos": n, "tope_prima": round(capital * p_pct, 2), "costo_total": round(n * ask * 100, 2),
            "perdida_max_estimada": round(n * risk_ct, 2),
            "earnings": earn, "earnings_en_vida_opcion": earn_in_life, "earnings_dentro_del_plan": earn_in_hold,
            "precio_estimado": bool(o.get("_est")),
            "nota_precio": ("Antes de la apertura no hay bid/ask: se usa el último precio negociado y una IV calculada. "
                            "Confirmar spread y prima en la apertura.") if o.get("_est") else None,
            "stop_prima": round(ask * (1 + P["opt_stop"]), 2), "breakeven_trigger_prima": round(ask * (1 + P["be_trigger"]), 2)}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--tickers")
    ap.add_argument("--capital", type=float, default=None)
    ap.add_argument("--out", default="peter.json", help="peter_radar.json para ideas fuera de la lista de Warren")
    ap.add_argument("--origen", default="Warren")
    a = ap.parse_args()
    cfg = load("config.json", {}) or {}
    capital = a.capital or cfg.get("capital", 10000)
    tickers = a.tickers.split(",") if a.tickers else [r["ticker"] for r in (load("warren.json", {}) or {}).get("lista", [])]
    out = []
    for sym in tickers:
        ys = sym.replace(".", "-")
        try:
            bars, meta = daily_bars(ys, "2y")
            ind = indicators(bars)
            i = completed_index(bars)
            spot = meta.get("regularMarketPrice") or bars[-1]["c"]
            corto = i < 200 or ind["sma50"][i] is None  # historial corto (p. ej. una salida a bolsa reciente)
            sig = None if corto else signal(bars, ind, i)
            hi52 = max(b["h"] for b in bars[-252:]); lo52 = min(b["l"] for b in bars[-252:])
            r_ = lambda x, n=2: round(x, n) if x is not None else None
            ini = max(0, i - 19)
            row = {"ticker": sym, "precio": round(spot, 2), "vela_analizada": bars[i]["t"],
                   "tendencia": "SIN DATOS" if corto else trend(ind, i), "sma20": r_(ind["sma20"][i]), "sma50": r_(ind["sma50"][i]),
                   "sma200": r_(ind["sma200"][i]),
                   "rsi": r_(ind["rsi"][i], 1), "adx": round(ind["adx"][i] or 0, 1), "atr": r_(ind["atr"][i]),
                   "macd_sobre_senal": (ind["macd"][i] or 0) > (ind["macd_sig"][i] or 0),
                   "hv20_pct": round((ind["hv20"][i] or 0) * 100, 1), "max_52s": round(hi52, 2), "min_52s": round(lo52, 2),
                   "max_20d": round(max(b["h"] for b in bars[ini:i + 1]), 2), "min_20d": round(min(b["l"] for b in bars[ini:i + 1]), 2),
                   "sesiones_historial": len(bars)}
            if sig:
                earn = next_earnings(ys)
                sig["estado_setup"] = estado_setup(sig["setup"]) if a.origen == "Warren" else "SOLO PAPEL"  # antes de dimensionar
                sig["opcion"] = pick_option(ys, sig, spot, earn, capital)  # ya prefiere, dentro de 0.35–0.60, el que cabe
                # ¿ya se disparó / invalidó hoy?
                if sig["tipo"] == "call":
                    sig["estado"] = "INVALIDADA (ya en stop)" if spot <= sig["stop"] else ("ACTIVADA (precio sobre el disparador)" if spot >= sig["entrada"] else "PENDIENTE (esperar que rompa el disparador)")
                else:
                    sig["estado"] = "INVALIDADA (ya en stop)" if spot >= sig["stop"] else ("ACTIVADA (precio bajo el disparador)" if spot <= sig["entrada"] else "PENDIENTE (esperar que rompa el disparador)")
                sig["estado_setup"] = estado_setup(sig["setup"]) if a.origen == "Warren" else "SOLO PAPEL"
                row["senal"] = sig
            else:
                row["senal"] = None
                row["que_esperar"] = (f"Historial de solo {len(bars)} sesiones: sin tendencia diaria ni señales de Peter "
                                      "(necesitan ~200). Usar solo la regla de las 10:00 con cautela.") if corto else watch_note(bars, ind, i)
            out.append(row)
        except Exception as e:
            out.append({"ticker": sym, "error": f"{type(e).__name__}: {e}"})
        time.sleep(0.4)
    res = {"fecha": str(now_ny()), "origen": a.origen, "capital": capital, "reglas": P, "analisis": out}
    p = save(a.out, res)
    print(f"[Peter] {sum(1 for r in out if r.get('senal'))} señales de {len(out)} → {p}", file=sys.stderr)
    for r in out:
        if r.get("error"):
            print(f"{r['ticker']:6} ERROR {r['error']}"); continue
        s = r["senal"]
        if s:
            o = s["opcion"]
            print(f"{r['ticker']:6} {s['setup']:14} {s['estado'][:9]} entrada {s['entrada']} stop {s['stop']} obj {s['objetivo']} | "
                  + (f"{o.get('contrato')} ask {o.get('ask')} Δ{o.get('delta')} IV {o.get('iv_pct')}% esc +{o.get('escenario_objetivo_pct')}%/{o.get('escenario_stop_pct')}% x{o.get('contratos_sugeridos')} earn {o.get('earnings')}" if "contrato" in o else o.get("error")))
        else:
            print(f"{r['ticker']:6} {r['tendencia']:8} ADX {r['adx']:4} RSI {str(r['rsi']):4} — {r['que_esperar']}")


if __name__ == "__main__":
    main()
