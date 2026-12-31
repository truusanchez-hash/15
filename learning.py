"""
Aprendizaje conservador: el bot registra cada senal que envia, resuelve su
resultado con datos REALES de mercado (¿stop o TP2 golpeado primero?),
acumula estadisticas por condicion (score, lado, hora) y adapta los
parametros con reglas conservadoras.

Resolucion (no requiere operar — solo datos de mercado):
  LONG:  stop golpeado primero        -> LOSS_STOP    (R = -1)
         TP1 golpeado y luego stop BE -> PARTIAL_TP1  (R = +0.5)
         TP2 golpeado                 -> WIN_TP2      (R = +1.5, porque el
                                         TP1 siempre se golpea antes)
  SHORT espejado. Si SL y TP se tocan en la misma vela gana el STOP
  (conservador). Agotadas RESOLVE_MAX_BARS velas -> EXPIRED (R mark-to-market).

Adaptacion (reglas conservadoras, con minimo de muestras):
  1. avg R global < 0 con n >= MIN_SAMPLES -> MIN_SCORE += SCORE_STEP
     (tope MAX_ADAPT_SCORE). NUNCA baja el MIN_SCORE automaticamente.
  2. Un lado con n >= SIDE_MIN_SAMPLES y avg R < 0 mientras el otro lado es
     positivo -> se desactiva ese lado (y se avisa por Telegram).
"""
import json
import logging
import os
import time
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

from maths import is_significant, mean_r_ci

log = logging.getLogger("learning")

MAX_JOURNAL = 3000
MIN_SAMPLES = 20          # muestras minimas para adaptar MIN_SCORE
SIDE_MIN_SAMPLES = 15     # muestras minimas para desactivar un lado
MAX_ADAPT_SCORE = 85.0
SCORE_STEP = 5.0
RESOLVE_MAX_BARS = 480    # ~5 dias en 15m


@dataclass
class SignalRecord:
    id: str
    symbol: str
    side: str
    bar_time: int
    entry: float
    stop: float
    tp1: float
    tp2: float
    score: float
    adx: Optional[float]
    vol_ratio: float
    hour_utc: int
    sent_at: int
    outcome: str = "OPEN"     # OPEN|WIN_TP2|PARTIAL_TP1|LOSS_STOP|EXPIRED
    r_result: float = 0.0
    bars_held: int = 0
    resolved_at: int = 0


@dataclass
class AdaptState:
    min_score: float = 0.0        # 0 = usar el MIN_SCORE de configuracion
    disabled_side: str = ""       # "" | "LONG" | "SHORT"
    events: List[dict] = field(default_factory=list)
    last_summary_date: str = ""


def resolve_outcome(rec: SignalRecord,
                    bars: List[Tuple[int, float, float, float]]
                    ) -> Tuple[str, float, int]:
    """bars: lista de (time, high, low, close) que incluye la vela de senal.
    Devuelve (outcome, r_result, bars_held)."""
    start = next((i for i, b in enumerate(bars) if b[0] >= rec.bar_time), None)
    if start is None:
        return ("OPEN", 0.0, 0)
    risk = abs(rec.entry - rec.stop)
    if risk <= 0:
        return ("EXPIRED", 0.0, 0)
    d = 1.0 if rec.side == "LONG" else -1.0
    be = False
    stop_level = rec.stop
    end = min(start + 1 + RESOLVE_MAX_BARS, len(bars))
    for j in range(start + 1, end):
        _, hi, lo, cl = bars[j]
        if d > 0:
            if lo <= stop_level:
                return ("PARTIAL_TP1", 0.5, j - start) if be else ("LOSS_STOP", -1.0, j - start)
            if not be and hi >= rec.tp1:
                be = True
                stop_level = rec.entry  # stop a breakeven tras TP1
            if hi >= rec.tp2:
                # TP1 siempre se golpea antes que TP2 -> ganancia +1.5R
                return ("WIN_TP2", 1.5 if be else 2.0, j - start)
        else:
            if hi >= stop_level:
                return ("PARTIAL_TP1", 0.5, j - start) if be else ("LOSS_STOP", -1.0, j - start)
            if not be and lo <= rec.tp1:
                be = True
                stop_level = rec.entry
            if lo <= rec.tp2:
                return ("WIN_TP2", 1.5 if be else 2.0, j - start)
    _, _, _, last_close = bars[-1]
    r = (last_close - rec.entry) * d / risk
    return ("EXPIRED", round(r, 3), end - 1 - start)


def _group_stats(records: List[SignalRecord]) -> dict:
    closed = [r for r in records
              if r.outcome in ("WIN_TP2", "PARTIAL_TP1", "LOSS_STOP")]
    n = len(closed)
    if n == 0:
        return {"n": 0, "wins": 0, "avg_r": None, "pf": None}
    wins = [r for r in closed if r.r_result > 0]
    gp = sum(r.r_result for r in wins)
    gl = abs(sum(r.r_result for r in closed if r.r_result <= 0))
    if gl > 0:
        pf = gp / gl
    else:
        pf = 999.0 if gp > 0 else 0.0
    return {
        "n": n,
        "wins": len(wins),
        "win_rate": round(100.0 * len(wins) / n, 1),
        "avg_r": round(sum(r.r_result for r in closed) / n, 3),
        "pf": round(pf, 2),
    }


def compute_stats(records: List[SignalRecord]) -> dict:
    by_side = {
        "LONG": _group_stats([r for r in records if r.side == "LONG"]),
        "SHORT": _group_stats([r for r in records if r.side == "SHORT"]),
    }
    by_score: Dict[str, dict] = {}
    for bucket in (50, 60, 70, 80, 90):
        grp = [r for r in records if bucket <= r.score < bucket + 10]
        if grp:
            by_score[str(bucket)] = _group_stats(grp)
    by_hour: Dict[str, dict] = {}
    for h in range(24):
        grp = [r for r in records if r.hour_utc == h]
        if len(grp) >= 5:
            by_hour[str(h)] = _group_stats(grp)
    outcomes: Dict[str, int] = {}
    for r in records:
        outcomes[r.outcome] = outcomes.get(r.outcome, 0) + 1
    return {
        "n_total": len(records),
        "n_open": sum(1 for r in records if r.outcome == "OPEN"),
        "overall": _group_stats(records),
        "by_side": by_side,
        "by_score": by_score,
        "by_hour": by_hour,
        "outcomes": outcomes,
    }


def maybe_adapt(records: List[SignalRecord], base_min_score: float,
                state: AdaptState, min_samples: int = MIN_SAMPLES,
                side_min_samples: int = SIDE_MIN_SAMPLES) -> List[str]:
    """Aplica las reglas conservadoras. Devuelve lista de cambios/sugerencias.

    Puerta estadistica: solo se adapta cuando el R medio del grupo es
    DISTINGUIBLE de 0 (IC 95% no cubre 0 — ver maths.is_significant). Evita
    adaptar sobre ruido: con n=20 y sigma~1.2 el error estandar es ~0.27R.
    """
    changes: List[str] = []
    stats = compute_stats(records)
    overall = stats["overall"]
    closed_rs = [r.r_result for r in records
                 if r.outcome in ("WIN_TP2", "PARTIAL_TP1", "LOSS_STOP")]

    # Regla 1: resultado medio global negativo, significativo y con muestras
    # suficientes -> subir la exigencia (MIN_SCORE) un escalon.
    # Nunca se baja automaticamente.
    current = state.min_score if state.min_score > 0 else base_min_score
    if (overall["n"] >= min_samples and overall["avg_r"] is not None
            and overall["avg_r"] < 0 and is_significant(closed_rs)):
        new = min(current + SCORE_STEP, MAX_ADAPT_SCORE)
        if new > current:
            state.min_score = new
            msg = (f"MIN_SCORE {current:.0f} -> {new:.0f} "
                   f"(avg R {overall['avg_r']:.2f} en {overall['n']} operaciones)")
            changes.append(msg)
            state.events.append({"ts": int(time.time()), "type": "min_score", "msg": msg})

    # Regla 2: desactivar un lado claramente perdedor (avg R significativo < 0)
    # si el otro lado es positivo.
    if state.disabled_side == "":
        for side in ("LONG", "SHORT"):
            g = stats["by_side"][side]
            other = stats["by_side"]["SHORT" if side == "LONG" else "LONG"]
            side_rs = [r.r_result for r in records
                       if r.side == side
                       and r.outcome in ("WIN_TP2", "PARTIAL_TP1", "LOSS_STOP")]
            if (g["n"] >= side_min_samples and g["avg_r"] is not None
                    and g["avg_r"] < 0 and is_significant(side_rs)
                    and other["avg_r"] is not None and other["avg_r"] > 0):
                state.disabled_side = side
                msg = (f"Lado {side} DESACTIVADO (avg R {g['avg_r']:.2f} en {g['n']} "
                       f"ops frente a {other['avg_r']:.2f} del lado contrario)")
                changes.append(msg)
                state.events.append({"ts": int(time.time()), "type": "side", "msg": msg})
                break

    # Sugerencia informativa (no aplicada): tramos de score que rinden mejor.
    if overall["n"] >= min_samples and overall["avg_r"] is not None:
        for b, g in sorted(stats["by_score"].items()):
            if (g["n"] >= min_samples and g["avg_r"] is not None
                    and g["avg_r"] > overall["avg_r"] + 0.3 and float(b) >= current):
                changes.append(
                    f"Sugerencia: score [{b},{int(b) + 10}) rinde mejor "
                    f"(avg R {g['avg_r']:.2f} vs {overall['avg_r']:.2f} global)")
                break
    return changes


class Learning:
    """Gestiona el diario de senales, su resolucion y la adaptacion."""

    def __init__(self, state_file: str, base_min_score: float):
        self.path = state_file
        self.base_min_score = base_min_score
        self.records: List[SignalRecord] = []
        self.adapt = AdaptState()
        self._load()

    # ---------- persistencia ----------
    def _load(self):
        try:
            with open(self.path, "r", encoding="utf-8") as f:
                data = json.load(f)
            for r in data.get("records", []):
                try:
                    self.records.append(SignalRecord(**r))
                except TypeError:
                    continue  # registro con campos desconocidos: se ignora
            a = data.get("adapt") or {}
            self.adapt = AdaptState(
                min_score=float(a.get("min_score") or 0.0),
                disabled_side=str(a.get("disabled_side") or ""),
                events=list(a.get("events") or []),
                last_summary_date=str(a.get("last_summary_date") or ""),
            )
        except (OSError, ValueError, TypeError):
            pass

    def _save(self):
        try:
            os.makedirs(os.path.dirname(self.path) or ".", exist_ok=True)
            data = {
                "records": [r.__dict__ for r in self.records[-MAX_JOURNAL:]],
                "adapt": self.adapt.__dict__,
            }
            with open(self.path, "w", encoding="utf-8") as f:
                json.dump(data, f)
        except OSError as e:
            log.warning("No se pudo guardar learning: %s", e)

    # ---------- registro ----------
    def record(self, plan, symbol: str) -> bool:
        """Registra una senal enviada. False si ya estaba registrada."""
        rec_id = f"{symbol}|{plan.bar_time}|{plan.side}"
        if any(r.id == rec_id for r in self.records):
            return False
        import time as _t
        hour = _t.gmtime(plan.bar_time / 1000).tm_hour
        self.records.append(SignalRecord(
            id=rec_id, symbol=symbol, side=plan.side, bar_time=plan.bar_time,
            entry=plan.entry, stop=plan.stop, tp1=plan.tp1, tp2=plan.tp2,
            score=plan.score, adx=plan.adx, vol_ratio=plan.vol_ratio,
            hour_utc=hour, sent_at=int(_t.time()),
        ))
        self._save()
        return True

    def pending(self) -> Dict[str, List[SignalRecord]]:
        """Senales OPEN agrupadas por simbolo (para resolverlas)."""
        out: Dict[str, List[SignalRecord]] = {}
        for r in self.records:
            if r.outcome == "OPEN":
                out.setdefault(r.symbol, []).append(r)
        return out

    # ---------- resolucion con datos reales ----------
    async def resolve_pending(self, bingx, interval: str,
                              kline_limit: int = RESOLVE_MAX_BARS + 30) -> int:
        """Descarga velas por simbolo y resuelve outcomes. Devuelve nº resueltas."""
        pending = self.pending()
        if not pending:
            return 0
        resolved = 0
        for symbol, recs in pending.items():
            try:
                raw = await bingx.klines(symbol, interval, kline_limit)
            except Exception as e:  # noqa: BLE001
                log.debug("learning: no se pudo resolver %s: %s", symbol, e)
                continue
            if not raw:
                continue
            bars = [(c["time"], c["high"], c["low"], c["close"]) for c in raw]
            for rec in recs:
                outcome, r, held = resolve_outcome(rec, bars)
                if outcome != "OPEN":
                    rec.outcome = outcome
                    rec.r_result = r
                    rec.bars_held = held
                    rec.resolved_at = int(time.time())
                    resolved += 1
        if resolved:
            self._save()
            log.info("learning: %d senales resueltas", resolved)
        return resolved

    # ---------- adaptacion ----------
    def effective_min_score(self) -> float:
        return self.adapt.min_score if self.adapt.min_score > 0 else self.base_min_score

    def side_allowed(self, side: str) -> bool:
        return self.adapt.disabled_side == "" or self.adapt.disabled_side != side

    def adapt_now(self) -> List[str]:
        changes = maybe_adapt(self.records, self.base_min_score, self.adapt)
        if changes:
            self._save()
        return changes

    def mark_summary_sent(self, date_str: str):
        self.adapt.last_summary_date = date_str
        self._save()

    # ---------- resumen ----------
    def stats(self) -> dict:
        return compute_stats(self.records)

    def summary_text(self) -> str:
        s = self.stats()
        o = s["overall"]
        lines = ["🧠 <b>Resumen de aprendizaje 15M PRO</b>"]
        lines.append(f"Señales registradas: {s['n_total']} (resueltas: {o['n']}, "
                     f"abiertas: {s['n_open']})")
        if o["n"] > 0:
            lines.append(f"Aciertos: {o['win_rate']}% | avg R: {o['avg_r']} | PF: {o['pf']}")
        closed_rs = [r.r_result for r in self.records
                     if r.outcome in ("WIN_TP2", "PARTIAL_TP1", "LOSS_STOP")]
        ci = mean_r_ci(closed_rs)
        if ci:
            lines.append(f"IC 95% del R medio: [{ci[2]:.2f}, {ci[3]:.2f}] "
                         f"(error estandar {ci[1]:.2f})")
        lines.append(f"Resultados: {s['outcomes']}")
        for side, g in s["by_side"].items():
            if g["n"]:
                lines.append(f"  {side}: {g['n']} ops | avg R {g['avg_r']} | PF {g['pf']}")
        eff = self.effective_min_score()
        dis = self.adapt.disabled_side
        lines.append(f"MIN_SCORE efectivo: {eff:.0f}"
                     + (f" | lado desactivado: {dis}" if dis else ""))
        for ev in self.adapt.events[-3:]:
            lines.append(f"  • {ev['msg']}")
        return "\n".join(lines)