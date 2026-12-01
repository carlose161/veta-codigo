"""VETA — Tablero (Streamlit). Corre en tu computadora:

    pip install streamlit plotly
    git clone https://github.com/carlose161/veta-codigo && cd veta-codigo
    streamlit run tablero.py

Se abre en el navegador (http://localhost:8501). Pestañas:
  Hoy          universo con precio, tendencia, rango de apertura 9:30–10:00, señal y evidencia de 59 sesiones
  Gráficos     velas de 5 min con rango de apertura, VWAP, entrada/stop/objetivo; diario con SMA 20/50/200
  Posiciones   libro (papel y real) con la prima actual, ganancia/pérdida y exposición frente al tope de 30 %
  Rendimiento  operaciones cerradas, curva de resultados y las 3 metas de la firma

Las posiciones vienen de la memoria de la firma: copia el bloque JSON del documento "VETA – Estado de la firma"
y pégalo en la barra lateral ("Cargar memoria"). Queda guardado en state/ de esta carpeta (no se sube a ningún lado).
Datos gratuitos de Yahoo con posible retraso. Solo lectura: el tablero no coloca órdenes.
"""
import io, contextlib, os, tempfile
from datetime import datetime

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

import json
from common import daily_bars, indicators, load, save, now_ny, next_earnings
from strategy import P, trend, watch_note
import orb, libro, estado, warren, peter

UNIVERSO_DEF = ["SPY", "IBIT", "NVDA", "BNO", "AVGO", "TQQQ", "ANT"]
ORO, VERDE, ROJO, GRIS = "#C9A227", "#2E9E6A", "#D0463C", "#8A8F98"

st.set_page_config(page_title="VETA · Tablero", page_icon="◆", layout="wide")
st.markdown(f"""<style>
h1, h2, h3 {{ letter-spacing: .02em; }}
div[data-testid="stMetricValue"] {{ font-variant-numeric: tabular-nums; }}
.veta {{ color: {ORO}; font-weight: 700; letter-spacing: .25em; }}
</style>""", unsafe_allow_html=True)


# ---------------------------------------------------------------- datos (con caché corto)
@st.cache_data(ttl=120, show_spinner=False)
def analizar(sym):
    with contextlib.redirect_stdout(io.StringIO()):
        try:
            return orb.analyze(sym)
        except Exception as e:  # noqa
            return {"ticker": sym, "error": str(e)}


@st.cache_data(ttl=120, show_spinner=False)
def velas5(sym):
    bars, meta = orb.bars5(sym)
    df = pd.DataFrame(bars)
    return df, meta


@st.cache_data(ttl=900, show_spinner=False)
def diario(sym):
    b, _ = daily_bars(sym, rng="1y")
    ind = indicators(b)
    df = pd.DataFrame(b)
    for k in ("sma20", "sma50", "sma200"):
        if k in ind:
            df[k] = ind[k]
    return df


@st.cache_data(ttl=60, show_spinner=False)
def cotizar(contrato):
    try:
        return libro.quote_contract(contrato)
    except Exception:
        return None


def config():
    return load("config.json", {}) or {}


def capital():
    return float(config().get("capital") or 10000)


def param(k):
    return (config().get("parametros") or {}).get(k, P[k])


# ---------------------------------------------------------------- barra lateral
with st.sidebar:
    st.markdown('<div class="veta">◆ VETA</div>', unsafe_allow_html=True)
    st.caption(f"Nueva York: {now_ny():%a %d %b · %H:%M}")
    universo = config().get("universo") or UNIVERSO_DEF
    universo = st.multiselect("Tickers", universo + [t for t in UNIVERSO_DEF if t not in universo], default=universo)
    if st.button("Actualizar datos", width="stretch"):
        st.cache_data.clear()
    auto = st.toggle("Actualizar solo cada 2 min", value=False)
    with st.expander("Cargar memoria (posiciones)"):
        st.caption('Copia el bloque JSON de la sección "Estado" del documento "VETA – Estado de la firma" y pégalo aquí.')
        txt = st.text_area("JSON", height=120, label_visibility="collapsed")
        if st.button("Cargar") and txt.strip():
            with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False, encoding="utf-8") as f:
                f.write(txt)
            out = io.StringIO()
            try:
                with contextlib.redirect_stdout(out):
                    estado.importar(f.name)
                st.success(out.getvalue().strip())
            except Exception as e:
                st.error(f"No pude leer ese texto: {e}")
            finally:
                os.unlink(f.name)
    st.caption("Datos gratuitos con posible retraso. Solo lectura: no coloca órdenes. No es asesoría financiera.")

st.markdown('<span class="veta">◆ VETA</span> &nbsp; Tablero de la firma', unsafe_allow_html=True)
tab_hoy, tab_an, tab_graf, tab_pos, tab_rend, tab_rep = st.tabs(["Hoy", "Analizar ticker", "Gráficos", "Posiciones", "Rendimiento", "Reportes"])


# ---------------------------------------------------------------- gráficos (funciones)
def grafico5(sym, dias, r=None):
    try:
        df, meta = velas5(sym)
        fechas = sorted(df["d"].unique())[-dias:]
        d5 = df[df["d"].isin(fechas)].copy()
        d5["x"] = d5["t"].dt.strftime("%m-%d %H:%M")
        fig = go.Figure(go.Candlestick(x=d5["x"], open=d5["o"], high=d5["h"], low=d5["l"], close=d5["c"], name=sym,
                                       increasing_line_color=VERDE, decreasing_line_color=ROJO))
        hoy = d5[d5["d"] == fechas[-1]].copy()
        tp = (hoy["h"] + hoy["l"] + hoy["c"]) / 3
        hoy["vwap"] = (tp * hoy["v"]).cumsum() / hoy["v"].cumsum().replace(0, pd.NA)
        fig.add_trace(go.Scatter(x=hoy["x"], y=hoy["vwap"], name="VWAP", line=dict(color=ORO, width=1.5)))
        r = analizar(sym)
        if r.get("rango_alto"):
            fig.add_hline(y=r["rango_alto"], line_dash="dot", line_color=GRIS, annotation_text="rango alto")
            fig.add_hline(y=r["rango_bajo"], line_dash="dot", line_color=GRIS, annotation_text="rango bajo")
        s = r.get("senal")
        if s:
            fig.add_hline(y=s["entrada"], line_color=ORO, annotation_text=f"entrada {s['entrada']}")
            fig.add_hline(y=s["stop"], line_color=ROJO, line_dash="dash", annotation_text=f"stop {s['stop']}")
            fig.add_hline(y=s["objetivo"], line_color=VERDE, line_dash="dash", annotation_text=f"objetivo {s['objetivo']}")
        fig.update_layout(height=460, xaxis_rangeslider_visible=False, margin=dict(l=10, r=10, t=30, b=10),
                          title=f"{sym} · 5 min", xaxis=dict(type="category", nticks=12), legend=dict(orientation="h"))
        st.plotly_chart(fig, width="stretch")
    except Exception as e:
        st.warning(f"No pude descargar las velas de 5 min de {sym}: {e}")


def grafico_diario(sym):
    try:
        dd = diario(sym).tail(180)
        dd["x"] = pd.to_datetime(dd["t"])
        fig2 = go.Figure(go.Candlestick(x=dd["x"], open=dd["o"], high=dd["h"], low=dd["l"], close=dd["c"], name=sym,
                                        increasing_line_color=VERDE, decreasing_line_color=ROJO))
        for k, col in (("sma20", ORO), ("sma50", "#5B8DEF"), ("sma200", GRIS)):
            if k in dd:
                fig2.add_trace(go.Scatter(x=dd["x"], y=dd[k], name=k.upper(), line=dict(color=col, width=1.3)))
        fig2.update_layout(height=380, xaxis_rangeslider_visible=False, margin=dict(l=10, r=10, t=30, b=10),
                           title=f"{sym} · diario (6 meses)", legend=dict(orientation="h"))
        st.plotly_chart(fig2, width="stretch")
    except Exception as e:
        st.warning(f"No pude descargar el diario de {sym}: {e}")


# ---------------------------------------------------------------- Hoy
def evid(e):
    if not e or not e.get("n"):
        return "—"
    return f"n {e['n']} · obj {e['objetivo_pct']:.0f}% · R {e['R_prom']:+.2f}"


def fila(r):
    if r.get("error"):
        return {"Ticker": r["ticker"], "Estado": f"sin datos ({r['error'][:40]})"}
    s = r.get("senal") or {}
    ev = r.get("evidencia") or {}
    return {
        "Ticker": r["ticker"], "Precio": r.get("precio"), "Tendencia": r.get("tendencia"),
        "Rango alto": r.get("rango_alto"), "Rango bajo": r.get("rango_bajo"),
        "Señal": f"{s['setup']} {s['hora_ruptura']}" if s else "—",
        "Estado": s.get("estado") or r.get("que_esperar", ""),
        "Setup": s.get("estado_setup", ""),
        "Entrada": s.get("entrada"), "Stop": s.get("stop"), "Objetivo": s.get("objetivo"),
        "Evidencia CALL (59 ses.)": evid(ev.get("call")), "Evidencia PUT (59 ses.)": evid(ev.get("put")),
    }


def pinta_hoy():
    if not universo:
        st.info("Elige al menos un ticker.")
        return
    with st.spinner("Peter revisa el rango de apertura…"):
        filas = [analizar(t) for t in universo]
    activas = [r for r in filas if (r.get("senal") or {}).get("estado", "").startswith("ACTIVADA")]
    c = st.columns(4)
    c[0].metric("Tickers", len(filas))
    c[1].metric("Rupturas activas", len(activas))
    c[2].metric("Tope por operación", f"US$ {capital() * param('prem_pct'):,.0f}")
    c[3].metric("Tope de exposición", f"US$ {capital() * param('exposicion_max'):,.0f}")
    df = pd.DataFrame([fila(r) for r in filas])

    def color(v):
        v = str(v)
        if v.startswith("ACTIVADA"):
            return f"color:{VERDE};font-weight:600"
        if v.startswith(("INVALIDADA", "CUMPLIDA")):
            return f"color:{GRIS}"
        return ""
    num = [c for c in ("Precio", "Rango alto", "Rango bajo", "Entrada", "Stop", "Objetivo") if c in df]
    sty = df.style.format({c: "{:,.2f}" for c in num}, na_rep="")
    if "Estado" in df:
        sty = sty.map(color, subset=["Estado"])
    st.dataframe(sty, hide_index=True, width="stretch")
    st.caption("Regla de las 10:00: CALL si una vela de 5 min cierra sobre el rango y el VWAP con tendencia diaria no bajista; "
               "PUT al revés. Stop = mitad del rango; objetivo = el mayor entre 2R y 1 ATR. La evidencia es la misma regla en "
               "las 59 sesiones anteriores (un solo régimen de mercado: tómala con cautela). ANT cotiza desde el 19 nov 2026 "
               "y Anthropic creó a Claude: el equipo no es neutral con ese ticker.")


with tab_hoy:
    if auto and hasattr(st, "fragment"):
        st.fragment(run_every=120)(pinta_hoy)()
    else:
        pinta_hoy()


# ---------------------------------------------------------------- Analizar ticker
@st.cache_data(ttl=300, show_spinner=False)
def fundamentales(sym):
    with contextlib.redirect_stdout(io.StringIO()):
        try:
            return warren.lista([sym], guardar=False)[0]
        except Exception as e:
            return {"ticker": sym, "error": str(e)}


@st.cache_data(ttl=120, show_spinner=False)
def contexto_diario(sym):
    b, meta = daily_bars(sym, "1y")
    ind = indicators(b)
    i = len(b) - 1
    f = lambda k: ind[k][i] if ind.get(k) and ind[k][i] is not None else None
    hi20 = max(x["h"] for x in b[max(0, i - 20):i]) if i > 1 else None
    lo20 = min(x["l"] for x in b[max(0, i - 20):i]) if i > 1 else None
    prev = b[i - 1]["c"] if i >= 1 else None
    return {"precio": meta.get("regularMarketPrice") or b[i]["c"], "previo": prev, "tendencia": trend(ind, i),
            "sma20": f("sma20"), "sma50": f("sma50"), "sma200": f("sma200"), "rsi": f("rsi"), "atr": f("atr"),
            "adx": f("adx"), "hv20": f("hv20"), "max20": hi20, "min20": lo20,
            "nota": watch_note(b, ind, i) if i > 25 else "Historial corto: pocas sesiones para tendencia diaria."}


@st.cache_data(ttl=120, show_spinner=False)
def contrato(sym, sig_json, spot, earn):
    sig = json.loads(sig_json)
    with contextlib.redirect_stdout(io.StringIO()):
        try:
            return peter.pick_option(sym, sig, spot, earn, capital())
        except Exception as e:
            return {"error": str(e)}


def fmt(x, d=2):
    return "—" if x is None else f"{x:,.{d}f}"


with tab_an:
    c1, c2 = st.columns([2, 1])
    sym_in = c1.text_input("Ticker", placeholder="p. ej. AMD, META, GLD", key="an_tk").strip().upper()
    c2.write("")
    go_btn = c2.button("Analizar", type="primary", width="stretch")
    if go_btn and sym_in:
        st.session_state["an_sym"] = sym_in
    sym = st.session_state.get("an_sym")
    if sym:
        with st.spinner(f"Warren, Peter y Larry analizan {sym}…"):
            try:
                dctx = contexto_diario(sym)
            except Exception as e:
                st.error(f"No encontré datos de {sym} (¿está bien escrito?): {e}")
                dctx = None
            if dctx:
                fu = fundamentales(sym)
                r = analizar(sym)
        if dctx:
            px, prev = dctx["precio"], dctx["previo"]
            k = st.columns(5)
            k[0].metric(fu.get("empresa") or sym, f"US$ {fmt(px)}", f"{(px / prev - 1) * 100:+.2f} %" if prev else None)
            k[1].metric("Tendencia diaria", dctx["tendencia"])
            k[2].metric("RSI 14", fmt(dctx["rsi"], 0))
            k[3].metric("ATR (rango diario)", f"US$ {fmt(dctx['atr'])}")
            k[4].metric("Volatilidad 20 d", f"{dctx['hv20'] * 100:.0f} %" if dctx["hv20"] else "—")

            st.markdown("#### Warren · contexto")
            tipo = fu.get("tipo")
            linea = [f"Tipo: **{tipo or '—'}**", f"52 semanas: {fmt(fu.get('min_52s'))} – {fmt(fu.get('max_52s'))}"]
            if tipo == "EQUITY":
                linea += [f"P/E: **{fmt(fu.get('pe'), 1)}**", f"ROCE: {fmt(fu.get('roce_pct'), 1)} %",
                          f"EPS (12 m): {fmt(fu.get('eps_ttm'))}", f"crec. EPS: {fmt(fu.get('crec_eps_ytd_pct'), 1)} %",
                          f"próximos resultados: **{fu.get('earnings') or '—'}**"]
            st.write(" · ".join(linea))
            if fu.get("datos_hasta"):
                st.caption(f"Datos de la SEC hasta {fu['datos_hasta']}.")
            if fu.get("nota") or fu.get("error"):
                st.caption(fu.get("nota") or f"Fundamentales no disponibles: {fu['error']}")
            if sym == "ANT":
                st.caption("ANT es Anthropic, la empresa que creó a Claude: el equipo no es neutral con este ticker.")

            st.markdown("#### Peter · técnico")
            st.write(f"SMA20 {fmt(dctx['sma20'])} · SMA50 {fmt(dctx['sma50'])} · SMA200 {fmt(dctx['sma200'])} · "
                     f"máx./mín. 20 días {fmt(dctx['max20'])} / {fmt(dctx['min20'])} · ADX {fmt(dctx['adx'], 0)}")
            st.write(f"**Diario:** {dctx['nota']}")
            if r.get("error"):
                st.warning(f"Sin velas de 5 minutos: {r['error']}")
            else:
                ev = r.get("evidencia") or {}
                s = r.get("senal")
                st.write(f"**Regla de las 10:00:** {(s or {}).get('estado') or r.get('que_esperar', '')}")
                st.write(f"Evidencia 59 sesiones — CALL: {evid(ev.get('call'))} · PUT: {evid(ev.get('put'))}")
                grafico5(sym, 1, r)

            st.markdown("#### Contrato sugerido")
            earn = fu.get("earnings")
            s = (r or {}).get("senal")
            if s:
                sig = {k2: s[k2] for k2 in ("tipo", "entrada", "stop", "objetivo", "riesgo_accion", "atr")}
                st.caption(f"Con la señal de hoy ({s['setup']} a las {s['hora_ruptura']}).")
            else:
                lado = st.radio("Sin señal hoy. Plan hipotético para:", ["call", "put"], horizontal=True, key="an_lado",
                                format_func=str.upper)
                a = dctx["atr"] or px * 0.02
                sig = {"tipo": lado, "entrada": px, "stop": px - a if lado == "call" else px + a,
                       "objetivo": px + 2 * a if lado == "call" else px - 2 * a, "riesgo_accion": a, "atr": a}
                st.caption(f"Hipotético: entrada {fmt(px)}, stop a 1 ATR ({fmt(sig['stop'])}), objetivo a 2 ATR ({fmt(sig['objetivo'])}).")
            o = contrato(sym, json.dumps(sig), px, earn)
            if o.get("error"):
                st.warning(o["error"])
            else:
                cc = st.columns(4)
                cc[0].metric("Contrato", o["contrato"])
                cc[1].metric("Prima (ask)", f"US$ {o['prima_por_contrato']:,.0f}", f"spread {o['spread_pct']} %", delta_color="off")
                cc[2].metric("Delta · días", f"{o['delta']} · {o['dte']} d")
                cc[3].metric("Escenario objetivo / stop", f"{o['escenario_objetivo_pct']:+.0f} % / {o['escenario_stop_pct']:+.0f} %")
                tope = capital() * param("prem_pct")
                st.write(f"Contratos dentro del tope de 10 % (US$ {tope:,.0f}): **{o['contratos_sugeridos']}** · costo US$ {o['costo_total']:,.0f} · "
                         f"stop de la prima en {o['stop_prima']}")
                if o["contratos_sugeridos"] == 0:
                    st.caption("Un contrato cuesta más que el tope por operación: busca un vencimiento más corto o un strike más alejado.")

            st.markdown("#### Larry · objeciones")
            obj = []
            ev_lado = ((r or {}).get("evidencia") or {}).get(sig["tipo"]) or {}
            if not ev_lado.get("n") or ev_lado["n"] < 12:
                obj.append("Muy pocos casos en 59 sesiones para confiar en la evidencia.")
            elif (ev_lado.get("R_prom") or 0) <= 0.2:
                obj.append(f"La evidencia del lado {sig['tipo'].upper()} es pobre (R {ev_lado.get('R_prom'):+.2f}).")
            if dctx["tendencia"] == "BAJISTA" and sig["tipo"] == "call" or dctx["tendencia"] == "ALCISTA" and sig["tipo"] == "put":
                obj.append("Va contra la tendencia diaria.")
            if not o.get("error") and o.get("earnings_en_vida_opcion"):
                obj.append(f"Hay resultados ({earn}) antes del vencimiento: riesgo de salto y caída de volatilidad.")
            if not o.get("error") and (o.get("spread_pct") or 0) > 8:
                obj.append(f"Spread de {o['spread_pct']} %: se pierde al entrar y al salir.")
            if not s:
                obj.append("No hay señal hoy: es un plan hipotético, no una idea del equipo.")
            st.write("\n".join(f"- {x}" for x in obj) if obj else "Sin objeciones de fondo. Igual es evidencia de un solo régimen de mercado.")
            st.caption("Análisis automático con datos gratuitos. No es asesoría financiera; la decisión es tuya.")


# ---------------------------------------------------------------- Reportes
with tab_rep:
    pref = load("tablero.json", {}) or {}
    url = pref.get("reportes_url", "")
    st.markdown("Los reportes de la firma (pre-mercado, decisión de las 10:03, seguimiento y semanal) se publican en el documento "
                "**VETA – Reportes** de tu cuenta de Claude. Ese documento es privado: el tablero no puede leerlo, pero lo abre en un clic.")
    if url:
        st.link_button("Abrir VETA – Reportes", url, type="primary")
    nuevo = st.text_input("Enlace del documento", value=url, placeholder="https://claude.ai/artifact/…")
    if nuevo != url and st.button("Guardar enlace"):
        save("tablero.json", dict(pref, reportes_url=nuevo.strip()))
        st.rerun()
    b = libro.book()
    if b.get("eventos"):
        st.markdown("#### Últimos movimientos del libro")
        st.dataframe(pd.DataFrame(b["eventos"][::-1][:15]).rename(columns={"t": "Hora", "txt": "Evento"}), hide_index=True, width="stretch")


# ---------------------------------------------------------------- Gráficos
with tab_graf:
    if universo:
        cs = st.columns([1, 1, 2])
        sym = cs[0].selectbox("Ticker", universo)
        dias = cs[1].radio("Velas de 5 min", [1, 2, 5], horizontal=True, format_func=lambda d: f"{d} día" + ("s" if d > 1 else ""))
        grafico5(sym, dias)
        grafico_diario(sym)


# ---------------------------------------------------------------- Posiciones
with tab_pos:
    b = libro.book()
    ab = b.get("abiertas", [])
    if not ab:
        st.info("No hay posiciones abiertas en el libro (o falta cargar la memoria en la barra lateral).")
    else:
        filas, expo = [], 0.0
        for p in ab:
            q = cotizar(p["contrato"]) or {}
            bid = q.get("bid") or 0
            actual = bid if bid > 0 else q.get("last") or (p.get("ultimo") or {}).get("bid") or 0
            n = p.get("contratos", 1)
            ret = (actual / p["prima_entrada"] - 1) * 100 if p["prima_entrada"] else 0
            expo += p["prima_entrada"] * 100 * n
            spot = q.get("spot")
            filas.append({"#": p["id"], "Cuenta": p["tipo_cuenta"], "Contrato": p["contrato"], "Setup": p.get("setup"),
                          "Cant.": n, "Prima entrada": p["prima_entrada"], "Prima actual": round(actual, 2),
                          "Gan./pérd. %": round(ret, 1), "Gan./pérd. US$": round((actual - p["prima_entrada"]) * 100 * n, 0),
                          "Subyacente": spot, "Stop sub.": p.get("stop_sub"), "Objetivo sub.": p.get("objetivo_sub"),
                          "Abierta": (p.get("abierta") or "")[:16], "Resultados": p.get("earnings")})
        tope = capital() * param("exposicion_max")
        c = st.columns(3)
        c[0].metric("Posiciones abiertas", len(ab))
        c[1].metric("Exposición (prima pagada)", f"US$ {expo:,.0f}", f"{expo / capital() * 100:.1f} % del capital", delta_color="off")
        c[2].metric("Disponible bajo el tope de 30 %", f"US$ {max(tope - expo, 0):,.0f}")
        df = pd.DataFrame(filas)
        st.dataframe(df.style.map(lambda v: f"color:{VERDE}" if isinstance(v, (int, float)) and v > 0 else
                                  (f"color:{ROJO}" if isinstance(v, (int, float)) and v < 0 else ""),
                                  subset=["Gan./pérd. %", "Gan./pérd. US$"]), hide_index=True, width="stretch")
        st.caption("Prima actual = bid (lo que te pagarían al vender); si no hay bid, el último precio. "
                   "Reglas de salida: stop o objetivo del subyacente, −50 % de la prima, breakeven al +40 %, tiempo o resultados.")
    ev = b.get("eventos", [])
    if ev:
        with st.expander(f"Bitácora del libro ({len(ev)})"):
            st.dataframe(pd.DataFrame(ev[::-1]).rename(columns={"t": "Hora", "txt": "Evento"}), hide_index=True, width="stretch")


# ---------------------------------------------------------------- Rendimiento
with tab_rend:
    b = libro.book()
    cer = b.get("cerradas", [])
    meta = float(config().get("objetivo_ret_por_operacion_pct") or 20)
    if not cer:
        st.info("Aún no hay operaciones cerradas en el libro.")
    else:
        df = pd.DataFrame(cer)
        for cuenta in ("REAL", "PAPEL"):
            d = df[df["tipo_cuenta"] == cuenta]
            if d.empty:
                continue
            st.subheader("Dinero real" if cuenta == "REAL" else "Papel")
            g, pz = d[d["pnl"] > 0]["pnl"].sum(), -d[d["pnl"] < 0]["pnl"].sum()
            pf = g / pz if pz else float("inf")
            sin_mejor = d["ret_pct"].drop(d["ret_pct"].idxmax()).mean() if len(d) > 1 else float("nan")
            c = st.columns(5)
            c[0].metric("Operaciones", len(d), f"{(d['pnl'] > 0).mean() * 100:.0f} % ganadoras", delta_color="off")
            c[1].metric("Retorno prom./op.", f"{d['ret_pct'].mean():+.1f} %", "meta ≥ " + f"{meta:.0f} %", delta_color="off")
            c[2].metric("Profit factor", "∞" if pf == float("inf") else f"{pf:.2f}", "meta ≥ 1.5", delta_color="off")
            c[3].metric("Prom. sin la mejor", f"{sin_mejor:+.1f} %" if sin_mejor == sin_mejor else "—", "meta > 0", delta_color="off")
            c[4].metric("Resultado", f"US$ {d['pnl'].sum():+,.0f}")
            d = d.sort_values("cerrada")
            fig = go.Figure(go.Scatter(x=d["cerrada"].str[:10], y=d["pnl"].cumsum(), mode="lines+markers",
                                       line=dict(color=ORO, width=2), name="Acumulado US$"))
            fig.add_hline(y=0, line_color=GRIS, line_width=1)
            fig.update_layout(height=300, margin=dict(l=10, r=10, t=10, b=10), yaxis_title="US$ acumulado")
            st.plotly_chart(fig, width="stretch")
            cols = [k for k in ("id", "contrato", "setup", "abierta", "cerrada", "prima_entrada", "prima_salida", "ret_pct", "pnl", "motivo") if k in d]
            st.dataframe(d[cols][::-1], hide_index=True, width="stretch")
    h = load("historial_carlos.json")
    if h and h.get("resumen"):
        r = h["resumen"]
        with st.expander("Historial previo de Carlos (antes de VETA)"):
            st.write(f"{r.get('operaciones')} operaciones · profit factor {r.get('profit_factor')} · "
                     f"retorno prom. {r.get('ret_prom_pct')} % · sin las 2 mejores: {r.get('ret_prom_sin_2_mejores_pct')} %")
    st.caption(f"Actualizado {datetime.now():%H:%M:%S}. Las metas de la firma: retorno promedio ≥ {meta:.0f} % por operación, "
               "profit factor ≥ 1.5 y promedio positivo aun quitando la mejor operación.")
