"""
Prueba de humo contra la API REAL de BingX (solo endpoints publicos):
  1. Descarga velas 15m de unos pares y evalua la estrategia (sin senal es OK).
  2. Descarga historial paginado y ejecuta el backtester con metricas.

Uso:  python smoke_test.py [symbol] [months]
"""
import asyncio
import sys
import time

import aiohttp

from bingx import BingXClient
from indicators import Candle, interval_ms
from scanner import params_from_cfg
import backtest
from config import cfg


async def main():
    symbol = sys.argv[1] if len(sys.argv) > 1 else "BTC-USDT"
    months = int(sys.argv[2]) if len(sys.argv) > 2 else 2

    session = aiohttp.ClientSession()
    client = BingXClient(session)
    try:
        # 1) velas recientes + evaluacion single-shot
        rows = await client.klines(symbol, cfg.INTERVAL, cfg.KLINE_LIMIT)
        print(f"{symbol}: {len(rows)} velas {cfg.INTERVAL} descargadas")
        if not rows:
            print("SIN DATOS: la API no devolvio velas.")
            return 1
        now_ms = int(time.time() * 1000)
        iv = interval_ms(cfg.INTERVAL)
        confirmed = rows[:-1] if rows[-1]["time"] + iv > now_ms else rows
        candles = [Candle(**k) for k in confirmed]
        p = params_from_cfg()
        p.htf_bucket_ms = iv * cfg.HTF_FACTOR
        plan = strategy_evaluate(candles, symbol, p)
        if plan:
            print(f"Senal actual: {plan.side} {symbol} score={plan.score} "
                  f"entry={plan.entry} stop={plan.stop} tp2={plan.tp2}")
        else:
            print("Sin senal en la ultima vela confirmada (normal la mayoria del tiempo).")

        # 2) historial + backtest
        print(f"Descargando historial ({months} meses, paginado)...")
        hist = await client.klines_history(symbol, cfg.INTERVAL, months)
        print(f"Historial: {len(hist)} velas")
        if len(hist) < 500:
            print("Historial insuficiente para backtest.")
            return 1
        hcandles = [Candle(**r) for r in hist]
        result = backtest.run_backtest(hcandles, p, fee=cfg.TAKER_FEE,
                                       slip=cfg.SLIPPAGE, risk_pct=cfg.RISK_PCT)
        m = backtest.compute_metrics(result)
        print("\n=== BACKTEST SMOKE ===")
        for k, v in m.items():
            print(f"  {k}: {v}")
        print("SMOKE_OK")
        return 0
    finally:
        await session.close()


def strategy_evaluate(candles, symbol, p):
    import strategy
    return strategy.evaluate(candles, symbol, p)


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))