import json
import unittest
from datetime import date, datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from zoneinfo import ZoneInfo

import pandas as pd

from server import (
    MARKET_TZ,
    _build_stock,
    _history_for_symbol,
    _latest_completed_cutoff,
    _load_all_asx_universe,
    _make_all_asx_query,
    _make_query,
    _scheduled_refresh_due,
    _write_stock_database,
    DashboardState,
    build_snapshots,
    load_stock_database,
)
from publish_static import build_site


class MarketDataTests(unittest.TestCase):
    def test_cutoff_uses_last_completed_close_during_market_hours(self):
        during_session = datetime(2026, 12, 2, 10, 0, tzinfo=MARKET_TZ)
        after_close = datetime(2026, 12, 2, 17, 0, tzinfo=MARKET_TZ)

        self.assertEqual(_latest_completed_cutoff(during_session).isoformat(), "2026-12-01")
        self.assertEqual(_latest_completed_cutoff(after_close).isoformat(), "2026-12-02")

    def test_daily_mover_metrics_ignore_unfinished_today_bar(self):
        date_cursor = datetime(2026, 12, 1)
        dates = []
        while len(dates) < 66:
            if date_cursor.weekday() < 5:
                dates.append(date_cursor)
            date_cursor -= timedelta(days=1)
        dates.reverse()
        closes = [80 + index * 0.3 for index in range(len(dates))]
        frame = pd.DataFrame(
            {
                "Open": [*closes, 120],
                "High": [*(value + 1 for value in closes), 122],
                "Low": [*(value - 1 for value in closes), 119],
                "Close": [*closes, 121],
                "Volume": [250_000] * len(closes) + [500_000],
            },
            index=pd.Index([*dates, datetime(2026, 12, 2)], dtype=object),
        )

        stock = _build_stock(
            {"symbol": "TEST.AX", "shortName": "Test Limited", "marketCap": 500_000_000},
            frame,
            date(2026, 12, 1),
        )

        self.assertIsNotNone(stock)
        self.assertEqual(stock["asOf"], "2026-12-01")
        self.assertEqual(stock["price"], round(closes[-1], 4))
        self.assertGreater(stock["riskPercent"], 0)
        self.assertGreaterEqual(stock["score"], 0)
        self.assertLessEqual(stock["score"], 100)
        self.assertEqual(len(stock["sparkline"]), 60)

    def test_multi_ticker_history_selects_requested_ticker(self):
        columns = pd.MultiIndex.from_product(
            [["AAA.AX", "BBB.AX"], ["Close", "Volume"]]
        )
        data = pd.DataFrame([[10, 100, 20, 200]], columns=columns)

        selected = _history_for_symbol(data, "BBB.AX")

        self.assertEqual(selected.iloc[0]["Close"], 20)
        self.assertEqual(selected.iloc[0]["Volume"], 200)

    def test_company_lookup_keeps_listings_with_no_volume_on_latest_day(self):
        frame = pd.DataFrame(
            {"Close": [1.0, 1.1], "Volume": [100, 0]},
            index=pd.to_datetime(["2026-11-30", "2026-12-01"]),
        )
        quote = {"symbol": "QUIET.AX", "shortName": "Quiet Limited"}

        self.assertIsNone(_build_stock(quote, frame, date(2026, 12, 1)))
        company = _build_stock(
            quote,
            frame,
            date(2026, 12, 1),
            require_volume=False,
        )

        self.assertIsNotNone(company)
        self.assertEqual(company["volume"], 0)
        self.assertEqual(company["asOf"], "2026-12-01")

    def test_universe_query_is_asx_and_liquidity_filtered(self):
        query = _make_query()

        self.assertEqual(query.operator, "AND")
        self.assertEqual(query.operands[0].operands, ["region", "au"])
        self.assertEqual(query.operands[1].operands, ["exchange", "ASX"])
        self.assertIn("avgdailyvol3m", repr(query))

    def test_company_query_has_no_liquidity_screen(self):
        query = _make_all_asx_query()

        self.assertEqual(query.operator, "AND")
        self.assertEqual(
            [operand.operands for operand in query.operands],
            [["region", "au"], ["exchange", "ASX"]],
        )

    def test_company_universe_keeps_all_asx_equities_without_rank_filters(self):
        page = {
            "total": 3,
            "quotes": [
                {"symbol": "AAA.AX", "exchange": "ASX", "quoteType": "EQUITY"},
                {"symbol": "BBB.AX", "exchange": "ASX", "quoteType": "EQUITY"},
                {"symbol": "ETF.AX", "exchange": "ASX", "quoteType": "ETF"},
            ],
        }
        with patch("server.yf.screen", return_value=page):
            universe = _load_all_asx_universe()

        self.assertEqual([quote["symbol"] for quote in universe], ["AAA.AX", "BBB.AX"])

    def test_company_database_stores_and_loads_every_listed_result(self):
        stocks = [
            {"symbol": "AAA.AX", "name": "Alpha Ltd", "dataAvailable": True},
            {"symbol": "ZZZ.AX", "name": "Zeta Ltd", "dataAvailable": False},
        ]
        with TemporaryDirectory() as temporary_directory:
            database_path = Path(temporary_directory) / "stocks.sqlite3"
            with patch("server.STOCK_DATABASE_PATH", database_path):
                _write_stock_database(stocks, "2026-12-01")
                payload = load_stock_database()

        self.assertEqual(payload["asOf"], "2026-12-01")
        self.assertEqual(
            [stock["symbol"] for stock in payload["stocks"]],
            ["AAA.AX", "ZZZ.AX"],
        )

    def test_refresh_archives_latest_and_previous_sessions(self):
        latest = {"marketDate": "2026-12-02"}
        previous = {"marketDate": "2026-12-01"}
        with TemporaryDirectory() as temporary_directory:
            data_dir = Path(temporary_directory)
            archive_dir = data_dir / "history"
            snapshot_path = data_dir / "latest.json"
            with (
                patch("server.DATA_DIR", data_dir),
                patch("server.ARCHIVE_DIR", archive_dir),
                patch("server.SNAPSHOT_PATH", snapshot_path),
                patch("server.build_snapshots", return_value=[latest, previous]),
            ):
                state = DashboardState()

                self.assertTrue(state.refresh())
                self.assertEqual(state.response()["snapshot"], latest)
                self.assertEqual(state.response("previous")["snapshot"], previous)
                self.assertTrue((archive_dir / "2026-12-02.json").is_file())
                self.assertTrue((archive_dir / "2026-12-01.json").is_file())

    def test_build_snapshots_uses_previous_market_dates_from_price_history(self):
        sessions = pd.to_datetime(["2026-11-27", "2026-11-30", "2026-12-01"])
        prices = pd.DataFrame(
            {"Close": [10.0, 11.0, 12.0], "Volume": [250_000] * 3},
            index=sessions,
        )
        universe = [
            {"symbol": f"TEST{index}.AX", "shortName": f"Test {index}"}
            for index in range(10)
        ]
        index_summaries = {
            date(2026, 11, 27): {"asOf": "2026-11-27"},
            date(2026, 11, 30): {"asOf": "2026-11-30"},
        }

        with (
            patch("server._make_index_summaries", return_value=index_summaries),
            patch("server._load_asx_universe", return_value=universe),
            patch("server._load_all_asx_universe", return_value=universe),
            patch("server._write_stock_database"),
            patch("server.yf.download", return_value=prices),
        ):
            snapshots = build_snapshots(datetime(2026, 12, 2, 17, 0, tzinfo=MARKET_TZ))

        self.assertEqual(
            [snapshot["marketDate"] for snapshot in snapshots],
            ["2026-12-01", "2026-11-30"],
        )
        self.assertEqual(snapshots[0]["index"]["asOf"], "2026-11-30")

    def test_scheduled_refresh_runs_after_close_and_retries_failures(self):
        close = datetime(2026, 12, 2, 16, 20, tzinfo=MARKET_TZ)
        first_attempt = close

        self.assertFalse(_scheduled_refresh_due(
            close - timedelta(minutes=1), "2026-12-01", None, None
        ))
        self.assertTrue(_scheduled_refresh_due(close, "2026-12-01", None, None))
        self.assertFalse(_scheduled_refresh_due(
            close + timedelta(minutes=29), "2026-12-01", first_attempt, "fetch failed"
        ))
        self.assertTrue(_scheduled_refresh_due(
            close + timedelta(minutes=30), "2026-12-01", first_attempt, "fetch failed"
        ))
        self.assertFalse(_scheduled_refresh_due(
            close + timedelta(hours=5), "2026-12-01", first_attempt, None
        ))
        self.assertFalse(_scheduled_refresh_due(close, "2026-12-02", None, None))

    def test_static_site_contains_market_sessions_and_company_data(self):
        latest = {"marketDate": "2026-12-02"}
        previous = {"marketDate": "2026-12-01"}
        stock_data = {
            "asOf": "2026-12-02",
            "stocks": [{"symbol": "AAA.AX", "name": "Alpha Ltd"}],
        }
        with TemporaryDirectory() as temporary_directory:
            output_dir = Path(temporary_directory) / "site"

            build_site([latest, previous], output_dir, stock_data)

            self.assertEqual(
                json.loads((output_dir / "data/latest.json").read_text())["marketDate"],
                "2026-12-02",
            )
            self.assertEqual(
                json.loads((output_dir / "data/previous.json").read_text())["marketDate"],
                "2026-12-01",
            )
            self.assertIn("CLOSING_BELL_STATIC = true", (output_dir / "static-config.js").read_text())
            self.assertEqual(
                json.loads((output_dir / "data/stocks.json").read_text()),
                stock_data,
            )


if __name__ == "__main__":
    unittest.main()
