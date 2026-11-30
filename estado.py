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
