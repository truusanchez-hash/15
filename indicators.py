"""
Indicadores tecnicos en Python puro (sin numpy/pandas).

Todas las funciones devuelven series alineadas al indice de entrada; las
posiciones sin datos suficientes son None. EMA/RMA llevan semilla SMA para
aproximarse a ta.ema / ta.rma de TradingView.
"""
from dataclasses import dataclass
from typing import List, Optional, Tuple


@dataclass
class Candle:
    time: int      # epoch ms (inicio de la vela)
    open: float
    high: float
    low: float
    close: float
    volume: float


# ---------- medias ----------

def sma_series(values: List[float], period: int) -> List[Optional[float]]:
    out: List[Optional[float]] = [None] * len(values)
    if period <= 0:
        return out
    s = 0.0
    for i, v in enumerate(values):
        s += v
        if i >= period:
            s -= values[i - period]
        if i >= period - 1:
            out[i] = s / period
    return out


def ema_series(values: List[float], period: int) -> List[Optional[float]]:
    out: List[Optional[float]] = [None] * len(values)
    if period <= 0 or len(values) < period:
        return out
    k = 2.0 / (period + 1.0)
    e = sum(values[:period]) / period
    out[period - 1] = e
    for i in range(period, len(values)):
        e = values[i] * k + e * (1.0 - k)
        out[i] = e
    return out


def rma_series(values: List[float], period: int) -> List[Optional[float]]:
    """Suavizado de Wilder sobre una lista sin None."""
    out: List[Optional[float]] = [None] * len(values)
    if period <= 0 or len(values) < period:
        return out
    s = sum(values[:period]) / period
    out[period - 1] = s
    for i in range(period, len(values)):
        s = (s * (period - 1) + values[i]) / period
        out[i] = s
    return out


# ---------- ATR / RSI / ADX ----------

def true_range(candles: List[Candle], i: int) -> float:
    if i == 0:
        c = candles[0]
        return c.high - c.low
    c0 = candles[i - 1].close
    c = candles[i]
    return max(c.high - c.low, abs(c.high - c0), abs(c.low - c0))


def atr_series(candles: List[Candle], period: int) -> List[Optional[float]]:
    """ATR con RMA (Wilder), alineado al indice de cada vela."""
    n = len(candles)
    out: List[Optional[float]] = [None] * n
    if period <= 0 or n <= period + 1:
        return out
    trs = [true_range(candles, i) for i in range(1, n)]
    first = sum(trs[:period]) / period
    out[period] = first  # trs[period-1] corresponde a la vela index period
    prev = first
    for j in range(period, len(trs)):
        prev = (prev * (period - 1) + trs[j]) / period
        out[j + 1] = prev
    return out


def rsi_series(candles: List[Candle], period: int = 14) -> List[Optional[float]]:
    closes = [c.close for c in candles]
    n = len(closes)
    out: List[Optional[float]] = [None] * n
    if n < period + 1:
        return out
    gains = losses = 0.0
    for i in range(1, period + 1):
        d = closes[i] - closes[i - 1]
        gains += d if d > 0 else 0.0
        losses += -d if d < 0 else 0.0
    avg_gain = gains / period
    avg_loss = losses / period

    def _rsi(g, l):
        if l == 0:
            return 100.0
        rs = g / l
        return 100.0 - 100.0 / (1.0 + rs)

    out[period] = _rsi(avg_gain, avg_loss)
    for i in range(period + 1, n):
        d = closes[i] - closes[i - 1]
        avg_gain = (avg_gain * (period - 1) + (d if d > 0 else 0.0)) / period
        avg_loss = (avg_loss * (period - 1) + (-d if d < 0 else 0.0)) / period
        out[i] = _rsi(avg_gain, avg_loss)
    return out


def adx_series(candles: List[Candle], period: int = 14
               ) -> Tuple[List[Optional[float]], List[float], List[float]]:
    """ADX/DI+/DI- de Wilder. Devuelve (adx, pdi, mdi) alineados a velas."""
    n = len(candles)
    adx: List[Optional[float]] = [None] * n
    dip = [0.0] * n
    dim = [0.0] * n
    if n < 2 * period + 2:
        return adx, dip, dim

    trs: List[float] = []
    pdms: List[float] = []
    mdms: List[float] = []
    for i in range(1, n):
        up = candles[i].high - candles[i - 1].high
        dn = candles[i - 1].low - candles[i].low
        pdms.append(up if (up > dn and up > 0) else 0.0)
        mdms.append(dn if (dn > up and dn > 0) else 0.0)
        trs.append(true_range(candles, i))

    m = len(trs)
    atr_s = sum(trs[:period]) / period
    pdm_s = sum(pdms[:period]) / period
    mdm_s = sum(mdms[:period]) / period

    dxs: List[Tuple[int, float]] = []  # (indice vela, DX)

    def _set_di(atr: float, ap: float, am: float, idx: int) -> None:
        if atr > 0:
            dip[idx] = 100.0 * ap / atr
            dim[idx] = 100.0 * am / atr
        else:
            dip[idx] = dim[idx] = 0.0

    _set_di(atr_s, pdm_s, mdm_s, period)
    if dip[period] + dim[period] > 0:
        dxs.append((period, 100.0 * abs(dip[period] - dim[period]) / (dip[period] + dim[period])))
    for j in range(period, m):
        atr_s = (atr_s * (period - 1) + trs[j]) / period
        pdm_s = (pdm_s * (period - 1) + pdms[j]) / period
        mdm_s = (mdm_s * (period - 1) + mdms[j]) / period
        _set_di(atr_s, pdm_s, mdm_s, j + 1)
        if dip[j + 1] + dim[j + 1] > 0:
            dxs.append((j + 1, 100.0 * abs(dip[j + 1] - dim[j + 1]) / (dip[j + 1] + dim[j + 1])))

    if len(dxs) >= period:
        prev = sum(d for _, d in dxs[:period]) / period
        adx[dxs[period - 1][0]] = prev
        for k in range(period, len(dxs)):
            prev = (prev * (period - 1) + dxs[k][1]) / period
            adx[dxs[k][0]] = prev
    return adx, dip, dim


# ---------- utility ----------

def resample(candles: List[Candle], bucket_ms: int) -> List[Candle]:
    """Agrupa velas consecutivas en buckets de bucket_ms (asume epochs alineados).
    El ultimo bucket puede estar incompleto (la vela en formacion)."""
    if bucket_ms <= 0:
        return list(candles)
    out: List[Candle] = []
    for c in candles:
        start = (c.time // bucket_ms) * bucket_ms
        if out and out[-1].time == start:
            o = out[-1]
            o.high = max(o.high, c.high)
            o.low = min(o.low, c.low)
            o.close = c.close
            o.volume += c.volume
        else:
            out.append(Candle(start, c.open, c.high, c.low, c.close, c.volume))
    return out


def interval_ms(interval: str) -> int:
    """'15m' -> 900000 ms. Soporta m/h/d/w."""
    unit = interval[-1].lower()
    try:
        n = int(interval[:-1])
    except ValueError:
        return 60_000
    mult = {"m": 60, "h": 3600, "d": 86400, "w": 604800}.get(unit, 60)
    return n * mult * 1000