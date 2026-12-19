"""LARRY — control de calidad y riesgo. Revisa el trabajo de Warren y Peter y emite un veredicto por idea.
Veredictos: APROBADA (se puede presentar para dinero real) · SOLO PAPEL · VETADA.
Uso: python3 larry.py   → state/larry.json
"""
import json, sys
from datetime import datetime, timedelta
from common import load, save, now_ny
from strategy import P, delta_fuera_de_rango

CICLICOS = {"13": "petróleo y gas", "29": "refinación", "28": "químicos/fertilizantes", "10": "minería",
            "33": "metales", "44": "transporte marítimo", "36": "semiconductores/electrónica (cíclico de memoria)"}


def metas(s, target=20):
    """Las 3 metas de rendimiento de la firma. Devuelve la lista de las que NO se cumplen."""
    f = []
    if (s.get("ret_prom_por_op_pct") or 0) < target: f.append(f"promedio {s.get('ret_prom_por_op_pct')}% < {target}%")
    if (s.get("profit_factor") or 0) < 1.5: f.append(f"profit factor {s.get('profit_factor')} < 1.5")
    if (s.get("ret_prom_sin_mejor_pct") or 0) <= 0: f.append(f"sin la mejor operación {s.get('ret_prom_sin_mejor_pct')}% ≤ 0")
    return f


def main():
    import argparse
    ap = argparse.ArgumentParser(); ap.add_argument("--peter", default="peter.json"); ap.add_argument("--out", default="larry.json")
    a = ap.parse_args()
    today = now_ny().date()
    w = load("warren.json", {}) or {}; pj = load(a.peter, {}) or {}; bts = {"lista de Warren": load("backtest_warren.json", {}) or {}, "universo amplio": load("backtest_amplio.json", {}) or {}}
    rd = load("rendimiento.json", {}) or {}
    gen, ideas = [], []
    # ---- Warren
    if w.get("fecha") != str(today):
        gen.append(f"Warren: la lista es del {w.get('fecha')}, no de hoy. Re-ejecutar o advertir.")
    lst = w.get("lista", [])
    modo_lista = w.get("modo") == "lista"  # lista fija del dueño: el filtro de búsqueda no aplica
    if not modo_lista:
        if len(lst) > 10: gen.append("Warren entregó más de 10 empresas.")
        if len(lst) < 5: gen.append(f"Warren solo encontró {len(lst)} empresas: los filtros son muy estrictos; la lista no es diversificada.")
    sectors = {}
    lst = [r for r in lst if "pe" in r]  # tras importar estado solo hay tickers: sin datos no hay notas de Warren
    for r in lst:
        notes = []
        c = w.get("criterios", {})
        if not modo_lista and not (r["pe"] < c.get("pe_max", 15) and r["roce_pct"] > c.get("roce_min_pct", 20) and r["eps_normalizado"] > c.get("eps_norm_min", 10)):
            notes.append("NO cumple los criterios (error de Warren)")
        try:
            age = (today - datetime.strptime(r["datos_hasta"], "%Y-%m-%d").date()).days
            if age > 200: notes.append(f"datos financieros de hace {age} días")
        except Exception:
            pass
        if r.get("roce_pct", 0) > 100:
            notes.append(f"ROCE de {r['roce_pct']}%: casi seguro un error de datos (capital empleado mínimo o negativo); no confiar sin revisar el 10-K")
        if (r.get("diferencia_eps_norm_vs_reportado_pct") or 0) > 30:
            notes.append(f"EPS reportado y normalizado difieren {r['diferencia_eps_norm_vs_reportado_pct']}%: hay partidas extraordinarias")
        g = r.get("crec_eps_ytd_pct")
        if g is not None and g < 0: notes.append(f"EPS cayendo ({g}% interanual): P/E bajo puede ser trampa de valor")
        if g is not None and g > 200: notes.append(f"EPS +{g}%: base de comparación anormal; el P/E de hoy puede no repetirse")
        s2 = str(r.get("sic", ""))[:2]
        if s2 in CICLICOS and not str(r.get("sic", "")).startswith("283"): notes.append(f"sector cíclico ({CICLICOS[s2]}): P/E bajo en pico de ciclo es normal, no barato")
        sectors[s2] = sectors.get(s2, 0) + 1
        if r.get("cabe_en_cuenta") is False: notes.append(f"un CALL delta 0.50 cuesta ${r.get('prima_call_delta05')}: no cabe en el riesgo máximo de la cuenta")
        r["_larry_fund"] = notes
    big = [k for k, v in sectors.items() if v >= 3]
    if big: gen.append(f"Concentración sectorial: {', '.join(CICLICOS.get(k, 'SIC ' + k) for k in big)} con 3+ nombres.")
    # ---- Backtest
    for nombre, bt in bts.items():
        if not bt:
            gen.append(f"No hay backtest ({nombre}): no se puede validar ningún setup."); continue
        try:
            age = (today - datetime.fromisoformat(bt["fecha"]).date()).days
            if age > 7: gen.append(f"El backtest ({nombre}) tiene {age} días: re-ejecutar en la revisión semanal.")
        except Exception:
            pass
        res = bt.get("resultado", {})
        if res.get("operaciones"):
            fallas = metas(res)
            if fallas:
                gen.append(f"Backtest ({nombre}, {res['operaciones']} ops): no cumple " + "; ".join(fallas) + ".")
    for cuenta in ("PAPEL", "REAL"):
        s = rd.get(cuenta) or {}
        if s.get("operaciones", 0) >= 5 and metas(s):
            gen.append(f"Libro {cuenta} ({s['operaciones']} ops): no cumple " + "; ".join(metas(s)) + " — revisión obligatoria.")
    # ---- Peter
    fund = {r["ticker"]: r for r in lst}
    for r in pj.get("analisis", []):
        t = r["ticker"]; s = r.get("senal")
        if r.get("error"):
            ideas.append({"ticker": t, "veredicto": "SIN ANÁLISIS", "motivos": [r["error"]]}); continue
        if not s:
            ideas.append({"ticker": t, "veredicto": "SIN SEÑAL", "motivos": [r.get("que_esperar", "")],
                          "fundamental": fund.get(t, {}).get("_larry_fund", [])}); continue
        veto, paper, why = [], [], []
        o = s.get("opcion", {})
        if o.get("contratos_sugeridos", 0) == 0 and s.get("opcion_economica", {}).get("contratos_sugeridos", 0) > 0:
            o = s["opcion_economica"]; why.append(f"se usa el contrato económico (delta {o.get('delta')}): más barato pero más sensible a theta")
        if "contrato" not in o:
            veto.append(f"sin contrato operable: {o.get('error')}")
        else:
            fd = delta_fuera_de_rango(o)
            if fd:
                veto.append(fd)
            if o.get("contratos_sugeridos", 0) == 0:
                veto.append(f"la prima (${o['prima_por_contrato']}) excede el riesgo máximo por operación con este capital")
            if o.get("earnings_dentro_del_plan"):
                veto.append(f"earnings el {o['earnings']} dentro del plazo esperado: es una apuesta binaria")
            elif o.get("earnings_en_vida_opcion"):
                why.append(f"earnings el {o['earnings']} antes del vencimiento: salir obligatoriamente la sesión anterior")
            if o.get("precio_estimado"):
                why.append("prima estimada con el último negocio (antes de la apertura): confirmar spread real antes de operar")
            if (o.get("spread_pct") or 0) > 10:
                paper.append(f"spread {o['spread_pct']}%: costo de entrada/salida alto")
            hv = r.get("hv20_pct") or 0
            if hv and o.get("iv_pct", 0) / hv > 1.5:
                paper.append(f"IV {o['iv_pct']}% vs HV {hv}%: la opción está cara (se paga volatilidad)")
            if o.get("escenario_objetivo_pct", 0) < 20:
                paper.append(f"aun llegando al objetivo, el escenario da {o.get('escenario_objetivo_pct')}% (< 20 %)")
            if o.get("escenario_objetivo_pct", 0) < 1.5 * abs(o.get("escenario_stop_pct", -1)):
                why.append("relación ganancia/pérdida de la opción menor a 1.5")
        if s.get("estado_setup") != "APTO":
            ev = s.get("evidencia_lado")
            paper.append(f"setup {s['setup']} sin evidencia positiva suficiente (SOLO PAPEL)"
                         + (f": historial de 59 sesiones n={ev['n']}, R promedio {ev['R_prom']}" if ev else ""))
        elif s.get("evidencia_lado"):
            ev = s["evidencia_lado"]
            why.append(f"evidencia: {ev['n']} rupturas iguales en 59 sesiones, objetivo primero {ev['objetivo_pct']}%, stop primero {ev['stop_pct']}%, "
                       f"R promedio {ev['R_prom']} — muestra corta y de un solo régimen de mercado")
        if s["estado"].startswith(("INVALIDADA", "CUMPLIDA")):
            veto.append(f"la señal ya no es operable: {s['estado']}")
        if False:
            veto.append("la señal ya se invalidó (precio en el stop)")
        elif s["estado"].startswith("ACTIVADA"):
            ext = abs(r["precio"] - s["entrada"]) / max(s["atr"], 1e-9)
            if ext > 0.5: paper.append(f"el precio ya corrió {ext:.1f} ATR desde el disparador: perseguir el precio empeora el R:R")
        if "macd_sobre_senal" in r and (s["tipo"] == "call") != r["macd_sobre_senal"]:
            why.append("MACD no confirma la dirección")
        fw = fund.get(t, {}).get("_larry_fund", [])
        if s["tipo"] == "put" and t in fund:
            why.append("PUT sobre una empresa que Warren considera de calidad/barata: tesis técnica vs fundamental en conflicto — justificar")
        v = "VETADA" if veto else ("SOLO PAPEL" if paper else "APROBADA")
        ideas.append({"ticker": t, "setup": s["setup"], "veredicto": v, "vetos": veto, "solo_papel_por": paper,
                      "observaciones": why, "fundamental": fw, "contrato": o.get("contrato")})
    out = {"fecha": str(now_ny()), "observaciones_generales": gen, "ideas": ideas,
           "warren_observaciones": {r["ticker"]: r.get("_larry_fund", []) for r in lst}}
    if a.peter != "peter.json":
        gen.insert(0, "Ideas del radar: fuera de la lista de Warren → como máximo SOLO PAPEL.")
        for it in ideas:
            if it.get("veredicto") == "APROBADA": it["veredicto"] = "SOLO PAPEL"
    p = save(a.out, out)
    print(json.dumps(out, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
