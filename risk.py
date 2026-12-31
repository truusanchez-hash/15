"""
Gestion de riesgo: tamano de posicion por % de equity arriesgado.

qty = (equity * risk_pct/100) / |entry - stop|
notional = qty * entry

Si el notional resultante es inferior al minimo del exchange se puede usar
un notional de fallback (config), pero eso rompe el riesgo fijo: el scanner
avisa cuando ocurre.
"""
from typing import Tuple

MIN_NOTIONAL_USDT = 5.0  # minimo tipico en perpetuals BingX


def position_size(equity_usdt: float, risk_pct: float, entry: float, stop: float,
                  min_notional: float = MIN_NOTIONAL_USDT) -> Tuple[float, float]:
    """Devuelve (qty, notional_usdt). (0, 0) si los datos son invalidos."""
    stop_dist = abs(entry - stop)
    if equity_usdt <= 0 or risk_pct <= 0 or entry <= 0 or stop_dist <= 0:
        return 0.0, 0.0
    risk_amount = equity_usdt * risk_pct / 100.0
    qty = risk_amount / stop_dist
    notional = qty * entry
    if notional < min_notional:
        # size demasiado pequena para ejecutarse: se devuelve 0 y el llamador
        # decide si usar el fallback.
        return 0.0, notional
    return qty, notional


def leverage_margin(notional_usdt: float, leverage: int) -> float:
    """Margen requerido en USDT para un notional dado."""
    if leverage <= 0:
        return notional_usdt
    return notional_usdt / leverage