"""Source precedence and display tables for the site and the pipeline.

These tables decide four separate things, and they are the one place to edit
when a source is added or retired:

* **Field precedence.** `SOURCE_ORDER` ranks sources when a dedupe cluster holds
  more than one member: seller sources win over agendas for event-level fields
  (title, price, `ticket_url`, image), and the local agendas outrank the
  municipal tourism agenda.
* **Pointer sources.** Dogma never sells: its ficha only reveals the seller page,
  so it ranks last, its own ficha is never a buy link (`POINTER_TICKET_HOSTS`)
  and it never names a seller (`POINTER_SOURCES`).
* **What the visitor sees.** `AGGREGATOR_SOURCES` holds the competitor agendas:
  they still feed discovery, event fields and the external buy link they point
  at, but they are never shown or linked as the «Fuente». `AGGREGATOR_HOSTS`
  marks the pages those agendas own, and `PRIMARY_SOURCE_LABELS` names the
  upstream listings their fichas point at: the site links that original for a
  thin event («Ver en Bandsintown»), and only links it — the page is never
  read. `SOURCE_LABELS` maps a source id to the name the site prints.
* **What counts as evidence.** `NO_RELEVANCE_SOURCES` lists the discovery-only
  agendas —the competitor ones plus the municipal tourism agenda—: being there
  is how a show is found, not proof that the city cares, so they add no
  cross-listing points to the relevance score. The municipal agenda is not a
  competitor and stays eligible as the «Fuente».

The tables live here rather than in `build_site.py` so that adding a source does
not touch that 2.500-line module, which is too large to fit in the native
reviewer's context. `build_site.py` re-exports every name, so `build_site.
SOURCE_ORDER` and friends keep working for the pipeline, the coverage report,
`verify` and the tests.
"""

# Seller sources win over agendas for event-level fields. The local agendas
# outrank the municipal tourism agenda.
SELLER_SOURCES = (
    "articket",
    "cultutickets",
    "clubtri",
    "venti",
    "ticketek",
    "bombo",
    "tuentrada",
    "passline",
    "chauvin",
    "ccave",
    "flashpass",
)
SOURCE_ORDER = SELLER_SOURCES + (
    "auditorium",
    "colon",
    "arena",
    "cualpinta",
    "elevenflow",
    "quehacemos",
    "municipal",
    # Last: a pointer source never beats a real value for any field.
    "dogma",
)
# Competitor agendas: they still feed discovery and event fields (and the buy
# link they point at), but they are never shown or linked as the Fuente.
# A pointer source's own ficha is never a buy link: it only reveals the
# seller page, which the merged event carries anyway.
POINTER_TICKET_HOSTS = ("getdogma.app",)
# Sources that never sell, so they never name a seller either.
POINTER_SOURCES = ("dogma",)
# The name a pointer source's ficha carries as a "seller" in other agendas.
POINTER_SELLER_NAMES = ("dogma",)
AGGREGATOR_SOURCES = (
    "cualpinta",
    "elevenflow",
    "quehacemos",
    # Dogma never sells: its fichas only point at the real seller.
    "dogma",
)
# A competitor's own domain: its ficha is the competitor's page, not the
# primary source of the show, so it is never linked as one either. A pointer
# source's ficha is excluded by `POINTER_TICKET_HOSTS`.
AGGREGATOR_HOSTS = (
    "cualpinta.com",
    "elevenflow.app",
    "elevenflow.com",
    "quehacemos.com.ar",
)
# Primary listing a competitor's ficha points at, for the thin events that have
# no other link. The site only links it («Ver en Bandsintown»); it never reads
# the page (see fuentes-sin-link.md, S3). A host outside this map prints as its
# host, and whatever host it is, the competitor that revealed it is never
# named.
PRIMARY_SOURCE_LABELS = {
    "bandsintown.com": "Bandsintown",
    "allmusicparties.com": "AllMusicParties",
    "allaccess.com.ar": "AllAccess",
    "alternativateatral.com": "AlternativaTeatral",
    "planout.ar": "Planout",
}
# Ranking is about the show, not about who found it: the competitor agendas and
# the municipal tourism agenda only discover shows, so `relevance()` gives them
# no cross-listing points. Municipal is not a competitor: unlike the others it
# keeps being eligible as the «Fuente».
NO_RELEVANCE_SOURCES = AGGREGATOR_SOURCES + ("municipal",)

SOURCE_LABELS = {
    "municipal": "Municipal",
    "articket": "Articket",
    "cultutickets": "CultuTickets",
    "clubtri": "Club TRI",
    "venti": "Venti",
    "ticketek": "Ticketek",
    "bombo": "Bombo",
    "auditorium": "Auditorium",
    "colon": "Teatro Colón",
    "arena": "Arena Mar del Plata",
    "tuentrada": "TuEntrada",
    "cualpinta": "Cual Pinta",
    "elevenflow": "Eleven Flow",
    "passline": "Passline",
    "quehacemos": "Qué Hacemos",
    "chauvin": "Chauvin",
    "ccave": "CCAVE",
    "flashpass": "Flashpass",
    "dogma": "Dogma",
}
