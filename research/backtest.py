"""Reproduce the ETF trading study with fixed rules and a next-session execution price."""
from collections import deque
from pathlib import Path
import json

import numpy as np
import pandas as pd

ROOT = Path(__file__).parent
DATA = ROOT / 'data'
OUT = ROOT / 'results'
SYMBOLS = ['NIFTYBEES', 'JUNIORBEES', 'GOLDBEES', 'BANKBEES']
START = '2017-01-02'
END = '2026-11-30'
CASH_RATE = .06
TRADING_DAYS = 252
STT = np.array([.00001, .00001, 0, .00001])
EXCHANGE_AND_SEBI_WITH_GST = (.0000307 + .000001) * 1.18
STAMP = .00015
SLIPPAGE = .001
DP = 15.04  # Zerodha mutual-fund unit debit: standard ₹15.34 less ₹0.25 plus GST on that discount.
PERIODS = [('2017–19', '2017', '2019'), ('2020–22', '2020', '2022'), ('2023–26 YTD', '2023', '2026-11-30')]


def load_prices():
    frames = {}
    for symbol in SYMBOLS:
        raw = json.loads((DATA / f'{symbol}.json').read_text(encoding='utf-8'))
        date = pd.to_datetime(raw['timestamp'], unit='s', utc=True).tz_convert('Asia/Kolkata').normalize().tz_localize(None)
        frames[symbol] = pd.DataFrame(raw['indicators']['quote'][0], index=date).loc['2016':END]
    fixes = []
    for file in sorted(DATA.glob('NSE_*.csv')):
        date = pd.Timestamp(file.stem.split('_')[1])
        source = pd.read_csv(file).rename(columns={
            'TckrSymb': 'SYMBOL', 'SctySrs': 'SERIES', 'OpnPric': 'OPEN',
            'ClsPric': 'CLOSE', 'TtlTradgVol': 'TOTTRDQTY'})
        for item in source[source.SERIES.eq('EQ')].itertuples():
            if date not in frames[item.SYMBOL].index:
                continue
            ratio = {'GOLDBEES': 100, 'BANKBEES': 10, 'NIFTYBEES': 10}.get(item.SYMBOL, 1)
            if date >= pd.Timestamp('2019-12-19'):
                ratio = 1
            frame = frames[item.SYMBOL]
            for field, observed in [('open', item.OPEN / ratio), ('close', item.CLOSE / ratio),
                                    ('volume', item.TOTTRDQTY * ratio)]:
                previous = frame.at[date, field]
                if pd.isna(previous) or not np.isclose(previous, observed, atol=.0001):
                    fixes.append((date, item.SYMBOL, field, previous, observed))
                frame.at[date, field] = observed
    pd.DataFrame(fixes, columns=['date', 'symbol', 'field', 'raw', 'official']).to_csv(OUT / 'price_corrections.csv', index=False)
    prices = {field: pd.DataFrame({k: v[field] for k, v in frames.items()})
              for field in ['open', 'close', 'volume']}
    invalid = (prices['open'].isna().any(axis=1) | prices['open'].le(0).any(axis=1)
               | prices['close'].isna().any(axis=1) | prices['volume'].le(0).any(axis=1))
    prices['open'].loc[invalid].to_csv(OUT / 'excluded_sessions.csv')
    for field, frame in prices.items():
        prices[field] = frame.loc[~invalid]
    return prices


def monthly_ridge(close):
    """Fit once per calendar year on month-end observations with completed forward labels."""
    equity = close.NIFTYBEES
    gold = close.GOLDBEES
    features = pd.DataFrame({
        'month': equity.pct_change(21),
        'quarter': equity.pct_change(63),
        'year': equity.pct_change(252),
        'volatility': equity.pct_change().rolling(21).std(),
        'relative_gold': gold.pct_change(63) - equity.pct_change(63),
    })
    month_ends = equity.groupby(equity.index.to_period('M')).tail(1).index
    forward = equity.shift(-21) / equity - 1 - ((1 + CASH_RATE) ** (21 / TRADING_DAYS) - 1)
    available = pd.Series(equity.index, index=equity.index).shift(-21)
    result = pd.Series(False, index=close.index)
    result.loc[:] = equity.gt(equity.rolling(200).mean())
    for year in range(2020, close.index.year.max() + 1):
        start = pd.Timestamp(year, 1, 1)
        eligible = month_ends.intersection(available[available < start].index)
        train = features.loc[eligible].dropna()
        if len(train) < 24:
            continue
        mean, scale = train.mean(), train.std().replace(0, 1)
        x = ((train - mean) / scale).to_numpy()
        y = forward.loc[train.index].to_numpy()
        coefficient = np.linalg.solve(x.T @ x + 10 * np.eye(x.shape[1]), x.T @ (y - y.mean()))
        test = features.loc[str(year)]
        result.loc[test.index] = ((test - mean) / scale).to_numpy() @ coefficient + y.mean() > 0
    return result


def strategies(close):
    dates = close.index
    previous_month = dates.to_period('M').to_series(index=dates).shift()
    month_open = dates.to_period('M') != previous_month
    first = pd.Series(np.arange(len(dates)), index=dates).groupby(dates.to_period('M')).transform('min')
    last = pd.Series(np.arange(len(dates)), index=dates).groupby(dates.to_period('M')).transform('max')
    calendar = ((np.arange(len(dates)) - first) < 3) | ((last - np.arange(len(dates))) < 2)
    weekly = dates.to_period('W').to_series(index=dates).ne(dates.to_period('W').to_series(index=dates).shift())
    equity = close.NIFTYBEES
    configs = {}

    def add(name, weights, cadence=month_open, band=.005, already_lagged=False):
        if not isinstance(weights, pd.DataFrame):
            weights = pd.DataFrame(np.broadcast_to(weights, close.shape).copy(), index=dates, columns=SYMBOLS)
        if not already_lagged:
            weights = weights.shift(1)
        configs[name] = (weights.fillna(0), np.asarray(cadence), band)

    def one_asset(signal):
        target = close * 0
        target['NIFTYBEES'] = signal.astype(float)
        return target

    add('Cash 6%', [0, 0, 0, 0])
    add('Nifty buy and hold', [1, 0, 0, 0])
    add('Gold buy and hold', [0, 0, 1, 0])
    add('Conservative 35/20/45', [.35, 0, .20, 0], band=.05)
    add('Core 55/25/20', [.55, 0, .25, 0], band=.05)
    add('Growth 75/20/5', [.75, 0, .20, 0], band=.05)
    add('Aggressive 70/15/15', [.70, .15, .15, 0], band=.05)
    for window in (150, 200, 250):
        add(f'Nifty SMA {window}', one_asset(equity.gt(equity.rolling(window).mean())))
        base = close * 0
        base['NIFTYBEES'] = .55 * equity.gt(equity.rolling(window).mean())
        base['GOLDBEES'] = .25
        add(f'Core with SMA {window}', base, band=.05)
    for months in (6, 12):
        add(f'Nifty TS momentum {months}m', one_asset(equity.pct_change(21 * months).gt((1 + CASH_RATE) ** (months / 12) - 1)))
        ranking = close.pct_change(21 * months).rank(axis=1, ascending=False, method='first')
        add(f'ETF relative momentum {months}m', ranking.le(1).astype(float))
    for days in (5, 20):
        prior = equity.pct_change(days)
        add(f'Nifty reversal {days}d', one_asset(prior.lt(0)), weekly)
    spread = np.log(close.JUNIORBEES / equity)
    spread_z = (spread - spread.rolling(63).mean()) / spread.rolling(63).std()
    pair = close * 0
    pair.NIFTYBEES = spread_z.ge(1).astype(float)
    pair.JUNIORBEES = spread_z.le(-1).astype(float)
    add('ETF pairs long-only proxy', pair, weekly)
    add('Turn of month', one_asset(calendar), np.ones(len(dates), dtype=bool), already_lagged=True)
    volatility = equity.pct_change().rolling(21).std() * np.sqrt(TRADING_DAYS)
    for threshold in (.18, .25):
        add(f'Volatility gate {threshold:.0%}', one_asset(volatility.le(threshold)))
    add('Annual walk-forward ridge', one_asset(monthly_ridge(close)))
    return configs


def simulate(prices, configuration, capital=1_000_000, friction=1, fill='open', ledger=False,
             cash_rate=CASH_RATE, historical_units=(10, 1, 100, 10)):
    weights, cadence, band = configuration
    dates = prices['close'].loc[START:END].index
    closes = prices['close'].loc[dates].to_numpy()
    fills = prices[fill].loc[dates].to_numpy()
    weights = weights.loc[dates].to_numpy()
    cadence = pd.Series(cadence, index=prices['close'].index).loc[dates].to_numpy()
    units = np.zeros(4)
    lots = [deque() for _ in SYMBOLS]
    cash = capital
    records = []
    gains = []
    previous = dates[0]
    rate_path = prices.get('cash_index')
    for i, date in enumerate(dates):
        elapsed = (date - previous).days
        previous = date
        yield_today = ((1 + cash_rate) ** (elapsed / 365.25) - 1 if cash_rate is not None
                       else rate_path.loc[date])
        interest = cash * yield_today
        cash += interest
        traded = cost = orders = 0
        if cadence[i] or i == 0:
            trade_price = fills[i]
            before = cash + units @ trade_price
            target = weights[i]
            prior_prices = closes[max(i - 1, 0)]
            prior_weights = units * prior_prices / (cash - interest + units @ prior_prices)
            if np.any(np.abs(prior_weights - target) > band):
                increment = np.array(historical_units) if date < pd.Timestamp('2019-12-19') else np.ones(4)
                target_units = np.floor(before * target / trade_price / increment) * increment
                # Sales fund purchases. Reserve the cost of buy orders before sizing them.
                for j in range(4):
                    sell = units[j] - target_units[j]
                    if sell <= 0:
                        continue
                    notional = sell * trade_price[j]
                    stt = notional * STT[j] * friction
                    fee = (notional * (EXCHANGE_AND_SEBI_WITH_GST + SLIPPAGE) + DP) * friction + stt
                    cash += notional - fee
                    units[j] -= sell
                    traded += notional
                    orders += 1
                    cost += fee
                    if ledger:
                        remaining = sell
                        while remaining > 1e-9:
                            quantity, basis, bought = lots[j][0]
                            matched = min(remaining, quantity)
                            long = date > bought + pd.DateOffset(years=1)
                            kind = ('gold_' if j == 2 else 'equity_') + ('long' if long else 'short')
                            proceeds = trade_price[j] - (fee - stt) / sell
                            gains.append((date, kind, matched * (proceeds - basis)))
                            if matched == quantity:
                                lots[j].popleft()
                            else:
                                lots[j][0] = (quantity - matched, basis, bought)
                            remaining -= matched
                for j in range(4):
                    rate = (EXCHANGE_AND_SEBI_WITH_GST + SLIPPAGE + STAMP) * friction
                    maximum = np.floor(cash / (trade_price[j] * (1 + rate)) / increment[j]) * increment[j]
                    buy = min(target_units[j] - units[j], maximum)
                    if buy <= 0:
                        continue
                    notional = buy * trade_price[j]
                    fee = notional * rate
                    cash -= notional + fee
                    units[j] += buy
                    traded += notional
                    orders += 1
                    cost += fee
                    if ledger:
                        lots[j].append((buy, (notional + fee) / buy, date))
        value = cash + units @ closes[i]
        records.append((value, traded, cost, orders, cash, interest))
    frame = pd.DataFrame(records, index=dates, columns=['value', 'traded', 'cost', 'orders', 'cash', 'interest'])
    frame['ret'] = frame.value.div(frame.value.shift(fill_value=capital)) - 1
    frame['turnover'] = frame.traded.div(frame.value.shift(fill_value=capital))
    frame['cost_fraction'] = frame.cost.div(frame.value.shift(fill_value=capital))
    if ledger:
        for j in range(4):
            if units[j] == 0:
                continue
            proceeds = closes[-1, j] * (1 - EXCHANGE_AND_SEBI_WITH_GST - SLIPPAGE) - DP / units[j]
            for size, basis, bought in lots[j]:
                kind = ('gold_' if j == 2 else 'equity_') + ('long' if dates[-1] > bought + pd.DateOffset(years=1) else 'short')
                gains.append((dates[-1], kind, size * (proceeds - basis)))
    return frame, pd.DataFrame(gains, columns=['date', 'kind', 'gain'])


def summarize(frame):
    r = frame.ret
    years = ((r.index[-1] - r.index[0]).days + 1) / 365.25
    path = (1 + r).cumprod()
    annual = (1 + r).groupby(r.index.year).prod() - 1
    full = annual.loc[annual.index != 2026]
    full = full if len(full) else annual
    excess = r - (1 + CASH_RATE) ** (r.index.to_series().diff().dt.days.fillna(0) / 365.25) + 1
    is_cash = frame.traded.sum() == 0 and frame.cash.equals(frame.value)
    return {
        'cagr': path.iloc[-1] ** (1 / years) - 1,
        'vol': r.std() * np.sqrt(TRADING_DAYS) if not is_cash else 0,
        'sharpe': excess.mean() / excess.std() * np.sqrt(TRADING_DAYS) if not is_cash else np.nan,
        'drawdown': (path / path.cummax().clip(lower=1) - 1).min(),
        'worst_year': full.idxmin(),
        'worst_return': full.min(),
        'turnover': frame.turnover.sum() / years,
        'cost_drag': frame.cost_fraction.sum() / years,
        'cash_weight': (frame.cash / frame.value).mean(),
        'orders_per_year': frame.orders.sum() / years,
        'good_days_05': r.ge(.005).mean(),
        'good_days_1': r.ge(.01).mean(),
    }


def taxable_path(frame, gains, slab=.208, exemption=125_000, business=False):
    """Illustrative current-law rates, fiscal-year netting within each statutory loss class."""
    keys = ['gold_short', 'equity_short', 'gold_long', 'equity_long']
    rates = np.array([slab, .20 * 1.04, .125 * 1.04, .125 * 1.04])
    fy = frame.index.to_period('Y-MAR')
    tax = frame.interest * slab
    fiscal_rows = []
    carry = []
    for year, group in frame.groupby(fy):
        rows = gains.loc[gains.date.dt.to_period('Y-MAR').eq(year)] if len(gains) else gains
        amounts = rows.groupby('kind').gain.sum().reindex(keys, fill_value=0).to_numpy(dtype=float)
        carry = [entry for entry in carry if year.year - entry[0] <= 8]
        current_losses = [(year.year, j < 2, -value) for j, value in enumerate(amounts) if value < 0]
        if business:
            # Illustrative realized stock-in-trade subtotal (separate from ordinary cash interest).
            net = amounts.sum()
            losses = sum(entry[2] for entry in carry)
            realized_tax = max(0, net - losses) * slab
            remaining_loss = max(0, losses - net)
            carry = [(year.year, True, remaining_loss)] if remaining_loss else []
        else:
            amounts = np.maximum(amounts, 0)
            unused = []
            for origin, short, loss in carry + current_losses:
                # Short capital loss may offset either class; long loss only long gain.
                for j in (range(4) if short else range(2, 4)):
                    applied = min(loss, amounts[j])
                    amounts[j] -= applied
                    loss -= applied
                if loss:
                    unused.append((origin, short, loss))
            carry = unused
            amounts[-1] = max(0, amounts[-1] - exemption)
            realized_tax = amounts @ rates
        tax.loc[group.index[-1]] += realized_tax
        fiscal_rows.append((str(year), rows.gain.sum(), group.interest.sum(), realized_tax))
    previous = (frame.value / (1 + frame.ret))
    return frame.ret - tax / previous, pd.DataFrame(fiscal_rows, columns=['fy', 'realized_gain', 'interest', 'gain_tax'])


def assess():
    OUT.mkdir(exist_ok=True)
    prices = load_prices()
    rate = pd.read_csv(ROOT / 'factors' / 'data' / 'cash_ohlc.csv', parse_dates=['date']).set_index('date').close
    prices['cash_index'] = rate.reindex(prices['close'].index).ffill().pct_change().fillna(0)
    prices['cash_index'].loc[START] = 0
    configurations = strategies(prices['close'])
    results, paths, stress, tax_results, subperiods = {}, {}, [], [], []
    ladder = ['Conservative 35/20/45', 'Core 55/25/20', 'Growth 75/20/5', 'Aggressive 70/15/15']
    for name, config in configurations.items():
        frame, gains = simulate(prices, config, ledger=True)
        base_frame, base_gains = frame, gains
        results[name] = summarize(frame)
        paths[name] = frame.ret
        for label, start, end in PERIODS:
            subperiods.append({'strategy': name, 'period': label, **summarize(frame.loc[start:end])})
        for multiplier in (2, 3):
            test, _ = simulate(prices, config, friction=multiplier)
            stress.append({'strategy': name, 'scenario': f'{multiplier}x costs', **summarize(test)})
        test, _ = simulate(prices, config, fill='close')
        stress.append({'strategy': name, 'scenario': 'next close fills', **summarize(test)})
        if name in ladder or name in ['Cash 6%', 'Nifty buy and hold', 'Nifty SMA 200', 'Core with SMA 200']:
            for cash_rate in (0, .04, None):
                test, _ = simulate(prices, config, cash_rate=cash_rate)
                label = 'Nifty 1D Rate Index cash proxy' if cash_rate is None else f'cash yields {cash_rate:.0%}'
                stress.append({'strategy': name, 'scenario': label, **summarize(test)})
        for capital in ([300_000, 1_000_000, 5_000_000] if name in ladder else [1_000_000]):
            if capital == 1_000_000:
                frame, gains = base_frame, base_gains
            else:
                frame, gains = simulate(prices, config, capital=capital, ledger=True)
            for scenario, slab, exemption, business in [
                ('base', .208, 125_000, False), ('higher slab / used exemption', .312, 0, False),
                ('business top slab', .312, 0, True),
            ]:
                net, fy = taxable_path(frame, gains, slab, exemption, business)
                years = ((net.index[-1] - net.index[0]).days + 1) / 365.25
                result = (1 + net).prod() ** (1 / years) - 1
                tax_results.append((name, capital, scenario, summarize(frame)['cagr'], result))
                if name == 'Core 55/25/20' and capital == 1_000_000 and scenario == 'base':
                    fy.to_csv(OUT / 'core_tax_ledger.csv', index=False)
    daily = pd.DataFrame(paths)
    daily.to_csv(OUT / 'daily_returns.csv')
    pd.DataFrame(results).T.to_csv(OUT / 'strategy_results.csv')
    pd.DataFrame(stress).to_csv(OUT / 'stress.csv', index=False)
    pd.DataFrame(subperiods).to_csv(OUT / 'periods.csv', index=False)
    pd.DataFrame(tax_results, columns=['strategy', 'capital', 'tax_case', 'pre_tax', 'after_tax']).to_csv(OUT / 'tax_results.csv', index=False)
    pd.DataFrame({name: summarize(simulate(prices, configurations[name])[0].loc['2020':])
                  for name in ['Annual walk-forward ridge', 'Nifty SMA 200', 'Nifty buy and hold']}).T.to_csv(OUT / 'ml_oos.csv')

    annual = (1 + daily).groupby(daily.index.year).prod() - 1
    vol = daily.groupby(daily.index.year).std()[['Nifty buy and hold']] * np.sqrt(TRADING_DAYS)
    annual['nifty_vol'] = vol.iloc[:, 0]
    annual['regime'] = pd.cut(annual['Nifty buy and hold'], [-np.inf, -.05, .10, np.inf], labels=['bear', 'sideways', 'bull'])
    annual['vol_regime'] = np.where(annual.nifty_vol > annual.loc[2017:2025, 'nifty_vol'].median(), 'high', 'low')
    annual.to_csv(OUT / 'calendar_regimes.csv')
    prices['open'].mul(prices['volume']).loc['2026':].describe().to_csv(OUT / 'notional_2026.csv')
    estimate_significance(daily)


def estimate_significance(daily):
    names = [name for name in daily if name not in ['Cash 6%', 'Nifty buy and hold', 'Gold buy and hold']]
    base = ['Core 55/25/20' if name.startswith('Core') or name[:3] in ('Con', 'Gro', 'Agg') else 'Nifty buy and hold' for name in names]
    differences = daily[names].to_numpy() - daily[base].to_numpy()
    deviations = differences.std(axis=0, ddof=1)
    usable = deviations > 0
    names = np.asarray(names)[usable].tolist()
    x = differences[:, usable]
    denom = x.std(axis=0, ddof=1)
    ir = x.mean(axis=0) / denom * np.sqrt(TRADING_DAYS)
    rng = np.random.default_rng(28026)
    rows = []
    for block in (21, 63):
        blocks = rng.integers(0, len(x), size=(4000, int(np.ceil(len(x) / block))))
        null_max = np.empty(len(blocks))
        core_ci = np.empty(len(blocks))
        core = (daily['Core 55/25/20'] - daily['Nifty buy and hold']).to_numpy()
        for i, starts in enumerate(blocks):
            index = ((starts[:, None] + np.arange(block)) % len(x)).ravel()[:len(x)]
            sample = x[index]
            null_max[i] = np.max((sample.mean(axis=0) - x.mean(axis=0)) / denom) * np.sqrt(TRADING_DAYS)
            core_ci[i] = core[index].mean() * TRADING_DAYS
        rows.append({'block': block, 'count': len(names), 'expected_max': null_max.mean(),
                     'critical_95': np.quantile(null_max, .95), 'observed_best': names[np.argmax(ir)],
                     'observed_ir': float(ir.max()), 'global_p': (1 + np.count_nonzero(null_max >= ir.max())) / (1 + len(null_max)),
                     'core_annual_active_mean': core.mean() * TRADING_DAYS,
                     'core_active_ci_low': np.quantile(core_ci, .025), 'core_active_ci_high': np.quantile(core_ci, .975)})
    pd.DataFrame(rows).to_csv(OUT / 'multiple_testing.csv', index=False)
    pd.Series(ir, index=names, name='active_ir').to_csv(OUT / 'active_ir.csv')


if __name__ == '__main__':
    assess()
