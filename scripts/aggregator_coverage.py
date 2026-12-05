#!/usr/bin/env python3
"""Which events we only reach through competitor agendas, grouped by seller.

Every upcoming site event whose members all come from a competitor agenda
(build_site.AGGREGATOR_SOURCES) is grouped by the host of its buy link. Each
host is a candidate for a direct collector; "collector propio: sí" means we
already scrape that seller and the event slipped through (missed listing or a
dedupe miss), not that a new collector is needed.

    .venv/bin/python scripts/aggregator_coverage.py [--data-dir data] [--today YYYY-MM-DD]

Read-only: it reads the pipeline snapshot and writes nothing.
"""

from __future__ import annotations

import argparse
import sys
from collections import defaultdict
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import build_site  # noqa: E402

NO_LINK = "(sin link de compra)"
MAX_EXAMPLES = 5


def _own_seller_hosts() -> set[str]:
    """Hosts of the sellers we already collect directly."""
    from collectors import muchticket  # noqa: PLC0415 - avoid import cost for the pure helpers

    hosts = {entry["host"] for entry in muchticket.SOURCES}
    hosts |= {
        "clubtri.com",
        "venti.live",
        "ticketek.com.ar",
        "wearebombo.com",
        "tuentrada.com",
        "passline.com",
        "entradas.chauvin.com.ar",
        "events.flashpass.com.ar",
    }
    return hosts


def _is_competitor_only(event: dict) -> bool:
    sources = [source for source in event.get("sources") or [] if source]
    return bool(sources) and all(source in build_site.AGGREGATOR_SOURCES for source in sources)


def _host_owned(host: str, own_hosts: set[str]) -> bool:
    return any(host == own or host.endswith("." + own) for own in own_hosts)


def coverage(events: list[dict], own_hosts: set[str] | None = None) -> list[dict]:
    """Competitor-only events grouped by buy-link host, largest group first."""
    own_hosts = _own_seller_hosts() if own_hosts is None else own_hosts
    groups: dict[str, list[dict]] = defaultdict(list)
    for event in events:
        if _is_competitor_only(event):
            host = build_site.ticket_host(event.get("ticket_url")) or NO_LINK
            groups[host].append(event)
    rows = [
        {
            "host": host,
            "count": len(members),
            "own_collector": host != NO_LINK and _host_owned(host, own_hosts),
            "examples": [member.get("title") or "" for member in members[:MAX_EXAMPLES]],
        }
        for host, members in groups.items()
    ]
    return sorted(rows, key=lambda row: (-row["count"], row["host"]))


def summary(events: list[dict]) -> dict:
    return {
        "total": len(events),
        "competitor_only": sum(1 for event in events if _is_competitor_only(event)),
        "competitor_any": sum(
            1
            for event in events
            if any(source in build_site.AGGREGATOR_SOURCES for source in event.get("sources") or [])
        ),
    }


def render(events: list[dict], own_hosts: set[str] | None = None) -> str:
    totals = summary(events)
    lines = [
        f"Competidores: {', '.join(build_site.AGGREGATOR_SOURCES)}",
        f"Solo por competidores: {totals['competitor_only']} de {totals['total']} eventos "
        f"(con algún competidor: {totals['competitor_any']})",
        "",
    ]
    for row in coverage(events, own_hosts):
        owned = "sí" if row["own_collector"] else "no"
        lines.append(f"{row['count']:4d}  {row['host']}  (collector propio: {owned})")
        for title in row["examples"]:
            lines.append(f"        - {title}")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--data-dir", default=str(ROOT / "data"))
    parser.add_argument("--today", default=None, help="override today's date (YYYY-MM-DD)")
    args = parser.parse_args(argv)
    today = date.fromisoformat(args.today) if args.today else date.today()
    events = build_site.collect_site_events(Path(args.data_dir), today)[0]
    print(render(events))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
