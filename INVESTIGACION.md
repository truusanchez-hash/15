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
   12+ meses en 15m; con los ~100 días de BingX la estadística es limited.
3. **Walk-forward** en vez de un único 70/30 (ventanas rodantes).
4. Validación multi-símbolo del filtro horario antes de activarlo.