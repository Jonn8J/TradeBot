import csv
import hashlib
import json
import re
from contextlib import ExitStack
from dataclasses import asdict, dataclass, fields
from datetime import date, datetime, timedelta
from importlib.metadata import version
from itertools import groupby, pairwise
from os.path import relpath
from pathlib import Path
from subprocess import DEVNULL, SubprocessError, check_output
from tempfile import TemporaryDirectory

from filelock import FileLock
from matplotlib.backends.backend_agg import FigureCanvasAgg
from matplotlib.dates import AutoDateLocator, ConciseDateFormatter
from matplotlib.figure import Figure
from matplotlib.ticker import StrMethodFormatter

from research.backtest import Backtest, Execution, Fill, metrics
from tradebot.candles import M5, MOSCOW, Candle

EXPERIMENT = "sma-vs-buy-and-hold"
BACKEND_DIR = Path(__file__).resolve().parent.parent
PROJECT_ROOT = BACKEND_DIR.parent
MODELS_DIR = BACKEND_DIR / "models"
COMPARISONS_DIR = PROJECT_ROOT / "docs" / "experiments" / "comparisons"


@dataclass(frozen=True)
class ModelResult:
    model: str
    timeframe: str
    parameters: dict[str, int]
    backtest: Backtest


def next_version(prefixes: list[Path]) -> str:
    versions = []
    for prefix in prefixes:
        for path in prefix.parent.glob(f"{prefix.name}_*v*"):
            suffix = path.name.removeprefix(prefix.name)
            # Учитываем старые имена с тарифом, чтобы версия не началась заново.
            if match := re.fullmatch(
                r"(?:_FinamInvestor|_Fee[0-9.]+bps)?_v([0-9]+)", suffix
            ):
                versions.append(int(match[1]))
    return f"v{max(versions, default=0) + 1:03d}"


def publish_run(drafts: dict[Path, Path]) -> None:
    published = []
    try:
        for draft, target in drafts.items():
            if target.exists():
                raise FileExistsError(f"Результат уже существует: {target}")
            draft.rename(target)
            published.append((draft, target))
    except OSError:
        for draft, target in reversed(published):
            target.rename(draft)
        raise


def coverage_rows(candles: list[Candle]):
    for day, group in groupby(
        candles, key=lambda bar: bar.start.astimezone(MOSCOW).date()
    ):
        bars = list(group)
        gaps = sum(right.start - left.start > M5 for left, right in pairwise(bars))
        yield (
            day,
            len(bars),
            bars[0].start.astimezone(MOSCOW),
            bars[-1].start.astimezone(MOSCOW),
            gaps,
        )


def git_version() -> dict:
    def git(*args):
        return check_output(
            ["git", *args], cwd=PROJECT_ROOT, stderr=DEVNULL, text=True, timeout=5
        ).strip()

    try:
        return {
            "commit": git("rev-parse", "HEAD"),
            "dirty": bool(git("status", "--porcelain")),
        }
    except (OSError, SubprocessError):
        return {"commit": None, "dirty": None}


def data_hash(candles: list[Candle]) -> str:
    fingerprint = hashlib.sha256()
    for bar in candles:
        prices = (bar.open, bar.high, bar.low, bar.close, bar.volume)
        row = [bar.start.isoformat(), *(str(value.normalize()) for value in prices)]
        fingerprint.update((",".join(row) + "\n").encode("ascii"))
    return fingerprint.hexdigest()


def draw_equity(
    path: Path, symbol: str, panels: list[tuple[str, dict[str, Backtest]]]
) -> None:
    figure = Figure(
        figsize=(11, 1 + 3 * len(panels)), layout="constrained", facecolor="white"
    )
    FigureCanvasAgg(figure)
    axes = figure.subplots(len(panels), 1, squeeze=False, sharex=True, sharey=True)[
        :, 0
    ]
    label = next(iter(panels[0][1])) if len(panels) == 1 else "сравнение стратегий"
    figure.suptitle(
        f"{symbol} · капитал · {label}",
        x=0.08,
        ha="left",
        fontsize=17,
        fontweight="bold",
    )
    for axis, (timeframe, strategies) in zip(axes, panels, strict=True):
        for name, result in strategies.items():
            color = "#646f82" if name == "Buy & Hold" else "#057e75"
            equity = result.equity
            axis.plot(
                [time for time, _ in equity],
                [float(value) for _, value in equity],
                label=name,
                color=color,
                linewidth=1.3,
            )
        axis.set_title(timeframe, loc="left", fontweight="bold")
        axis.set_ylabel("Капитал, ₽")
        axis.yaxis.set_major_formatter(StrMethodFormatter("{x:,.0f}"))
        axis.grid(axis="y", color="#dbe3eb", linewidth=0.7)
        for spine in ("top", "right", "left"):
            axis.spines[spine].set_visible(False)
        axis.spines["bottom"].set_color("#b3bfcd")
        axis.legend(loc="best", frameon=False, ncols=2)
    locator = AutoDateLocator(tz=MOSCOW, minticks=4, maxticks=8)
    bottom = axes[-1]
    bottom.xaxis.set_major_locator(locator)
    bottom.xaxis.set_major_formatter(ConciseDateFormatter(locator, tz=MOSCOW))
    bottom.set_xlabel("Дата по Москве")
    figure.savefig(path, dpi=160)


def write_report(
    output: Path | None,
    symbol: str,
    candles: list[Candle],
    rules: Execution,
    results: dict[tuple[str, str], Backtest],
    metadata: dict,
) -> Path:
    models_root = MODELS_DIR if output is None else output / "models"
    comparison_root = COMPARISONS_DIR if output is None else output / "comparisons"
    ticker = symbol.split("@", maxsplit=1)[0]
    start, end = (date.fromisoformat(item) for item in metadata["period_msk"])
    period = f"{start}_to_{end - timedelta(days=1)}"
    periods = metadata["sma_periods_in_bars"]
    variants = {
        frame: f"{values['fast']}-{values['slow']}" for frame, values in periods.items()
    }
    baseline_parameters = metadata["buy_and_hold_parameters"]
    models = {
        "M5 Buy & Hold": ModelResult(
            "buy_and_hold", "M5", baseline_parameters, results["M5", "Buy & Hold"]
        ),
        **{
            f"{frame} SMA": ModelResult("sma", frame, parameters, results[frame, "SMA"])
            for frame, parameters in periods.items()
        },
    }
    prefixes = {}
    for name, model in models.items():
        settings = (
            f"SMA{variants[model.timeframe]}"
            if model.model == "sma"
            else f"entry{baseline_parameters['entry_after_bars']}"
        )
        prefixes[name] = (
            models_root
            / model.model
            / "results"
            / f"{ticker}_{model.timeframe}_{settings}_{period}"
        )
    comparison = (
        comparison_root
        / EXPERIMENT
        / f"{ticker}_M5-M15_SMA{variants['M5']}_{variants['M15']}_entry{baseline_parameters['entry_after_bars']}_{period}"
    )
    all_prefixes = [*prefixes.values(), comparison]
    for prefix in all_prefixes:
        prefix.parent.mkdir(parents=True, exist_ok=True)
    summary = {
        f"{frame} {name}": metrics(result, rules.initial_cash)
        for (frame, name), result in results.items()
    }
    common = {
        **metadata,
        "experiment": EXPERIMENT,
        "created_at_msk": datetime.now(MOSCOW).isoformat(timespec="seconds"),
        "git": git_version(),
        "m5_sha256": data_hash(candles),
        "versions": {
            name: version(name)
            for name in ("tradebot", "finam-sdk", "matplotlib", "psycopg")
        },
        "execution": asdict(rules),
    }
    if rules.commission_bps is None:
        common["commission_model"] = "finam_investor_26_14"
    with FileLock(comparison_root / ".runs.lock"), ExitStack() as stack:
        suffix = next_version(all_prefixes)
        targets = {
            name: prefix.with_name(f"{prefix.name}_{suffix}")
            for name, prefix in prefixes.items()
        }
        comparison = comparison.with_name(f"{comparison.name}_{suffix}")
        drafts = {}
        for name, target in targets.items():
            draft = Path(
                stack.enter_context(
                    TemporaryDirectory(prefix=".building-", dir=target.parent)
                )
            )
            drafts[draft] = target
            model = models[name]
            write_model_result(
                draft,
                symbol,
                model,
                {
                    **common,
                    "run_version": suffix,
                    "metrics": summary[name],
                    "comparison": Path(
                        relpath(comparison / "summary.json", target)
                    ).as_posix(),
                },
            )

        draft = Path(
            stack.enter_context(
                TemporaryDirectory(prefix=".building-", dir=comparison.parent)
            )
        )
        drafts[draft] = comparison
        write_coverage(draft / "coverage.csv", candles)
        draw_equity(
            draft / "equity.png",
            symbol,
            [
                (frame, {name: results[frame, name] for name in ("Buy & Hold", "SMA")})
                for frame in periods
            ],
        )
        links = {
            name: Path(relpath(target / "summary.json", comparison)).as_posix()
            for name, target in targets.items()
        }
        write_json(
            draft / "summary.json",
            {
                **common,
                "run_version": suffix,
                "strategies": summary,
                "model_results": links,
            },
        )
        index = [
            f"# Сравнение SMA и Buy & Hold для {symbol}",
            "",
            f"Период {start} — {end - timedelta(days=1)}. Версия {suffix}.",
            "",
            "| Стратегия | Доходность | Максимальная просадка |",
            "|---|---:|---:|",
        ]
        for name, link in links.items():
            values = summary[name]
            index.append(
                f"| [{name}]({link}) | {values['return_percent']:+.2f}% | "
                f"{values['max_drawdown_percent']:.2f}% |"
            )
        index.extend(
            (
                "",
                "[График сравнения](equity.png) · [Покрытие свечей](coverage.csv) · [Сводка](summary.json)",
            )
        )
        (draft / "README.md").write_text("\n".join(index) + "\n", encoding="utf-8")
        publish_run(drafts)
    for frame, name in results:
        values = summary[f"{frame} {name}"]
        print(
            f"{frame:3} {name:10} {values['return_percent']:+.2f}% | "
            f"просадка {values['max_drawdown_percent']:.2f}% | закрыто сделок {values['closed_trades']}"
        )
    return comparison


def write_trade_csv(output: Path, result: Backtest) -> None:
    with (output / "trades.csv").open("w", newline="", encoding="utf-8-sig") as file:
        writer = csv.writer(file, delimiter=";")
        writer.writerow(field.name for field in fields(Fill))
        writer.writerows(asdict(fill).values() for fill in result.fills)
    if result.account_fees:
        with (output / "account_fees.csv").open(
            "w", newline="", encoding="utf-8-sig"
        ) as file:
            writer = csv.writer(file, delimiter=";")
            writer.writerow(("charged_at_msk", "fee_rub"))
            writer.writerows((at.isoformat(), fee) for at, fee in result.account_fees)


def write_model_result(
    output: Path, symbol: str, model: ModelResult, report: dict
) -> None:
    strategy = "SMA" if model.model == "sma" else "Buy & Hold"
    write_trade_csv(output, model.backtest)
    draw_equity(
        output / "equity.png", symbol, [(model.timeframe, {strategy: model.backtest})]
    )
    write_json(
        output / "summary.json",
        {
            **report,
            "strategy": strategy,
            "timeframe": model.timeframe,
            "parameters": model.parameters,
        },
    )


def write_coverage(path: Path, candles: list[Candle]) -> None:
    with path.open("w", newline="", encoding="utf-8-sig") as file:
        writer = csv.writer(file, delimiter=";")
        writer.writerow(
            ("date_msk", "bars_m5", "first_open_msk", "last_open_msk", "intraday_gaps")
        )
        writer.writerows(coverage_rows(candles))


def write_json(path: Path, report: dict) -> None:
    path.write_text(
        json.dumps(report, ensure_ascii=False, indent=2, default=str), encoding="utf-8"
    )
