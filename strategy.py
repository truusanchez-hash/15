"""
Estrategia 15M PRO — disenada para velas de 15 minutos.

Pipeline por vela CONFIRMADA (sin repintar):
  1. Senal UT Bot: cruce del close sobre/bajo el trailing ATR (parametros
     buy y sell; basta uno).
  2. Regimen: ADX(14) >= ADX_MIN  -> evita mercados laterales/sin direccion.
  3. Volumen: vela senal >= VOL_MIN_RATIO x SMA(20) de volumen.
  4. Tendencia 15m: el close debe estar del lado correcto de la EMA200
     (filtro duro); la pila completa EMA50/EMA200 puntua mas.
  5. Tendencia superior (1h, resampleada SIN llamadas extra a la API):
     cierre 1h vs EMA50(1h). Filtro duro si REQUIRE_HTF=true.
  6. Score 0-100 >= MIN_SCORE:
       fuerza breakout 30 | volumen 25 | tendencia 15m 20 | TF superior 15
       | ADX 10
  7. Plan: entrada = cierre senal; SL = entrada -/+ SL_ATR*ATR(14)
     (piso 0.3% del precio); TP1/TP2 en multiplos de R.

compute_context() hace todo el trabajo pesado en O(n) una sola vez;
signal_at(ctx, i) evalúa la vela i en O(1). Asi el scanner y el backtester
comparten exatamente la misma logica.
"""
from dataclasses import dataclass, field
from typing import Dict, List, Optional

import time

import indicators as ind
import utbot
from indicators import Candle


@dataclass
class StrategyParams:
    # UT Bot
    mult_buy: float = 2.0
    atr_buy: int = 1
    mult_sell: float = 2.0
    atr_sell: int = 1
    # referencias
    atr_ref: int = 14
    rsi_period: int = 14
    adx_period: int = 14
    adx_min: float = 20.0
    ema_fast: int = 50
    ema_slow: int = 200
    htf_ema: int = 50
    htf_bucket_ms: int = 3_600_000      # 1h
    vol_min_ratio: float = 1.2
    min_score: float = 60.0
    # plan
    sl_atr: float = 1.5
    tp1_r: float = 1.0
    tp2_r: float = 2.0
    require_htf: bool = True
    stop_floor_pct: float = 0.003       # distancia minima de stop (0.3%)
    trade_hours: Optional[frozenset] = None  # horas UTC permitidas; None = todas


@dataclass
class TradePlan:
    symbol: str
    side: str                 # LONG | SHORT
    score: float
    entry: float
    stop: float
    tp1: float
    tp2: float
    atr: float
    adx: Optional[float]
    rsi: Optional[float]
    vol_ratio: float
    trail: Optional[float]
    bar_time: int
    trend_15m: str            # "full" | "partial"
    htf_ok: Optional[bool]
    checks: Dict[str, bool] = field(default_factory=dict)

    @property
    def risk_per_unit(self) -> float:
        return abs(self.entry - self.stop)

    def r_multiple(self, price: float) -> float:
        r = self.risk_per_unit
        if r <= 0:
            return 0.0
        direction = 1.0 if self.side == "LONG" else -1.0
        return (price - self.entry) * direction / r


@dataclass
class Context:
    """Series precomputadas (una pasada O(n)) reutilizables vela a vela."""
    candles: List[Candle]
    p: StrategyParams
    atr_ref: List[Optional[float]]
    ema_fast: List[Optional[float]]
    ema_slow: List[Optional[float]]
    rsi: List[Optional[float]]
    vol_ma: List[Optional[float]]
    trail_buy: List[Optional[float]]
    buy_flags: List[bool]       # cruces alcistas con params de compra
    sell_buy: List[bool]        # cruces bajistas con params de compra
    trail_sell: List[Optional[float]]
    sell_flags: List[bool]      # cruces bajistas con params de venta
    buy_sell: List[bool]        # cruces alcistas con params de venta
    adx: List[Optional[float]]
    htf_ema_bar: List[Optional[float]]
    htf_close_bar: List[Optional[float]]


def compute_context(candles: List[Candle], p: StrategyParams) -> Context:
    closes = [c.close for c in candles]
    volumes = [c.volume for c in candles]

    trail_buy, buy_flags, sell_buy = utbot.trailing_series(candles, p.mult_buy, p.atr_buy)
    trail_sell, buy_sell, sell_flags = utbot.trailing_series(candles, p.mult_sell, p.atr_sell)

    adx, _dip, _dim = ind.adx_series(candles, p.adx_period)

    # TF superior sin lookahead: cada vela usa solo los buckets 1h YA cerrados.
    htf = ind.resample(candles, p.htf_bucket_ms)
    htf_ema = ind.ema_series([c.close for c in htf], p.htf_ema)
    htf_ema_bar: List[Optional[float]] = [None] * len(candles)
    htf_close_bar: List[Optional[float]] = [None] * len(candles)
    hi = -1
    for i, c in enumerate(candles):
        bucket_start = (c.time // p.htf_bucket_ms) * p.htf_bucket_ms
        while hi + 1 < len(htf) and htf[hi + 1].time < bucket_start:
            hi += 1
        if hi >= 0:
            htf_close_bar[i] = htf[hi].close
            if htf_ema[hi] is not None:
                htf_ema_bar[i] = htf_ema[hi]

    return Context(
        candles=candles, p=p,
        atr_ref=ind.atr_series(candles, p.atr_ref),
        ema_fast=ind.ema_series(closes, p.ema_fast),
        ema_slow=ind.ema_series(closes, p.ema_slow),
        rsi=ind.rsi_series(candles, p.rsi_period),
        vol_ma=ind.sma_series(volumes, 20),
        trail_buy=trail_buy, buy_flags=buy_flags, sell_buy=sell_buy,
        trail_sell=trail_sell, sell_flags=sell_flags, buy_sell=buy_sell,
        adx=adx, htf_ema_bar=htf_ema_bar, htf_close_bar=htf_close_bar,
    )


def _side_and_trail(ctx: Context, i: int):
    """Lado de la senal en la vela i y trailing correspondiente, o (None, None)."""
    buy = ctx.buy_flags[i] or ctx.buy_sell[i]
    sell = ctx.sell_flags[i] or ctx.sell_buy[i]
    if buy and sell:
        return None, None  # senales contradictorias en la misma vela: se descarta
    if buy:
        trail = ctx.trail_buy[i] if ctx.buy_flags[i] else ctx.trail_sell[i]
        return "LONG", trail
    if sell:
        trail = ctx.trail_sell[i] if ctx.sell_flags[i] else ctx.trail_buy[i]
        return "SHORT", trail
    return None, None


def _score(ctx: Context, i: int, trail: Optional[float], vol_ratio: float,
           trend_full: bool, htf_ok: bool) -> float:
    p = ctx.p
    close = ctx.candles[i].close
    atr = ctx.atr_ref[i]
    score = 0.0

    # 1) Fuerza del breakout (30): distancia close-trailing en unidades de ATR
    if trail is not None and atr and atr > 0:
        dist_atr = abs(close - trail) / atr
        score += 30.0 * min(dist_atr / 3.0, 1.0)

    # 2) Volumen (25): ratio >= 2.5 alcanza el tope
    score += 25.0 * min(vol_ratio / 2.5, 1.0)

    # 3) Tendencia 15m (20): pila completa 20, parcial 10
    score += 20.0 if trend_full else 10.0

    # 4) TF superior alineado (15)
    if htf_ok:
        score += 15.0

    # 5) ADX (10): cuanto por encima del minimo, mejor regimen
    adx = ctx.adx[i]
    if adx is not None:
        score += 10.0 * min(max(adx - p.adx_min, 0.0) / 20.0, 1.0)

    return round(min(score, 100.0), 1)


def signal_at(ctx: Context, i: int) -> Optional[TradePlan]:
    """Evalua la vela i (debe estar CONFIRMADA). Devuelve TradePlan o None."""
    p = ctx.p
    n = len(ctx.candles)
    if i < 0 or i >= n:
        return None
    if ctx.ema_slow[i] is None or ctx.atr_ref[i] is None:
        return None  # warmup insuficiente

    side, trail = _side_and_trail(ctx, i)
    if side is None:
        return None

    c = ctx.candles[i]
    close = c.close
    atr = ctx.atr_ref[i]
    if atr is None or atr <= 0:
        return None

    # -- filtro horario (opcional): solo horas UTC configuradas --
    if p.trade_hours and time.gmtime(c.time / 1000).tm_hour not in p.trade_hours:
        return None

    checks: Dict[str, bool] = {}

    # -- filtro duro: regimen ADX --
    adx = ctx.adx[i]
    checks["adx"] = adx is not None and adx >= p.adx_min
    if not checks["adx"]:
        return None

    # -- filtro duro: volumen relativo --
    vma = ctx.vol_ma[i]
    vol_ratio = (c.volume / vma) if (vma and vma > 0) else 0.0
    checks["volumen"] = vol_ratio >= p.vol_min_ratio
    if not checks["volumen"]:
        return None

    # -- filtro duro: tendencia 15m (close vs EMA lenta) --
    ef = ctx.ema_fast[i]
    es = ctx.ema_slow[i]
    if side == "LONG":
        trend_full = ef is not None and es is not None and close > ef > es
        trend_partial = es is not None and close > es
    else:
        trend_full = ef is not None and es is not None and close < ef < es
        trend_partial = es is not None and close < es
    checks["tendencia_15m"] = trend_partial
    if not trend_partial:
        return None

    # -- filtro TF superior --
    he = ctx.htf_ema_bar[i]
    hc = ctx.htf_close_bar[i]
    htf_ok = he is not None and hc is not None and (
        (side == "LONG" and hc > he) or (side == "SHORT" and hc < he)
    )
    checks["htf"] = htf_ok
    if p.require_htf and not htf_ok:
        return None

    # -- score --
    score = _score(ctx, i, trail, vol_ratio, trend_full, htf_ok)
    checks["score"] = score >= p.min_score
    if score < p.min_score:
        return None

    # -- plan: SL = +/- SL_ATR*ATR (piso stop_floor_pct), TP en multiplos de R --
    dist = max(p.sl_atr * atr, close * p.stop_floor_pct)
    if side == "LONG":
        stop = close - dist
        tp1 = close + p.tp1_r * dist
        tp2 = close + p.tp2_r * dist
    else:
        stop = close + dist
        tp1 = close - p.tp1_r * dist
        tp2 = close - p.tp2_r * dist

    return TradePlan(
        symbol="", side=side, score=score, entry=close, stop=stop,
        tp1=tp1, tp2=tp2, atr=atr, adx=adx, rsi=ctx.rsi[i],
        vol_ratio=round(vol_ratio, 2), trail=trail, bar_time=c.time,
        trend_15m="full" if trend_full else "partial",
        htf_ok=htf_ok, checks=checks,
    )


def evaluate(candles: List[Candle], symbol: str, p: StrategyParams) -> Optional[TradePlan]:
    """Single-shot para el scanner: evalua SOLO la ultima vela confirmada."""
    need = max(p.ema_slow, p.atr_ref, 30) + 10
    if len(candles) < need:
        return None
    ctx = compute_context(candles, p)
    plan = signal_at(ctx, len(candles) - 1)
    if plan is not None:
        plan.symbol = symbol
    return plan