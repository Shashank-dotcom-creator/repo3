"""Local end-of-day ASX dashboard and daily market-data updater."""

from __future__ import annotations

import json
import logging
import math
import mimetypes
import os
import sqlite3
import threading
import time
import warnings
from contextlib import closing
from datetime import date, datetime, time as datetime_time, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit
from zoneinfo import ZoneInfo

import pandas as pd
import yfinance as yf
from yfinance import EquityQuery


ROOT = Path(__file__).resolve().parent
DATA_DIR = ROOT / "data"
SNAPSHOT_PATH = DATA_DIR / "latest.json"
ARCHIVE_DIR = DATA_DIR / "history"
STOCK_DATABASE_PATH = DATA_DIR / "asx_stocks.sqlite3"
MARKET_TZ = ZoneInfo("Australia/Sydney")
MARKET_CLOSE_REFRESH = datetime_time(16, 20)
SCHEDULE_RETRY_INTERVAL = timedelta(minutes=30)
HOST = os.environ.get("ASX_DASHBOARD_HOST", "127.0.0.1")
PORT = int(os.environ.get("PORT", os.environ.get("ASX_DASHBOARD_PORT", "8766")))
MAX_UNIVERSE = 1500
MAX_ALL_STOCKS = 5000
DOWNLOAD_BATCH_SIZE = 40
MIN_PRICE_AUD = 0.10
MIN_AVERAGE_DAILY_VOLUME = 100_000
MIN_MARKET_CAP_AUD = 100_000_000
REFRESH_COOLDOWN = timedelta(minutes=15)
LOG = logging.getLogger("asx_dashboard")

warnings.filterwarnings(
    "ignore",
    message=r"The inplace keyword in DataFrame",
    category=Warning,
    module=r"yfinance(\..*)?",
)


def _as_market_date(value: Any) -> date:
    if isinstance(value, pd.Timestamp):
        return value.date()
    if isinstance(value, datetime):
        return value.date()
    return pd.Timestamp(value).date()


def _completed_history(frame: pd.DataFrame, cutoff: date) -> pd.DataFrame:
    if frame.empty:
        return frame
    positions = [
        position
        for position, index in enumerate(frame.index)
        if _as_market_date(index) <= cutoff
    ]
    return frame.iloc[positions].dropna(subset=["Close"])


def _history_for_symbol(data: pd.DataFrame, symbol: str) -> pd.DataFrame:
    if data.empty:
        return pd.DataFrame()
    if not isinstance(data.columns, pd.MultiIndex):
        return data
    if symbol in data.columns.get_level_values(0):
        return data[symbol]
    if symbol in data.columns.get_level_values(1):
        return data.xs(symbol, axis=1, level=1)
    return pd.DataFrame()


def _number(value: Any, default: float = 0.0) -> float:
    try:
        result = float(value)
    except (TypeError, ValueError):
        return default
    return result if math.isfinite(result) else default


def _clamp(value: float, lower: float, upper: float) -> float:
    return max(lower, min(upper, value))


def _returns(values: list[float], periods: int) -> float:
    if len(values) <= periods or values[-periods - 1] == 0:
        return 0.0
    return (values[-1] / values[-periods - 1] - 1) * 100


def _build_stock(
    quote: dict[str, Any],
    history: pd.DataFrame,
    cutoff: date,
    *,
    require_volume: bool = True,
) -> dict[str, Any] | None:
    history = _completed_history(history, cutoff)
    if len(history) < 2:
        return None

    closes = [_number(value) for value in history["Close"].tolist()]
    closes = [value for value in closes if value > 0]
    if len(closes) < 2:
        return None

    latest = history.iloc[-1]
    previous = history.iloc[-2]
    price = _number(latest.get("Close"))
    previous_price = _number(previous.get("Close"))
    volume = int(_number(latest.get("Volume")))
    if price <= 0 or previous_price <= 0 or (require_volume and volume <= 0):
        return None

    daily_change = (price / previous_price - 1) * 100
    daily_returns = [
        closes[index] / closes[index - 1] - 1
        for index in range(1, len(closes))
        if closes[index - 1] > 0
    ]
    recent_returns = daily_returns[-20:]
    risk_percent = (
        float(pd.Series(recent_returns).std(ddof=1) * math.sqrt(252) * 100)
        if len(recent_returns) > 1
        else 0.0
    )
    recent_prices = closes[-61:]
    peak = recent_prices[0]
    max_drawdown = 0.0
    for close in recent_prices:
        peak = max(peak, close)
        if peak:
            max_drawdown = min(max_drawdown, (close / peak - 1) * 100)

    return_20d = _returns(closes, 20)
    return_60d = _returns(closes, 60)
    average_turnover = (
        sum(
            _number(row.get("Close")) * _number(row.get("Volume"))
            for _, row in history.tail(20).iterrows()
        )
        / min(20, len(history))
    )
    liquidity_score = _clamp((math.log10(max(average_turnover, 1)) - 4) * 20, 0, 100)
    momentum_score = _clamp(50 + 1.1 * return_20d + 0.35 * return_60d, 0, 100)
    moving_average = sum(closes[-20:]) / min(20, len(closes))
    trend_score = _clamp(50 + (price / moving_average - 1) * 500, 0, 100)
    score = _clamp(
        0.50 * momentum_score
        + 0.25 * trend_score
        + 0.25 * liquidity_score
        - min(25, risk_percent * 0.2),
        0,
        100,
    )

    name = quote.get("shortName") or quote.get("longName") or quote.get("symbol", "")
    return {
        "symbol": str(quote.get("symbol", "")),
        "name": str(name),
        "price": round(price, 4),
        "previousClose": round(previous_price, 4),
        "changePercent": round(daily_change, 2),
        "volume": volume,
        "turnover": round(price * volume, 2),
        "marketCap": int(_number(quote.get("marketCap"))),
        "riskPercent": round(_number(risk_percent), 1),
        "maxDrawdownPercent": round(max_drawdown, 1),
        "return20dPercent": round(return_20d, 2),
        "return60dPercent": round(return_60d, 2),
        "score": float(round(score, 1)),
        "asOf": _as_market_date(history.index[-1]).isoformat(),
        "sparkline": [round(value, 4) for value in closes[-60:]],
    }


def _make_query() -> EquityQuery:
    return EquityQuery(
        "and",
        [
            EquityQuery("eq", ["region", "au"]),
            EquityQuery("eq", ["exchange", "ASX"]),
            EquityQuery("gt", ["intradayprice", MIN_PRICE_AUD]),
            EquityQuery("gt", ["avgdailyvol3m", MIN_AVERAGE_DAILY_VOLUME]),
            EquityQuery("gt", ["intradaymarketcap", MIN_MARKET_CAP_AUD]),
        ],
    )


def _make_all_asx_query() -> EquityQuery:
    return EquityQuery(
        "and",
        [
            EquityQuery("eq", ["region", "au"]),
            EquityQuery("eq", ["exchange", "ASX"]),
        ],
    )


def _load_asx_quotes(
    query: EquityQuery,
    max_results: int,
    *,
    require_complete: bool = False,
) -> list[dict[str, Any]]:
    results: list[dict[str, Any]] = []
    offset = 0
    total = None

    while offset < max_results and (total is None or offset < total):
        page = yf.screen(
            query,
            offset=offset,
            size=min(250, max_results - offset),
            sortField="avgdailyvol3m",
            sortAsc=False,
        )
        quotes = page.get("quotes", [])
        if total is None:
            total = int(page.get("total", 0))
            if require_complete and total > max_results:
                raise RuntimeError(
                    f"Yahoo Finance reports {total} ASX listings, above the configured "
                    f"retrieval limit of {max_results}; refusing to publish an incomplete company index."
                )
        if not quotes:
            break
        results.extend(
            quote
            for quote in quotes
            if quote.get("exchange") == "ASX"
            and quote.get("quoteType") == "EQUITY"
            and str(quote.get("symbol", "")).endswith(".AX")
        )
        offset += len(quotes)

    unique: dict[str, dict[str, Any]] = {}
    for quote in results:
        symbol = str(quote.get("symbol", ""))
        if (
            quote.get("exchange") == "ASX"
            and quote.get("quoteType") == "EQUITY"
            and symbol.endswith(".AX")
        ):
            unique[symbol] = quote
    if not unique:
        raise RuntimeError("Yahoo Finance returned no matching ASX listings.")
    return sorted(unique.values(), key=lambda quote: str(quote["symbol"]))


def _load_asx_universe() -> list[dict[str, Any]]:
    return _load_asx_quotes(_make_query(), MAX_UNIVERSE)


def _load_all_asx_universe() -> list[dict[str, Any]]:
    return _load_asx_quotes(
        _make_all_asx_query(),
        MAX_ALL_STOCKS,
        require_complete=True,
    )


def _write_stock_database(stocks: list[dict[str, Any]], as_of: str) -> None:
    STOCK_DATABASE_PATH.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(STOCK_DATABASE_PATH)) as connection, connection:
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS companies (
                symbol TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                data_json TEXT NOT NULL
            )
            """
        )
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS stock_metadata (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            )
            """
        )
        connection.execute("DELETE FROM companies")
        connection.executemany(
            "INSERT INTO companies (symbol, name, data_json) VALUES (?, ?, ?)",
            [
                (
                    stock["symbol"],
                    stock["name"],
                    json.dumps(stock, separators=(",", ":")),
                )
                for stock in stocks
            ],
        )
        connection.execute(
            "INSERT OR REPLACE INTO stock_metadata (key, value) VALUES ('as_of', ?)",
            (as_of,),
        )


def load_stock_database() -> dict[str, Any]:
    if not STOCK_DATABASE_PATH.is_file():
        return {"asOf": None, "stocks": []}

    database_uri = STOCK_DATABASE_PATH.resolve().as_uri() + "?mode=ro"
    with closing(sqlite3.connect(database_uri, uri=True)) as connection:
        as_of_row = connection.execute(
            "SELECT value FROM stock_metadata WHERE key = 'as_of'"
        ).fetchone()
        rows = connection.execute(
            "SELECT data_json FROM companies ORDER BY symbol"
        ).fetchall()
    return {
        "asOf": as_of_row[0] if as_of_row else None,
        "stocks": [json.loads(row[0]) for row in rows],
    }


def _latest_completed_cutoff(now: datetime) -> date:
    local_now = now.astimezone(MARKET_TZ)
    if local_now.weekday() < 5 and local_now.time() < MARKET_CLOSE_REFRESH:
        return local_now.date() - timedelta(days=1)
    return local_now.date()


def _make_index_summaries(cutoff: date) -> dict[date, dict[str, Any]]:
    try:
        history = yf.Ticker("^AXJO").history(period="6mo", interval="1d", auto_adjust=False)
    except Exception as error:
        LOG.warning("Could not retrieve ASX 200 index history: %s", error)
        return {}
    history = _completed_history(history, cutoff)
    if len(history) < 3:
        return {}

    summaries = {}
    for offset in (-2, -1):
        position = len(history) + offset
        close = _number(history.iloc[position]["Close"])
        previous_close = _number(history.iloc[position - 1]["Close"])
        if close <= 0 or previous_close <= 0:
            continue
        session_date = _as_market_date(history.index[position])
        sessions_through_date = history.iloc[: position + 1]
        summaries[session_date] = {
            "value": round(close, 2),
            "changePercent": round((close / previous_close - 1) * 100, 2),
            "asOf": session_date.isoformat(),
            "sparkline": [
                round(_number(value), 2)
                for value in sessions_through_date["Close"].tail(60)
            ],
        }
    return summaries


def _snapshot_for_session(
    stocks: list[dict[str, Any]],
    now: datetime,
    session_date: date,
    index: dict[str, Any] | None,
    universe_count: int,
) -> dict[str, Any]:
    leaders = sorted(stocks, key=lambda stock: stock["changePercent"], reverse=True)[:5]
    laggards = sorted(stocks, key=lambda stock: stock["changePercent"])[:5]
    promising = sorted(
        stocks,
        key=lambda stock: (stock["score"], stock["return20dPercent"]),
        reverse=True,
    )[:5]
    generated_at = now.astimezone(MARKET_TZ).isoformat(timespec="seconds")
    positive = sum(stock["changePercent"] > 0 for stock in stocks)
    negative = sum(stock["changePercent"] < 0 for stock in stocks)
    return {
        "generatedAt": generated_at,
        "marketDate": max(stock["asOf"] for stock in stocks),
        "source": "Yahoo Finance via yfinance",
        "coverage": {
            "listedCount": len(stocks),
            "universeCount": universe_count,
            "description": (
                "ASX equities with price above A$0.10, average daily volume above "
                "100,000 shares, and market capitalisation above A$100m."
            ),
            "gainers": positive,
            "losers": negative,
        },
        "index": index,
        "leaders": leaders,
        "laggards": laggards,
        "promising": promising,
        "methodology": {
            "risk": "Annualised standard deviation of the last 20 daily returns.",
            "promising": (
                "A descriptive screen: 20/60-day momentum, price trend, average "
                "turnover, and a volatility penalty. It is not a forecast."
            ),
        },
    }


def build_snapshots(now: datetime | None = None) -> list[dict[str, Any]]:
    now = now or datetime.now(MARKET_TZ)
    if now.tzinfo is None:
        now = now.replace(tzinfo=MARKET_TZ)
    cutoff = _latest_completed_cutoff(now)
    index_summaries = _make_index_summaries(cutoff)
    liquid_universe = _load_asx_universe()
    ranking_symbols = {str(quote["symbol"]) for quote in liquid_universe}
    universe_by_symbol = {
        str(quote["symbol"]): quote for quote in _load_all_asx_universe()
    }
    for quote in liquid_universe:
        universe_by_symbol.setdefault(str(quote["symbol"]), quote)
    symbols = list(universe_by_symbol)
    price_batches = []
    session_dates = set()
    quote_map = universe_by_symbol
    LOG.info("Downloading end-of-day history for %d ASX listings.", len(symbols))
    for start in range(0, len(symbols), DOWNLOAD_BATCH_SIZE):
        batch_symbols = symbols[start : start + DOWNLOAD_BATCH_SIZE]
        prices = yf.download(
            batch_symbols,
            period="6mo",
            interval="1d",
            auto_adjust=False,
            group_by="ticker",
            progress=False,
            threads=6,
            timeout=30,
        )
        if prices.empty:
            LOG.warning("No daily prices returned for batch starting at %d.", start)
            continue
        price_batches.append((batch_symbols, prices))
        session_dates.update(
            _as_market_date(session)
            for session in prices.index
            if _as_market_date(session) <= cutoff
        )

    cutoffs = sorted(session_dates)[-2:] or [cutoff]
    stocks_by_session = {session_date: [] for session_date in cutoffs}
    explorer_stocks = {
        symbol: {
            "symbol": symbol,
            "name": str(
                quote.get("shortName") or quote.get("longName") or symbol
            ),
            "price": None,
            "previousClose": None,
            "changePercent": None,
            "volume": 0,
            "turnover": None,
            "marketCap": int(_number(quote.get("marketCap"))),
            "riskPercent": None,
            "maxDrawdownPercent": None,
            "return20dPercent": None,
            "return60dPercent": None,
            "score": None,
            "asOf": None,
            "sparkline": [],
            "dataAvailable": False,
        }
        for symbol, quote in universe_by_symbol.items()
    }
    for batch_symbols, prices in price_batches:
        for symbol in batch_symbols:
            history = _history_for_symbol(prices, symbol)
            for session_date in cutoffs:
                stock = _build_stock(
                    quote_map[symbol],
                    history,
                    session_date,
                    require_volume=symbol in ranking_symbols,
                )
                if stock:
                    if session_date == cutoffs[-1]:
                        explorer_stocks[symbol] = stock | {"dataAvailable": True}
                    if symbol in ranking_symbols:
                        stocks_by_session[session_date].append(stock)

    snapshots = []
    for session_date in reversed(cutoffs):
        stocks = stocks_by_session[session_date]
        if len(stocks) < 10:
            if session_date == max(cutoffs):
                raise RuntimeError("Too few ASX listings had usable daily price history.")
            LOG.warning("Skipping archived session %s: too few usable listings.", session_date)
            continue
        snapshot = _snapshot_for_session(
            stocks,
            now,
            session_date,
            next(
                (
                    index_summaries[index_date]
                    for index_date in sorted(index_summaries, reverse=True)
                    if index_date <= session_date
                ),
                None,
            ),
            len(liquid_universe),
        )
        snapshots.append(snapshot)
    if snapshots:
        _write_stock_database(
            list(explorer_stocks.values()),
            snapshots[0]["marketDate"],
        )
    return snapshots


def build_snapshot(now: datetime | None = None) -> dict[str, Any]:
    snapshots = build_snapshots(now)
    if not snapshots:
        raise RuntimeError("Yahoo Finance returned no usable daily snapshots.")
    return snapshots[0]


class DashboardState:
    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.refresh_lock = threading.Lock()
        self.snapshot: dict[str, Any] | None = None
        self.snapshots: dict[str, dict[str, Any]] = {}
        self.refreshing = False
        self.last_error: str | None = None
        self.last_refresh_at: datetime | None = None
        self.last_scheduled_attempt_at: datetime | None = None
        self._load_cache()

    def _trim_snapshots(self) -> None:
        dates = sorted(self.snapshots, reverse=True)
        self.snapshots = {key: self.snapshots[key] for key in dates[:2]}
        self.snapshot = self.snapshots[dates[0]] if dates else None

    def _load_cache(self) -> None:
        for path in sorted(ARCHIVE_DIR.glob("*.json"), reverse=True)[:2]:
            try:
                cached = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError) as error:
                LOG.warning("Archived market snapshot %s could not be read: %s", path, error)
                continue
            market_date = cached.get("marketDate")
            if market_date == path.stem:
                self.snapshots[market_date] = cached
        try:
            cached = json.loads(SNAPSHOT_PATH.read_text(encoding="utf-8"))
        except FileNotFoundError:
            cached = None
        except (OSError, json.JSONDecodeError) as error:
            LOG.warning("Cached market snapshot could not be read: %s", error)
            cached = None
        if cached and cached.get("marketDate"):
            self.snapshots[cached["marketDate"]] = cached
        self._trim_snapshots()

    def refresh(self) -> bool:
        if not self.refresh_lock.acquire(blocking=False):
            return False
        with self.lock:
            self.refreshing = True
            self.last_error = None
            self.last_refresh_at = datetime.now(MARKET_TZ)
        try:
            snapshots = build_snapshots()
            if not snapshots:
                raise RuntimeError("Market refresh did not produce any snapshots.")
            for snapshot in snapshots:
                _write_snapshot(ARCHIVE_DIR / f"{snapshot['marketDate']}.json", snapshot)
            snapshot = snapshots[0]
            _write_snapshot(SNAPSHOT_PATH, snapshot)
            with self.lock:
                for archived in snapshots:
                    self.snapshots[archived["marketDate"]] = archived
                self._trim_snapshots()
                self.last_refresh_at = datetime.now(MARKET_TZ)
            LOG.info("Snapshot updated for %s.", snapshot["marketDate"])
            return True
        except Exception as error:
            with self.lock:
                self.last_error = str(error)
            LOG.exception("Market-data refresh failed.")
            return False
        finally:
            with self.lock:
                self.refreshing = False
            self.refresh_lock.release()

    def start_refresh(self) -> bool:
        if self.refresh_lock.locked():
            return False
        threading.Thread(target=self.refresh, daemon=True).start()
        return True

    def response(self, day: str = "latest") -> dict[str, Any]:
        with self.lock:
            dates = sorted(self.snapshots, reverse=True)
            selected_date = dates[0] if day == "latest" and dates else (
                dates[1] if day == "previous" and len(dates) > 1 else None
            )
            return {
                "snapshot": self.snapshots.get(selected_date) if selected_date else None,
                "selectedDay": day,
                "latestDate": dates[0] if dates else None,
                "previousDate": dates[1] if len(dates) > 1 else None,
                "previousAvailable": len(dates) > 1,
                "refreshing": self.refreshing,
                "lastError": self.last_error,
                "nextScheduledRefresh": "Weekdays after 16:20 Australia/Sydney",
            }


def _write_snapshot(path: Path, snapshot: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary_path = path.with_suffix(path.suffix + ".tmp")
    temporary_path.write_text(
        json.dumps(snapshot, separators=(",", ":")),
        encoding="utf-8",
    )
    temporary_path.replace(path)


STATE = DashboardState()


def _scheduled_refresh_due(
    now: datetime,
    snapshot_date: str | None,
    last_attempt: datetime | None,
    last_error: str | None,
) -> bool:
    local_now = now.astimezone(MARKET_TZ)
    if local_now.weekday() >= 5 or local_now.time() < MARKET_CLOSE_REFRESH:
        return False
    if snapshot_date == local_now.date().isoformat():
        return False
    if last_attempt and last_attempt.astimezone(MARKET_TZ).date() == local_now.date():
        return bool(
            last_error
            and local_now - last_attempt.astimezone(MARKET_TZ) >= SCHEDULE_RETRY_INTERVAL
        )
    return True


def _schedule_updates() -> None:
    while True:
        now = datetime.now(MARKET_TZ)
        snapshot_date = STATE.response()["latestDate"]
        if _scheduled_refresh_due(
            now,
            snapshot_date,
            STATE.last_scheduled_attempt_at,
            STATE.last_error,
        ):
            if STATE.start_refresh():
                STATE.last_scheduled_attempt_at = now
        time.sleep(60)


class DashboardHandler(BaseHTTPRequestHandler):
    server_version = "ASXClosingBell/1.0"

    def _send_json(self, payload: dict[str, Any], status: int = 200) -> None:
        body = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:
        request = urlsplit(self.path)
        if request.path == "/api/market":
            day = parse_qs(request.query).get("day", ["latest"])[0]
            if day not in {"latest", "previous"}:
                self._send_json({"error": "day must be 'latest' or 'previous'."}, 400)
                return
            payload = STATE.response(day)
            self._send_json(payload, 200 if payload["snapshot"] else 503)
            return
        if request.path == "/api/stocks":
            try:
                payload = load_stock_database()
            except (sqlite3.Error, json.JSONDecodeError) as error:
                LOG.exception("ASX company database could not be read.")
                self._send_json({"error": f"Company data is unavailable: {error}"}, 503)
                return
            if not payload["stocks"]:
                self._send_json(
                    {"error": "ASX company data is not available until the first market refresh."},
                    503,
                )
                return
            self._send_json(payload)
            return
        if request.path == "/api/health":
            self._send_json({"ok": True})
            return

        relative = "index.html" if request.path == "/" else request.path.lstrip("/")
        requested = (ROOT / relative).resolve()
        if not requested.is_relative_to(ROOT) or not requested.is_file():
            self.send_error(404)
            return
        content = requested.read_bytes()
        content_type = mimetypes.guess_type(requested.name)[0] or "application/octet-stream"
        self.send_response(200)
        self.send_header("Content-Type", f"{content_type}; charset=utf-8")
        self.send_header("Content-Length", str(len(content)))
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        self.wfile.write(content)

    def do_POST(self) -> None:
        if self.path != "/api/refresh":
            self.send_error(404)
            return
        response = STATE.response()
        if response["refreshing"]:
            self._send_json(response, 202)
            return
        if STATE.last_refresh_at and (
            datetime.now(MARKET_TZ) - STATE.last_refresh_at < REFRESH_COOLDOWN
        ):
            self._send_json(response, 429)
            return
        if STATE.start_refresh():
            self._send_json({"refreshing": True}, 202)
        else:
            self._send_json({"refreshing": True}, 202)

    def log_message(self, format_string: str, *args: Any) -> None:
        LOG.info("%s - %s", self.address_string(), format_string % args)


def main() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
    )
    if len(STATE.snapshots) < 2 or not STOCK_DATABASE_PATH.is_file():
        STATE.start_refresh()
    threading.Thread(target=_schedule_updates, daemon=True).start()
    server = ThreadingHTTPServer((HOST, PORT), DashboardHandler)
    LOG.info("ASX dashboard running at http://%s:%d", HOST, PORT)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        LOG.info("Shutting down the ASX dashboard.")
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
