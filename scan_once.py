"""
scan_once.py — ejecuta UN ciclo de escaneo completo (TODAS las monedas de
BingX) y muestra el TOP de senales por consola. No usa Telegram ni trading.

Uso:  python scan_once.py [--top N] [--min-volume USDT] [--symbols A,B]
"""
import argparse
import asyncio
import logging
import time

import aiohttp

from bingx import BingXClient
from config import cfg
from scanner import Scanner


async def run(top: int, min_volume: float, symbols_filter: str):
    session = aiohttp.ClientSession()
    bingx = BingXClient(session)
    scanner = Scanner(session, bingx)
    if min_volume > 0:
        cfg.UNIVERSE_MIN_VOLUME_USDT = min_volume
    if symbols_filter:
        cfg.SYMBOL_FILTER = [s.strip().upper() for s in symbols_filter.split(",")]
    try:
        t0 = time.time()
        print("Escaneando universe BingX...", flush=True)
        candidates = await scanner.collect_candidates()
        elapsed = time.time() - t0
        print(f"Ciclo completo en {elapsed:.0f}s | {len(candidates)} senales candidatas\n")
        if scanner.learning and scanner.learning.adapt.disabled_side:
            print(f"(lado desactivado por aprendizaje: "
                  f"{scanner.learning.adapt.disabled_side})\n")
        top = top if top > 0 else len(candidates)
        if not candidates:
            print("Sin senales este ciclo (los filtros son estrictos a proposito).")
            return
        for rank, cand in enumerate(candidates[:top], start=1):
            p = cand["plan"]
            hora = time.strftime("%H:%M", time.gmtime(p.bar_time / 1000))
            print(f"{'#'+str(rank):>4} {p.side:<5} {cand['symbol']:<16} "
                  f"score={p.score:>5.1f}  entry={p.entry:.6f}  "
                  f"stop={p.stop:.6f}  tp1={p.tp1:.6f}  tp2={p.tp2:.6f}  "
                  f"adx={p.adx:.0f}  vol={p.vol_ratio:.1f}x  velaUTC={hora}")
    finally:
        await session.close()


def main():
    logging.basicConfig(level=logging.WARNING,
                        format="%(asctime)s %(levelname)s [%(name)s] %(message)s")
    ap = argparse.ArgumentParser(description="Un ciclo de escaneo completo")
    ap.add_argument("--top", type=int, default=cfg.TOP_SIGNALS or 10)
    ap.add_argument("--min-volume", type=float, default=0.0,
                    help="volumen 24h minimo en USDT (0 = sin filtro)")
    ap.add_argument("--symbols", default="", help="filtro: BTC-USDT,ETH-USDT")
    args = ap.parse_args()
    asyncio.run(run(args.top, args.min_volume, args.symbols))


if __name__ == "__main__":
    main()