"""
Backtester 15M PRO — misma logica que el scanner (strategy.signal_at).

Simulacion honesta:
  - Senal en el cierre de la vela i  ->  entrada en la APERTURA de la vela
    i+1 con slippage adverso (como en TradingView por defecto).
  - SL/TP se comprueban intrabar con high/low. Si SL y TP se tocan en la
    misma vela, se asume primero el STOP (conservador).
  - TP1 cierra 50% y mueve el stop a breakeven (activo desde la vela
    siguiente). El resto va a TP2 o al stop.
  - Senal contraria -> cierre en la apertura siguiente (FLIP).
  - Comisiones taker sobre nocional de entrada y salida + slippage.
  - Tamano por % de riesgo sobre equity compuesto (como en real).
  - Validacion 70/30 por tiempo: las metricas del tramo final (30%) son las
    que deciden si la estrategia es fiable fuera de muestra.
"""
import logging
import random
from typing import List, Optional

import strategy
from indicators import Candle

log = logging.getLogger("backtest")


def _apply_slip(price: float, direction: str, slip: float) -> float:
    """Slippage adverso: comprar mas caro, vender mas barato."""
    if direction == "buy":
        return price * (1.0 + slip)
    return price * (1.0 - slip)


def run_backtest(candles: List[Candle], p: strategy.StrategyParams,
                 fee: float = 0.0005, slip: float = 0.0005,
                 initial: float = 10000.0, risk_pct: float = 1.0,
                 min_notional: float = 5.0,
                 entry_fee: float = None, entry_slip: float = None) -> dict:
    """Si entry_fee/entry_slip se indican, se aplican solo a la APERTURA de
    la posicion (modo maker: comision menor y sin slippage de entrada)."""
    entry_fee = fee if entry_fee is None else entry_fee
    entry_slip = slip if entry_slip is None else entry_slip
    ctx = strategy.compute_context(candles, p)
    n = len(candles)
    warmup = max(p.ema_slow, p.atr_ref, 30) + 10
    equity = float(initial)
    peak = equity
    max_dd = 0.0
    fees_total = 0.0
    trades: list = []       # liquidaciones (una posicion puede tener varias)
    round_trips: list = []  # operaciones completas (metricas y Monte Carlo)
    pos: Optional[dict] = None

    def settle(price: float, bar_i: int, reason: str, frac: float = 1.0):
        nonlocal equity, fees_total, pos
        qty = pos["qty"] * frac
        direction = 1.0 if pos["side"] == "LONG" else -1.0
        entry_notional = pos["qty"] * pos["entry"]
        exit_notional = qty * price
        fees = pos.get("fee", fee) * entry_notional * frac + fee * exit_notional
        pnl = qty * (price - pos["entry"]) * direction - fees
        equity += pnl
        fees_total += fees
        r = 0.0
        if pos["risk_unit"] > 0:
            r = (price - pos["entry"]) * direction / pos["risk_unit"]
        pos["rt_pnl"] += pnl
        trades.append({
            "side": pos["side"], "entry": round(pos["entry"], 8),
            "exit": round(price, 8), "qty": round(qty, 8),
            "pnl": round(pnl, 4), "r": round(r, 3), "reason": reason,
            "r_net": round(pnl / (qty * pos["risk_unit"]), 3)
                     if pos["risk_unit"] > 0 and qty > 0 else 0.0,
            "entry_time": pos["time"], "exit_time": candles[bar_i].time,
        })
        rt_done = None
        if frac >= 1.0:
            # operacion completa: consolidar el round-trip
            ru = pos["rt_qty"] * pos["risk_unit"]
            rt_done = {
                "side": pos["side"], "pnl": round(pos["rt_pnl"], 4),
                "r_net": round(pos["rt_pnl"] / ru, 3) if ru > 0 else 0.0,
                "reason": reason, "entry_time": pos["time"],
                "exit_time": candles[bar_i].time,
            }
            pos = None
        else:
            pos["qty"] -= qty
        if rt_done is not None:
            round_trips.append(rt_done)

    for i in range(warmup, n - 1):
        c = candles[i]

        # --- 1) gestionar la posicion abierta en la vela i ---
        if pos:
            if pos["side"] == "LONG":
                if c.low <= pos["stop"]:
                    settle(_apply_slip(pos["stop"], "sell", slip), i, "SL")
                elif not pos["be"] and c.high >= pos["tp1"]:
                    settle(_apply_slip(pos["tp1"], "sell", slip), i, "TP1", 0.5)
                    if pos:
                        pos["stop"] = pos["entry"]
                        pos["be"] = True
                    if pos and c.high >= pos["tp2"]:
                        settle(_apply_slip(pos["tp2"], "sell", slip), i, "TP2")
            else:
                if c.high >= pos["stop"]:
                    settle(_apply_slip(pos["stop"], "buy", slip), i, "SL")
                elif not pos["be"] and c.low <= pos["tp1"]:
                    settle(_apply_slip(pos["tp1"], "buy", slip), i, "TP1", 0.5)
                    if pos:
                        pos["stop"] = pos["entry"]
                        pos["be"] = True
                    if pos and c.low <= pos["tp2"]:
                        settle(_apply_slip(pos["tp2"], "buy", slip), i, "TP2")

        # --- 2) senal en el cierre de la vela i ---
        plan = strategy.signal_at(ctx, i)
        if plan is None:
            peak = max(peak, equity)
            max_dd = max(max_dd, (peak - equity) / peak if peak > 0 else 0.0)
            continue

        if pos and pos["side"] != plan.side:
            # FLIP: cerrar en la apertura siguiente
            nxt = candles[i + 1]
            direction = "sell" if pos["side"] == "LONG" else "buy"
            settle(_apply_slip(nxt.open, direction, slip), i + 1, "FLIP")

        if pos is None:
            nxt = candles[i + 1]
            direction = "buy" if plan.side == "LONG" else "sell"
            entry_fill = _apply_slip(nxt.open, direction, entry_slip)
            stop_dist = abs(plan.entry - plan.stop)
            if stop_dist <= 0:
                continue
            risk_amount = equity * risk_pct / 100.0
            qty = risk_amount / stop_dist
            notional = qty * entry_fill
            if notional < min_notional:
                continue  # operacion demasiado pequena: se descarta
            if plan.side == "LONG":
                stop = entry_fill - stop_dist
                tp1 = entry_fill + p.tp1_r * stop_dist
                tp2 = entry_fill + p.tp2_r * stop_dist
            else:
                stop = entry_fill + stop_dist
                tp1 = entry_fill - p.tp1_r * stop_dist
                tp2 = entry_fill - p.tp2_r * stop_dist
            pos = {
                "side": plan.side, "qty": qty, "entry": entry_fill,
                "stop": stop, "tp1": tp1, "tp2": tp2, "be": False,
                "risk_unit": stop_dist, "time": nxt.time, "fee": entry_fee,
                "rt_pnl": 0.0, "rt_qty": qty,
            }

        peak = max(peak, equity)
        max_dd = max(max_dd, (peak - equity) / peak if peak > 0 else 0.0)

    # cerrar lo que quedara abierto al final
    if pos:
        settle(candles[-1].close, n - 1, "END")

    return {
        "trades": trades,
        "round_trips": round_trips,
        "final_equity": round(equity, 2),
        "max_dd": max_dd,
        "fees": round(fees_total, 2),
        "initial": initial,
    }


def compute_metrics(result: dict) -> dict:
    # Metricas por ROUND-TRIP: una operacion puede tener varias liquidaciones
    # (TP1 parcial + resto). Usar liquidaciones inflaba el numero de trades.
    use = result.get("round_trips")
    if use is None:
        use = result["trades"]
    wins = [t for t in use if t["pnl"] > 0]
    losses = [t for t in use if t["pnl"] <= 0]
    gp = sum(t["pnl"] for t in wins)
    gl = abs(sum(t["pnl"] for t in losses))
    if gl > 0:
        pf = gp / gl
    else:
        pf = float("inf") if gp > 0 else 0.0
    initial = result["initial"]
    final = result["final_equity"]
    return {
        "trades": len(use),
        "wins": len(wins),
        "losses": len(losses),
        "win_rate": round(100.0 * len(wins) / len(use), 1) if use else 0.0,
        "profit_factor": round(pf, 2) if pf != float("inf") else 999.0,
        "avg_r": (round(sum(t.get("r_net", t.get("r", 0.0)) for t in use) / len(use), 3)
                  if use else 0.0),
        "total_pnl": round(final - initial, 2),
        "return_pct": round(100.0 * (final / initial - 1.0), 2),
        "max_dd_pct": round(100.0 * result["max_dd"], 2),
        "fees": result["fees"],
    }


def _print_report(title: str, m: dict):
    print(f"\n=== {title} ===")
    print(f"  Trades:        {m['trades']} ({m['wins']}G / {m['losses']}P)")
    print(f"  Aciertos:      {m['win_rate']}%")
    print(f"  Profit factor: {m['profit_factor']}")
    print(f"  Media R (neta de costes): {m['avg_r']}")
    print(f"  Retorno:       {m['return_pct']}%  (PnL {m['total_pnl']} USDT)")
    print(f"  Caida maxima:  {m['max_dd_pct']}%")
    print(f"  Comisiones:    {m['fees']} USDT")


def monte_carlo(trades: list, n_sims: int = 10000, horizon: int = 100,
                risk_pct: float = 1.0, seed: int = 42) -> Optional[dict]:
    """Bootstrap del R empirico: distribucion del equity tras `horizon` trades.

    Cada simulacion recorre `horizon` trades muestreando (con reemplazo) el R
    observado; el equity crece como  equity *= (1 + risk_pct/100 * R)
    (fixed-fractional). Devuelve percentiles y probabilidades de perdida.
    """
    rs = [t.get("r_net", t.get("r")) for t in trades
          if t.get("r_net", t.get("r")) is not None]
    if len(rs) < 10:
        return None
    rng = random.Random(seed)
    finals = []
    dds = []
    for _ in range(n_sims):
        equity = 1.0
        peak = 1.0
        max_dd = 0.0
        for _ in range(horizon):
            r = rng.choice(rs)
            equity *= 1.0 + risk_pct / 100.0 * r
            if equity <= 0:
                equity = 0.0
                break
            if equity > peak:
                peak = equity
            dd = (peak - equity) / peak
            if dd > max_dd:
                max_dd = dd
        finals.append(equity)
        dds.append(max_dd)
    finals.sort()
    dds.sort()

    def pct(arr, q):
        return arr[min(len(arr) - 1, int(q * len(arr)))]

    n = len(finals)
    return {
        "n_sims": n_sims,
        "horizon": horizon,
        "risk_pct": risk_pct,
        "base_trades": len(rs),
        "mediana_final": round(pct(finals, 0.50), 3),
        "p05_final": round(pct(finals, 0.05), 3),
        "p95_final": round(pct(finals, 0.95), 3),
        "p_perder_20pct": round(100.0 * sum(1 for f in finals if f < 0.8) / n, 1),
        "p_perder_50pct": round(100.0 * sum(1 for f in finals if f < 0.5) / n, 1),
        "p_ganar_50pct": round(100.0 * sum(1 for f in finals if f > 1.5) / n, 1),
        "dd_medio": round(100.0 * pct(dds, 0.50), 1),
        "dd_p95": round(100.0 * pct(dds, 0.95), 1),
    }


def _print_mc(mc: dict):
    print(f"\n=== MONTE CARLO ({mc['n_sims']} sims x {mc['horizon']} trades, "
          f"riesgo {mc['risk_pct']}%/trade, base {mc['base_trades']} R reales) ===")
    print(f"  Equity final (multiplo del inicial): mediana {mc['mediana_final']}  "
          f"p05 {mc['p05_final']}  p95 {mc['p95_final']}")
    print(f"  P(perder >20%) = {mc['p_perder_20pct']}%   "
          f"P(perder >50%) = {mc['p_perder_50pct']}%   "
          f"P(ganar >50%) = {mc['p_ganar_50pct']}%")
    print(f"  Drawdown maxeo: mediana {mc['dd_medio']}%  p95 {mc['dd_p95']}%")


def main():
    import argparse
    import asyncio
    import json
    import sys

    import aiohttp

    from bingx import BingXClient
    from config import cfg
    from indicators import interval_ms
    from scanner import params_from_cfg

    ap = argparse.ArgumentParser(description="Backtest 15M PRO con datos reales de BingX")
    ap.add_argument("--symbol", default="BTC-USDT")
    ap.add_argument("--months", type=int, default=6)
    ap.add_argument("--interval", default=None, help="por defecto CANDLE_INTERVAL")
    ap.add_argument("--json", default=None, help="ruta donde guardar el informe JSON")
    ap.add_argument("--maker", action="store_true",
                    help="entrada maker: comicion MAKER_FEE y sin slippage en apertura")
    ap.add_argument("--mc", action="store_true",
                    help="Monte Carlo bootstrap del R empirico tras el informe")
    args = ap.parse_args()

    interval = args.interval or cfg.INTERVAL
    p = params_from_cfg()
    p.htf_bucket_ms = interval_ms(interval) * cfg.HTF_FACTOR

    async def _download():
        session = aiohttp.ClientSession()
        try:
            client = BingXClient(session)
            return await client.klines_history(args.symbol, interval, args.months)
        finally:
            await session.close()

    print(f"Descargando {args.months} meses de {interval} para {args.symbol}...")
    rows = asyncio.run(_download())
    if len(rows) < 500:
        print("Historial insuficiente para backtestear.")
        sys.exit(1)
    candles = [Candle(**r) for r in rows]
    print(f"Velas descargadas: {len(candles)}")

    kw = {"fee": cfg.TAKER_FEE, "slip": cfg.SLIPPAGE, "risk_pct": cfg.RISK_PCT}
    if args.maker:
        kw["entry_fee"] = cfg.MAKER_FEE
        kw["entry_slip"] = 0.0
        print("Modo MAKER en entradas (comision maker, sin slippage de apertura)")

    full = run_backtest(candles, p, **kw)
    m_full = compute_metrics(full)

    split = int(len(candles) * 0.7)
    is_head = run_backtest(candles[:split], p, **kw)
    oos = run_backtest(candles[split:], p, **kw)
    m_is = compute_metrics(is_head)
    m_oos = compute_metrics(oos)

    print(f"\n######## BACKTEST 15M PRO — {args.symbol} {interval} ########")
    _print_report("TOTAL", m_full)
    _print_report("AJUSTE 70% (in-sample)", m_is)
    _print_report("VALIDACION 30% (fuera de muestra)", m_oos)

    if args.mc:
        mc = monte_carlo(full.get("round_trips") or full["trades"],
                         risk_pct=cfg.RISK_PCT)
        if mc:
            _print_mc(mc)
        else:
            print("\nMonte Carlo omitido: menos de 10 trades con R valido.")

    verdict = m_oos["profit_factor"] > 1.0 and m_oos["trades"] >= 5
    print("\nVEREDICTO:")
    if verdict:
        print("  La estrategia es RENTABLE neta de costes incluso en el 30%")
        print("  fuera de muestra. Aun asi: nada garantiza beneficios futuros.")
    else:
        print("  NO supera la validacion fuera de muestra (PF<=1 o muy pocos")
        print("  trades). El bot NO deberia operarse en real con estos ajustes.")

    if args.json:
        report = {
            "symbol": args.symbol, "interval": interval, "months": args.months,
            "params": p.__dict__, "total": m_full, "in_sample": m_is,
            "oos": m_oos, "verdict": verdict, "trades": full["trades"],
            "round_trips": full["round_trips"],
        }
        with open(args.json, "w", encoding="utf-8") as f:
            json.dump(report, f, ensure_ascii=False, indent=2)
        print(f"\nInforme guardado en {args.json}")


if __name__ == "__main__":
    main()