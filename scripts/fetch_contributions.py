#!/usr/bin/env python3
"""Fetch GitHub contribution calendar for srinivasJ29 into data/contributions.json."""

from __future__ import annotations

import json
import os
import re
import sys
import urllib.request
from collections import defaultdict
from datetime import datetime, timezone
from html.parser import HTMLParser
from pathlib import Path

USERNAME = os.environ.get("GITHUB_USERNAME", "srinivasJ29")
OUT_PATH = Path(__file__).resolve().parent.parent / "data" / "contributions.json"


class ContributionParser(HTMLParser):
    """Parse GitHub's contributions SVG/table markup for day cells and tooltips."""

    def __init__(self) -> None:
        super().__init__()
        self.cells: list[dict] = []
        self.tooltips: dict[str, str] = {}
        self._active_tip_for: str | None = None
        self._tip_buf: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attr_map = dict(attrs)
        if tag == "td" and "data-date" in attr_map and "data-level" in attr_map:
            self.cells.append(
                {
                    "date": attr_map["data-date"] or "",
                    "id": attr_map.get("id") or "",
                    "level": int(attr_map["data-level"] or 0),
                }
            )
        elif tag == "tool-tip" and "for" in attr_map:
            self._active_tip_for = attr_map["for"]
            self._tip_buf = []

    def handle_data(self, data: str) -> None:
        if self._active_tip_for is not None:
            self._tip_buf.append(data)

    def handle_endtag(self, tag: str) -> None:
        if tag == "tool-tip" and self._active_tip_for is not None:
            self.tooltips[self._active_tip_for] = "".join(self._tip_buf).strip()
            self._active_tip_for = None
            self._tip_buf = []


def parse_count(tip: str) -> int:
    if not tip or tip.startswith("No contributions"):
        return 0
    m = re.search(r"(\d+)\s+contribution", tip)
    return int(m.group(1)) if m else 0


def fetch_contributions(username: str) -> dict:
    url = f"https://github.com/users/{username}/contributions"
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": "Mozilla/5.0 (compatible; readme-card-updater/1.0)",
            "Accept": "text/html",
        },
    )
    with urllib.request.urlopen(req, timeout=30) as resp:
        html = resp.read().decode("utf-8", errors="replace")

    parser = ContributionParser()
    parser.feed(html)

    if not parser.cells:
        raise RuntimeError(f"No contribution cells found for user {username}")

    days = []
    for cell in parser.cells:
        tip = parser.tooltips.get(cell["id"], "")
        count = parse_count(tip)
        days.append(
            {
                "date": cell["date"],
                "count": count,
                "level": cell["level"],
            }
        )

    days.sort(key=lambda d: d["date"])

    total = sum(d["count"] for d in days)
    active_days = sum(1 for d in days if d["count"] > 0)

    # Longest streak
    longest_streak = 0
    run = 0
    for d in days:
        if d["count"] > 0:
            run += 1
            if run > longest_streak:
                longest_streak = run
        else:
            run = 0

    # Current streak (allowing today=0 if yesterday had activity)
    current_streak = 0
    idx = len(days) - 1
    if idx >= 0 and days[idx]["count"] == 0:
        idx -= 1
    while idx >= 0 and days[idx]["count"] > 0:
        current_streak += 1
        idx -= 1

    busiest = max(days, key=lambda d: (d["count"], d["date"]))

    # Monthly aggregates (preserve chronological order, take last 12 months if 13 partial)
    month_totals: dict[str, int] = defaultdict(int)
    for d in days:
        ym = d["date"][:7]
        month_totals[ym] += d["count"]

    sorted_yms = sorted(month_totals.keys())[-12:]
    months = []
    for ym in sorted_yms:
        dt = datetime.strptime(ym, "%Y-%m")
        months.append(
            {
                "key": ym,
                "label": dt.strftime("%b"),
                "count": month_totals[ym],
            }
        )

    # Group days into Sunday-Saturday weeks (matching GitHub's grid)
    weeks: list[list[dict | None]] = []
    current_week: list[dict | None] = [None] * 7
    for d in days:
        # Python weekday(): Mon=0..Sun=6 -> Sun=0..Sat=6
        dow = (datetime.strptime(d["date"], "%Y-%m-%d").weekday() + 1) % 7
        if dow == 0 and any(x is not None for x in current_week):
            weeks.append(current_week)
            current_week = [None] * 7
        current_week[dow] = d
    if any(x is not None for x in current_week):
        weeks.append(current_week)

    return {
        "username": username,
        "generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "range": {"start": days[0]["date"], "end": days[-1]["date"]},
        "total_contributions": total,
        "active_days": active_days,
        "current_streak": current_streak,
        "longest_streak": longest_streak,
        "busiest_day": {"date": busiest["date"], "count": busiest["count"]},
        "months": months,
        "weeks": weeks,
    }


def main() -> int:
    data = fetch_contributions(USERNAME)
    OUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    OUT_PATH.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    print(
        f"Wrote {OUT_PATH} ({data['total_contributions']} contributions, "
        f"{data['active_days']} active days, streak {data['current_streak']}/{data['longest_streak']}, "
        f"busiest {data['busiest_day']['date']}={data['busiest_day']['count']})"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
