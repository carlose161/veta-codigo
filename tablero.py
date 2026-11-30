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

from common import daily_bars, indicators, load, now_ny
from strategy import P
import orb, libro, estado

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
tab_hoy, tab_graf, tab_pos, tab_rend = st.tabs(["Hoy", "Gráficos", "Posiciones", "Rendimiento"])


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
