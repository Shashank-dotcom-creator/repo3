const state = {
  snapshot: null,
  stocksBySymbol: new Map(),
  allStocks: [],
  allStocksBySymbol: new Map(),
  allStocksLoaded: false,
  selectedStock: null,
  selectedDay: "latest",
  chartRange: 60,
  noticeTimer: null,
};
const STATIC_MODE = window.CLOSING_BELL_STATIC === true;

const $ = (selector) => document.querySelector(selector);
const money = new Intl.NumberFormat("en-AU", {
  style: "currency",
  currency: "AUD",
  minimumFractionDigits: 2,
  maximumFractionDigits: 3,
});
const integer = new Intl.NumberFormat("en-AU", { maximumFractionDigits: 0 });

function formatCompactMoney(value) {
  if (!Number.isFinite(value) || value <= 0) return "—";
  if (value >= 1e9) return `$${(value / 1e9).toFixed(1)}b`;
  if (value >= 1e6) return `$${(value / 1e6).toFixed(1)}m`;
  if (value >= 1e3) return `$${(value / 1e3).toFixed(0)}k`;
  return money.format(value);
}

function formatDate(value, options = { day: "numeric", month: "short", year: "numeric" }) {
  if (!value) return "—";
  const parsed = new Date(value);
  if (Number.isNaN(parsed.getTime())) return value;
  return new Intl.DateTimeFormat("en-AU", { timeZone: "Australia/Sydney", ...options }).format(parsed);
}

function formatTime(value) {
  if (!value) return "—";
  const parsed = new Date(value);
  if (Number.isNaN(parsed.getTime())) return "—";
  return new Intl.DateTimeFormat("en-AU", {
    timeZone: "Australia/Sydney",
    hour: "2-digit",
    minute: "2-digit",
  }).format(parsed);
}

function showNotice(message, isError = false) {
  const notice = $("#notice");
  notice.textContent = message;
  notice.hidden = false;
  notice.classList.toggle("error", isError);
  window.clearTimeout(state.noticeTimer);
  state.noticeTimer = window.setTimeout(() => {
    notice.hidden = true;
  }, 5500);
}

function createSvg(tag, attributes = {}) {
  const element = document.createElementNS("http://www.w3.org/2000/svg", tag);
  for (const [name, value] of Object.entries(attributes)) {
    element.setAttribute(name, String(value));
  }
  return element;
}

function drawSparkline(container, values, color) {
  container.replaceChildren();
  if (!Array.isArray(values) || values.length < 2) return;
  const width = 180;
  const height = 42;
  const low = Math.min(...values);
  const high = Math.max(...values);
  const span = high - low || 1;
  const points = values.map((value, index) => {
    const x = (index / (values.length - 1)) * width;
    const y = height - 3 - ((value - low) / span) * (height - 6);
    return [x, y];
  });
  const svg = createSvg("svg", { viewBox: `0 0 ${width} ${height}`, preserveAspectRatio: "none", "aria-hidden": "true" });
  const path = points.map(([x, y], index) => `${index ? "L" : "M"}${x.toFixed(2)} ${y.toFixed(2)}`).join(" ");
  svg.append(createSvg("path", {
    d: path,
    fill: "none",
    stroke: color,
    "stroke-width": 2,
    "stroke-linecap": "round",
    "stroke-linejoin": "round",
  }));
  container.append(svg);
}

function drawHeroIndexChart(container, values, rising) {
  container.replaceChildren();
  if (!Array.isArray(values) || values.length < 2) {
    container.textContent = "ASX 200 history is unavailable.";
    return;
  }
  const width = 560;
  const height = 150;
  const padding = { top: 10, right: 8, bottom: 20, left: 48 };
  const innerWidth = width - padding.left - padding.right;
  const innerHeight = height - padding.top - padding.bottom;
  const low = Math.min(...values);
  const high = Math.max(...values);
  const span = high - low || Math.max(Math.abs(high) * 0.01, 1);
  const points = values.map((value, index) => {
    const x = padding.left + (index / (values.length - 1)) * innerWidth;
    const y = padding.top + innerHeight - ((value - low) / span) * innerHeight;
    return [x, y];
  });
  const colour = rising ? "#91b795" : "#d58673";
  const linePath = points.map(([x, y], index) => `${index ? "L" : "M"}${x.toFixed(2)} ${y.toFixed(2)}`).join(" ");
  const areaPath = `${linePath} L${points.at(-1)[0].toFixed(2)} ${height - padding.bottom} L${points[0][0].toFixed(2)} ${height - padding.bottom} Z`;
  const svg = createSvg("svg", {
    viewBox: `0 0 ${width} ${height}`,
    preserveAspectRatio: "none",
    role: "img",
    "aria-label": `ASX 200 index level across ${values.length} recent trading sessions`,
  });
  for (let index = 0; index <= 3; index += 1) {
    const y = padding.top + (innerHeight / 3) * index;
    const level = high - (span / 3) * index;
    svg.append(createSvg("line", {
      x1: padding.left,
      x2: width,
      y1: y,
      y2: y,
      stroke: "#303632",
      "stroke-width": 1,
      "stroke-dasharray": "3 6",
    }));
    const label = createSvg("text", {
      x: 0,
      y: y + 3,
      fill: "#737b73",
      "font-size": 9,
      "font-family": "DM Mono, monospace",
    });
    label.textContent = integer.format(level);
    svg.append(label);
  }
  svg.append(createSvg("path", { d: areaPath, fill: colour, "fill-opacity": ".10" }));
  svg.append(createSvg("path", {
    d: linePath,
    fill: "none",
    stroke: colour,
    "stroke-width": 2.2,
    "stroke-linecap": "round",
    "stroke-linejoin": "round",
    vectorEffect: "non-scaling-stroke",
  }));
  const [lastX, lastY] = points.at(-1);
  svg.append(createSvg("circle", { cx: lastX, cy: lastY, r: 3.5, fill: colour }));
  const firstLabel = createSvg("text", {
    x: padding.left,
    y: height - 2,
    fill: "#737b73",
    "font-size": 8,
    "font-family": "DM Mono, monospace",
  });
  firstLabel.textContent = "60 SESSIONS AGO";
  svg.append(firstLabel);
  const lastLabel = createSvg("text", {
    x: width,
    y: height - 2,
    fill: "#737b73",
    "font-size": 8,
    "font-family": "DM Mono, monospace",
    "text-anchor": "end",
  });
  lastLabel.textContent = "LATEST CLOSE";
  svg.append(lastLabel);
  container.append(svg);
}

function drawDetailChart(container, values, rising) {
  container.replaceChildren();
  if (!Array.isArray(values) || values.length < 2) {
    container.textContent = "Not enough recent price history to draw a chart.";
    return;
  }
  const width = 760;
  const height = 166;
  const padding = { top: 10, right: 3, bottom: 11, left: 3 };
  const innerWidth = width - padding.left - padding.right;
  const innerHeight = height - padding.top - padding.bottom;
  const low = Math.min(...values);
  const high = Math.max(...values);
  const span = high - low || Math.max(Math.abs(high) * 0.02, 0.01);
  const points = values.map((value, index) => {
    const x = padding.left + (index / (values.length - 1)) * innerWidth;
    const y = padding.top + innerHeight - ((value - low) / span) * innerHeight;
    return [x, y];
  });
  const colour = rising ? "#91b795" : "#d58673";
  const linePath = points.map(([x, y], index) => `${index ? "L" : "M"}${x.toFixed(2)} ${y.toFixed(2)}`).join(" ");
  const areaPath = `${linePath} L${points.at(-1)[0].toFixed(2)} ${height} L${points[0][0].toFixed(2)} ${height} Z`;
  const svg = createSvg("svg", { viewBox: `0 0 ${width} ${height}`, preserveAspectRatio: "none", role: "img", "aria-label": "Historical daily closing prices" });
  for (let index = 1; index <= 3; index += 1) {
    const y = padding.top + (innerHeight / 3) * index;
    svg.append(createSvg("line", { x1: 0, x2: width, y1: y, y2: y, stroke: "#303632", "stroke-width": 1, "stroke-dasharray": "3 6" }));
  }
  svg.append(createSvg("path", { d: areaPath, fill: colour, "fill-opacity": ".10" }));
  svg.append(createSvg("path", {
    d: linePath,
    fill: "none",
    stroke: colour,
    "stroke-width": 2.2,
    "stroke-linecap": "round",
    "stroke-linejoin": "round",
    vectorEffect: "non-scaling-stroke",
  }));
  const [lastX, lastY] = points.at(-1);
  svg.append(createSvg("circle", { cx: lastX, cy: lastY, r: 4, fill: colour }));
  container.append(svg);
}

function companyCell(stock) {
  const wrapper = document.createElement("div");
  wrapper.className = "company-cell";
  const avatar = document.createElement("span");
  avatar.className = "company-avatar";
  avatar.textContent = stock.symbol.replace(".AX", "").slice(0, 3);
  const labels = document.createElement("span");
  const name = document.createElement("span");
  name.className = "company-name";
  name.textContent = stock.name;
  const symbol = document.createElement("span");
  symbol.className = "company-symbol";
  symbol.textContent = stock.symbol;
  labels.append(name, symbol);
  wrapper.append(avatar, labels);
  return wrapper;
}

function makeCell(className, text) {
  const cell = document.createElement("td");
  if (className) cell.className = className;
  cell.textContent = text;
  return cell;
}

function renderRows(target, list, kind) {
  const body = $(target);
  body.replaceChildren();
  if (!Array.isArray(list) || list.length === 0) {
    const row = document.createElement("tr");
    const cell = makeCell("table-empty", "No qualifying shares in this screen.");
    cell.colSpan = 3;
    row.append(cell);
    body.append(row);
    return;
  }

  for (const stock of list) {
    const row = document.createElement("tr");
    row.tabIndex = 0;
    row.dataset.symbol = stock.symbol;
    row.setAttribute("aria-label", `View ${stock.name} (${stock.symbol}) details`);
    const company = document.createElement("td");
    company.append(companyCell(stock));
    row.append(company);

    if (kind === "leaders" || kind === "laggards") {
      row.append(makeCell("align-right", money.format(stock.price)));
      const change = makeCell(`align-right change-value ${stock.changePercent >= 0 ? "up" : "down"}`, `${stock.changePercent > 0 ? "+" : ""}${stock.changePercent.toFixed(2)}%`);
      row.append(change);
    } else {
      row.append(makeCell("align-right score-value", stock.score.toFixed(1)));
      row.append(makeCell("align-right risk-value", `${stock.riskPercent.toFixed(1)}%`));
    }

    row.addEventListener("click", () => selectStock(stock.symbol));
    row.addEventListener("keydown", (event) => {
      if (event.key === "Enter" || event.key === " ") {
        event.preventDefault();
        selectStock(stock.symbol);
      }
    });
    body.append(row);
  }
}

function renderSnapshot(snapshot) {
  state.snapshot = snapshot;
  state.stocksBySymbol.clear();
  for (const stock of [...snapshot.leaders, ...snapshot.laggards, ...snapshot.promising]) {
    state.stocksBySymbol.set(stock.symbol, stock);
  }

  $("#market-date").textContent = formatDate(`${snapshot.marketDate}T12:00:00`);
  $("#covered-count").textContent = integer.format(snapshot.coverage.listedCount);
  $("#advancing-count").textContent = integer.format(snapshot.coverage.gainers);
  $("#declining-count").textContent = integer.format(snapshot.coverage.losers);
  $("#coverage-description").textContent = `${snapshot.coverage.description} Momentum score uses 20/60-day returns, trend, turnover and a volatility penalty.`;
  $("#data-source").textContent = snapshot.source;
  $("#updated-at").textContent = `${formatDate(snapshot.generatedAt)} · ${formatTime(snapshot.generatedAt)}`;
  $("#next-update").textContent = "AUTO-REFRESHES WEEKDAYS AFTER 16:20 SYDNEY";

  const index = snapshot.index;
  if (index) {
    $("#index-value").textContent = integer.format(index.value);
    const indexChange = $("#index-change");
    indexChange.textContent = `${index.changePercent > 0 ? "+" : ""}${index.changePercent.toFixed(2)}% · ${formatDate(`${index.asOf}T12:00:00`, { day: "numeric", month: "short" })}`;
    indexChange.classList.toggle("positive-text", index.changePercent > 0);
    indexChange.classList.toggle("negative-text", index.changePercent < 0);
    drawSparkline($("#index-chart"), index.sparkline, index.changePercent >= 0 ? "#91b795" : "#d58673");
    const series = index.sparkline;
    if (Array.isArray(series) && series.length >= 2 && series[0] > 0) {
      const periodChange = (series.at(-1) / series[0] - 1) * 100;
      const heroChange = $("#hero-chart-change");
      heroChange.textContent = `${periodChange > 0 ? "+" : ""}${periodChange.toFixed(2)}%`;
      heroChange.classList.toggle("negative-text", periodChange < 0);
      heroChange.classList.toggle("positive-text", periodChange >= 0);
      $("#hero-chart-period").textContent = `${series.length}-session change`;
      $("#hero-chart-range").textContent = `${integer.format(series[0])} → ${integer.format(series.at(-1))}`;
      $("#hero-chart-asof").textContent = formatDate(`${index.asOf}T12:00:00`, { day: "numeric", month: "short" });
      drawHeroIndexChart($("#hero-index-chart"), series, periodChange >= 0);
    } else {
      $("#hero-chart-change").textContent = "Index history unavailable";
      $("#hero-chart-period").textContent = "";
      $("#hero-chart-range").textContent = "— to —";
      $("#hero-chart-asof").textContent = "—";
      drawHeroIndexChart($("#hero-index-chart"), [], false);
    }
  } else {
    $("#index-value").textContent = "—";
    $("#index-change").textContent = "Index history unavailable";
    $("#hero-chart-change").textContent = "Index history unavailable";
    $("#hero-chart-period").textContent = "";
    $("#hero-chart-range").textContent = "— to —";
    $("#hero-chart-asof").textContent = "—";
    drawHeroIndexChart($("#hero-index-chart"), [], false);
  }

  renderRows("#leaders-list", snapshot.leaders, "leaders");
  renderRows("#laggards-list", snapshot.laggards, "laggards");
  renderRows("#promising-list", snapshot.promising, "promising");
  applySearch();
  const status = $(".market-status");
  status.classList.add("is-ready");
  status.classList.remove("is-error");
  $("#market-status-text").textContent =
    state.selectedDay === "previous" ? "PREVIOUS SESSION" : "LATEST CLOSE";

  if (state.selectedStock) {
    const updatedStock = state.stocksBySymbol.get(state.selectedStock.symbol)
      || state.allStocksBySymbol.get(state.selectedStock.symbol);
    if (updatedStock) state.selectedStock = updatedStock;
    renderSelectedStock();
  }
}

function applySearch() {
  const query = $("#stock-search").value.trim().toLowerCase();
  document.querySelectorAll("tbody tr[data-symbol]").forEach((row) => {
    const stock = state.stocksBySymbol.get(row.dataset.symbol);
    const match = !query || `${stock?.name || ""} ${stock?.symbol || ""}`.toLowerCase().includes(query);
    row.hidden = !match;
  });
}

function selectStock(symbol) {
  const stock = state.stocksBySymbol.get(symbol) || state.allStocksBySymbol.get(symbol);
  if (!stock) return;
  state.selectedStock = stock;
  $("#detail-placeholder").hidden = true;
  $("#detail-panel").hidden = false;
  renderSelectedStock();
  $("#detail-section").scrollIntoView({ behavior: "smooth", block: "nearest" });
}

function renderSelectedStock() {
  const stock = state.selectedStock;
  if (!stock) return;
  $("#detail-name").textContent = stock.name;
  $("#detail-symbol").textContent = stock.symbol;
  $("#detail-price").textContent = Number.isFinite(stock.price) ? money.format(stock.price) : "—";
  const change = $("#detail-change");
  change.textContent = Number.isFinite(stock.changePercent)
    ? `${stock.changePercent > 0 ? "+" : ""}${stock.changePercent.toFixed(2)}%`
    : "No daily price data";
  change.className = Number.isFinite(stock.changePercent)
    ? stock.changePercent >= 0 ? "positive-text" : "negative-text"
    : "";
  $("#detail-asof").textContent = stock.asOf
    ? `CLOSE · ${formatDate(`${stock.asOf}T12:00:00`, { day: "numeric", month: "short" })}`
    : "No recent history";
  $("#detail-turnover").textContent = formatCompactMoney(stock.turnover);
  $("#detail-volume").textContent = integer.format(stock.volume);
  $("#detail-market-cap").textContent = formatCompactMoney(stock.marketCap);
  $("#detail-risk").textContent = Number.isFinite(stock.riskPercent) ? `${stock.riskPercent.toFixed(1)}%` : "—";
  $("#detail-return20").textContent = Number.isFinite(stock.return20dPercent)
    ? `${stock.return20dPercent > 0 ? "+" : ""}${stock.return20dPercent.toFixed(2)}%`
    : "—";
  $("#detail-drawdown").textContent = Number.isFinite(stock.maxDrawdownPercent)
    ? `${stock.maxDrawdownPercent.toFixed(1)}%`
    : "—";
  drawDetailChart(
    $("#detail-chart"),
    stock.sparkline.slice(-state.chartRange),
    stock.changePercent >= 0,
  );
}

function renderAllStockResults() {
  const query = $("#company-search").value.trim().toLowerCase();
  const matches = state.allStocks.filter((stock) =>
    `${stock.name} ${stock.symbol}`.toLowerCase().includes(query),
  );
  const visible = matches.slice(0, 100);
  const body = $("#all-stocks-list");
  body.replaceChildren();
  $("#company-results-count").textContent = matches.length > visible.length
    ? `SHOWING ${visible.length} OF ${integer.format(matches.length)}`
    : `${integer.format(matches.length)} MATCHES`;
  if (!visible.length) {
    const row = document.createElement("tr");
    const cell = makeCell("table-empty", "No ASX company matches that search.");
    cell.colSpan = 5;
    row.append(cell);
    body.append(row);
    return;
  }

  for (const stock of visible) {
    const row = document.createElement("tr");
    row.tabIndex = 0;
    row.dataset.symbol = stock.symbol;
    row.setAttribute("aria-label", `View ${stock.name} (${stock.symbol}) details`);
    const company = document.createElement("td");
    company.append(companyCell(stock));
    row.append(company);
    row.append(makeCell("align-right", Number.isFinite(stock.price) ? money.format(stock.price) : "—"));
    const dailyChange = Number.isFinite(stock.changePercent)
      ? `${stock.changePercent > 0 ? "+" : ""}${stock.changePercent.toFixed(2)}%`
      : "—";
    row.append(makeCell(
      `align-right change-value ${Number.isFinite(stock.changePercent) ? stock.changePercent >= 0 ? "up" : "down" : ""}`,
      dailyChange,
    ));
    row.append(makeCell("align-right", formatCompactMoney(stock.marketCap)));
    row.append(makeCell(
      "align-right risk-value",
      Number.isFinite(stock.riskPercent) ? `${stock.riskPercent.toFixed(1)}%` : "—",
    ));
    row.addEventListener("click", () => selectStock(stock.symbol));
    row.addEventListener("keydown", (event) => {
      if (event.key === "Enter" || event.key === " ") {
        event.preventDefault();
        selectStock(stock.symbol);
      }
    });
    body.append(row);
  }
}

async function loadAllStocks() {
  if (state.allStocksLoaded) return;
  $("#company-index-status").textContent = "Loading company database…";
  try {
    const url = STATIC_MODE
      ? new URL(`data/stocks.json?t=${Date.now()}`, document.baseURI)
      : new URL(`api/stocks?t=${Date.now()}`, document.baseURI);
    const response = await fetch(url, { cache: "no-store" });
    const payload = await response.json();
    if (!response.ok) throw new Error(payload.error || "Company database is unavailable.");
    if (!Array.isArray(payload.stocks)) throw new Error("Company database has an invalid format.");
    state.allStocks = payload.stocks;
    state.allStocksBySymbol = new Map(state.allStocks.map((stock) => [stock.symbol, stock]));
    state.allStocksLoaded = true;
    const dateLabel = payload.asOf
      ? ` · data through ${formatDate(`${payload.asOf}T12:00:00`)}`
      : "";
    $("#company-index-status").textContent = `${integer.format(state.allStocks.length)} ASX equities${dateLabel}`;
    renderAllStockResults();
    if (state.selectedStock && state.allStocksBySymbol.has(state.selectedStock.symbol)) {
      state.selectedStock = state.allStocksBySymbol.get(state.selectedStock.symbol);
      renderSelectedStock();
    }
  } catch (error) {
    $("#company-index-status").textContent = error.message;
    const body = $("#all-stocks-list");
    body.replaceChildren();
    const row = document.createElement("tr");
    const cell = makeCell("table-empty", error.message);
    cell.colSpan = 5;
    row.append(cell);
    body.append(row);
  }
}

function activateMajorTab(tabName) {
  document.querySelectorAll("[data-major-tab]").forEach((button) => {
    const selected = button.dataset.majorTab === tabName;
    button.classList.toggle("selected", selected);
    button.setAttribute("aria-selected", String(selected));
  });
  document.querySelectorAll("[data-major-panel]").forEach((panel) => {
    panel.hidden = panel.dataset.majorPanel !== tabName;
  });
  const detailAnchor = tabName === "all-stocks"
    ? $("#all-stocks-detail-anchor")
    : $("#market-detail-anchor");
  detailAnchor.after($("#detail-section"));
  if (tabName === "all-stocks") loadAllStocks();
}

async function loadMarketData() {
  try {
    let payload;
    if (STATIC_MODE) {
      const cacheBust = `?t=${Date.now()}`;
      const [snapshotResponse, sessionsResponse] = await Promise.all([
        fetch(new URL(`data/${state.selectedDay}.json${cacheBust}`, document.baseURI), { cache: "no-store" }),
        fetch(new URL(`data/sessions.json${cacheBust}`, document.baseURI), { cache: "no-store" }),
      ]);
      if (!snapshotResponse.ok || !sessionsResponse.ok) {
        throw new Error("Published market snapshots are not available.");
      }
      const [snapshot, sessions] = await Promise.all([
        snapshotResponse.json(),
        sessionsResponse.json(),
      ]);
      payload = {
        snapshot,
        selectedDay: state.selectedDay,
        latestDate: sessions.latestDate,
        previousDate: sessions.previousDate,
        previousAvailable: Boolean(sessions.previousDate),
        refreshing: false,
        lastError: null,
        nextScheduledRefresh: "Weekdays after market close",
      };
    } else {
      const url = state.selectedDay === "previous"
        ? "/api/market?day=previous"
        : "/api/market";
      const response = await fetch(url, { cache: "no-store" });
      payload = await response.json();
    }
    if (payload.snapshot) {
      state.selectedDay = payload.selectedDay || state.selectedDay;
      renderSnapshot(payload.snapshot);
    }
    document.querySelectorAll("[data-day]").forEach((button) => {
      const selected = button.dataset.day === state.selectedDay;
      button.classList.toggle("selected", selected);
      button.setAttribute("aria-pressed", String(selected));
      button.disabled = button.dataset.day === "previous" && !payload.previousAvailable;
    });
    const previousLabel = payload.previousDate
      ? `Previous session · ${formatDate(`${payload.previousDate}T12:00:00`)}`
      : "Previous session becomes available after the next refresh";
    $("#session-caption").textContent = state.selectedDay === "previous"
      ? `Viewing ${formatDate(`${payload.snapshot?.marketDate}T12:00:00`)}`
      : previousLabel;
    if (payload.refreshing) setRefreshing(true);
    else setRefreshing(false);

    if (payload.lastError) {
      const status = $(".market-status");
      status.classList.remove("is-ready");
      status.classList.add("is-error");
      $("#market-status-text").textContent = payload.snapshot ? "DATA STALE" : "DATA ERROR";
      showNotice(`Market data refresh failed: ${payload.lastError}. Cached data is retained.`, true);
    } else if (!payload.snapshot) {
      $("#market-status-text").textContent = payload.refreshing ? "LOADING DATA" : "NO DATA";
    }
    if (payload.nextScheduledRefresh) {
      $("#next-update").textContent = "AUTO-REFRESHES WEEKDAYS AFTER 16:20 SYDNEY";
    }
  } catch (error) {
    $(".market-status").classList.add("is-error");
    $("#market-status-text").textContent = "SERVER OFFLINE";
    showNotice("Could not reach the local dashboard server. Check that server.py is still running.", true);
  }
}

function setRefreshing(refreshing) {
  const button = $("#refresh-button");
  button.disabled = STATIC_MODE || refreshing;
  button.classList.toggle("is-refreshing", refreshing);
  $("#refresh-label").textContent = STATIC_MODE
    ? "Daily auto-update"
    : refreshing ? "Updating…" : "Refresh data";
}

async function requestRefresh() {
  if (STATIC_MODE) return;
  setRefreshing(true);
  try {
    const response = await fetch("/api/refresh", { method: "POST" });
    const payload = await response.json();
    if (response.status === 429) {
      setRefreshing(false);
      showNotice("A refresh ran recently. Try again after the 15-minute cooldown.");
    } else if (response.ok || response.status === 202) {
      showNotice("Refresh started. The dashboard will update when the snapshot is ready.");
    } else {
      setRefreshing(false);
      showNotice(payload.lastError || "The refresh could not be started.", true);
    }
    window.setTimeout(loadMarketData, 1500);
  } catch (error) {
    setRefreshing(false);
    showNotice("Could not start a refresh. Check the local server.", true);
  }
}

$("#refresh-button").addEventListener("click", requestRefresh);
if (STATIC_MODE) {
  $("#refresh-button").title = "Market data is regenerated by the scheduled publishing workflow.";
  $("#refresh-label").textContent = "Daily auto-update";
  $("#refresh-button").disabled = true;
}
$("#stock-search").addEventListener("input", applySearch);
$("#company-search").addEventListener("input", renderAllStockResults);
document.querySelectorAll("[data-major-tab]").forEach((button) => {
  button.addEventListener("click", () => activateMajorTab(button.dataset.majorTab));
});
document.querySelectorAll("[data-day]").forEach((button) => {
  button.addEventListener("click", () => {
    if (button.disabled || button.dataset.day === state.selectedDay) return;
    state.selectedDay = button.dataset.day;
    loadMarketData();
  });
});
$("#close-detail").addEventListener("click", () => {
  state.selectedStock = null;
  $("#detail-panel").hidden = true;
  $("#detail-placeholder").hidden = false;
});

document.querySelectorAll("[data-range]").forEach((button) => {
  button.addEventListener("click", () => {
    document.querySelectorAll("[data-range]").forEach((item) => item.classList.remove("selected"));
    button.classList.add("selected");
    state.chartRange = Number(button.dataset.range);
    renderSelectedStock();
  });
});

document.addEventListener("keydown", (event) => {
  if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === "k") {
    event.preventDefault();
    const companyViewActive = !$("#all-stocks-view").hidden;
    $(companyViewActive ? "#company-search" : "#stock-search").focus();
  }
  if (event.key === "Escape" && state.selectedStock) {
    state.selectedStock = null;
    $("#detail-panel").hidden = true;
    $("#detail-placeholder").hidden = false;
  }
});

loadMarketData();
window.setInterval(loadMarketData, 30_000);
