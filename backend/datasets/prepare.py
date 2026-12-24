"""Подготовка M15 без обучения модели. Один шаг walk-forward — одна новая шкала."""

from bisect import bisect_left
from collections import Counter, deque
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from itertools import pairwise
from pathlib import Path

import numpy as np

from datasets.features import FeatureConfig, build_features, fit_scaler, transform
from datasets.sber_m15 import Study, bounds, csv_bars, database_bars
from research.report import data_hash
from research.rolling_exit import close_windows, target_rows
from tradebot.candles import (
    M15,
    MOSCOW,
    Candle,
    require_months,
    validate_order,
    window_status,
)


@dataclass(frozen=True)
class Plan:
    study: Study
    features: FeatureConfig = field(default_factory=FeatureConfig)
    lookback: int = 8
    warmup: int | None = None
    step_months: int | None = None
    rolling: bool = False
    # Правую границу каждого известного перерыва задаём временем начала первой свечи после него.
    breaks: tuple[str, ...] = ()

    def __post_init__(self):
        self.features.warmup(self.lookback, self.warmup)
        if type(self.rolling) is not bool:
            raise ValueError("rolling должен быть логическим значением.")
        if self.step_months is not None:
            if type(self.step_months) is not int or self.step_months < 1:
                raise ValueError("Шаг проверки должен быть целым числом месяцев.")
            if any(not d.endswith("-01") for d in self.study.dates):
                raise ValueError(
                    "Месячный walk-forward требует границы на первое число."
                )
        elif self.rolling:
            raise ValueError("Для скользящего обучения укажите step_months.")
        if not isinstance(self.breaks, (list, tuple)) or not all(
            isinstance(t, str) for t in self.breaks
        ):
            raise ValueError("breaks должен содержать список строк времени.")
        object.__setattr__(self, "breaks", tuple(self.breaks))
        for item in self.breaks:
            if datetime.fromisoformat(item).tzinfo is None:
                raise ValueError("Для известного перерыва укажите часовой пояс.")

    def periods(self):
        """Последний короткий шаг не выходит за указанный конец истории."""
        first, valid, test, stop = self.study.dates
        if self.step_months is None:
            yield self.study.dates
            return
        shift = 0
        while test < stop:
            end = min(_plus_months(test, self.step_months), stop)
            yield (
                _plus_months(first, shift) if self.rolling else first,
                valid,
                test,
                end,
            )
            test = end
            if test < stop:
                valid = _plus_months(valid, self.step_months)
                shift += self.step_months


def _plus_months(day, n):
    d = date.fromisoformat(day)
    year, m = divmod(d.year * 12 + d.month - 1 + n, 12)
    return date(year, m + 1, 1).isoformat()


def load_history(plan: Plan, path: Path | None):
    """Читаем нужное число предшествующих наблюдений, а не заданное число суток."""
    start, _, _, stop = bounds(*plan.study.dates)
    return load_period(plan, path, start, stop)


def _check_period(begin: datetime, stop: datetime):
    if begin.utcoffset() != timedelta(0) or stop.utcoffset() != timedelta(0):
        raise ValueError("Границы периода должны быть заданы в UTC.")
    if begin >= stop:
        raise ValueError("Начало периода должно предшествовать концу.")


def load_period(
    plan: Plan, path: Path | None, begin: datetime, stop: datetime
) -> list[Candle]:
    """История [begin, stop) и прогрев. Для обучения stop — начало проверки."""
    _check_period(begin, stop)
    count = plan.features.warmup(plan.lookback, plan.warmup)
    if path is None:
        bars = database_bars(begin, stop, plan.study.symbol, previous=count)
    else:
        prefix = deque(maxlen=count)
        bars = []
        previous = None
        for bar in csv_bars(
            path, datetime(1970, 1, 1, tzinfo=UTC), stop, plan.study.symbol
        ):
            if previous is not None and previous >= bar.start:
                raise ValueError("CSV содержит дубль или нарушен порядок времени.")
            previous = bar.start
            (prefix if bar.start < begin else bars).append(bar)
        bars = [*prefix, *bars]
    validate_order(bars)
    require_months([b for b in bars if b.start >= begin], begin, stop)
    return bars


@dataclass
class Samples:
    # y хранится отдельно от матрицы. Последние решения нужны и без будущего исхода.
    x: np.ndarray
    decisions: list[datetime]
    next_bps: np.ndarray
    hour_bps: np.ndarray
    eligible: dict[int, list[int]]
    counts: dict


@dataclass
class Fold:
    dates: tuple[str, ...]
    scaler: dict
    samples: dict[str, Samples]
    history_hash: str
    issues: list[dict]


def _gaps(bars, known):
    """Различаем смену дня, явно указанные паузы и необъяснённые разрывы."""
    unknown = []
    issues = []
    for i, (left, right) in enumerate(pairwise(bars), 1):
        gap = right.start - left.start
        if gap == M15:
            continue
        a, b = (bar.start.astimezone(MOSCOW) for bar in (left, right))
        if a.date() != b.date():
            kind = "day_change"
        elif right.start in known:
            kind = "break"
        else:
            kind = "unresolved"
            unknown.append(i)
        issues.append({"from": a.isoformat(), "to": b.isoformat(), "kind": kind})
    return unknown, issues


def _window_indices(plan, bars, unknown, indices):
    """Допуск окна определяется по текущей и прошлым свечам, без будущих целей."""
    previous = plan.features.warmup(plan.lookback, plan.warmup)
    required = plan.features.warmup(plan.lookback)
    counts = Counter()
    accepted = []
    for i in indices:
        counts["bars"] += 1
        status = window_status(bars, i, plan.lookback)
        if status == "gap":
            if bisect_left(unknown, i - plan.lookback + 2) == bisect_left(
                unknown, i + 1
            ):
                status = "break"
        elif status == "ready":
            if i < previous:
                status = "history"
            elif bisect_left(unknown, i - required + 1) != bisect_left(unknown, i + 1):
                status = "indicator_gap"
            else:
                accepted.append(i)
        counts[status] += 1
    inputs = np.asarray(accepted, dtype=int)[:, None] - np.arange(
        plan.lookback - 1, -1, -1
    )
    return inputs, dict(counts)


def _prepare_periods(plan, bars, periods, *, scaler=None):
    """Один набор преобразований на все части разбиения. Для прогноза шкала задана."""
    start, stop = periods[0][1], periods[-1][2]
    previous = plan.features.warmup(plan.lookback, plan.warmup)
    bars = [b for b in bars if b.start < stop]
    validate_order(bars)
    first = max(0, bisect_left(bars, start, key=lambda b: b.start) - previous)
    bars = bars[first:]
    values = build_features(bars, plan.features)
    unknown, issues = _gaps(bars, {datetime.fromisoformat(x) for x in plan.breaks})
    times = [b.start for b in bars]
    # Разметка целей не определяет, для каких моментов выдаётся прогноз.
    outcomes = {row.at: row for row in close_windows(bars, plan.lookback)}
    parts = {}
    forecast = scaler is not None
    if forecast:
        scaled = transform(values, scaler)
    for name, lower, upper in periods:
        indices = range(bisect_left(times, lower), bisect_left(times, upper))
        inputs, counts = _window_indices(plan, bars, unknown, indices)
        if not len(inputs):
            raise ValueError(
                f"{name}: нет полных входных окон. Проверьте период и прогрев."
            )
        decisions = [times[i] + M15 for i in inputs[:, -1]]
        rows = [outcomes[at] for at in decisions]
        masks = {n: target_rows(rows, (lower, upper), n) for n in (1, 4)}
        if not forecast and not all(masks.values()):
            raise ValueError(
                f"{name}: нет полных окон с созревшими целями. Проверьте период и прогрев."
            )
        if name == "train":
            # Обе задачи обучаются на общей шкале. Учитываем каждую свечу только один раз.
            usable = np.union1d(masks[1], masks[4])
            scaler = fit_scaler(values, inputs[usable].ravel(), plan.features)
            scaled = transform(values, scaler)
        x = scaled[inputs].astype(np.float32)
        if not np.isfinite(x).all():
            raise ValueError("Некорректное значение в подготовленном окне.")
        one = np.full(len(rows), np.nan)
        four = np.full((len(rows), 4), np.nan)
        for i in masks[1]:
            one[i] = rows[i].next_bps
        for i in masks[4]:
            four[i] = rows[i].hour_bps
        parts[name] = Samples(x, decisions, one, four, masks, counts)
    return scaler, parts, bars, issues


def _fold(plan, bars, dates, *, include_test):
    start, validation, test, stop = bounds(*dates)
    periods = [("train", start, validation), ("validation", validation, test)]
    if include_test:
        periods.append(("test", test, stop))
    scaler, parts, history, issues = _prepare_periods(plan, bars, periods)
    return Fold(tuple(dates), scaler, parts, data_hash(history), issues)


def prepare_fold(plan: Plan, bars: list[Candle], dates: tuple[str, ...]) -> Fold:
    """B00 проверяет все три части разбиения, включая доступность целей."""
    return _fold(plan, bars, dates, include_test=True)


def training_fold(plan: Plan, bars: list[Candle], dates: tuple[str, ...]) -> Fold:
    """B01 видит только прогрев, обучение и валидацию данного шага."""
    return _fold(plan, bars, dates, include_test=False)


def prediction_samples(
    plan: Plan, bars: list[Candle], begin: datetime, stop: datetime, scaler: dict
) -> Samples:
    """B02 применяет сохранённую шкалу. Оценивать можно только созревшие цели."""
    _check_period(begin, stop)
    if (
        not isinstance(scaler, dict)
        or scaler.get("names") != list(plan.features.names)
        or scaler.get("scaling") != plan.features.scaling
        or "offset" not in scaler
        or "scale" not in scaler
    ):
        raise ValueError("Несовместимые признаки, их порядок или шкала.")
    _, parts, _, _ = _prepare_periods(
        plan, bars, [("test", begin, stop)], scaler=scaler
    )
    return parts["test"]


def prepare(plan, bars):
    for dates in plan.periods():
        yield prepare_fold(plan, bars, dates)
