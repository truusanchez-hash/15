# 🔬 Investigación — 15M PRO (continuación)

Fecha: 31-dic-2026 · Metodología: **todo lo de este documento se ejecutó y
verificó contra la API real de BingX**; nada inventado. Las fuentes web
externas estaban bloqueadas (se lista más abajo); la investigación empírica
con el backtester propio tomó su lugar.

---

## 1. Límites de la API de BingX (verificados por sondeo, dic-2026)

| Hecho | Valor verificado |
|---|---|
| Contratos perpetual USDT activos | **881** (`/swap/v2/quote/contracts`, status=1) |
| Endpoint de tickers masivos | **NO EXISTE** (`allTicker`/`allTickers` v2/v3 → code 100400) |
| Velas por petición `klines` | máx **1000** (pedir 1440 no da error, devuelve 1000) |
| Profundidad de histórico | **~9.000–10.000 velas POR SIMBOLO, sea el TF que sea**: en 15m ≈ 100 días; en 1h ≈ 374 días (8.992 velas verificadas) |
| Comportamiento al pasar del histórico | devuelve **la misma vela de frontera indefinidamente** |

### Bug crítico encontrado y corregido durante la investigación
La primera versión de `klines_history()` paginaba con `endTime` y **entraba
en bucle infinito** al llegar al fondo del histórico (la API repetía la vela
de frontera y el `oldest` nunca bajaba del `cutoff`). Síntoma: procesos colgados
con CPU ~0%. **Fix**: guard `oldest >= prev_oldest → break`. Verificado con
sondeo página a página (16 páginas: 9 con datos, luego frontera repetida).

**Consecuencia práctica**: en 15m solo se pueden backtestar ~100 días con
datos públicos de BingX. Para muestras más largas harían falta otras fuentes
(Binance, DataBazaar, etc.) — decisión pendiente con el usuario.

## 2. Barrido de parámetros (BTC-USDT 15m, datos reales)

Muestra: 3 meses (8.992 velas) · costes reales: taker 0.05% + slippage 0.05%
· entrada en apertura siguiente · SL/TP intrabar con prioridad del STOP.

| score | slATR | tp2R | OPS | win% | PF | ret% | OOS PF | OOS ret% |
|---|---|---|---|---|---|---|---|---|
| 70 | 2.5 | 2.0 | 56 | 48.2 | 0.91 | −1.6 | 0.67 | −2.0 |
| 60 | 2.5 | 2.0 | 58 | 46.6 | 0.80 | −4.0 | 0.67 | −2.0 |
| 70 | 1.5 | 2.0 | 60 | 46.7 | 0.89 | −2.6 | 0.36 | −7.0 |
| 60 | 1.5 | 3.0 | 62 | 43.5 | 0.77 | −5.8 | 0.36 | −7.0 |

(fuente: las 8 combinaciones barridas; las 4 mejores mostradas)

**Filtros más selectivos** (ADX≥30/35, vol≥1.6/2.0, score≥75/80): sin edge y
sin estadística (3–9 operaciones en 3 meses). **Conclusión**: en 15m, con
ejecución taker, ninguna combinación probada es rentable neta de costes.
El avg R bruto llega a ser positivo (+0.30R) pero los ~0.2% de coste por
operación se lo comen todo.

## 3. Experimento de filtro horario (BTC + ETH 15m, ~3.2 meses)

| Hora UTC | BTC PF (OOS) | ETH PF (OOS) |
|---|---|---|
| todas | 0.72 (0.57) | 0.92 (0.40) |
| US 13–20 | 0.47 (0.82) | 0.42 (0.52) |
| EU mañana 7–12 | **8.77 (0.29)** | 1.89 (0.30) |
| Asia 0–5 | 1.16 (15.7, 4 ops) | 1.17 (0.33) |
| sesión completa 7–20 | 0.74 (0.68) | 0.97 (0.40) |

**La trampa de overfitting quedó documentada**: "EU mañana" muestra +33.6%
in-sample en BTC y **colapsa a −1.8% fuera de muestra** (PF 0.29). Asia parece
estable en total (PF ~1.16) pero su OOS tiene 3–4 operaciones (ruido puro).
**Decisión: NO se activa ningún filtro horario por defecto.** La variable
`TRADE_HOURS_UTC` existe para que el usuario la pruebe con sus propios datos,
con la validación 70/30 como criterio.

## 4. Fuentes web externas (intento y resultado)

| Fuente | Resultado |
|---|---|
| tradingview.com/script/…UT-Bot-Alerts | HTTP 404 |
| binance.com Square (post) | bloqueo anti-robot (requiere JavaScript) |
| en.wikipedia.org/wiki/Trailing_stop | HTTP 404 en este entorno |
| stockcharts.com School (ATR) | HTTP 403 |

Las fuentes no cargaron; **no se cita nada de ellas** (regla del proyecto:
sin datos inventados). La investigación empírica de las secciones 2–3 cubre
las preguntas relevantes con datos reales propios.

## 5. Diseño del aprendizaje (por qué es conservador)

Con muestras pequeñas, "aprender" puede ser solo sobreajuste. Reglas del
módulo `learning.py`:

- **Mínimo 20 operaciones resueltas** antes de tocar MIN_SCORE; 15 por lado
  antes de desactivar un lado.
- Solo **sube** MIN_SCORE (+5, tope 85) cuando el avg R global es negativo.
  **Nunca lo baja automáticamente** (eso sería matar la estrategia por mala racha).
- Solo desactiva un lado si es claramente perdedor (avg R < 0) **y** el otro
  es claramente ganador (avg R > 0).
- Los outcomes se resuelven con datos de mercado (no requieren operar):
  STOP primero si SL y TP se tocan en la misma vela (conservador); TP1→BE
  cuenta +0.5R; WIN vía TP2 cuenta +1.5R (el TP1 siempre se golpea antes).
- Todo cambio se notifica por Telegram y queda persistido con fecha.

## 6. Próximos pasos candidatos (pendientes de decisión)

1. **Entradas maker (límite)** en vez de mercado: costes 0.02% en vez de
   0.05%+slippage → ~60% menos de coste por vuelta. Requiere gestión de
   caducidad de órdenes (el `bingx-scanner-bot` antiguo ya tiene ese patrón).
2. **Más histórico**: fuente externa (Binance klines públicos) para validar
   12+ meses en 15m; con los ~100 días de BingX la estadística es limitada.
3. **Walk-forward** en vez de un único 70/30 (ventanas rodantes).
4. Validación multi-símbolo del filtro horario antes de activarlo.

---

# FASE 2 — Investigación web + matemática + mejoras (31-dic-2026)

## 7. Fuentes web que SÍ cargaron (verificadas esta sesión)

| Fuente | Estado | Aporte |
|---|---|---|
| **arXiv API** (export.arxiv.org) | ✅ XML completo | 4 papers (abajo) |
| **Wikipedia: Kelly criterion** | ✅ HTML completo | fórmula y Kelly fraccionado |
| **Wikipedia: Average true range** | ✅ HTML completo | fórmula oficial TR/ATR (confirma nuestra implementación Wilder) |
| tradingview.com/script (UT Bot) | ❌ 404 | — |
| binance.com Square | ❌ anti-robot | — |
| en.wikipedia.org/wiki/Trailing_stop | ❌ 404 en este entorno | — |
| stockcharts.com School | ❌ 403 | — |

### Papers de arXiv relevantes
- **arXiv:2608.27734** (2026) *"What survives honest evaluation? Leakage-safe,
  search-aware assessment of LLM-driven trading strategy discovery"*: el mejor
  Sharpe in-sample **sube con cada intento de parámetros, pero el umbral de
  deflación sube más rápido**. Un oráculo con fuga de datos (Sharpe 35)
  superó los tests de Deflated Sharpe y PBO. Evaluación honesta certificó
  benchmarks pasivos y **rechazó todas** las estrategias descubiertas.
  → Lección aplicada: cada sweep que hacemos exige un listón OOS mayor.
- **arXiv:2608.23808** (2026) *"Equity Strategy Backtesting: Luck or Edge?
  The MinervaScore..."*: calificación de robustez estadística sobre **359.062
  registros de backtest en producción**; cuantifica el tamaño de muestra
  necesario para certificar edges moderados.
- **arXiv:2009.04200** (Petukhina, Reule, Härdle; European Journal of Finance)
  *"Rise of the Machines? Intraday HFT Patterns of Cryptocurrencies"*: los
  patrones intradía de cripto están dominados por algoritmos HFT; la
  predictibilidad intradía es limitada y dependiente del horario.
  → Coherente con nuestro resultado: el filtro horario no dio edge robusto.

## 8. Matemática del bot (módulo `maths.py`, verificada con tests)

**Estructura de resultados** (TP1 50% a +1R con stop a breakeven, resto a
TP2): ganancia bruta máxima G = +1.5R, pérdida D = −1R.

**Coste en R por vuelta**: `coste_R = 2·(fee + slip) / stop_dist%`.
Con stop 1.5×ATR ≈ 0.6% del precio y taker 0.05% + slip 0.05% por pata:
**coste = 0.33R por trade**. La estrategia empieza cada trade con −0.33R.

**Win-rate de equilibrio** `p* = D/(G+D)` y **Kelly** `f* = p − q/b`:

| Escenario (p_win observado 44%) | Coste | p* equilibrio | EV/trade | Kelly lleno |
|---|---|---|---|---|
| Taker, stop 1.5 ATR | 0.33R | **53.3%** | −0.23R | **−20% → no apostar** |
| Maker, stop 1.5 ATR | 0.10R | 44.0% | ≈0 | ≈0 |
| Taker, stop 2.5 ATR | 0.20R | 48.0% | −0.10R | −7.7% |
| **Maker, stop 2.5 ATR** | 0.06R | **42.4%** | **+0.04R** | **+2.8%** (¼ Kelly 0.7%) |

Kelly (Bell Labs, 1956): maximiza el crecimiento logarítmico a largo plazo;
**apostar más de Kelly aumenta el riesgo de ruina**; por error de modelo se
usa Kelly fraccionado (½ o ¼). Con parámetros reales, Kelly lleno es
**negativo en la configuración taker**: la matemática dice "no apostar",
exactamente lo que mostró el backtest.

**Tamaño de muestra** `n = (z·σ/δ)²` con σ_R ≈ 1.2:

| Edge a detectar | Trades necesarios (confianza 95%) |
|---|---|
| 0.5R | 23 |
| 0.3R | 62 |
| 0.2R | 139 |
| 0.1R | **554** |

Con ~40 operaciones por trimestre y símbolo, certificar un edge de 0.1R
exige **pooling de ≥14 símbolos** o varios años. Un backtest típico de 55
trades tiene IC95% ≈ ±0.32R: todo lo menor es ruido.

## 9. Monte Carlo (bootstrap del R empírico, `backtest.py --mc`)

Metodología: 10.000 simulaciones × 100 trades muestreando (con reemplazo)
los R **netos** reales observados; equity fixed-fractional al 1%/trade.

Resultado (BTC-USDT 15m, ~100 días, config maker sl2.5, base 38 R reales):

- Equity final tras 100 trades: **mediana 1.00×**, p05 0.84×, p95 1.21×
- P(perder >20%) = 1.7% · P(perder >50%) = 0% · P(ganar >50%) = 0%
- Drawdown: mediana 10.9%, p95 20.5%

Lectura: con esta distribución (edge ≈ 0), el Monte Carlo dice que a 1% de
riesgo **no te arruinas pero tampoco creces**: el destino típico es quedar
plano tras costes. El apalancamiento no crea edge donde no lo hay.

## 10. Experimento maker + stops anchos (datos reales, métricas round-trip)

BTC-USDT 15m, ~100 días, entrada maker (0.02%, sin slip de apertura):

| Config | OPS | PF | win% | R medio neto | ret% | OOS OPS | OOS PF | OOS ret% |
|---|---|---|---|---|---|---|---|---|
| taker sl1.5 (base) | 43 | 0.69 | 46.5 | −0.177 | −7.7 | 16 | 0.56 | −5.2 |
| maker sl1.5 | 43 | 0.76 | 53.5 | −0.126 | −5.7 | 16 | 0.60 | −4.6 |
| **maker sl2.5 tp2** | 38 | **1.00** | **60.5** | +0.008 | +0.1 | 13 | 0.90 | −0.7 |
| maker sl2.5 tp3 | 38 | 0.89 | 60.5 | −0.044 | −1.9 | 13 | 0.90 | −0.7 |
| maker sl3.0 tp3 | 38 | 0.87 | 57.9 | −0.056 | −2.3 | 13 | 0.85 | −1.0 |

Hallazgos: (a) maker mejora ~0.1-0.2 de PF en todos los casos; (b) stops
más anchos (2.5 ATR) **suben el win-rate** (60.5% por encima del 42.4% de
equilibrio) y llevan la config a break-even in-sample; (c) aun así **OOS
sigue < 1** con 13 operaciones — estadísticamente indistinguible de cero
(SE ≈ 0.33R). **Veredicto: ninguna configuración queda certificada.** La
dirección maker+stop ancho es la más prometida, no una probada.

## 11. Bugs estadísticos encontrados y corregidos en esta fase

1. **`klines_history` en bucle infinito** (fase 1): la API devuelve la misma
   vela de frontera al pasar del histórico. Guard de no-avance (ver §1).
2. **Métricas por liquidación vs round-trip**: una operación con TP1 parcial
   generaba 2 "trades", inflando conteos y sesgando el R medio (aparecía
   "Media R +0.35" con PnL negativo). Corregido: `round_trips` consolidados
   para métricas y Monte Carlo; `r` bruta y `r_net` neta por liquidación.
3. **Monte Carlo sobre R bruta**: bootstrap con R sin costes daba mediana
   optimista 1.39×. Ahora bootstrappea `r_net`.

## 12. Mejoras implementadas en esta fase

- **`maths.py`** (+11 tests): coste en R, win-rate de equilibrio, EV, Kelly
  (lleno y fraccionado), tamaño de muestra, IC 95%, `is_significant()`.
  CLI: `python maths.py`.
- **Puerta de significancia en el aprendizaje**: el bot solo adapta (subir
  MIN_SCORE / desactivar lado) cuando el R medio del grupo es
  **distinguible de 0** (IC 95% no lo cubre). Evita adaptar sobre ruido.
  El resumen diario incluye ahora el IC del R medio.
- **Modo maker en backtest**: `python backtest.py --maker` (comisión
  MAKER_FEE=0.02% y sin slippage en la apertura).
- **Monte Carlo integrado**: `--mc` (percentiles de equity, P(perder X%),
  distribución de drawdowns).
- **Precio límite maker sugerido** en cada señal de Telegram
  (`LIMIT_OFFSET_ATR`): el trader manual entra como maker y recorta ~60%
  el coste por vuelta.
- **Métricas round-trip** corregidas (§11.2).

## 13. Conclusiones de la fase 2

1. La matemática confirma al backtest: con taker y stop 1.5 ATR el EV es
   **−0.23R/trade** y Kelly **negativo** → no es una apuesta racional.
2. Maker + stop 2.5 ATR es el único escenario con EV ≥ 0 teórico (+0.04R)
   y break-even empírico in-sample; **no certificado OOS**.
3. El tamaño de muestra real (38–43 ops/trimestre) impide certificar edges
   < 0.3R. Caminos: pooling multi-símbolo (≥14 pares), más histórico
   externo, o walk-forward.
4. La literatura (PBO/deflated Sharpe) exige desconfiar de cualquier
   resultado tras varios sweeps de parámetros — incluido este documento:
   el 70/30 mitiga, no elimina, la suerte de selección.
5. Recomendación operativa invariable: **modo señales**, riesgo ≤1%, y
   ninguna activación de `TRADE_ENABLED` sin veredicto OOS positivo con
   ≥100 operaciones.