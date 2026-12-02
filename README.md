# Simulador Predictivo de Partidos de Futbol (MVP FC Barcelona)

Simulador cuantitativo basado en simulacion de Monte Carlo vectorizada (100.000+ iteraciones en < 1 segundo) para partidos del **FC Barcelona** en LaLiga 2026-27.

## Instalacion

```bash
python -m venv .venv
.venv\Scripts\activate  # Windows
pip install -r requirements.txt
```

## Uso rapido (CLI)

Simular el proximo partido del FC Barcelona (100.000 iteraciones):

```bash
python main.py --rival "Deportivo La Coruna" --visitante --n-sim 100000 --export-md outputs/reporte.md
```

Ejecutar backtest out-of-sample en los ultimos 5 partidos del FC Barcelona:

```bash
python main.py --backtest 5
```

## Uso desde Python / Google Colab Pro

```python
from main import simular_partido
from src.analytics.ev_calculator import evaluar_cuotas

resultados = simular_partido(
    rival="Deportivo La Coruna",
    barca_es_local=False,
    competicion="LaLiga",
    temporada="2627",
    n_simulaciones=100_000,
)

ev = evaluar_cuotas(resultados, {"Total Over 2.5": 1.75, "BTTS Si": 1.85})
```

## Tests

```bash
pytest -v
```
