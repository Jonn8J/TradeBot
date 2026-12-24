"""Фиксированная комиссия и тариф Финам «Инвестор» для акций МосБиржи."""

from decimal import Decimal

BPS = Decimal(10_000)
INVESTOR_SETTLEMENT_BPS = Decimal(3)
INVESTOR_MAX_BPS = Decimal("3.5") + INVESTOR_SETTLEMENT_BPS


def commission_rate(commission_bps: Decimal) -> Decimal:
    """Перевести базисные пункты в долю оборота."""
    return commission_bps / BPS


def calculate_commission(turnover: Decimal, commission_bps: Decimal) -> Decimal:
    """Рассчитать комиссию с полной стоимости покупки или продажи."""
    return turnover * commission_rate(commission_bps)


def investor_trading_bps(daily_turnover: Decimal) -> Decimal:
    """Итоговая ставка на весь оборот покупок и продаж за календарный день."""
    if daily_turnover <= 1_000_000:
        broker_bps = Decimal("3.5")
    elif daily_turnover <= 5_000_000:
        broker_bps = Decimal(3)
    else:
        broker_bps = Decimal("2.5")
    return broker_bps + INVESTOR_SETTLEMENT_BPS


def investor_account_fee(net_assets: Decimal, paid_this_month: Decimal) -> Decimal:
    """Плата за месяц по уже открытому счёту с зачётом вознаграждений."""
    monthly_rate = Decimal(400 if net_assets < 2_000 else 200)
    return max(Decimal(0), min(net_assets, monthly_rate - paid_this_month))
