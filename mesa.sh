#!/usr/bin/env bash
# Orquestador de la mesa. Uso: ./mesa.sh premercado | intradia | semanal
set -u
cd "$(dirname "$0")"
modo="${1:-premercado}"
case "$modo" in
  premercado)
    if python3 -c "import json,sys;sys.exit(0 if json.load(open('state/config.json')).get('universo') else 1)" 2>/dev/null; then
      python3 warren.py --lista || echo "WARREN_FALLO"
    else
      python3 warren.py   || echo "WARREN_FALLO"
    fi
    python3 peter.py    || echo "PETER_FALLO"
    python3 libro.py revisar     || echo "LIBRO_FALLO"
    python3 libro.py rendimiento > /dev/null || true
    python3 larry.py > /dev/null || echo "LARRY_FALLO"
    ;;
  decision)
    # 10:00 — Peter: rango de apertura en CALL y PUT con backtest; Larry; el libro abre en papel lo activado
    python3 orb.py || echo "ORB_FALLO"
    python3 larry.py --peter orb.json --out larry_orb.json > /dev/null || echo "LARRY_FALLO"
    python3 - <<'PY'
import json, subprocess
from common import load
orb = load("orb.json", {}) or {}; ly = {i["ticker"]: i for i in (load("larry_orb.json", {}) or {}).get("ideas", [])}
for r in orb.get("analisis", []):
    s = r.get("senal")
    if s and s.get("estado", "").startswith("ACTIVADA") and ly.get(r["ticker"], {}).get("veredicto") != "VETADA":
        out = subprocess.run(["python3", "libro.py", "abrir", "--ticker", r["ticker"], "--archivo", "orb.json"], capture_output=True, text=True)
        print(r["ticker"], (out.stdout or out.stderr).strip().splitlines()[-1] if (out.stdout or out.stderr).strip() else "")
PY
    # Setup de TENDENCIA (18 dic, solo papel): universo + QQQ/SPY + líderes del escáner (variable TEND_EXTRA)
    python3 tendencia.py hoy ${TEND_EXTRA:+--extra "$TEND_EXTRA"} || echo "TENDENCIA_FALLO"
    python3 - <<'PY'
import subprocess
from common import load
for r in (load("tendencia.json", {}) or {}).get("analisis", []):
    s = r.get("senal")
    if s and s.get("estado", "").startswith("ACTIVADA"):
        out = subprocess.run(["python3", "libro.py", "abrir", "--ticker", r["ticker"], "--archivo", "tendencia.json"], capture_output=True, text=True)
        print("TEND", r["ticker"], (out.stdout or out.stderr).strip().splitlines()[-1] if (out.stdout or out.stderr).strip() else "")
PY
    python3 libro.py rendimiento > /dev/null
    # Fase 1: Time Machine propia, igual para CALL y PUT (state/simulador.json)
    python3 simulador.py --orb || echo "SIMULADOR_FALLO"
    # Fase 2: volumen, VWAP y Volume Profile — SOLO INFORMATIVO (state/volumen.json)
    python3 volumen.py hoy > /dev/null || echo "VOLUMEN_FALLO"
    ;;
  radar)
    # uso: ./mesa.sh radar T1,T2,...  (tickers del escáner del plugin)
    python3 peter.py --tickers "$2" --out peter_radar.json --origen Radar || echo "PETER_FALLO"
    python3 larry.py --peter peter_radar.json --out larry_radar.json > /dev/null || echo "LARRY_FALLO"
    ;;
  intradia)
    python3 peter.py > /dev/null 2>&1 || echo "PETER_FALLO"
    RAD=$(python3 estado.py radar); [ -n "$RAD" ] && { python3 peter.py --tickers "$RAD" --out peter_radar.json --origen Radar > /dev/null 2>&1 || echo "PETER_RADAR_FALLO"; }
    python3 libro.py revisar || echo "LIBRO_FALLO"
    python3 -c "import json,sys;sys.exit(0 if json.load(open('state/config.json')).get('universo') else 1)" 2>/dev/null && { python3 orb.py > /dev/null 2>&1 || echo "ORB_FALLO"; python3 simulador.py --orb > /dev/null 2>&1 || echo "SIMULADOR_FALLO"; }
    # setup de TENDENCIA: un disparador puede activarse durante el día (solo papel)
    python3 tendencia.py hoy ${TEND_EXTRA:+--extra "$TEND_EXTRA"} > /dev/null 2>&1 && python3 - <<'PY'
import subprocess
from common import load
for r in (load("tendencia.json", {}) or {}).get("analisis", []):
    s = r.get("senal")
    if s and s.get("estado", "").startswith("ACTIVADA"):
        out = subprocess.run(["python3", "libro.py", "abrir", "--ticker", r["ticker"], "--archivo", "tendencia.json"], capture_output=True, text=True)
        print("TEND", r["ticker"], (out.stdout or out.stderr).strip().splitlines()[-1] if (out.stdout or out.stderr).strip() else "")
PY
    python3 monitor.py       || echo "MONITOR_FALLO"
    ;;
  semanal)
    UNI=$(python3 -c "import json;print(','.join(json.load(open('state/config.json')).get('universo',[])))" 2>/dev/null)
    [ -n "$UNI" ] && BTW="--tickers $UNI" || { python3 warren.py > /dev/null 2>&1; BTW="--universo warren"; }
    python3 backtest.py $BTW --optimizar > state/bt_warren.txt 2>&1; cp state/backtest.json state/backtest_warren.json
    python3 backtest.py --universo amplio --optimizar > state/bt_amplio.txt 2>&1; cp state/backtest.json state/backtest_amplio.json
    python3 libro.py rendimiento > /dev/null
    python3 larry.py > /dev/null
    # Fase 1: estado APTO / SOLO PAPEL recalculado con la misma regla para CALL y PUT
    python3 strategy.py estados > state/estados.txt 2>&1 || echo "ESTADOS_FALLO"
    # Fase 2: ¿mejoran los filtros de volumen la regla de las 10:00? (universo + muestra amplia, con prueba fuera de muestra)
    # 18 dic: setup de TENDENCIA (2 años, entrenamiento/prueba) y régimen de mercado
    python3 tendencia.py backtest --tickers "$UNI,QQQ,SPY,AAPL,MSFT,AMZN,META,TSLA,AMD,AVGO,GOOGL,JPM,XLF" > state/tendencia_bt.txt 2>&1 || echo "TENDENCIA_FALLO"
    python3 regimen.py > state/regimen.txt 2>&1 || true
    python3 volumen.py backtest --tickers "$UNI,SPY,QQQ,AAPL,MSFT,AMZN,META,TSLA,AMD,BAC,INTC,SLV,XLF,TLT,MARA,SMCI,UBER,T,PFE,GDX,EEM,AVGO,TQQQ" > state/volumen_bt.txt 2>&1 || echo "VOLUMEN_FALLO"
    # 19 dic: la regla de las 10:00 con opción modelada (3 metas) y salidas más largas en paralelo — SOLO MEDICIÓN
    python3 orb_opcion.py ${UNI:+--tickers "$UNI"} --muestra "SPY,QQQ,AAPL,MSFT,AMZN,META,TSLA,AMD,BAC,INTC,SLV,XLF,TLT,MARA,SMCI,UBER,T,PFE,GDX,EEM,AVGO,TQQQ" > state/orb_opcion.txt 2>&1 || echo "ORB_OPCION_FALLO"
    ;;
  *) echo "modo desconocido: $modo"; exit 1;;
esac
echo "LISTO $modo"
