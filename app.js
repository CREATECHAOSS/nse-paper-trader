"use strict";

const byId = (id) => document.getElementById(id);
const sources = [...document.querySelectorAll("[data-source]")];
const metrics = [...document.querySelectorAll("[data-metric]")];
const ranges = [...document.querySelectorAll("[data-range]")];
const capitalButtons = [...document.querySelectorAll("[data-capital]")];
const navLinks = [...document.querySelectorAll(".navigation a")];
const canvas = byId("performance-chart");
const context = canvas.getContext("2d");
const stage = byId("chart-stage");
const tooltip = byId("chart-tooltip");
const selectedLine = "#1a785c";
const benchmarkLine = "#956625";
const sleeveColors = ["#208264", "#c18543", "#5973ab", "#996a99", "#618948"];
const cashColor = "#82928c";
const fullCurrency = new Intl.NumberFormat("en-IN", { style: "currency", currency: "INR", maximumFractionDigits: 0 });
const tradeCurrency = new Intl.NumberFormat("en-IN", { style: "currency", currency: "INR", minimumFractionDigits: 2, maximumFractionDigits: 2 });
const quantityFormat = new Intl.NumberFormat("en-IN", { maximumFractionDigits: 3 });
const dateFormat = new Intl.DateTimeFormat("en-IN", { day: "numeric", month: "short", year: "numeric", timeZone: "UTC" });
const monthFormat = new Intl.DateTimeFormat("en-IN", { month: "short", year: "2-digit", timeZone: "UTC" });
const yearFormat = new Intl.DateTimeFormat("en-IN", { year: "numeric", timeZone: "UTC" });
const chartLimit = 6000;
const fallbackCapital = 1000000;
const preferencesKey = "india-etf-paper-view-v1";

const view = {
  data: null,
  model: null,
  capital: fallbackCapital,
  source: "historical",
  metric: "nav",
  range: "5",
  chart: null,
  hover: null,
};

function currency(value) { return Number.isFinite(value) ? fullCurrency.format(value) : "—"; }
function price(value) { return Number.isFinite(value) ? tradeCurrency.format(value) : "—"; }
function quantity(value) { return Number.isFinite(value) ? quantityFormat.format(value) : "—"; }

function percent(value, { signed = false, digits = 2 } = {}) {
  if (!Number.isFinite(value)) return "—";
  const prefix = signed && value > 0 ? "+" : "";
  return `${prefix}${(value * 100).toFixed(digits)}%`;
}

function sessionTime(value) {
  return typeof value === "string" ? Date.parse(`${value}T00:00:00Z`) : NaN;
}

function sessionDate(value) {
  const stamp = sessionTime(value);
  return Number.isFinite(stamp) ? dateFormat.format(stamp) : "—";
}

function setText(id, value) { byId(id).textContent = value; }

function setReturn(id, value) {
  const target = byId(id);
  target.textContent = percent(value, { signed: true });
  target.classList.toggle("positive", Number.isFinite(value) && value > 0);
  target.classList.toggle("negative", Number.isFinite(value) && value < 0);
}

function recordElement(name, text, className) {
  const element = document.createElement(name);
  if (text !== undefined) element.textContent = text;
  if (className) element.className = className;
  return element;
}

function accountFor(model) { return model?.accounts?.[String(view.capital)]; }
function historyFor(model) { return model?.historical?.history; }

function selectModel(id) {
  const model = view.data.models.find((item) => item.id === id);
  if (!model) return;
  view.model = model;
  byId("model-select").value = id;
  savePreferences();
  render();
}

function readPreferences() {
  try { return JSON.parse(localStorage.getItem(preferencesKey)) || {}; }
  catch { return {}; }
}

function savePreferences() {
  try { localStorage.setItem(preferencesKey, JSON.stringify({ model: view.model?.id, capital: view.capital })); }
  catch { /* The dashboard also works with browser storage disabled. */ }
}

function showFeed(message, retry = false) {
  setText("feed-detail", message);
  byId("feed-message").hidden = !message;
  byId("retry-feed").hidden = !retry;
}

function status(dot, value) {
  dot.classList.toggle("status-idle", value === "idle");
  dot.classList.toggle("status-error", value === "error");
}

function defaultModel(data, priorId) {
  return data.models.find((item) => item.id === priorId)
    || data.models.find((item) => item.id === data.defaultModel)
    || data.models.find((item) => item.kind === "paper" && /50.?50|balanced/i.test(`${item.id} ${item.name}`))
    || data.models.find((item) => item.kind === "paper")
    || data.models[0];
}

async function loadData() {
  byId("retry-feed").disabled = true;
  try {
    const response = await fetch("data/dashboard.json", { cache: "no-cache", credentials: "omit" });
    if (!response.ok) throw new Error("Snapshot unavailable");
    const data = await response.json();
    if (data.version !== 1 || !Array.isArray(data.models) || !data.models.length) throw new Error("Snapshot invalid");
    view.data = data;
    const preferences = readPreferences();
    view.capital = data.capitals?.includes(preferences.capital) ? preferences.capital : fallbackCapital;
    view.model = defaultModel(data, preferences.model);
    const modelSelect = byId("model-select");
    const groups = new Map();
    for (const model of data.models) {
      const name = model.group || "Other models";
      if (!groups.has(name)) {
        const group = document.createElement("optgroup");
        group.label = name;
        groups.set(name, group);
      }
      const option = recordElement("option", model.name);
      option.value = model.id;
      groups.get(name).append(option);
    }
    modelSelect.replaceChildren(...groups.values());
    modelSelect.value = view.model.id;
    modelSelect.disabled = false;
    const market = data.market || {};
    const overdue = market.nextSession && Date.now() > Date.parse(`${market.nextSession}T21:30:00+05:30`);
    setText("market-date", market.session ? sessionDate(market.session) : "Awaiting data");
    status(byId("feed-header").querySelector(".status-dot"), market.status === "ready" && !overdue ? "ready" : "idle");
    if (market.status === "stale") {
      showFeed(market.detail || "Market data is delayed. This view shows the last verified snapshot.", true);
    } else if (overdue) {
      showFeed("The latest scheduled session has not been verified. Showing the last confirmed paper book.", true);
    } else if (market.status !== "ready") {
      showFeed(market.detail || "Paper tracking is waiting for its first verified market session.");
    } else {
      showFeed("");
    }
    render();
  } catch {
    setText("market-date", "Unavailable");
    status(byId("feed-header").querySelector(".status-dot"), "error");
    showFeed("The latest dashboard snapshot could not be loaded.", true);
    setText("chart-subtitle", "Waiting for the dashboard snapshot.");
    setText("chart-empty", "Chart data is currently unavailable.");
    byId("chart-empty").hidden = false;
    setText("allocation-note", "Allocation data is currently unavailable.");
    setText("signal-note", "Try loading the dashboard again.");
    setText("activity-empty", "The paper ledger is currently unavailable.");
    byId("models-body").firstElementChild.firstElementChild.textContent = "Model data is currently unavailable.";
  } finally {
    byId("retry-feed").disabled = false;
  }
}

function render() {
  if (!view.model) return;
  for (const button of capitalButtons) button.setAttribute("aria-pressed", Number(button.dataset.capital) === view.capital);
  renderPaper();
  renderModels();
  renderChart();
}

function renderPaper() {
  const account = accountFor(view.model);
  const allTrades = Array.isArray(account?.trades) ? account.trades : [];
  setText("paper-nav", currency(account?.equity));
  setText("paper-capital", `Starting capital ₹${view.capital / 100000} lakh`);
  setReturn("paper-return", account?.return);
  const start = account?.startDate || view.data.paperStart;
  setText("paper-start", account && start ? `Since ${sessionDate(start)}` : "Since paper inception");
  setReturn("paper-drawdown", account?.drawdown);
  setText("paper-fills", account ? quantity(allTrades.length) : "—");
  setText("fill-summary", account ? "For this model and capital" : "Research model only");

  const allocation = (account?.holdings || []).filter((holding) => Number.isFinite(holding.weight) && holding.weight > 0)
    .map((holding, index) => ({ ...holding, color: sleeveColors[index % sleeveColors.length] }));
  if (Number.isFinite(account?.cash) && account.cash > 0 && account.equity > 0) {
    allocation.push({ symbol: "Cash", weight: account.cash / account.equity, color: cashColor });
  }
  const weightTotal = allocation.reduce((total, asset) => total + asset.weight, 0);
  const list = byId("allocation-list");
  const bar = byId("allocation-bar");
  list.replaceChildren();
  bar.replaceChildren();
  bar.hidden = !allocation.length;
  setText("allocation-note", account ? "Holdings in the paper account" : "This model has no paper account.");
  for (const asset of allocation) {
    const piece = recordElement("span");
    piece.style.backgroundColor = asset.color;
    piece.style.flexBasis = percent(asset.weight / weightTotal, { digits: 4 });
    bar.append(piece);
    const line = recordElement("li");
    const dot = recordElement("i", undefined, "asset-dot");
    dot.style.backgroundColor = asset.color;
    dot.setAttribute("aria-hidden", "true");
    const label = recordElement("span", asset.symbol);
    const weight = recordElement("strong", percent(asset.weight, { digits: 1 }));
    line.append(dot, label, weight);
    list.append(line);
  }

  const planned = Array.isArray(account?.plannedOrders) ? account.plannedOrders : [];
  const nextText = typeof account?.nextAction === "string" ? account.nextAction.trim() : "";
  const planList = byId("planned-orders");
  planList.replaceChildren(...planned.map((order) => {
    const units = Number.isFinite(order.units) ? ` · ${quantity(order.units)} units estimated` : "";
    const target = Number.isFinite(order.weight) ? ` · ${percent(order.weight, { digits: 0 })} target` : "";
    const date = order.date ? ` · ${sessionDate(order.date)}` : "";
    return recordElement("li", `${tradeSide(order.side)} ${order.symbol || ""}${units}${target}${date}`);
  }));
  planList.hidden = !planned.length;
  const hold = /^hold/i.test(nextText) && !planned.length;
  setText("signal-title", planned.length ? "Planned paper orders" : "Next paper action");
  const plannedSession = planned.length && account.nextSession ? ` · ${sessionDate(account.nextSession)}` : "";
  setText("signal-note", nextText ? nextText + plannedSession : (account ? "No order is scheduled in the latest snapshot." : "Research and benchmark models do not place paper orders."));
  status(byId("signal-dot"), hold ? "ready" : "idle");

  const trades = allTrades.slice().reverse();
  const ordersBody = byId("orders-body");
  ordersBody.replaceChildren(...trades.map((trade) => {
    const row = recordElement("tr");
    const fill = recordElement("td");
    fill.append(recordElement("span", "Paper fill", "fill-badge"));
    row.append(...[sessionDate(trade.date), trade.symbol, tradeSide(trade.side), quantity(trade.units), price(trade.price), price(trade.fees)].map((value) => recordElement("td", value)), fill);
    return row;
  }));
  byId("orders-wrap").hidden = !trades.length;
  byId("activity-empty").hidden = !!trades.length;
  setText("activity-note", "Paper orders fill using verified daily prices.");
  setText("activity-empty", account ? "No simulated orders have filled for this model and starting capital." : "This comparison model has no paper orders.");
}

function tradeSide(value) {
  return typeof value === "string" && value ? value.slice(0, 1).toUpperCase() + value.slice(1).toLowerCase() : "—";
}

function renderModels() {
  const body = byId("models-body");
  body.replaceChildren(...view.data.models.map((model) => {
    const selected = model.id === view.model.id;
    const row = recordElement("tr", undefined, selected ? "model-active" : "");
    const label = recordElement("td");
    const button = recordElement("button", model.name, "row-select");
    button.type = "button";
    button.dataset.model = model.id;
    button.setAttribute("aria-pressed", selected);
    const group = model.kind === "paper" ? "Paper model" : model.kind === "benchmark" ? "Benchmark" : "Research only";
    label.append(button, recordElement("span", [group, model.risk].filter(Boolean).join(" · "), "row-detail"));
    const historical = model.historical;
    const paper = accountFor(model);
    row.append(label, ...[historical?.cagr, historical?.vol, historical?.drawdown, paper?.return].map((value, index) => {
      const color = index === 3 && Number.isFinite(value) ? (value > 0 ? "positive" : value < 0 ? "negative" : "") : "";
      return recordElement("td", percent(value, { signed: index === 3 }), color);
    }));
    return row;
  }));
  const rangeText = typeof view.data.comparisonNote === "string" ? view.data.comparisonNote : "Historical simulations. Paper returns use separate virtual accounts.";
  setText("comparison-range", rangeText);
  setText("model-rules-title", `${view.model.name} rules`);
  setText("model-description", typeof view.model.description === "string" ? view.model.description : "");
  const rules = Array.isArray(view.model.rules) ? view.model.rules.filter((item) => typeof item === "string") : [];
  const rulesList = byId("rules-list");
  rulesList.replaceChildren(...rules.map((rule) => recordElement("li", rule)));
  rulesList.hidden = !rules.length;
  byId("model-rules").hidden = !view.model.description && !rules.length;
}

function benchmark() {
  return view.data.models.find((model) => model.id === "nifty-buy-and-hold");
}

function readSeries(raw, color, name) {
  if (!Array.isArray(raw)) return { name, color, points: [] };
  let peak = 0;
  const points = [];
  let priorTime = -Infinity;
  for (const [date, value] of raw) {
    const time = sessionTime(date);
    if (!Number.isFinite(time) || !Number.isFinite(value) || value < 0 || time <= priorTime) continue;
    peak = Math.max(peak, value);
    points.push({ date, time, value, drawdown: peak ? value / peak - 1 : 0 });
    priorTime = time;
  }
  return { name, color, points: points.slice(-chartLimit) };
}

function chartRange(series) {
  const latest = series[0].points.at(-1)?.time;
  const earliest = series[0].points[0]?.time;
  if (!Number.isFinite(latest)) return [];
  const startDate = new Date(latest);
  if (view.range !== "all" && view.source === "historical") startDate.setUTCFullYear(startDate.getUTCFullYear() - Number(view.range));
  const requestedStart = view.range === "all" || view.source === "paper" ? earliest : Math.max(earliest, +startDate);
  let start = requestedStart;

  // A displayed benchmark uses the same starting date and scale as the selected model.
  const comparison = series[1];
  if (comparison?.points.length) {
    const benchmarkDates = new Set(comparison.points.map((point) => point.time));
    const common = series[0].points.find((point) => point.time >= requestedStart && benchmarkDates.has(point.time));
    if (common) start = common.time;
    else series = [series[0]];
  }
  return series.map((line) => {
    const inRange = line.points.filter((point) => point.time >= start && point.time <= latest);
    const base = inRange[0]?.value;
    const points = inRange.map((point) => ({
      ...point,
      plotted: view.metric === "drawdown" ? point.drawdown : view.source === "historical" && base > 0 ? point.value * view.capital / base : point.value,
    }));
    return { ...line, points };
  }).filter((line) => line.points.length);
}

function renderChart() {
  for (const button of sources) button.setAttribute("aria-pressed", button.dataset.source === view.source);
  for (const button of metrics) button.setAttribute("aria-pressed", button.dataset.metric === view.metric);
  for (const button of ranges) button.setAttribute("aria-pressed", button.dataset.range === view.range);
  byId("range-control").hidden = view.source === "paper";
  const other = benchmark();
  const paper = view.source === "paper";
  const input = paper ? accountFor(view.model)?.history : historyFor(view.model);
  const measured = [readSeries(input, selectedLine, view.model.name)];
  if (!paper && other && other.id !== view.model.id) measured.push(readSeries(historyFor(other), benchmarkLine, other.name));
  const series = chartRange(measured);
  const empty = byId("chart-empty");
  empty.hidden = !!series.length;
  canvas.tabIndex = series.length ? 0 : -1;
  view.hover = null;
  hideTooltip();
  if (!series.length) {
    empty.textContent = paper ? "No paper history is available for this selection." : "No historical series is available for this model.";
    view.chart = null;
    setText("chart-subtitle", paper ? "Paper account history" : "Historical simulation");
    setText("chart-note", "");
    byId("chart-legend").replaceChildren();
    drawChart();
    return;
  }
  const points = series[0].points;
  const start = points[0];
  const end = points.at(-1);
  setText("chart-subtitle", `${paper ? "Paper account" : "Historical simulation"} · ${sessionDate(start.date)}${start.time === end.time ? "" : ` – ${sessionDate(end.date)}`}`);
  const chartNote = view.metric === "drawdown" ? "Measured from each series’ prior peak." : !paper ? "Each series starts at the selected capital." : "Simulated account value after any posted fees.";
  setText("chart-note", chartNote);
  byId("chart-legend").replaceChildren(...series.map((line) => {
    const label = recordElement("span", undefined, "legend-item");
    const swatch = recordElement("i");
    swatch.style.backgroundColor = line.color;
    swatch.setAttribute("aria-hidden", "true");
    label.append(swatch, document.createTextNode(line.name));
    return label;
  }));
  const values = series.flatMap((line) => line.points.map((point) => point.plotted));
  const observedMin = Math.min(...values);
  const observedMax = Math.max(...values);
  const padding = view.metric === "drawdown" ? Math.max(0.01, Math.abs(observedMin) / 10) : Math.max(observedMax * 0.035, (observedMax - observedMin) / 12, 1);
  const low = view.metric === "drawdown" ? observedMin - padding : Math.max(0, observedMin - padding);
  const high = view.metric === "drawdown" ? 0 : observedMax + padding;
  view.chart = { series, start: start.time, end: end.time, low, high };
  drawChart();
}

function compactCurrency(value) {
  if (value >= 10000000) return `₹${+(value / 10000000).toFixed(1)}Cr`;
  if (value >= 100000) return `₹${+(value / 100000).toFixed(1)}L`;
  if (value >= 1000) return `₹${+(value / 1000).toFixed(1)}k`;
  return currency(value);
}

function chartFormat(value) {
  return view.metric === "drawdown" ? percent(value) : currency(value);
}

function drawChart() {
  if (!context) return;
  const width = canvas.clientWidth;
  const height = canvas.clientHeight;
  if (!width || !height) return;
  const ratio = Math.min(window.devicePixelRatio || 1, 2);
  canvas.width = Math.round(width * ratio);
  canvas.height = Math.round(height * ratio);
  context.setTransform(ratio, 0, 0, ratio, 0, 0);
  const chart = view.chart;
  if (!chart) return;
  const left = width < 400 ? 54 : 61;
  const right = width - 13;
  const top = 14;
  const bottom = height - 27;
  const single = chart.start === chart.end;
  const x = (time) => single ? (left + right) / 2 : left + (time - chart.start) * (right - left) / (chart.end - chart.start);
  const y = (value) => bottom - (value - chart.low) * (bottom - top) / (chart.high - chart.low);
  chart.geometry = { left, right, top, bottom, x, y };

  context.font = "11px Segoe UI, sans-serif";
  context.fillStyle = "#52665a";
  context.strokeStyle = "#e5ebe3";
  context.lineWidth = 1;
  context.textAlign = "right";
  context.textBaseline = "middle";
  const divisions = 4;
  for (let i = 0; i <= divisions; i++) {
    const value = chart.high - i * (chart.high - chart.low) / divisions;
    const pos = Math.floor(y(value)) + 0.5;
    context.beginPath();
    context.moveTo(left, pos);
    context.lineTo(right, pos);
    context.stroke();
    context.fillText(view.metric === "drawdown" ? percent(value, { digits: 0 }) : compactCurrency(value), left - 6, pos);
  }
  context.textAlign = "center";
  context.textBaseline = "top";
  const span = chart.end - chart.start;
  const xTicks = single ? 1 : span < 3 * 86400000 ? 2 : width < 450 ? 3 : 5;
  const labelFormat = span > 8 * 365 * 86400000 ? yearFormat : span > 120 * 86400000 ? monthFormat : dateFormat;
  for (let i = 0; i < xTicks; i++) {
    const time = xTicks === 1 ? chart.start : chart.start + span * i / (xTicks - 1);
    const position = x(time);
    const text = labelFormat.format(time);
    const half = context.measureText(text).width / 2;
    context.fillText(text, Math.max(half + 1, Math.min(position, width - half - 1)), bottom + 8);
  }

  // The selected line is drawn last so it remains visible where both indices overlap.
  for (const line of chart.series.slice().reverse()) {
    const first = line.points[0];
    const final = line.points.at(-1);
    const isSelected = line === chart.series[0];
    if (isSelected && line.points.length > 1) {
      const fill = context.createLinearGradient(0, top, 0, bottom);
      fill.addColorStop(0, "#2b967a27");
      fill.addColorStop(1, "#2b967a04");
      context.beginPath();
      context.moveTo(x(first.time), view.metric === "drawdown" ? top : bottom);
      for (const point of line.points) context.lineTo(x(point.time), y(point.plotted));
      context.lineTo(x(final.time), view.metric === "drawdown" ? top : bottom);
      context.closePath();
      context.fillStyle = fill;
      context.fill();
    }
    context.beginPath();
    context.moveTo(x(first.time), y(first.plotted));
    for (const point of line.points.slice(1)) context.lineTo(x(point.time), y(point.plotted));
    context.lineJoin = "round";
    context.lineCap = "round";
    context.strokeStyle = line.color;
    context.lineWidth = isSelected ? 2.2 : 1.4;
    context.stroke();
    context.beginPath();
    context.arc(x(final.time), y(final.plotted), isSelected ? 3 : 2.3, 0, 2 * Math.PI);
    context.fillStyle = line.color;
    context.fill();
  }
  if (view.hover !== null) drawCursor(chart, width);
}

function nearestIndex(points, time) {
  let lower = 0;
  let upper = points.length - 1;
  while (lower < upper) {
    const mid = (lower + upper) >> 1;
    if (points[mid].time < time) lower = mid + 1;
    else upper = mid;
  }
  if (lower > 0 && Math.abs(points[lower - 1].time - time) < Math.abs(points[lower].time - time)) return lower - 1;
  return lower;
}

function drawCursor(chart, width) {
  const { left, right, top, bottom, x, y } = chart.geometry;
  const point = chart.series[0].points[view.hover];
  if (!point) return;
  const position = x(point.time);
  context.beginPath();
  context.setLineDash([3, 4]);
  context.strokeStyle = "#82958b";
  context.lineWidth = 1;
  context.moveTo(position, top);
  context.lineTo(position, bottom);
  context.stroke();
  context.setLineDash([]);

  const timeLabel = sessionDate(point.date);
  const dateElement = recordElement("time", timeLabel);
  dateElement.dateTime = point.date;
  const descriptions = [];
  tooltip.replaceChildren(dateElement);
  for (const line of chart.series) {
    const paired = line.points[nearestIndex(line.points, point.time)];
    if (!paired || paired.time !== point.time) continue;
    context.beginPath();
    context.arc(position, y(paired.plotted), 4.5, 0, 2 * Math.PI);
    context.fillStyle = "white";
    context.fill();
    context.strokeStyle = line.color;
    context.lineWidth = 2;
    context.stroke();
    const value = chartFormat(paired.plotted);
    const row = recordElement("div", undefined, "tooltip-row");
    row.append(recordElement("span", line.name), recordElement("strong", value));
    tooltip.append(row);
    descriptions.push(`${line.name} ${value}`);
  }
  tooltip.hidden = false;
  const available = right - left;
  const placeAfter = position < left + available / 2;
  const side = placeAfter ? position + 9 : position - tooltip.offsetWidth - 9;
  tooltip.style.left = `${Math.max(2, Math.min(width - tooltip.offsetWidth - 2, side))}px`;
  tooltip.style.top = `${top + 4}px`;
  setText("chart-accessible", `${timeLabel}. ${descriptions.join(". ")}`);
}

function hideTooltip() {
  tooltip.hidden = true;
  setText("chart-accessible", "");
}

function updateChart() {
  if (view.model) renderChart();
}

for (const button of capitalButtons) button.addEventListener("click", () => {
  view.capital = Number(button.dataset.capital);
  savePreferences();
  render();
});
for (const button of sources) button.addEventListener("click", () => { view.source = button.dataset.source; updateChart(); });
for (const button of metrics) button.addEventListener("click", () => { view.metric = button.dataset.metric; updateChart(); });
for (const button of ranges) button.addEventListener("click", () => { view.range = button.dataset.range; updateChart(); });
for (const link of navLinks) link.addEventListener("click", () => {
  for (const other of navLinks) other.removeAttribute("aria-current");
  link.setAttribute("aria-current", "location");
});
byId("model-select").addEventListener("change", (event) => selectModel(event.target.value));
byId("models-body").addEventListener("click", (event) => {
  const button = event.target.closest(".row-select");
  if (!button) return;
  selectModel(button.dataset.model);
  const replacement = [...byId("models-body").querySelectorAll(".row-select")].find((item) => item.dataset.model === button.dataset.model);
  replacement?.focus({ preventScroll: true });
});
byId("retry-feed").addEventListener("click", loadData);

function pointAtPointer(event) {
  const chart = view.chart;
  if (!chart?.geometry) return;
  const { left, right } = chart.geometry;
  const location = event.clientX - canvas.getBoundingClientRect().left;
  const fraction = Math.max(0, Math.min(1, (location - left) / (right - left)));
  const time = chart.start + fraction * (chart.end - chart.start);
  const index = nearestIndex(chart.series[0].points, time);
  if (view.hover === index && !tooltip.hidden) return;
  view.hover = index;
  drawChart();
}

canvas.addEventListener("pointermove", pointAtPointer);
canvas.addEventListener("pointerdown", pointAtPointer);
canvas.addEventListener("pointerleave", (event) => {
  if (event.pointerType === "touch") return;
  view.hover = null;
  hideTooltip();
  drawChart();
});
canvas.addEventListener("blur", () => { view.hover = null; hideTooltip(); drawChart(); });
canvas.addEventListener("keydown", (event) => {
  const points = view.chart?.series[0].points;
  if (!points || !["ArrowLeft", "ArrowRight", "Home", "End", "Escape"].includes(event.key)) return;
  event.preventDefault();
  if (event.key === "Escape") {
    view.hover = null;
    hideTooltip();
  } else if (event.key === "Home" || event.key === "End") {
    view.hover = event.key === "Home" ? 0 : points.length - 1;
  } else {
    const step = event.key === "ArrowLeft" ? -1 : 1;
    const current = view.hover === null ? (step < 0 ? points.length : -1) : view.hover;
    view.hover = Math.max(0, Math.min(points.length - 1, current + step));
  }
  drawChart();
});

if ("ResizeObserver" in window) new ResizeObserver(drawChart).observe(stage);
else window.addEventListener("resize", drawChart);
loadData();
