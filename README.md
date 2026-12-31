# 🤖 BingX 15M PRO — Bot de señales y trading para velas de 15 minutos

Bot en Python para **BingX Perpetuals (USDT-M)** optimizado para el
timeframe de **15 minutos**: escanea todos los pares, detecta señales con
la estrategia **15M PRO**, las puntúa (0–100), envía las mejores a Telegram
con un **plan de trade completo** (entrada, SL, TP1, TP2, tamaño) y —solo si
lo activas— ejecuta órdenes reales con SL/TP preset.

Incluye **backtester honesto** (comisiones + slippage + validación 70/30)
para que verifiques cualquier cambio de parámetros ANTES de arriesgar dinero.

> ## ⚠️ LEE ESTO ANTES DE OPERAR (resultados REALES, no marketing)
>
> **No existe el bot que "nunca pierde".** Esto no es eslogan: lo muestran
> los datos. Se ejecutó el backtester incluido con datos REALES de BingX:
>
> | Muestra | Resultado nete de costes (0.05% taker + 0.05% slippage) |
> |---|---|
> | BTC-USDT 15m, 3 meses, parámetros por defecto | **PF 0.63, −8.6%** (44 ops) |
> | BTC-USDT 15m, 8 variantes de parámetros | **todas negativas** (PF 0.67–0.91 OOS) |
> | BTC-USDT 15m, filtros muy selectivos | sin edge y sin estadística (3–9 ops) |
> | BTC-USDT 1h, 12 meses | in-sample PF 1.92 (+19%) pero **OOS PF 0.07 (−6%)** |
>
> **Conclusión honesta**: en 15m, los costes de ida y vuelta (~0.2%) se comen
> la ventaja bruta de esta familia de estrategias. El bot está construido y
> probado técnicamente (57/57 tests + smoke test contra la API real +
> matemática verificada en `maths.py`), pero **NO actives
> `TRADE_ENABLED=true` basándote en este README**.
>
> Recomendaciones reales:
> 1. Úsalo en **modo señales** (`TRADE_ENABLED=false`, no requiere API keys).
> 2. Ejecuta `python backtest.py --symbol TU_PAR --months 12` y mira el
>    **veredicto OOS**. Si no supera PF > 1 con ≥ 20 ops fuera de muestra,
>    no operes en real con esos parámetros.
> 3. Para reducir costes: entradas con **orden límite (maker 0.02%)** en vez
>    de mercado, y timeframes mayores (1h/4h) donde el coste pesa menos.
> 4. Arriesga como máximo el 1% por trade (`RISK_PCT=1.0`) y usa dinero que
>    puedas perder por completo.

---

## Estructura

```
bingx-15m-pro/
├── main.py          # servidor HTTP (health p/ Railway) + arranca el scanner
├── scan_once.py     # UN ciclo de escaneo completo (todas las monedas) por CLI
├── scanner.py       # escaneo concurrente, estado, límites, Telegram, órdenes
├── strategy.py      # estrategia 15M PRO (señal + filtros + score + plan)
├── learning.py      # aprendizaje: diario, resolución de outcomes, adaptación
├── utbot.py         # UT Bot: trailing ATR (Wilder) + cruces
├── indicators.py    # EMA, SMA, RMA, ATR, RSI, ADX, resample (Python puro)
├── maths.py         # EV, win-rate equilibrio, Kelly, muestras, IC 95%
├── risk.py          # sizing por % de riesgo y margen con leverage
├── backtest.py      # CLI: backtest con costes y validación 70/30
├── bingx.py         # API BingX: pública + firmada (HMAC-SHA256), paginación
├── telegram.py      # envío de mensajes
├── config.py        # configuración por variables de entorno
├── smoke_test.py    # prueba de humo contra la API real
├── INVESTIGACION.md # límites de la API, sweeps y experimentos (datos reales)
├── tests/           # 57 unit tests
├── Dockerfile       # imagen para Railway
├── requirements.txt
└── .env.example     # plantilla de configuración
```

## 🧠 Aprendizaje automático (que aprende de sus errores)

El bot **no necesita que operes** para aprender: con datos públicos de mercado
resuelve qué pasó con cada señal que envió.

1. **Registro**: cada señal enviada queda en un diario (`data/learning.json`)
   con su plan (entrada, SL, TP1, TP2), score, ADX, volumen y hora.
2. **Resolución**: cada `LEARN_RESOLVE_EVERY` ciclos baja las velas del par y
   determina el outcome real: `LOSS_STOP` (−1R), `PARTIAL_TP1` (+0.5R),
   `WIN_TP2` (+1.5R) o `EXPIRED` (mark-to-market). Si SL y TP se tocan en la
   misma vela, gana el STOP (conservador).
3. **Estadísticas**: win rate, avg R y PF globales y por lado, tramo de score
   y hora UTC.
4. **Adaptación conservadora** (con mínimo de muestras y **puerta de
   significancia estadística**: solo adapta si el R medio del grupo es
   distinguible de 0 con IC 95%):
   - avg R global < 0 con ≥20 ops resueltas → sube `MIN_SCORE` +5 (tope 85).
     **Nunca lo baja automáticamente.**
   - Un lado con avg R < 0 (≥15 ops) mientras el otro es positivo → lo
     desactiva y avisa por Telegram.
   - Sugerencias informativas (tramos de score que rinden mejor) sin aplicar.
5. **Resumen diario** por Telegram con win rate, avg R, **IC 95%** y el
   estado de la adaptación.

Cada cambio se notifica por Telegram (🧠) y queda persistido con fecha.

## Escaneo completo bajo demanda

```bash
python scan_once.py                    # un ciclo con TODAS las monedas, top 3
python scan_once.py --top 10           # las 10 mejores
python scan_once.py --min-volume 1000000   # solo pares con >1M USDT/24h
```

Verificado: los 881 contratos USDT de BingX se escanean en **~42 segundos**.

## La estrategia 15M PRO

Por cada vela de 15m **confirmada** (nunca se evalúa la vela en curso):

1. **Señal UT Bot**: cruce del cierre sobre/bajo el trailing stop ATR.
2. **Régimen ADX(14) ≥ 20**: descarta mercados laterales sin dirección.
3. **Volumen ≥ 1.2× SMA(20)**: la vela señal debe tener participación real.
4. **Tendencia 15m**: cierre sobre/bajo EMA200 (filtro duro); la pila
   EMA50/EMA200 completa puntúa más.
5. **TF superior 1h** (resampleada internamente, sin llamadas extra): cierre
   1h vs EMA50(1h) alineado. Sin lookahead: solo buckets 1h ya cerrados.
6. **Score 0–100 ≥ 60**: fuerza breakout (30) + volumen (25) + tendencia (20)
   + TF superior (15) + ADX (10). Solo se envían las `TOP_SIGNALS` mejores.

**Plan de cada señal**: entrada = cierre señal · SL = ∓1.5×ATR(14) (piso 0.3%)
· TP1 = +1R (cierra 50% y mueve el stop a breakeven) · TP2 = +2R.

**Gestión de riesgo** (modo trading): tamaño = 1% del equity / distancia al
stop, máx. 3 posiciones concurrentes, 6 trades/día, cooldown de 8 velas por
par, y órdenes con `presetStopLossPrice`/`presetTakeProfitPrice`.

## Inicio rápido

```bash
cd bingx-15m-pro
pip install -r requirements.txt
copy .env.example .env        # Linux/Mac: cp .env.example .env

# 1) Tests (57/57 deben pasar)
python -m unittest discover -s tests -p "test_*.py" -v

# 2) Smoke test contra la API real (solo datos públicos)
python smoke_test.py BTC-USDT 2

# 3) Matemática del bot (EV, Kelly, muestras necesarias)
python maths.py

# 4) BACKTEST antes de confiar en nada (con maker y Monte Carlo)
python backtest.py --symbol BTC-USDT --months 4 --maker --mc --json informe.json

# 5) Bot en modo señales (no necesita API keys)
python main.py
```

Para probar solo algunos pares: `SYMBOL_FILTER=BTC-USDT,ETH-USDT`.

## Configuración (ver `.env.example`)

| Variable | Default | Qué hace |
|---|---|---|
| `CANDLE_INTERVAL` | `15m` | Timeframe del bot |
| `TRADE_ENABLED` | `false` | `true` = órdenes reales (¡dinero real!) |
| `RISK_PCT` | `1.0` | % del equity arriesgado por trade |
| `MAX_CONCURRENT` | `3` | Posiciones simultáneas máximas |
| `DAILY_MAX_TRADES` | `6` | Trades máximos por día UTC |
| `MIN_SCORE` | `60` | Score mínimo para enviar señal |
| `ADX_MIN` | `20` | Régimen mínimo (25–30 para filtrar más) |
| `SL_ATR` / `TP1_R` / `TP2_R` | `1.5/1/2` | Distancias del plan |
| `MAKER_FEE` | `0.0002` | Comisión maker (backtest `--maker`) |
| `LIMIT_OFFSET_ATR` | `0.1` | Offset de la entrada límite maker sugerida |
| `TOP_SIGNALS` | `3` | Mejores señales por ciclo (0 = todas) |
| `MAX_SYMBOLS` | `0` | 0 = todos; N = top N por volumen 24h |
| `UNIVERSE_MIN_VOLUME_USDT` | `0` | Volumen 24h mínimo del par (0 = sin filtro) |
| `TRADE_HOURS_UTC` | vacío | Horas UTC permitidas (ej. `13,14,15`); vacío = todas |
| `LEARNING_ENABLED` | `true` | Aprendizaje automático (diario + adaptación) |
| `LEARN_RESOLVE_EVERY` | `5` | Resolver outcomes cada N ciclos |
| `LEARN_SUMMARY` | `true` | Resumen diario de aprendizaje por Telegram |

## Despliegue en Railway

1. Sube el CONTENIDO de esta carpeta a la raíz de un repo de GitHub.
2. Railway → New Project → Deploy from GitHub repo (detecta el `Dockerfile`).
3. Variables: al menos `TELEGRAM_BOT_TOKEN` y `TELEGRAM_CHAT_ID`.
4. Monta un Volume en `/data` (`STATE_FILE=/data/state.json` ya viene puesto
   en el Dockerfile) para no perder el estado entre redepliegues.

## Limitaciones conocidas

- El tamaño se redondea a 4 decimales; según el par, BingX puede requerir
  otra precisión (`volUnit`). Si una orden es rechazada por precisión, ajusta
  `bingx.place_market_order`.
- El modo hedge/one-way de tu cuenta afecta a `positionSide`; el bot usa
  `LONG`/`SHORT` (modo hedge, default en perpetuals).
- La EMA del TF superior se calcula resampleando las velas del propio scan
  (aproximación honesta y sin lookahead, pero no idéntica bit a bit al
  gráfico 1h de TradingView).
- El backtester asume que si SL y TP se tocan en la misma vela gana el STOP
  (conservador) y que la entrada es en la apertura siguiente (como
  TradingView por defecto).
- No hay tracking de PnL realizado en real: los límites son de frecuencia
  (diario/concurrentes/cooldown), no de pérdida realizada.
- Los endpoints privados (`account_equity`, `position_size`) son best-effort:
  si BingX cambia el formato, el bot cae al notional de fallback avisando.

## Seguridad

- Nunca subas el `.env` a GitHub (ya está en `.gitignore`).
- API keys solo con permiso de trading, **sin retiros**, idealmente con IP
  whitelist.
- Empieza en modo señales; el modo trading es opcional y bajo tu
  responsabilidad. El trading con apalancamiento puede hacer que pierdas
  todo tu capital.