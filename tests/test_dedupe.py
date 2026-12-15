"""Tests for cross-source dedupe (venue+date fingerprint, slug join, fuzzy title)."""

from datetime import date
from itertools import permutations

from lib.dedupe import (
    canonical_seller_id,
    cluster_events,
    extract_slug,
    night_date,
    normalize_text,
    series_prefix_conflict,
    strip_title_noise,
    title_similarity,
)
from lib.schema import Event


def make_event(source, title, venue, date_start, ticket_url=None, event_id=None, **overrides):
    fields = dict(
        source=source,
        source_event_id=event_id or title,
        title=title,
        venue_name=venue,
        venue_raw=venue,
        date_start=date_start,
        ticket_url=ticket_url,
    )
    fields.update(overrides)
    return Event(**fields)


def cluster_refs(clusters):
    return sorted(sorted(f"{e['source']}:{e['source_event_id']}" for e in c["events"]) for c in clusters)


def only_cluster(events):
    """The one cluster the rows must form, so a member can be inspected."""
    clusters = cluster_events(events)
    assert len(clusters) == 1, cluster_refs(clusters)
    return clusters[0]


class TestNormalizeText:
    def test_lowercase_and_punctuation(self):
        assert normalize_text("DANTE SPINETTA - CLUB TRI") == "dante spinetta club tri"

    def test_strips_accents(self):
        assert normalize_text("Sáb 14 de Octubre") == "sab 14 de octubre"

    def test_collapses_whitespace(self):
        assert normalize_text("  Jam   de  Jazz & Dibujo ") == "jam de jazz dibujo"


class TestSpanishDatePhrase:
    """A date stamped into the title names the same event, not a new one."""

    def test_date_phrase_is_stripped_for_matching(self):
        assert strip_title_noise("Colyn 21 noviembre 2026") == "Colyn"
        assert strip_title_noise("Solomun 2 de enero de 2027") == "Solomun"

    def test_single_artist_title_matches_the_date_stamped_copy(self):
        stamped = make_event("quehacemos", "Colyn 21 noviembre 2026", "Mute", "2026-11-21")
        opening = make_event("bombo", "OPENING COLYN, COEUS, CROMIND", "Mute", "2026-11-21")
        clusters = cluster_events([stamped, opening])
        assert len(clusters) == 1


class TestSameSourceCorroboration:
    """A third source can prove two same-source titles are one event."""

    def test_two_quehacemos_titles_join_through_bombo(self):
        opening = make_event("quehacemos", "MUTE OPENING", "Mute", "2026-11-21")
        bombo = make_event("bombo", "OPENING COLYN, COEUS, CROMIND", "Mute", "2026-11-21")
        stamped = make_event(
            "quehacemos",
            "Colyn 21 noviembre 2026",
            "Mute",
            "2026-11-21",
            event_id="quehacemos-2",
        )
        clusters = cluster_events([opening, bombo, stamped])
        assert len(clusters) == 1
        assert len(clusters[0]["events"]) == 3

    def test_two_distinct_same_source_titles_stay_apart_without_a_bridge(self):
        first = make_event("quehacemos", "MUTE OPENING", "Mute", "2026-11-21")
        second = make_event("quehacemos", "Colyn 21 noviembre 2026", "Mute", "2026-11-21", event_id="q2")
        assert cluster_events([first, second]) == []

    def test_other_show_at_the_venue_does_not_pull_a_single_title_in(self):
        fabiana = make_event(
            "cultutickets",
            "SAB 21 DE NOV FABIANA CANTILO EN MAR DEL PLATA",
            "Brew House",
            "2026-11-21",
        )
        pepo = make_event("cultutickets", "SAB 21 NOV EL PEPO", "Brew House", "2026-11-21", event_id="c2")
        bridge = make_event("cualpinta", "Fabiana Cantilo", "Brew House", "2026-11-21")
        clusters = cluster_events([fabiana, pepo, bridge])
        assert len(clusters) == 1
        assert len(clusters[0]["events"]) == 2
        assert {event["source"] for event in clusters[0]["events"]} == {"cultutickets", "cualpinta"}

    def test_supermerk_single_token_needs_its_own_corroboration(self):
        rastone = make_event("cultutickets", "NOCHE RASTONE", "Brew House", "2026-11-27")
        supermerk = make_event(
            "cultutickets",
            "VIER 27 DE NOV SUPERMERK2",
            "Brew House",
            "2026-11-27",
            event_id="c2",
        )
        bridge = make_event("elevenflow", "NOCHE RASTONE", "Brew House", "2026-11-27")
        clusters = cluster_events([rastone, supermerk, bridge])
        assert len(clusters) == 1
        assert len(clusters[0]["events"]) == 2

    def test_independent_bridges_do_not_merge_two_distinct_same_source_shows(self):
        dante = make_event("quehacemos", "Dante", "Brew House", "2026-11-21")
        dante_bridge = make_event("cualpinta", "Dante", "Brew House", "2026-11-21")
        nico = make_event("quehacemos", "Nico", "Brew House", "2026-11-21", event_id="q2")
        nico_bridge = make_event("elevenflow", "Nico", "Brew House", "2026-11-21")
        clusters = cluster_events([dante, dante_bridge, nico, nico_bridge])
        assert len(clusters) == 2
        assert all(len(cluster["events"]) == 2 for cluster in clusters)


class TestExtractSlug:
    def test_articket_slug_with_trailing_slash(self):
        url = "https://articket.com.ar/DANTE-SPINETTA-CLUB-TRI/"
        assert extract_slug(url) == "articket.com.ar:dante-spinetta-club-tri"

    def test_articket_slug_without_trailing_slash(self):
        url = "https://articket.com.ar/DANTE-SPINETTA-CLUB-TRI"
        assert extract_slug(url) == "articket.com.ar:dante-spinetta-club-tri"

    def test_passline_slug(self):
        url = "https://www.passline.com/eventos/flaco-vazquez-mar-del-plata-5359"
        assert extract_slug(url) == "www.passline.com:flaco-vazquez-mar-del-plata-5359"

    def test_flashpass_event_page_takes_the_segment_after_eventos(self):
        # Dogma stores the seller's page for the event; Flashpass can append a
        # seller segment after the slug (the Mind Against row does). The event
        # is the first segment after /eventos/, not the last one.
        assert extract_slug(
            "https://events.flashpass.com.ar/eventos/"
            "mind-against-en-el-calamar-loco-casa-pampa-playa-7486/"
            "federico-ciappina-5895"
        ) == (
            "events.flashpass.com.ar:"
            "mind-against-en-el-calamar-loco-casa-pampa-playa-7486"
        )
        assert extract_slug(
            "https://events.flashpass.com.ar/eventos/vibrate-mar-del-plata-7024"
        ) == "events.flashpass.com.ar:vibrate-mar-del-plata-7024"

    def test_ticketek_uses_the_event_segment_not_the_venue(self):
        # Ticketek ends its URLs with the venue: /<event>/<venue>.
        assert extract_slug("https://www.ticketek.com.ar/hairspray/teatro-tronador") == (
            "www.ticketek.com.ar:hairspray"
        )
        assert extract_slug("https://www.ticketek.com.ar/abel-pintos/teatro-tronador") == (
            "www.ticketek.com.ar:abel-pintos"
        )

    def test_ticketek_single_segment_still_works(self):
        assert extract_slug("https://www.ticketek.com.ar/abel-pintos") == (
            "www.ticketek.com.ar:abel-pintos"
        )

    def test_venti_event_survives_the_organiser_segment(self):
        # Venti appends the organiser to its event page; the event is the
        # segment after `/evento/`, the same one `collectors/venti.py` builds
        # from the record's own `urlName`.
        assert extract_slug(
            "https://venti.live/evento/umano-x-nomade-summer-opening-s-bado-26-12/umano"
        ) == "venti.live:umano-x-nomade-summer-opening-s-bado-26-12"
        assert extract_slug(
            "https://venti.live/evento/umano-x-nomade-summer-opening-s-bado-26-12"
        ) == "venti.live:umano-x-nomade-summer-opening-s-bado-26-12"

    def test_instagram_is_not_a_ticket_slug(self):
        assert extract_slug("https://www.instagram.com/p/Dd7bsectNjW/") is None

    def test_empty_url(self):
        assert extract_slug(None) is None
        assert extract_slug("") is None


class TestCanonicalSellerId:
    """S4(a): one seller event, one identity, whatever the readable slug says."""

    def test_bombo_serves_the_same_event_with_and_without_a_readable_slug(self):
        # S1: Cual Pinta records /evento/<id> and Bombo the titled form; the
        # trailing hex is the event id in both.
        bare = "https://wearebombo.com/evento/6ac79220821e4edecab2305a"
        titled = (
            "https://wearebombo.com/evento/"
            "ano-nuevo-en-mute-miss-monique-6ac79220821e4edecab2305a"
        )
        assert canonical_seller_id(bare) == "wearebombo.com:6ac79220821e4edecab2305a"
        assert canonical_seller_id(titled) == canonical_seller_id(bare)

    def test_query_string_and_fragment_do_not_name_another_event(self):
        base = "https://wearebombo.com/evento/miss-monique-6ac79220821e4edecab2305a"
        shared = (
            base
            + "?_branch_match_id=1627036281384239638&utm_source=app"
            + "#entradas"
        )
        assert canonical_seller_id(shared) == canonical_seller_id(base)

    def test_flashpass_numeric_id_survives_the_trailing_seller_segment(self):
        assert canonical_seller_id(
            "https://events.flashpass.com.ar/eventos/sunset-cachengue-1881"
        ) == "events.flashpass.com.ar:1881"
        assert canonical_seller_id(
            "https://events.flashpass.com.ar/eventos/sunset-cachengue-1881/"
            "federico-ciappina-5895"
        ) == "events.flashpass.com.ar:1881"

    def test_flashpass_different_numbers_are_different_events(self):
        first = "https://events.flashpass.com.ar/eventos/sunset-cachengue-1881"
        second = "https://events.flashpass.com.ar/eventos/sunset-cachengue-3932"
        assert canonical_seller_id(first) != canonical_seller_id(second)

    def test_alpogo_numeric_id(self):
        assert canonical_seller_id(
            "https://alpogo.com/evento/descarnado-en-vorterix-mdq-junto-a-yumhji-makt-y-morir-30327"
        ) == "alpogo.com:30327"

    def test_a_seller_without_an_opaque_event_id_has_no_canonical_id(self):
        # The readable Passline slug is the page, not an event key: two
        # functions of one show have different pages.
        assert canonical_seller_id(
            "https://www.passline.com/eventos/miercoles-61-jones-rooster"
        ) is None
        assert canonical_seller_id("https://www.instagram.com/p/Dd7bsectNjW/") is None

    def test_missing_url(self):
        assert canonical_seller_id(None) is None
        assert canonical_seller_id("") is None


class TestTitleSimilarity:
    def test_subset_titles_score_high(self):
        score = title_similarity("Dante Spinetta en Club TRI", "DANTE SPINETTA - CLUB TRI")
        assert score >= 85

    def test_unrelated_titles_score_low(self):
        score = title_similarity("Jam de Jazz & Dibujo", "MALA SANGRE 40 AÑOS DE OKTUBRE")
        assert score < 85


class TestClusterEvents:
    def test_same_slug_joins_exactly(self):
        a = make_event(
            "clubtri", "Dante Spinetta en Club TRI", "Club TRI", "2026-11-14",
            ticket_url="https://articket.com.ar/DANTE-SPINETTA-CLUB-TRI",
        )
        b = make_event(
            "articket", "DANTE SPINETTA - CLUB TRI", "Club TRI", "2026-11-14",
            ticket_url="https://articket.com.ar/DANTE-SPINETTA-CLUB-TRI/",
        )
        clusters = cluster_events([a, b])
        assert len(clusters) == 1
        assert clusters[0]["pairs"][0]["kind"] == "ticket_slug"

    def test_fuzzy_title_joins_within_same_venue_and_date(self):
        a = make_event("municipal", "Dante Spinetta", "Club TRI", "2026-11-14")
        b = make_event("articket", "DANTE SPINETTA - CLUB TRI", "Club TRI", "2026-11-14")
        clusters = cluster_events([a, b])
        assert len(clusters) == 1
        assert clusters[0]["pairs"][0]["kind"] == "title_fuzzy"
        assert clusters[0]["pairs"][0]["score"] >= 85

    def test_date_prefix_noise_does_not_fake_a_match(self):
        # CultuTickets embeds "VIER 16 DE OKTUBRE MDP" in the title; it must
        # not make an unrelated same-venue same-date event look similar.
        a = make_event("municipal", "Oktubre MdP", "Brew House", "2026-10-16")
        b = make_event(
            "cultutickets", "VIER 16 DE OKTUBRE MDP UNA OBRA REDONDA",
            "Ciudad Cultural Brew House", "2026-10-16",
        )
        assert cluster_events([a, b]) == []

    def test_date_prefix_noise_is_stripped_for_matching(self):
        a = make_event("municipal", "Una Obra Redonda en Brew House", "Brew House", "2026-10-16")
        b = make_event(
            "cultutickets", "VIER 16 DE OKTUBRE MDP UNA OBRA REDONDA",
            "Ciudad Cultural Brew House", "2026-10-16",
        )
        assert len(cluster_events([a, b])) == 1

    def test_same_venue_and_date_but_different_show_stays_split(self):
        a = make_event("clubtri", "Jam de Jazz & Dibujo", "Club TRI", "2026-10-15")
        b = make_event("articket", "MALA SANGRE 40 AÑOS DE OKTUBRE", "Club TRI", "2026-10-15")
        assert cluster_events([a, b]) == []

    def test_same_source_festival_prefix_does_not_merge_distinct_shows(self):
        a = make_event(
            "auditorium",
            "41° Festival Internacional de Cine: Children Untold",
            "Teatro Auditorium",
            "2026-11-06",
        )
        b = make_event(
            "auditorium",
            "41° Festival Internacional de Cine: Los relatos",
            "Teatro Auditorium",
            "2026-11-06",
        )
        assert cluster_events([a, b]) == []

    def test_festival_prefix_does_not_merge_distinct_films_across_sources(self):
        a = make_event(
            "auditorium",
            "41° Festival Internacional de Cine: Children Untold",
            "Teatro Auditorium",
            "2026-11-06",
        )
        b = make_event(
            "auditorium",
            "41° Festival Internacional de Cine: Los relatos",
            "Teatro Auditorium",
            "2026-11-06",
        )
        c = make_event(
            "elevenflow",
            "41 FESTIVAL INTERNACIONAL DE CINE - LOS RELATOS",
            "Teatro Auditorium",
            "2026-11-06",
        )

        clusters = cluster_events([a, b, c])

        assert len(clusters) == 1
        assert {event["title"] for event in clusters[0]["events"]} == {b.title, c.title}

    def test_cross_source_bridge_does_not_merge_two_same_source_shows(self):
        kids = make_event("cultutickets", "HALLOWEEN KIDS", "Brew House", "2026-10-31")
        nico = make_event("cultutickets", "HALLOWEEN NICO MATTIOLI", "Brew House", "2026-10-31")
        bridge = make_event(
            "cualpinta",
            "Halloween Kids - Nico Mattioli",
            "Brew House",
            "2026-10-31",
        )

        clusters = cluster_events([kids, nico, bridge])

        assert len(clusters) == 1
        assert len(clusters[0]["events"]) == 2
        assert {event["source"] for event in clusters[0]["events"]} == {
            "cultutickets",
            "cualpinta",
        }

    def test_same_source_exact_title_still_joins(self):
        a = make_event("venti", "CLUB QUBA | 22.10 QUEVES", "Quba", "2026-10-22")
        b = make_event("venti", "CLUB QUBA | 22.10 QUEVES", "Quba", "2026-10-22")
        clusters = cluster_events([a, b])
        assert len(clusters) == 1
        assert clusters[0]["pairs"][0]["kind"] == "title_fuzzy"
        assert clusters[0]["pairs"][0]["score"] == 100.0

    def test_same_title_different_venue_stays_split(self):
        a = make_event("municipal", "Abel Pintos", "Teatro Tronador", "2026-11-07")
        b = make_event("articket", "Abel Pintos", "Teatro Colón", "2026-11-07")
        assert cluster_events([a, b]) == []

    def test_same_title_same_venue_different_date_stays_split(self):
        a = make_event("clubtri", "Dante Spinetta en Club TRI", "Club TRI", "2026-11-14")
        b = make_event("articket", "DANTE SPINETTA - CLUB TRI", "Club TRI", "2026-11-15")
        assert cluster_events([a, b]) == []

    def test_venue_normalization_ignores_accents_and_case(self):
        a = make_event("municipal", "Abel Pintos", "TEATRO MUNICIPAL COLÓN", "2026-11-07")
        b = make_event("articket", "ABEL PINTOS", "Teatro Municipal Colon", "2026-11-07")
        assert len(cluster_events([a, b])) == 1

    def test_venue_aliases_join_cross_source_spellings(self):
        a = make_event("municipal", "Rey Garufa", "Brew House", "2026-12-05")
        b = make_event("cultutickets", "REY GARUFA", "Ciudad Cultural Brew House", "2026-12-05")
        assert len(cluster_events([a, b])) == 1

    def test_registry_variant_not_in_the_old_hardcoded_map_joins(self):
        # The Sheraton oddity: the municipal source names the hall, Articket
        # names the hotel. The registry is the source of truth now.
        a = make_event("municipal", "La Vin - Los Totora Tour", "Sheraton Mar del Plata - Auditorium Victoria Ocampo", "2026-10-24")
        b = make_event("articket", "LA VIN - LOS TOTORA TOUR", "Sheraton Mar del Plata", "2026-10-24")
        assert len(cluster_events([a, b])) == 1

    def test_villa_victoria_and_sheraton_hall_do_not_merge(self):
        # Both spellings contain "Victoria Ocampo" but they are different places.
        a = make_event("municipal", "Coro de Cámara", "Villa Victoria Ocampo", "2026-11-07")
        b = make_event("municipal", "Coro de Cámara", "Sheraton Mar del Plata - Auditorium Victoria Ocampo", "2026-11-07")
        assert cluster_events([a, b]) == []

    def test_unknown_venues_fall_back_to_normalized_raw(self):
        a = make_event("municipal", "Peña del Barrio", "Bolichito de la Esquina!", "2026-11-07")
        b = make_event("municipal", "Peña del Barrio", "Bolichito de la esquina", "2026-11-07")
        c = make_event("municipal", "Peña del Barrio", "Otro Bolichito", "2026-11-07")
        clusters = cluster_events([a, b, c])
        assert len(clusters) == 1
        assert len(clusters[0]["events"]) == 2

    def test_events_without_date_are_ignored(self):
        a = make_event("municipal", "Sin fecha", "Club TRI", None)
        b = make_event("articket", "Sin fecha", "Club TRI", None)
        assert cluster_events([a, b]) == []

    def test_three_way_cluster_reports_pair_evidence(self):
        a = make_event("municipal", "Dante Spinetta", "Club TRI", "2026-11-14")
        b = make_event(
            "clubtri", "Dante Spinetta en Club TRI", "Club TRI", "2026-11-14",
            ticket_url="https://articket.com.ar/DANTE-SPINETTA-CLUB-TRI",
        )
        c = make_event(
            "articket", "DANTE SPINETTA - CLUB TRI", "Club TRI", "2026-11-14",
            ticket_url="https://articket.com.ar/DANTE-SPINETTA-CLUB-TRI/",
        )
        clusters = cluster_events([a, b, c])
        assert len(clusters) == 1
        assert len(clusters[0]["events"]) == 3
        kinds = {p["kind"] for p in clusters[0]["pairs"]}
        assert "ticket_slug" in kinds


class TestClusterEventsByOccurrences:
    def test_occurrence_intersection_joins_multi_date_events(self):
        # Tan Biónica: municipal expands 21+22/11; Articket lists 21/11 only.
        a = make_event(
            "municipal", "Tan Biónica", "Estadio Polideportivo Islas Malvinas", "2026-11-21",
            occurrences=["2026-11-21", "2026-11-22"],
        )
        b = make_event(
            "articket", "TAN BIONICA", "Polideportivo Islas Malvinas", "2026-11-21",
            occurrences=["2026-11-21"],
        )
        assert len(cluster_events([a, b])) == 1

    def test_occurrence_intersection_joins_when_start_dates_differ(self):
        # Abel Pintos: municipal range 07-08/11; the seller lists the second
        # date. The old date_start gate would miss this pair.
        a = make_event(
            "municipal", "Abel Pintos", "Teatro Tronador", "2026-11-07",
            occurrences=["2026-11-07", "2026-11-08"],
        )
        b = make_event("articket", "ABEL PINTOS", "Teatro Tronador", "2026-11-08", occurrences=["2026-11-08"])
        assert len(cluster_events([a, b])) == 1

    def test_disjoint_occurrences_split_even_when_start_dates_match(self):
        a = make_event(
            "municipal", "Orquesta Municipal de Tango", "Teatro Municipal Colón", "2026-10-17",
            occurrences=["2026-10-17"],
        )
        b = make_event(
            "articket", "ORQUESTA MUNICIPAL DE TANGO", "Teatro Municipal Colón", "2026-10-17",
            occurrences=["2026-10-31"],
        )
        assert cluster_events([a, b]) == []

    def test_disjoint_occurrences_stay_split(self):
        # Same venue and similar title, but different sessions of a cycle.
        a = make_event(
            "municipal", "Orquesta Municipal de Tango", "Teatro Municipal Colón", "2026-10-17",
            occurrences=["2026-10-17"],
        )
        b = make_event(
            "articket", "ORQUESTA MUNICIPAL DE TANGO", "Teatro Municipal Colon", "2026-10-31",
            occurrences=["2026-10-31"],
        )
        assert cluster_events([a, b]) == []

    def test_empty_occurrences_fall_back_to_date_start(self):
        # A range without recurrence info (occurrences=[]) still matches by
        # start date against a source that knows the exact date.
        a = make_event("municipal", "Rey Garufa", "Brew House", "2026-12-05", occurrences=[])
        b = make_event(
            "cultutickets", "REY GARUFA", "Ciudad Cultural Brew House", "2026-12-05",
            occurrences=["2026-12-05"],
        )
        assert len(cluster_events([a, b])) == 1

    def test_empty_occurrences_different_start_dates_stay_split(self):
        a = make_event("municipal", "Rey Garufa", "Brew House", "2026-12-05", occurrences=[])
        b = make_event(
            "cultutickets", "REY GARUFA", "Ciudad Cultural Brew House", "2026-12-06",
            occurrences=["2026-12-06"],
        )
        assert cluster_events([a, b]) == []

    def test_cluster_reports_canonical_venue_and_union_of_dates(self):
        a = make_event(
            "municipal", "Tan Biónica", "Estadio Polideportivo Islas Malvinas", "2026-11-21",
            occurrences=["2026-11-21", "2026-11-22"],
        )
        b = make_event(
            "articket", "TAN BIONICA", "Polideportivo Islas Malvinas", "2026-11-21",
            occurrences=["2026-11-21"],
        )
        cluster = cluster_events([a, b])[0]
        assert cluster["venue"] == "polideportivo-islas-malvinas"
        assert cluster["venue_name"] == "Polideportivo Islas Malvinas"
        assert cluster["dates"] == ["2026-11-21", "2026-11-22"]


class TestOla1Sources:
    """New wave-1 sources must join the same event, not duplicate it."""

    def test_venti_and_punto_la_vin_join(self):
        a = make_event("venti", "LA VIN - LOS TOTORA TOUR", "Sheraton Mar del Plata Hotel", "2026-10-24")
        b = make_event("punto", "La Vin - Los Totora Tour", "Sheraton Mar del Plata Hotel", "2026-10-24")
        assert len(cluster_events([a, b])) == 1

    def test_ticketek_and_punto_dillom_join(self):
        a = make_event("ticketek", "Dillom", "Bendu Arena", "2027-01-30")
        b = make_event("punto", "Dillom", "Bendu Arena", "2027-01-30")
        assert len(cluster_events([a, b])) == 1

    def test_venti_ticket_slug_joins_its_event_page(self):
        a = make_event(
            "venti", "CLUB QUBA | 22.10 QUEVES", "Quba, café de mar", "2026-10-22",
            ticket_url="https://venti.live/evento/club-quba-22-10-queves",
        )
        b = make_event(
            "punto", "CLUB QUBA | 22.10 QUEVES", "Quba, café de mar", "2026-10-22",
            ticket_url="https://venti.live/evento/club-quba-22-10-queves/",
        )
        cluster = cluster_events([a, b])[0]
        assert cluster["pairs"][0]["kind"] == "ticket_slug"

    def test_bombo_and_punto_mute_join(self):
        a = make_event("bombo", "SOLOMUN - MUTE", "Mute Club de Mar", "2027-01-02")
        b = make_event("punto", "Solomun", "Mute Club de Mar", "2027-01-02")
        assert len(cluster_events([a, b])) == 1

    def test_date_token_in_the_middle_does_not_block_a_match(self):
        a = make_event("bombo", "CLUB QUBA | 22.10 QUEVES", "Quba, café de mar", "2026-10-22")
        b = make_event("punto", "Queves", "Quba", "2026-10-22")
        assert len(cluster_events([a, b])) == 1

    def test_artist_plus_album_title_joins(self):
        a = make_event("municipal", "Diego Torres - Mi Norte y Mi Sur", "Arena Mar del Plata", "2026-11-04")
        b = make_event("punto", "Diego Torres en Arena Mardel Plata", "Arena Mardel Plata", "2026-11-04")
        cluster = cluster_events([a, b])[0]
        assert cluster["pairs"][0]["kind"] in {"title_core", "title_prefix"}

    def test_artist_plus_tour_title_joins(self):
        a = make_event("punto", "Sergio Dalma en Arena Mardel Plata", "Arena Mardel Plata", "2026-11-10")
        b = make_event("municipal", "Sergio Dalma Tour Ritorno a Via Dalma", "Arena Mar del Plata", "2026-11-10")
        assert len(cluster_events([a, b])) == 1

    def test_small_spelling_variant_joins(self):
        a = make_event("municipal", "Baglieto Vitale", "Radio City", "2026-11-07")
        b = make_event("punto", "Baglietto Vital presentan Bodas de Coral", "Teatro Radio City", "2026-11-07")
        assert len(cluster_events([a, b])) == 1

    def test_artist_prefix_with_different_show_title_joins(self):
        a = make_event("municipal", "Patricia Luca - Ahora Solo Faltas Tú.", "Vorterix", "2026-10-31")
        b = make_event("punto", "PATRICIA LUCAS - TRIBUTO A RITA LEE EN VORTERIX", "Vorterix Mar del Plata", "2026-10-31")
        cluster = cluster_events([a, b])[0]
        assert cluster["pairs"][0]["kind"] == "title_prefix"

    def test_generic_first_words_do_not_fake_a_match(self):
        a = make_event("municipal", "Fiesta de la Cerveza", "Brew House", "2026-11-07")
        b = make_event("punto", "Fiesta de la Primavera", "Brew House", "2026-11-07")
        assert cluster_events([a, b]) == []

    def test_different_festival_and_band_same_night_stay_split(self):
        a = make_event("punto", "Jurassic Fest 10 en Vorterix", "Vorterix", "2026-11-07")
        b = make_event("municipal", "LOS PEREZ GARCIA - VORTERIX", "Vorterix", "2026-11-07")
        assert cluster_events([a, b]) == []

    def test_known_title_false_negative_from_report_is_fixed(self):
        a = make_event("municipal", "Sebastián Molina presenta Vivo Arjona", "Teatro Tronador", "2026-11-07")
        b = make_event("punto", "VIVO ARJONA EN MAR DEL PLATA", "Teatro Tronador", "2026-11-07")
        assert len(cluster_events([a, b])) == 1


class TestOla5Buckets:
    """Venue+date buckets that still held two clusters, decided one by one."""

    def test_cross_source_single_token_title_joins(self):
        # Chauvin 04/12: elevenflow lists the full bill, Qué Hacemos only the
        # artist ("Joystick", whose own description names Sideral and the
        # "Diarios de Humo" show). Same venue, same date, same act.
        listed = make_event(
            "elevenflow",
            "JOYSTIK presenta Diarios de Humo junto a (Sideral)",
            "Chauvin Centro de creación",
            "2026-12-04",
        )
        artist_only = make_event("quehacemos", "Joystick", "Chauvin Centro de creación", "2026-12-04")
        clusters = cluster_events([listed, artist_only])
        assert len(clusters) == 1
        assert len(clusters[0]["events"]) == 2
        assert clusters[0]["pairs"][0]["kind"] == "title_core"

    def test_solo_show_joins_the_project_that_credits_the_artist(self):
        # Polideportivo 23/01: "David Lebón" and "Seru Girán por Lebón y
        # Aznar" are one show (S4, L3): the project title names Lebón as the
        # performer. A project that credits another musician stays apart.
        solo = make_event("quehacemos", "David Lebón", "Polideportivo Islas Malvinas", "2027-01-23")
        project = make_event(
            "tuentrada",
            "Seru Girán por Lebón y Aznar",
            "Polideportivo Mar Del Plata",
            "2027-01-23",
            ticket_url="https://www.tuentrada.com/seru-giran-mdq-27",
        )
        clusters = cluster_events([solo, project])
        assert len(clusters) == 1
        assert len(clusters[0]["events"]) == 2
        assert clusters[0]["pairs"][0]["kind"] == "title_credit"

    def test_two_functions_of_one_day_at_club_tri_stay_apart(self):
        # Club TRI 20/11: An Espil and Argentina Electrónica are two shows,
        # not one event announced twice.
        espil = make_event(
            "clubtri",
            "AN ESPIL EN CLUB TRI",
            "Club TRI",
            "2026-11-20",
            ticket_url="https://articket.com.ar/AN-ESPIL-EN-CLUB-TRI",
        )
        electronica = make_event(
            "articket",
            "ARGENTINA ELECTRONICA - CLUB TRI",
            "Club TRI",
            "2026-11-20",
            ticket_url="https://articket.com.ar/ARGENTINA-ELECTRONICA-CLUB-TRI",
        )
        assert cluster_events([espil, electronica]) == []

    def test_municipal_and_colon_rows_of_one_event_join(self):
        # The five municipal/Colón pairs are the same event published twice.
        municipal = make_event("municipal", "Orquesta Sinfónica Municipal", "Teatro Municipal Colón", "2026-11-21")
        colon = make_event("colon", "ORQUESTA SINFÓNICA MUNICIPAL", "Teatro Municipal Colón", "2026-11-21")
        clusters = cluster_events([municipal, colon])
        assert len(clusters) == 1
        assert len(clusters[0]["events"]) == 2

    def test_two_candlelight_programmes_of_one_day_stay_apart(self):
        # Colón 11/12: Fever runs different setlists the same night.
        swift = make_event(
            "punto", "Candlelight: Tributo a Taylor Swift", "Teatro Colón", "2026-12-11",
            event_id="p1",
        )
        navidad = make_event(
            "elevenflow", "Candlelight: Clásicos de Navidad", "Teatro Municipal Colón", "2026-12-11",
            event_id="p2",
        )
        assert cluster_events([swift, navidad]) == []

    def test_la_caseta_is_the_la_carpa_tent(self):
        # Both spellings sit on Ruta 11 in Paraje Alfar, and the seller sells
        # each party on two pages: the long page titles the room "| Mar Del
        # Plata - La Carpa |" and carries the venue field "La Caseta", the
        # short page says "LA CARPA", and Qué Hacemos republishes the long one
        # as "… en La Caseta". No party is sold at La Caseta without a La
        # Carpa page the same night, so the registry holds one room and the
        # two pages of LUMEN (20/01) are one card. The earlier reading kept
        # them apart for the two address strings; the double pages are the
        # evidence that they name one destination.
        long_page = make_event(
            "passline",
            "LUMEN FESTIVAL | Mar Del Plata - La Carpa | Miercoles 20 De Enero (+18)",
            "La Caseta",
            "2027-01-20",
            event_id="lumen-festival-mar-del-plata-la-carpa-miercoles-20-de-enero",
            time="23:30",
            price_min=15000.0,
        )
        short_page = make_event(
            "passline",
            "MIE 20.01 - LUMEN (+18)",
            "LA CARPA",
            "2027-01-20",
            event_id="mie-2001-lumen",
            time="23:30",
            price_min=8000.0,
        )
        cluster = only_cluster([long_page, short_page])
        assert len(cluster["events"]) == 2

    def test_normandina_aliases_join_the_sunset_night(self):
        # punto 30/01 says "La Normandina Destino Arena"; Qué Hacemos says
        # "Stadium Complejo La Normandina". Same artist, same night, same
        # Peralta Ramos 5050 complex.
        punto = make_event(
            "punto", "Bart Skils – Sunset en Playa Grande", "La Normandina Destino Arena", "2027-01-30"
        )
        quehacemos = make_event(
            "quehacemos",
            "BART SKILS + VICTORIA ENGEL | SUNSET NIGHT",
            "Stadium Complejo La Normandina",
            "2027-01-30",
        )
        clusters = cluster_events([punto, quehacemos])
        assert len(clusters) == 1
        assert len(clusters[0]["events"]) == 2

    def test_arena_rows_keep_two_different_shows_of_one_day_apart(self):
        # Arena 05/12: a 90s party and a Vinmusic sparkling session are two
        # functions, not one event announced twice.
        nineties = make_event(
            "punto", "Fiesta de los 90 con VIlma Palma en Arena Mardel Plata", "Arena Mardel Plata", "2026-12-05"
        )
        vinmusic = make_event("punto", "Vinmusic MDQ - Sparkling Session", "Arena Mardel Plata", "2026-12-05", event_id="p2")
        assert cluster_events([nineties, vinmusic]) == []


class TestSlugDateCompatibility:
    """A shared ticket page joins one night, never two.

    The wave-3 slug join is deliberately cross-venue (one source often fills
    the venue field with the event name), so the slug alone has to carry the
    evidence. Sellers reuse one ticket page for every function of a show: the
    Club TRI page serves the 22/11 and the 19/12 Cumbia Grande nights, which
    are two events, and dedupe merged them across dates until this rule.
    """

    def test_shared_slug_on_two_different_nights_stays_split(self):
        # Real pair from the refreshed snapshot: Articket lists CUMBIA GRANDE
        # on 19/12 and elevenflow on 22/11 under the same ticket page.
        articket = make_event(
            "articket",
            "CUMBIA GRANDE EN EL TRI",
            "Club TRI",
            "2026-12-19",
            occurrences=["2026-12-19"],
            ticket_url="https://articket.com.ar/CUMBIA-GRANDE-EN-EL-TRI/",
        )
        elevenflow = make_event(
            "elevenflow",
            "CUMBIA GRANDE EN EL TRI",
            "Club TRI",
            "2026-11-22",
            event_id="cumbia-grande-en-el-tri-20261122-7d9i",
            occurrences=["2026-11-22"],
            ticket_url="https://articket.com.ar/CUMBIA-GRANDE-EN-EL-TRI",
        )

        assert cluster_events([articket, elevenflow]) == []

    def test_shared_slug_on_the_same_night_joins(self):
        # The same two rows on the night both sources published.
        articket = make_event(
            "articket",
            "CUMBIA GRANDE EN EL TRI",
            "Club TRI",
            "2026-12-19",
            occurrences=["2026-12-19"],
            ticket_url="https://articket.com.ar/CUMBIA-GRANDE-EN-EL-TRI/",
        )
        elevenflow = make_event(
            "elevenflow",
            "CUMBIA GRANDE EN EL TRI",
            "Club TRI",
            "2026-12-19",
            event_id="cumbia-grande-en-el-tri-20261219-7d9i",
            occurrences=["2026-12-19"],
            ticket_url="https://articket.com.ar/CUMBIA-GRANDE-EN-EL-TRI",
        )

        clusters = cluster_events([articket, elevenflow])

        assert len(clusters) == 1
        assert len(clusters[0]["events"]) == 2
        assert clusters[0]["pairs"][0]["kind"] == "ticket_slug"
        assert clusters[0]["dates"] == ["2026-12-19"]

    def test_shared_slug_still_joins_across_venues_on_one_night(self):
        # The wave-3 case the slug join exists for: Ticketek 22/01 has Punto
        # naming the hall (Bendu Arena) and elevenflow putting the event name
        # in the venue field. One ticket page, one event, two venue spellings.
        punto = make_event(
            "punto",
            "El Plan de la Mariposa",
            "Bendu Arena",
            "2027-01-22",
            event_id="20461",
            occurrences=["2027-01-22"],
            ticket_url="https://www.ticketek.com.ar/el-plan-de-la-mariposa",
        )
        elevenflow = make_event(
            "elevenflow",
            "El Plan De La Mariposa",
            "El Plan de la Mariposa",
            "2027-01-22",
            event_id="avif-20270122-1nyw",
            occurrences=["2027-01-22"],
            ticket_url="https://www.ticketek.com.ar/el-plan-de-la-mariposa/bendu-arena",
        )

        clusters = cluster_events([punto, elevenflow])

        assert len(clusters) == 1
        assert {event["source"] for event in clusters[0]["events"]} == {"punto", "elevenflow"}
        assert clusters[0]["pairs"][0]["kind"] == "ticket_slug"

    def test_unknown_session_dates_keep_the_slug_join(self):
        # Punto's row for Tan Bionica has no recurrence info: its start date
        # is the 21/11 and Articket lists the 22/11 function on the same page.
        # An unknown date set on either side leaves the slug as the evidence.
        articket = make_event(
            "articket",
            "TAN BIONICA EN MAR DEL PLATA 22-11",
            "Polideportivo Islas Malvinas",
            "2026-11-22",
            occurrences=["2026-11-22"],
            ticket_url="https://articket.com.ar/TAN-BIONICA-EN-MAR-DEL-PLATA-22-11/",
        )
        punto = make_event(
            "punto",
            "Tan Bionica llega a Mar del Plata",
            "Estadio Polideportivo Islas Malvinas",
            "2026-11-21",
            event_id="19994",
            occurrences=[],
            ticket_url="https://articket.com.ar/TAN-BIONICA-EN-MAR-DEL-PLATA-22-11/",
        )

        clusters = cluster_events([articket, punto])

        assert len(clusters) == 1
        assert clusters[0]["pairs"][0]["kind"] == "ticket_slug"


    def test_a_bridging_page_gives_the_same_result_in_any_order(self):
        # A={19/12}, B={20/12} and C={19/12, 20/12} share one ticket page but
        # sit in different venues with different titles, so only the slug pass
        # can join them. Anchoring each row on a single earlier candidate made
        # the clustering depend on input order: with C last, B never met C.
        first = make_event(
            "articket",
            "TRES NOCHES",
            "Club Uno",
            "2026-12-19",
            event_id="tres-noches-a",
            occurrences=["2026-12-19"],
            ticket_url="https://articket.com.ar/TRES-NOCHES/",
        )
        second = make_event(
            "punto",
            "TRES NOCHES BIS",
            "Club Dos",
            "2026-12-20",
            event_id="tres-noches-b",
            occurrences=["2026-12-20"],
            ticket_url="https://articket.com.ar/TRES-NOCHES",
        )
        both = make_event(
            "cualpinta",
            "TRES NOCHES FINAL",
            "Club Tres",
            "2026-12-19",
            event_id="tres-noches-c",
            occurrences=["2026-12-19", "2026-12-20"],
            ticket_url="https://articket.com.ar/TRES-NOCHES/",
        )

        shapes = set()
        for order in (
            [first, second, both],
            [both, first, second],
            [first, both, second],
            [second, first, both],
        ):
            clusters = cluster_events(list(order))
            shapes.add(tuple(sorted(len(cluster["events"]) for cluster in clusters)))

        assert len(shapes) == 1, shapes


class TestSlugPairEvidence:
    """The slug join records every anchor it unions, in a stable form.

    One ticket page can list every night of a show, so a single row bridges
    several rows at once. Naming only the last compatible anchor made the
    cluster's evidence look narrower than the merge and let the recorded pair
    depend on the order the rows arrived in.
    """

    @staticmethod
    def _evidence(clusters):
        """Cluster membership plus pair records, in an order-free shape."""
        assert len(clusters) == 1, clusters
        cluster = clusters[0]
        members = sorted(event["source_event_id"] for event in cluster["events"])
        pairs = sorted(
            (tuple(sorted((pair["a"], pair["b"]))), pair["kind"], pair["slug"])
            for pair in cluster["pairs"]
        )
        return members, pairs

    def test_three_way_slug_bridge_records_every_anchor(self):
        # One Articket page sells the 19/12 and the 20/12 functions; the three
        # rows sit in different venues with different titles, so only the slug
        # pass can join them. The 20/12 row is compatible with both earlier
        # rows, so the cluster owes one pair per anchor, not just the last.
        opening = make_event(
            "punto",
            "FESTIVAL TRES NOCHES",
            "Sala Uno",
            "2026-12-19",
            event_id="tres-noches-a",
            occurrences=["2026-12-19"],
            ticket_url="https://articket.com.ar/FESTIVAL-TRES-NOCHES/",
        )
        middle = make_event(
            "articket",
            "FESTIVAL TRES NOCHES - SEGUNDA",
            "Sala Dos",
            "2026-12-19",
            event_id="tres-noches-b",
            occurrences=["2026-12-19", "2026-12-20"],
            ticket_url="https://articket.com.ar/FESTIVAL-TRES-NOCHES",
        )
        closing = make_event(
            "cualpinta",
            "FESTIVAL TRES NOCHES - CIERRE",
            "Sala Tres",
            "2026-12-20",
            event_id="tres-noches-c",
            occurrences=["2026-12-19", "2026-12-20"],
            ticket_url="https://articket.com.ar/FESTIVAL-TRES-NOCHES/",
        )

        members, pairs = self._evidence(cluster_events([opening, middle, closing]))

        assert members == ["tres-noches-a", "tres-noches-b", "tres-noches-c"]
        slug = "articket.com.ar:festival-tres-noches"
        expected = {
            (("articket:tres-noches-b", "punto:tres-noches-a"), "ticket_slug", slug),
            (("articket:tres-noches-b", "cualpinta:tres-noches-c"), "ticket_slug", slug),
            (("cualpinta:tres-noches-c", "punto:tres-noches-a"), "ticket_slug", slug),
        }
        assert len(pairs) == 3
        assert set(pairs) == expected

    def test_pair_evidence_does_not_depend_on_input_order(self):
        # Same three rows, same single cluster: only the arrival order of the
        # bridging row changes. The pair set must not follow it.
        first_night = make_event(
            "punto",
            "FIESTA TRES - PRIMERA",
            "Sala Uno",
            "2026-12-19",
            event_id="fiesta-tres-a",
            occurrences=["2026-12-19"],
            ticket_url="https://articket.com.ar/FIESTA-TRES/",
        )
        second_night = make_event(
            "cualpinta",
            "FIESTA TRES - SEGUNDA",
            "Sala Dos",
            "2026-12-20",
            event_id="fiesta-tres-b",
            occurrences=["2026-12-20"],
            ticket_url="https://articket.com.ar/FIESTA-TRES",
        )
        bridge = make_event(
            "articket",
            "FIESTA TRES - ABONO",
            "Sala Tres",
            "2026-12-19",
            event_id="fiesta-tres-c",
            occurrences=["2026-12-19", "2026-12-20"],
            ticket_url="https://articket.com.ar/FIESTA-TRES/",
        )

        bridge_first = self._evidence(cluster_events([bridge, first_night, second_night]))
        bridge_last = self._evidence(cluster_events([first_night, second_night, bridge]))

        assert bridge_first == bridge_last
        members, pairs = bridge_first
        assert members == ["fiesta-tres-a", "fiesta-tres-b", "fiesta-tres-c"]
        slug = "articket.com.ar:fiesta-tres"
        expected = {
            (("articket:fiesta-tres-c", "punto:fiesta-tres-a"), "ticket_slug", slug),
            (("articket:fiesta-tres-c", "cualpinta:fiesta-tres-b"), "ticket_slug", slug),
        }
        assert len(pairs) == 2
        assert set(pairs) == expected


class TestDateNoise:
    """Source date prefixes are noise; they must not leak into the title match."""

    def test_weekday_before_a_dot_date_is_date_noise(self):
        # Qué Hacemos prints "JUE 24.12 - <title>": the dot date is not in the
        # prefix pattern, so the weekday used to survive as a title token.
        assert strip_title_noise("JUE 24.12 - XMAS Sinergia x big family") == (
            "XMAS Sinergia x big family"
        )

    def test_stamped_date_with_a_space_before_the_dot_is_date_noise(self):
        # Qué Hacemos prints the Umano date stamp as "08 .01.2027".
        assert strip_title_noise("Mariano Mellino 08 .01.2027") == "Mariano Mellino"


class TestDateOnlyTitle:
    """A title that is only a date carries no name evidence (S5).

    AllMusicParties publishes each Umano function under its date alone ("08
    enero 2027"), so no title rule can pair it and it used to publish its own
    card beside the real event at the same venue and date.
    """

    def test_date_only_record_joins_the_real_event(self):
        dated = make_event("quehacemos", "08 enero 2027", "UMANO", "2027-01-08")
        real = make_event(
            "venti",
            "UMN ELECTRONIK | Audioholics - Mariano Mellino",
            "UMANO",
            "2027-01-08",
            ticket_url="https://venti.live/evento/umn-electronik-vie-8-de-enero",
        )
        clusters = cluster_events([dated, real])
        assert len(clusters) == 1
        assert {event["source"] for event in clusters[0]["events"]} == {
            "quehacemos",
            "venti",
        }

    def test_the_join_is_the_same_with_the_rows_swapped(self):
        dated = make_event("quehacemos", "15 enero 2027", "UMANO", "2027-01-15")
        real = make_event(
            "venti",
            "UMN ELECTRONIK | Vie 15 de Enero",
            "UMANO",
            "2027-01-15",
            ticket_url="https://venti.live/evento/umn-electronik-vie-15-de-enero",
        )
        assert len(cluster_events([real, dated])) == 1

    def test_two_named_titles_at_one_venue_and_date_stay_split(self):
        first = make_event("quehacemos", "Franky Rizardo", "Mute", "2027-01-03")
        second = make_event("dogma", "TWO OF A KIND", "Mute", "2027-01-03")
        assert cluster_events([first, second]) == []

    def test_a_title_without_name_tokens_but_with_words_is_not_a_date(self):
        # Every token of this title is the venue's own wording. It names no
        # artist, but it is not the date alone: only a date-only title may
        # join without name evidence.
        undated = make_event("quehacemos", "EL @ Mute Mar Del Plata", "Mute Club de Mar", "2027-01-03")
        real = make_event("municipal", "Franky Rizardo", "Mute Club de Mar", "2027-01-03")
        assert cluster_events([undated, real]) == []

    @staticmethod
    def trio(named, dated, other):
        """A named event, a date-only row from its source, and one from another."""
        return [
            make_event(named, "UMN ELECTRONIK | Audiophonik", "UMANO", "2027-01-22", event_id="named"),
            make_event(dated, "22 enero 2027", "UMANO", "2027-01-22", event_id="dated-own"),
            make_event(other, "22 enero 2027", "UMANO", "2027-01-22", event_id="dated-other"),
        ]

    def test_nameless_rows_never_join_each_other(self):
        # R1-001/R3-001: the named root takes exactly one of the two unnamed
        # rows, the one first by `source:event_id`, whatever the input order.
        rows = self.trio("quehacemos", "quehacemos", "cualpinta")
        for order in permutations(range(3)):
            clusters = cluster_events([rows[i] for i in order])
            assert cluster_refs(clusters) == [["cualpinta:dated-other", "quehacemos:named"]]
            # The other unnamed row stays alone: no cluster holds it.
            assert sum(len(cluster["events"]) for cluster in clusters) == 2

    def test_a_root_takes_at_most_one_nameless_row_from_any_source(self):
        # The root already holds the unnamed cualpinta row, so the unnamed
        # dogma row at the same venue and date is refused even though the root
        # carries no dogma title yet.
        rows = self.trio("quehacemos", "cualpinta", "dogma")
        for order in ((0, 1, 2), (2, 1, 0)):
            clusters = cluster_events([rows[i] for i in order])
            assert cluster_refs(clusters) == [["cualpinta:dated-own", "quehacemos:named"]]
            assert sum(len(cluster["events"]) for cluster in clusters) == 2

    def test_a_date_only_row_does_not_join_a_root_holding_its_source(self):
        # The first date-only row adds an unnamed quehacemos member to the
        # root, so a second one from that source cannot join it as well.
        rows = self.trio("cualpinta", "quehacemos", "quehacemos")
        got = [cluster_refs(cluster_events([rows[i] for i in order])) for order in ((1, 2, 0), (2, 1, 0))]
        assert got == [[["cualpinta:named", "quehacemos:dated-other"]]] * 2

    def test_a_named_title_from_the_same_source_does_not_hide_the_nameless_row(self):
        # R1-001/R3-001: the root names the date row's own source, and the
        # merge lets that named title overwrite the empty one it just took, so
        # the titles map no longer shows the nameless row. A second date-only
        # row from that source must still be refused.
        rows = [
            make_event("quehacemos", "UMN ELECTRONIK | Audiophonik", "UMANO", "2027-01-22", event_id="named"),
            make_event("venti", "UMN ELECTRONIK | Audiophonik", "UMANO", "2027-01-22", event_id="real"),
            make_event("quehacemos", "22 enero 2027", "UMANO", "2027-01-22", event_id="dated-a"),
            make_event("quehacemos", "22 enero 2027", "UMANO", "2027-01-22", event_id="dated-b"),
        ]
        expected = [["quehacemos:dated-a", "quehacemos:named", "venti:real"]]
        assert cluster_refs(cluster_events(rows)) == expected
        assert cluster_refs(cluster_events(list(reversed(rows)))) == expected
        assert sum(len(cluster["events"]) for cluster in cluster_events(rows)) == 3

    def test_the_four_umano_date_rows_still_join_their_venti_events(self):
        # PRESERVE: S5's real catalogue case (L6) keeps all four joins.
        rows = []
        for day in ("08", "15", "22", "29"):
            rows.append(make_event("quehacemos", f"{day} enero 2027", "UMANO", f"2027-01-{day}"))
            rows.append(make_event("venti", f"UMN ELECTRONIK | {day} de enero", "UMANO", f"2027-01-{day}"))
        clusters = cluster_events(rows)
        assert [(len(c["events"]), c["pairs"][0]["kind"]) for c in clusters] == [(2, "title_absent")] * 4


class TestDeudaAgendaBuckets:
    """The eight duplicate buckets of S1, each closed with its verdict.

    A joined bucket carries the minimal evidence its rows support. A rejected
    bucket keeps the guard that splits it and pins the two different events
    that guard exists for, so a later cheap widening fails here.
    """

    def test_municipal_festival_joins_the_concatenated_articket_title(self):
        # abbey-road 05/12: the municipal agenda prints the festival name on
        # its own; Articket glues that name into one word and appends the bill.
        municipal = make_event(
            "municipal",
            "Retropartuza Fest",
            "Abbey Road - Concert Bar",
            "2026-12-05",
            time="21:00",
        )
        articket = make_event(
            "articket",
            "RETROPARTUZAFEST - CHARLY MORENO Y LOS CHIKILINES - CELE MARTINEZ Y DJ PASTOCCHI",
            "Abbey Road",
            "2026-12-05",
            ticket_url="https://articket.com.ar/RETROPARTUZAFEST-CHARLY-MORENO-CELE-MARTINEZ-PASTOCCHI/",
            time="21:00",
        )

        clusters = cluster_events([municipal, articket])

        assert len(clusters) == 1
        assert len(clusters[0]["events"]) == 2
        assert clusters[0]["pairs"][0]["kind"] == "title_core"

    def test_second_show_of_the_same_night_stays_out_of_the_party(self):
        # brew-house 27/11 has two shows: the 20:00 party Rastone and
        # SUPERMERK2 at 23:30. The glued-name and wrapper rules must not pull
        # the late show into the party.
        party = make_event(
            "cualpinta",
            "¡FIESTA EN MAR DEL RASTONE! 💚💛❤️ 🎸 50% RASTA, 50% STONE",
            "Ciudad Cultural Brewhouse Puerto",
            "2026-11-27",
            time="20:00",
        )
        second_show = make_event(
            "cultutickets",
            "VIER 27 DE NOV SUPERMERK2",
            "Ciudad Cultural Brew House",
            "2026-11-27",
            time="23:30",
        )

        assert cluster_events([party, second_show]) == []

    def test_party_wrapper_title_joins_noche_rastone(self):
        # brew-house 27/11: CultuTickets sells the 20:00 party as "NOCHE
        # RASTONE"; Cual Pinta brands the same party with a wrapper and bill.
        cultutickets = make_event(
            "cultutickets",
            "NOCHE RASTONE",
            "Ciudad Cultural Brew House",
            "2026-11-27",
            ticket_url="https://cultutickets.com/NOCHE-RASTONE-/",
            time="20:00",
        )
        cualpinta = make_event(
            "cualpinta",
            "¡FIESTA EN MAR DEL RASTONE! 💚💛❤️ 🎸 50% RASTA, 50% STONE",
            "Ciudad Cultural Brewhouse Puerto",
            "2026-11-27",
            time="20:00",
        )

        clusters = cluster_events([cultutickets, cualpinta])

        assert len(clusters) == 1
        assert clusters[0]["pairs"][0]["kind"] == "title_core"

    def test_wrapper_word_alone_does_not_name_the_event(self):
        # Two different 90s nights at one venue and date share only the
        # wrapper and a three-character tag: a genre slot is not a name, so
        # the wrapper rule needs a real name on both sides.
        fiesta = make_event("municipal", "Fiesta 90s", "Club Uno", "2026-12-12")
        noche = make_event("punto", "Noche 90s", "Club Uno", "2026-12-12", event_id="p2")

        assert cluster_events([fiesta, noche]) == []

    def test_genre_or_short_name_does_not_name_the_event(self):
        # S_R2-001 / S_R3-001: a genre word names a kind of night, not which
        # one, so it cannot be the surviving name in either order.
        pairs = [
            ("Fiesta Rock", "Rock Pop"), ("Fiesta Rock", "Rock de Cámara"),
            ("Fiesta Rock", "Rock"), ("Fiesta Electrónica", "Electrónica Buenos Aires"),
        ]
        for wrapper_title, plain_title in pairs:
            wrapper = make_event("municipal", wrapper_title, "Club Uno", "2026-12-12")
            other = make_event("punto", plain_title, "Club Uno", "2026-12-12", event_id="p2")
            assert cluster_events([wrapper, other]) == []
            assert cluster_events([other, wrapper]) == []

    def test_specific_wrapper_name_survives_the_bill_in_both_orders(self):
        # The bill after the party's own name is a list, not a second name.
        pairs = [
            ("NOCHE RASTONE", "¡FIESTA EN MAR DEL RASTONE! 💚💛❤️ 🎸 50% RASTA, 50% STONE"),
            ("Fiesta La Nosti", "La Nosti - 5 aniversario-sábado 21/11"),
        ]
        for wrapper_title, plain_title in pairs:
            wrapper = make_event("cultutickets", wrapper_title, "Ciudad Cultural Brew House", "2026-11-27")
            other = make_event("cualpinta", plain_title, "Ciudad Cultural Brew House", "2026-11-27", event_id="p2")
            for first, second in ((wrapper, other), (other, wrapper)):
                clusters = cluster_events([first, second])
                assert len(clusters) == 1
                assert clusters[0]["pairs"][0]["score"] == 100.0

    def test_wrapper_score_is_identical_when_the_rows_swap(self):
        # S_R2-001: the old rule picked a side by token count, so the score
        # depended on the order. Both directions now run on the token sets.
        fiesta = make_event("municipal", "Fiesta Rock", "Club Uno", "2026-12-12")
        camara = make_event("punto", "Rock de Cámara", "Club Uno", "2026-12-12", event_id="p2")
        bresh = make_event("cualpinta", "¡FIESTA EN MAR DEL RASTONE!", "Club Uno", "2026-12-12")
        noche = make_event("cultutickets", "NOCHE RASTONE", "Club Uno", "2026-12-12", event_id="c2")

        def score(first, second):
            clusters = cluster_events([first, second])
            return clusters[0]["pairs"][0]["score"] if clusters else None

        assert score(fiesta, camara) == score(camara, fiesta) is None
        assert score(noche, bresh) == score(bresh, noche) == 100.0

    def test_municipal_fiesta_la_nosti_joins_the_anniversary_title(self):
        # stadium-la-normandina 21/11: the municipal agenda prints the party's
        # wrapper title, Venti prints the party plus its anniversary bill.
        municipal = make_event(
            "municipal",
            "Fiesta La Nosti",
            "Stadium (La Normandina)",
            "2026-11-21",
            venue_raw="Stadium (La Normandina), Paseo Victoria Ocampo 5050",
        )
        venti = make_event(
            "venti",
            "La Nosti - 5 aniversario-sábado 21/11",
            "Stadium Complejo La Normandina",
            "2026-11-21",
            venue_raw=(
                "Stadium Complejo La Normandina, Victoria Ocampo Complejo "
                "La Normandina Loc. 4 Playa Grande, EAQ, Mar del Plata"
            ),
            ticket_url="https://venti.live/evento/la-nosti-5-aniversario-s-bado-21-11",
        )

        clusters = cluster_events([municipal, venti])

        assert len(clusters) == 1
        assert len(clusters[0]["events"]) == 2

    def test_shared_artist_prefix_alone_does_not_join_two_descriptions(self):
        # teatro-auditorium 05/12: the pair looked like one concert, but the
        # only evidence is the three-token opening; the tails disagree. A
        # prefix that names no series is still not evidence of one event (R3),
        # so the bucket stays unmerged until another signal proves it.
        auditorium = make_event(
            "auditorium",
            "Valentín Garvie Quinteto llega al Teatro Auditorium con una propuesta de jazz contemporáneo",
            "Teatro Auditorium",
            "2026-12-05",
            venue_raw="Sala Gregorio Nachman",
            time="21:00",
        )
        quehacemos = make_event(
            "quehacemos",
            "VALENTIN GARVIE QUINTETO FEAT HERNAN HECHT",
            "Auditorium",
            "2026-12-05",
            venue_raw=(
                "Auditorium, Boulevard Maritimo Patricio Peralta Ramos 2280, "
                "Mar del Plata, Buenos Aires, Argentina"
            ),
            ticket_url=(
                "https://www.plateanet.com/obra/35972?obra="
                "VALENTIN-GARVIE-QUINTETO-FEAT-HERNAN-HECHT"
            ),
        )

        assert series_prefix_conflict(auditorium, quehacemos) is True
        assert cluster_events([auditorium, quehacemos]) == []

    def test_markerless_series_prefix_does_not_join_distinct_entries(self):
        # A series need not announce itself with a marker word: a piano cycle
        # publishes every concert under "Concierto de Piano Barroco" and the
        # entries differ. The guard cannot enumerate every such prefix, so a
        # shared three-token opening with dissimilar tails blocks the pair.
        first = make_event(
            "municipal",
            "Concierto de Piano Barroco: Ana Ruiz",
            "Teatro Auditorium",
            "2026-11-14",
            event_id="49411",
        )
        second = make_event(
            "cualpinta",
            "CONCIERTO DE PIANO BARROCO - LUIS PAZ",
            "Teatro Auditorium",
            "2026-11-14",
        )

        assert series_prefix_conflict(first, second) is True
        assert cluster_events([first, second]) == []

    def test_date_stamp_with_a_space_joins_the_lineup_title(self):
        # umano 08/01: Qué Hacemos stamps the date as "08 .01.2027", with a
        # space before the dot. The stamped copy is the act Venti lists.
        venti = make_event(
            "venti",
            "UMN ELECTRONIK | Audioholics - Mariano Mellino | Vie 8 de Enero",
            "UMANO",
            "2027-01-08",
            venue_raw="UMANO, Av. de los Trabajadores 6230, Mar del Plata",
            ticket_url="https://venti.live/evento/umn-electronik-vie-8-de-enero",
            time="23:00",
        )
        stamped = make_event(
            "quehacemos",
            "Mariano Mellino 08 .01.2027",
            "UMN",
            "2027-01-08",
            venue_raw=(
                "UMN, Av. de los Trabajadores 4044, B7600 Mar del Plata, "
                "Provincia de Buenos Aires"
            ),
        )

        clusters = cluster_events([venti, stamped])

        assert len(clusters) == 1
        assert clusters[0]["pairs"][0]["kind"] == "title_fuzzy"
        assert clusters[0]["pairs"][0]["score"] == 100.0

    def test_xmas_sinergia_rows_join_once_the_weekday_prefix_is_noise(self):
        # la-carpa 24/12: Qué Hacemos published the same Xmas edition twice;
        # the date prefix "JUE 24.12" kept the older row from matching.
        stamped = make_event(
            "quehacemos",
            "JUE 24.12 - XMAS Sinergia x big family",
            "LA CARPA",
            "2026-12-24",
            ticket_url="https://www.passline.com/eventos/jue-2412-xmas-sinergia-x-big-family",
        )
        plain = make_event(
            "quehacemos",
            "XMAS EDITION - SINERGIA x BIG FAMILY",
            "La Carpa Mar del Plata",
            "2026-12-24",
            event_id="quehacemos-xmas-edition",
            ticket_url="https://getdogma.app/web/event/hgGIEFGD86tU",
        )

        clusters = cluster_events([stamped, plain])

        assert len(clusters) == 1
        assert clusters[0]["pairs"][0]["kind"] == "title_core"

    def test_same_source_fuzzy_duplicate_stays_split_by_design(self):
        # el-argentino-bar 20/11: Cual Pinta lists one 22:00 show twice under
        # different titles. The same-source gate accepts only an exact or a
        # core-contained title; a fuzzy join there would also merge two
        # different screenings of one festival day, so this pair stays apart.
        first = make_event(
            "cualpinta",
            "COMIDA CHINA Todo Calamaro",
            "El Argentino Bar",
            "2026-11-20",
            event_id="comida-china-todo-calamaro",
            time="22:00",
        )
        second = make_event(
            "cualpinta",
            "Comida China - Canciones de Calamaro",
            "El Argentino Bar",
            "2026-11-20",
            event_id="comida-china-canciones-de-calamaro",
            time="22:00",
        )

        assert cluster_events([first, second]) == []

    def test_two_vinmusic_editions_keep_their_own_rows(self):
        # sheraton 05/12: Venti sells two editions of the same hotel evening
        # under two ticket pages (sparkling-ii and aniversario-ii) and Punto
        # listed both. Punto's two titles are not one event: each edition
        # keeps its own cluster and the Cheers rows join each other.
        municipal = make_event(
            "municipal",
            "Vinmusic MDQ Cheers 2026",
            "Sheraton Mar del Plata",
            "2026-12-05",
            event_id="47265",
            time="18:00",
        )
        venti = make_event(
            "venti",
            "VINMUSIC MDQ -  SPARKLING SESSION",
            "Sheraton Mar del Plata Hotel",
            "2026-12-05",
            event_id="10639",
            venue_raw="Sheraton Mar del Plata Hotel, Leandro N. Alem 4221, Mar del Plata",
            occurrences=["2026-12-05"],
            ticket_url="https://venti.live/evento/vinmusic-mdq-sparkling-ii",
            time="18:00",
        )
        punto_sparkling = make_event(
            "punto",
            "Vinmusic MDQ - Sparkling Session",
            "Arena Mardel Plata",
            "2026-12-05",
            event_id="20628",
            date_end="2026-12-06",
            occurrences=[],
            ticket_url="https://venti.live/evento/vinmusic-mdq-sparkling-ii",
            time="18:00",
        )
        punto_cheers = make_event(
            "punto",
            "Vinmusic MDQ - Cheers 2026",
            "Sheraton Mar del Plata Hotel",
            "2026-12-05",
            event_id="20331",
            date_end="2026-12-06",
            occurrences=[],
            ticket_url="https://venti.live/evento/vinmusic-mdq-aniversario-ii",
            time="18:00",
        )
        cualpinta = make_event(
            "cualpinta",
            "Sparkling Cheers con Franco Schmidt y Fede López",
            "Sheraton Mar del Plata",
            "2026-12-05",
            event_id="sparkling-cheers-con-franco-schmidt-y-fede-lopez",
            venue_raw=(
                "Sheraton Mar del Plata, Leandro N. Alem 4221, B7600 Mar del "
                "Plata, Provincia de Buenos Aires"
            ),
            occurrences=["2026-12-05"],
            ticket_url="https://venti.live/evento/vinmusic-mdq-aniversario-ii",
            time="18:00",
        )
        quehacemos = make_event(
            "quehacemos",
            "VINMUSIC MDQ - CHEERS 2026",
            "Sheraton Mar del Plata Hotel",
            "2026-12-05",
            event_id="53815",
            venue_raw="Sheraton Mar del Plata Hotel, Leandro N. Alem 4221, Mar del Plata",
            occurrences=["2026-12-05"],
            ticket_url="https://venti.com.ar/evento/vinmusic-mdq-aniversario-ii",
        )

        clusters = cluster_events(
            [municipal, venti, punto_sparkling, punto_cheers, cualpinta, quehacemos]
        )

        members = sorted(
            sorted(f"{event['source']}:{event['source_event_id']}" for event in cluster["events"])
            for cluster in clusters
        )
        assert members == [
            [
                "cualpinta:sparkling-cheers-con-franco-schmidt-y-fede-lopez",
                "municipal:47265",
                "punto:20331",
                "quehacemos:53815",
            ],
            ["punto:20628", "venti:10639"],
        ]


class TestCorreccionesAgenda:
    """The duplicate pairs the published site showed twice (S4).

    Each real pair carries the fields the snapshot publishes and the minimal
    evidence that joins it; each new rule also pins a different show at the
    same venue and date that must stay apart, so a later widening fails here.
    """

    # --- Fiesta Plop Bom (Image #6). The municipal agenda prints the party's
    # own name; Articket appends the edition. The wrapper rule knew the name
    # but its five-character floor read the four-letter "Plop" of a two-token
    # name as a genre tag.
    def test_fiesta_plop_bom_joins_the_bailar_o_morir_listing(self):
        municipal = make_event(
            "municipal",
            "Fiesta Plop Bom",
            "Club TRI",
            "2026-12-19",
            event_id="48626",
            venue_raw="Club TRI, 20 de Septiembre 2650",
            time="23:59",
            price_min=7000.0,
            price_text="$7000; en venta en www.articket.com.ar",
            seller="Articket",
        )
        articket = make_event(
            "articket",
            "FIESTA PLOP BOM - BAILAR O MORIR",
            "Club TRI",
            "2026-12-19",
            event_id="FIESTA-PLOP-BOM-BAILAR-O-MORIR",
            time="23:59",
            price_min=10000.0,
            ticket_url="https://articket.com.ar/FIESTA-PLOP-BOM-BAILAR-O-MORIR/",
        )

        clusters = cluster_events([municipal, articket])

        assert cluster_refs(clusters) == [
            ["articket:FIESTA-PLOP-BOM-BAILAR-O-MORIR", "municipal:48626"]
        ]
        assert clusters[0]["pairs"][0]["kind"] == "title_core"

    def test_the_other_club_tri_show_of_the_night_stays_out(self):
        # Club TRI 19/12 also hosts Orquesta Cumbia Grande: same room, same
        # night, different party.
        plop = make_event("municipal", "Fiesta Plop Bom", "Club TRI", "2026-12-19", event_id="48626")
        cumbia = make_event(
            "articket",
            "CUMBIA GRANDE EN EL TRI",
            "Club TRI",
            "2026-12-19",
            event_id="CUMBIA-GRANDE-EN-EL-TRI",
            ticket_url="https://articket.com.ar/CUMBIA-GRANDE-EN-EL-TRI/",
        )

        assert cluster_events([plop, cumbia]) == []

    # --- Wasabi (Image #4). Passline sells the recurring party as "WASABI La
    # Fiesta mas Picante"; Flashpass sells each date as "WASABI FEST". Same
    # brand plus a format word on both sides, same venue, same night.
    WASABI_SERIES = (
        (
            "2026-12-26",
            "SAB 26.12 - WASABI La Fiesta mas Picante! (+18)",
            "sab-2612-wasabi-la-fiesta-mas-picante",
            "26.12 WASABI FEST en MAR DEL PLATA",
            "12111",
            "https://events.flashpass.com.ar/eventos/2612-wasabi-fest-en-mar-del-plata-9498",
        ),
        (
            "2027-01-02",
            "SAB 2.1 - WASABI La Fiesta mas Picante! (+18)",
            "sab-21-wasabi-la-fiesta-mas-picante",
            "02.01 WASABI FEST en MAR DEL PLATA",
            "12117",
            "https://events.flashpass.com.ar/eventos/0201-wasabi-fest-en-mar-del-plata-966",
        ),
        (
            "2027-01-05",
            "MAR 5.1 - WASABI La Fiesta mas Picante! (+18)",
            "mar-51-wasabi-la-fiesta-mas-picante",
            "05.01 WASABI FEST en MAR DEL PLATA",
            "12118",
            "https://events.flashpass.com.ar/eventos/0501-wasabi-fest-en-mar-del-plata-3706",
        ),
        (
            "2027-01-12",
            "Mar 12.1 - WASABI la fiesta mas picante! (+18)",
            "mar-121-wasabi-la-fiesta-mas-picante",
            "12.01 WASABI FEST en MAR DEL PLATA",
            "12260",
            "https://events.flashpass.com.ar/eventos/1201-wasabi-fest-en-mar-del-plata-4454",
        ),
        (
            "2027-01-15",
            "VIE 15.1 - WASABI la fiesta mas picante! (+18)",
            "vie-151-wasabi-la-fiesta-mas-picante",
            "15.01 WASABI FEST en MAR DEL PLATA",
            "12263",
            "https://events.flashpass.com.ar/eventos/1501-wasabi-fest-en-mar-del-plata-6832",
        ),
    )

    def test_wasabi_fest_joins_the_picante_party_on_every_date(self):
        for date, passline_title, passline_id, flashpass_title, flashpass_id, url in (
            self.WASABI_SERIES
        ):
            passline = make_event(
                "passline",
                passline_title,
                "LA CARPA",
                date,
                event_id=passline_id,
                venue_raw="LA CARPA, Ruta 11 Km 10,5",
                time="23:30",
                price_min=8000.0,
                ticket_url=f"https://www.passline.com/eventos/{passline_id}",
            )
            flashpass = make_event(
                "flashpass",
                flashpass_title,
                "La Carpa Mar del Plata",
                date,
                event_id=flashpass_id,
                time="23:55",
                price_min=15000.0,
                ticket_url=url,
            )

            clusters = cluster_events([passline, flashpass])

            assert cluster_refs(clusters) == [
                [f"flashpass:{flashpass_id}", f"passline:{passline_id}"]
            ], date
            assert clusters[0]["pairs"][0]["kind"] == "title_series", date

    def test_wasabi_after_beach_is_not_the_party(self):
        # The After Beach nights are a different Wasabi event (Casino Central,
        # 19:00). Even at the party's own venue and date its title keeps a
        # real event word, so the series rule must not read it as bare.
        after_beach = make_event(
            "flashpass",
            "07.01 WASABI AFTER BEACH en MAR DEL PLATA",
            "Casino Central",
            "2027-01-07",
            event_id="12121",
            time="19:00",
            price_min=10000.0,
        )
        party = make_event(
            "passline",
            "JUE 7.1 - WASABI La Fiesta mas Picante! (+18)",
            "LA CARPA",
            "2027-01-07",
            event_id="jue-71-wasabi",
            time="23:30",
        )
        same_venue = make_event(
            "flashpass",
            "07.01 WASABI AFTER BEACH en MAR DEL PLATA",
            "La Carpa Mar del Plata",
            "2027-01-07",
            event_id="12121",
            time="19:00",
        )

        assert cluster_events([after_beach, party]) == []
        assert cluster_events([same_venue, party]) == []

    def test_a_format_word_alone_does_not_cross_to_another_venue(self):
        # One brand, one night, two different rooms: the shared brand plus
        # "FEST" does not move the row to the casino. The cross-venue series
        # join needs the bare title to name the other row's venue ("Sunset en
        # Gardens"). The two Alfar spellings are one room and joined above in
        # `test_la_caseta_is_the_la_carpa_tent`.
        carpa = make_event(
            "passline",
            "SAB 2.1 - WASABI La Fiesta mas Picante! (+18)",
            "LA CARPA",
            "2027-01-07",
            event_id="sab-21-wasabi-la-fiesta-mas-picante",
        )
        casino = make_event(
            "flashpass",
            "07.01 WASABI AFTER BEACH en MAR DEL PLATA",
            "Casinos de la Provincia",
            "2027-01-07",
            event_id="12121",
        )

        assert cluster_events([carpa, casino]) == []

    # --- Sunset en Gardens (Image #7). The Flashpass row names the brand and
    # the theme, the other row shortens the venue to "Gardens". Both rows are
    # published on the live site; the committed snapshot predates the second.
    def test_sunset_electronica_joins_sunset_en_gardens(self):
        flashpass = make_event(
            "flashpass",
            "SUNSET ELECTRÓNICA by Casa Calamar Gardens",
            "Casa Calamar Gardens",
            "2026-12-18",
            event_id="12322",
            time="18:00",
            price_min=15000.0,
            ticket_url=(
                "https://events.flashpass.com.ar/eventos/"
                "sunset-electronica-by-casa-calamar-gardens-5312"
            ),
        )
        gardens = make_event(
            "quehacemos",
            "Sunset en Gardens",
            "Casa Calamar en Casa Pampa",
            "2026-12-18",
            event_id="sunset-en-gardens",
            time="18:00",
        )

        clusters = cluster_events([flashpass, gardens])

        assert len(clusters) == 1
        assert len(clusters[0]["events"]) == 2
        assert clusters[0]["pairs"][0]["kind"] == "title_series"

    def test_a_bare_title_that_names_its_own_venue_does_not_cross(self):
        # "Sunset en Gardens" names the room of its own row: that word is its
        # own venue, not the other row's, so the brand plus it is no evidence
        # for a same-brand session at another venue on the same night.
        gardens = make_event(
            "quehacemos",
            "Sunset en Gardens",
            "Casa Calamar en Casa Pampa",
            "2026-12-18",
            event_id="sunset-en-gardens",
            time="18:00",
        )
        other_venue = make_event(
            "flashpass",
            "SUNSET ELECTRÓNICA by Casa Calamar",
            "La Caseta",
            "2026-12-18",
            event_id="12322",
            time="18:00",
        )

        assert cluster_events([gardens, other_venue]) == []

    def test_another_casa_calamar_session_stays_apart(self):
        # Same venue and date, different brand: the Sunset series is not the
        # Wine Session.
        sunset = make_event(
            "flashpass",
            "SUNSET ELECTRÓNICA by Casa Calamar Gardens",
            "Casa Calamar Gardens",
            "2026-12-18",
            event_id="12322",
        )
        wine = make_event(
            "flashpass",
            "THE WINE SESSION by Casa Calamar Gardens",
            "Casa Calamar Gardens",
            "2026-12-18",
            event_id="wine-session",
        )

        assert cluster_events([sunset, wine]) == []

    # --- Nick Warren (Image #3). The municipal agenda names the show with the
    # artist first, Qué Hacemos with the series first; Qué Hacemos also
    # publishes the second artist of the same bill alone.
    def _sunset_night_rows(self):
        municipal = make_event(
            "municipal",
            "Nick Warren - Sunset Night",
            "Complejo La Normandina",
            "2027-01-02",
            event_id="49795",
            venue_raw="Complejo La Normandina, Paseo Victoria Ocampo",
            time="18:00",
            price_min=40000.0,
            price_text="Desde $40000 en www.feverup.com",
            seller="Fever",
        )
        series = make_event(
            "quehacemos",
            "Sunset Night - Nick Warren",
            "Playa Grande",
            "2027-01-02",
            event_id="72070",
            ticket_url="https://getdogma.app/web/event/HzaWnuRsdyzB",
            seller="Dogma",
        )
        artist = make_event(
            "quehacemos",
            "Nicolas Rada",
            "Stadium Complejo La Normandina",
            "2027-01-02",
            event_id="69517",
            venue_raw=(
                "Stadium Complejo La Normandina, Victoria Ocampo Complejo "
                "La Normandina Loc. 4 Playa Grande"
            ),
            raw_url=(
                "https://www.bandsintown.com/e/109009703-nicolas-rada-at-"
                "stadium-complejo-la-normandina"
            ),
        )
        return municipal, series, artist

    def test_billing_order_does_not_split_the_sunset_night(self):
        municipal, series, _artist = self._sunset_night_rows()

        clusters = cluster_events([municipal, series])

        assert cluster_refs(clusters) == [
            ["municipal:49795", "quehacemos:72070"]
        ]
        assert clusters[0]["pairs"][0]["kind"] == "title_permuted"

    def test_the_bare_artist_row_joins_the_only_show_of_its_night(self):
        municipal, series, artist = self._sunset_night_rows()

        clusters = cluster_events([municipal, series, artist])

        assert cluster_refs(clusters) == [
            ["municipal:49795", "quehacemos:69517", "quehacemos:72070"]
        ]
        kinds = {pair["kind"] for pair in clusters[0]["pairs"]}
        assert {"title_permuted", "title_artist_only"} <= kinds

    def test_the_sunset_night_cluster_is_the_same_in_any_order(self):
        rows = list(self._sunset_night_rows())

        for order in permutations(range(3)):
            clusters = cluster_events([rows[index] for index in order])
            assert cluster_refs(clusters) == [
                ["municipal:49795", "quehacemos:69517", "quehacemos:72070"]
            ], order

    def test_a_longer_billing_is_not_the_same_title(self):
        # The permutation rule needs the whole, exact set of words: a title
        # that adds an act is left to another signal instead of being guessed.
        municipal, _series, _artist = self._sunset_night_rows()
        longer = make_event(
            "quehacemos",
            "Sunset Night - Nick Warren & Nicolas Rada",
            "Playa Grande",
            "2027-01-02",
            event_id="72070",
        )

        assert cluster_events([municipal, longer]) == []

    def test_two_named_events_leave_the_artist_row_unanswered(self):
        _municipal, _series, artist = self._sunset_night_rows()
        first = make_event(
            "municipal",
            "Nick Warren - Sunset Night",
            "Stadium Complejo La Normandina",
            "2027-01-02",
            event_id="49795",
        )
        second = make_event(
            "clubtri",
            "TWO OF A KIND",
            "Complejo La Normandina",
            "2027-01-02",
            event_id="two-of-a-kind",
        )

        assert cluster_events([artist, first, second]) == []

    def test_two_functions_of_one_night_do_not_borrow_the_artist_row(self):
        # brew-house 26/12: REY GARUFA plays 20:00 and LA KUPPE 23:59. Being
        # the only other row at the venue is not evidence when the start
        # times contradict one event.
        rey = make_event(
            "cultutickets",
            "REY GARUFA",
            "Ciudad Cultural Brew House",
            "2026-12-26",
            event_id="REY-GARUFA-",
            time="20:00",
            price_min=25000.0,
            ticket_url="https://cultutickets.com/REY-GARUFA-/",
        )
        kuppe = make_event(
            "municipal",
            "La Kuppe",
            "Brew House",
            "2026-12-26",
            event_id="45777",
            time="23:59",
        )

        assert cluster_events([rey, kuppe]) == []

    def test_another_plateanet_show_of_the_night_does_not_borrow_the_artist_row(self):
        # Auditorium 20/12: two Qué Hacemos rows sell two different Plateanet
        # pages (33381 ENSAMBLE PIZZICATO, 32489 CANCIONES DEL ALMA). The
        # artist-only pass used to read the second as part of the first show.
        auditorium = make_event(
            "auditorium",
            "El Ensamble Pizzicato presenta su concierto de fin de año en la Sala Payró",
            "Teatro Auditorium",
            "2026-12-20",
            event_id="auditorium-pizzicato",
            time="20:00",
        )
        pizzicato = make_event(
            "quehacemos",
            "ENSAMBLE PIZZICATO",
            "Auditorium",
            "2026-12-20",
            event_id="83441",
            ticket_url="https://www.plateanet.com/obra/33381?obra=ENSAMBLE-PIZZICATO",
            raw_url="https://www.bandsintown.com/e/109093-ensamble-pizzicato",
        )
        canciones = make_event(
            "quehacemos",
            "CANCIONES DEL ALMA",
            "Auditorium",
            "2026-12-20",
            event_id="85012",
            ticket_url="https://www.plateanet.com/obra/32489?obra=CANCIONES-DEL-ALMA",
            raw_url="https://www.bandsintown.com/e/109094-canciones-del-alma",
        )

        clusters = cluster_events([auditorium, pizzicato, canciones])

        assert not any(
            any(event["title"] == "CANCIONES DEL ALMA" for event in cluster["events"])
            for cluster in clusters
        )
        # The ENSAMBLE PIZZICATO rows still form their own cluster.
        assert cluster_refs(clusters) == [["auditorium:auditorium-pizzicato", "quehacemos:83441"]]

    def test_two_artist_only_rows_of_one_agenda_are_two_shows(self):
        # Same shape without ticket links: the agenda already named another
        # act at that venue and date, so it is not the same show.
        auditorium = make_event(
            "auditorium",
            "El Ensamble Pizzicato presenta su concierto de fin de año en la Sala Payró",
            "Teatro Auditorium",
            "2026-12-20",
            event_id="auditorium-pizzicato",
            time="20:00",
        )
        pizzicato = make_event(
            "quehacemos",
            "ENSAMBLE PIZZICATO",
            "Auditorium",
            "2026-12-20",
            event_id="83441",
            raw_url="https://www.bandsintown.com/e/109093-ensamble-pizzicato",
        )
        canciones = make_event(
            "quehacemos",
            "CANCIONES DEL ALMA",
            "Auditorium",
            "2026-12-20",
            event_id="85012",
            raw_url="https://www.bandsintown.com/e/109094-canciones-del-alma",
        )

        clusters = cluster_events([auditorium, pizzicato, canciones])

        assert cluster_refs(clusters) == [["auditorium:auditorium-pizzicato", "quehacemos:83441"]]

    def test_a_two_word_show_title_from_a_seller_page_stays_apart(self):
        # Qué Hacemos also republishes seller pages: "CANCIONES DEL ALMA" is a
        # Plateanet obra, not an artist, so two words alone do not make the
        # row the artist of the only show of its night.
        concert = make_event(
            "auditorium",
            "El Ensamble Pizzicato presenta su concierto de fin de año en la Sala Payró",
            "Teatro Auditorium",
            "2026-12-20",
            event_id="auditorium-pizzicato",
            time="20:00",
        )
        obra = make_event(
            "quehacemos",
            "CANCIONES DEL ALMA",
            "Auditorium",
            "2026-12-20",
            event_id="85012",
            raw_url="https://www.plateanet.com/obra/32489?obra=CANCIONES-DEL-ALMA",
        )

        assert cluster_events([concert, obra]) == []

    def test_two_artist_rows_join_when_the_show_title_names_both(self):
        # CCAVE 11/12: the venue's own title lists Isla Mujeres and Mora y los
        # Metegoles, so the two Qué Hacemos artist rows are one bill, not two
        # shows.
        ccave = make_event(
            "ccave",
            "Isla Mujeres, Mora y los Metegoles",
            "CCAVE",
            "2026-12-11",
            event_id="ccave-181974",
            time="20:00",
            ticket_url="https://ccave.fanz.com.ar/event/181974-isla-mujeres",
        )
        isla = make_event(
            "quehacemos",
            "Isla Mujeres",
            "Ccave",
            "2026-12-11",
            event_id="q-isla",
            raw_url="https://www.bandsintown.com/e/109001-isla-mujeres",
        )
        mora = make_event(
            "quehacemos",
            "Mora y los Metegoles",
            "Ccave",
            "2026-12-11",
            event_id="q-mora",
            raw_url="https://www.bandsintown.com/e/109002-mora-y-los-metegoles",
        )

        clusters = cluster_events([ccave, isla, mora])

        assert cluster_refs(clusters) == [
            ["ccave:ccave-181974", "quehacemos:q-isla", "quehacemos:q-mora"]
        ]

    # --- David Lebón (L3). The project title credits the artist; the solo
    # listing is that show, not a second night.
    def test_the_project_that_credits_the_artist_joins_the_solo_listing(self):
        solo = make_event(
            "quehacemos",
            "David Lebón",
            "Polideportivo",
            "2027-01-23",
            event_id="78267",
            venue_raw="Polideportivo, 899-999",
            raw_url=(
                "https://www.bandsintown.com/e/109143906-david-lebon-at-"
                "polideportivo"
            ),
        )
        project = make_event(
            "tuentrada",
            "Seru Girán por Lebón y Aznar",
            "Polideportivo Mar Del Plata",
            "2027-01-23",
            event_id="seru-giran-mdq-27",
            time="21:30",
            ticket_url="https://www.tuentrada.com/seru-giran-mdq-27",
        )
        other_show = make_event(
            "municipal",
            "Fito Páez",
            "Estadio Polideportivo Islas Malvinas",
            "2027-01-23",
            event_id="49494",
            time="21:30",
        )

        clusters = cluster_events([solo, project, other_show])

        assert cluster_refs(clusters) == [
            ["quehacemos:78267", "tuentrada:seru-giran-mdq-27"]
        ]
        assert clusters[0]["pairs"][0]["kind"] == "title_credit"

    def test_a_project_that_credits_another_musician_stays_apart(self):
        solo = make_event(
            "quehacemos", "David Lebón", "Polideportivo", "2027-01-23", event_id="78267"
        )
        project = make_event(
            "tuentrada",
            "Seru Girán por Aznar y Charly",
            "Polideportivo Mar Del Plata",
            "2027-01-23",
            event_id="seru-aznar",
            ticket_url="https://www.tuentrada.com/seru-aznar",
        )
        other_show = make_event(
            "municipal",
            "Fito Páez",
            "Estadio Polideportivo Islas Malvinas",
            "2027-01-23",
            event_id="49494",
        )

        assert cluster_events([solo, project, other_show]) == []

    # --- Mind Against (Image #5). Dogma's ticket_url is the Flashpass page
    # with the seller segment appended after the event slug.
    def test_dogma_flashpass_link_with_a_seller_segment_joins_its_page(self):
        dogma = make_event(
            "dogma",
            "MIND AGAINST",
            "Chapadmalal",
            "2026-12-30",
            event_id="wsAsjDUS55AY",
            venue_raw="Chapadmalal, Chapadmalal",
            time="18:00",
            seller="Flashpass",
            ticket_url=(
                "https://events.flashpass.com.ar/eventos/"
                "mind-against-en-el-calamar-loco-casa-pampa-playa-7486/"
                "federico-ciappina-5895"
            ),
        )
        flashpass = make_event(
            "flashpass",
            "MIND AGAINST en EL CALAMAR LOCO - CASA PAMPA PLAYA",
            "El Calamar Loco - Casa Pampa Playa",
            "2026-12-30",
            event_id="12054",
            time="18:00",
            price_min=38000.0,
            ticket_url=(
                "https://events.flashpass.com.ar/eventos/"
                "mind-against-en-el-calamar-loco-casa-pampa-playa-7486"
            ),
        )

        clusters = cluster_events([dogma, flashpass])

        assert len(clusters) == 1
        assert len(clusters[0]["events"]) == 2
        # Flashpass ends its page with the seller's own event id, so the page
        # identity is that id, not the readable slug.
        assert clusters[0]["pairs"][0]["kind"] == "canonical_seller_id"

    def test_two_different_flashpass_pages_stay_apart(self):
        mind = make_event(
            "dogma",
            "MIND AGAINST",
            "Chapadmalal",
            "2026-12-30",
            event_id="wsAsjDUS55AY",
            ticket_url=(
                "https://events.flashpass.com.ar/eventos/"
                "mind-against-en-el-calamar-loco-casa-pampa-playa-7486/"
                "federico-ciappina-5895"
            ),
        )
        other = make_event(
            "flashpass",
            "OTRA FIESTA EN EL CALAMAR LOCO",
            "El Calamar Loco - Casa Pampa Playa",
            "2026-12-30",
            event_id="other-9999",
            ticket_url=(
                "https://events.flashpass.com.ar/eventos/otra-fiesta-9999"
            ),
        )

        assert cluster_events([mind, other]) == []


class TestUndatedEvents:
    """An event without date_start never joins a cluster nor breaks clustering."""

    def pair(self):
        return [
            make_event("articket", "Los Bonys", "Club TRI", "2026-12-04", event_id="a1"),
            make_event("municipal", "Los Bonys", "Club TRI", "2026-12-04", event_id="m1"),
        ]

    def test_undated_event_before_a_duplicate_pair_does_not_break_clustering(self):
        undated = make_event("passline", "Show sin fecha", "Club TRI", None, event_id="p1")
        clusters = cluster_events([undated, *self.pair()])
        assert [sorted(e["source_event_id"] for e in c["events"]) for c in clusters] == [["a1", "m1"]]

    def test_clusters_without_undated_events_are_unchanged(self):
        # PRESERVE: the all-dated input clusters exactly as before.
        clusters = cluster_events(self.pair())
        assert [sorted(e["source_event_id"] for e in c["events"]) for c in clusters] == [["a1", "m1"]]


class TestEventRecordEdge:
    """S2-A: a page that names one event record is that event.

    Dogma publishes the ficha (`/web/event/<id>`) and Qué Hacemos links that
    page as its own `ticket_url`, so the two rows name one event even when the
    venue string differs and no title rule can see the pair.
    """

    def agenda_row(self, **overrides):
        fields = dict(
            title="CAMELPHAT",
            venue="Mute, Ruta Provincial 11",
            date_start="2027-01-09",
            event_id="74223",
            occurrences=["2027-01-09"],
            venue_raw="Mute, Ruta Provincial 11",
            ticket_url="https://getdogma.app/web/event/jhKVM8zbwhnK",
        )
        fields.update(overrides)
        return make_event("quehacemos", **fields)

    def dogma_row(self, **overrides):
        fields = dict(
            title="CAMELPHAT VOLKODER, SON OF SON",
            venue="Ruta Provincial 11",
            date_start="2027-01-09",
            event_id="jhKVM8zbwhnK",
            occurrences=["2027-01-09"],
            venue_raw="Ruta Provincial 11, Mar del Plata",
            time="23:00",
            ticket_url="https://wearebombo.app.link/YS7BN01TD7b",
            raw_url="https://getdogma.app/web/event/jhKVM8zbwhnK",
        )
        fields.update(overrides)
        return make_event("dogma", **fields)

    def test_the_ficha_and_the_row_that_links_it_join(self):
        # The Camelphat night: the agenda rows holds the Dogma page as its
        # ticket, the Dogma row publishes that page, and their venue strings
        # never meet as one room.
        cluster = only_cluster([self.agenda_row(), self.dogma_row()])
        assert any(pair["kind"] == "event_record" for pair in cluster["pairs"])

    def test_one_record_on_two_nights_is_two_functions(self):
        # Sellers reuse one ficha for every function: the record identity still
        # needs one night (S3).
        assert cluster_events(
            [self.agenda_row(), self.dogma_row(occurrences=["2027-01-16"], date_start="2027-01-16")]
        ) == []

    def test_a_venti_page_is_its_event_not_the_organiser(self):
        # The same identity on the ticket side: Dogma links Venti's event with
        # the organiser appended (`/evento/<event>/umano`), and the event is
        # the segment after `/evento/`, so both rows name one Venti event.
        venti_row = make_event(
            "venti",
            "UMANO X NOMADE | summer opening | sábado 26/12",
            "Horizonte Club de Playa",
            "2026-12-26",
            event_id="12462",
            occurrences=["2026-12-26"],
            time="23:00",
            ticket_url=(
                "https://venti.live/evento/"
                "umano-x-nomade-summer-opening-s-bado-26-12"
            ),
        )
        dogma_row = make_event(
            "dogma",
            "Nómade",
            "Balneario Horizonte Del Sol",
            "2026-12-26",
            event_id="WbITULctflup",
            occurrences=["2026-12-26"],
            time="23:00",
            venue_raw="Balneario Horizonte Del Sol, Mar del Plata",
            raw_url="https://getdogma.app/web/event/WbITULctflup",
            ticket_url=(
                "https://venti.live/evento/"
                "umano-x-nomade-summer-opening-s-bado-26-12/umano"
            ),
        )
        cluster = only_cluster([venti_row, dogma_row])
        assert any(pair["kind"] == "ticket_slug" for pair in cluster["pairs"])


class TestOperatingNight:
    """S2-A: a function that starts after midnight belongs to the night before.

    The calendar date the seller writes is not the night the visitor plans:
    "Jue 31 · 20:00" and "Vie 1 · 01:00" are one card, not two. The shift is
    one rule applied by the date gates, with the counter-examples of S3
    (two functions of one night, two consecutive real nights) staying apart.
    """

    def test_night_date_shifts_the_early_morning_to_the_previous_day(self):
        assert night_date(date(2027, 1, 1), "00:01") == date(2026, 12, 31)
        assert night_date(date(2027, 1, 1), "01:00") == date(2026, 12, 31)
        assert night_date(date(2027, 1, 1), "05:59") == date(2026, 12, 31)

    def test_night_date_keeps_the_evening_and_the_morning_boundary(self):
        assert night_date(date(2026, 12, 31), "23:59") == date(2026, 12, 31)
        # 06:00 is a morning function, not the tail of the night before.
        assert night_date(date(2027, 1, 1), "06:00") == date(2027, 1, 1)
        assert night_date(date(2027, 1, 1), "19:00") == date(2027, 1, 1)

    def test_night_date_reads_midnight_as_an_after_midnight_start(self):
        # The whole 00:00-05:59 window shifts. Cual Pinta's "31/12 00:00" new
        # year page is one such placeholder: `_nights_of` names both the night
        # before the date and the date's own, never a guess on its own.
        assert night_date(date(2026, 12, 31), "00:00") == date(2026, 12, 30)

    def test_night_date_leaves_an_unknown_time_on_its_own_date(self):
        assert night_date(date(2027, 1, 1), None) == date(2027, 1, 1)

    # --- S1: the reported card, real rows from data/events_normalized.json.
    def miss_monique(self):
        return [
            make_event(
                "cualpinta",
                "MISS MONIQUE at MUTE",
                "Mute Club",
                "2026-12-31",
                event_id="miss-monique-at-mute",
                occurrences=["2026-12-31"],
                time="20:00",
                ticket_url=(
                    "https://wearebombo.com/evento/6ac79220821e4edecab2305a"
                    "?_branch_match_id=1627036281384239638&utm_source=app"
                ),
            ),
            make_event(
                "municipal",
                "Miss Monique en Mute",
                "Mute",
                "2026-12-31",
                event_id="49813",
                occurrences=["2026-12-31"],
                time="23:59",
            ),
            make_event(
                "bombo",
                "AÑO NUEVO EN MUTE MISS MONIQUE",
                "Mute Club de Mar",
                "2027-01-01",
                event_id="6ac79220821e4edecab2305a",
                occurrences=["2027-01-01"],
                time="01:00",
                ticket_url=(
                    "https://wearebombo.com/evento/"
                    "ano-nuevo-en-mute-miss-monique-6ac79220821e4edecab2305a"
                ),
            ),
            make_event(
                "quehacemos",
                "Miss Monique despedirá el 2026 en MUTE, Mar del Plata.",
                "Mute, Club de Mar",
                "2026-12-31",
                event_id="72174",
                occurrences=["2026-12-31"],
                ticket_url="https://getdogma.app/web/event/dv07RWHgtDV8",
            ),
            make_event(
                "quehacemos",
                "Miss Monique",
                "Mute",
                "2027-01-01",
                event_id="66889",
                occurrences=["2027-01-01"],
            ),
        ]

    def test_miss_monique_night_across_midnight_is_one_card(self):
        clusters = cluster_events(self.miss_monique())
        assert len(clusters) == 1
        assert sorted(e["source_event_id"] for e in clusters[0]["events"]) == [
            "49813",
            "66889",
            "6ac79220821e4edecab2305a",
            "72174",
            "miss-monique-at-mute",
        ]

    # --- Year's Eve at La Normandina: a 00:00 placeholder and a real 00:45.
    def loco_dice(self):
        return [
            make_event(
                "cualpinta",
                "Loco Dice - Año Nuevo en Playa Grande",
                "La normandinda salon de eventos",
                "2026-12-31",
                event_id="loco-dice-ano-nuevo-en-playa-grande",
                occurrences=["2026-12-31"],
                time="00:00",
                ticket_url="https://feverup.com/m/746634?utm_medium=paid",
            ),
            make_event(
                "municipal",
                "Loco Dice - Año Nuevo",
                "Complejo La Normandina",
                "2027-01-01",
                event_id="44841",
                occurrences=["2027-01-01"],
                time="00:45",
            ),
            make_event(
                "quehacemos",
                "LOCO DICE · NYE 2027",
                "Stadium Complejo La Normandina",
                "2026-12-31",
                event_id="72252",
                occurrences=["2026-12-31"],
                ticket_url="https://getdogma.app/web/event/xKfMNQ4dp27J",
            ),
        ]

    def test_year_eve_placeholders_and_late_starts_are_one_card(self):
        clusters = cluster_events(self.loco_dice())
        assert len(clusters) == 1
        assert len(clusters[0]["events"]) == 3

    # --- Cachengue Fest: the seller lists the same party at 23:30 and 00:00.
    def cachengue(self):
        return [
            make_event(
                "passline",
                "Mie 06.01 - Cachengue Fest",
                "La Carpa",
                "2027-01-07",
                event_id="mie-0601-cachengue-fest",
                occurrences=["2027-01-07"],
                time="00:00",
                ticket_url="https://www.passline.com/eventos/mie-0601-cachengue-fest",
            ),
            make_event(
                "passline",
                "MIE 6-1 - CACHENGUE FEST (+18)",
                "LA CARPA",
                "2027-01-06",
                event_id="mie-61-cachengue-fest",
                occurrences=["2027-01-06"],
                time="23:30",
                ticket_url="https://www.passline.com/eventos/mie-61-cachengue-fest",
            ),
            make_event(
                "quehacemos",
                "MIE 6-1 - CACHENGUE FEST",
                "LA CARPA",
                "2027-01-06",
                event_id="78624",
                occurrences=["2027-01-06"],
                ticket_url="https://www.passline.com/eventos/mie-61-cachengue-fest",
            ),
            make_event(
                "quehacemos",
                "Mie 06.01 - Cachengue Fest",
                "La Carpa",
                "2027-01-07",
                event_id="77685",
                occurrences=["2027-01-07"],
                ticket_url="https://www.passline.com/eventos/mie-0601-cachengue-fest",
            ),
        ]

    def test_the_same_party_at_2330_and_midnight_is_one_card(self):
        clusters = cluster_events(self.cachengue())
        assert len(clusters) == 1
        assert len(clusters[0]["events"]) == 4

    # --- S3 counter-examples: the shift must not merge distinct functions.
    def test_two_functions_of_one_night_stay_apart(self):
        # Boom Boom Kid: 19:00 and 23:00 at Club TRI, two real functions.
        first = make_event(
            "clubtri",
            "BOOM BOOM KID - 1er FUNCIÓN ATP - 19hs",
            "Club TRI",
            "2027-01-09",
            event_id="758",
            occurrences=["2027-01-09"],
            time="19:00",
            ticket_url=(
                "https://www.passline.com/eventos/"
                "0901-boom-boom-kid-en-el-club-tri-mar-del-plata-1er-funcion-19hs-atp"
            ),
        )
        second = make_event(
            "clubtri",
            "BOOM BOOM KID - 2da FUNCIÓN / +18 - 23hs",
            "Club TRI",
            "2027-01-09",
            event_id="759",
            occurrences=["2027-01-09"],
            time="23:00",
            ticket_url=(
                "https://www.passline.com/eventos/"
                "0901-boom-boom-kid-en-el-club-tri-mar-del-plata-solo-mayores-18-anos-23hs"
            ),
        )
        assert cluster_events([first, second]) == []

    def test_a_sunset_series_on_consecutive_days_stays_apart(self):
        # SUNSET CACHENGUE publishes one 18:00 party per day, each with its own
        # ticket page.
        first = make_event(
            "flashpass",
            "SUNSET CACHENGUE",
            "El Calamar Loco - Casa Pampa Playa",
            "2027-01-01",
            event_id="12565",
            occurrences=["2027-01-01"],
            time="18:00",
            ticket_url="https://events.flashpass.com.ar/eventos/sunset-cachengue-1881",
        )
        second = make_event(
            "flashpass",
            "SUNSET CACHENGUE",
            "El Calamar Loco - Casa Pampa Playa",
            "2027-01-02",
            event_id="12566",
            occurrences=["2027-01-02"],
            time="18:00",
            ticket_url="https://events.flashpass.com.ar/eventos/sunset-cachengue-3932",
        )
        assert cluster_events([first, second]) == []

    def test_two_consecutive_real_nights_stay_apart(self):
        # 7 Auras: 21:30 on 25/12 and 21:30 on 26/12, two real nights.
        first = make_event(
            "venti",
            "7 Auras - Flavio Mendoza | 25-12 - Arena Mardel Plata",
            "Arena Mardel Plata",
            "2026-12-25",
            event_id="12143",
            occurrences=["2026-12-25"],
            time="21:30",
            ticket_url="https://venti.live/evento/s7-auras-25-12-arena-mardel-plata",
        )
        second = make_event(
            "elevenflow",
            "7 Auras",
            "Arena Mardel Plata",
            "2026-12-26",
            event_id="7-auras-20261226-jjzb",
            occurrences=["2026-12-26"],
            time="21:30",
            ticket_url="https://venti.live/evento/s7-auras-26-12-arena-mardel-plata",
        )
        assert cluster_events([first, second]) == []

    def test_a_morning_function_is_not_the_tail_of_the_night_before(self):
        # 06:00 is the boundary: a morning show is its own date.
        late = make_event(
            "municipal", "Fiesta de Cierre", "Mute", "2027-01-01",
            event_id="m1", occurrences=["2027-01-01"], time="23:00",
        )
        morning = make_event(
            "venti", "Fiesta de Cierre", "Mute Club de Mar", "2027-01-02",
            event_id="v1", occurrences=["2027-01-02"], time="06:00",
        )
        assert cluster_events([late, morning]) == []

    def test_0559_is_the_tail_of_the_night_before(self):
        late = make_event(
            "municipal", "Fiesta de Cierre", "Mute", "2027-01-01",
            event_id="m1", occurrences=["2027-01-01"], time="23:00",
        )
        early = make_event(
            "venti", "Fiesta de Cierre", "Mute Club de Mar", "2027-01-02",
            event_id="v1", occurrences=["2027-01-02"], time="05:59",
        )
        assert len(cluster_events([late, early])) == 1

    def test_two_midnight_placeholders_on_consecutive_nights_stay_apart(self):
        # R1-002: 00:00 is a placeholder for "that night", so a 00:00 row on D
        # and one on D+1 both name the date between them and would merge by
        # sharing it. Only a row with a real time (or no time) may read the
        # ambiguity; two placeholders match on their own date alone, same
        # source or not.
        def pair(second_source):
            return [
                make_event(
                    "municipal", "Cachengue Fest", "La Carpa", "2027-01-02",
                    event_id="m1", occurrences=["2027-01-02"], time="00:00",
                ),
                make_event(
                    second_source, "Cachengue Fest", "LA CARPA", "2027-01-03",
                    event_id="m2", occurrences=["2027-01-03"], time="00:00",
                ),
            ]

        assert cluster_events(pair("venti")) == []
        assert cluster_events(pair("municipal")) == []

    def test_a_midnight_placeholder_reads_the_night_of_a_timed_row(self):
        # The other half of that rule: the placeholder may mean the night of
        # its own date, which the evening row of that date names.
        placeholder = make_event(
            "municipal", "Cachengue Fest", "La Carpa", "2027-01-07",
            event_id="m1", occurrences=["2027-01-07"], time="00:00",
        )
        evening = make_event(
            "venti", "Cachengue Fest", "LA CARPA", "2027-01-07",
            event_id="v1", occurrences=["2027-01-07"], time="23:30",
        )
        assert len(cluster_events([placeholder, evening])) == 1

    def test_one_seller_keeps_its_own_calendar_exact(self):
        # R1-003: one source writes its own calendar consistently, so its rows
        # join on the exact night only. Its untimed row and its 01:00 row of
        # one date are two listings, and its 00:00 and 23:00 rows of one date
        # are two nights — the ambiguities belong to cross-source pairs.
        untimed = make_event(
            "quehacemos", "CAMELPHAT", "Mute", "2027-01-09",
            event_id="q1", occurrences=["2027-01-09"],
        )
        crossing = make_event(
            "quehacemos", "CAMELPHAT", "Mute", "2027-01-09",
            event_id="q2", occurrences=["2027-01-09"], time="01:00",
        )
        midnight = make_event(
            "quehacemos", "CAMELPHAT", "Mute", "2027-01-09",
            event_id="q3", occurrences=["2027-01-09"], time="00:00",
        )
        evening = make_event(
            "quehacemos", "CAMELPHAT", "Mute", "2027-01-09",
            event_id="q4", occurrences=["2027-01-09"], time="23:00",
        )
        assert cluster_events([untimed, crossing]) == []
        assert cluster_events([midnight, evening]) == []

    def test_one_seller_still_joins_the_exact_same_night(self):
        # PRESERVE: two rows of one source on one exact night still meet.
        first = make_event(
            "passline", "Cachengue Fest", "La Carpa", "2027-01-06",
            event_id="p1", occurrences=["2027-01-06"], time="23:30",
        )
        second = make_event(
            "passline", "Cachengue Fest", "La Carpa", "2027-01-07",
            event_id="p2", occurrences=["2027-01-07"], time="00:15",
        )
        assert len(cluster_events([first, second])) == 1

    def test_a_crossing_function_joins_only_its_own_night(self):
        # A 01:30 function on D+2 and a 23:00 function on D are two nights
        # apart: a crossing start buys no day of slack.
        near = make_event(
            "municipal", "Noche Electrónica", "Mute", "2026-12-31",
            event_id="m1", occurrences=["2026-12-31"], time="23:00",
        )
        next_night = make_event(
            "venti", "Noche Electrónica", "Mute Club de Mar", "2027-01-01",
            event_id="v1", occurrences=["2027-01-01"], time="01:30",
        )
        two_nights = make_event(
            "venti", "Noche Electrónica", "Mute Club de Mar", "2027-01-03",
            event_id="v2", occurrences=["2027-01-03"], time="01:30",
        )
        assert len(cluster_events([near, next_night])) == 1
        assert cluster_events([near, two_nights]) == []

    def test_the_same_early_hour_on_consecutive_nights_stays_apart(self):
        # R1-001: two parties on consecutive nights, both published after
        # midnight (00:30/00:30 and 01:00/01:00), are two nights.
        for hour in ("00:30", "01:00"):
            first = make_event(
                "municipal", "Noche Electrónica", "Mute", "2027-01-02",
                event_id="m1", occurrences=["2027-01-02"], time=hour,
            )
            second = make_event(
                "venti", "Noche Electrónica", "Mute Club de Mar", "2027-01-03",
                event_id="v1", occurrences=["2027-01-03"], time=hour,
            )
            assert cluster_events([first, second]) == []

    def test_two_nights_apart_never_join(self):
        # 23:00 on 01/01 and 01:30 on 03/01 are two nights apart: the 01:30
        # belongs to the night of the 2nd.
        first = make_event(
            "municipal", "Fiesta Electrónica", "Mute", "2027-01-01",
            event_id="m1", occurrences=["2027-01-01"], time="23:00",
        )
        second = make_event(
            "venti", "Fiesta Electrónica", "Mute Club de Mar", "2027-01-03",
            event_id="v1", occurrences=["2027-01-03"], time="01:30",
        )
        assert cluster_events([first, second]) == []

    def test_two_parties_that_share_only_a_wrapper_word_stay_apart(self):
        # R3-002: "Fiesta Rock" at 23:00 and "Fiesta Pop" at 01:00 next day
        # are two shows at one room, and so are two named parties whose only
        # shared word is the wrapper: "fiesta" names the kind of night.
        def pair(title_a, title_b):
            return [
                make_event(
                    "municipal", title_a, "Mute", "2027-01-02",
                    event_id="m1", occurrences=["2027-01-02"], time="23:00",
                ),
                make_event(
                    "venti", title_b, "Mute Club de Mar", "2027-01-03",
                    event_id="v1", occurrences=["2027-01-03"], time="01:00",
                ),
            ]

        assert cluster_events(pair("Fiesta Rock", "Fiesta Pop")) == []
        assert cluster_events(
            pair("Fiesta de Aniversario", "Fiesta de Egresados")
        ) == []

    def test_a_date_only_row_joins_the_crossing_night_of_its_date(self):
        # Miss Monique at Mute: Qué Hacemos publishes the artist alone on 01/01
        # with no time, and the seller page of the same date starts at 01:00 —
        # the night that began on 31/12.
        untimed = make_event(
            "quehacemos", "MISS MONIQUE at MUTE", "Mute Club", "2027-01-01",
            event_id="q1", occurrences=["2027-01-01"],
        )
        crossing = make_event(
            "bombo", "MISS MONIQUE at MUTE", "Mute Club de Mar", "2027-01-01",
            event_id="b1", occurrences=["2027-01-01"], time="01:00",
        )
        assert len(cluster_events([untimed, crossing])) == 1

    def test_two_consecutive_named_nights_without_a_time_do_not_merge(self):
        # The spread is one night, never two: a date-only row two nights away
        # from the other row is a different party.
        untimed = make_event(
            "quehacemos", "Noche Electrónica", "Mute", "2027-01-02",
            event_id="q1", occurrences=["2027-01-02"],
        )
        named = make_event(
            "venti", "Noche Electrónica", "Mute Club de Mar", "2026-12-31",
            event_id="v1", occurrences=["2026-12-31"], time="23:00",
        )
        assert cluster_events([untimed, named]) == []

    def test_a_venue_name_is_not_a_show_name(self):
        # S3: "MIÉRCOLES 6/1 JONES MDQ BAILA" vs "ROOSTER". Jones runs a
        # different party every night of the week under the same bare title, so
        # a title that only repeats the venue names no party and cannot pair
        # two rows on its own.
        thursday_page = make_event(
            "passline", "JUEVES 7/1 JONES | SAFAERA", "Jones", "2027-01-07",
            event_id="jueves-71-jones-safaera", occurrences=["2027-01-07"],
            time="23:55",
            ticket_url="https://www.passline.com/eventos/jueves-71-jones-safaera",
        )
        thursday_agenda = make_event(
            "quehacemos", "JUEVES 7/1 JONES | SAFAERA", "Mr. Jones", "2027-01-07",
            event_id="82154", occurrences=["2027-01-07"],
            ticket_url="https://www.passline.com/eventos/jueves-71-jones-safaera",
        )
        friday_page = make_event(
            "passline", "VIERNES 8/1 JONES", "Jones", "2027-01-08",
            event_id="viernes-81-jones", occurrences=["2027-01-08"], time="00:00",
            ticket_url="https://www.passline.com/eventos/viernes-81-jones",
        )
        friday_agenda = make_event(
            "quehacemos", "VIERNES 8/1 JONES", "Mr. Jones", "2027-01-08",
            event_id="84752", occurrences=["2027-01-08"],
            ticket_url="https://www.passline.com/eventos/viernes-81-jones",
        )
        clusters = cluster_events(
            [thursday_page, thursday_agenda, friday_page, friday_agenda]
        )
        assert cluster_refs(clusters) == [
            ["passline:jueves-71-jones-safaera", "quehacemos:82154"],
            ["passline:viernes-81-jones", "quehacemos:84752"],
        ]

    def test_slug_pages_of_one_show_join_across_midnight(self):
        # One seller page, 23:30 on D and 00:15 on D+1: the same night.
        first = make_event(
            "passline", "MIE 6-1 - CACHENGUE FEST (+18)", "LA CARPA", "2027-01-06",
            event_id="mie-61", occurrences=["2027-01-06"], time="23:30",
            ticket_url="https://www.passline.com/eventos/mie-61-cachengue-fest",
        )
        second = make_event(
            "passline", "MIE 6-1 - CACHENGUE FEST (+18)", "LA CARPA", "2027-01-07",
            event_id="mie-61b", occurrences=["2027-01-07"], time="00:15",
            ticket_url="https://www.passline.com/eventos/mie-61-cachengue-fest",
        )
        assert len(cluster_events([first, second])) == 1


class TestSellerEventIdentityEdge:
    """S2-A: one seller event id is one identity, whatever the slug says.

    Cual Pinta records the bare Bombo page (`/evento/<hex>`) and Bombo the
    titled one (`/evento/<readable-slug>-<hex>`); the trailing id is the
    event, so both rows are one show even when their titles do not read
    alike.
    """

    def test_bare_and_titled_pages_of_one_event_join(self):
        bare = make_event(
            "cualpinta",
            "Fiesta de Apertura",
            "Mute Club",
            "2026-12-31",
            event_id="fiesta-de-apertura",
            occurrences=["2026-12-31"],
            time="20:00",
            ticket_url="https://wearebombo.com/evento/6ac79220821e4edecab2305a",
        )
        titled = make_event(
            "bombo",
            "AÑO NUEVO EN MUTE MISS MONIQUE",
            "Mute Club de Mar",
            "2027-01-01",
            event_id="6ac79220821e4edecab2305a",
            occurrences=["2027-01-01"],
            time="01:00",
            ticket_url=(
                "https://wearebombo.com/evento/"
                "ano-nuevo-en-mute-miss-monique-6ac79220821e4edecab2305a"
            ),
        )
        clusters = cluster_events([bare, titled])
        assert len(clusters) == 1
        assert len(clusters[0]["events"]) == 2
        assert any(pair["kind"] == "canonical_seller_id" for pair in clusters[0]["pairs"])

    def test_two_ids_of_one_seller_stay_apart(self):
        first = make_event(
            "cualpinta",
            "AÑO NUEVO EN MUTE MISS MONIQUE",
            "Mute Club",
            "2027-01-01",
            event_id="cualpinta-1",
            occurrences=["2027-01-01"],
            time="01:00",
            ticket_url="https://wearebombo.com/evento/6ac79220821e4edecab2305a",
        )
        second = make_event(
            "bombo",
            "OTRA FIESTA EN MUTE",
            "Mute Club de Mar",
            "2027-01-01",
            event_id="bombo-2",
            occurrences=["2027-01-01"],
            time="01:00",
            ticket_url=(
                "https://wearebombo.com/evento/"
                "otra-fiesta-en-mute-111111111111111111111111"
            ),
        )
        assert cluster_events([first, second]) == []

    def test_functions_of_one_theatre_ficha_stay_apart(self):
        # S3: LA LLAMADA and ELLAS SON TANGO are different works sold on their
        # own Plateanet pages, each listing several dates.
        la_llamada_first = make_event(
            "quehacemos", "LA LLAMADA", "Mar Del Plata", "2027-01-02",
            event_id="74620", occurrences=["2027-01-02"],
            ticket_url="https://www.plateanet.com/obra/35860?obra=LA-LLAMADA",
        )
        la_llamada_second = make_event(
            "quehacemos", "LA LLAMADA", "Mar Del Plata", "2027-01-08",
            event_id="83462", occurrences=["2027-01-08"],
            ticket_url="https://www.plateanet.com/obra/35860?obra=LA-LLAMADA",
        )
        ellas_son_tango = make_event(
            "quehacemos", "ELLAS SON TANGO.", "Auditorium", "2027-01-06",
            event_id="79893", occurrences=["2027-01-06"],
            ticket_url="https://www.plateanet.com/obra/36029?obra=ELLAS-SON-TANGO_",
        )
        assert cluster_events(
            [la_llamada_first, la_llamada_second, ellas_son_tango]
        ) == []


class TestVenueSpellingClassB:
    """S2-B: the room is a string, so one room spelled twice never met.

    Every case is the published snapshot row (`data/events_normalized.json`)
    on both sides: the same show and night, a different venue string. The fix
    is one general rule — a registry alias for a spelling the corpus proves is
    the same room, or the cross-venue identity edge when a venue field names
    no room at all — never an exception for the pair.
    """

    def test_dm_experience_at_the_roxy_is_the_radio_city_complex(self):
        # ElevenFlow sells DM Experience (05/01 21:30, $39550) at "Teatro Roxy
        # – Centro de Arte, San Luis 1750"; the municipal agenda lists the same
        # row at "Centro de Arte Radio City - Roxy - Melany", San Luis 1752.
        # Ticketek's own page slug for the show names the venue
        # "radio-city-roxy-melany", so the Roxy is the complex's room.
        municipal_row = make_event(
            "municipal",
            "DM Experience",
            "Centro de Arte Radio City - Roxy - Melany",
            "2027-01-05",
            event_id="46428",
            occurrences=["2027-01-05"],
            venue_raw="Centro de Arte Radio City - Roxy - Melany, San Luis 1752",
            time="21:30",
            price_min=39550.0,
        )
        elevenflow_row = make_event(
            "elevenflow",
            "DM Experience",
            "Teatro Roxy – Centro de Arte",
            "2027-01-05",
            event_id="dm-experience-20270105-rybv",
            occurrences=["2027-01-05"],
            venue_raw="Teatro Roxy – Centro de Arte, San Luis 1750",
            time="21:30",
            price_min=39550.0,
            ticket_url="https://www.ticketek.com.ar/dm-experience/radio-city-roxy-melany",
        )
        cluster = only_cluster([municipal_row, elevenflow_row])
        assert sorted(e["source_event_id"] for e in cluster["events"]) == [
            "46428",
            "dm-experience-20270105-rybv",
        ]

    def test_el_plan_de_la_mariposa_names_the_artist_not_the_room(self):
        # "El Plan de la Mariposa" in the venue field is the band, not a room;
        # its address (Av. de los Trabajadores 150) is Bendu's. The band's name
        # also cancels its own significant tokens, so the identity has to be
        # read off the title, and one side names no room to contradict.
        bendu_row = make_event(
            "municipal",
            "El Plan de La Mariposa",
            "Bendu Arena",
            "2027-01-22",
            event_id="42507",
            occurrences=["2027-01-22"],
            venue_raw="Bendu Arena, Av. Juan B. Justo",
            time="21:00",
            price_min=80500.0,
        )
        artist_row = make_event(
            "elevenflow",
            "El Plan De La Mariposa",
            "El Plan de la Mariposa",
            "2027-01-22",
            event_id="avif-20270122-1nyw",
            occurrences=["2027-01-22"],
            venue_raw="El Plan de la Mariposa, Av. de los Trabajadores 150",
            time="21:00",
            ticket_url="https://www.ticketek.com.ar/el-plan-de-la-mariposa/bendu-arena",
        )
        cluster = only_cluster([bendu_row, artist_row])
        assert any(pair["kind"] == "title_identical" for pair in cluster["pairs"])

    def test_ratones_paranoicos_gap_architects_is_the_gap_venue(self):
        municipal_row = make_event(
            "municipal",
            "Ratones Paranoicos",
            "GAP",
            "2027-01-16",
            event_id="9612",
            occurrences=["2027-01-16"],
            venue_raw="GAP, Av. Constitución 5780",
            time="21:00",
            price_min=50000.0,
        )
        agenda_row = make_event(
            "quehacemos",
            "Ratones Paranoicos",
            "GAP arquitectos",
            "2027-01-16",
            event_id="83905",
            occurrences=["2027-01-16"],
            venue_raw="GAP arquitectos, Alvarado 3087",
        )
        assert len(only_cluster([municipal_row, agenda_row])["events"]) == 2

    def test_fiestom_festival_is_one_show_in_a_zone_and_in_a_room(self):
        # "Faro Norte" is the zone and the microdestilería is the room in it:
        # two addresses, two rooms as far as the registry can prove. The
        # identity edge joins the rows instead of an alias that would lie.
        zone_row = make_event(
            "municipal",
            "Fiestom Festival",
            "Faro Norte",
            "2026-12-20",
            event_id="50004",
            occurrences=["2026-12-20"],
            venue_raw="Faro Norte, Sánchez de Bustamante 3460",
            time="14:00",
            price_min=10000.0,
        )
        room_row = make_event(
            "elevenflow",
            "FIESTOM FESTIVAL",
            "Microdestileria Restinga Gin - Faro Norte, Mar del Plata",
            "2026-12-20",
            event_id="fiestom-festival-20261220-22xz",
            occurrences=["2026-12-20"],
            venue_raw=(
                "Microdestileria Restinga Gin - Faro Norte, Mar del Plata,"
                " Av. de los Trabajadores 5420"
            ),
            time="14:00",
            price_min=10000.0,
            ticket_url="https://venti.live/evento/fiestom-festival-domingo-20-12",
        )
        cluster = only_cluster([zone_row, room_row])
        assert any(pair["kind"] == "title_identical" for pair in cluster["pairs"])

    def test_nomade_beach_spells_the_samsara_beach_strip(self):
        municipal_row = make_event(
            "municipal",
            "Nómade Beach  - Very Special Guest",
            "Playas Alfar - Balneario 11 - Samsara Beach",
            "2027-01-16",
            event_id="50007",
            occurrences=["2027-01-16"],
            time="18:30",
            price_min=60000.0,
        )
        venti_row = make_event(
            "venti",
            "Nomade Beach x Samsara | 16.1 | Very special guest",
            "SAMSARA BEACH",
            "2027-01-16",
            event_id="12358",
            occurrences=["2027-01-16"],
            venue_raw="SAMSARA BEACH, Ruta Provincial 11 4866, Mar del Plata",
            time="18:30",
            ticket_url="https://venti.live/evento/nomade-beach-x-samsara-16-1-very-special-guest",
        )
        assert len(only_cluster([municipal_row, venti_row])["events"]) == 2

    def test_samsara_christmas_edition_spells_the_same_beach(self):
        municipal_row = make_event(
            "municipal",
            "Samsara Christmas Edition",
            "Playas Alfar - Balneario 11 - Samsara Beach",
            "2026-12-24",
            event_id="50008",
            occurrences=["2026-12-24"],
            time="23:59",
            price_min=20000.0,
        )
        venti_row = make_event(
            "venti",
            "SAMSARA | Christmas Edition | Jueves 24 dic",
            "SAMSARA BEACH",
            "2026-12-24",
            event_id="12170",
            occurrences=["2026-12-24"],
            venue_raw="SAMSARA BEACH, Ruta Provincial 11 4866, Mar del Plata",
            time="23:59",
            ticket_url="https://venti.live/evento/samsara-christmas-edition-jueves-24-dic",
        )
        assert len(only_cluster([municipal_row, venti_row])["events"]) == 2

    def test_avenue_festival_is_one_beach_under_two_names(self):
        # The municipal agenda lists Avenue Festival (17/01 23:59) at its UMN
        # beach strip, Venti and ElevenFlow sell it at UMANO: same night, same
        # start, $21600 against $17100 — the seller spread, not a second show.
        municipal_row = make_event(
            "municipal",
            "Avenue Festival",
            "Playas Alfar - Balneario 1 - Horizonte Club de Playa",
            "2027-01-17",
            event_id="50011",
            occurrences=["2027-01-17"],
            time="23:59",
            price_min=21600.0,
        )
        venti_row = make_event(
            "venti",
            "AVENUE FESTIVAL X UMANO - Domingo 17 de Enero",
            "UMANO",
            "2027-01-17",
            event_id="12337",
            occurrences=["2027-01-17"],
            venue_raw="UMANO, Av. de los Trabajadores 6230, Mar del Plata",
            time="23:59",
            ticket_url="https://venti.live/evento/avenue-x-umano",
        )
        elevenflow_row = make_event(
            "elevenflow",
            "Avenue Festival x Umano",
            "UMANO",
            "2027-01-17",
            event_id="avenue-festival-x-umano-20270117-g2rp",
            occurrences=["2027-01-17"],
            venue_raw="UMANO, Av. de los Trabajadores 6230",
            time="23:59",
            price_min=17100.0,
            ticket_url="https://venti.live/evento/avenue-x-umano",
        )
        cluster = only_cluster([municipal_row, venti_row, elevenflow_row])
        assert len(cluster["events"]) == 3

    def test_saoko_post_brindis_is_the_saoko_christmas_party(self):
        # Both rows say Scaglia 5400 and start 00:30 on 25/12; the municipal
        # agenda names the party ("Saoko Fiesta Post Brindis"), Venti the
        # occasion ("SAOKO NAVIDAD"). Same room, same brand, same night.
        municipal_row = make_event(
            "municipal",
            "Saoko Fiesta Post Brindis",
            "Casa del Mar. Villa García Uriburu - Salón de la Casa Antigua",
            "2026-12-25",
            event_id="50029",
            occurrences=["2026-12-25"],
            venue_raw=(
                "Casa del Mar. Villa García Uriburu - Salón de la Casa Antigua,"
                " Scaglia 5400"
            ),
            time="00:30",
            price_min=12000.0,
        )
        venti_row = make_event(
            "venti",
            "SAOKO NAVIDAD",
            "Casa del Mar - Villa García Uriburu",
            "2026-12-25",
            event_id="12368",
            occurrences=["2026-12-25"],
            venue_raw="Casa del Mar - Villa García Uriburu, C. Scaglia 5400, Mar del Plata",
            time="00:30",
            ticket_url="https://venti.live/evento/saoko-navidad",
        )
        cluster = only_cluster([municipal_row, venti_row])
        assert any(pair["kind"] == "night_crossing" for pair in cluster["pairs"])

    def test_latitude_waves_is_one_party_on_the_two_pages_of_la_carpa(self):
        # Passline sells the 18/01 party on two pages — the long one titles it
        # "| Mar Del Plata - La Carpa |" and carries the venue field "La
        # Caseta", the short one "La Carpa" — and Qué Hacemos republishes the
        # long one. La Caseta is the beach bar that runs the carpa, so the
        # registry holds both spellings as one room.
        long_row = make_event(
            "passline",
            "LATITUDE x WAVES | Mar Del Plata - La Carpa | Lunes 18 de Enero (+18)",
            "La Caseta",
            "2027-01-18",
            event_id="latitude-x-waves-mar-del-plata-la-carpa-lunes-18-de-enero",
            occurrences=["2027-01-18"],
            venue_raw="La Caseta, RP11, Mar del Plata, Provincia de Buenos Aires, Argentina",
            time="23:55",
            price_min=15000.0,
            ticket_url=(
                "https://www.passline.com/eventos/"
                "latitude-x-waves-mar-del-plata-la-carpa-lunes-18-de-enero"
            ),
        )
        short_row = make_event(
            "passline",
            "Lun 18.01 - Latitude |  Waves (+18)",
            "La Carpa",
            "2027-01-18",
            event_id="lun-1801-latitude-waves",
            occurrences=["2027-01-18"],
            venue_raw="La Carpa, Ruta 11 Km 10 , 5 - Paraje Alfar",
            time="23:30",
            price_min=8000.0,
            ticket_url="https://www.passline.com/eventos/lun-1801-latitude-waves",
        )
        agenda_row = make_event(
            "quehacemos",
            "LATITUDE x WAVES | Mar Del Plata - La Carpa | Lunes 18 de Enero",
            "La Caseta",
            "2027-01-18",
            event_id="77687",
            occurrences=["2027-01-18"],
            venue_raw="La Caseta",
            price_min=30000.0,
            ticket_url=(
                "https://www.passline.com/eventos/"
                "latitude-x-waves-mar-del-plata-la-carpa-lunes-18-de-enero"
            ),
        )
        cluster = only_cluster([long_row, short_row, agenda_row])
        assert len(cluster["events"]) == 3

    def test_full_moon_is_one_party_on_the_two_pages_of_la_carpa(self):
        long_row = make_event(
            "passline",
            "Full Moon X AVENUE | Mar Del Plata - La Carpa | Viernes 22 De Enero (+18)",
            "La Caseta",
            "2027-01-22",
            event_id="full-moon-x-avenue-mar-del-plata-la-carpa-viernes-22-de-enero",
            occurrences=["2027-01-22"],
            venue_raw="La Caseta, RP11, Mar del Plata, Provincia de Buenos Aires, Argentina",
            time="23:55",
            price_min=15000.0,
            ticket_url=(
                "https://www.passline.com/eventos/"
                "full-moon-x-avenue-mar-del-plata-la-carpa-viernes-22-de-enero"
            ),
        )
        short_row = make_event(
            "passline",
            "VIE 22.01 - FULL MOON (+18)",
            "LA CARPA",
            "2027-01-22",
            event_id="vie-2201-full-moon",
            occurrences=["2027-01-22"],
            venue_raw="LA CARPA, Ruta 11 Km 10.5",
            time="23:30",
            price_min=8000.0,
            ticket_url="https://www.passline.com/eventos/vie-2201-full-moon",
        )
        agenda_row = make_event(
            "quehacemos",
            "VIE 22.01 - FULL MOON",
            "LA CARPA",
            "2027-01-22",
            event_id="78628",
            occurrences=["2027-01-22"],
            venue_raw="LA CARPA",
            price_min=25000.0,
            ticket_url="https://www.passline.com/eventos/vie-2201-full-moon",
        )
        cluster = only_cluster([long_row, short_row, agenda_row])
        assert len(cluster["events"]) == 3

    def test_argy_names_the_artist_where_the_venue_is_the_city(self):
        # Qué Hacemos republishes the Bandsintown artist feed with the city in
        # the venue field ("Mar Del Plata, 2299-2399") and the AllMusic Parties
        # page at Mute; the Bandsintown row is the same Argy night.
        city_row = make_event(
            "quehacemos",
            "Argy",
            "Mar Del Plata",
            "2027-01-16",
            event_id="72359",
            occurrences=["2027-01-16"],
            venue_raw="Mar Del Plata, 2299-2399",
        )
        mute_row = make_event(
            "quehacemos",
            "Argy 16 enero 2027",
            "Mute",
            "2027-01-16",
            event_id="73281",
            occurrences=["2027-01-16"],
            venue_raw="Mute, Ruta 11 Alfar, B7600 Mar del Plata, Provincia de Buenos Aires",
        )
        municipal_row = make_event(
            "municipal",
            "Argy Morten",
            "Mute",
            "2027-01-16",
            event_id="49884",
            occurrences=["2027-01-16"],
            venue_raw="Mute, Paseo Costanero Sur Presidente Illia",
            time="23:00",
            price_min=85000.0,
        )
        cluster = only_cluster([city_row, mute_row, municipal_row])
        assert len(cluster["events"]) == 3

    def test_identical_titles_across_midnight_are_one_show(self):
        # R3-003: the identity edge reads the operating night, not the
        # calendar date the seller wrote. 23:30 on D and 00:30 on D+1 are one
        # night at one room spelled two ways, and the identical title is the
        # evidence; the old date bucket never put them side by side.
        first = make_event(
            "municipal",
            "Faro Sessions",
            "Faro Norte",
            "2027-01-09",
            event_id="1",
            occurrences=["2027-01-09"],
            time="23:30",
        )
        second = make_event(
            "elevenflow",
            "Faro Sessions",
            "Microdestileria Restinga Gin - Faro Norte",
            "2027-01-10",
            event_id="2",
            occurrences=["2027-01-10"],
            time="00:30",
        )
        assert len(cluster_events([first, second])) == 1

    def test_identical_titles_on_two_real_nights_stay_apart(self):
        # PRESERVE: the night, not the day of slack. The same title at 23:30 on
        # D and at 23:30 on D+1 is two parties.
        first = make_event(
            "municipal",
            "Faro Sessions",
            "Faro Norte",
            "2027-01-09",
            event_id="1",
            occurrences=["2027-01-09"],
            time="23:30",
        )
        second = make_event(
            "elevenflow",
            "Faro Sessions",
            "Microdestileria Restinga Gin - Faro Norte",
            "2027-01-10",
            event_id="2",
            occurrences=["2027-01-10"],
            time="23:30",
        )
        assert cluster_events([first, second]) == []


class TestClassBApartGuards:
    """S3: the identity edge joins one show, never two parties that read alike.

    Each guard is one condition of the rule, with the counter-example the rule
    exists beside: two functions of a show, two beach clubs on the New Year
    night, two prices an order of magnitude apart, two rooms and a one-word
    title. The last cases are the snapshot's own S3 pairs.
    """

    def test_two_functions_of_one_title_stay_apart(self):
        # S3's Boom Boom Kid shape: two functions of one show on one night,
        # 19:00 and 23:00. The snapshot carries one of the two rows, so the
        # pair is shaped on the Fiestom spellings to isolate the guard: the
        # venue strings can be one room, the title names the show, and four
        # hours apart still makes two functions (and the 23:00 copy alone is
        # one card with the 19:00 one).
        def pair(hour):
            return [
                make_event(
                    "municipal",
                    "Faro Sessions",
                    "Faro Norte",
                    "2027-01-09",
                    event_id="1",
                    occurrences=["2027-01-09"],
                    time="19:00",
                ),
                make_event(
                    "elevenflow",
                    "Faro Sessions",
                    "Microdestileria Restinga Gin - Faro Norte",
                    "2027-01-09",
                    event_id="2",
                    occurrences=["2027-01-09"],
                    time=hour,
                ),
            ]

        assert len(cluster_events(pair("19:30"))) == 1
        assert cluster_events(pair("23:00")) == []

    def test_prices_an_order_of_magnitude_apart_stay_apart(self):
        # No show of this corpus is sold at more than 3.75x across its
        # sellers, so four times is a contradiction, not a spread. The city in
        # the venue field is the Argy shape: the two strings can be one room,
        # so only the price stands between the rows.
        def pair(price):
            return [
                make_event(
                    "municipal",
                    "Candlelight: Vivaldi",
                    "Mar Del Plata",
                    "2027-01-19",
                    event_id="1",
                    occurrences=["2027-01-19"],
                    time="21:30",
                    price_min=8000.0,
                ),
                make_event(
                    "elevenflow",
                    "Candlelight: Vivaldi",
                    "Teatro Municipal Colón",
                    "2027-01-19",
                    event_id="2",
                    occurrences=["2027-01-19"],
                    time="21:30",
                    price_min=price,
                ),
            ]

        assert len(cluster_events(pair(24000.0))) == 1
        assert cluster_events(pair(40000.0)) == []

    def test_a_generic_holiday_title_stays_apart(self):
        # "NEW YEAR'S EVE" names the occasion, not the party: two rows with
        # that title, one with the bare city in the venue field, are still two
        # cards (S3's NYE family).
        first = make_event(
            "flashpass",
            "NEW YEAR'S EVE",
            "Mar del Plata",
            "2027-01-01",
            event_id="12484",
            occurrences=["2027-01-01"],
            time="01:00",
            price_min=50000.0,
        )
        second = make_event(
            "flashpass",
            "NEW YEAR'S EVE",
            "",
            "2027-01-01",
            event_id="2",
            occurrences=["2027-01-01"],
            time="01:30",
            price_min=40000.0,
        )
        assert cluster_events([first, second]) == []

    def test_a_one_word_title_needs_a_side_with_no_room(self):
        # One word is a name ("Argy") only because the other row carries the
        # city, the artist or a blank field instead of a room. Between two
        # venue strings that both stand as rooms, one word cannot overrule the
        # gate — two words can, which is what the Fiestom case shows.
        def pair(title):
            return [
                make_event(
                    "municipal",
                    title,
                    "Faro Norte",
                    "2027-01-16",
                    event_id="1",
                    occurrences=["2027-01-16"],
                    time="23:00",
                ),
                make_event(
                    "quehacemos",
                    title,
                    "Microdestileria Restinga Gin - Faro Norte",
                    "2027-01-16",
                    event_id="2",
                    occurrences=["2027-01-16"],
                    time="23:00",
                ),
            ]

        assert cluster_events(pair("Lumen")) == []
        assert len(cluster_events(pair("Lumen Festival"))) == 1

    def test_new_year_parties_at_two_rooms_stay_apart(self):
        # S3: the New Year night has several parties and the agendas name them
        # with the brand and the occasion only.
        roomie = make_event(
            "passline",
            "24.12 - NAVIDAD - MATT32 - MAXI TABOADA - BERNABE (+18)",
            "ROOMIE CLUB",
            "2026-12-24",
            event_id="2412-navidad-matt32-maxi-taboada-bernabe",
            occurrences=["2026-12-24"],
            time="23:55",
            price_min=6000.0,
        )
        saoko = make_event(
            "venti",
            "SAOKO NAVIDAD",
            "Casa del Mar - Villa García Uriburu",
            "2026-12-25",
            event_id="12368",
            occurrences=["2026-12-25"],
            time="00:30",
            ticket_url="https://venti.live/evento/saoko-navidad",
        )
        quba = make_event(
            "venti",
            "31.12 NEW YEAR | CLUB QUBA TERRAZA ELECTRONICA",
            "Quba, café de mar",
            "2026-12-31",
            event_id="12472",
            occurrences=["2026-12-31"],
            time="23:59",
        )
        vaga = make_event(
            "flashpass",
            "31.12 VAGA - NEW YEAR'S EVE",
            "Estancia Santa Isabel",
            "2027-01-01",
            event_id="12131",
            occurrences=["2027-01-01"],
            venue_raw="Estancia Santa Isabel, C. 749, Chapadmalal",
            time="00:30",
            price_min=40000.0,
        )
        assert cluster_events([roomie, saoko, quba, vaga]) == []

    def test_the_bruto_party_is_not_every_new_years_eve(self):
        # S3: "NEW YEAR'S EVE" is a calendar, not a party: BRUTO's night at its
        # own address and the Casa Calamar one stay two cards even though one
        # title is the other's words plus a brand.
        bruto = make_event(
            "dogma",
            "BRUTO NEW YEAR'S EVE 2027",
            "Mar del Plata",
            "2026-12-31",
            event_id="x1ihPqb4Vr3U",
            occurrences=["2026-12-31"],
            venue_raw="Mar del Plata, Mar del Plata",
            time="23:59",
            ticket_url="https://www.doorstickets.com/#!/Ventanilla/2/212e4373",
        )
        eve = make_event(
            "flashpass",
            "NEW YEAR'S EVE",
            "Casa Calamar Gardens",
            "2027-01-01",
            event_id="12484",
            occurrences=["2027-01-01"],
            time="01:00",
            price_min=50000.0,
        )
        assert cluster_events([bruto, eve]) == []

    def test_xmas_sinergia_is_not_the_christmas_party(self):
        # S3: two parties on one night at La Carpa. The registry holds one
        # venue and the night matches, so only the brand can tell them apart.
        sinergia = make_event(
            "passline",
            "JUE 24.12 - XMAS Sinergia x big family (+18)",
            "LA CARPA",
            "2026-12-24",
            event_id="jue-2412-xmas-sinergia-x-big-family",
            occurrences=["2026-12-24"],
            time="23:30",
            price_min=8000.0,
        )
        christmas = make_event(
            "passline",
            "JUE 24.12 - Christmas Party (+18)",
            "LA CARPA",
            "2026-12-24",
            event_id="jue-2412-christmas-party",
            occurrences=["2026-12-24"],
            time="23:30",
            price_min=10000.0,
        )
        assert cluster_events([sinergia, christmas]) == []

    def test_mardelpop_is_not_wild_nothing(self):
        # S3: both at Brew House on 12/02; the festival's name is not the
        # band's.
        mardelpop = make_event(
            "elevenflow",
            "MARDELPOP 2027 EARLY BIRD",
            "Ciudad Cultural Brew House",
            "2027-02-12",
            event_id="mardelpop",
            occurrences=["2027-02-12"],
            time="18:00",
            price_min=10000.0,
        )
        wild_nothing = make_event(
            "municipal",
            "Wild Nothing",
            "Ciudad Cultural Brew House",
            "2027-02-12",
            event_id="wild-nothing",
            occurrences=["2027-02-12"],
            time="18:00",
            price_min=10000.0,
        )
        assert cluster_events([mardelpop, wild_nothing]) == []


class TestSharedBrandClassC:
    """S2-C: one brand, two tails — one night at one room is one show.

    The municipal agenda bills the headliner plus what the night is, the seller
    bills the same headliner plus the rest of the bill. Every positive case is
    the published snapshot row (`data/events_normalized.json`) on both sides.
    """

    def test_caudillo_tribute_and_billing_join(self):
        # "Caudillo - Homenaje a Ricardo Iorio" (municipal 08/01 21:00, $10000)
        # and "CAUDILLO - PARCAS SANGRIENTAS - MUTILACION NACIONAL" (Articket,
        # same night and price) are the tribute and the bill of one night.
        municipal_row = make_event(
            "municipal",
            "Caudillo - Homenaje a Ricardo Iorio",
            "Abbey Road - Concert Bar",
            "2027-01-08",
            event_id="46541",
            occurrences=["2027-01-08"],
            venue_raw="Abbey Road - Concert Bar, Av. Juan B. Justo 620",
            time="21:00",
            price_min=10000.0,
        )
        seller_row = make_event(
            "articket",
            "CAUDILLO - PARCAS SANGRIENTAS - MUTILACION NACIONAL",
            "Abbey Road",
            "2027-01-08",
            event_id="CAUDILLO---PARCAS-SANGRIENTAS---MUTILACION-NACIONAL",
            occurrences=["2027-01-08"],
            venue_raw="Abbey Road, Mar del Plata, Buenos Aires",
            time="21:00",
            price_min=10000.0,
            ticket_url=(
                "https://articket.com.ar/"
                "CAUDILLO---PARCAS-SANGRIENTAS---MUTILACION-NACIONAL/"
            ),
        )
        cluster = only_cluster([municipal_row, seller_row])
        assert any(pair["kind"] == "title_brand" for pair in cluster["pairs"])

    def test_nos_gustan_los_80_joins_its_fiesta_wrapper(self):
        # The municipal row wraps the same party ("Fiesta Nos Gustan los 80´s",
        # $11250) and the seller bills the DJ and the band of the night.
        municipal_row = make_event(
            "municipal",
            "Fiesta Nos Gustan los 80´s",
            "Abbey Road - Concert Bar",
            "2027-01-16",
            event_id="49993",
            occurrences=["2027-01-16"],
            venue_raw="Abbey Road - Concert Bar, Av. Juan B. Justo 620",
            time="21:00",
            price_min=11250.0,
        )
        seller_row = make_event(
            "articket",
            "Nos Gustan los 80 - DJ Javier Marx - en vivo de La Motorband",
            "Abbey Road",
            "2027-01-16",
            event_id="Nos-Gustan-los-80---DJ-Javier-Marx---en-vivo-de-La-Motorband",
            occurrences=["2027-01-16"],
            venue_raw="Abbey Road, Mar del Plata, Buenos Aires",
            time="21:00",
            price_min=11250.0,
            ticket_url=(
                "https://articket.com.ar/"
                "Nos-Gustan-los-80---DJ-Javier-Marx---en-vivo-de-La-Motorband/"
            ),
        )
        cluster = only_cluster([municipal_row, seller_row])
        assert any(pair["kind"] == "title_brand" for pair in cluster["pairs"])

    def test_asspera_tour_and_its_bill_join(self):
        municipal_row = make_event(
            "municipal",
            "Asspera ReboludacionTur 2027",
            "Abbey Road - Concert Bar",
            "2027-01-30",
            event_id="46184",
            occurrences=["2027-01-30"],
            venue_raw="Abbey Road - Concert Bar, Av. Juan B. Justo 620",
            time="21:00",
            price_min=25000.0,
        )
        seller_row = make_event(
            "articket",
            "ASSPERA - TUR 2027 - TORO - VULGAR - BRAINEATERS",
            "Abbey Road",
            "2027-01-30",
            event_id="ASSPERA---TUR-2027---TORO---VULGAR---BRAINEATERS",
            occurrences=["2027-01-30"],
            venue_raw="Abbey Road, Mar del Plata, Buenos Aires",
            time="21:00",
            price_min=25000.0,
            ticket_url=(
                "https://articket.com.ar/ASSPERA---TUR-2027---TORO---VULGAR---BRAINEATERS/"
            ),
        )
        cluster = only_cluster([municipal_row, seller_row])
        assert any(pair["kind"] == "title_brand" for pair in cluster["pairs"])

    def test_a_cycle_prefix_joins_the_row_its_tail_bills(self):
        # "CICLO MUJERES DE LA GUITARRA - ENSAMBLE ..." (Qué Hacemos, $20000)
        # names the cycle first and the night's bill after it; the Auditorium's
        # own row names that bill ("Mujeres de la Guitarra") for 18/12, one of
        # the three encuentros it lists.
        cycle_row = make_event(
            "quehacemos",
            "CICLO MUJERES DE LA GUITARRA - ENSAMBLE GUITARRERAS Y GUITARRISTAS INVITADAS",
            "Auditorium",
            "2026-12-18",
            event_id="85352",
            occurrences=["2026-12-18"],
            venue_raw=(
                "Auditorium, Boulevard Maritimo Patricio Peralta Ramos 2280, "
                "Mar del Plata, Buenos Aires, Argentina"
            ),
            price_min=20000.0,
            ticket_url=(
                "https://www.plateanet.com/obra/36198"
                "?obra=CICLO-MUJERES-DE-LA-GUITARRA---ENSAMBLE-GUITA"
            ),
        )
        bill_row = make_event(
            "auditorium",
            '"Mujeres de la Guitarra": tres encuentros musicales en la Sala Gregorio Nachman',
            "Teatro Auditorium",
            "2026-12-04",
            event_id=(
                "mujeres-de-la-guitarra-tres-encuentros-musicales-en-la-sala-gregorio-nachman"
            ),
            occurrences=["2026-12-04", "2026-12-11", "2026-12-18"],
            venue_raw="Sala Gregorio Nachman",
            time="20:30",
        )
        cluster = only_cluster([cycle_row, bill_row])
        assert any(pair["kind"] == "title_cycle" for pair in cluster["pairs"])

    def test_a_cycle_bills_the_name_at_its_tail(self):
        # "CICLO ROCK A BUEN PUERTO - NICOLAS CENTURION - ULTRASAW" bills
        # Ultrasaw last; the Puerto's own row sells exactly that proposal.
        cycle_row = make_event(
            "quehacemos",
            "CICLO ROCK A BUEN PUERTO - NICOLAS CENTURION - ULTRASAW",
            "Auditorium Laureti Puerto",
            "2026-12-20",
            event_id="83418",
            occurrences=["2026-12-20"],
            venue_raw=(
                "Auditorium Laureti Puerto, Comercial del Puerto Local - "
                "Diagonal Centro 9, Mar del Plata, Buenos Aires, Argentina"
            ),
            price_min=18000.0,
            ticket_url=(
                "https://www.plateanet.com/obra/36145"
                "?obra=CICLO-ROCK-A-BUEN-PUERTO---NICOLAS-CENTURION"
            ),
        )
        bill_row = make_event(
            "auditorium",
            "Ultrasaw presenta su propuesta de música electrónica en vivo en el Puerto",
            "Teatro Auditorium Laureti Puerto",
            "2026-12-20",
            event_id=(
                "ultrasaw-presenta-su-propuesta-de-musica-electronica-en-vivo-en-el-puerto"
            ),
            occurrences=["2026-12-20"],
            venue_raw="Sala Jorge Laureti - Puerto",
            time="21:00",
        )
        cluster = only_cluster([cycle_row, bill_row])
        assert any(pair["kind"] == "title_cycle" for pair in cluster["pairs"])

    def test_a_cycle_tail_without_that_name_stays_apart(self):
        # The same cycle published for another night bills only Nicolás
        # Centurión: Ultrasaw is not that night's show.
        cycle_row = make_event(
            "quehacemos",
            "CICLO ROCK A BUEN PUERTO - NICOLAS CENTURION",
            "Auditorium Laureti Puerto",
            "2026-12-20",
            event_id="83418",
            occurrences=["2026-12-20"],
            venue_raw=(
                "Auditorium Laureti Puerto, Comercial del Puerto Local - "
                "Diagonal Centro 9, Mar del Plata, Buenos Aires, Argentina"
            ),
            price_min=18000.0,
        )
        bill_row = make_event(
            "auditorium",
            "Ultrasaw presenta su propuesta de música electrónica en vivo en el Puerto",
            "Teatro Auditorium Laureti Puerto",
            "2026-12-20",
            event_id=(
                "ultrasaw-presenta-su-propuesta-de-musica-electronica-en-vivo-en-el-puerto"
            ),
            occurrences=["2026-12-20"],
            venue_raw="Sala Jorge Laureti - Puerto",
            time="21:00",
        )
        assert cluster_events([cycle_row, bill_row]) == []

    def test_two_start_times_within_the_two_hour_window_join(self):
        # Sources disagree by minutes and by doors/start; the class-C rule
        # accepts up to two hours and calls four hours a second function.

        def pair(hour):
            return [
                make_event(
                    "municipal",
                    "Caudillo - Homenaje a Ricardo Iorio",
                    "Abbey Road - Concert Bar",
                    "2027-01-08",
                    event_id="46541",
                    occurrences=["2027-01-08"],
                    time="21:00",
                    price_min=10000.0,
                ),
                make_event(
                    "articket",
                    "CAUDILLO - PARCAS SANGRIENTAS - MUTILACION NACIONAL",
                    "Abbey Road",
                    "2027-01-08",
                    event_id="caudillo-bill",
                    occurrences=["2027-01-08"],
                    time=hour,
                    price_min=10000.0,
                ),
            ]

        assert len(cluster_events(pair("21:00"))) == 1
        assert len(cluster_events(pair("23:00"))) == 1  # exactly two hours
        assert cluster_events(pair("01:00")) == []  # four hours

    def test_the_brand_join_needs_both_start_times(self):
        # R2-002: a priced "Candlelight: Vivaldi" with no time and
        # "Candlelight: Coldplay" at 21:30 on one night at the Colón are two
        # setlists, not one show. Without both hours the only datum left is
        # the brand, and one brand with two tails on one night is also what a
        # series that runs several programmes looks like.
        untimed = make_event(
            "municipal",
            "Candlelight: Vivaldi",
            "Teatro Municipal Colón",
            "2027-02-13",
            event_id="candlelight-vivaldi",
            occurrences=["2027-02-13"],
            price_min=17000.0,
        )
        coldplay = make_event(
            "elevenflow",
            "Candlelight: Coldplay",
            "Teatro Municipal Colón",
            "2027-02-13",
            event_id="candlelight-coldplay",
            occurrences=["2027-02-13"],
            time="21:30",
            price_min=21000.0,
        )
        assert cluster_events([untimed, coldplay]) == []

    def test_prices_beyond_the_spread_stay_apart(self):
        # dedupe accepts up to four times between two sellers of one show
        # (`MAX_PRICE_RATIO`); five times contradicts one night.

        def pair(price):
            return [
                make_event(
                    "municipal",
                    "Caudillo - Homenaje a Ricardo Iorio",
                    "Abbey Road - Concert Bar",
                    "2027-01-08",
                    event_id="46541",
                    occurrences=["2027-01-08"],
                    time="21:00",
                    price_min=10000.0,
                ),
                make_event(
                    "articket",
                    "CAUDILLO - PARCAS SANGRIENTAS - MUTILACION NACIONAL",
                    "Abbey Road",
                    "2027-01-08",
                    event_id="caudillo-bill",
                    occurrences=["2027-01-08"],
                    time="21:00",
                    price_min=price,
                ),
            ]

        assert len(cluster_events(pair(40000.0))) == 1
        assert cluster_events(pair(50000.0)) == []

    def test_a_genre_or_wrapper_is_not_the_brand(self):
        # "Fiesta Rock" and "Rock de Cámara" at one room on one night (the
        # shape `_GENRE_WORDS` documents) name a kind of night: no brand.
        first = make_event(
            "municipal",
            "Fiesta Rock",
            "Abbey Road - Concert Bar",
            "2027-01-16",
            event_id="fiesta-rock",
            occurrences=["2027-01-16"],
            time="21:00",
            price_min=10000.0,
        )
        second = make_event(
            "articket",
            "Rock de Cámara",
            "Abbey Road",
            "2027-01-16",
            event_id="rock-de-camara",
            occurrences=["2027-01-16"],
            time="21:00",
            price_min=10000.0,
        )
        assert cluster_events([first, second]) == []

    def test_a_decade_is_one_brand_in_every_spelling(self):
        # S2-C writes the party "Nos Gustan los 80´s"; the same brand reaches a
        # title as "80", "80s" or "80´s", and all of them are one name.

        def pair(title):
            return [
                make_event(
                    "municipal",
                    title,
                    "Abbey Road - Concert Bar",
                    "2027-01-16",
                    event_id="decade-1",
                    occurrences=["2027-01-16"],
                    time="21:00",
                    price_min=10000.0,
                ),
                make_event(
                    "articket",
                    "80s - DJ Javier Marx",
                    "Abbey Road",
                    "2027-01-16",
                    event_id="decade-2",
                    occurrences=["2027-01-16"],
                    time="21:00",
                    price_min=10000.0,
                ),
            ]

        assert len(cluster_events(pair("80´s - La Motorband"))) == 1
        assert len(cluster_events(pair("80 - La Motorband"))) == 1
        assert cluster_events(pair("90 - La Motorband")) == []

    def test_a_title_that_names_a_function_stands_aside(self):
        # S3: Boom Boom Kid plays twice on 09/01. The seller rows know the hour
        # in the title ("1er. Función - 19HS."), the venue's own row in the
        # `time` field; a shared brand cannot say which function a row is.
        first_function = make_event(
            "clubtri",
            "BOOM BOOM KID - 1er FUNCIÓN ATP - 19hs",
            "Club TRI",
            "2027-01-09",
            event_id="758",
            occurrences=["2027-01-09"],
            venue_raw="Club TRI, XX de Septiembre 2650, Mar del Plata",
            time="19:00",
            ticket_url=(
                "https://www.passline.com/eventos/"
                "0901-boom-boom-kid-en-el-club-tri-mar-del-plata-1er-funcion-19hs-atp"
            ),
        )
        second_function = make_event(
            "clubtri",
            "BOOM BOOM KID - 2da FUNCIÓN / +18 - 23hs",
            "Club TRI",
            "2027-01-09",
            event_id="759",
            occurrences=["2027-01-09"],
            venue_raw="Club TRI, XX de Septiembre 2650, Mar del Plata",
            time="23:00",
            ticket_url=(
                "https://www.passline.com/eventos/"
                "0901-boom-boom-kid-en-el-club-tri-mar-del-plata-solo-mayores-18-anos-23hs"
            ),
        )
        agenda_late = make_event(
            "quehacemos",
            "09/01 - BOOM BOOM KID en el Club Tri - Mar del Plata - Solo Mayores 18 años - 23hs.",
            "CLUB TRI",
            "2027-01-09",
            event_id="84760",
            occurrences=["2027-01-09"],
            venue_raw="CLUB TRI",
            price_min=20000.0,
            ticket_url=(
                "https://www.passline.com/eventos/"
                "0901-boom-boom-kid-en-el-club-tri-mar-del-plata-solo-mayores-18-anos-23hs"
            ),
        )
        agenda_first = make_event(
            "quehacemos",
            "09/01 - BOOM BOOM KID en el CLUB TRI - Mar del Plata - 1er. Función - 19HS. - ATP",
            "CLUB TRI",
            "2027-01-09",
            event_id="84756",
            occurrences=["2027-01-09"],
            venue_raw="CLUB TRI, 20 de Septiembre 2650",
            price_min=20000.0,
            ticket_url=(
                "https://www.passline.com/eventos/"
                "0901-boom-boom-kid-en-el-club-tri-mar-del-plata-1er-funcion-19hs-atp"
            ),
        )
        agenda_late_row = make_event(
            "elevenflow",
            "BOOM BOOM KID en el Club Tri - Mar del Plata - Solo Mayores 18 años - 23hs.",
            "CLUB TRI - MAR DEL PLATA",
            "2027-01-09",
            event_id=(
                "boom-boom-kid-en-el-club-tri-mar-del-plata-solo-mayores-18-anos-"
                "23hs-20270109-fcry"
            ),
            occurrences=["2027-01-09"],
            venue_raw="CLUB TRI - MAR DEL PLATA, 20 de Septiembre 2650",
            time="23:00",
            price_min=20000.0,
            ticket_url=(
                "https://www.passline.com/eventos/"
                "0901-boom-boom-kid-en-el-club-tri-mar-del-plata-solo-mayores-18-anos-23hs"
            ),
        )
        clusters = cluster_events(
            [
                first_function,
                second_function,
                agenda_late,
                agenda_first,
                agenda_late_row,
            ]
        )
        # One card per function: the 19:00 rows stay together, so do the
        # 23:00 ones, and no cluster holds both.
        assert len(clusters) == 2, cluster_refs(clusters)
        functions = sorted(
            sorted(member["source_event_id"] for member in cluster["events"])
            for cluster in clusters
        )
        assert functions == [
            ["758", "84756"],
            [
                "759",
                "84760",
                "boom-boom-kid-en-el-club-tri-mar-del-plata-solo-mayores-18-anos-"
                "23hs-20270109-fcry",
            ],
        ]


class TestProgramLineUpClassD:
    """S2-D: a series row and the night's single line-up row are one card.

    A club publishes its weekly night as a dated row per date ("UMN ELECTRONIK
    | Vie 15 de Enero"); an agenda publishes the night's line-up alone. The
    series row is the one whose title skeleton comes back on three or more
    nights at that room, and its night has to carry exactly one line-up.
    """

    def _venti_rows(self, days):
        return [
            make_event(
                "venti",
                f"UMN ELECTRONIK | Vie {day} de Enero",
                "UMANO",
                f"2027-01-{day}",
                event_id=f"1173{index}",
                occurrences=[f"2027-01-{day}"],
                venue_raw="UMANO, Av. de los Trabajadores 6230, Mar del Plata",
                time="23:00",
                ticket_url=(
                    f"https://venti.live/evento/umn-electronik-vie-{day}-de-enero"
                ),
            )
            for index, day in enumerate(days)
        ]

    def test_the_15_january_series_row_joins_the_sasha_night(self):
        sasha = make_event(
            "quehacemos",
            "Sasha y John Digweed, 15.01.2027",
            "UMN",
            "2027-01-15",
            event_id="78897",
            occurrences=["2027-01-15"],
            venue_raw=(
                "UMN, Av. de los Trabajadores 4044, B7600 Mar del Plata, "
                "Provincia de Buenos Aires"
            ),
        )
        miguelle = make_event(
            "quehacemos",
            "Miguelle and Tons",
            "UMN",
            "2027-01-22",
            event_id="81364",
            occurrences=["2027-01-22"],
            venue_raw=(
                "UMN, Av. de los Trabajadores 4044, B7600 Mar del Plata, "
                "Provincia de Buenos Aires"
            ),
        )
        clusters = cluster_events(self._venti_rows(["08", "15", "22"]) + [sasha, miguelle])
        joined = {
            member["source_event_id"]
            for cluster in clusters
            for member in cluster["events"]
        }
        assert "78897" in joined
        assert "81364" in joined
        assert any(
            pair["kind"] == "program_line_up"
            for cluster in clusters
            for pair in cluster["pairs"]
        )

    def test_two_line_ups_of_one_night_stay_apart(self):
        # UMANO 29/01 publishes two line-ups; the series row cannot say which
        # night it is, so the rule joins neither (curation, not a guess).
        two_of_a_kind = make_event(
            "quehacemos",
            "TWO OF A KIND",
            "Umano",
            "2027-01-29",
            event_id="81371",
            occurrences=["2027-01-29"],
            venue_raw="Umano",
            ticket_url="https://getdogma.app/web/event/NPltCONrjsHv",
        )
        guy_j = make_event(
            "quehacemos",
            "Guy J B2B Guy Mantzur",
            "UMN",
            "2027-01-29",
            event_id="79492",
            occurrences=["2027-01-29"],
            venue_raw=(
                "UMN, Av. de los Trabajadores 4044, B7600 Mar del Plata, "
                "Provincia de Buenos Aires"
            ),
        )
        rows = self._venti_rows(["08", "15", "22", "29"]) + [two_of_a_kind, guy_j]
        clusters = cluster_events(rows)
        assert {
            member["source_event_id"]
            for cluster in clusters
            for member in cluster["events"]
        } == set()

    def test_a_line_up_the_identity_edge_already_joined_still_competes(self):
        # The corpus shape of that night: the Dogma ficha of one line-up links
        # the Venti page of the UMN night, so the page identity puts it inside
        # the series row's cluster before this rule runs. The other line-up is
        # still a line-up of that night, so the series row joins neither.
        two_of_a_kind = make_event(
            "dogma",
            "TWO OF A KIND",
            "Umano",
            "2027-01-29",
            event_id="NPltCONrjsHv",
            occurrences=["2027-01-29"],
            venue_raw="Umano",
            time="23:00",
            raw_url="https://getdogma.app/web/event/NPltCONrjsHv",
            ticket_url=(
                "https://venti.live/evento/"
                "umn-electronik-vie-29-de-enero/Reasonmusicproductions"
            ),
        )
        guy_j = make_event(
            "quehacemos",
            "Guy J B2B Guy Mantzur",
            "UMN",
            "2027-01-29",
            event_id="79492",
            occurrences=["2027-01-29"],
            venue_raw=(
                "UMN, Av. de los Trabajadores 4044, B7600 Mar del Plata, "
                "Provincia de Buenos Aires"
            ),
        )
        rows = self._venti_rows(["08", "15", "22", "29"]) + [two_of_a_kind, guy_j]
        clusters = cluster_events(rows)
        joined = {
            member["source_event_id"]
            for cluster in clusters
            for member in cluster["events"]
        }
        assert "NPltCONrjsHv" in joined
        assert "79492" not in joined

    def test_two_nights_are_not_a_program(self):
        # The threshold the rule names: the same skeleton on two nights is a
        # pair of dates, on three it is the room's series.
        miguelle = make_event(
            "quehacemos",
            "Miguelle and Tons",
            "UMN",
            "2027-01-22",
            event_id="81364",
            occurrences=["2027-01-22"],
            venue_raw=(
                "UMN, Av. de los Trabajadores 4044, B7600 Mar del Plata, "
                "Provincia de Buenos Aires"
            ),
        )
        assert cluster_events(self._venti_rows(["15", "22"]) + [miguelle]) == []
        assert len(cluster_events(self._venti_rows(["15", "22", "29"]) + [miguelle])) == 1

    def test_a_line_up_hours_apart_is_a_second_function(self):
        def rows(hour):
            line_up = make_event(
                "quehacemos",
                "Sasha y John Digweed, 15.01.2027",
                "UMN",
                "2027-01-15",
                event_id="78897",
                occurrences=["2027-01-15"],
                time=hour,
            )
            return self._venti_rows(["15", "22", "29"]) + [line_up]

        assert len(cluster_events(rows("21:00"))) == 1  # two hours
        assert cluster_events(rows("20:00")) == []  # three hours

    def test_a_row_that_lists_its_own_night_is_not_a_line_up(self):
        # S3's Jones night: both rows name the date and the room ("MARTES 05/1
        # JONES ..."), so the second one is a parallel listing, not a billing.
        assert cluster_events(self._jones_rows("MARTES 05/1 JONES X PULEM")) == []
        # A bare billing on that night is the one the rule joins.
        assert len(cluster_events(self._jones_rows("X PULEM"))) == 1

    def _jones_rows(self, second_title):
        perro_negro = [
            make_event(
                "passline",
                f"MARTES {day}/1 JONES | PERRO NEGRO",
                "Jones",
                f"2027-01-{day}",
                event_id=f"martes-{day}1-jones-perro-negro",
                occurrences=[f"2027-01-{day}"],
                venue_raw="Jones, Mar del Plata Buenos Aires AR",
                time="23:55",
                price_min=10000.0,
                ticket_url=(
                    f"https://www.passline.com/eventos/"
                    f"martes-{day}1-jones-perro-negro"
                ),
            )
            for day in ("05", "12", "26")
        ]
        second = make_event(
            "quehacemos",
            second_title,
            "Mr. Jones",
            "2027-01-05",
            event_id="84749",
            occurrences=["2027-01-05"],
            venue_raw="Mr. Jones",
            price_min=10000.0,
            ticket_url="https://www.passline.com/eventos/martes-051-jones-x-pulem",
        )
        return perro_negro + [second]


class TestClassCAndDApartGuards:
    """S3: the C and D rules join one show, never two nights that read alike.

    The last cases are the snapshot's own S3 pairs, one row from
    `data/events_normalized.json` on each side.
    """

    def test_candlelight_functions_stay_apart(self):
        # S3: Candlelight 19:00/$17.000 against 21:30/$21.000. Both rows are
        # the municipal agenda (one source publishes its own functions apart)
        # and the two functions are 150 minutes and a different night apart.
        early = make_event(
            "municipal",
            "Candlelight : Especial San Valentín",
            "Teatro Municipal Colón",
            "2027-02-13",
            event_id="mdp-34a2be4594",
            occurrences=["2027-02-13"],
            venue_raw="Teatro Municipal Colón, H. Yrigoyen 1665",
            time="19:00",
            price_min=17000.0,
        )
        late = make_event(
            "municipal",
            "Candlelight: Lo Mejor de Hans Zimmer",
            "Teatro Municipal Colón",
            "2027-01-16",
            event_id="mdp-a499ae6db1",
            occurrences=["2027-01-16"],
            venue_raw="Teatro Municipal Colón, H. Yrigoyen 1665",
            time="21:30",
            price_min=17500.0,
        )
        on_one_night = [
            make_event(
                "municipal",
                early.title,
                "Teatro Municipal Colón",
                "2027-01-16",
                event_id="candlelight-early",
                occurrences=["2027-01-16"],
                time="19:00",
                price_min=17000.0,
            ),
            make_event(
                "elevenflow",
                late.title,
                "Teatro Municipal Colón",
                "2027-01-16",
                event_id="candlelight-late",
                occurrences=["2027-01-16"],
                time="21:30",
                price_min=21000.0,
            ),
        ]
        assert cluster_events([early, late]) == []
        assert cluster_events(on_one_night) == []

    def test_jones_mdq_baila_is_not_rooster(self):
        # S3: two parties on the same Jones night. The brand differs, and the
        # date+room in both titles makes neither a line-up billing.
        baila = make_event(
            "passline",
            "MIERCOLES 6/1 JONES | MDQ BAILA",
            "Jones",
            "2027-01-06",
            event_id="miercoles-61-jones-rooster",
            occurrences=["2027-01-06"],
            venue_raw="Jones, Mar del Plata Buenos Aires AR",
            time="23:55",
            price_min=15000.0,
            ticket_url="https://www.passline.com/eventos/miercoles-61-jones-rooster",
        )
        baila_agenda = make_event(
            "quehacemos",
            "MIERCOLES 6/1 JONES | MDQ BAILA",
            "Mr. Jones",
            "2027-01-06",
            event_id="83815",
            occurrences=["2027-01-06"],
            venue_raw="Mr. Jones",
            price_min=15000.0,
        )
        rooster = make_event(
            "passline",
            "MIERCOLES 6.1 JONES | ROOSTER (+18)",
            "JONES",
            "2027-01-06",
            event_id="miercoles-61-jones-rooster-585157",
            occurrences=["2027-01-06"],
            venue_raw="JONES, Buenos Aires 7600, B7602CLN Mar del Plata",
            time="23:30",
            price_min=15000.0,
            ticket_url=(
                "https://www.passline.com/eventos/miercoles-61-jones-rooster-585157"
            ),
        )
        rooster_agenda = make_event(
            "quehacemos",
            "MIERCOLES 6.1 JONES | ROOSTER",
            "Mr. Jones",
            "2027-01-06",
            event_id="83814",
            occurrences=["2027-01-06"],
            venue_raw="Mr. Jones",
            price_min=15000.0,
        )
        clusters = cluster_events([baila, baila_agenda, rooster, rooster_agenda])
        parties = sorted(
            sorted(member["source_event_id"] for member in cluster["events"])
            for cluster in clusters
        )
        assert parties == [
            ["83814", "miercoles-61-jones-rooster-585157"],
            ["83815", "miercoles-61-jones-rooster"],
        ], cluster_refs(clusters)

    def test_perro_negro_is_not_x_pulem(self):
        # S3: the same Jones night sells two different parties. The second row
        # names the date and the room itself, so it is not a line-up billing.
        perro_negro = [
            make_event(
                "passline",
                f"MARTES {day}/1 JONES | PERRO NEGRO",
                "Jones",
                f"2027-01-{day}",
                event_id=f"martes-{day}1-jones-perro-negro",
                occurrences=[f"2027-01-{day}"],
                venue_raw="Jones, Mar del Plata Buenos Aires AR",
                time="23:55",
                price_min=10000.0,
                ticket_url=(
                    f"https://www.passline.com/eventos/"
                    f"martes-{day}1-jones-perro-negro"
                ),
            )
            for day in ("05", "12", "26")
        ]
        perro_negro_agenda = make_event(
            "quehacemos",
            "MARTES 05/1 JONES | PERRO NEGRO",
            "Mr. Jones",
            "2027-01-05",
            event_id="81016",
            occurrences=["2027-01-05"],
            venue_raw="Mr. Jones",
            price_min=10000.0,
        )
        x_pulem = make_event(
            "quehacemos",
            "MARTES 05/1 JONES X PULEM",
            "Mr. Jones",
            "2027-01-05",
            event_id="84749",
            occurrences=["2027-01-05"],
            venue_raw="Mr. Jones",
            price_min=10000.0,
            ticket_url="https://www.passline.com/eventos/martes-051-jones-x-pulem",
        )
        clusters = cluster_events(perro_negro + [perro_negro_agenda, x_pulem])
        refs = {member["source_event_id"] for cluster in clusters for member in cluster["events"]}
        assert "84749" not in refs, cluster_refs(clusters)

    def test_franky_rizardo_is_not_the_mute_listing(self):
        # S3: "Franky Rizardo" (municipal) and the venue's own listing row
        # ("EL @ Mute Mar Del Plata") share the room and the night; the
        # listing names no show, so there is no brand to join on.
        franky = make_event(
            "municipal",
            "Franky Rizardo",
            "Mute",
            "2027-01-03",
            event_id="49900",
            occurrences=["2027-01-03"],
            venue_raw="Mute, Paseo Costanero Sur Presidente Illia",
        )
        listing = make_event(
            "dogma",
            "EL @ Mute Mar Del Plata",
            "Mute Club de Mar",
            "2027-01-03",
            event_id="V52KVWGuKKEc",
            occurrences=["2027-01-03"],
            venue_raw="Ruta Provincial 11, Mar del Plata",
            time="18:00",
        )
        assert cluster_events([franky, listing]) == []

    def test_seven_auras_is_one_card_per_night(self):
        # S3: 7 Auras plays five nights. The same title on two of them is not
        # one card: the rules never cross a night.
        rows = []
        for index, day in enumerate(("25", "26")):
            rows.append(
                make_event(
                    "venti",
                    f"7 Auras - Flavio Mendoza | {day}-12 - Arena Mardel Plata",
                    "Arena Mardel Plata",
                    f"2026-12-{day}",
                    event_id=f"1214{index}",
                    occurrences=[f"2026-12-{day}"],
                    time="21:30",
                )
            )
            rows.append(
                make_event(
                    "elevenflow",
                    "7 Auras",
                    "Arena Mardel Plata",
                    f"2026-12-{day}",
                    event_id=f"7-auras-202612{day}",
                    occurrences=[f"2026-12-{day}"],
                    time="21:30",
                    price_min=80000.0,
                )
            )
        clusters = cluster_events(rows)
        assert sorted(cluster["dates"] for cluster in clusters) == [
            ["2026-12-25"],
            ["2026-12-26"],
        ]
