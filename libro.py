"""LIBRO DE OPERACIONES — posiciones de papel de la mesa y operaciones reales del usuario.

  python3 libro.py revisar                 # marca posiciones abiertas, aplica reglas de salida (papel), alerta (real),
                                           # y abre en papel las señales de Peter que se activaron
  python3 libro.py abrir --ticker MU [--real --prima 3.20 --contratos 2]   # abre desde state/peter.json
  python3 libro.py registrar --contrato MU270115C00630000 --prima 3.2 --contratos 2 --stop 620 --objetivo 710 --real
  python3 libro.py cerrar --id 7 --prima 4.10 [--motivo "manual"]
  python3 libro.py rendimiento             # métricas separadas papel / real, contra el objetivo de 20 %/operación
Estado en state/libro.json. Nunca envía órdenes a ningún broker.
"""
import argparse, json, re, sys
from datetime import datetime, timezone, timedelta
from common import option_chain, daily_bars, save, load, now_ny, next_earnings, get_json
from strategy import P, estado_setup, delta_fuera_de_rango
from backtest import stats, diagnose, COMM


def book():
    return load("libro.json", {"siguiente_id": 1, "abiertas": [], "cerradas": [], "eventos": []}) or {}


def parse_contract(c):
    m = re.match(r"^([A-Z.\-]+)(\d{6})([CP])(\d{8})$", c)
    if not m:
        raise ValueError(f"símbolo de contrato inválido: {c}")
    root, ymd, cp, k = m.groups()
    exp = datetime.strptime(ymd, "%y%m%d").replace(tzinfo=timezone.utc)
    return root, exp, "call" if cp == "C" else "put", int(k) / 1000


def quote_contract(c):
    root, exp, kind, K = parse_contract(c)
    ch = option_chain(root, int(exp.timestamp()))
    rows = (ch.get("options") or [{}])[0].get("calls" if kind == "call" else "puts", [])
    for o in rows:
        if o.get("contractSymbol") == c:
            return {"bid": o.get("bid") or 0, "ask": o.get("ask") or 0, "last": o.get("lastPrice") or 0,
                    "iv": o.get("impliedVolatility"), "spot": ch.get("quote", {}).get("regularMarketPrice")}
    return None


def ev(b, txt):
    b["eventos"].append({"t": now_ny().isoformat(timespec="minutes"), "txt": txt})
    print(txt)


def new_pos(b, **kw):
    kw["id"] = b["siguiente_id"]; b["siguiente_id"] += 1
    kw.setdefault("abierta", now_ny().isoformat(timespec="minutes"))
    kw.setdefault("breakeven", False); kw.setdefault("sesiones", 0); kw.setdefault("ultima_sesion", None)
    b["abiertas"].append(kw)
    return kw


def open_from_peter(b, ticker, real=False, prima=None, contratos=None, force=False, archivo="peter.json"):
    pj = load(archivo, {}) or {}
    row = next((r for r in pj.get("analisis", []) if r.get("ticker") == ticker), None)
    if not row or not row.get("senal"):
        raise SystemExit(f"{ticker}: Peter no tiene señal hoy")
    s = row["senal"]; o = s.get("opcion", {})
    if o.get("contratos_sugeridos", 0) == 0 and s.get("opcion_economica", {}).get("contratos_sugeridos", 0) > 0:
        o = s["opcion_economica"]
    if "contrato" not in o:
        raise SystemExit(f"{ticker}: sin contrato válido ({o.get('error')})")
    fd = delta_fuera_de_rango(o)
    if fd and not real:  # veto automático de delta (19 dic); una operación real de Carlos se registra igual
        raise SystemExit(f"{ticker}: no se abre {o['contrato']}: {fd} (VETADA)")
    cuenta_ = "REAL" if real else "PAPEL"
    fecha_sig = s.get("fecha") or row.get("vela_analizada") or ""
    sid = f"{ticker}|{s['setup']}|{fecha_sig}"
    if any(p["tipo_cuenta"] == cuenta_ and (p["contrato"] == o["contrato"] or (p["ticker"] == ticker and p["tipo"] == s["tipo"]))
           for p in b["abiertas"]):
        return None  # ya hay una posición abierta en ese ticker y esa dirección
    # una señal abre como máximo una posición de papel, aunque la anterior ya se haya cerrado
    # (las posiciones viejas sin senal_id se reconocen por ticker + setup + fecha de la fuente)
    if not force and any(p["tipo_cuenta"] == cuenta_ and (p.get("senal_id") == sid or (
            not p.get("senal_id") and p["ticker"] == ticker and p.get("setup") == s["setup"]
            and fecha_sig and str(p.get("fuente", "")).endswith(fecha_sig)))
            for p in b["abiertas"] + b["cerradas"]):
        return None
    q = quote_contract(o["contrato"]) or {}
    if not prima:
        b_, a_ = q.get("bid") or 0, q.get("ask") or 0
        if b_ <= 0 or a_ <= 0 or (a_ - b_) / ((a_ + b_) / 2) > 0.25:
            raise SystemExit(f"{ticker}: sin cotización válida para {o['contrato']} (bid {b_}, ask {a_}); "
                             "no se abre en papel hasta que haya comprador y vendedor con spread ≤ 25 %")
    px = prima or q.get("ask") or o["ask"]
    n = contratos or max(1, o.get("contratos_sugeridos") or 1)
    cuenta = "REAL" if real else "PAPEL"
    cfg = load("config.json", {}) or {}
    cap = cfg.get("capital", 10000)
    expo = sum(p["prima_entrada"] * 100 * p["contratos"] for p in b["abiertas"] if p["tipo_cuenta"] == cuenta)
    if not real and expo + px * 100 * n > P["exposicion_max"] * cap:
        raise SystemExit(f"{ticker}: no se abre: la exposición {cuenta} pasaría de ${expo:.0f} a ${expo + px*100*n:.0f}, "
                         f"sobre el máximo de {P['exposicion_max']*100:.0f} % del capital (${P['exposicion_max']*cap:.0f})")
    return new_pos(b, tipo_cuenta="REAL" if real else "PAPEL", ticker=ticker, contrato=o["contrato"], setup=s["setup"],
                   estado_setup=s.get("estado_setup"), tipo=s["tipo"], entrada_sub=s["entrada"], stop_sub=s["stop"],
                   stop_inicial=s["stop"], objetivo_sub=s["objetivo"], prima_entrada=px, contratos=n,
                   earnings=o.get("earnings"), senal_id=sid,
                   fuente=("Radar " if archivo == "peter_radar.json" else "ORB " if archivo == "orb.json"
                           else "TEND " if archivo == "tendencia.json" else "Peter ") + fecha_sig)


def close(b, p, prima, motivo):
    b["abiertas"].remove(p)
    p.update({"cerrada": now_ny().isoformat(timespec="minutes"), "prima_salida": prima, "motivo": motivo,
              "ret_pct": round((prima / p["prima_entrada"] - 1) * 100, 1),
              "pnl": round((prima - p["prima_entrada"]) * 100 * p["contratos"] - 2 * COMM * p["contratos"], 2)})
    b["cerradas"].append(p)
    ev(b, f"CIERRE {p['tipo_cuenta']} #{p['id']} {p['contrato']} @ {prima} ({p['ret_pct']:+}%) — {motivo}")


def _velas5(ticker):
    """Velas de 5 min del último mes (hora de Nueva York) para medir stops y objetivos desde la entrada."""
    sym = ticker.replace(".", "-")
    d = get_json(f"https://query2.finance.yahoo.com/v8/finance/chart/{sym}?range=1mo&interval=5m")["chart"]["result"][0]
    q = d["indicators"]["quote"][0]; out = []
    for i, ts in enumerate(d.get("timestamp") or []):
        if q["high"][i] is None or q["low"][i] is None:
            continue
        out.append((datetime.fromtimestamp(ts, timezone.utc), q["high"][i], q["low"][i]))
    return out


def _extremos(velas, desde_iso):
    """Máximo y mínimo de las velas que EMPIEZAN después del momento indicado (sin contar el rango previo a la entrada)."""
    try:
        desde = datetime.fromisoformat(desde_iso)
    except Exception:
        return None, None
    sel = [(h, l) for t, h, l in velas if t >= desde]
    if not sel:
        return None, None
    return max(h for h, _ in sel), min(l for _, l in sel)


def review(b):
    n = now_ny(); today = n.strftime("%Y-%m-%d"); alerts = []
    for p in list(b["abiertas"]):
        try:
            q = quote_contract(p["contrato"])
            bars, meta = daily_bars(p["ticker"].replace(".", "-"), "1mo")
        except Exception as e:
            alerts.append(f"#{p['id']} {p['contrato']}: sin datos ({e})"); continue
        if not q:
            alerts.append(f"#{p['id']} {p['contrato']}: contrato no encontrado en la cadena"); continue
        spot = meta.get("regularMarketPrice") or bars[-1]["c"]
        # stop: desde la entrada (o desde que se movió a breakeven); objetivo: desde la entrada.
        # Antes se usaba el máximo/mínimo de todo el día, que incluye el rango previo a la entrada.
        try:
            velas = _velas5(p["ticker"])
            hi, lo = _extremos(velas, p.get("stop_desde") or p.get("abierta"))
            hi_o, lo_o = _extremos(velas, p.get("abierta"))
        except Exception:
            hi = lo = hi_o = lo_o = None
        if hi is None:
            hi = lo = spot
        if hi_o is None:
            hi_o = lo_o = spot
        bid = q["bid"] or q["last"]
        r = bid / p["prima_entrada"] - 1 if p["prima_entrada"] else 0
        if p["ultima_sesion"] != bars[-1]["t"]:
            p["sesiones"] += 1; p["ultima_sesion"] = bars[-1]["t"]
        _, exp, kind, K = parse_contract(p["contrato"])
        dte = (exp.date() - n.date()).days
        motivo = None
        call = p["tipo"] == "call"
        tend = str(p.get("setup", "")).startswith("TENDENCIA")
        if tend:
            # setup de tendencia (18 dic): stop dinámico = mínimo (CALL) / máximo (PUT) de los 2 últimos días cerrados,
            # solo a favor; sin objetivo fijo; salida a las 15 sesiones
            cerr = [x for x in bars if x["t"] < today][-2:]
            if len(cerr) == 2:
                nuevo = min(x["l"] for x in cerr) if call else max(x["h"] for x in cerr)
                mejor = nuevo > p["stop_sub"] if call else nuevo < p["stop_sub"]
                if mejor:
                    p["stop_sub"] = round(nuevo, 2); p["stop_desde"] = n.isoformat(timespec="minutes")
                    alerts.append(f"#{p['id']} {p['contrato']}: stop dinámico movido a {p['stop_sub']}")
                    hi, lo = spot, spot  # el nuevo stop rige desde ahora
            hi_o = lo_o = None  # sin objetivo fijo
        if (call and lo <= p["stop_sub"]) or (not call and hi >= p["stop_sub"]):
            motivo = "breakeven" if p["breakeven"] else "stop subyacente"
        elif not tend and ((call and hi_o >= p["objetivo_sub"]) or (not call and lo_o <= p["objetivo_sub"])):
            motivo = "objetivo"
        elif r <= P["opt_stop"]:
            motivo = "stop prima −50 %"
        elif p.get("earnings") and p["earnings"] <= (n.date() + timedelta(days=1)).isoformat() and p["earnings"] >= today:
            motivo = "salida antes de earnings"
        elif p["sesiones"] > (15 if tend else P["max_days"]) or dte <= P["min_dte_exit"]:
            motivo = "tiempo"
        if r >= P["be_trigger"] and not p["breakeven"] and not tend:
            p["breakeven"] = True; p["stop_sub"] = p["entrada_sub"]; p["stop_desde"] = n.isoformat(timespec="minutes")
            alerts.append(f"#{p['id']} {p['contrato']} +{r*100:.0f}%: stop movido a breakeven ({p['entrada_sub']})")
        p["ultimo"] = {"t": n.isoformat(timespec="minutes"), "spot": spot, "bid": bid, "ret_pct": round(r * 100, 1), "dte": dte}
        if motivo:
            if p["tipo_cuenta"] == "PAPEL":
                close(b, p, bid, motivo)
            else:
                alerts.append(f"⚠️ REAL #{p['id']} {p['contrato']}: regla de salida '{motivo}' activada "
                              f"(subyacente {spot}, bid {bid}, {r*100:+.0f}%). Decisión del usuario.")
    # señales pendientes de Peter que se activaron → posición de papel
    for archivo in ("peter.json", "peter_radar.json"):  # (tendencia.json lo abre mesa.sh cuando se activa)
      pj = load(archivo, {}) or {}
      if archivo != "peter.json" and pj.get("fecha", "")[:10] != today:
          continue  # el radar solo vale el día en que se hizo
      for row in pj.get("analisis", []):
          s = row.get("senal")
          if not s or row.get("vela_analizada") is None:
              continue
          try:
              bars, meta = daily_bars(row["ticker"].replace(".", "-"), "5d")
          except Exception:
              continue
          if bars[-1]["t"] <= row["vela_analizada"]:
              continue  # aún no hay sesión posterior a la señal
          last = bars[-1]
          hit = last["h"] >= s["entrada"] if s["tipo"] == "call" else last["l"] <= s["entrada"]
          if hit and (n.hour, n.minute) < (16, 0):
              try:
                  p = open_from_peter(b, row["ticker"], archivo=archivo)
                  if p:
                      ev(b, f"APERTURA PAPEL #{p['id']} {p['contrato']} @ {p['prima_entrada']} x{p['contratos']} "
                            f"({p['setup']}, {p['estado_setup']})")
              except SystemExit as e:
                  alerts.append(str(e))
    return alerts


def perf(b):
    out = {}
    for cuenta in ("PAPEL", "REAL"):
        tr = [dict(t, ret_pct=t["ret_pct"], R_subyacente=0, salida_fecha=t["cerrada"]) for t in b["cerradas"] if t["tipo_cuenta"] == cuenta]
        s = stats(tr)
        if s.get("operaciones"):
            s.pop("R_subyacente_prom", None)
            s["pnl_total_usd"] = round(sum(t["pnl"] for t in b["cerradas"] if t["tipo_cuenta"] == cuenta), 2)
            s["diagnostico"] = [d for d in diagnose(dict(s, R_subyacente_prom=1)) if "subyacente" not in d]
        out[cuenta] = s
    out["abiertas"] = [{k: p.get(k) for k in ("id", "tipo_cuenta", "contrato", "prima_entrada", "contratos", "ultimo")} for p in b["abiertas"]]
    return out


def main():
    ap = argparse.ArgumentParser()
    sp = ap.add_subparsers(dest="cmd", required=True)
    sp.add_parser("revisar"); sp.add_parser("rendimiento")
    o = sp.add_parser("abrir"); o.add_argument("--ticker", required=True); o.add_argument("--real", action="store_true")
    o.add_argument("--prima", type=float); o.add_argument("--contratos", type=int)
    o.add_argument("--archivo", default="peter.json")
    r = sp.add_parser("registrar"); r.add_argument("--contrato", required=True); r.add_argument("--prima", type=float, required=True)
    r.add_argument("--contratos", type=int, required=True); r.add_argument("--stop", type=float, required=True)
    r.add_argument("--objetivo", type=float, required=True); r.add_argument("--entrada", type=float)
    r.add_argument("--real", action="store_true"); r.add_argument("--setup", default="MANUAL")
    c = sp.add_parser("cerrar"); c.add_argument("--id", type=int, required=True); c.add_argument("--prima", type=float, required=True)
    c.add_argument("--motivo", default="manual")
    a = ap.parse_args(); b = book()
    if a.cmd == "revisar":
        al = review(b); save("libro.json", b)
        print(json.dumps({"alertas": al, "abiertas": len(b["abiertas"])}, ensure_ascii=False, indent=1))
    elif a.cmd == "abrir":
        p = open_from_peter(b, a.ticker, a.real, a.prima, a.contratos, archivo=a.archivo); save("libro.json", b)
        print(json.dumps(p, ensure_ascii=False, indent=1))
    elif a.cmd == "registrar":
        root, exp, kind, K = parse_contract(a.contrato)
        p = new_pos(b, tipo_cuenta="REAL" if a.real else "PAPEL", ticker=root, contrato=a.contrato, setup=a.setup,
                    estado_setup=estado_setup(a.setup), tipo=kind, entrada_sub=a.entrada or a.stop, stop_sub=a.stop,
                    stop_inicial=a.stop, objetivo_sub=a.objetivo, prima_entrada=a.prima, contratos=a.contratos,
                    earnings=next_earnings(root), fuente="registro manual")
        save("libro.json", b); print(json.dumps(p, ensure_ascii=False, indent=1))
    elif a.cmd == "cerrar":
        p = next((x for x in b["abiertas"] if x["id"] == a.id), None)
        if not p: raise SystemExit("id no encontrado")
        close(b, p, a.prima, a.motivo); save("libro.json", b)
    elif a.cmd == "rendimiento":
        r = perf(b); save("rendimiento.json", r); print(json.dumps(r, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
