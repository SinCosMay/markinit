"""Illustrate the real arithmetic using only fictional, isolated price series."""

from datetime import date, datetime, timedelta
from math import exp
from random import Random

from fastapi import APIRouter

from .contracts import Bar, Company, MarketSeries
from .quant import forecast, portfolio

router = APIRouter()


@router.get("/api/synthetic-demo")
def synthetic_demo():
    companies = [
        Company(symbol="DEMOA", name="Example A", sector="Manufacturing"),
        Company(symbol="DEMOB", name="Example B", sector="Manufacturing"),
        Company(symbol="DEMOC", name="Example C", sector="Technology"),
    ]
    days = [date(2024, 1, 1) + timedelta(days=index) for index in range(650)]
    days = [day for day in days if day.weekday() < 5]
    retrieved = datetime.fromisoformat("2025-10-12T12:00:00+00:00")
    rng = Random(74)
    market = [rng.gauss(0.0003, 0.008) for _ in days]

    def series(symbol, drift):
        log_price = 0.0
        points = []
        for day, common in zip(days, market, strict=True):
            log_price += common + (drift + rng.gauss(0, 0.009) if drift else 0)
            points.append(Bar(date=day, close=100 * exp(log_price)))
        return MarketSeries(symbol=symbol, source_url="https://example.invalid/synthetic-data",
                            retrieved_at=retrieved, bars=points, price_type="adjusted_close")

    benchmark = series("DEMO-INDEX", 0.0)
    forecasts = {company.symbol: forecast(company.symbol, series(company.symbol, drift), benchmark)
                 for company, drift in zip(companies, (0.006, 0.004, 0.004), strict=True)}
    return {
        "input": "synthetic",
        "forecast": forecasts[companies[0].symbol],
        "portfolio": portfolio(companies, forecasts, equity_history=[100.0, 97.0, 94.0]),
    }
