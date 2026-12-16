#!/usr/bin/env python3
"""Collect public recent Telegram gift-upgrade rows from ChatCrawler.

The public page exposes a short live list. Poll frequently and retain observations
for 36 hours. This is an observed-time feed, not a claim of exact on-chain time.
"""
from __future__ import annotations

import json
import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import requests
from bs4 import BeautifulSoup

URL = "https://chatcrawler.app/c/gifts"
OUT = Path("data/upgrades.json")
UTC = timezone.utc


def now_iso() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds").replace("+00:00", "Z")


def normalize(s: str) -> str:
    return re.sub(r"\s+", " ", s).strip()


def event_nodes(soup: BeautifulSoup):
    # Prefer the exact live-upgrades area; fall back to any compact row containing
    # a gift number and the source's "model/owner → upgrader" arrow.
    headings = soup.find_all(string=re.compile(r"^(All upgrades|Все улучшения|Alle Upgrades|Toutes les améliorations)$", re.I))
    roots = []
    for h in headings:
        node = h.parent
        for _ in range(5):
            if node is None:
                break
            txt = normalize(node.get_text(" ", strip=True))
            if "→" in txt and re.search(r"#[0-9]{1,9}", txt):
                roots.append(node)
            node = node.parent if node else None

    candidates = []
    for root in roots:
        for tag in root.find_all(["a", "article", "li", "div", "tr", "p"]):
            txt = normalize(tag.get_text(" ", strip=True))
            if "→" in txt and re.search(r"#[0-9]{1,9}", txt) and len(txt) < 280:
                # Keep the smallest useful DOM node, not its containing section.
                if not any(
                    "→" in normalize(child.get_text(" ", strip=True))
                    and re.search(r"#[0-9]{1,9}", normalize(child.get_text(" ", strip=True)))
                    for child in tag.find_all(["a", "article", "li", "div", "tr", "p"])
                ):
                    candidates.append(txt)

    if not candidates:
        for tag in soup.find_all(["a", "article", "li", "tr"]):
            txt = normalize(tag.get_text(" ", strip=True))
            if "→" in txt and re.search(r"#[0-9]{1,9}", txt) and len(txt) < 280:
                candidates.append(txt)
    return list(dict.fromkeys(candidates))


def parse_row(raw: str, observed_at: str):
    m = re.search(r"(?P<gift>[A-Za-z][A-Za-z0-9'’ .-]{1,55}?)\s*#(?P<num>\d{1,9})(?P<left>.*?)→(?P<right>.*)", raw)
    if not m:
        return None
    right = normalize(m.group("right"))
    right = re.split(r"\b(?:just now|\d+\s*(?:sec|min|hour|day)s? ago|now)\b|только что|\d+\s*(?:сек|мин|час|дн).*?назад", right, maxsplit=1, flags=re.I)[0].strip(" ·|—-")
    left = normalize(m.group("left")).strip(" ·|—-")
    actor = right
    if not actor:
        return None
    return {
        "id": f'{m.group("gift").strip().lower()}:{m.group("num")}:{actor.lower()}',
        "gift": m.group("gift").strip(),
        "number": int(m.group("num")),
        "details": left,
        "upgrader": actor,
        "source_text": raw,
        "observed_at": observed_at,
        "source": "ChatCrawler",
        "source_url": URL,
    }


def main():
    response = requests.get(URL, headers={
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8",
        "Accept-Language": "en-US,en;q=0.9",
        "Referer": "https://chatcrawler.app/",
        "Cache-Control": "no-cache",
    }, timeout=25)
    response.raise_for_status()
    soup = BeautifulSoup(response.text, "html.parser")
    observed_at = now_iso()
    parsed = [e for row in event_nodes(soup) if (e := parse_row(row, observed_at))]
    if not parsed:
        print("No upgrade rows parsed; leaving previous feed untouched.", file=sys.stderr)
        sys.exit(2)

    OUT.parent.mkdir(parents=True, exist_ok=True)
    old = {"events": []}
    if OUT.exists():
        try:
            old = json.loads(OUT.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            pass

    by_id = {}
    cutoff = datetime.now(UTC) - timedelta(hours=36)
    # Preserve the first-seen timestamp for already-known gift numbers. Otherwise
    # a row that remains on the source page would look perpetually new.
    for event in old.get("events", []):
        try:
            stamp = datetime.fromisoformat(event["observed_at"].replace("Z", "+00:00"))
        except Exception:
            continue
        if stamp >= cutoff:
            by_id[event["id"]] = event
    new_count = 0
    for event in parsed:
        try:
            stamp = datetime.fromisoformat(event["observed_at"].replace("Z", "+00:00"))
        except Exception:
            continue
        if stamp >= cutoff and event["id"] not in by_id:
            by_id[event["id"]] = event
            new_count += 1
    if new_count == 0:
        print(f"No new upgrades. Retained {len(by_id)} observations.")
        return

    events = sorted(by_id.values(), key=lambda e: e["observed_at"], reverse=True)
    payload = {
        "updated_at": observed_at,
        "window_hours": 36,
        "source": "ChatCrawler public live upgrades feed",
        "coverage_note": "Collected observations begin when this scheduled collector is enabled; source page currently exposes a short live list.",
        "events": events,
    }
    OUT.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"Parsed {len(parsed)} live rows; retained {len(events)} observations for 36h.")


if __name__ == "__main__":
    main()
