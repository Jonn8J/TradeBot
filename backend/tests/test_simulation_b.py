from datetime import UTC, datetime, timedelta
from decimal import Decimal as D

import pytest

from simulation.engine import Rules, simulate
from strategies.next_close import Decision, Forecast, NextClose
from tradebot.candles import M15, Candle

START = datetime(2026, 9, 1, 7, tzinfo=UTC)
RULES = Rules(D("1000"), 1, D(10), D(0))


def bars(prices, start=START):
    return [
        Candle(start + i * M15, p, p, p, p, D(100))
        for i, p in enumerate(map(D, prices))
    ]


def replay(prices, actions, rules=RULES, start=START, **kwargs):
    data = bars(prices, start)
    assert len(actions) == len(data)
    last = data[-1].start + M15
    signals = iter(actions)
    return simulate(
        data,
        {},
        lambda *_: Decision(next(signals), "тест"),
        rules,
        last_close=last,
        period_end=last,
        **kwargs,
    )


def test_reference_and_priority():
    result = replay([100, 101, 102, 100], ["BUY", "HOLD", "SELL", "BUY"])
    rows = result["decisions"]
    assert [r["equity"] for r in rows] == list(
        map(D, ["999.10", "1008.10", "1016.18", "1016.18"])
    )
    assert rows[0]["quantity"] == 9
    assert rows[2]["pnl"] == D("16.18")
    assert rows[3]["signal"] == "BUY" and rows[3]["action"] == "HOLD"
    assert result["metrics"]["technical_closes"] == 0


@pytest.mark.parametrize("final", ["HOLD", "SELL", "SKIP"])
def test_one_final_sale(final):
    result = replay([100, 101, 102], ["BUY", "HOLD", final])
    assert result["metrics"]["technical_closes"] == int(final != "SELL")
    assert result["metrics"]["closed_trades"] == 1
    assert result["metrics"]["ending_equity"] == D("1016.18")


def test_risk_replaces_hold_and_reentry_next_bar():
    rows = replay(
        [100, 90, 91, 95],
        ["BUY", "HOLD", "BUY", "HOLD"],
        risk=lambda entry, close: close <= entry * D("0.9"),
    )["decisions"]
    assert [r["action"] for r in rows] == ["BUY", "SELL", "BUY", "SELL"]
    assert rows[1]["signal"] == "HOLD" and not rows[1]["technical"]
    assert rows[1]["pnl"] == D("-91.71")


def test_no_final_sale_on_unplanned_truncation():
    with pytest.raises(ValueError, match="запланированного"):
        simulate(
            bars([100]),
            {},
            NextClose(0.5, 0, 1),
            RULES,
            last_close=START + 2 * M15,
            period_end=START + 2 * M15,
        )


def test_rounding_at_lot_limit_and_insufficient_funds():
    rules = Rules(D("10.02"), 1, D(10), D(0))
    assert replay(["10.01", 11], ["BUY", "SELL"], rules)["decisions"][0]["cash"] == 0
    assert (
        replay(["10.02", 11], ["BUY", "SELL"], rules)["metrics"]["closed_trades"] == 0
    )


def test_month_boundary_fees():
    start = datetime(2026, 9, 30, 20, 45, tzinfo=UTC)
    result = replay(
        [100, 101], ["HOLD", "HOLD"], Rules(D(100000), 10, None, D(0)), start
    )
    assert [r["account_fee"] for r in result["decisions"]] == [D(200), 0]
    assert result["metrics"]["ending_equity"] == D(99800)


def test_daily_rate_refund_and_cost_reconciliation():
    result = replay([100, 100], ["BUY", "SELL"], Rules(D(800000), 1, None, D(2)))
    a, b = result["decisions"]
    assert b["refund"] > 0 and a["refund"] == 0
    assert a["commission"] == (a["price"] * a["quantity"] * D(".0006")).quantize(
        D(".01")
    )
    assert b["cash"] == D(800000) + b["pnl"]
    assert b["pnl"] == -sum(r["commission"] + r["slippage"] for r in (a, b))


def test_missing_forecast_is_not_hold_and_bad_forecast_fails():
    policy = NextClose(0.5, 5, 1)
    assert policy(START, True, None).signal == "SKIP"
    assert policy(START, True, Forecast(0.8, -5)).signal == "HOLD"
    assert policy(START, True, Forecast(0.8, -5.1)).signal == "SELL"
    assert (
        policy(START - timedelta(minutes=15), False, Forecast(0.8, 0)).signal == "HOLD"
    )
    with pytest.raises(ValueError):
        Forecast(0.7, float("nan"))


def test_final_buy_allowed_only_without_liquidation():
    rules = Rules(D("1000"), 1, D(10), D(0), liquidate=False)
    assert replay([100], ["BUY"], rules)["metrics"]["ending_shares"] == 9
    assert replay([100], ["BUY"])["metrics"]["ending_shares"] == 0
