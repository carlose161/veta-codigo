"""FLUJO — actividad inusual de opciones con datos gratuitos de Yahoo (sustituto parcial de Unusual Whales).

Por cada ticker lee las cadenas de opciones de los vencimientos cercanos y mide, contrato por contrato:
  volumen del día, open interest (OI), volumen / OI, prima negociada (volumen × último precio × 100)
  y dónde se negoció el último precio frente al bid/ask (lado aproximado).
Un contrato es "inusual" si cumple a la vez: volumen ≥ vol_min, volumen / OI ≥ vol_oi_min y prima ≥ prima_min.

Limitaciones (decirlas cuando importen):
  - Yahoo da el volumen ACUMULADO del día, no operación por operación, con ~15 min de retraso.
  - No dice quién inició la operación: el "lado" se deduce del último precio (≥ ask → compra probable,
    ≤ bid → venta probable). Un PUT comprado puede ser una cobertura, no una apuesta bajista.
  - El OI se actualiza una vez al día (al cierre anterior): volumen > OI sugiere posiciones nuevas.

Uso: python flujo.py [--tickers SPY,NVDA] [--dias 45] [--dias-min 7]   → state/flujo.json
"""
import argparse, time
from datetime import datetime, timezone
from common import option_chain, save, load, now_ny

UNIVERSO_DEF = ["SPY", "IBIT", "NVDA", "BNO", "AVGO", "TQQQ", "ANT"]


def _lado(last, bid, ask):
    if not last or not (bid or ask):
        return "—"
    if ask and last >= ask:
        return "al ask"
    if bid and last <= bid:
        return "al bid"
    if bid and ask:
        return "cerca del ask" if last >= (bid + ask) / 2 else "cerca del bid"
    return "—"


def analyze(sym, dias_max=45, dias_min=7, venc_max=6):
    """Devuelve {ticker, precio, filas:[...]} con los contratos con volumen de los vencimientos entre dias_min y dias_max.
    Por defecto deja fuera los de menos de 7 días (0DTE y semanales: mucho volumen especulativo que VETA no opera)."""
    r0 = option_chain(sym)
    spot = (r0.get("quote") or {}).get("regularMarketPrice")
    ahora = time.time()
    exps = [e for e in (r0.get("expirationDates") or []) if dias_min <= (e - ahora) / 86400 <= dias_max][:venc_max]
    primero = (r0.get("options") or [{}])[0]
    filas = []
    for e in exps:
        ch = primero if primero.get("expirationDate") == e else (option_chain(sym, e).get("options") or [{}])[0]
        dte = max(0, round((e - ahora) / 86400))
        venc = datetime.fromtimestamp(e, timezone.utc).strftime("%Y-%m-%d")
        for tipo, lista in (("CALL", ch.get("calls") or []), ("PUT", ch.get("puts") or [])):
            for o in lista:
                vol = o.get("volume") or 0
                if vol <= 0:
                    continue
                oi = o.get("openInterest") or 0
                last, bid, ask = o.get("lastPrice") or 0, o.get("bid") or 0, o.get("ask") or 0
                k = o.get("strike")
                dist = ((k / spot - 1) * 100 if tipo == "CALL" else (1 - k / spot) * 100) if spot and k else None
                lt = o.get("lastTradeDate")
                filas.append({
                    "ticker": sym, "tipo": tipo, "strike": k, "vencimiento": venc, "dte": dte,
                    "volumen": vol, "oi": oi, "vol_oi": round(vol / oi, 2) if oi else None,
                    "ultimo": last, "bid": bid, "ask": ask, "lado": _lado(last, bid, ask),
                    "prima_usd": round(vol * last * 100), "iv_pct": round((o.get("impliedVolatility") or 0) * 100, 1),
                    "fuera_del_dinero_pct": round(dist, 1) if dist is not None else None,
                    "ultimo_negocio": datetime.fromtimestamp(lt, timezone.utc).strftime("%Y-%m-%d %H:%M") if lt else None,
                    "contrato": o.get("contractSymbol"),
                })
        time.sleep(0.25)
    return {"ticker": sym, "precio": spot, "vencimientos": len(exps), "filas": filas}


def es_inusual(f, vol_min=100, vol_oi_min=1.0, prima_min=25000, dist_min=-10, dist_max=25):
    """dist_* = % fuera del dinero (negativo = dentro). Los contratos muy dentro del dinero se excluyen:
    suelen ser sintéticos, arbitraje de dividendos o cierres, no apuestas direccionales."""
    d = f.get("fuera_del_dinero_pct")
    return (f["volumen"] >= vol_min and f["prima_usd"] >= prima_min
            and (f["oi"] == 0 or f["volumen"] / f["oi"] >= vol_oi_min)
            and d is not None and dist_min <= d <= dist_max)


def resumen(r, **criterios):
    """Totales del ticker y sesgo según la prima inusual negociada en el lado comprador."""
    fs = r.get("filas", [])
    s = {"ticker": r["ticker"], "precio": r.get("precio")}
    for t in ("CALL", "PUT"):
        ft = [f for f in fs if f["tipo"] == t]
        inu = [f for f in ft if es_inusual(f, **criterios)]
        s[f"vol_{t}"] = sum(f["volumen"] for f in ft)
        s[f"prima_{t}"] = sum(f["prima_usd"] for f in ft)
        s[f"inusuales_{t}"] = len(inu)
        s[f"prima_inusual_{t}"] = sum(f["prima_usd"] for f in inu)
        s[f"compra_inusual_{t}"] = sum(f["prima_usd"] for f in inu if f["lado"] in ("al ask", "cerca del ask"))
    s["put_call"] = round(s["vol_PUT"] / s["vol_CALL"], 2) if s["vol_CALL"] else None
    c, p = s["compra_inusual_CALL"], s["compra_inusual_PUT"]
    if c + p == 0:
        s["sesgo"] = "sin flujo inusual"
    elif c >= 1.5 * p:
        s["sesgo"] = "alcista (CALL comprados)"
    elif p >= 1.5 * c:
        s["sesgo"] = "bajista o cobertura (PUT comprados)"
    else:
        s["sesgo"] = "mixto"
    return s


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--tickers")
    ap.add_argument("--dias", type=int, default=45)
    ap.add_argument("--dias-min", type=int, default=7)
    a = ap.parse_args()
    tickers = a.tickers.split(",") if a.tickers else ((load("config.json", {}) or {}).get("universo") or UNIVERSO_DEF)
    out, res = [], []
    for t in tickers:
        try:
            r = analyze(t, a.dias, a.dias_min)
        except Exception as e:  # noqa
            r = {"ticker": t, "error": f"{type(e).__name__}: {e}", "filas": []}
        out.append(r)
        if not r.get("error"):
            res.append(resumen(r))
    inusuales = sorted((f for r in out for f in r["filas"] if es_inusual(f)), key=lambda f: -f["prima_usd"])
    save("flujo.json", {"fecha": str(now_ny()), "resumen": res, "inusuales": inusuales[:100],
                        "errores": {r["ticker"]: r["error"] for r in out if r.get("error")}})
    for s in res:
        print(f"{s['ticker']:6} P/C {s['put_call']}  inusuales CALL {s['inusuales_CALL']} (US$ {s['prima_inusual_CALL']:,}) "
              f"PUT {s['inusuales_PUT']} (US$ {s['prima_inusual_PUT']:,})  → {s['sesgo']}")
    for f in inusuales[:15]:
        print(f"  {f['ticker']:6} {f['tipo']:4} {f['strike']:>8} {f['vencimiento']} vol {f['volumen']:>6} OI {f['oi']:>6} "
              f"US$ {f['prima_usd']:>10,} {f['lado']}")


if __name__ == "__main__":
    main()
