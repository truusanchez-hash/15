"""
Scanner 15M PRO:
  1. Lista los pares swap USDT de BingX (todos o top-N por volumen).
  2. Evalua CADA par en paralelo (semaphore) con la estrategia 15M PRO sobre
     velas 15m CONFIRMADAS (la vela en curso se descarta siempre).
  3. Filtra por estado: senal no repetida por vela, cooldown por par,
     tope diario de trades y tope de posiciones concurrentes (modo trading).
  4. Rankea por score y envia solo las TOP_SIGNALS mejores a Telegram con
     plan completo (entrada, SL, TP1, TP2, tamano sugerido).
  5. Si TRADE_ENABLED=true y hay API keys, ejecuta orden a mercado con
     SL/TP preset y tamano por % de riesgo sobre el equity real.
  6. Persiste estado en JSON (simbolo -> pos/last_signal_bar/cooldown).
"""
import asyncio
import json
import logging
import os
import time
from datetime import datetime, timezone

import aiohttp

import learning
import risk
import strategy
import telegram
from bingx import BingXClient, BingXError
from config import cfg
from indicators import Candle, interval_ms

log = logging.getLogger("scanner")


def _parse_hours(spec: str):
    """'13,14,15' -> frozenset({13,14,15}); vacio -> None (todas las horas)."""
    hours = {int(x) for x in spec.split(",") if x.strip().isdigit()}
    return frozenset(hours) if hours else None


def params_from_cfg() -> strategy.StrategyParams:
    """Construye StrategyParams desde la configuracion (15m por defecto)."""
    iv_ms = interval_ms(cfg.INTERVAL)
    return strategy.StrategyParams(
        mult_buy=cfg.UT_MULT_BUY, atr_buy=cfg.UT_ATR_BUY,
        mult_sell=cfg.UT_MULT_SELL, atr_sell=cfg.UT_ATR_SELL,
        atr_ref=cfg.ATR_REF, rsi_period=cfg.RSI_PERIOD,
        adx_period=cfg.ADX_PERIOD, adx_min=cfg.ADX_MIN,
        ema_fast=cfg.EMA_FAST, ema_slow=cfg.EMA_SLOW,
        htf_ema=cfg.HTF_EMA, htf_bucket_ms=iv_ms * cfg.HTF_FACTOR,
        vol_min_ratio=cfg.VOL_MIN_RATIO, min_score=cfg.MIN_SCORE,
        sl_atr=cfg.SL_ATR, tp1_r=cfg.TP1_R, tp2_r=cfg.TP2_R,
        require_htf=cfg.REQUIRE_HTF,
        trade_hours=_parse_hours(cfg.TRADE_HOURS_UTC),
    )


class Scanner:
    def __init__(self, session: aiohttp.ClientSession, bingx: BingXClient):
        self.session = session
        self.bingx = bingx
        self.params = params_from_cfg()
        self.state: dict = self._load_state()
        self._cycle_count = 0
        self._sem = asyncio.Semaphore(max(1, cfg.CONCURRENCY))
        # aprendizaje: diario de senales + adaptacion conservadora
        self.learning = None
        if cfg.LEARNING_ENABLED:
            self.learning = learning.Learning(cfg.LEARNING_FILE, cfg.MIN_SCORE)
            self.params.min_score = self.learning.effective_min_score()
            if self.learning.adapt.disabled_side:
                log.warning("Aprendizaje: lado %s desactivado",
                            self.learning.adapt.disabled_side)
        self._vol_cache = None
        self._vol_cache_ts = 0.0

    # ---------- estado ----------
    def _load_state(self) -> dict:
        try:
            with open(cfg.STATE_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
                if isinstance(data, dict):
                    return data
        except (OSError, ValueError):
            pass
        return {}

    def _save_state(self):
        try:
            os.makedirs(os.path.dirname(cfg.STATE_FILE) or ".", exist_ok=True)
            with open(cfg.STATE_FILE, "w", encoding="utf-8") as f:
                json.dump(self.state, f)
        except OSError as e:
            log.warning("No se pudo guardar estado: %s", e)

    def _today(self) -> str:
        return datetime.now(timezone.utc).strftime("%Y-%m-%d")

    def _daily_count(self) -> int:
        meta = self.state.get("_daily") or {}
        if meta.get("date") != self._today():
            return 0
        return int(meta.get("trades") or 0)

    def _bump_daily(self):
        self.state["_daily"] = {"date": self._today(),
                               "trades": self._daily_count() + 1}

    def _open_positions(self) -> int:
        """Posiciones abiertas registradas (modo trading)."""
        return sum(
            1 for k, v in self.state.items()
            if not k.startswith("_") and isinstance(v, dict) and v.get("pos")
        )

    # ---------- ciclo ----------
    async def run_forever(self):
        log.info(
            "Scanner 15M PRO | tf=%s | TRADE_ENABLED=%s | MAX_SYMBOLS=%s | "
            "TOP_SIGNALS=%s | MIN_SCORE=%s",
            cfg.INTERVAL, cfg.TRADE_ENABLED, cfg.MAX_SYMBOLS or "todos",
            cfg.TOP_SIGNALS or "todas", cfg.MIN_SCORE,
        )
        while True:
            try:
                await self.scan_cycle()
                await self.learning_step()
            except Exception as e:  # noqa: BLE001
                log.exception("Error en ciclo de escaneo: %s", e)
            await asyncio.sleep(cfg.SCAN_INTERVAL_SEC)

    async def learning_step(self):
        """Resuelve outcomes de senales enviadas, adapta parametros y envia
        el resumen diario por Telegram."""
        if not self.learning:
            return
        if (cfg.LEARN_RESOLVE_EVERY > 0
                and self._cycle_count % cfg.LEARN_RESOLVE_EVERY == 0):
            try:
                await self.learning.resolve_pending(self.bingx, cfg.INTERVAL)
                for ch in self.learning.adapt_now():
                    log.info("APRENDIZAJE: %s", ch)
                    await telegram.send_text(
                        self.session, f"🧠 <b>Aprendizaje 15M PRO</b>\n{ch}")
            except Exception as e:  # noqa: BLE001
                log.warning("learning: %s", e)
        if cfg.LEARN_SUMMARY:
            today = self._today()
            if (self.learning.adapt.last_summary_date != today
                    and self.learning.records):
                self.learning.mark_summary_sent(today)
                await telegram.send_text(self.session,
                                         self.learning.summary_text())

    async def scan_cycle(self):
        self._cycle_count += 1
        candidates = await self.collect_candidates()

        # aprendizaje: aplicar MIN_SCORE adaptado y lado desactivado
        if self.learning:
            self.params.min_score = self.learning.effective_min_score()
            candidates = [c for c in candidates
                          if self.learning.side_allowed(c["plan"].side)]

        log.info("Ciclo #%d | %d senales candidatas", self._cycle_count,
                 len(candidates))

        # limites globales
        if cfg.TRADE_ENABLED and cfg.MAX_CONCURRENT > 0:
            open_n = self._open_positions()
            if open_n >= cfg.MAX_CONCURRENT:
                log.info("Maximo de posiciones concurrentes (%d): sin envios.",
                         open_n)
                self._save_state()
                return
        if cfg.DAILY_MAX_TRADES > 0 and self._daily_count() >= cfg.DAILY_MAX_TRADES:
            log.info("Tope diario de trades alcanzado (%d).", cfg.DAILY_MAX_TRADES)
            self._save_state()
            return

        if not candidates:
            self._save_state()
            return

        top = candidates if cfg.TOP_SIGNALS <= 0 else candidates[: cfg.TOP_SIGNALS]
        skipped = len(candidates) - len(top)
        if skipped > 0:
            log.info("Top %d seleccionadas; %d descartadas (peor score: %.1f)",
                     len(top), skipped, top[-1]["score"])

        for rank, cand in enumerate(top, start=1):
            await self._dispatch(cand, rank)

        self._save_state()

    # ---------- evaluacion ----------
    async def collect_candidates(self) -> list:
        symbols = await self.bingx.swap_usdt_symbols(top_n=cfg.MAX_SYMBOLS)
        if cfg.SYMBOL_FILTER:
            symbols = [s for s in symbols if s in cfg.SYMBOL_FILTER]
        if cfg.UNIVERSE_MIN_VOLUME_USDT > 0:
            symbols = await self._filter_by_volume(symbols)

        async def _one(symbol: str):
            async with self._sem:
                try:
                    return await self._evaluate_symbol(symbol)
                except BingXError as e:
                    log.debug("%s: error API %s", symbol, e)
                except Exception as e:  # noqa: BLE001
                    log.warning("%s: error %s", symbol, e)
                return None

        results = await asyncio.gather(*(_one(s) for s in symbols))
        candidates = [r for r in results if r is not None]
        candidates.sort(key=lambda c: c["score"], reverse=True)
        return candidates

    async def _filter_by_volume(self, symbols: list) -> list:
        """Filtro de universo por volumen 24h (tickers por simbolo, cache 6h).
        BingX no tiene endpoint de tickers masivos (verificado: code 100400),
        por eso se consulta par a par una sola vez cada 6 horas."""
        now = time.time()
        if self._vol_cache is None or now - self._vol_cache_ts > 6 * 3600:
            cache: dict = {}
            for sym in symbols:
                try:
                    t = await self.bingx.ticker(sym)
                    cache[sym] = float(t.get("quoteVolume") or 0)
                except Exception:  # noqa: BLE001
                    cache[sym] = 0.0
            self._vol_cache = cache
            self._vol_cache_ts = now
            log.info("Volumen 24h cacheado para %d simbolos", len(cache))
        kept = [s for s in symbols
                if self._vol_cache.get(s, 0.0) >= cfg.UNIVERSE_MIN_VOLUME_USDT]
        log.info("Filtro universo: %d/%d simbolos con volumen >= %.0f USDT",
                 len(kept), len(symbols), cfg.UNIVERSE_MIN_VOLUME_USDT)
        return kept

    async def _evaluate_symbol(self, symbol: str):
        """Devuelve candidata {symbol, score, plan...} o None. Solo lectura."""
        raw = await self.bingx.klines(symbol, cfg.INTERVAL, cfg.KLINE_LIMIT)
        if len(raw) < 30:
            return None
        # descartar la vela en curso (BingX incluye la vela sin confirmar)
        now_ms = int(time.time() * 1000)
        iv = interval_ms(cfg.INTERVAL)
        confirmed = raw[:-1] if raw[-1]["time"] + iv > now_ms else raw
        if len(confirmed) < 30:
            return None

        candles = [Candle(**k) for k in confirmed]
        plan = strategy.evaluate(candles, symbol, self.params)
        if plan is None:
            return None

        st = self.state.get(symbol) or {}
        last_bar = int(st.get("last_signal_bar") or 0)
        if plan.bar_time <= last_bar:
            return None  # senal de esta vela ya procesada
        cooldown_until = int(st.get("cooldown_until") or 0)
        if plan.bar_time < cooldown_until:
            return None  # par en enfriamiento
        return {"symbol": symbol, "score": plan.score, "plan": plan}

    # ---------- despacho ----------
    async def _dispatch(self, cand: dict, rank: int):
        symbol = cand["symbol"]
        plan: strategy.TradePlan = cand["plan"]

        st = self.state.setdefault(symbol, {"pos": 0, "last_signal_bar": 0,
                                            "cooldown_until": 0})
        if plan.bar_time <= int(st.get("last_signal_bar") or 0):
            return  # ya procesada
        st["last_signal_bar"] = plan.bar_time
        st["cooldown_until"] = (plan.bar_time
                                + cfg.SYMBOL_COOLDOWN_BARS * interval_ms(cfg.INTERVAL))
        if cfg.TRADE_ENABLED:
            st["pos"] = 1 if plan.side == "LONG" else -1
        self._bump_daily()
        if self.learning:
            self.learning.record(plan, symbol)

        msg = self._format_message(plan, rank)
        await telegram.send_text(self.session, msg)
        log.info("ENVIADA top %d | %s %s | score %.1f", rank, symbol, plan.side,
                 plan.score)

        if cfg.TRADE_ENABLED and self.bingx.api_key:
            await self._execute_trade(symbol, plan)

    def _format_message(self, plan: strategy.TradePlan, rank: int) -> str:
        medal = {1: "🥇", 2: "🥈", 3: "🥉"}.get(rank, "🏅")
        arrow = "🟢" if plan.side == "LONG" else "🔴"
        trend = {"full": "✔ pila EMA", "partial": "~ solo EMA200"}.get(plan.trend_15m, "?")
        htf = "✔" if plan.htf_ok else ("✘" if plan.htf_ok is False else "n/d")
        rsi = f"{plan.rsi:.1f}" if plan.rsi is not None else "n/d"
        adx = f"{plan.adx:.1f}" if plan.adx is not None else "n/d"
        hora = time.strftime("%Y-%m-%d %H:%M", time.gmtime(plan.bar_time / 1000))
        rr = plan.r_multiple(plan.tp2)
        limit = (plan.entry - cfg.LIMIT_OFFSET_ATR * plan.atr
                 if plan.side == "LONG"
                 else plan.entry + cfg.LIMIT_OFFSET_ATR * plan.atr)
        lines = [
            f"{medal} <b>TOP {rank} — 15M PRO {arrow} {plan.side}</b> — {plan.symbol}",
            f"Score: <b>{plan.score:.1f}</b>/100 (min {cfg.MIN_SCORE:.0f})",
            f"Timeframe: {cfg.INTERVAL} | vela {hora} UTC",
            "",
            f"Entrada: <code>{plan.entry:.6f}</code>",
            f"Limit maker sugerida: <code>{limit:.6f}</code> "
            f"(recorta ~60% el coste por vuelta)",
            f"Stop Loss: <code>{plan.stop:.6f}</code> ({-plan.r_multiple(plan.stop):.2f}R)",
            f"TP1: <code>{plan.tp1:.6f}</code> (+{plan.r_multiple(plan.tp1):.2f}R)",
            f"TP2: <code>{plan.tp2:.6f}</code> (+{rr:.2f}R)",
            "",
            f"ATR: {plan.atr:.6f} | ADX: {adx} | RSI: {rsi} | Vol: {plan.vol_ratio:.2f}x",
            f"Tendencia 15m: {trend} | TF 1h: {htf}",
        ]
        if not cfg.TRADE_ENABLED:
            lines.append("")
            lines.append("ℹ️ Modo solo señales: opera tú el trade con este plan.")
        return "\n".join(lines)

    async def _execute_trade(self, symbol: str, plan: strategy.TradePlan):
        """Tamano por % de riesgo (equity real) o fallback, y orden con SL/TP."""
        try:
            equity = await self.bingx.account_equity(cfg.MARGIN_COIN)
            qty, notional = (0.0, 0.0)
            if equity > 0:
                qty, notional = risk.position_size(
                    equity, cfg.RISK_PCT, plan.entry, plan.stop
                )
            if qty <= 0:
                # fallback: notional fijo (rompe el riesgo fijo, se avisa)
                notional = cfg.FALLBACK_NOTIONAL_USDT
                qty = notional / max(plan.entry, 1e-12)
                log.warning("%s: equity no disponible o size minima; "
                            "fallback %.2f USDT", symbol, notional)
            qty = round(qty, 4)
            if qty <= 0:
                return

            pos_side = plan.side
            close_side = "SELL" if plan.side == "LONG" else "BUY"
            old_side = "SHORT" if plan.side == "LONG" else "LONG"
            try:
                await self.bingx.place_market_order(
                    symbol, close_side, old_side, qty, reduce_only=True)
                log.info("%s: cerrada posicion %s", symbol, old_side)
            except BingXError as e:
                log.info("%s: nada que cerrar (%s)", symbol, e)

            await self.bingx.place_market_order(
                symbol, "BUY" if plan.side == "LONG" else "SELL", pos_side, qty,
                sl_price=plan.stop, tp_price=plan.tp2,
            )
            margin = risk.leverage_margin(notional, cfg.LEVERAGE)
            log.info("%s: abierta %s size=%s SL=%s TP=%s", symbol, pos_side, qty,
                     plan.stop, plan.tp2)
            await telegram.send_text(
                self.session,
                f"✅ <b>Orden ejecutada</b> {symbol} {pos_side} size={qty} "
                f"(~{notional:.0f} USDT, margen ~{margin:.0f} USDT, x{cfg.LEVERAGE})\n"
                f"SL {plan.stop:.6f} | TP2 {plan.tp2:.6f}",
            )
        except BingXError as e:
            log.error("%s: error ejecutando orden: %s", symbol, e)
            await telegram.send_text(self.session, f"⚠️ Error de orden en {symbol}: {e}")