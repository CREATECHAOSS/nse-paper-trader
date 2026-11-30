"""Plain-language model rules and dated events derived from the published chart series."""

from collections import defaultdict


ALLOCATIONS = {
    "conservative-35-20-45": ("35% Nifty 50, 20% gold and 45% cash", "The large cash sleeve can cushion equity losses and earns an assumed yield."),
    "core-55-25-20": ("55% Nifty 50, 25% gold and 20% cash", "Gold and cash can soften an equity selloff when they hold their value."),
    "growth-75-20-5": ("75% Nifty 50, 20% gold and 5% cash", "Most of the account participates when large-company shares rise."),
    "aggressive-70-15-15": ("70% Nifty 50, 15% Nifty Next 50 and 15% gold", "The smaller-company sleeve adds upside when the rally extends beyond large companies."),
    "next50-midcap-50-50": ("50% Nifty Next 50 through JUNIORBEES and 50% Nifty Midcap 100 through MOM100", "The account has full exposure to rallies in the next tier of Indian companies and in midcaps."),
    "nifty-next50-midcap-40-30-30": ("40% Nifty 50, 30% Nifty Next 50 and 30% Nifty Midcap 100", "Exposure is spread across three size groups, so a rally can come from several parts of the market."),
}

PASSIVE = {
    "nifty-buy-and-hold": ("NIFTYBEES", "Nifty 50", "It captures broad rallies in India's largest listed companies.", "It remains invested through equity crashes and has material exposure to large sectors."),
    "full-nifty-50": ("NIFTYBEES", "Nifty 50", "It captures broad rallies in India's largest listed companies.", "It stays fully invested through selloffs. This run models a closing fill."),
    "full-nifty-next-50": ("JUNIORBEES", "Nifty Next 50", "It benefits when the next tier of large Indian companies leads the market.", "Index reshuffles and weaker liquidity in underlying shares can magnify losses."),
    "full-midcap-100": ("MOM100", "Nifty Midcap 100", "It benefits when mid-sized companies lead a broad equity rally.", "Midcaps can fall sharply together, and wider ETF spreads can make orders expensive."),
    "gold-buy-and-hold": ("GOLDBEES", "domestic gold prices", "It can benefit when gold strengthens globally or the rupee weakens.", "Gold can stagnate for years and pays no dividend. Local premiums and tracking can change."),
}

FACTORS = {
    "index-momentum": ("Ranks Nifty 200 shares using risk-adjusted six- and twelve-month price momentum and holds 30 leaders.", "Established winners can keep rising while an equity trend persists.", "A sudden reversal can punish crowded winners. This is an index result before fund costs."),
    "index-quality": ("Selects 30 Nifty 200 stocks using return on equity, leverage and stability of earnings.", "Profitable companies with strong balance sheets can hold up when business conditions weaken.", "Expensive quality stocks can lag, especially when lower-quality shares recover quickly."),
    "index-value": ("Selects 50 Nifty 500 stocks using prices relative to earnings, book value and sales, plus dividend yield.", "Returns can improve when investors reprice cheap companies or previously out-of-favor sectors.", "Cheap companies can become cheaper, and the index can concentrate in stressed sectors."),
    "index-low-volatility": ("Selects 30 Nifty 100 stocks based on their lower historical price volatility.", "Lower-volatility shares can cushion a falling equity market.", "Defensive exposure can lag sharp rallies or sell off when defensive trades become crowded."),
}

CRISES = (
    ("financial-crisis", "Global financial crisis", "2008-08", "2009-03", "RBI 2008–09 market review",
     "https://www.rbi.org.in/scripts/AnnualReportPublications.aspx?Id=897"),
    ("covid-selloff", "March 2020 selloff", "2020-02", "2020-03", "RBI COVID-19 market review",
     "https://rbi.org.in/scripts/AnnualReportPublications.aspx?Id=1286"),
)


def guidance(model):
    identity = model["id"]
    if identity in ALLOCATIONS:
        mix, useful = ALLOCATIONS[identity]
        risk = ("The equity sleeves can decline together. There is no defensive asset in this mix."
                if identity in ("next50-midcap-50-50", "nifty-next50-midcap-40-30-30")
                else "Equities and gold can fall together. Idle cash may earn less than the simulation assumes.")
        return (f"Target {mix}. At month-end, if any ETF is more than 5 percentage points off target, rebalance next session.", useful, risk)
    if identity in PASSIVE:
        ticker, exposure, useful, risk = PASSIVE[identity]
        return (f"Buy {ticker} for exposure to {exposure}. Keep the exposure through subsequent reviews.", useful, risk)
    if identity in FACTORS:
        return FACTORS[identity]
    if "-sma-" in identity:
        window = identity.rsplit("-", 1)[1]
        core = identity.startswith("core-")
        sizing = "Keep 25% in gold. Move the 55% equity sleeve to cash if the test fails." if core else "If the test fails, hold cash."
        return (f"At month-end, hold Nifty only if its closing price is above its {window}-session moving average. {sizing}",
                "A persistent fall can move some or all of the portfolio out of equities.",
                "Signals can flip in a sideways market. Waiting for a monthly review can delay an exit or miss a rebound.")
    if "-ts-momentum-" in identity:
        months = identity.rsplit("-", 1)[1].removesuffix("m")
        return (f"At month-end, hold Nifty only if its trailing {months}-month gain beats the cash hurdle for that period. Otherwise hold cash.",
                "Persistent trends can keep the model invested during a long rally or out of a prolonged decline.",
                f"The {months}-month lookback can react slowly to a turning point. A sudden recovery may start while the book is in cash.")
    if "etf-relative-momentum-" in identity or identity == "full-etf-momentum-6m":
        months = identity.rsplit("-", 1)[1].removesuffix("m")
        phase = "close" if identity.startswith("full-") else "open"
        return (f"Each month rank Nifty 50, Next 50, gold and Bank Nifty by their last {months} months of returns. Hold only the winner from the next session's {phase}.",
                "It can follow a persistent leader, including gold when it outperforms equities.",
                "It holds a winner even when every ETF has fallen. A leadership reversal can hurt, and switching generates costs.")
    if "-reversal-" in identity:
        sessions = identity.rsplit("-", 1)[1].removesuffix("d")
        return (f"Each week, buy Nifty if the last {sessions} sessions had a negative return. Otherwise hold cash.",
                "It can capture a rebound after a short, temporary selloff.",
                "Buying after a fall can add exposure during a longer decline. Weekly turnover increases trading costs.")
    if identity.startswith("volatility-gate-"):
        threshold = identity.rsplit("-", 1)[1]
        return (f"At month-end, hold Nifty only when annualized volatility from the last 21 daily returns is at or below {threshold}%. Otherwise hold cash.",
                "It can reduce exposure during sustained periods of market stress.",
                "Volatility usually rises after prices move. It can trigger a late exit and keep the book out of a rebound.")
    if identity.startswith("nifty-proxy-"):
        return (f"Apply {model['name'].split('×')[0]}× exposure to daily Nifty 50 index returns, with modeled financing, rollover costs and collateral interest.",
                "Leverage amplifies a sustained rally when gains exceed financing and rollover costs.",
                "It amplifies losses and can suffer volatility drag. This proxy has no actual contracts, margin calls or forced liquidations.")
    return {
        "cash-6": ("Apply a fixed 6% annual cash yield with no trades.", "The modeled balance grows steadily and provides a comparison hurdle.", "Real cash yields change. Inflation and taxes reduce what the balance buys."),
        "etf-pairs-long-only-proxy": ("Each week compare the Next 50-to-Nifty 50 price ratio with its last 63 sessions. Buy the laggard after a one-standard-deviation departure. Otherwise hold cash.", "A temporary divergence can pay off if the lagging ETF catches up.", "The gap can widen for structural reasons. The single long leg retains equity market risk."),
        "turn-of-month": ("Hold Nifty during the final two and first three scheduled sessions of each month. Stay in cash for the other sessions.", "It captures gains if the turn-of-month pattern persists.", "Small calendar effects can disappear. Frequent entries and exits leave more return to trading costs."),
        "annual-walk-forward-ridge": ("Refit annually using completed monthly observations. Hold Nifty when a fixed model predicts it will beat cash. The initial training period used the 200-session average rule.", "The model can combine recent returns, volatility and gold-relative returns.", "Relationships can change after training. Its scored walk-forward results lagged the simple moving-average baseline."),
    }[identity]


def timeline(points):
    """Use observed monthly endpoints, consistent with the displayed graph."""
    if len(points) < 2:
        return {"events": [], "years": []}
    by_year = defaultdict(list)
    for point in points:
        by_year[point[0][:4]].append(point)
    years = []
    for year, rows in by_year.items():
        prior = by_year.get(str(int(year) - 1))
        start = prior[-1] if prior and prior[-1][0][5:7] == "12" else rows[0]
        end = rows[-1]
        if start[0] != end[0] and start[1] > 0:
            full = end[0][5:7] == "12" and (start[0][:4] != year or start[0][5:] <= "01-07")
            years.append({"year": int(year), "start": start[0], "date": end[0], "value": end[1] / start[1] - 1, "partial": not full})

    events = []
    full_years = [year for year in years if not year["partial"]]
    if full_years:
        best = max(full_years, key=lambda year: year["value"])
        worst = min(full_years, key=lambda year: year["value"])
        for event_id, name, year in (("best-year", "Strongest calendar year", best), ("worst-year", "Weakest calendar year", worst)):
            if year is best and event_id == "worst-year":
                continue
            events.append({**year, "id": event_id, "title": name, "detail": "Change over the calendar year."})

    peak = points[0]
    deepest = (0, peak, peak)
    for point in points[1:]:
        if point[1] >= peak[1]:
            peak = point
        elif peak[1] and point[1] / peak[1] - 1 < deepest[0]:
            deepest = (point[1] / peak[1] - 1, peak, point)
    drawdown, peak, trough = deepest
    if drawdown < -0.0001:
        recovery = next((point for point in points if point[0] > trough[0] and point[1] >= peak[1]), None)
        events.append({"id": "drawdown", "title": "Deepest month-end drawdown", "date": trough[0], "start": peak[0],
                       "value": drawdown, "detail": "Decline from the prior month-end high." if recovery
                       else "Decline from the prior high. The series ended before recovering it."})
        if recovery:
            events.append({"id": "recovery", "title": "Back to the previous high", "date": recovery[0], "start": trough[0],
                           "value": recovery[1] / trough[1] - 1 if trough[1] else None,
                           "detail": "Gain from the low to the first month-end back above the prior high."})

    months = {point[0][:7]: point for point in points}
    for identity, title, start, end, source, url in CRISES:
        if start in months and end in months and months[start][1] > 0:
            base, final = months[start], months[end]
            events.append({"id": identity, "title": title, "date": final[0], "start": base[0],
                           "value": final[1] / base[1] - 1, "detail": "Model return during this market window.",
                           "source": source, "url": url})
    return {"events": sorted(events, key=lambda event: (event["date"], event["id"])), "years": years}
