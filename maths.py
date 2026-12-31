"""
Matematica de la estrategia 15M PRO: valor esperado, win-rate de equilibrio,
criterio de Kelly, tamano de muestra e intervalos de confianza.

Formulas estandar (fuentes en INVESTIGACION.md, fase 2):
  Coste R   = 2*(fee+slip) / stop_dist%        coste de ida y vuelta en R
  EV        = p*G - (1-p)*D                    valor esperado neto por trade
  p*        = D / (G + D)                      win-rate de equilibrio
  Kelly     = f* = p - q/b   (b = G/D)         fraccion optima de crecimiento
  n         = (z*sigma/delta)^2                muestras para detectar delta
  IC        = x_bar +/- z*sigma/sqrt(n)        confianza sobre el R medio

Convencion: R = unidad de riesgo (1R = distancia al stop). Ganancia neta G y
perdida neta D ya son NETAS de costes; el coste se descuenta restando
coste_R de G y sumandolo a D.
"""
import math
from typing import Optional, Sequence, Tuple


def round_trip_cost_r(stop_dist_pct: float, fee_pct: float,
                      slip_pct: float) -> float:
    """Coste ida y vuelta en unidades de R.
    stop_dist_pct/fee_pct/slip_pct en % (fee y slip por pata, ida y vuelta).
    Ej.: stop 0.6%, taker 0.05% + slip 0.05% por pata -> 2*0.10/0.6 = 0.333 R.
    """
    if stop_dist_pct <= 0:
        return float("inf")
    return 2.0 * (fee_pct + slip_pct) / stop_dist_pct


def breakeven_win_rate(net_win_r: float, net_loss_r: float) -> float:
    """p* = D/(G+D) con G y D netos (positivos) en R."""
    tot = net_win_r + net_loss_r
    if tot <= 0:
        return float("nan")
    return net_loss_r / tot


def expected_value_r(p_win: float, net_win_r: float,
                     net_loss_r: float) -> float:
    """EV por trade en R: p*G - (1-p)*D."""
    return p_win * net_win_r - (1.0 - p_win) * net_loss_r


def kelly_fraction(p_win: float, b: float) -> float:
    """f* = p - q/b (b = ganancia media / perdida media, > 0).
    Negativo => no apostar (edge negativo). Para uso practico: fraccionado
    (medio Kelly o cuarto de Kelly) por error de modelo y varianza."""
    if b <= 0:
        return 0.0
    q = 1.0 - p_win
    return p_win - q / b


def required_samples(sigma_r: float, delta_r: float, z: float = 1.96) -> int:
    """n = (z*sigma/delta)^2 para detectar un edge delta con confianza z."""
    if delta_r <= 0 or sigma_r <= 0:
        return 0
    return math.ceil((z * sigma_r / delta_r) ** 2)


def mean_r_ci(r_values: Sequence[float],
              z: float = 1.96) -> Optional[Tuple[float, float, float, float]]:
    """(media, error estandar, IC inferior, IC superior). None si n < 2."""
    n = len(r_values)
    if n < 2:
        return None
    mean = sum(r_values) / n
    var = sum((x - mean) ** 2 for x in r_values) / (n - 1)
    se = math.sqrt(var / n)
    return mean, se, mean - z * se, mean + z * se


def is_significant(r_values: Sequence[float], z: float = 1.96) -> bool:
    """True si la media de R es distinguible de 0 al nivel z (IC no cubre 0).
    Con sigma=0 (resultados uniformes) basta media != 0."""
    ci = mean_r_ci(r_values)
    if ci is None:
        return False
    mean, se, lo, hi = ci
    if se == 0:
        return mean != 0
    return lo > 0 or hi < 0


def scenario_report(stop_dist_pct: float, gross_win_r: float,
                    gross_loss_r: float, fee_pct: float,
                    slip_pct: float, p_win: float) -> dict:
    """Reporte completo de un escenario (taker/maker, stops...) en R netos."""
    cost = round_trip_cost_r(stop_dist_pct, fee_pct, slip_pct)
    g = gross_win_r - cost
    d = gross_loss_r + cost
    p_star = breakeven_win_rate(g, d)
    b = (g / d) if d > 0 else float("inf")
    return {
        "coste_r": round(cost, 3),
        "ganancia_neta_r": round(g, 3),
        "perdida_neta_r": round(d, 3),
        "breakeven_win_rate": round(p_star * 100, 1) if p_star == p_star else None,
        "ev_r": round(expected_value_r(p_win, g, d), 3),
        "kelly_lleno": round(kelly_fraction(p_win, b), 4),
        "kelly_cuarto": round(kelly_fraction(p_win, b) / 4.0, 4),
    }


def main():
    """Reporte por CLI de los escenarios con y sin Maker (valores por defecto)."""
    # Supuestos medidos (INVESTIGACION.md): ATR 15m BTC ~ 0.4% del precio.
    # Stop 1.5 ATR ~ 0.6% del precio; win-rate empirical ~ 44%.
    stop_15 = 1.5 * 0.40   # 0.60%
    stop_25 = 2.5 * 0.40   # 1.00%
    p = 0.44
    gw, gl = 1.5, 1.0      # estructura TP1(50% a +1R) + TP2 (+1.5R total)

    print("=== Escenarios 15M PRO (supuesto: ATR 0.4%, p_win 44%, G=1.5R D=1R) ===")
    escenarios = [
        ("Taker 0.05%+slip, stop 1.5 ATR", stop_15, 0.05, 0.05),
        ("Maker 0.02%+slip 0.01%, stop 1.5 ATR", stop_15, 0.02, 0.01),
        ("Taker 0.05%+slip, stop 2.5 ATR", stop_25, 0.05, 0.05),
        ("Maker 0.02%+slip 0.01%, stop 2.5 ATR", stop_25, 0.02, 0.01),
    ]
    for nombre, stop, fee, slip in escenarios:
        r = scenario_report(stop, gw, gl, fee, slip, p)
        print(f"\n{nombre}:")
        for k, v in r.items():
            print(f"  {k}: {v}")

    print("\n=== Tamano de muestra para edge delta (sigma_R = 1.2) ===")
    for delta in (0.1, 0.2, 0.3, 0.5):
        print(f"  detectar {delta} R de edge -> n >= {required_samples(1.2, delta)} trades")
    print("\nCon 55 trades (los de un backtest 15m tipico), el IC 95% del R medio")
    print("es +/- %.2f R: cualquier edge menor es indistinguible de ruido."
          % (1.96 * 1.2 / math.sqrt(55)))


if __name__ == "__main__":
    main()