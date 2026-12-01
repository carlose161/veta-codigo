"""WARREN — analista fundamental.
Filtro (desde 2026-11-29, decisión del dueño): P/E < 18, ROCE > 15 %, EPS normalizado > 0 y sin caída interanual,
precio de la acción entre $15 y $150, y opciones líquidas cerca del dinero. Máx. 10 empresas.
(Antes: EPS normalizado > 10 USD, que favorecía acciones caras con opciones fuera del alcance de una cuenta de $10k.)
Fuente: SEC EDGAR (números presentados en 10-K/10-Q) + precio de Yahoo.

Definiciones (todas TTM = últimos 12 meses = último 10-K + YTD actual − YTD del año anterior):
  EPS reportado      = EarningsPerShareDiluted TTM
  EPS normalizado    = Utilidad operativa TTM × (1 − 21 %) ÷ acciones diluidas promedio
                       (excluye partidas no operativas: ventas de activos, marcas de inversiones, impuestos raros)
  ROCE               = Utilidad operativa (EBIT) TTM ÷ (Activos totales − Pasivos corrientes)
  P/E                = Precio ÷ EPS reportado TTM
Se excluyen bancos, aseguradoras y financieras (SIC 6000-6799): ROCE no es comparable.

Uso: python3 warren.py [--pe 18] [--roce 15] [--eps 0] [--crec-min 0] [--precio-min 15] [--precio-max 150] [--max 10]
"""
import argparse, sys
from datetime import date, datetime, timedelta
import math, time, urllib.parse
from common import sec_json, get_json, daily_bars, option_chain, save, load, SEC_UA, now_ny, _yahoo_crumb, bs_delta, opt_quote
from strategy import P as REGLAS

FR = "https://data.sec.gov/api/xbrl/frames/us-gaap/{tag}/{unit}/{per}.json"


def frame(tag, unit, per):
    try:
        return {d["cik"]: d for d in sec_json(FR.format(tag=tag, unit=unit, per=per))["data"]}
    except Exception:
        return {}


def _d(s):
    return datetime.strptime(s, "%Y-%m-%d").date()


def ttm(facts, tag, unit):
    """TTM de una partida de flujo (resultados). Devuelve (valor, fecha_fin, detalle) o (None,...)."""
    try:
        rows = facts["facts"]["us-gaap"][tag]["units"][unit]
    except KeyError:
        return None, None, "sin dato"
    rows = [r for r in rows if r.get("form") in ("10-K", "10-Q", "10-K/A", "10-Q/A", "20-F", "40-F") and "start" in r]
    if not rows:
        return None, None, "sin dato"
    for r in rows:
        r["_days"] = (_d(r["end"]) - _d(r["start"])).days
    ann = [r for r in rows if 340 <= r["_days"] <= 380]
    if not ann:
        return None, None, "sin anual"
    A = max(ann, key=lambda r: (r["end"], r.get("filed", "")))
    ytds = [r for r in rows if 80 <= r["_days"] < 340 and _d(r["start"]) > _d(A["end"]) - timedelta(days=5)]
    if not ytds:
        return A["val"], A["end"], "10-K"
    Y = max(ytds, key=lambda r: (r["end"], r["_days"]))
    tgt = _d(Y["end"]) - timedelta(days=365)
    prior = [r for r in rows if abs((_d(r["end"]) - tgt).days) <= 12 and abs(r["_days"] - Y["_days"]) <= 12]
    if not prior:
        return A["val"], A["end"], "10-K (sin YTD comparable)"
    P = max(prior, key=lambda r: r.get("filed", ""))
    return A["val"] + Y["val"] - P["val"], Y["end"], f"10-K {A['end']} + YTD {Y['end']} − YTD {P['end']}"


def ytd_growth(facts, tag, unit):
    try:
        rows = [r for r in facts["facts"]["us-gaap"][tag]["units"][unit] if "start" in r and r.get("form", "").startswith("10")]
    except KeyError:
        return None
    rows = sorted(rows, key=lambda r: (r["end"], r.get("filed", "")))
    if not rows: return None
    L = rows[-1]; dl = (_d(L["end"]) - _d(L["start"])).days
    tgt = _d(L["end"]) - timedelta(days=365)
    for r in rows:
        if abs((_d(r["end"]) - tgt).days) <= 12 and abs((_d(r["end"]) - _d(r["start"])).days - dl) <= 12 and r["val"]:
            return (L["val"] - r["val"]) / abs(r["val"])
    return None


def latest_instant(facts, tag):
    try:
        rows = facts["facts"]["us-gaap"][tag]["units"]["USD"]
    except KeyError:
        return None, None
    rows = [r for r in rows if "start" not in r]
    if not rows: return None, None
    r = max(rows, key=lambda r: (r["end"], r.get("filed", "")))
    return r["val"], r["end"]


def latest_shares(facts):
    for tag in ("WeightedAverageNumberOfDilutedSharesOutstanding", "WeightedAverageNumberOfSharesOutstandingBasic"):
        try:
            rows = facts["facts"]["us-gaap"][tag]["units"]["shares"]
            r = max(rows, key=lambda r: (r["end"], r.get("filed", "")))
            return r["val"]
        except (KeyError, ValueError):
            continue
    return None


def first(facts, tags, fn, *a):
    for t in tags:
        v = fn(facts, t, *a)
        if v and v[0] is not None:
            return v + (t,)
    return (None, None, "sin dato", None)


def options_check(sym, px):
    """Busca un CALL ~delta 0.50 a 30-60 días con spread ≤ 15 % y open interest ≥ 50. Devuelve su costo."""
    try:
        ch = option_chain(sym)
        today = now_ny().date()
        exps = []
        for e in ch.get("expirationDates", []):
            dte = (datetime.fromtimestamp(e).date() - today).days
            if 30 <= dte <= 60: exps.append((abs(dte - 45), dte, e))
        if not exps: return None
        _, dte, e = min(exps)
        best = None
        for o in (option_chain(sym, e).get("options") or [{}])[0].get("calls", []):
            q = opt_quote(o, px, dte / 365, "call")
            oi = o.get("openInterest") or 0
            if not q or oi < (100 if q["estimado"] else 50) or q["spread"] > 0.15: continue
            d = bs_delta(px, o["strike"], dte / 365, q["iv"])
            if best is None or abs(d - 0.5) < best[0]: best = (abs(d - 0.5), q["ask"], q["spread"], q["estimado"])
        if not best or best[0] > 0.15: return None
        return {"prima": round(best[1] * 100, 2), "spread_pct": None if best[3] else round(best[2] * 100, 1), "estimado": best[3]}
    except Exception:
        return None


def lista(tickers, guardar="warren.json", imprimir=True):
    """Modo lista fija: contexto fundamental de cada ticker, sin filtrar a nadie (los ETF no tienen fundamentales).
    guardar=None no toca state/warren.json (lo usa consulta.py para tickers fuera del universo). Devuelve la lista."""
    from common import next_earnings
    tick = {}
    for v in get_json("https://www.sec.gov/files/company_tickers.json", SEC_UA).values():
        tick.setdefault(v["ticker"], v["cik_str"])
    out = []
    for sym in tickers:
        r = {"ticker": sym}
        try:
            bars, meta = daily_bars(sym, "1y")
            px = meta.get("regularMarketPrice") or bars[-1]["c"]
            r.update({"empresa": meta.get("longName") or meta.get("shortName"), "tipo": meta.get("instrumentType"),
                      "precio": round(px, 2), "max_52s": round(max(b["h"] for b in bars), 2), "min_52s": round(min(b["l"] for b in bars), 2),
                      "dias_cotizando": len(bars)})
            if meta.get("instrumentType") == "EQUITY":
                r["earnings"] = next_earnings(sym)
                cik = tick.get(sym.replace("-", "."))
                if cik:
                    f = sec_json(f"https://data.sec.gov/api/xbrl/companyfacts/CIK{cik:010d}.json")
                    eps, eps_end, _, _ = first(f, ["EarningsPerShareDiluted", "EarningsPerShareBasicAndDiluted"], ttm, "USD/shares")
                    op, _, _, _ = first(f, ["OperatingIncomeLoss"], ttm, "USD")
                    assets, _ = latest_instant(f, "Assets"); cl, _ = latest_instant(f, "LiabilitiesCurrent"); sh = latest_shares(f)
                    if eps: r["eps_ttm"] = round(eps, 2); r["pe"] = round(px / eps, 1) if eps > 0 else None; r["datos_hasta"] = eps_end
                    if op and assets and cl and assets - cl > 0: r["roce_pct"] = round(op / (assets - cl) * 100, 1)
                    if op and sh: r["eps_normalizado"] = round(op * 0.79 / sh, 2)
                    g = ytd_growth(f, "EarningsPerShareDiluted", "USD/shares")
                    if g is not None: r["crec_eps_ytd_pct"] = round(g * 100, 1)
                else:
                    r["nota"] = "Sin datos en la SEC todavía (empresa recién listada o extranjera)."
            opt = options_check(sym, px)
            if opt: r["prima_call_delta05"] = opt["prima"]
        except Exception as e:
            r["error"] = f"{type(e).__name__}: {e}"
        out.append(r)
    res = {"fecha": str(now_ny().date()), "modo": "lista", "lista": out}
    if guardar:
        save(guardar, res)
    if imprimir:
        for r in out:
            print(r)
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--pe", type=float, default=18)
    ap.add_argument("--roce", type=float, default=15)
    ap.add_argument("--eps", type=float, default=0, help="EPS normalizado mínimo (USD)")
    ap.add_argument("--crec-min", type=float, default=0, help="crecimiento interanual mínimo del EPS (%%)")
    ap.add_argument("--precio-min", type=float, default=15)
    ap.add_argument("--precio-max", type=float, default=150)
    ap.add_argument("--max", type=int, default=10)
    ap.add_argument("--min-dollar-vol", type=float, default=20e6)
    ap.add_argument("--lista", nargs="?", const="config", help="modo lista fija: tickers separados por comas, o vacío para usar config.universo")
    a = ap.parse_args()
    if a.lista:
        tk = (load("config.json", {}) or {}).get("universo", []) if a.lista == "config" else a.lista.split(",")
        return lista(tk)
    today = now_ny().date()
    y = today.year - 1
    # Etapa 1: pre-filtro barato con "frames" (un dato por empresa para todo el mercado)
    print(f"[Warren] Etapa 1: frames SEC CY{y} …", file=sys.stderr)
    eps_f = frame("EarningsPerShareDiluted", "USD-per-shares", f"CY{y}")
    op_f = frame("OperatingIncomeLoss", "USD", f"CY{y}")
    as_f = frame("Assets", "USD", f"CY{y}Q4I")
    cl_f = frame("LiabilitiesCurrent", "USD", f"CY{y}Q4I")
    pool = []
    for cik, e in eps_f.items():
        op, A, CL = op_f.get(cik), as_f.get(cik), cl_f.get(cik)
        ce = (A["val"] - CL["val"]) if A and CL else None
        roce = op["val"] / ce if op and ce and ce > 0 else None
        # umbrales holgados: el TTM real puede haber cambiado desde CY{y}
        if e["val"] > max(0, a.eps * 0.6) and (roce is None or roce >= a.roce / 100 * 0.6):
            pool.append(cik)
    tick = {}
    for v in get_json("https://www.sec.gov/files/company_tickers.json", SEC_UA).values():
        tick.setdefault(v["cik_str"], (v["ticker"], v["title"]))
    pool = [c for c in pool if c in tick]
    print(f"[Warren] Pre-filtro SEC: {len(pool)} empresas de {len(eps_f)} con EPS en SEC", file=sys.stderr)
    # Etapa 1b: precios en lote (Yahoo) → rango de precio, liquidez y P/E aproximado
    crumb = _yahoo_crumb(); quotes = {}
    syms = [tick[c][0].replace(".", "-") for c in pool]
    for k in range(0, len(syms), 100):
        try:
            url = "https://query2.finance.yahoo.com/v7/finance/quote?symbols=" + ",".join(syms[k:k + 100]) + "&crumb=" + urllib.parse.quote(crumb)
            for q in get_json(url)["quoteResponse"]["result"]:
                quotes[q["symbol"]] = q
        except Exception:
            pass
        time.sleep(0.3)
    keep = []
    for c in pool:
        q = quotes.get(tick[c][0].replace(".", "-"))
        if not q or not q.get("regularMarketPrice"):
            continue
        px = q["regularMarketPrice"]; dv = px * (q.get("averageDailyVolume3Month") or 0)
        if not (a.precio_min <= px <= a.precio_max) or dv < a.min_dollar_vol:
            continue
        if eps_f[c]["val"] > 0 and px / eps_f[c]["val"] > a.pe * 1.8:
            continue
        keep.append(c)
    print(f"[Warren] Tras precio ${a.precio_min:.0f}-${a.precio_max:.0f}, liquidez y P/E aprox.: {len(keep)}", file=sys.stderr)
    pool = keep
    cfg = load("config.json", {}) or {}
    prima_max = (cfg.get("capital", 10000) * REGLAS["risk_pct"] / -REGLAS["opt_stop"])

    # Etapa 2: TTM real por empresa
    passed, rejected, errors = [], {}, 0
    for cik in pool:
        sym, name = tick[cik]
        try:
            sub = sec_json(f"https://data.sec.gov/submissions/CIK{cik:010d}.json")
            sic = int(sub.get("sic") or 0)
            if 6000 <= sic <= 6799:
                rejected["financiera (ROCE no aplica)"] = rejected.get("financiera (ROCE no aplica)", 0) + 1; continue
            f = sec_json(f"https://data.sec.gov/api/xbrl/companyfacts/CIK{cik:010d}.json")
            eps, eps_end, eps_src, _ = first(f, ["EarningsPerShareDiluted", "EarningsPerShareBasicAndDiluted"], ttm, "USD/shares")
            op, op_end, op_src, _ = first(f, ["OperatingIncomeLoss"], ttm, "USD")
            assets, a_end = latest_instant(f, "Assets")
            cl, _ = latest_instant(f, "LiabilitiesCurrent")
            sh = latest_shares(f)
            if None in (eps, op, assets, cl, sh) or assets - cl <= 0 or sh <= 0:
                rejected["datos incompletos en SEC"] = rejected.get("datos incompletos en SEC", 0) + 1; continue
            roce = op / (assets - cl) * 100
            eps_norm = op * (1 - 0.21) / sh
            if eps_norm <= a.eps or roce <= a.roce or eps <= 0:
                rejected["EPS norm. o ROCE bajo el umbral"] = rejected.get("EPS norm. o ROCE bajo el umbral", 0) + 1; continue
            gr = ytd_growth(f, "EarningsPerShareDiluted", "USD/shares")
            if gr is not None and gr * 100 < a.crec_min:
                rejected["EPS cayendo interanual"] = rejected.get("EPS cayendo interanual", 0) + 1; continue
            bars, meta = daily_bars(sym.replace(".", "-"), "3mo")
            px = meta.get("regularMarketPrice") or bars[-1]["c"]
            pe = px / eps if eps > 0 else None
            if not (a.precio_min <= px <= a.precio_max):
                rejected["precio fuera de rango"] = rejected.get("precio fuera de rango", 0) + 1; continue
            if pe is None or pe >= a.pe:
                rejected["P/E ≥ umbral o EPS ≤ 0"] = rejected.get("P/E ≥ umbral o EPS ≤ 0", 0) + 1; continue
            dv = sum(b["c"] * b["v"] for b in bars[-20:]) / max(1, len(bars[-20:]))
            if dv < a.min_dollar_vol:
                rejected["poca liquidez (< $20M/día)"] = rejected.get("poca liquidez (< $20M/día)", 0) + 1; continue
            opt = options_check(sym.replace(".", "-"), px)
            if not opt:
                rejected["sin opciones líquidas cerca del dinero"] = rejected.get("sin opciones líquidas cerca del dinero", 0) + 1; continue
            gap = abs(eps_norm - eps) / abs(eps) if eps else None
            passed.append({"ticker": sym, "empresa": name, "sic": sic, "precio": round(px, 2),
                           "pe": round(pe, 2), "roce_pct": round(roce, 1), "eps_ttm": round(eps, 2),
                           "eps_normalizado": round(eps_norm, 2), "crec_eps_ytd_pct": round(gr * 100, 1) if gr is not None else None,
                           "diferencia_eps_norm_vs_reportado_pct": round(gap * 100, 1) if gap is not None else None,
                           "dolar_vol_20d_M": round(dv / 1e6, 1), "datos_hasta": eps_end, "fuente": eps_src,
                           "deuda_cp_activos": round(cl / assets, 2),
                           "prima_call_delta05": opt["prima"], "spread_pct": opt["spread_pct"], "prima_estimada": opt["estimado"],
                           "cabe_en_cuenta": opt["prima"] <= prima_max})
        except Exception as e:
            errors += 1
    # Ranking: suma de rangos (ROCE alto, P/E bajo), con penalización si el EPS cae
    for key, rev in (("roce_pct", True), ("pe", False)):
        for i, r in enumerate(sorted(passed, key=lambda r: r[key], reverse=rev)):
            r.setdefault("_rank", 0); r["_rank"] += i
    for r in passed:
        if r["crec_eps_ytd_pct"] is not None and r["crec_eps_ytd_pct"] < -15:
            r["_rank"] += len(passed) / 2
    passed.sort(key=lambda r: (not r["cabe_en_cuenta"], r["_rank"]))
    for r in passed: r.pop("_rank", None)
    out = {"fecha": str(today), "criterios": {"pe_max": a.pe, "roce_min_pct": a.roce, "eps_norm_min": a.eps, "crec_eps_min_pct": a.crec_min,
                         "precio_min": a.precio_min, "precio_max": a.precio_max, "prima_max_por_contrato": round(prima_max, 2)},
           "preseleccion": len(pool), "cumplen": len(passed), "errores_datos": errors,
           "rechazos": rejected, "lista": passed[:a.max], "fuera_por_cupo": [r["ticker"] for r in passed[a.max:]]}
    p = save("warren.json", out)
    print(f"[Warren] {len(passed)} cumplen; entrego {len(out['lista'])}. → {p}", file=sys.stderr)
    for r in out["lista"]:
        print(f"{r['ticker']:6} P/E {r['pe']:5.1f}  ROCE {r['roce_pct']:5.1f}%  EPS {r['eps_ttm']:6.2f}  EPSn {r['eps_normalizado']:6.2f}  crecEPS {r['crec_eps_ytd_pct']}%  ${r['precio']}  call Δ0.5 ${r['prima_call_delta05']} {'CABE' if r['cabe_en_cuenta'] else 'no cabe'}")


if __name__ == "__main__":
    main()
