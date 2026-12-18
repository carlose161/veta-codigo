"""ESTADO — la memoria mínima de VETA entre sesiones, para guardarla en Claude Docs (bloque JSON de una línea).

  python3 estado.py exportar            → imprime UNA línea JSON con lo que debe sobrevivir a la sesión
  python3 estado.py importar <archivo>   → escribe esa JSON en state/*.json para que los scripts la usen
  python3 estado.py radar               → imprime los tickers del radar de hoy separados por comas (o nada)

Se guarda solo lo que no se puede recalcular rápido: config, libro (posiciones y cierres), los tickers de
Warren y del radar con su fecha, lo ya avisado hoy por la vigilancia, y el resumen de los dos backtests.
Las señales de Peter, los veredictos de Larry y el rendimiento se recalculan en cada corrida.
"""
import json, sys
from common import load, save, now_ny

BT_KEYS = ("operaciones", "aciertos_pct", "ret_prom_por_op_pct", "ret_mediano_pct", "profit_factor",
           "ret_prom_sin_mejor_pct", "mejor_op_pct", "max_drawdown_pct", "R_subyacente_prom")


def _bt(b):
    if not b:
        return None
    r = b.get("resultado", {})
    out = {k: r.get(k) for k in BT_KEYS}
    out["por_setup"] = {k: [v.get("n"), v.get("ret_prom_pct")] for k, v in (r.get("por_setup") or {}).items()}
    return {"fecha": b.get("fecha"), "r": out}


def _bt_back(b):
    if not b:
        return None
    r = dict(b["r"])
    r["por_setup"] = {k: {"n": v[0], "ret_prom_pct": v[1]} for k, v in (r.get("por_setup") or {}).items()}
    return {"fecha": b.get("fecha"), "resultado": r}


# Decisiones del dueño que cambian la configuración guardada en la memoria. Se aplican una sola vez al importar
# (quedan anotadas en config["decisiones_aplicadas"]) y la próxima exportación las guarda en el documento.
def _riesgo_escalonado(cfg):
    cfg.setdefault("parametros", {}).update({"risk_pct": 0.025, "prem_pct": 0.05, "risk_pct_apto": 0.05, "prem_pct_apto": 0.10})
    cfg["nota"] = ("capital en USD (CA$10,000 a 1.44). Decisión de Carlos 2026-11-30: hasta 30 % del capital invertido a la vez. "
                   "Decisión de Carlos 2026-12-05 (riesgo escalonado): cada operación hasta 5 % de prima (~US$347), y hasta 10 % "
                   "(~US$694) solo si el setup es APTO; stop de −50 % de la prima. Contratos con delta 0.35–0.60, nunca 0.25 "
                   "('una moneda al aire'). Opciones de 14–45 días (ideal 21). Wealthsimple no cobra comisión en opciones; el spread sí cuesta.")


def _universo_dic(cfg):
    cfg["universo"] = ["SOFI", "F", "WFC", "NVDL", "RIVN", "IBIT", "BNO", "NVDA"]
    cfg["nota_universo"] = ("Decisión de Carlos 2026-12-05: universo de 8 tickers (liquidez, ATM < $300, regla de las 10:00 "
                            "con evidencia). Salen SPY, AVGO, TQQQ y ANT. NVDA se queda por decisión del dueño aunque sus "
                            "contratos casi nunca caben en el 5 %; NVDL (NVDA ×2) es la forma barata de operarla. "
                            "Confirmar spreads en vivo: un ticker con spread ATM > 10 % se revisa.")


def _tendencias_dic(cfg):
    # Decisión de Carlos, 18 dic 2026: aprovechar mejor las tendencias. Régimen de mercado (SPY/QQQ vs. media de 20 días)
    # en la regla de las 10:00, setup de TENDENCIA en papel, QQQ y SPY para ese setup y escáner de fuerza relativa.
    cfg["universo_tendencia_extra"] = ["QQQ", "SPY"]
    est = cfg.setdefault("estado_setups", {})
    est.setdefault("TENDENCIA-CALL", "SOLO PAPEL"); est.setdefault("TENDENCIA-PUT", "SOLO PAPEL")
    cfg["nota_tendencias"] = ("18 dic 2026 (Carlos): régimen de mercado en la regla de las 10:00 (CALL permitidos si SPY y QQQ "
                              "están sobre su media de 20 días aunque el ticker siga bajista; PUT al revés). Setup de TENDENCIA "
                              "(retroceso a la media de 10 días, stop dinámico, 30–60 días de vencimiento) solo en papel, con "
                              "universo + QQQ, SPY y hasta 5 líderes del escáner de fuerza relativa. Se evalúa cada sábado.")


DECISIONES = [("2026-12-05-riesgo-escalonado", _riesgo_escalonado), ("2026-12-05-universo", _universo_dic),
              ("2026-12-18-tendencias", _tendencias_dic)]


def _aplicar_decisiones(cfg):
    hechas = cfg.setdefault("decisiones_aplicadas", [])
    nuevas = []
    for clave, f in DECISIONES:
        if clave not in hechas:
            f(cfg); hechas.append(clave); nuevas.append(clave)
    return nuevas


def exportar():
    w = load("warren.json") or {}
    rad = load("peter_radar.json") or {}
    mon = load("monitor.json") or {}
    st = {"v": 2, "guardado": now_ny().isoformat(timespec="minutes"),
          "config": load("config.json"), "libro": load("libro.json"),
          "warren": {"fecha": w.get("fecha"), "tickers": [r["ticker"] for r in w.get("lista", [])]} if w else None,
          "radar": {"fecha": (rad.get("fecha") or "")[:10], "tickers": [r["ticker"] for r in rad.get("analisis", [])]} if rad else None,
          "monitor": {"dia": mon.get("dia"), "vistos": mon.get("vistos", [])} if mon else None,
          "bt_warren": _bt(load("backtest_warren.json")), "bt_amplio": _bt(load("backtest_amplio.json")),
          "historial": (load("historial_carlos.json") or {}).get("resumen")}
    print(json.dumps(st, ensure_ascii=False, separators=(",", ":"), default=str))


def importar(path):
    txt = open(path, encoding="utf-8").read().strip()
    txt = txt[txt.index("{"):txt.rindex("}") + 1]
    st = json.loads(txt)
    n = 0
    if st.get("config") is not None:
        nuevas = _aplicar_decisiones(st["config"])
        if nuevas:
            print("Decisiones del dueño aplicadas a la configuración:", ", ".join(nuevas))
    for key, fname in (("config", "config.json"), ("libro", "libro.json")):
        if st.get(key) is not None:
            save(fname, st[key]); n += 1
    w = st.get("warren")
    if w and not (load("warren.json") or {}).get("lista"):  # no pisar una lista completa recién calculada
        save("warren.json", {"fecha": w.get("fecha"), "lista": [{"ticker": t} for t in w.get("tickers", [])]}); n += 1
    if st.get("radar"):
        save("radar.json", st["radar"]); n += 1
    if st.get("monitor"):
        save("monitor.json", st["monitor"]); n += 1
    for key, fname in (("bt_warren", "backtest_warren.json"), ("bt_amplio", "backtest_amplio.json")):
        if st.get(key) and not load(fname):
            save(fname, _bt_back(st[key])); n += 1
    if st.get("historial") and not load("historial_carlos.json"):
        save("historial_carlos.json", {"resumen": st["historial"], "nota": "solo el resumen; el detalle está en el respaldo privado"}); n += 1
    print(f"Estado importado ({n} archivos) — guardado {st.get('guardado')}")


def radar():
    r = load("radar.json") or {}
    rad = load("peter_radar.json") or {}
    hoy = now_ny().strftime("%Y-%m-%d")
    if (rad.get("fecha") or "")[:10] == hoy:
        print(",".join(x["ticker"] for x in rad.get("analisis", [])))
    elif r.get("fecha") == hoy:
        print(",".join(r.get("tickers", [])))


if __name__ == "__main__":
    if len(sys.argv) >= 2 and sys.argv[1] == "exportar":
        exportar()
    elif len(sys.argv) >= 3 and sys.argv[1] == "importar":
        importar(sys.argv[2])
    elif len(sys.argv) >= 2 and sys.argv[1] == "radar":
        radar()
    else:
        print(__doc__)
