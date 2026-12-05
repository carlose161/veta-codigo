"""PETER — Time Machine propia de VETA, simétrica para CALL y PUT (fase 1, 5 dic 2026).

El plugin day-trader-skill solo simula compras al alza. Esta versión hace lo mismo para los dos lados, para que
CALL y PUT reciban exactamente el mismo escrutinio:

  1. Pool: sesiones COMPLETAS (78 velas de 5 min, 9:30–16:00) de los últimos ~60 días, anteriores a hoy.
     Cada vela se guarda como 4 razones respecto al cierre anterior (apertura, máximo, mínimo, cierre).
  2. Una réplica: desde el precio de entrada, para cada vela que queda del día se toma al azar una vela pasada
     de la misma hora (±2 velas) y se escala al precio actual. Se revisa primero el stop y después el objetivo;
     si una vela toca los dos, cuenta como stop.
       CALL: stop si el mínimo ≤ stop; objetivo si el máximo ≥ objetivo.
       PUT : stop si el máximo ≥ stop; objetivo si el mínimo ≤ objetivo.
  3. 10,000 réplicas (semilla 19) → % objetivo primero, % stop primero, % ninguno al cierre, R promedio.
  4. Veredicto igual al del plugin: entre las réplicas que tocan un lado, ¿cuántas veces llega primero el objetivo,
     comparado con el punto de equilibrio 1 / (1 + R del objetivo)?

Es una simulación con las velas propias de los últimos 60 días, no una predicción. Mira solo el día de entrada
(nuestras opciones se sostienen hasta 4 sesiones; la evidencia de varios días está en orb.py).

Uso:
  python3 simulador.py --ticker IBIT --tipo put --entrada 28.77 --stop 29.21 --objetivo 27.03 --hora 10:20
  python3 simulador.py --orb            → simula cada señal ACTIVADA de state/orb.json (CALL y PUT) y guarda state/simulador.json
"""
import argparse, json, random, sys
from orb import bars5, by_day
from common import save, load, now_ny

FULL = 78


def pool(sym, hoy):
    bars, _ = bars5(sym)
    days = by_day(bars)
    out = []
    for d in sorted(days):
        if d >= hoy:
            continue
        day = days[d]
        if len(day) != FULL:
            continue
        prev = day[0]["o"]
        rows = []
        for b in day:
            rows.append((b["o"] / prev, b["h"] / prev, b["l"] / prev, b["c"] / prev))
            prev = b["c"]
        out.append(rows)
    return out


def idx_de_hora(hhmm):
    h, m = (int(x) for x in hhmm.split(":"))
    return max(0, min(FULL - 1, ((h - 9) * 60 + m - 30) // 5))


def simular(sym, tipo, entrada, stop, objetivo, hora, replicas=10000, semilla=19, ventana=2, hoy=None):
    hoy = hoy or now_ny().strftime("%Y-%m-%d")
    P = pool(sym, hoy)
    if len(P) < 10:
        return {"ticker": sym, "error": f"solo {len(P)} sesiones completas: no alcanza para simular"}
    up = tipo == "call"
    risk = abs(entrada - stop)
    if risk <= 0 or (up and objetivo <= entrada) or (not up and objetivo >= entrada):
        return {"ticker": sym, "error": "plan inválido (revisar entrada, stop y objetivo)"}
    R_obj = abs(objetivo - entrada) / risk
    k0 = idx_de_hora(hora) + 1          # la entrada es al cierre de la vela de esa hora
    rnd = random.Random(semilla)
    n_obj = n_stop = n_nada = n_verde = 0
    sumR = 0.0
    for _ in range(replicas):
        px = entrada; res = None
        for k in range(k0, FULL):
            j = min(FULL - 1, max(0, k + rnd.randint(-ventana, ventana)))
            o, h, l, c = rnd.choice(P)[j]
            hi, lo, cl = px * h, px * l, px * c
            if up:
                if lo <= stop: res = "stop"; break
                if hi >= objetivo: res = "obj"; break
            else:
                if hi >= stop: res = "stop"; break
                if lo <= objetivo: res = "obj"; break
            px = cl
        if res == "obj":
            n_obj += 1; n_verde += 1; sumR += R_obj
        elif res == "stop":
            n_stop += 1; sumR -= 1
        else:
            n_nada += 1
            r = ((px - entrada) if up else (entrada - px)) / risk
            sumR += r
            if r > 0: n_verde += 1
    tocan = n_obj + n_stop
    equilibrio = 1 / (1 + R_obj)
    ratio = n_obj / tocan if tocan else 0
    dif = (ratio - equilibrio) * 100
    if not tocan:
        ver = "Ninguna réplica toca un lado: el resultado depende del precio al cierre."
    elif abs(dif) < 5:
        ver = "Cerca de una moneda al aire" if abs(R_obj - 1) < 0.05 else "Cerca del punto de equilibrio"
    elif abs(dif) < 15:
        ver = "Se inclina al objetivo" if dif > 0 else "Se inclina al stop"
    else:
        ver = "Fuertemente hacia el objetivo" if dif > 0 else "Fuertemente hacia el stop"
    ver += f": a {R_obj:.2f}R el objetivo necesita llegar primero en {equilibrio * 100:.0f} % de las réplicas que tocan un lado; llegó en {ratio * 100:.0f} %."
    out = {"ticker": sym, "tipo": tipo, "entrada": entrada, "stop": stop, "objetivo": objetivo, "hora": hora,
           "R_objetivo": round(R_obj, 2), "replicas": replicas, "semilla": semilla, "sesiones_pool": len(P),
           "objetivo_primero_pct": round(n_obj / replicas * 100, 1), "stop_primero_pct": round(n_stop / replicas * 100, 1),
           "ninguno_pct": round(n_nada / replicas * 100, 1), "en_verde_pct": round(n_verde / replicas * 100, 1),
           "R_promedio": round(sumR / replicas, 3), "veredicto": ver}
    if n_nada / replicas > 0.4:
        out["nota"] = "Más de 40 % de las réplicas no toca ni stop ni objetivo antes del cierre: decide el precio al cierre (y los días siguientes)."
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--ticker"); ap.add_argument("--tipo", choices=("call", "put"))
    ap.add_argument("--entrada", type=float); ap.add_argument("--stop", type=float); ap.add_argument("--objetivo", type=float)
    ap.add_argument("--hora", default="10:00"); ap.add_argument("--replicas", type=int, default=10000)
    ap.add_argument("--semilla", type=int, default=19)
    ap.add_argument("--orb", action="store_true", help="simular las señales ACTIVADAS de state/orb.json")
    a = ap.parse_args()
    res = []
    if a.orb:
        o = load("orb.json") or {}
        for r in o.get("analisis", []):
            s = r.get("senal")
            if not s or not str(s.get("estado", "")).startswith("ACTIVADA"):
                continue
            res.append(simular(r["ticker"], s["tipo"], s["entrada"], s["stop"], s["objetivo"], s.get("hora_ruptura", "10:00"),
                               a.replicas, a.semilla))
        save("simulador.json", {"fecha": now_ny().isoformat(timespec="minutes"), "simulaciones": res})
    elif a.ticker and a.tipo and a.entrada and a.stop and a.objetivo:
        res.append(simular(a.ticker.upper(), a.tipo, a.entrada, a.stop, a.objetivo, a.hora, a.replicas, a.semilla))
    else:
        ap.error("usa --orb o --ticker/--tipo/--entrada/--stop/--objetivo")
    for r in res:
        if r.get("error"):
            print(f"{r['ticker']}: {r['error']}"); continue
        print(f"{r['ticker']} {r['tipo'].upper()} entrada {r['entrada']} stop {r['stop']} objetivo {r['objetivo']} ({r['R_objetivo']}R, {r['hora']}) | "
              f"objetivo {r['objetivo_primero_pct']} % · stop {r['stop_primero_pct']} % · ninguno {r['ninguno_pct']} % · "
              f"R prom {r['R_promedio']:+} | {r['veredicto']} (semilla {r['semilla']}, {r['sesiones_pool']} sesiones)")
    if not res:
        print("Sin señales activadas para simular.")


if __name__ == "__main__":
    main()
