"""Coverage report: which sellers we only reach through competitor agendas."""

from scripts import aggregator_coverage


def ev(sources, ticket_url=None, title="Show"):
    return {"sources": sources, "ticket_url": ticket_url, "title": title, "dates": ["2026-12-04"]}


def test_groups_competitor_only_events_by_ticket_host():
    events = [
        ev(["cualpinta"], "https://cultutickets.com/A/", "A"),
        ev(["quehacemos"], "https://www.cultutickets.com/B/", "B"),
        ev(["elevenflow"], "https://www.plateanet.com/C", "C"),
        ev(["cualpinta", "quehacemos"], None, "D"),
        ev(["cualpinta", "cultutickets"], "https://cultutickets.com/E/", "E"),
        ev(["municipal"], None, "F"),
    ]
    rows = aggregator_coverage.coverage(events)
    assert [(r["host"], r["count"]) for r in rows] == [
        ("cultutickets.com", 2),
        ("(sin link de compra)", 1),
        ("plateanet.com", 1),
    ]
    assert rows[0]["examples"] == ["A", "B"]
    assert rows[0]["own_collector"] is True
    assert rows[2]["own_collector"] is False


def test_summary_counts_competitor_only_share():
    events = [ev(["cualpinta"], None), ev(["municipal"], None), ev(["cualpinta", "venti"], None)]
    summary = aggregator_coverage.summary(events)
    assert summary == {"total": 3, "competitor_only": 1, "competitor_any": 2}


def test_render_lists_hosts_and_totals():
    events = [ev(["cualpinta"], "https://cultutickets.com/A/", "A")]
    text = aggregator_coverage.render(events)
    assert "1 de 1 eventos" in text
    assert "cultutickets.com" in text
    assert "collector propio: sí" in text
