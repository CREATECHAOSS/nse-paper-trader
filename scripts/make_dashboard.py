"""Generate the versioned dashboard bundle from research and verified market data."""

import argparse
from datetime import date
import json
import math
from pathlib import Path
import re
import sys
from urllib.parse import urlparse

import numpy as np
import pandas as pd

from paper_accounts import PaperRules, paper_book, proxy_book
from strategy_history import guidance, timeline


SITE = Path(__file__).resolve().parents[1]
SHARED_RESEARCH = SITE.parent / "research"
START = date(2026, 11, 30)
CAPITALS = [300_000, 1_000_000, 5_000_000]
CORE_SYMBOLS = ("NIFTYBEES", "JUNIORBEES", "GOLDBEES", "BANKBEES")
MARKET_SYMBOLS = (*CORE_SYMBOLS, "MOM100")
DEFAULT_MODEL = "next50-midcap-50-50"
AGGRESSIVE = (
    ("full-nifty-50", "Nifty 50", {"NIFTYBEES": 1}),
    ("full-nifty-next-50", "Nifty Next 50", {"JUNIORBEES": 1}),
    ("full-midcap-100", "Midcap 100 (MOM100)", {"MOM100": 1}),
    (DEFAULT_MODEL, "50% Next 50 / 50% Midcap", {"JUNIORBEES": .5, "MOM100": .5}),
    ("nifty-next50-midcap-40-30-30", "40% Nifty 50 / 30% Next 50 / 30% Midcap",
     {"NIFTYBEES": .4, "JUNIORBEES": .3, "MOM100": .3}),
    ("full-etf-momentum-6m", "100% in trailing 6-month ETF winner", None),
)
FACTOR_WATCHLIST = {
    "momentum": ("Nifty 200 Momentum 30", "2020-08-25"),
    "quality": ("Nifty 200 Quality 30", "2018-04-17"),
    "value": ("Nifty 500 Value 50", "2018-10-24"),
    "low_volatility": ("Nifty 100 Low Volatility 30", "2016-07-08"),
}
FUNDING = .07
ROLL = .012
COLLATERAL = .045
MARKET_HOSTS = {"nseindia.com", "nseindia.in", "www.nseindia.com", "www.nseindia.in",
                "archives.nseindia.com", "nsearchives.nseindia.com", "nsearchives.nseindia.in"}
TRI_HOSTS = {"niftyindices.com", "www.niftyindices.com"}


def model_id(name):
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")


def endpoint_history(values, cadence):
    if not len(values):
        return []
    periods = values.index.to_period(cadence)
    endpoints = values.groupby(periods).tail(1)
    endpoints = pd.concat([values.iloc[:1], endpoints])
    endpoints = endpoints[~endpoints.index.duplicated()]
    return [[day.date().isoformat(), round(float(value), 4)] for day, value in endpoints.items()]


def account_history(accounts):
    for account in accounts.values():
        dates, values = zip(*account["history"])
        levels = pd.Series(values, index=pd.DatetimeIndex(dates))
        account["history"] = endpoint_history(levels, "W")
        for trade in account.get("trades", []):
            trade.pop("referencePrice", None)
            trade["price"] = round(trade["price"], 2)
    return accounts


def clean_number(value):
    return float(value) if pd.notna(value) and math.isfinite(float(value)) else None


def historical(row, nav, **fields):
    return {
        "cagr": clean_number(row.get("cagr")), "vol": clean_number(row.get("vol")),
        "sharpe": clean_number(row.get("sharpe")), "drawdown": clean_number(row.get("drawdown")),
        "worstYear": clean_number(row.get("worst_year")), "worstReturn": clean_number(row.get("worst_return")),
        "turnover": clean_number(row.get("turnover")), "costDrag": clean_number(row.get("cost_drag")),
        "history": endpoint_history(nav, "M"), **fields,
    }


def load_seed_prices(seed_root):
    bars = {}
    for symbol in MARKET_SYMBOLS:
        raw = json.loads((seed_root / "data" / f"{symbol}.json").read_text(encoding="utf-8"))
        dates = pd.to_datetime(raw["timestamp"], unit="s", utc=True).tz_convert("Asia/Kolkata")
        index = dates.normalize().tz_localize(None)
        bars[symbol] = pd.DataFrame(raw["indicators"]["quote"][0], index=index).loc["2016":START.isoformat()]
    for source in sorted((seed_root / "data").glob("NSE_*.csv")):
        session = pd.Timestamp(source.stem.removeprefix("NSE_"))
        data = pd.read_csv(source).rename(columns={
            "TckrSymb": "SYMBOL", "SctySrs": "SERIES", "OpnPric": "OPEN",
            "ClsPric": "CLOSE", "TtlTradgVol": "TOTTRDQTY",
        })
        for item in data[data.SERIES.eq("EQ")].itertuples():
            # The historical study reconciled the four core funds with these archived rows.
            if item.SYMBOL not in CORE_SYMBOLS or session not in bars[item.SYMBOL].index:
                continue
            divisor = {"GOLDBEES": 100, "BANKBEES": 10, "NIFTYBEES": 10}.get(item.SYMBOL, 1)
            if session >= pd.Timestamp("2019-12-19"):
                divisor = 1
            bars[item.SYMBOL].loc[session, ["open", "close", "volume"]] = [
                item.OPEN / divisor, item.CLOSE / divisor, item.TOTTRDQTY * divisor,
            ]
    prices = {field: pd.DataFrame({symbol: bars[symbol][field] for symbol in MARKET_SYMBOLS}).sort_index()
              for field in ("open", "close", "volume")}
    valid = prices["open"].loc[:, CORE_SYMBOLS].gt(0).all(axis=1)
    valid &= prices["close"].loc[:, CORE_SYMBOLS].gt(0).all(axis=1)
    valid &= prices["volume"].loc[:, CORE_SYMBOLS].gt(0).all(axis=1)
    return {field: values.loc[valid] for field, values in prices.items()}


def is_authoritative(url, hosts):
    parsed = urlparse(url)
    return parsed.scheme == "https" and parsed.hostname in hosts


def load_market(market_dir):
    status = json.loads((market_dir / "market_status.json").read_text(encoding="utf-8"))
    observed = pd.read_csv(market_dir / "market_ohlcv.csv", parse_dates=["date"])
    observed = observed.loc[observed.symbol.isin(MARKET_SYMBOLS) & observed.date.ge(pd.Timestamp(START))]
    expected = {date.fromisoformat(value) for value in status.get("expected_sessions", [])}
    missing = {date.fromisoformat(value) for value in status.get("missing_sessions", [])}
    last = date.fromisoformat(status.get("last_session") or START.isoformat())
    sessions = {}
    for stamp, group in observed.groupby("date", sort=True):
        session = stamp.date()
        if session > last:
            break
        if session in missing:
            break
        if session > START and (session not in expected or any(gap < session and gap > START for gap in missing)):
            break
        if set(group.symbol) != set(MARKET_SYMBOLS) or group.symbol.duplicated().any():
            break
        if not group.source_url.map(lambda url: is_authoritative(url, MARKET_HOSTS)).all():
            break
        if not np.isfinite(group[["open", "close", "volume"]].to_numpy()).all():
            break
        if not group[["open", "close", "volume"]].gt(0).all().all():
            break
        prices = group.set_index("symbol")
        sessions[session] = {field: prices[field].to_dict() for field in ("open", "close")}
    if START not in sessions:
        raise ValueError(f"A complete official NSE seed session for {START} is required")

    as_of = max(sessions)
    upcoming = sorted({date.fromisoformat(day) for day in status.get("upcoming_sessions", []) if day})
    upcoming = [day for day in upcoming if day > as_of]
    next_due = min((day for day in expected if day > as_of), default=upcoming[0] if upcoming else None)
    stale = as_of != last or any(day > as_of for day in expected | missing)
    return sessions, upcoming, expected, {
        "session": as_of.isoformat(), "status": "stale" if stale else "ready",
        "detail": "A later session needs verified NSE data; books are paused." if stale else "Official NSE end-of-day snapshot verified.",
        "checkedAt": status.get("checked_at"), "nextSession": next_due.isoformat() if next_due else None,
        "source": "NSE Capital Market bhavcopy",
    }


def load_proxy_levels(seed_root, market_dir, last):
    source = seed_root / "factors" / "data" / "nifty50_tri.csv"
    prior = pd.read_csv(source, parse_dates=["date"]).set_index("date").tri.sort_index().loc[:START.isoformat()]
    verified = market_dir / "benchmark_tri.csv"
    if verified.exists():
        recent = pd.read_csv(verified, parse_dates=["date"])
        valid = recent.source_url.map(lambda url: is_authoritative(url, TRI_HOSTS))
        valid &= np.isfinite(recent.close) & recent.close.gt(0)
        latest = recent.loc[valid].drop_duplicates("date").set_index("date").close.sort_index()
        latest = latest.loc[START.isoformat():last.isoformat()]
    else:
        latest = pd.Series(dtype=float)
    combined = pd.concat([prior, latest]).sort_index()
    combined = combined[~combined.index.duplicated(keep="last")]
    return prior, {stamp.date(): value for stamp, value in combined.loc[START.isoformat():].items()}


def core_rule(name, backtest):
    if "SMA" in name:
        window = name.rsplit(" ", 1)[-1]
        description = f"Review monthly. Hold equity while it closes above its {window}-session moving average."
        if name.startswith("Core"):
            description += " Keep the core gold sleeve and move gated equity to cash."
        return description, "Moderate", "monthly", name
    if "TS momentum" in name:
        months = name.split()[-1].removesuffix("m")
        return f"Review monthly. Hold Nifty only when its {months}-month gain beats the matching cash hurdle.", "High", "monthly", name
    if "relative momentum" in name:
        months = name.split()[-1].removesuffix("m")
        return f"Review monthly. Hold the strongest of the four ETFs over {months} months.", "High", "monthly", name
    if "reversal" in name:
        days = name.split()[-1].removesuffix("d")
        return f"Review weekly. Hold Nifty when its latest {days}-session price return is negative.", "High", "weekly", name
    if "Volatility gate" in name:
        threshold = name.split()[-1]
        return f"Review monthly. Hold Nifty while its recent annualised volatility is at or below {threshold}.", "High", "monthly", name
    specific = {
        "Cash 6%": ("Hold modeled cash accruing at 6% a year.", "Low", "monthly"),
        "Nifty buy and hold": ("Hold the broad Nifty 50 ETF in the paper account.", "High", "monthly"),
        "Gold buy and hold": ("Hold the gold ETF in the paper account.", "High", "monthly"),
        "Conservative 35/20/45": ("Target 35% Nifty, 20% gold and 45% cash with a 5-point band.", "Low", "monthly"),
        "Core 55/25/20": ("Target 55% Nifty, 25% gold and 20% cash with a 5-point band.", "Moderate", "monthly"),
        "Growth 75/20/5": ("Target 75% Nifty, 20% gold and 5% cash with a 5-point band.", "High", "monthly"),
        "Aggressive 70/15/15": ("Target 70% Nifty, 15% Next 50 and 15% gold with a 5-point band.", "High", "monthly"),
        "ETF pairs long-only proxy": ("Review a weekly relative-price spread and buy the lagging ETF after a one-standard-deviation move.", "High", "weekly"),
        "Turn of month": ("Hold Nifty for the last two and first three scheduled sessions of each month.", "High", "daily"),
        "Annual walk-forward ridge": ("Refit a fixed ridge model each year on completed data. Review the predicted excess return monthly.", "High", "monthly"),
    }
    return *specific[name], name


def trade_cadence(cadence, previous, current):
    if cadence == "monthly":
        return (previous.year, previous.month) != (current.year, current.month)
    if cadence == "weekly":
        return previous.isocalendar()[:2] != current.isocalendar()[:2]
    return True


def calendar_weight(day, dates):
    sessions = [session for session in dates if (session.year, session.month) == (day.year, day.month)]
    position = sessions.index(day)
    return {"NIFTYBEES": 1} if position < 3 or len(sessions) - position <= 2 else {}


def weight_row(config, day):
    values = config[0].loc[pd.Timestamp(day)]
    return {symbol: float(weight) for symbol, weight in values.items() if weight > 0}


def plans_for_model(name, cadence, fixed, configurations, dates, sessions, next_day, stale):
    weights = configurations.get(name)
    targets = {}
    for prior, current in zip(sessions, list(sessions)[1:]):
        if prior != START and not trade_cadence(cadence, prior, current):
            continue
        if name == "Turn of month":
            targets[current] = calendar_weight(current, dates)
        elif fixed is None:
            targets[current] = weight_row(weights, current)
        else:
            targets[current] = fixed

    if stale:
        return targets, {"weights": None, "date": None, "detail": "Paused while a market session is missing"}
    if next_day is None:
        return targets, {"weights": None, "date": None, "detail": "Await the verified trading calendar"}
    previous = max(sessions)
    if previous != START and not trade_cadence(cadence, previous, next_day):
        return targets, {"weights": None, "date": next_day, "detail": f"Hold until the next {cadence} review"}
    if name == "Turn of month":
        target = calendar_weight(next_day, dates)
    elif fixed is None:
        target = weight_row(weights, next_day)
    else:
        target = fixed
    return targets, {"weights": target, "date": next_day, "detail": "Hold current allocation"}


def aggressive_paths(backtest, prices, configurations):
    midcap = {key: frame.loc[:, [*CORE_SYMBOLS, "MOM100"]].drop(columns="BANKBEES").rename(columns={"MOM100": "BANKBEES"})
              for key, frame in prices.items()}
    available = midcap["open"].gt(0).all(axis=1) & midcap["close"].gt(0).all(axis=1) & midcap["volume"].gt(0).all(axis=1)
    midcap = {key: frame.loc[available] for key, frame in midcap.items()}
    dates = midcap["close"].index
    period = dates.to_period("M").to_series(index=dates)
    monthly = period.ne(period.shift())
    paths = {}
    for identity, name, weights in AGGRESSIVE:
        if weights is None:
            source = {key: frame.loc[:, CORE_SYMBOLS] for key, frame in prices.items()}
            curve, _ = backtest.simulate(source, configurations["ETF relative momentum 6m"], fill="close")
        else:
            target = [weights.get(symbol, 0) for symbol in ("NIFTYBEES", "JUNIORBEES", "GOLDBEES", "MOM100")]
            schedule = pd.DataFrame(np.tile(target, (len(dates), 1)), columns=CORE_SYMBOLS, index=dates)
            curve, _ = backtest.simulate(midcap, (schedule, monthly, .05), fill="close", historical_units=(10, 1, 100, 1))
        paths[identity] = (name, (1 + curve.ret).cumprod() * 100)
    return paths


def benchmark_models(research_root, seed_root):
    metrics_file = research_root / "factors" / "factor_periods.csv"
    if not metrics_file.exists():
        return []
    metrics = pd.read_csv(metrics_file).loc[lambda frame: frame.window.eq("post_public")].set_index("factor")
    models = []
    for name, (label, launch) in FACTOR_WATCHLIST.items():
        normalized = research_root / "factors" / f"{name}_monthly.csv"
        file = seed_root / "factors" / "data" / f"{name}_tri.csv"
        if normalized.exists():
            path = pd.read_csv(normalized, parse_dates=["date"]).set_index("date").nav.sort_index()
        elif file.exists():
            path = pd.read_csv(file, parse_dates=["date"]).set_index("date").tri.sort_index().loc[launch:START.isoformat()]
        else:
            continue
        row = metrics.loc[name].rename({"return_pa": "cagr", "volatility_pa": "vol", "sharpe_6pct": "sharpe",
                                        "max_drawdown": "drawdown", "worst_full_year": "worst_year",
                                        "worst_full_year_return": "worst_return"})
        models.append({"id": f"index-{model_id(name)}", "name": label, "group": "Published benchmarks", "risk": "High",
                       "kind": "benchmark", "description": "Official total-return index since public launch. No fund fills or paper account.",
                       "historical": historical(row, path / path.iloc[0] * 100, source="NSE Indices published TRI"), "accounts": {}})
    return models


def build_dashboard(research_root, seed_root, market_dir):
    sys.path.insert(0, str(research_root))
    import backtest

    sessions, upcoming, expected, market = load_market(market_dir)
    last = max(sessions)
    next_day = upcoming[0] if upcoming and market["status"] == "ready" else None
    prices = load_seed_prices(seed_root)
    original_close = prices["close"].loc[:, CORE_SYMBOLS]
    original_configurations = backtest.strategies(original_close)
    live = pd.DataFrame({pd.Timestamp(day): values["close"] for day, values in sessions.items()}).T.loc[:, CORE_SYMBOLS]
    close = pd.concat([original_close.loc[:START.isoformat()].iloc[:-1], live]).sort_index()
    if next_day:
        close = close.reindex(close.index.append(pd.DatetimeIndex([next_day])))
    configurations = backtest.strategies(close)
    calendar = sorted({day.date() for day in close.index} | set(upcoming) | expected)
    results = research_root / "results"
    standard = pd.read_csv(results / "strategy_results.csv", index_col=0)
    returns = pd.read_csv(results / "daily_returns.csv", index_col=0, parse_dates=True)
    followup = pd.read_csv(results / "aggressive_real_etfs.csv", index_col="strategy")
    proxies = pd.read_csv(results / "aggressive_futures_proxy.csv").loc[lambda frame: frame.collateral.eq(COLLATERAL)].set_index("exposure")
    prior_tri, live_tri = load_proxy_levels(seed_root, market_dir, last)
    paper_rules = PaperRules(backtest.CASH_RATE, backtest.EXCHANGE_AND_SEBI_WITH_GST, backtest.STAMP, backtest.SLIPPAGE, backtest.DP)
    models = []

    def make_paper(identity, name, group, description, risk, rule, cadence, fixed, phase, band, history):
        targets, plan = plans_for_model(rule, cadence, fixed, configurations, calendar, sessions, next_day, market["status"] == "stale")
        accounts = {str(capital): paper_book(capital, START, sessions, targets, plan, phase, band, paper_rules) for capital in CAPITALS}
        return {"id": identity, "name": name, "group": group, "risk": risk, "kind": "paper", "description": description,
                "cadence": cadence, "execution": f"Next-session {phase} with modeled costs",
                "historical": history, "accounts": account_history(accounts)}

    for name, row in standard.iterrows():
        description, risk, cadence, rule = core_rule(name, backtest)
        nav = (1 + returns[name]).cumprod() * 100
        start = pd.Timestamp(backtest.START)
        if start < nav.index[0]:
            nav = pd.concat([pd.Series([100.0], index=[start]), nav])
        models.append(make_paper(model_id(name), name, "ETF research", description, risk, rule, cadence, None, "open",
                                 configurations[name][2], historical(row, nav, source="ETF research replay")))

    high_risk_paths = aggressive_paths(backtest, prices, original_configurations)
    for identity, name, fixed in AGGRESSIVE:
        description = "Review monthly and hold the strongest ETF on its trailing six-month return."
        rule = "ETF relative momentum 6m"
        band = configurations[rule][2]
        if fixed is not None:
            composition = ", ".join(f"{weight:.0%} {symbol}" for symbol, weight in fixed.items())
            description = f"Target {composition}. Review monthly with a 5-point rebalance band."
            rule = identity
            band = .05
        row = followup.loc[name]
        nav = high_risk_paths[identity][1]
        models.append(make_paper(identity, name, "Full-risk ETFs", description, "Very high", rule, "monthly", fixed, "close", band,
                                 historical(row, nav, source="Full-risk ETF replay", afterTaxCagr=clean_number(row.get("after_tax")))))

    tri_returns = prior_tri.pct_change().loc["2000":].dropna()
    elapsed = tri_returns.index.to_series().diff().dt.days.fillna(1) / 365.25
    for exposure in (1.35, 1.7):
        row = proxies.loc[exposure].rename({"max_drawdown": "drawdown"})
        ret = exposure * tri_returns - (exposure * (FUNDING + ROLL) - COLLATERAL) * elapsed
        row["vol"] = ret.std() * math.sqrt(backtest.TRADING_DAYS)
        excess = ret - ((1 + backtest.CASH_RATE) ** elapsed - 1)
        row["sharpe"] = excess.mean() / excess.std() * math.sqrt(backtest.TRADING_DAYS)
        curve = (1 + ret).cumprod() * 100
        accounts = {str(capital): proxy_book(capital, START, live_tri, exposure, FUNDING + ROLL, COLLATERAL) for capital in CAPITALS}
        models.append({"id": f"nifty-proxy-{int(exposure * 100)}", "name": f"{exposure:.2f}× Nifty futures proxy",
                       "group": "Synthetic leverage", "risk": "Extreme", "kind": "proxy",
                       "description": "Synthetic Nifty TRI exposure with assumed financing, collateral interest and roll drag. No futures contracts or fills.",
                       "historical": historical(row, curve, source="Synthetic replay from official Nifty 50 TRI"),
                       "accounts": account_history(accounts)})
    models.extend(benchmark_models(research_root, seed_root))
    for model in models:
        rule, useful, risk = guidance(model)
        model["guide"] = {"rule": rule, "upside": useful, "risk": risk,
                          **timeline(model["historical"]["history"])}
        if model["kind"] == "benchmark":
            model["guide"]["source"] = "https://www.niftyindices.com/Methodology/Method_NIFTY_Equity_Indices.pdf"
    return {"version": 1, "market": market, "paperStart": START.isoformat(), "capitals": CAPITALS,
            "defaultModel": DEFAULT_MODEL, "models": models}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    local_research = SITE / "research"
    private_seed = SITE / ".runtime" / "research"
    parser.add_argument("--research-root", type=Path, default=local_research if local_research.exists() else SHARED_RESEARCH)
    parser.add_argument("--seed-root", type=Path, default=private_seed if private_seed.exists() else SHARED_RESEARCH)
    parser.add_argument("--market-dir", type=Path, default=SITE / ".runtime" / "market")
    parser.add_argument("--output", type=Path, default=SITE / "data" / "dashboard.json")
    args = parser.parse_args()
    bundle = build_dashboard(args.research_root.resolve(), args.seed_root.resolve(), args.market_dir.resolve())
    args.output.parent.mkdir(parents=True, exist_ok=True)
    staging = args.output.with_suffix(".json.tmp")
    staging.write_text(json.dumps(bundle, ensure_ascii=False, allow_nan=False, separators=(",", ":")) + "\n", encoding="utf-8")
    staging.replace(args.output)
    print(f"{len(bundle['models'])} models, last verified session {bundle['market']['session']}")


if __name__ == "__main__":
    main()
