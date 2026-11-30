#!/usr/bin/env bash
# Orquestador de la mesa. Uso: ./mesa.sh premercado | intradia | semanal
set -u
cd "$(dirname "$0")"
modo="${1:-premercado}"
case "$modo" in
  premercado)
    python3 warren.py   || echo "WARREN_FALLO"
    python3 peter.py    || echo "PETER_FALLO"
    python3 libro.py revisar     || echo "LIBRO_FALLO"
    python3 libro.py rendimiento > /dev/null || true
    python3 larry.py > /dev/null || echo "LARRY_FALLO"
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
    python3 monitor.py       || echo "MONITOR_FALLO"
    ;;
  semanal)
    [ -n "$(python3 -c 'import json;print(json.load(open("state/warren.json")).get("lista",[{}])[0].get("pe",""))' 2>/dev/null)" ] || python3 warren.py > /dev/null 2>&1
    python3 backtest.py --universo warren --optimizar > state/bt_warren.txt 2>&1; cp state/backtest.json state/backtest_warren.json
    python3 backtest.py --universo amplio --optimizar > state/bt_amplio.txt 2>&1; cp state/backtest.json state/backtest_amplio.json
    python3 libro.py rendimiento > /dev/null
    python3 larry.py > /dev/null
    ;;
  *) echo "modo desconocido: $modo"; exit 1;;
esac
echo "LISTO $modo"
