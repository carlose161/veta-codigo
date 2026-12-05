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
import io, contextlib, os, subprocess, sys, tempfile
from datetime import datetime

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from common import ROOT, STATE, daily_bars, indicators, load, now_ny
from strategy import P
import orb, libro, estado, flujo, consulta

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


def _flujo_uno(sym, dias_max, dias_min):
    try:
        return flujo.analyze(sym, dias_max, dias_min)
    except Exception as e:  # noqa
        return {"ticker": sym, "error": f"{type(e).__name__}: {e}", "filas": []}


@st.cache_data(ttl=300, show_spinner=False)
def flujo_de(tickers, dias_max, dias_min):
    """Lee las cadenas de varios tickers en paralelo (4 a la vez, para no saturar a Yahoo)."""
    from concurrent.futures import ThreadPoolExecutor
    from common import _yahoo_crumb
    try:
        _yahoo_crumb()  # una sola vez, antes de abrir los hilos
    except Exception:
        pass
    with ThreadPoolExecutor(max_workers=4) as ex:
        return list(ex.map(lambda t: _flujo_uno(t, dias_max, dias_min), tickers))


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
tab_hoy, tab_graf, tab_cons, tab_flujo, tab_pos, tab_rend, tab_rep = st.tabs(
    ["Hoy", "Gráficos", "Analizar ticker", "Flujo inusual", "Posiciones", "Rendimiento", "Reportes"])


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
    c[2].metric("Tope por operación", f"US$ {capital() * param('prem_pct'):,.0f}",
                f"hasta US$ {capital() * param('prem_pct_apto'):,.0f} si es APTO", delta_color="off")
    c[3].metric("Tope de exposición", f"US$ {capital() * param('exposicion_max'):,.0f}")
    df = pd.DataFrame([fila(r) for r in filas])

    def color(v):
        v = str(v)
        if v.startswith("ACTIVADA"):
            return f"color:{VERDE};font-weight:600"
        if v.startswith(("INVALIDADA", "CUMPLIDA")):
            return f"color:{GRIS}"
        return ""
    sty = df.style.map(color, subset=["Estado"]) if "Estado" in df else df.style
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


# ---------------------------------------------------------------- Gráficos
with tab_graf:
    if universo:
        cs = st.columns([1, 1, 2])
        sym = cs[0].selectbox("Ticker", universo)
        dias = cs[1].radio("Velas de 5 min", [1, 2, 5], horizontal=True, format_func=lambda d: f"{d} día" + ("s" if d > 1 else ""))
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


# ---------------------------------------------------------------- Analizar ticker
@st.cache_data(ttl=300, show_spinner=False)
def consulta_de(sym):
    with contextlib.redirect_stdout(io.StringIO()):
        return consulta.analizar(sym)


VEREDICTO_TXT = {"APROBADA": VERDE, "VETADA": ROJO, "SOLO PAPEL": ORO, "SIN ENTRADA HOY": GRIS}

with tab_cons:
    st.caption("Escribe cualquier ticker de EE. UU. Peter arma el plan técnico (CALL o PUT, entrada, stop, objetivo y contrato), "
               "Warren revisa los fundamentales y Larry los controles de riesgo; luego la reunión y la conclusión. "
               "Reglas fijas de la firma, sin noticias. Tarda 10–20 segundos.")
    with st.form("form_consulta", border=False):
        cf = st.columns([2, 1, 3])
        sym_in = cf[0].text_input("Ticker", placeholder="TSLA", label_visibility="collapsed")
        pedir = cf[1].form_submit_button("Analizar", type="primary", width="stretch")
    if pedir and sym_in.strip():
        with st.spinner(f"La mesa analiza {sym_in.strip().upper()}…"):
            d = consulta_de(sym_in.strip().upper())
        st.session_state["consulta"] = d
        if not d.get("error"):
            consulta.guardar(d)

    d = st.session_state.get("consulta")
    if d and d.get("error"):
        st.error(d["error"])
    elif d:
        pd_, ly, plan = d["peter"], d["larry"], d["plan"]
        m = st.columns(4)
        m[0].metric(f"{d['ticker']} · precio", pd_["precio"])
        m[1].metric("Tendencia diaria", pd_["tendencia"].capitalize(), f"ADX {pd_['adx']}", delta_color="off")
        m[2].metric("Lado preferido de Peter", d["lado"].upper(), "activo" if ly["activa"] else "condicional", delta_color="off")
        col = VEREDICTO_TXT.get(ly["veredicto"], GRIS)
        m[3].markdown(f"<div style='font-size:.875rem'>Veredicto de Larry</div>"
                      f"<div style='font-size:1.3rem;font-weight:700;line-height:1.3;color:{col}'>{ly['veredicto']}</div>"
                      + ("" if ly["activa"] else f"<div style='font-size:.8rem;color:{GRIS}'>si se activa: {ly['si_se_activa']}</div>"),
                      unsafe_allow_html=True)
        try:
            dd = diario(d["ticker"]).tail(180).copy()
            dd["x"] = pd.to_datetime(dd["t"])
            fig = go.Figure(go.Candlestick(x=dd["x"], open=dd["o"], high=dd["h"], low=dd["l"], close=dd["c"], name=d["ticker"],
                                           increasing_line_color=VERDE, decreasing_line_color=ROJO))
            for k, c_ in (("sma20", ORO), ("sma50", "#5B8DEF"), ("sma200", GRIS)):
                if k in dd:
                    fig.add_trace(go.Scatter(x=dd["x"], y=dd[k], name=k.upper(), line=dict(color=c_, width=1.2)))
            if plan:
                fig.add_hline(y=plan["entrada"], line_color=ORO, annotation_text=f"entrada {d['lado'].upper()} {plan['entrada']}")
                fig.add_hline(y=plan["stop"], line_color=ROJO, line_dash="dash", annotation_text=f"stop {plan['stop']}")
                fig.add_hline(y=plan["objetivo"], line_color=VERDE, line_dash="dash", annotation_text=f"objetivo {plan['objetivo']}")
            fig.update_layout(height=420, xaxis_rangeslider_visible=False, margin=dict(l=10, r=10, t=30, b=10),
                              title=f"{d['ticker']} · diario (6 meses) con el plan de Peter", legend=dict(orientation="h"))
            st.plotly_chart(fig, width="stretch")
        except Exception as e:  # noqa
            st.warning(f"No pude dibujar el gráfico diario: {e}")
        md = d["markdown"]
        cuerpo_md = md.split("\n", 1)[1] if md.startswith("# ") else md  # sin el título: ya está arriba
        st.markdown(cuerpo_md.replace("\n## ", "\n#### "))
        st.download_button("Descargar reporte (.md)", md, file_name=f"VETA_{d['ticker']}_{d['fecha'][:10]}.md", mime="text/markdown")

    prev = sorted((f for f in os.listdir(consulta.CONSULTAS) if f.endswith(".md")), reverse=True) if os.path.isdir(consulta.CONSULTAS) else []
    if prev:
        with st.expander(f"Consultas anteriores ({len(prev)})"):
            sel = st.selectbox("Consulta", prev, format_func=lambda f: f[:-3].replace("_", " · ", 1).replace("_", " "))
            with open(os.path.join(consulta.CONSULTAS, sel), encoding="utf-8") as fh:
                st.markdown(fh.read())


# ---------------------------------------------------------------- Flujo inusual
with tab_flujo:
    if not universo:
        st.info("Elige al menos un ticker.")
    else:
        c = st.columns([1.3, 1, 1.2, 0.8, 1.3])
        dias = c[0].slider("Días al vencimiento", 0, 90, (7, 45),
                           help="Por defecto 7–45: deja fuera los 0DTE/semanales; VETA compra a 14–45 días.")
        vol_oi = c[1].select_slider("Volumen / OI mínimo", [0.5, 1.0, 1.5, 2.0, 3.0, 5.0], value=1.0,
                                    help="Volumen del día sobre open interest. ≥ 1 sugiere posiciones nuevas.")
        prima_min = c[2].select_slider("Prima mínima (US$)", [10_000, 25_000, 50_000, 100_000, 250_000, 500_000, 1_000_000],
                                       value=50_000, format_func=lambda v: f"{v / 1000:,.0f} mil")
        vol_min = c[3].number_input("Volumen mínimo", 10, 10_000, 100, step=50)
        dist = c[4].slider("Distancia al precio (%)", -50, 50, (-10, 25),
                           help="% fuera del dinero (negativo = dentro). Muy dentro del dinero suele ser arbitraje, no apuesta.")
        crit = dict(vol_min=vol_min, vol_oi_min=vol_oi, prima_min=prima_min, dist_min=dist[0], dist_max=dist[1])

        with st.spinner("Leyendo las cadenas de opciones…"):
            datos = flujo_de(tuple(universo), dias[1], dias[0])
        ok = [r for r in datos if not r.get("error")]
        for r in datos:
            if r.get("error"):
                st.warning(f"{r['ticker']}: no pude leer la cadena de opciones ({r['error'][:80]})")
        res = [flujo.resumen(r, **crit) for r in ok]
        inus = sorted((f for r in ok for f in r["filas"] if flujo.es_inusual(f, **crit)), key=lambda f: -f["prima_usd"])

        pc = sum(s["prima_inusual_CALL"] for s in res)
        pp = sum(s["prima_inusual_PUT"] for s in res)
        m = st.columns(4)
        m[0].metric("Contratos inusuales", len(inus))
        m[1].metric("Prima inusual en CALL", f"US$ {pc / 1e6:,.1f} M")
        m[2].metric("Prima inusual en PUT", f"US$ {pp / 1e6:,.1f} M")
        if inus:
            t0 = inus[0]
            m[3].metric("Mayor apuesta", f"{t0['ticker']} {t0['tipo']} {t0['strike']:g}",
                        f"US$ {t0['prima_usd'] / 1e6:,.1f} M · {t0['vencimiento'][5:]} · {t0['lado']}", delta_color="off")

        def senal_10(sym):
            s = (analizar(sym) or {}).get("senal")
            return f"{s['setup']} · {s['estado'].split(' ')[0]}" if s else "—"

        filas = [{"Ticker": s["ticker"], "Precio": s["precio"], "Señal 10:00": senal_10(s["ticker"]),
                  "Sesgo del flujo": s["sesgo"], "Put/Call (vol.)": s["put_call"],
                  "Inusuales CALL": s["inusuales_CALL"], "Prima inusual CALL": s["prima_inusual_CALL"],
                  "Inusuales PUT": s["inusuales_PUT"], "Prima inusual PUT": s["prima_inusual_PUT"],
                  "Vol. CALL": s["vol_CALL"], "Vol. PUT": s["vol_PUT"]} for s in res]
        if filas:
            def color_sesgo(v):
                v = str(v)
                return (f"color:{VERDE};font-weight:600" if v.startswith("alcista") else
                        f"color:{ROJO};font-weight:600" if v.startswith("bajista") else "")
            dfr = pd.DataFrame(filas)
            st.dataframe(dfr.style.map(color_sesgo, subset=["Sesgo del flujo"]), hide_index=True, width="stretch",
                         column_config={**{k: st.column_config.NumberColumn(format="compact")
                                           for k in ("Prima inusual CALL", "Prima inusual PUT", "Vol. CALL", "Vol. PUT")},
                                        "Precio": st.column_config.NumberColumn(format="%.2f"),
                                        "Put/Call (vol.)": st.column_config.NumberColumn(format="%.2f")})

            fig = go.Figure()
            fig.add_bar(x=dfr["Ticker"], y=dfr["Prima inusual CALL"], name="CALL", marker_color=VERDE)
            fig.add_bar(x=dfr["Ticker"], y=dfr["Prima inusual PUT"], name="PUT", marker_color=ROJO)
            fig.update_layout(barmode="group", height=300, margin=dict(l=10, r=10, t=30, b=10),
                              title="Prima inusual negociada hoy (US$)", legend=dict(orientation="h"))
            st.plotly_chart(fig, width="stretch")

        st.subheader("Contratos inusuales")
        ver = st.selectbox("Ticker", ["Todos"] + [s["ticker"] for s in res], key="flujo_ticker")
        lst = [f for f in inus if ver == "Todos" or f["ticker"] == ver]
        if not lst:
            st.info("Ningún contrato cumple los filtros. Prueba bajar la prima mínima o el volumen / OI.")
        else:
            dfi = pd.DataFrame(lst)[["ticker", "tipo", "strike", "vencimiento", "dte", "volumen", "oi", "vol_oi",
                                     "prima_usd", "lado", "ultimo", "bid", "ask", "iv_pct", "fuera_del_dinero_pct", "ultimo_negocio"]]
            dfi.columns = ["Ticker", "Tipo", "Strike", "Vence", "Días", "Volumen", "OI", "Vol/OI", "Prima US$", "Lado",
                           "Último", "Bid", "Ask", "IV %", "Fuera del dinero %", "Último negocio (UTC)"]

            def color_tipo(v):
                return f"color:{VERDE};font-weight:600" if v == "CALL" else (f"color:{ROJO};font-weight:600" if v == "PUT" else "")
            st.dataframe(dfi.style.map(color_tipo, subset=["Tipo"]), hide_index=True, width="stretch", height=420,
                         column_config={"Prima US$": st.column_config.NumberColumn(format="compact"),
                                        "Strike": st.column_config.NumberColumn(format="%.2f"),
                                        **{k: st.column_config.NumberColumn(format="%.2f") for k in ("Último", "Bid", "Ask")}})
        st.caption("Fuente: cadenas de opciones de Yahoo (gratis, ~15 min de retraso). Es el volumen ACUMULADO del día, no operación "
                   "por operación como Unusual Whales. El lado (al ask = compra probable, al bid = venta probable) se deduce del último "
                   "precio, no de la cinta. Un PUT comprado puede ser cobertura de acciones, no una apuesta bajista. El OI es del cierre "
                   "anterior. El sesgo compara la prima inusual comprada (al ask o cerca) en CALL frente a PUT: es contexto para la "
                   "regla de las 10:00, no una señal por sí solo.")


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


# ---------------------------------------------------------------- Reportes
DOC_REPORTES = "https://claude.ai/artifact/SoTqqcX7CojAqMZdxMkuGK"
ARCH_REPORTES = os.path.join(STATE, "reportes.md")
VEREDICTO_COLOR = {"APROBADA": VERDE, "VETADA": ROJO, "SOLO PAPEL": ORO}


def leer_reportes():
    try:
        with open(ARCH_REPORTES, encoding="utf-8") as f:
            return f.read()
    except FileNotFoundError:
        return ""


def partir_reportes(md):
    """'## Día' → días; '### HH:MM · tarea' → reportes dentro del día. Lo anterior al primer '##' se ignora."""
    dias, dia, rep = [], None, None
    for linea in md.splitlines():
        if linea.startswith("## "):
            dia = {"titulo": linea[3:].strip(), "reportes": []}; dias.append(dia); rep = None
        elif linea.startswith("### ") and dia is not None:
            rep = {"titulo": linea[4:].strip(), "lineas": []}; dia["reportes"].append(rep)
        elif rep is not None:
            rep["lineas"].append(linea)
    return dias


def cuerpo(rep):
    """Texto del reporte; los '####' internos pasan a negrita para que no compitan con el título del expander."""
    return "\n".join(f"**{l[5:].strip()}**" if l.startswith("#### ") else l for l in rep["lineas"])


def es_de_hoy(fecha):
    return str(fecha or "")[:10] == str(now_ny().date())


def encabezado(nombre, rol, d):
    f = str(d.get("fecha") or "")[:16]
    st.markdown(f"#### {nombre} · {rol}")
    if not es_de_hoy(f):
        st.warning(f"Datos del {f or '—'}, no de hoy. Usa los botones de arriba para actualizarlos.")
    else:
        st.caption(f"Corrida: {f} (Nueva York)")


def correr(pasos):
    env = dict(os.environ, PYTHONUTF8="1", PYTHONIOENCODING="utf-8")
    with st.status("La mesa está trabajando…", expanded=True) as stt:
        for nombre, args in pasos:
            st.write(f"{nombre}…")
            p = subprocess.run([sys.executable, *args], cwd=ROOT, env=env, capture_output=True, text=True,
                               encoding="utf-8", errors="replace", timeout=900)
            if p.returncode != 0:
                stt.update(label=f"{nombre} falló", state="error")
                st.code((p.stderr or p.stdout or "")[-2000:])
                return
        stt.update(label="Listo", state="complete", expanded=False)
    st.cache_data.clear()


def tabla_larry(d):
    for g in d.get("observaciones_generales", []):
        st.warning(g)
    ideas = d.get("ideas", [])
    if not ideas:
        st.info("Larry no tiene ideas que juzgar en esta corrida.")
        return
    filas = [{"Ticker": i["ticker"], "Veredicto": i["veredicto"], "Setup": i.get("setup", "—"), "Contrato": i.get("contrato") or "—",
              "Vetos": " · ".join(i.get("vetos", [])), "Solo papel por": " · ".join(i.get("solo_papel_por", [])),
              "Observaciones": " · ".join(i.get("observaciones", []) + i.get("motivos", []) + i.get("fundamental", []))}
             for i in ideas]
    st.dataframe(pd.DataFrame(filas).style.map(
        lambda v: f"color:{VEREDICTO_COLOR[v]};font-weight:600" if v in VEREDICTO_COLOR else "", subset=["Veredicto"]),
        hide_index=True, width="stretch")


with tab_rep:
    sub_esc, sub_dat = st.tabs(["Reportes escritos", "Datos de los analistas"])

    with sub_esc:
        md = leer_reportes()
        with st.expander("Actualizar reportes", expanded=not md):
            st.markdown(f"Los reportes de la mesa se publican en el documento [VETA – Reportes]({DOC_REPORTES}). "
                        "Ábrelo, expórtalo como Markdown (o selecciona todo y copia) y súbelo o pégalo aquí. "
                        "Queda guardado en `state/reportes.md` de esta carpeta.")
            arch = st.file_uploader("Archivo .md", type=["md", "txt"], label_visibility="collapsed")
            pegado = st.text_area("O pega el texto", height=120)
            if st.button("Guardar reportes"):
                nuevo = arch.getvalue().decode("utf-8", errors="replace") if arch else pegado
                if nuevo.strip():
                    with open(ARCH_REPORTES, "w", encoding="utf-8") as f:
                        f.write(nuevo)
                    st.success(f"Guardado: {len(partir_reportes(nuevo))} días de reportes.")
                    md = nuevo
                else:
                    st.error("No hay texto para guardar.")
        if md:
            dias_rep = partir_reportes(md)
            if not dias_rep:
                st.info("No encontré títulos de día (líneas que empiezan con '## '). Muestro el texto tal cual.")
                st.markdown(md)
            else:
                c = st.columns([1, 2])
                dia_sel = c[0].selectbox("Día", [d["titulo"] for d in dias_rep])
                buscar = c[1].text_input("Buscar en todos los reportes", placeholder="NVDA, VETADA, Milton…")
                if buscar.strip():
                    q = buscar.strip().lower()
                    hits = [(d["titulo"], r) for d in dias_rep for r in d["reportes"]
                            if q in r["titulo"].lower() or q in "\n".join(r["lineas"]).lower()]
                    st.caption(f"{len(hits)} reportes mencionan «{buscar.strip()}».")
                    for i, (dt, r) in enumerate(hits):
                        with st.expander(f"{dt} · {r['titulo']}", expanded=i == 0):
                            st.markdown(cuerpo(r))
                else:
                    d = next(d for d in dias_rep if d["titulo"] == dia_sel)
                    for i, r in enumerate(d["reportes"]):
                        with st.expander(r["titulo"], expanded=i == 0):
                            st.markdown(cuerpo(r))

    with sub_dat:
        st.caption("Lo que calculan los scripts de Warren, Peter y Larry en esta computadora (los mismos de mesa.sh). "
                   "Tarda 1–3 minutos. No abre ni cierra posiciones del libro.")
        b = st.columns(2)
        if b[0].button("Correr pre-mercado: Warren · Peter · Larry", width="stretch"):
            correr([("Warren revisa los fundamentales", ["warren.py", "--lista"]),
                    ("Peter busca señales diarias", ["peter.py"]),
                    ("Larry revisa el trabajo", ["larry.py"])])
        if b[1].button("Correr decisión 10:00: rango de apertura · Larry", width="stretch"):
            correr([("Peter mide el rango de apertura", ["orb.py"]),
                    ("Larry juzga las rupturas", ["larry.py", "--peter", "orb.json", "--out", "larry_orb.json"])])

        lo, lp = load("larry_orb.json"), load("larry.json")
        if lo:
            encabezado("Larry", "veredictos de la decisión de las 10:00", lo)
            tabla_larry(lo)
        if lp:
            encabezado("Larry", "veredictos del pre-mercado", lp)
            tabla_larry(lp)

        pj = load("peter.json")
        if pj:
            encabezado("Peter", "análisis técnico diario", pj)
            fp = []
            for r in pj.get("analisis", []):
                if r.get("error"):
                    fp.append({"Ticker": r["ticker"], "Qué esperar": f"error: {r['error'][:80]}"}); continue
                s = r.get("senal") or {}
                o = s.get("opcion") or {}
                fp.append({"Ticker": r["ticker"], "Precio": r.get("precio"), "Tendencia": r.get("tendencia"),
                           "ADX": r.get("adx"), "RSI": r.get("rsi"), "SMA20": r.get("sma20"), "SMA50": r.get("sma50"),
                           "SMA200": r.get("sma200"), "Máx. 20d": r.get("max_20d"), "Mín. 20d": r.get("min_20d"),
                           "Señal": f"{s['setup']} · {s['estado'].split(' ')[0]}" if s else "—",
                           "Entrada": s.get("entrada"), "Stop": s.get("stop"), "Objetivo": s.get("objetivo"),
                           "Contrato": o.get("contrato") or o.get("error"),
                           "Qué esperar": r.get("que_esperar", "")})
            st.dataframe(pd.DataFrame(fp), hide_index=True, width="stretch")

        w = load("warren.json")
        if w:
            encabezado("Warren", "contexto fundamental", w)
            fw = [{"Ticker": r["ticker"], "Empresa": r.get("empresa"), "Tipo": r.get("tipo"), "Precio": r.get("precio"),
                   "Mín. 52s": r.get("min_52s"), "Máx. 52s": r.get("max_52s"), "Resultados": r.get("earnings"),
                   "P/E": r.get("pe"), "ROCE %": r.get("roce_pct"), "EPS TTM": r.get("eps_ttm"),
                   "Crec. EPS %": r.get("crec_eps_ytd_pct"), "Datos hasta": r.get("datos_hasta"),
                   "Prima CALL Δ0.5": r.get("prima_call_delta05"), "Nota": r.get("nota") or r.get("error")}
                  for r in w.get("lista", [])]
            st.dataframe(pd.DataFrame(fw).dropna(axis=1, how="all"), hide_index=True, width="stretch")

        if not any((lo, lp, pj, w)):
            st.info("Todavía no hay datos de los analistas en esta computadora. Usa los botones de arriba.")
        st.caption("Milton no aparece aquí: se le consulta en el chat antes de cada operación real. "
                   "No es asesoría financiera registrada.")
