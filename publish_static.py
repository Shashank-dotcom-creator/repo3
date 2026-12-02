"""Build a static GitHub Pages package from the latest ASX sessions."""

from __future__ import annotations

import json
import shutil
import sys
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parent
SITE_DIR = ROOT / "site"
ASSETS = ("index.html", "styles.css", "dashboard.js")

sys.path.insert(0, str(ROOT))
import server


def build_site(
    snapshots: list[dict[str, Any]],
    output_dir: Path = SITE_DIR,
    stock_data: dict[str, Any] | None = None,
) -> None:
    if len(snapshots) < 2:
        raise RuntimeError("Both latest and previous session snapshots are required.")
    latest, previous = snapshots[:2]
    if latest["marketDate"] <= previous["marketDate"]:
        raise ValueError("Snapshots must be ordered from latest to previous.")

    output_dir.mkdir(parents=True, exist_ok=True)
    for asset in ASSETS:
        shutil.copyfile(ROOT / asset, output_dir / asset)
    (output_dir / "static-config.js").write_text(
        "window.CLOSING_BELL_STATIC = true;\n",
        encoding="utf-8",
    )

    data_dir = output_dir / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    for filename, snapshot in (("latest.json", latest), ("previous.json", previous)):
        (data_dir / filename).write_text(
            json.dumps(snapshot, separators=(",", ":")),
            encoding="utf-8",
        )
    (data_dir / "sessions.json").write_text(
        json.dumps(
            {"latestDate": latest["marketDate"], "previousDate": previous["marketDate"]},
            separators=(",", ":"),
        ),
        encoding="utf-8",
    )
    (data_dir / "stocks.json").write_text(
        json.dumps(
            stock_data or {"asOf": None, "stocks": []},
            separators=(",", ":"),
        ),
        encoding="utf-8",
    )


def main() -> None:
    snapshots = server.build_snapshots()
    build_site(snapshots, stock_data=server.load_stock_database())
    print(f"Static dashboard built at {SITE_DIR}")


if __name__ == "__main__":
    main()
