"""
UT Bot portado a Python: trailing stop ATR (Wilder) + cruces.

- trailing_series() devuelve arrays por vela (trail, cruces buy/sell) para
  poder backtestear en una sola pasada O(n).
- scan_signals() conserva la API clasica (evalua solo la ultima vela).

Logica identica al UT Bot de TradingView / al proyecto bingx-utbot:
  - ATR(periodo) con suavizado Wilder.
  - Trailing: close -/+ mult*ATR que solo se mueve a favor.
  - Cruce: el close atraviesa el trailing de la vela anterior.
"""
from typing import List, Optional, Tuple

from indicators import Candle, atr_series


def trailing_series(candles: List[Candle], mult: float, atr_period: int
                    ) -> Tuple[List[Optional[float]], List[bool], List[bool]]:
    n = len(candles)
    trails: List[Optional[float]] = [None] * n
    buys = [False] * n
    sells = [False] * n
    if mult <= 0 or atr_period <= 0 or n < atr_period + 3:
        return trails, buys, sells

    atrs = atr_series(candles, atr_period)
    prev_trail: Optional[float] = None
    prev_src: Optional[float] = None
    trail: Optional[float] = None

    for i in range(n):
        a = atrs[i]
        if a is None:
            continue
        src = candles[i].close
        nloss = mult * a

        if prev_trail is None:
            trail = src - nloss
        else:
            buys[i] = src > trail and prev_src is not None and prev_src <= prev_trail
            sells[i] = trail > src and prev_src is not None and prev_src >= prev_trail

            if src > prev_trail and prev_src is not None and prev_src > prev_trail:
                trail = max(prev_trail, src - nloss)
            elif src < prev_trail and prev_src is not None and prev_src < prev_trail:
                trail = min(prev_trail, src + nloss)
            else:
                trail = (src - nloss) if src > prev_trail else (src + nloss)

        trails[i] = trail
        prev_trail = trail
        prev_src = src

    return trails, buys, sells


def scan_signals(candles: List[Candle], mult: float, atr_period: int
                 ) -> Tuple[bool, bool, Optional[float]]:
    """API clasica: (buy, sell, trailing) evaluados SOLO en la ultima vela."""
    trails, buys, sells = trailing_series(candles, mult, atr_period)
    if trails[-1] is None:
        return False, False, None
    last_close = candles[-1].close
    buy = bool(buys[-1] and last_close > trails[-1])
    sell = bool(sells[-1] and last_close < trails[-1])
    return buy, sell, trails[-1]