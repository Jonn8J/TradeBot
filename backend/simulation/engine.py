"""Одна длинная позиция. Решение и модельное исполнение на закрытии M15."""

from collections.abc import Callable
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal
from itertools import groupby

from strategies.next_close import Decision, Forecast
from tradebot.candles import M15, MOSCOW, Candle, validate_order
from tradebot.commission import (
    BPS,
    INVESTOR_MAX_BPS,
    calculate_commission,
    commission_rate,
    investor_account_fee,
    investor_trading_bps,
)

ZERO = Decimal(0)
Strategy = Callable[[datetime, bool, Forecast | None], Decision]
Risk = Callable[[Decimal, Decimal], bool]


def rubles(value: Decimal) -> Decimal:
    """Для версии B округляем комиссию каждого исполнения до копеек."""
    return value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


@dataclass(frozen=True)
class Rules:
    initial_cash: Decimal
    lot_size: int
    commission_bps: Decimal | None
    slippage_bps: Decimal
    liquidate: bool = True

    def __post_init__(self):
        if not self.initial_cash.is_finite() or self.initial_cash <= 0:
            raise ValueError("Начальный капитал должен быть положительным")
        if (
            type(self.lot_size) is not int
            or self.lot_size < 1
            or type(self.liquidate) is not bool
        ):
            raise ValueError("Проверьте лот и режим завершения")
        for value in (self.rate, self.slippage_bps):
            if not value.is_finite() or not 0 <= value < BPS:
                raise ValueError("Недопустимая ставка")

    @property
    def rate(self):
        return INVESTOR_MAX_BPS if self.commission_bps is None else self.commission_bps

    @property
    def sell_factor(self):
        return (1 - self.slippage_bps / BPS) * (1 - commission_rate(self.rate))


@dataclass
class Row:
    at: str
    signal: str
    action: str
    reason: str
    price: Decimal | None = None
    quantity: int = 0
    commission: Decimal = ZERO
    pnl: Decimal | None = None
    equity: Decimal = ZERO
    cash: Decimal = ZERO
    shares: int = 0
    account_fee: Decimal = ZERO
    refund: Decimal = ZERO
    technical: bool = False
    slippage: Decimal = ZERO


def _resolve(decision, invested, final, risk_exit):
    signal = decision.signal
    if signal not in {"BUY", "SELL", "HOLD", "SKIP"}:
        raise ValueError(f"Неизвестный сигнал {signal}")
    if not invested and final and signal == "BUY":
        return "HOLD", "Последняя свеча, новый вход запрещён", False
    if invested and risk_exit:
        return "SELL", "Защитный выход", False
    if invested and final and signal != "SELL":
        return "SELL", "Техническое закрытие", True
    if (invested and signal == "BUY") or (not invested and signal == "SELL"):
        return "HOLD", "Состояние позиции уже соответствует сигналу", False
    return signal, decision.reason, False


def _settle_day(rows, rules):
    # Внутри дня резервируем максимальную ставку. Возврат доступен только при расчёте дня.
    fills = [row for row in rows if row.price is not None]
    turnover = sum((r.quantity * r.price for r in fills), ZERO)
    rate = (
        investor_trading_bps(turnover) if rules.commission_bps is None else rules.rate
    )
    for row in fills:
        fee = rubles(calculate_commission(row.quantity * row.price, rate))
        rows[-1].refund += row.commission - fee
        row.commission = fee
    return sum((r.commission for r in fills), ZERO)


def _statistics(rows, initial):
    peak, drawdown = initial, ZERO
    entry = None
    for row in rows:
        peak = max(peak, row.equity)
        drawdown = max(drawdown, (peak - row.equity) / peak)
        # Итоговая комиссия известна после пересчёта оборота торгового дня.
        if row.action == "BUY":
            entry = row.quantity * row.price + row.commission
        if row.action == "SELL":
            row.pnl = row.quantity * row.price - row.commission - entry
            entry = None
    return dict(
        ending_equity=rows[-1].equity,
        return_percent=(rows[-1].equity / initial - 1) * 100,
        max_drawdown_percent=drawdown * 100,
        closed_trades=sum(r.action == "SELL" for r in rows),
        technical_closes=sum(r.technical for r in rows),
        commission_paid=sum(r.commission for r in rows),
        account_fees_paid=sum(r.account_fee for r in rows),
        slippage_paid=sum(r.slippage for r in rows),
        skipped=sum(r.signal == "SKIP" for r in rows),
        ending_shares=rows[-1].shares,
        turnover=sum(r.quantity * r.price for r in rows if r.price is not None),
        invested_bars=sum(r.shares > 0 for r in rows),
    )


def simulate(
    bars: list[Candle],
    forecasts: dict[datetime, Forecast],
    strategy: Strategy,
    rules: Rules,
    *,
    last_close: datetime,
    period_end: datetime,
    risk: Risk | None = None,
) -> dict:
    """last_close задаёт плановую свечу, period_end — границу начисления месячной платы."""
    validate_order(bars)
    if not bars or bars[-1].start + M15 != last_close or period_end < last_close:
        raise ValueError("Нет запланированного закрытия или неверный конец периода")
    if any(b.start.minute % 15 for b in bars):
        raise ValueError("Ожидались M15")
    if forecasts.keys() - {b.start + M15 for b in bars}:
        raise ValueError("Прогноз не совпал с закрытием свечи")

    cash, shares, entry_price = rules.initial_cash, 0, None
    slip = rules.slippage_bps / BPS
    paid_month = ZERO
    rows = []
    for day, group in groupby(bars, key=lambda b: b.start.astimezone(MOSCOW).date()):
        day_rows = []
        for bar in group:
            at = bar.start + M15
            decision = strategy(at, bool(shares), forecasts.get(at))
            protect = bool(shares and risk and risk(entry_price, bar.close))
            action, reason, technical = _resolve(
                decision,
                bool(shares),
                rules.liquidate and at == last_close,
                protect,
            )
            row = Row(
                at.astimezone(MOSCOW).isoformat(),
                decision.signal,
                action,
                reason,
                technical=technical,
            )
            if action in ("BUY", "SELL"):
                buy = action == "BUY"
                price = bar.close * (1 + slip if buy else 1 - slip)
                quantity = shares
                if buy:
                    unit = rules.lot_size * price * (1 + commission_rate(rules.rate))
                    quantity = (
                        max(0, int((cash + Decimal("0.005")) // unit)) * rules.lot_size
                    )
                    # Округление комиссии не должно приводить к покупке в долг.
                    while (
                        quantity
                        and quantity * price
                        + rubles(calculate_commission(quantity * price, rules.rate))
                        > cash
                    ):
                        quantity -= rules.lot_size
                if quantity:
                    row.quantity, row.price = quantity, price
                    row.commission = rubles(
                        calculate_commission(quantity * price, rules.rate)
                    )
                    row.slippage = abs(price - bar.close) * quantity
                    cash += (-quantity if buy else quantity) * price - row.commission
                    shares, entry_price = (quantity, price) if buy else (0, None)
                else:
                    row.action, row.reason = "HOLD", "Недостаточно денег на лот"
            row.cash, row.shares, row.equity = cash, shares, cash + shares * bar.close
            day_rows.append(row)

        paid_month += _settle_day(day_rows, rules)
        cash += row.refund
        # Месяц закрывается до обработки сигналов следующего дня.
        following = (
            bars[len(rows) + len(day_rows)].start
            if len(rows) + len(day_rows) < len(bars)
            else period_end
        )
        boundary = datetime(day.year, day.month, 1, tzinfo=MOSCOW)
        boundary = (boundary + timedelta(days=32)).replace(day=1)
        while rules.commission_bps is None and boundary <= following:
            fee = rubles(investor_account_fee(cash + shares * bar.close, paid_month))
            cash -= fee
            row.account_fee += fee
            paid_month = ZERO
            boundary = (boundary + timedelta(days=32)).replace(day=1)
        row.cash, row.equity = cash, cash + shares * bar.close
        rows.extend(day_rows)
    return {
        "metrics": _statistics(rows, rules.initial_cash),
        "decisions": [asdict(row) for row in rows],
    }
