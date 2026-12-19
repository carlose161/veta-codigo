"""WARREN + PETER — Volumen, VWAP y Volume Profile (fase 2, decisión de Carlos 5 dic 2026).

SOLO INFORMATIVO hasta que el backtest demuestre que mejora la regla de las 10:00. No cambia ninguna decisión.

Qué calcula con las velas de 5 min (datos gratuitos de Yahoo, ~59 sesiones):
  - VWAP del día y sus bandas (±1 y ±2 desviaciones, ponderadas por volumen); z = (precio − VWAP) / desviación
  - RVOL: volumen acumulado desde la apertura ÷ promedio del volumen acumulado a la MISMA hora en las 20 sesiones previas
  - Volumen de la vela: volumen de la vela ÷ promedio de esa misma vela (misma hora) en las 20 sesiones previas
  - Volume Profile por sesión: POC (precio con más volumen), Value Area 70 % (VAH, VAL)
  - Ubicación de la entrada respecto al Value Area del día anterior (arriba del VAH, dentro, debajo del VAL)

Modos:
  python3 volumen.py hoy [--tickers A,B]       → contexto de hoy por ticker → state/volumen.json (para los reportes)
  python3 volumen.py backtest [--tickers A,B]  → la regla de las 10:00 en ~59 sesiones, con y sin cada filtro de volumen
                                                 → state/volumen_bt.json (para la revisión semanal)

Regla de Larry: un filtro solo se propone para decidir si, en el backtest, mejora el R promedio en los DOS lados
(CALL y PUT) o en el total con suficientes casos (≥ 30 con filtro), y conserva al menos la mitad de las operaciones.
"""
import argparse, math, time
from orb import bars5, by_day, daily_context, allowed, outcome, HOLD_SESSIONS, OR_END, LAST_ENTRY
from common import save, load, now_ny
import regimen

N_REF = 20       # sesiones para el promedio por hora
INICIO_PRUEBA = "2026-12-07"  # desde aquí, casos fuera de muestra
BIN_PCT = 0.001  # tamaño de cada escalón del perfil: 0.1 % del precio


def perfil(day):
    """Volume Profile de una sesión: POC, VAH y VAL (70 %). El volumen de cada vela se reparte entre su máximo y su mínimo."""
    if not day:
        return None
    ref = day[0]["c"]; paso = max(ref * BIN_PCT, 0.01)
    bins = {}
    for b in day:
        lo, hi = math.floor(b["l"] / paso), math.floor(b["h"] / paso)
        n = hi - lo + 1
        for k in range(lo, hi + 1):
            bins[k] = bins.get(k, 0) + (b["v"] or 0) / n
    if not bins or sum(bins.values()) == 0:
        return None
    ks = sorted(bins); poc = max(ks, key=lambda k: bins[k])
    total = sum(bins.values()); acum = bins[poc]; i = j = ks.index(poc)
    while acum < 0.70 * total and (i > 0 or j < len(ks) - 1):
        abajo = bins[ks[i - 1]] if i > 0 else -1
        arriba = bins[ks[j + 1]] if j < len(ks) - 1 else -1
        if arriba >= abajo:
            j += 1; acum += bins[ks[j]]
        else:
            i -= 1; acum += bins[ks[i]]
    return {"poc": round((poc + 0.5) * paso, 2), "val": round(ks[i] * paso, 2), "vah": round((ks[j] + 1) * paso, 2)}


def vwap_z(day_hasta):
    pv = v = pv2 = 0.0
    for b in day_hasta:
        tp = (b["h"] + b["l"] + b["c"]) / 3; w = b["v"] or 0
        pv += tp * w; v += w; pv2 += tp * tp * w
    if not v:
        return None, None, None
    vw = pv / v; sd = math.sqrt(max(pv2 / v - vw * vw, 0))
    z = (day_hasta[-1]["c"] - vw) / sd if sd else 0.0
    return vw, sd, z


def rvol(days, dates, k, idx):
    """Volumen acumulado hasta la vela idx (incluida) frente al promedio a la misma hora en las N_REF sesiones previas."""
    hoy = days[dates[k]]
    acum = sum(b["v"] or 0 for b in hoy[:idx + 1])
    refs = [sum(b["v"] or 0 for b in days[d][:idx + 1]) for d in dates[max(0, k - N_REF):k] if len(days[d]) > idx]
    vela_ref = [days[d][idx]["v"] or 0 for d in dates[max(0, k - N_REF):k] if len(days[d]) > idx]
    rv = acum / (sum(refs) / len(refs)) if refs and sum(refs) else None
    vv = (hoy[idx]["v"] or 0) / (sum(vela_ref) / len(vela_ref)) if vela_ref and sum(vela_ref) else None
    return rv, vv


def senal_con_contexto(days, dates, k, side_filter, atr):
    """Misma regla de orb.scan_day, y además el contexto de volumen de la vela de entrada."""
    day = days[dates[k]]
    rng = [b for b in day if b["hm"] < OR_END]
    if len(rng) < 5:
        return None
    hi, lo = max(b["h"] for b in rng), min(b["l"] for b in rng); mid = (hi + lo) / 2
    for idx, b in enumerate(day):
        if b["hm"] < OR_END:
            continue
        if b["hm"] >= LAST_ENTRY:
            break
        vw, sd, z = vwap_z(day[:idx + 1])
        if vw is None:
            continue
        risk_min = 0.25 * atr if atr else 0
        tipo = None
        if "call" in side_filter and b["c"] > hi and b["c"] > vw:
            tipo = "call"; r = max(b["c"] - mid, risk_min)
        elif "put" in side_filter and b["c"] < lo and b["c"] < vw:
            tipo = "put"; r = max(mid - b["c"], risk_min)
        if not tipo:
            continue
        up = tipo == "call"
        sig = {"tipo": tipo, "t": b["t"], "entrada": b["c"], "r": r,
               "stop": b["c"] - r if up else b["c"] + r,
               "objetivo": b["c"] + max(2 * r, atr or 0) if up else b["c"] - max(2 * r, atr or 0)}
        rv, vv = rvol(days, dates, k, idx)
        prev = perfil(days[dates[k - 1]]) if k > 0 else None
        if prev:
            ubic = "arriba" if b["c"] > prev["vah"] else ("abajo" if b["c"] < prev["val"] else "dentro")
        else:
            ubic = None
        sig["ctx"] = {"rvol": rv, "vol_vela": vv, "z_vwap": z, "ubic_va_ayer": ubic,
                      "a_favor_va": (ubic == "arriba") if up else (ubic == "abajo"),
                      "z_dir": z if up else -z}
        return sig
    return None


FILTROS = {
    "base (regla actual)": lambda c: True,
    "RVOL ≥ 1.2": lambda c: (c["rvol"] or 0) >= 1.2,
    "RVOL ≥ 1.5": lambda c: (c["rvol"] or 0) >= 1.5,
    "vela de ruptura ≥ 1.5× su volumen normal": lambda c: (c["vol_vela"] or 0) >= 1.5,
    "precio a menos de 2 desviaciones del VWAP": lambda c: c["z_dir"] is not None and c["z_dir"] <= 2,
    "fuera del Value Area de ayer, a favor": lambda c: bool(c["a_favor_va"]),
    "dentro del Value Area de ayer": lambda c: c["ubic_va_ayer"] == "dentro",
    "RVOL ≥ 1.2 y a favor del Value Area": lambda c: (c["rvol"] or 0) >= 1.2 and bool(c["a_favor_va"]),
}


def resumen(lst):
    n = len(lst)
    if not n:
        return {"n": 0, "objetivo_pct": None, "stop_pct": None, "R_prom": None}
    return {"n": n, "objetivo_pct": round(100 * sum(1 for x in lst if x["res"] == "objetivo") / n, 1),
            "stop_pct": round(100 * sum(1 for x in lst if x["res"] == "stop") / n, 1),
            "R_prom": round(sum(x["R"] for x in lst) / n, 3)}


def backtest(tickers):
    casos = []
    regs = regimen.por_fecha()  # la misma regla que orb.py, régimen incluido (corregido el 19 dic 2026)
    for sym in tickers:
        try:
            bars, _ = bars5(sym); days = by_day(bars); dates = sorted(days)
            _, _, tr = daily_context(sym)
        except Exception as e:
            print(f"{sym}: sin datos ({e})"); continue
        hoy = now_ny().strftime("%Y-%m-%d")
        for k, d in enumerate(dates):
            if d == hoy or k == 0:
                continue
            tend, atr = tr.get(d, ("SIN DATOS", None))
            reg = regimen.para_sesion(d, regs)
            sig = senal_con_contexto(days, dates, k, allowed(tend, reg), atr)
            if not sig:
                continue
            later = [b for b in days[d] if b["t"] > sig["t"]]
            for d2 in dates[k + 1:k + HOLD_SESSIONS]:
                later += days[d2]
            res, R = outcome(sig, later)
            casos.append({"ticker": sym, "fecha": d, "tipo": sig["tipo"], "res": res, "R": R,
                          "regimen": reg, "tendencia": tend, **sig["ctx"]})
        time.sleep(0.5)
    tabla = {}
    for nombre, f in FILTROS.items():
        sel = [c for c in casos if f(c)]
        tabla[nombre] = {"total": resumen(sel), "call": resumen([c for c in sel if c["tipo"] == "call"]),
                         "put": resumen([c for c in sel if c["tipo"] == "put"])}
    # Prueba fuera de muestra: los filtros se eligieron mirando los datos hasta el 4 dic 2026. Solo los casos
    # desde el 7 dic dicen si la mejora es real.
    oos = [c for c in casos if c["fecha"] >= INICIO_PRUEBA]
    tabla_oos = {nombre: resumen([c for c in oos if f(c)]) for nombre, f in FILTROS.items()}
    base = tabla["base (regla actual)"]["total"]
    for nombre, t in tabla.items():
        if nombre.startswith("base") or not t["total"]["n"]:
            continue
        mejora_total = (t["total"]["R_prom"] or -9) > (base["R_prom"] or 0) + 0.10
        dos_lados = all((t[s]["R_prom"] or -9) > (tabla["base (regla actual)"][s]["R_prom"] or 0)
                        for s in ("call", "put") if t[s]["n"] >= 10)
        t["candidato"] = bool(mejora_total and dos_lados and t["total"]["n"] >= 30 and t["total"]["n"] >= base["n"] / 2)
    out = {"fecha": now_ny().isoformat(timespec="minutes"), "tickers": tickers, "casos": len(casos), "tabla": tabla,
           "fuera_de_muestra": {"desde": INICIO_PRUEBA, "casos": len(oos), "tabla": tabla_oos},
           "regla_de_larry": "Candidato = mejora el R promedio total en > 0.10, no empeora ningún lado con ≥ 10 casos, "
                             "tiene ≥ 30 casos y conserva al menos la mitad de las operaciones. Aun así: un solo régimen de mercado.",
           "detalle": casos}
    save("volumen_bt.json", out)
    print(f"Regla de las 10:00 con filtros de volumen — {len(casos)} casos en {len(tickers)} tickers (~59 sesiones)")
    print(f"{'Filtro':48} {'Total n / %obj / R':24} {'CALL':22} {'PUT':22}")
    for nombre, t in tabla.items():
        f = lambda s: f"{s['n']:3} / {s['objetivo_pct'] if s['objetivo_pct'] is not None else '—':>5} / {s['R_prom'] if s['R_prom'] is not None else '—':>6}"
        print(f"{nombre:48} {f(t['total']):24} {f(t['call']):22} {f(t['put']):22} {'← CANDIDATO' if t.get('candidato') else ''}")
    print(f"\nFuera de muestra (desde {INICIO_PRUEBA}): {len(oos)} casos")
    for nombre, t in tabla_oos.items():
        print(f"  {nombre:48} n {t['n']:3} · %obj {t['objetivo_pct']} · R {t['R_prom']}")
    return out


def hoy(tickers):
    out = []
    for sym in tickers:
        try:
            bars, _ = bars5(sym); days = by_day(bars); dates = sorted(days)
        except Exception as e:
            out.append({"ticker": sym, "error": str(e)}); continue
        d = now_ny().strftime("%Y-%m-%d")
        k = len(dates) - 1 if dates and dates[-1] == d else None
        prev_d = dates[-2] if k is not None and len(dates) > 1 else (dates[-1] if dates else None)
        row = {"ticker": sym, "perfil_ayer": perfil(days[prev_d]) if prev_d else None}
        if len(dates) >= 6:
            ult5 = [b for x in dates[-6:-1] for b in days[x]] if k is not None else [b for x in dates[-5:] for b in days[x]]
            row["perfil_5_dias"] = perfil(ult5)
        if k is not None:
            day = days[d]; idx = len(day) - 1
            vw, sd, z = vwap_z(day)
            rv, vv = rvol(days, dates, k, idx)
            pa = row["perfil_ayer"]
            px = day[-1]["c"]
            row.update({"hora": day[-1]["t"].strftime("%H:%M"), "precio": round(px, 2), "vwap": round(vw, 2) if vw else None,
                        "banda_1": [round(vw - sd, 2), round(vw + sd, 2)] if vw else None,
                        "banda_2": [round(vw - 2 * sd, 2), round(vw + 2 * sd, 2)] if vw else None,
                        "z_vwap": round(z, 2) if z is not None else None, "rvol": round(rv, 2) if rv else None,
                        "perfil_hoy": perfil(day),
                        "ubic_va_ayer": (None if not pa else "arriba del VAH" if px > pa["vah"] else "debajo del VAL" if px < pa["val"] else "dentro")})
        out.append(row)
        time.sleep(0.3)
    save("volumen.json", {"fecha": now_ny().isoformat(timespec="minutes"), "nota": "SOLO INFORMATIVO (fase 2): no cambia decisiones", "tickers": out})
    for r in out:
        if r.get("error"):
            print(f"{r['ticker']}: {r['error']}"); continue
        pa = r.get("perfil_ayer") or {}
        print(f"{r['ticker']:5} precio {r.get('precio')} VWAP {r.get('vwap')} z {r.get('z_vwap')} RVOL {r.get('rvol')} | "
              f"ayer POC {pa.get('poc')} VA {pa.get('val')}–{pa.get('vah')} → {r.get('ubic_va_ayer')}")
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("modo", choices=("hoy", "backtest"))
    ap.add_argument("--tickers")
    a = ap.parse_args()
    tk = a.tickers.split(",") if a.tickers else ((load("config.json", {}) or {}).get("universo") or ["SPY"])
    (hoy if a.modo == "hoy" else backtest)([t.strip().upper() for t in tk])


if __name__ == "__main__":
    main()
