"""MONITOR INTRADÍA — detecta cambios que obligan a reunir al equipo.
Cambios: movimiento ≥ 3 % vs. cierre previo, cruce de disparador/stop/objetivo de una señal de Peter,
ruptura intradía del máximo/mínimo de 20 días (setup formándose), y alertas del libro.
Uso: python3 monitor.py  → state/monitor.json (lista 'cambios' vacía = no molestar al usuario)
"""
import json
from common import daily_bars, load, save, now_ny


def main():
    pj = load("peter.json", {}) or {}; prev = load("monitor.json", {}) or {}
    rad = load("peter_radar.json", {}) or {}
    filas = list(pj.get("analisis", []))
    orb = load("orb.json", {}) or {}
    if (orb.get("fecha") or "")[:10] == now_ny().strftime("%Y-%m-%d"):
        ya0 = {r.get("ticker") for r in filas}
        filas = [r for r in filas if r.get("ticker") not in {o.get("ticker") for o in orb.get("analisis", [])}] + \
                [dict(r, origen="decisión 10:00") for r in orb.get("analisis", [])]
    if rad.get("fecha", "")[:10] == now_ny().strftime("%Y-%m-%d"):
        ya = {r.get("ticker") for r in filas}
        filas += [dict(r, origen="radar") for r in rad.get("analisis", []) if r.get("ticker") not in ya]
    seen = set(prev.get("vistos", [])) if prev.get("dia") == now_ny().strftime("%Y-%m-%d") else set()
    cambios = []
    for r in filas:
        if r.get("error"): continue
        t = r["ticker"]
        try:
            bars, meta = daily_bars(t.replace(".", "-"), "5d")
        except Exception:
            continue
        spot = meta.get("regularMarketPrice") or bars[-1]["c"]
        today = now_ny().strftime("%Y-%m-%d")
        pc = bars[-2]["c"] if (bars[-1]["t"] == today and len(bars) > 1) else bars[-1]["c"]
        ch = (spot / pc - 1) * 100 if pc else 0
        def add(key, txt):
            if key not in seen:
                seen.add(key); cambios.append({"ticker": t, "origen": r.get("origen", "Warren"), "evento": txt, "precio": round(spot, 2), "cambio_pct": round(ch, 2)})
        if abs(ch) >= 3:
            add(f"{t}:mov{int(ch // 3)}", f"movimiento de {ch:+.1f}% vs. cierre previo")
        s = r.get("senal")
        if s:
            up = s["tipo"] == "call"
            if (up and spot >= s["entrada"]) or (not up and spot <= s["entrada"]):
                add(f"{t}:trig", f"{s['setup']}: el precio cruzó el disparador {s['entrada']}")
            if (up and spot <= s["stop"]) or (not up and spot >= s["stop"]):
                add(f"{t}:stop", f"{s['setup']}: el precio tocó el nivel de stop {s['stop']} (señal invalidada)")
        else:
            if spot > r["max_20d"]:
                add(f"{t}:hi20", f"rompe el máximo de 20 días ({r['max_20d']}) — posible CALL-BREAKOUT al cierre si hay volumen")
            if spot < r["min_20d"]:
                add(f"{t}:lo20", f"rompe el mínimo de 20 días ({r['min_20d']}) — posible PUT-RUPTURA al cierre si hay volumen")
    save("monitor.json", {"dia": now_ny().strftime("%Y-%m-%d"), "hora": now_ny().isoformat(timespec="minutes"),
                          "vistos": sorted(seen), "cambios": cambios})
    print(json.dumps(cambios, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
