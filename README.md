# VETA — código

Código y manual de VETA, un equipo de análisis de opciones (solo compras de CALL/PUT): **Warren** (fundamental),
**Peter** (técnico y opciones), **Larry** (control y riesgo) y **Milton** (consejero). El manual está en [MESA.md](MESA.md).

Este repositorio es público y **no contiene datos personales**: el capital, el libro de operaciones y el historial viven en una
memoria privada que se carga con `python3 estado.py importar`.

| Archivo | Qué hace |
|---|---|
| `warren.py` | Filtro SEC: P/E, ROCE, EPS normalizado, precio y opciones operables → máx. 10 empresas |
| `peter.py` + `strategy.py` | Tendencia, niveles, señales y contrato de opción con la cadena real |
| `larry.py` | Controles de calidad y veredictos APROBADA / SOLO PAPEL / VETADA |
| `libro.py` | Libro de papel y real: revisar, abrir, registrar, cerrar, rendimiento |
| `backtest.py` | Backtest de las reglas con opciones modeladas, diagnóstico y optimización entrenamiento/prueba |
| `monitor.py` | Cambios intradía que obligan a reunir al equipo |
| `orb_opcion.py` | La regla de las 10:00 con opción modelada y prueba en paralelo de salidas más largas (solo medición) |
| `estado.py` | Exporta/importa la memoria mínima entre sesiones |
| `mesa.sh` | `premercado` · `radar` · `intradia` · `semanal` |

Solo Python estándar. Nunca coloca órdenes. No es asesoría financiera.
