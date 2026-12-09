"""Experimental pooled logistic forecasts with a fixed chronological protocol."""

from dataclasses import dataclass
from datetime import date
from math import exp, fsum, log, log1p
from statistics import fmean, pstdev

from .contracts import MarketSeries
from .quant import LOOKBACK, validated_prices

HORIZON = 20
SELECTION_START = date(2024, 1, 1)
CALIBRATION_START = date(2025, 1, 1)
EVALUATION_START = date(2026, 1, 1)
PROTOCOL_DATE = date(2026, 12, 9)
PENALTIES = (3.0, 0.3, 0.03)
CALIBRATION_PENALTY = 0.25
FEATURES = (
    "relative_log_return_20",
    "relative_log_return_60",
    "relative_log_return_volatility_20",
    "benchmark_log_return_20",
)


@dataclass(frozen=True)
class Period:
    symbol: str
    anchor: date
    maturity: date
    features: tuple[float, ...]
    outcome: bool


def periods(stock: MarketSeries, benchmark: MarketSeries) -> list[Period]:
    stock_prices, _ = validated_prices(stock)
    benchmark_prices, _ = validated_prices(benchmark)
    days = sorted(stock_prices.keys() & benchmark_prices.keys())
    benchmark_logs = [log(benchmark_prices[day]) for day in days]
    relative_logs = [log(stock_prices[day]) - value for day, value in zip(days, benchmark_logs, strict=True)]

    result = []
    for index in range(LOOKBACK, len(days) - HORIZON, HORIZON):
        if index < 60:
            continue
        maturity = index + HORIZON
        result.append(Period(
            symbol=stock.symbol,
            anchor=days[index],
            maturity=days[maturity],
            features=(
                relative_logs[index] - relative_logs[index - 20],
                relative_logs[index] - relative_logs[index - 60],
                pstdev(relative_logs[i] - relative_logs[i - 1] for i in range(index - 19, index + 1)),
                benchmark_logs[index] - benchmark_logs[index - 20],
            ),
            outcome=relative_logs[maturity] - relative_logs[index] > 1e-12,
        ))
    return result


def _sigmoid(logit: float) -> float:
    if logit < 0:
        odds = exp(logit)
        return odds / (1 + odds)
    return 1 / (1 + exp(-logit))


def _log_loss(logit: float, outcome: bool) -> float:
    signed_loss = -logit if outcome else logit
    return max(0.0, signed_loss) + log1p(exp(-abs(signed_loss)))


@dataclass(frozen=True)
class _Scaling:
    means: tuple[float, ...]
    deviations: tuple[float, ...]

    @classmethod
    def fit(cls, rows: list[Period]) -> "_Scaling":
        columns = list(zip(*(row.features for row in rows), strict=True))
        return cls(tuple(map(fmean, columns)), tuple(map(pstdev, columns)))

    def design_row(self, values: tuple[float, ...]) -> tuple[float, ...]:
        return (1.0,) + tuple(
            max(-4.0, min(4.0, (value - mean) / deviation)) if deviation else 0.0
            for value, mean, deviation in zip(values, self.means, self.deviations, strict=True)
        )


def _solve_logit(
    design: list[tuple[float, ...]],
    outcomes: list[bool],
    penalties: tuple[float, ...],
    offsets: list[float],
) -> tuple[float, ...]:
    """Minimize mean logistic loss plus half the weighted squared coefficients."""
    # Logistic curvature is at most 1/4. The mean squared row norm bounds the
    # largest eigenvalue of the design's second-moment matrix.
    step = 1 / (0.25 * fmean(fsum(value**2 for value in row) for row in design) + max(penalties))
    columns = tuple(zip(*design, strict=True))
    coefficients = (0.0,) * len(penalties)
    for _ in range(10_000):
        residuals = [
            _sigmoid(offset + fsum(value * weight for value, weight in zip(row, coefficients, strict=True))) - outcome
            for row, outcome, offset in zip(design, outcomes, offsets, strict=True)
        ]
        gradient = tuple(
            fmean(value * residual for value, residual in zip(column, residuals, strict=True)) + penalty * weight
            for column, penalty, weight in zip(columns, penalties, coefficients, strict=True)
        )
        if max(map(abs, gradient)) < 1e-9:
            return coefficients
        coefficients = tuple(weight - step * slope for weight, slope in zip(coefficients, gradient, strict=True))
    raise ValueError("Logistic regression did not converge.")


@dataclass(frozen=True)
class _LogisticModel:
    scaling: _Scaling
    coefficients: tuple[float, ...]

    @classmethod
    def fit(cls, rows: list[Period], penalty: float) -> "_LogisticModel":
        outcomes = [row.outcome for row in rows]
        if len(set(outcomes)) < 2:
            raise ValueError("Logistic fitting requires matured wins and losses.")
        scaling = _Scaling.fit(rows)
        coefficients = _solve_logit(
            [scaling.design_row(row.features) for row in rows],
            outcomes,
            (0.0,) + (penalty,) * len(FEATURES),
            [0.0] * len(rows),
        )
        return cls(scaling, coefficients)

    def logit(self, values: tuple[float, ...]) -> float:
        return fsum(weight * value for weight, value in zip(self.coefficients, self.scaling.design_row(values), strict=True))


@dataclass(frozen=True)
class Candidate:
    model: _LogisticModel
    selected_penalty: float
    selection_losses: tuple[tuple[float, float], ...]
    calibration_offset: float
    training: tuple[tuple[str, int], ...]

    def probability(self, features: tuple[float, ...]) -> float:
        return _sigmoid(self.model.logit(features) + self.calibration_offset)


def fit_candidate(rows: list[Period]) -> Candidate:
    """Select, refit and calibrate using only outcomes matured before their phase cutoff."""
    initial = [row for row in rows if row.maturity < SELECTION_START]
    selection = [row for row in rows if row.anchor >= SELECTION_START and row.maturity < CALIBRATION_START]
    refit = [row for row in rows if row.maturity < CALIBRATION_START]
    calibration = [row for row in rows if row.anchor >= CALIBRATION_START and row.maturity < EVALUATION_START]
    if not selection or not calibration:
        raise ValueError("Both selection and calibration require matured outcomes within their date windows.")

    losses = []
    for penalty in PENALTIES:
        model = _LogisticModel.fit(initial, penalty)
        losses.append((penalty, fmean(_log_loss(model.logit(row.features), row.outcome) for row in selection)))
    selected_penalty, _ = min(losses, key=lambda pair: (pair[1], -pair[0]))
    model = _LogisticModel.fit(refit, selected_penalty)
    calibration_offset, = _solve_logit(
        [(1.0,)] * len(calibration),
        [row.outcome for row in calibration],
        (CALIBRATION_PENALTY,),
        [model.logit(row.features) for row in calibration],
    )
    training = tuple((name, len(data)) for name, data in (
        ("initial_fit", initial), ("selection", selection), ("refit", refit), ("calibration", calibration),
    ))
    return Candidate(model, selected_penalty, tuple(losses), calibration_offset, training)
