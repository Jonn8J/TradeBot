"""Симуляция исполнения сигналов и расчёт метрик на истории."""

from collections.abc import Callable, Iterable
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
from decimal import ROUND_FLOOR, Decimal
from itertools import pairwise
from statistics import mean, stdev
from typing import Literal

from models.signals import Signal
from tradebot.candles import M5, MOSCOW, Candle
from tradebot.commission import (
    BPS,
    INVESTOR_MAX_BPS,
    calculate_commission,
    commission_rate,
    investor_account_fee,
    investor_trading_bps,
)


@dataclass(frozen=True)
class Execution:
    initial_cash: Decimal
    lot_size: int
    commission_bps: Decimal | None  # None включает тариф «Инвестор».
    slippage_bps: Decimal


@dataclass(frozen=True)
class Fill:
    signal_at: datetime
    filled_at: datetime
    side: str
    shares: int
    price: Decimal
    commission: Decimal
    bar_start: datetime | None = None
    basis: str = ""
    raw_price: Decimal | None = None


@dataclass(frozen=True)
class Backtest:
    equity: list[tuple[datetime, Decimal]]
    fills: list[Fill]
    ending_shares: int
    account_fees: list[tuple[datetime, Decimal]] = field(default_factory=list)


def next_month(at: datetime) -> datetime:
    start = at.astimezone(MOSCOW).replace(
        day=1, hour=0, minute=0, second=0, microsecond=0
    )
    return (start + timedelta(days=32)).replace(day=1)


def settle_investor_day(fills: list[Fill], start: int) -> tuple[Decimal, Decimal]:
    day_fills = fills[start:]
    turnovers = [fill.shares * fill.price for fill in day_fills]
    rate = investor_trading_bps(sum(turnovers, Decimal(0)))
    paid = refund = Decimal(0)
    for index, (fill, turnover) in enumerate(
        zip(day_fills, turnovers, strict=True), start
    ):
        fee = calculate_commission(turnover, rate)
        fills[index] = replace(fill, commission=fee)
        paid += fee
        refund += fill.commission - fee
    return paid, refund


def simulate(
    candles: list[Candle],
    strategy: Iterable[Signal] | Callable[[datetime, bool], bool | None],
    rules: Execution,
    *,
    period_end: datetime | None = None,
    interval: timedelta = M5,
    signal_fill: Literal["open", "close", "signal_close"] = "open",
    exit_policy: Callable[[Candle, Candle], tuple[Decimal, datetime] | None]
    | None = None,
) -> Backtest:
    close_fill = signal_fill != "open"
    if close_fill and exit_policy is not None:
        raise ValueError("Для исполнения по закрытию передавай сигналы входа и выхода.")
    cash = rules.initial_cash
    shares = 0
    entry = None
    fills = []
    equity = []
    decide = strategy if callable(strategy) else None
    signals = iter(()) if decide is not None else iter(strategy)
    upcoming = next(signals, None)
    investor = rules.commission_bps is None
    reserved_bps = (
        INVESTOR_MAX_BPS if rules.commission_bps is None else rules.commission_bps
    )
    buy_cost_multiplier = 1 + commission_rate(reserved_bps)
    slip = rules.slippage_bps / BPS
    day_first_fill = 0
    paid_this_month = Decimal(0)
    account_fees = []
    billing_time = next_month(candles[0].start) if investor and candles else None
    signal_basis = "close" if close_fill else "open"
    for index, candle in enumerate(candles):
        candle_end = candle.start + interval
        fill_at = candle_end if close_fill else candle.start
        raw_price = candle.close if close_fill else candle.open
        # Исторический режим close пропускал закрытие на моменте сигнала.
        cutoff = fill_at - timedelta.resolution if signal_fill == "close" else fill_at
        signal = None
        while upcoming is not None and upcoming.available_at <= cutoff:
            signal = upcoming
            upcoming = next(signals, None)
        if decide is not None:
            action = decide(fill_at, shares > 0)
            if action is not None:
                signal = Signal(fill_at, action)

        if signal and signal.invested and not shares:
            price = raw_price * (1 + slip)
            lot_cost = price * rules.lot_size * buy_cost_multiplier
            lots = int((cash / lot_cost).to_integral_value(rounding=ROUND_FLOOR))
            shares = lots * rules.lot_size
            if shares:
                entry = candle
                turnover = shares * price
                fee = calculate_commission(turnover, reserved_bps)
                cash -= turnover + fee
                fills.append(
                    Fill(signal.available_at, fill_at, "buy", shares, price, fee,
                         candle.start, signal_basis, raw_price)
                )
        # У базовых стратегий выход задаёт сигнал, у барьерной сделки — правило на свече.
        sale = None
        basis = signal_basis
        if shares and signal and not signal.invested:
            sale = (raw_price, fill_at)
        elif entry is not None and exit_policy is not None:
            sale = exit_policy(entry, candle)
            basis = "barrier"
        if sale is not None:
            raw_price, filled_at = sale
            price = raw_price * (1 - slip)
            turnover = shares * price
            fee = calculate_commission(turnover, reserved_bps)
            cash += turnover - fee
            signal_at = (
                signal.available_at if signal and not signal.invested else filled_at
            )
            fills.append(Fill(signal_at, filled_at, "sell", shares, price, fee,
                              candle.start, basis, raw_price))
            shares = 0
            entry = None
        equity.append((candle_end, cash + shares * candle.close))
        if billing_time is None:
            continue

        following = candles[index + 1].start if index + 1 < len(candles) else None
        day = candle.start.astimezone(MOSCOW).date()
        if following is not None and following.astimezone(MOSCOW).date() == day:
            continue
        # Пока день открыт, резервируем максимальную ставку. Закрытый оборот
        # определяет итоговую комиссию по каждой сделке дня.
        paid, refund = settle_investor_day(fills, day_first_fill)
        day_first_fill = len(fills)
        paid_this_month += paid
        cash += refund
        until = following or period_end or candle.start + interval
        while billing_time <= until:
            fee = investor_account_fee(cash + shares * candle.close, paid_this_month)
            cash -= fee
            account_fees.append((billing_time, fee))
            paid_this_month = Decimal(0)
            billing_time = next_month(billing_time)
        equity[-1] = (candle.start + interval, cash + shares * candle.close)
    return Backtest(equity, fills, shares, account_fees)


def metrics(
    result: Backtest, initial_cash: Decimal, *, interval: timedelta = M5
) -> dict:
    peak = initial_cash
    drawdown = Decimal(0)
    daily_closes = {}
    for at, value in result.equity:
        peak = max(peak, value)
        drawdown = max(drawdown, (peak - value) / peak)
        # At midnight the just-closed bar belongs to the preceding session date.
        session_date = (at - interval).astimezone(MOSCOW).date()
        daily_closes[session_date] = value
    daily_values = [initial_cash, *daily_closes.values()]
    returns = [right / left - 1 for left, right in pairwise(daily_values) if left]
    volatility = stdev(returns) if len(returns) >= 2 else Decimal(0)
    final = result.equity[-1][1]
    values = {
        "ending_equity": final,
        "return_percent": (final / initial_cash - 1) * 100,
        "max_drawdown_percent": drawdown * 100,
        "daily_sharpe": mean(returns) / volatility if volatility else None,
        "fills": len(result.fills),
        "closed_trades": sum(fill.side == "sell" for fill in result.fills),
        "ending_shares": result.ending_shares,
        "commission_paid": sum((fill.commission for fill in result.fills), Decimal(0)),
    }
    if result.account_fees:
        account_paid = sum((fee for _, fee in result.account_fees), Decimal(0))
        values["account_fees_paid"] = account_paid
        values["total_fees_paid"] = values["commission_paid"] + account_paid
    return values
