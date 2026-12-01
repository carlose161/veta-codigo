"""CONSULTA — análisis a pedido de cualquier ticker (pestaña "Analizar ticker" del tablero).

Peter  : tendencia y niveles diarios, señal diaria (strategy.py), regla de las 10:00 (orb.py) con evidencia de
         59 sesiones, y el plan de CALL o PUT (entrada, stop, objetivo, contrato con pick_option).
Warren : contexto fundamental (SEC vía warren.lista + Yahoo: márgenes, deuda, analistas, resultados).
Larry  : controles de riesgo de la firma y veredicto (APROBADA / SOLO PAPEL / VETADA / SIN ENTRADA HOY).
Reunión: objeción de Larry → respuesta de Peter o Warren → decisión (gana la opción más conservadora).

Todo con reglas fijas, sin IA ni búsqueda de noticias: lo que no se puede medir se dice que falta.
Uso: python consulta.py TSLA   → imprime el reporte y lo guarda en state/consultas/
"""
import io, contextlib, os, sys
from common import STATE, daily_bars, indicators, next_earnings, quote_summary, load, now_ny
from strategy import P, signal, trend, watch_note, estado_setup

CONSULTAS = os.path.join(STATE, "consultas")


# ---------------------------------------------------------------- utilidades
def _r(v, n=2):
    return round(v, n) if isinstance(v, (int, float)) else None


def _raw(d, k):
    v = (d or {}).get(k)
    return v.get("raw") if isinstance(v, dict) else v


def _usd(v):
    return f"US$ {v:,.2f}" if isinstance(v, (int, float)) else "—"


def _pct(v, n=1):
    return f"{v:+.{n}f} %" if isinstance(v, (int, float)) else "—"


def _completed_index(bars):
    n = now_ny()
    if bars and bars[-1]["t"] == n.strftime("%Y-%m-%d") and (n.hour, n.minute) < (16, 5):
        return len(bars) - 2
    return len(bars) - 1


def _plan_condicional(tipo, bars, ind, i):
    """Plan si el precio rompe el máximo (CALL) o el mínimo (PUT) de 20 días, con las mismas reglas de stop de strategy.py."""
    a = ind["atr"][i]
    if a is None or i < 20:
        return None
    if tipo == "call":
        entry = max(b["h"] for b in bars[i - 19:i + 1]) + 0.05 * a
        raw = min(b["l"] for b in bars[i - 4:i + 1]) - 0.2 * a
        dist = min(max(entry - raw, P["stop_min_atr"] * a), P["stop_max_atr"] * a)
        stop, obj = entry - dist, entry + P["target_r"] * dist
        disparador = f"cierre diario sobre {entry:.2f} (máximo de 20 días) con volumen"
    else:
        entry = min(b["l"] for b in bars[i - 19:i + 1]) - 0.05 * a
        raw = max(b["h"] for b in bars[i - 4:i + 1]) + 0.2 * a
        dist = min(max(raw - entry, P["stop_min_atr"] * a), P["stop_max_atr"] * a)
        stop, obj = entry + dist, entry - P["target_r"] * dist
        disparador = f"cierre diario bajo {entry:.2f} (mínimo de 20 días) con volumen"
    return {"setup": f"{tipo.upper()}-CONDICIONAL", "tipo": tipo, "entrada": round(entry, 2), "stop": round(stop, 2),
            "objetivo": round(obj, 2), "riesgo_accion": round(dist, 2), "atr": round(a, 2), "disparador": disparador,
            "estado": "CONDICIONAL (no se ha activado)"}


# ---------------------------------------------------------------- Peter
def peter(sym):
    bars, meta = daily_bars(sym, "2y")
    ind = indicators(bars)
    i = _completed_index(bars)
    spot = meta.get("regularMarketPrice") or bars[-1]["c"]
    t = trend(ind, i)
    row = {"precio": _r(spot), "vela": bars[i]["t"], "tendencia": t, "dias_historial": len(bars),
           "sma20": _r(ind["sma20"][i]), "sma50": _r(ind["sma50"][i]), "sma200": _r(ind["sma200"][i]),
           "rsi": _r(ind["rsi"][i], 1), "adx": _r(ind["adx"][i], 1), "atr": _r(ind["atr"][i]),
           "hv20_pct": _r((ind["hv20"][i] or 0) * 100, 1) if ind["hv20"][i] else None,
           "macd_alcista": (ind["macd"][i] or 0) > (ind["macd_sig"][i] or 0) if ind["macd"][i] is not None else None,
           "max_20d": _r(max(b["h"] for b in bars[max(0, i - 19):i + 1])), "min_20d": _r(min(b["l"] for b in bars[max(0, i - 19):i + 1])),
           "max_52s": _r(max(b["h"] for b in bars[-252:])), "min_52s": _r(min(b["l"] for b in bars[-252:]))}
    sig = signal(bars, ind, i)
    if sig:
        if sig["tipo"] == "call":
            sig["estado"] = ("INVALIDADA (ya en stop)" if spot <= sig["stop"] else
                             "ACTIVADA (precio sobre el disparador)" if spot >= sig["entrada"] else "PENDIENTE (esperar que rompa el disparador)")
        else:
            sig["estado"] = ("INVALIDADA (ya en stop)" if spot >= sig["stop"] else
                             "ACTIVADA (precio bajo el disparador)" if spot <= sig["entrada"] else "PENDIENTE (esperar que rompa el disparador)")
        sig["estado_setup"] = estado_setup(sig["setup"])
        sig["disparador"] = f"{'sobre' if sig['tipo'] == 'call' else 'bajo'} {sig['entrada']} en la sesión siguiente a la señal"
    row["senal"] = sig
    try:
        row["que_esperar"] = watch_note(bars, ind, i) if not sig else None
    except Exception:
        row["que_esperar"] = "Historial insuficiente para medir la tendencia."
    row["planes"] = {k: _plan_condicional(k, bars, ind, i) for k in ("call", "put")}
    return row


def peter_orb(sym):
    import orb
    with contextlib.redirect_stdout(io.StringIO()):
        return orb.analyze(sym)


def elegir_lado(pd_, ob):
    """Qué lado prefiere Peter y con qué plan. Prioridad: señal diaria viva → ruptura de las 10:00 → plan condicional."""
    s = pd_.get("senal")
    if s and not s["estado"].startswith("INVALIDADA"):
        return s["tipo"], s, f"señal diaria {s['setup']}"
    so = (ob or {}).get("senal")
    if so and so["estado"].startswith("ACTIVADA"):
        return so["tipo"], so, "ruptura del rango de apertura (regla de las 10:00)"
    t = pd_["tendencia"]
    if t == "ALCISTA":
        lado, por = "call", "tendencia diaria alcista"
    elif t == "BAJISTA":
        lado, por = "put", "tendencia diaria bajista"
    else:
        # sin tendencia: el lado cuyo disparador está más cerca del precio (el más probable de activarse);
        # la evidencia de la regla de las 10:00 se menciona como contexto
        pc, pp, px, a = pd_["planes"].get("call"), pd_["planes"].get("put"), pd_["precio"], pd_.get("atr") or 1
        if pc and pp:
            dc, dp = abs(pc["entrada"] - px) / a, abs(px - pp["entrada"]) / a
            lado = "call" if dc <= dp else "put"
            por = (f"sin tendencia; el disparador {lado.upper()} está más cerca del precio "
                   f"({min(dc, dp):.1f} ATR vs. {max(dc, dp):.1f} ATR del otro lado)")
        else:
            lado = "call" if (pd_.get("sma50") and px >= pd_["sma50"]) else "put"
            por = f"sin tendencia; el precio está {'sobre' if lado == 'call' else 'bajo'} la SMA50"
        ev = ((ob or {}).get("evidencia") or {}).get(lado) or {}
        if ev.get("n"):
            por += f"; la regla de las 10:00 del lado {lado.upper()}: n {ev['n']}, R promedio {ev['R_prom']}"
    return lado, pd_["planes"].get(lado), por


def plan_cercano(plan, precio, atr):
    """Un plan activo, o uno condicional a ≤ 1 ATR del precio: solo entonces el contrato de hoy es representativo."""
    if not plan:
        return False
    if not str(plan.get("estado", "")).startswith("CONDICIONAL"):
        return True
    return bool(atr) and abs(plan["entrada"] - precio) <= atr


def opcion(sym, plan, spot, earn, capital):
    from peter import pick_option
    if not plan:
        return None
    o = pick_option(sym, plan, spot, earn, capital)
    if o.get("contratos_sugeridos") == 0:
        alt = pick_option(sym, plan, spot, earn, capital, target_delta=0.40)
        if alt.get("contratos_sugeridos"):
            alt["nota"] = "Con delta 0.60 la prima no cabe en el tope por operación; alternativa delta ~0.40 (más sensible a theta)."
            alt["es_alternativa"] = True
            return alt
    return o


# ---------------------------------------------------------------- Warren
def warren(sym):
    import warren as w
    try:
        base = (w.lista([sym], guardar=None, imprimir=False) or [{}])[0]
    except Exception as e:  # noqa
        base = {"ticker": sym, "error": f"{type(e).__name__}: {e}"}
    q = quote_summary(sym, "assetProfile,summaryDetail,financialData,defaultKeyStatistics,price,fundProfile")
    fd, sd, ks, ap = q.get("financialData", {}), q.get("summaryDetail", {}), q.get("defaultKeyStatistics", {}), q.get("assetProfile", {})
    base.update({
        "empresa": base.get("empresa") or (q.get("price") or {}).get("longName"),
        "tipo": base.get("tipo") or (q.get("price") or {}).get("quoteType"),
        "sector": ap.get("sectorDisp") or ap.get("sector"), "industria": ap.get("industryDisp") or ap.get("industry"),
        "categoria_fondo": (q.get("fundProfile") or {}).get("categoryName"),
        "market_cap": _raw(sd, "marketCap"), "pe_yahoo": _raw(sd, "trailingPE"), "pe_futuro": _raw(sd, "forwardPE"),
        "crec_ingresos": _raw(fd, "revenueGrowth"), "crec_ganancias": _raw(fd, "earningsGrowth"),
        "margen_neto": _raw(fd, "profitMargins"), "margen_operativo": _raw(fd, "operatingMargins"),
        "deuda_patrimonio": _raw(fd, "debtToEquity"), "flujo_caja_libre": _raw(fd, "freeCashflow"),
        "recomendacion": fd.get("recommendationKey"), "analistas": _raw(fd, "numberOfAnalystOpinions"),
        "precio_objetivo": _raw(fd, "targetMeanPrice"), "beta": _raw(sd, "beta"),
        "short_float": _raw(ks, "shortPercentOfFloat"),
    })
    if not base.get("earnings") and base.get("tipo") in ("EQUITY", None):
        base["earnings"] = next_earnings(sym)
    return base


def opinion_warren(f, lado, hoy, precio):
    """Devuelve (lineas, postura) con postura ∈ {favorable, neutral, desfavorable, no aplica}."""
    L, score = [], 0
    if f.get("error") and not f.get("empresa"):
        return [f"No pude leer los fundamentales: {f['error'][:90]}."], "sin datos"
    nombre = f.get("empresa") or ""
    if f.get("tipo") == "ETF":
        L.append(f"{nombre} es un ETF{' (' + f['categoria_fondo'] + ')' if f.get('categoria_fondo') else ''}: no tiene P/E ni ROCE. "
                 "Lo mueve su índice o activo subyacente, así que mi análisis es el del mercado que sigue, no el de una empresa.")
        postura = "no aplica"
    else:
        if f.get("sector"):
            L.append(f"{nombre}: {f['sector']} / {f.get('industria') or '—'}"
                     + (f", valor de mercado US$ {f['market_cap'] / 1e9:,.0f} mil millones." if f.get("market_cap") else "."))
        pe = f.get("pe") if f.get("pe") is not None else f.get("pe_yahoo")
        if pe is None or (isinstance(pe, (int, float)) and pe <= 0):
            L.append("P/E no medible: las ganancias de 12 meses son negativas o no hay datos. No es barata ni cara: no gana dinero."); score -= 1
        elif pe < 18:
            L.append(f"P/E {pe:.1f}: pasa el filtro de la firma (< 18). Ojo si las ganancias están en un pico de ciclo."); score += 1
        elif pe <= 40:
            L.append(f"P/E {pe:.1f}: precio normal a exigente; no pasa el filtro de < 18.")
        else:
            L.append(f"P/E {pe:.1f}: muy caro. El mercado ya paga mucho crecimiento futuro; una decepción se castiga fuerte."); score -= 1
        if f.get("pe_futuro") and pe and pe > 0:
            L.append(f"P/E futuro {f['pe_futuro']:.1f} " + ("(< actual: se esperan más ganancias)." if f["pe_futuro"] < pe else "(> actual: se esperan menos ganancias)."))
        if f.get("roce_pct") is not None:
            r = f["roce_pct"]
            L.append(f"ROCE {r} %: " + ("negocio de calidad (> 15 %)." if r > 15 else "rentabilidad del capital baja (< 15 %)."))
            score += 1 if r > 15 else 0
        g = f.get("crec_eps_ytd_pct") if f.get("crec_eps_ytd_pct") is not None else (f["crec_ganancias"] * 100 if f.get("crec_ganancias") is not None else None)
        if g is not None:
            if g < 0:
                L.append(f"Ganancias cayendo ({g:+.0f} % interanual): P/E bajo puede ser trampa; P/E alto es aún más difícil de sostener."); score -= 1
            elif g > 200:
                L.append(f"Ganancias {g:+.0f} %: base de comparación anormal; no se puede extrapolar.")
            else:
                L.append(f"Ganancias creciendo {g:+.0f} % interanual."); score += 1
        if f.get("crec_ingresos") is not None:
            L.append(f"Ingresos {f['crec_ingresos'] * 100:+.1f} % interanual; margen neto {(f.get('margen_neto') or 0) * 100:.1f} %.")
            if (f.get("margen_neto") or 0) < 0: score -= 1
        if f.get("deuda_patrimonio") is not None and f["deuda_patrimonio"] > 150:
            L.append(f"Deuda/patrimonio {f['deuda_patrimonio']:.0f} %: apalancada."); score -= 1
        if f.get("precio_objetivo") and precio:
            up = (f["precio_objetivo"] / precio - 1) * 100
            L.append(f"{f.get('analistas') or '?'} analistas: recomendación «{f.get('recomendacion') or '—'}», objetivo promedio "
                     f"{f['precio_objetivo']:.2f} ({up:+.0f} % vs. hoy). Es consenso, no evidencia.")
            score += 1 if up > 10 else (-1 if up < -5 else 0)
        if f.get("datos_hasta"):
            L.append(f"Datos de la SEC hasta {f['datos_hasta']}.")
        postura = "favorable" if score >= 2 else ("desfavorable" if score <= -1 else "neutral")
    if f.get("max_52s") and precio:
        L.append(f"Precio {precio} está {(precio / f['max_52s'] - 1) * 100:+.0f} % del máximo de 52 semanas ({f['max_52s']}).")
    if f.get("short_float"):
        L.append(f"{f['short_float'] * 100:.1f} % de las acciones en corto.")
    e = f.get("earnings")
    if e:
        dias = (__import__("datetime").date.fromisoformat(e) - hoy).days
        if 0 <= dias <= 45:
            L.append(f"**Resultados el {e} (en {dias} días):** caen dentro de cualquier opción de 14–45 días. La firma sale antes; no apuesta al evento.")
        elif dias > 45:
            L.append(f"Próximos resultados el {e}, fuera del plazo de la operación.")
    return L, postura


# ---------------------------------------------------------------- Larry
def larry(sym, pd_, ob, lado, plan, fuente, op, fw, postura, universo):
    veto, papel, obs = [], [], []
    activa = plan is not None and not str(plan.get("estado", "")).startswith("CONDICIONAL")
    if plan is None:
        veto.append("no hay historial suficiente para calcular entrada, stop y objetivo")
    if sym not in universo:
        papel.append(f"{sym} está fuera del universo de la firma ({', '.join(universo)}): como máximo SOLO PAPEL")
    if plan and activa:
        if plan.get("estado_setup") and plan["estado_setup"] != "APTO":
            ev = plan.get("evidencia_lado")
            papel.append(f"el setup {plan['setup']} no tiene evidencia positiva suficiente"
                         + (f" (59 sesiones: n={ev['n']}, R promedio {ev['R_prom']})" if ev else ""))
        if str(plan.get("estado", "")).startswith(("INVALIDADA", "CUMPLIDA")):
            veto.append(f"la señal ya no es operable: {plan['estado']}")
        a = plan.get("atr") or pd_.get("atr")
        if a and str(plan.get("estado", "")).startswith("ACTIVADA"):
            ext = abs(pd_["precio"] - plan["entrada"]) / a
            if ext > 0.5:
                papel.append(f"el precio ya corrió {ext:.1f} ATR desde la entrada: perseguirlo empeora el riesgo/beneficio")
    if op:
        if "contrato" not in op:
            veto.append(f"no hay contrato operable: {op.get('error')}")
        else:
            if op.get("contratos_sugeridos", 0) == 0:
                veto.append(f"la prima (US$ {op['prima_por_contrato']:,.0f} por contrato) excede el tope por operación")
            if op.get("earnings_dentro_del_plan"):
                veto.append(f"resultados el {op['earnings']} dentro del plazo esperado: sería una apuesta binaria")
            elif op.get("earnings_en_vida_opcion"):
                obs.append(f"resultados el {op['earnings']} antes del vencimiento: salir obligatoriamente la sesión anterior")
            if (op.get("spread_pct") or 0) > 10:
                papel.append(f"spread {op['spread_pct']} %: entrar y salir cuesta caro")
            hv = pd_.get("hv20_pct")
            if hv and op.get("iv_pct") and op["iv_pct"] / hv > 1.5:
                papel.append(f"IV {op['iv_pct']} % vs. volatilidad histórica {hv} %: la opción está cara")
            if (op.get("escenario_objetivo_pct") or 0) < 20:
                papel.append(f"aun llegando al objetivo, la opción gana {op.get('escenario_objetivo_pct')} % (< 20 %, la meta de la firma)")
            if op.get("precio_estimado"):
                obs.append("prima estimada con el último negocio (mercado cerrado): confirmar bid/ask antes de operar")
    if pd_.get("adx") is not None and pd_["adx"] < P["adx_min"] and pd_["tendencia"] in ("ALCISTA", "BAJISTA"):
        obs.append(f"ADX {pd_['adx']}: la tendencia {pd_['tendencia'].lower()} es débil")
    if pd_.get("macd_alcista") is not None and (lado == "call") != pd_["macd_alcista"]:
        obs.append("el MACD no confirma la dirección")
    ev = ((ob or {}).get("evidencia") or {}).get(lado) or {}
    if ev.get("n") is not None and ev["n"] < 12:
        obs.append(f"la regla de las 10:00 del lado {lado.upper()} solo tiene {ev['n']} casos en 59 sesiones: muestra corta")
    if (lado == "put" and postura == "favorable") or (lado == "call" and postura == "desfavorable"):
        obs.append(f"conflicto: Peter prefiere {lado.upper()} y Warren ve los fundamentales {postura}s")
    if pd_.get("dias_historial", 999) < 210:
        obs.append(f"solo {pd_['dias_historial']} días de historial: sin SMA200 ni señal diaria confiable")
    si_activa = "VETADA" if veto else ("SOLO PAPEL" if papel else "APROBADA")
    if op is None and plan is not None and si_activa != "VETADA":
        si_activa += " (falta revisar el contrato: prima, IV y resultados)"
    v = si_activa if activa else "SIN ENTRADA HOY"
    return {"veredicto": v, "si_se_activa": si_activa, "vetos": veto, "solo_papel_por": papel, "observaciones": obs, "activa": activa}


# ---------------------------------------------------------------- reporte
def analizar(sym):
    sym = sym.strip().upper().replace(".", "-")
    cfg = load("config.json", {}) or {}
    capital = float(cfg.get("capital") or 10000)
    universo = cfg.get("universo") or []
    hoy = now_ny().date()
    out = {"ticker": sym, "fecha": now_ny().strftime("%Y-%m-%d %H:%M"), "capital": capital, "errores": []}
    try:
        pd_ = peter(sym)
    except Exception as e:  # noqa
        out["error"] = f"No pude descargar las velas de {sym} ({type(e).__name__}: {e}). ¿El ticker existe y cotiza en EE. UU.?"
        return out
    try:
        ob = peter_orb(sym)
    except Exception as e:  # noqa
        ob = None; out["errores"].append(f"regla de las 10:00: {type(e).__name__}: {e}")
    lado, plan, fuente = elegir_lado(pd_, ob)
    earn = None
    try:
        fw = warren(sym)
        earn = fw.get("earnings")
    except Exception as e:  # noqa
        fw = {"error": f"{type(e).__name__}: {e}"}; out["errores"].append(f"Warren: {fw['error']}")
    op = None
    if plan_cercano(plan, pd_["precio"], pd_.get("atr")):
        try:
            op = opcion(sym, plan, pd_["precio"], earn, capital)
        except Exception as e:  # noqa
            op = {"error": f"{type(e).__name__}: {e}"}
    lw, postura = opinion_warren(fw, lado, hoy, pd_["precio"])
    ly = larry(sym, pd_, ob, lado, plan, fuente, op, fw, postura, universo)
    out.update({"peter": pd_, "orb": ob, "lado": lado, "plan": plan, "fuente": fuente, "opcion": op,
                "warren": fw, "warren_opinion": lw, "postura": postura, "larry": ly})
    out["markdown"] = reporte(out)
    return out


def capital_tope(_op=None):
    return float((load("config.json", {}) or {}).get("capital") or 10000) * P["prem_pct"]


def _tabla_plan(plan, op):
    filas = [("Disparador", plan.get("disparador") or f"entrada {plan['entrada']}"),
             ("Entrada (subyacente)", plan["entrada"]), ("Stop (subyacente)", plan["stop"]), ("Objetivo (subyacente, 2R)", plan["objetivo"])]
    if op and "contrato" in op:
        filas += [("Contrato", f"{op['contrato']} ({op['tipo']} {op['strike']:g}, vence {op['vencimiento']}, {op['dte']} días)"),
                  ("Prima (ask) · delta · IV", f"US$ {op['ask']:.2f} · Δ {op['delta']} · IV {op['iv_pct']} %"),
                  ("Spread · open interest", f"{op['spread_pct']} % · {op.get('open_interest')}"),
                  ("Cantidad sugerida", f"{op['contratos_sugeridos']} contrato(s), costo {_usd(op['costo_total'])}, pérdida máx. ≈ {_usd(abs(op['perdida_max_estimada']))}"
                   if op["contratos_sugeridos"] else
                   f"ninguno: un contrato cuesta {_usd(op['prima_por_contrato'])}, más que el tope por operación ({_usd(capital_tope(op))})"),
                  ("Escenarios de la opción", f"objetivo {_pct(op['escenario_objetivo_pct'])} · stop {_pct(op['escenario_stop_pct'])}"),
                  ("Gestión de la prima", f"stop US$ {op['stop_prima']} (−50 %) · breakeven al llegar a US$ {op['breakeven_trigger_prima']} (+40 %)")]
        if op.get("nota"):
            filas.append(("Nota", op["nota"]))
    elif op:
        filas.append(("Contrato", f"sin contrato operable: {op.get('error')}"))
    else:
        filas.append(("Contrato", f"se elige al activarse (delta ≈ {P['delta']}, {P['dte_min']}–{P['dte_max']} días): "
                                  "con el disparador lejos del precio, el contrato de hoy no sería representativo"))
    return "| Plan | Detalle |\n| --- | --- |\n" + "\n".join(f"| {a} | {b} |" for a, b in filas)


def reporte(d):
    pd_, ob, ly, plan, op, lado = d["peter"], d["orb"] or {}, d["larry"], d["plan"], d["opcion"], d["lado"]
    LADO = lado.upper()
    v = ly["veredicto"]
    M = [f"# {d['ticker']} · análisis a pedido", f"*{d['fecha']} (Nueva York) · capital de referencia {_usd(d['capital'])}*", ""]

    # --- en resumen
    if v == "SIN ENTRADA HOY":
        res = (f"**En resumen:** hoy no hay entrada en {d['ticker']}. Peter prefiere el lado **{LADO}** ({d['fuente']}) "
               f"y lo activaría con {plan['disparador'] if plan else 'una señal que hoy no existe'}.")
    else:
        res = f"**En resumen:** {LADO} por {d['fuente']}. Veredicto de Larry: **{v}**."
    M += [res, ""]

    # --- Peter
    M += ["## Peter · técnico", ""]
    M += [f"- Precio {pd_['precio']} · tendencia diaria **{pd_['tendencia'].lower()}** · ADX {pd_['adx']} · RSI {pd_['rsi']} · "
          f"ATR {pd_['atr']} · volatilidad histórica 20d {pd_['hv20_pct']} %.",
          f"- Medias: SMA20 {pd_['sma20']} · SMA50 {pd_['sma50']} · SMA200 {pd_['sma200']}. "
          f"Rango de 20 días {pd_['min_20d']}–{pd_['max_20d']}; 52 semanas {pd_['min_52s']}–{pd_['max_52s']}."]
    s = pd_.get("senal")
    M.append(f"- Señal diaria: **{s['setup']}**, {s['estado'].lower()} (setup {s['estado_setup']})." if s else
             f"- Sin señal diaria. {pd_.get('que_esperar') or ''}")
    so = ob.get("senal")
    ev = ob.get("evidencia") or {}
    if ob:
        evs = " · ".join(f"{k.upper()}: n {e['n']}, objetivo primero {e['objetivo_pct']} %, R promedio {e['R_prom']}"
                         for k, e in ev.items() if e and e.get("n"))
        M.append(f"- Regla de las 10:00: " + (f"**{so['setup']}** a las {so['hora_ruptura']}, {so['estado'].lower()}." if so else
                                               (ob.get("que_esperar") or "sin ruptura.")) + (f" Evidencia de 59 sesiones: {evs}." if evs else ""))
    M += ["", f"**Plan {LADO}** ({'activo' if ly['activa'] else 'condicional: solo si se cumple el disparador'}):", ""]
    M += [_tabla_plan(plan, op) if plan else "Sin plan: falta historial para calcular niveles.", ""]
    otro = "put" if lado == "call" else "call"
    po = pd_["planes"].get(otro)
    if po:
        M += [f"Lado contrario ({otro.upper()}), solo si cambia el escenario: {po['disparador']}, stop {po['stop']}, objetivo {po['objetivo']}.", ""]
    M += ["Reglas de salida: stop o objetivo del subyacente, −50 % de la prima, breakeven al +40 %, "
          f"máximo {P['max_days']} sesiones o {P['min_dte_exit']} días al vencimiento, y siempre antes de resultados.", ""]

    # --- Warren
    M += ["## Warren · fundamental", ""] + [f"- {x}" for x in d["warren_opinion"]]
    M += ["", f"Postura de Warren: **{d['postura']}**." + (" Busca noticias recientes en el chat con la mesa antes de operar: "
                                                             "este reporte no lee noticias." if d['postura'] != 'sin datos' else ""), ""]

    # --- Larry
    M += ["## Larry · riesgo", ""]
    for t, lst in (("Veto", ly["vetos"]), ("Solo papel", ly["solo_papel_por"]), ("Observación", ly["observaciones"])):
        M += [f"- **{t}:** {x}" for x in lst]
    if not (ly["vetos"] or ly["solo_papel_por"] or ly["observaciones"]):
        M.append("- No encuentro objeciones en los controles automáticos. Eso no es lo mismo que una garantía.")
    M += [""]

    # --- reunión
    M += ["## Reunión", ""]
    obj = (ly["vetos"] or ly["solo_papel_por"] or ly["observaciones"] or [None])[0]
    if obj:
        M.append(f"- **Larry:** {obj[0].upper() + obj[1:]}.")
    else:
        M.append("- **Larry:** no tengo una objeción seria; la busqué en precio, evidencia, prima, IV y resultados.")
    if plan:
        M.append(f"- **Peter:** el plan es {LADO} con stop en {plan['stop']} y objetivo en {plan['objetivo']}; "
                 + (f"la pérdida está acotada a ≈ {_usd(abs(op['perdida_max_estimada']))} con {op['contratos_sugeridos']} contrato(s)."
                    if op and op.get("contratos_sugeridos") else
                    ("el contrato lo elijo cuando el precio se acerque al disparador." if not op else
                     "sin un contrato que quepa en el tope, no lo propongo."))
                 + ("" if ly["activa"] else " Hoy no entro: espero el disparador."))
    if d["postura"] == "no aplica":
        M.append("- **Warren:** es un ETF; no tengo objeción fundamental. Lo que importa es el activo que sigue.")
    elif d["postura"] == "sin datos":
        M.append("- **Warren:** no tengo datos fundamentales confiables; no puedo respaldar ni objetar.")
    else:
        apoya = (lado == "call" and d["postura"] == "favorable") or (lado == "put" and d["postura"] == "desfavorable")
        contra = (lado == "call" and d["postura"] == "desfavorable") or (lado == "put" and d["postura"] == "favorable")
        M.append(f"- **Warren:** fundamentales {d['postura']}s: " + ("respaldan" if apoya else ("van en contra de" if contra else "no deciden"))
                 + f" el {LADO}. Mi horizonte es de meses; esta operación es de días, así que pesa más el precio.")
    dec = {"APROBADA": "se puede presentar para dinero real; Carlos decide y se consulta a Milton antes de comprar.",
           "SOLO PAPEL": "solo en papel. Gana la opción más conservadora y el desacuerdo queda escrito.",
           "VETADA": "no se opera.",
           "SIN ENTRADA HOY": f"no se opera hoy. Si se cumple el disparador, con lo que se sabe hoy quedaría "
                              f"**{ly['si_se_activa']}**; se vuelve a correr este análisis ese día."}[v]
    M += [f"- **Decisión:** {v}: {dec}", ""]

    # --- conclusión
    M += ["## Conclusión", ""]
    if plan:
        M.append(f"Lado preferido **{LADO}** ({d['fuente']}). Entrada {plan['entrada']}, stop {plan['stop']}, objetivo {plan['objetivo']}"
                 + (f"; contrato {op['contrato']} a US$ {op['ask']:.2f}" if op and op.get("contrato") else "") + f". Veredicto: **{v}**.")
    if d["ticker"] == "ANT":
        M.append("ANT es Anthropic, la empresa que creó a Claude: el equipo no es neutral y se apoya solo en los números.")
    if d["errores"]:
        M += ["", "Datos que faltaron: " + "; ".join(d["errores"]) + "."]
    M += ["", "*Reporte generado con las reglas fijas de la firma (sin noticias ni contexto macro). Análisis de un equipo de "
          "investigación, no asesoría financiera registrada. Datos gratuitos con posible retraso. Tú decides y ejecutas en tu broker.*"]
    return "\n".join(M)


def guardar(d):
    os.makedirs(CONSULTAS, exist_ok=True)
    p = os.path.join(CONSULTAS, f"{d['ticker']}_{d['fecha'].replace(':', '').replace(' ', '_')}.md")
    with open(p, "w", encoding="utf-8") as f:
        f.write(d.get("markdown") or d.get("error", ""))
    return p


if __name__ == "__main__":
    if len(sys.argv) < 2:
        print(__doc__); sys.exit(1)
    d = analizar(sys.argv[1])
    if d.get("error"):
        print(d["error"]); sys.exit(1)
    print(d["markdown"])
    print("\n→", guardar(d), file=sys.stderr)
