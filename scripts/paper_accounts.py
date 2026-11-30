"""Replay independently paper-funded accounts using confirmed market observations."""

from dataclasses import dataclass
from datetime import date
import math


@dataclass(frozen=True)
class PaperRules:
    cash_rate: float
    exchange_fee: float
    buy_stamp: float
    slippage: float
    depository_fee: float

    def fee(self, symbol, side, notional):
        if side == "BUY":
            return notional * (self.exchange_fee + self.buy_stamp)
        stt = 0 if symbol == "GOLDBEES" else 0.00001
        return notional * (self.exchange_fee + stt) + self.depository_fee

    def execution_price(self, side, reference):
        direction = 1 if side == "BUY" else -1
        return reference * (1 + direction * self.slippage)


def select_orders(holdings, cash, marks, target, band):
    equity = cash + sum(quantity * marks[symbol] for symbol, quantity in holdings.items())
    symbols = sorted(target.keys() | holdings.keys())
    if not any(abs(holdings.get(symbol, 0) * marks[symbol] / equity - target.get(symbol, 0)) > band
               for symbol in symbols):
        return []

    orders = []
    for symbol in symbols:
        weight = target.get(symbol, 0)
        change = math.floor(equity * weight / marks[symbol]) - holdings.get(symbol, 0)
        if change:
            orders.append({"side": "BUY" if change > 0 else "SELL", "symbol": symbol, "units": abs(change)})
    return sorted(orders, key=lambda order: order["side"] == "BUY")


def fill_orders(holdings, cash, orders, prices, rules, signal_day, trade_day, phase):
    assert signal_day < trade_day, "Paper trades must follow a completed signal session"
    fills = []
    for order in orders:
        symbol, side, quantity = order["symbol"], order["side"], order["units"]
        reference = prices[symbol]
        price = rules.execution_price(side, reference)
        if side == "SELL":
            quantity = min(quantity, holdings.get(symbol, 0))
        else:
            unit_fee = rules.fee(symbol, side, reference)
            quantity = min(quantity, math.floor(cash / (price + unit_fee)))
        if not quantity:
            continue

        fees = rules.fee(symbol, side, reference * quantity)
        change = quantity if side == "BUY" else -quantity
        cash -= price * change + fees
        holdings[symbol] = holdings.get(symbol, 0) + change
        if not holdings[symbol]:
            del holdings[symbol]
        fills.append({
            "date": trade_day.isoformat(), "signalDate": signal_day.isoformat(), "side": side, "symbol": symbol,
            "units": quantity, "price": round(price, 6), "referencePrice": round(reference, 6),
            "fees": round(fees, 2), "slippage": round(abs(price - reference) * quantity, 2),
            "status": "simulated", "phase": phase,
        })
    return cash, fills


def paper_book(capital, start, sessions, targets, plan, phase, band, rules):
    holdings = {}
    cash = capital
    peak = capital
    marks = sessions[start]["close"]
    signal_day = start
    history = [[start.isoformat(), capital]]
    trades = []
    equity = capital
    for trade_day, day in sessions.items():
        if trade_day <= start:
            continue

        elapsed = (trade_day - signal_day).days / 365.25
        interest = cash * ((1 + rules.cash_rate) ** elapsed - 1)
        if trade_day in targets:
            orders = select_orders(holdings, cash, marks, targets[trade_day], band)
            cash += interest
            cash, fills = fill_orders(holdings, cash, orders, day[phase], rules, signal_day, trade_day, phase)
            trades.extend(fills)
        else:
            cash += interest

        marks = day["close"]
        equity = cash + sum(quantity * marks[symbol] for symbol, quantity in holdings.items())
        peak = max(peak, equity)
        signal_day = trade_day
        history.append([trade_day.isoformat(), round(equity, 2)])

    orders = select_orders(holdings, cash, marks, plan["weights"], band) if plan["weights"] is not None else []
    next_session = plan.get("date")
    if orders:
        verb = "Buy" if len(orders) == 1 and orders[0]["side"] == "BUY" else "Rebalance"
        next_action = f"{verb} at the next confirmed {phase}"
    elif plan["weights"] is not None:
        next_action = "Hold current allocation"
    else:
        next_action = plan["detail"]
    return {
        "equity": round(equity, 2), "cash": round(cash, 2), "return": equity / capital - 1,
        "drawdown": equity / peak - 1, "status": "paper" if len(history) > 1 else "awaiting next session",
        "nextAction": next_action, "nextSession": next_session.isoformat() if isinstance(next_session, date) else None,
        "asOf": signal_day.isoformat(), "plannedOrders": orders, "trades": trades, "history": history,
        "holdings": [{"symbol": symbol, "units": quantity, "value": round(quantity * marks[symbol], 2),
                      "weight": quantity * marks[symbol] / equity} for symbol, quantity in sorted(holdings.items())],
    }


def proxy_book(capital, start, levels, exposure, funding_and_roll, collateral):
    equity = peak = capital
    previous_day = start
    previous_level = levels.get(start)
    history = [[start.isoformat(), capital]]
    stopped = False
    for session, level in levels.items():
        if session <= start:
            continue
        if previous_level is not None:
            elapsed = (session - previous_day).days / 365.25
            daily_return = exposure * (level / previous_level - 1) - (exposure * funding_and_roll - collateral) * elapsed
            equity *= max(0, 1 + daily_return)
            peak = max(peak, equity)
            history.append([session.isoformat(), round(equity, 2)])
            if equity == 0:
                stopped = True
                break
        previous_day, previous_level = session, level
    return {
        "equity": round(equity, 2), "cash": round(equity, 2), "return": equity / capital - 1,
        "drawdown": equity / peak - 1, "status": "synthetic proxy exhausted" if stopped else "synthetic proxy",
        "nextAction": "Wait for the next official TRI close" if previous_level is not None else "Await first official TRI observation",
        "asOf": history[-1][0], "anchorAsOf": previous_day.isoformat() if previous_level is not None else None,
        "holdings": [], "trades": [], "history": history, "plannedOrders": [], "exposure": exposure,
        "syntheticNotional": round(equity * exposure, 2),
    }
