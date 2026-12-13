# Snapshots de data/ fuera del repo

Objective: dejar de versionar los snapshots que genera el pipeline, para que cada cambio de código entre solo en una revisión nativa y los tests dejen de depender de datos que envejecen.
Branch: `chore/data-fuera-del-repo` (apilada sobre `fix/duplicados-integral` @ `783ecba`). Delivery: work-unit commits; push/PR los decide el usuario.
Test runner: `.venv/bin/python -m pytest tests/ -q`.

## Specs

- **S1**: Decisión del usuario (verbatim): "B · Sacar los snapshots de data/ del repo" y luego "B ahora". Dejan de estar en git exactamente `data/events_normalized.json`, `data/events_deduped.json`, `data/last_run.json` y `data/dogma_index.json`. `data/venues.json` (registro curado) y `data/social_post_checks.json` (lo commitea CI) siguen versionados. Prohibido ignorar `data/*.json`.
- **S2**: Los tests dejan de leer `data/`: una copia congelada del corpus actual en `tests/fixtures/snapshot/` con un `ANCHOR` de fecha fijo dentro del corpus; se elimina `_anchor_today()` (único `date.today()` de la suite) y las fechas fijas viejas (T3/T4/T7, editorial, wave2/wave3) pasan al ancla. Los tests que validan los datos reales (`test_real_snapshot_smoke`, `test_snapshot_has_no_duplicate_rows`) siguen leyendo `data/` y se saltean si no existe. Meta: la suite completa en verde, sin las 16 fallas de calendario.
- **S3**: CI sigue publicando todos los días: `deploy.yml` y `social-verdicts.yml` restauran y guardan con caché `data/raw/`, `data/dogma_index.json`, `data/events_normalized.json` y `data/last_run.json` antes y después del pipeline (respaldo de fuentes caídas, guard de achicamiento e índice incremental de Dogma), y el paso de build no corre si el pipeline no produjo datos.
- **S4**: README, `docs/fuentes.md` y los docstrings de `run_pipeline.py` describen la caché en vez del snapshot commiteado; `python -m verify` documenta que necesita una corrida previa.

## Tasks

- **T1** Fixture congelado, tests al ancla, `.gitignore` y docs. Route: writer. Spec: S1, S2, S4. Commit: —
- **T2** Caché del pipeline y guard del build en los workflows. Route: writer. Spec: S3. Risk: item 5 (CI/deploy). Commit: —
- **T3** `git rm --cached` de los cuatro snapshots (parent) después de T1 y T2, verificación independiente. Spec: S1-S4. Commit: —

## Log

- **L1** Pedido: tras la revisión trabada de `fix/duplicados-integral` (`lens_context_budget_exceeded`: ~26.000 de 28.800 líneas eran snapshots), el usuario preguntó "porque no se revisa todo siempre? El flujo de RDD tiene mucha fricción", pidió que le explicara mejor las opciones y eligió "B ahora".
- **L2** Mapeo (explorer): `venues.json` es obligatorio y `social_post_checks.json` lo escribe CI; `dogma_index.json` es caché pura; `events_normalized.json` alimenta el respaldo de fuentes caídas en CI (`run_pipeline._previous_events`) y las semillas de Dogma; `last_run.json` alimenta el guard de achicamiento; `deploy.yml` corre el build sin guard tras un pipeline `continue-on-error`. Las fallas "de calendario" son en su mayoría por corpus que avanza contra fechas fijas.
- **L3** (writer) T1 hecho. Corpus actual congelado byte a byte en `tests/fixtures/snapshot/` (commit `783ecba`, corrida `2026-12-13T17:59:00+00:00`) con `ANCHOR = date(2026, 12, 13)`: es el día en que terminó la corrida y una noche real del corpus (11 filas, 12 destacados). El 12-14 que sugirió el explorer se descartó porque esa noche tiene 2 filas, debajo de `RAIL_MIN_EVENTS`, y el riel «Esta noche» desaparecía. `tests/snapshot_fixture.py` arma el `data/` de la sesión con las tres copias más `venues.json`/`social_post_checks.json` versionados; se eliminó `_anchor_today()` y T3/T4/T7, editorial y wave2/wave3 construyen al ancla. Las dos verificaciones de datos reales siguen leyendo `data/` y se saltean sin `events_deduped.json`. `.gitignore` suma los cuatro archivos; docs en README, `docs/fuentes.md` §9 y docstrings de `run_pipeline.py`. Suite completa en verde (1445 passed) y verde sin los snapshots de `data/` (1443 passed, 2 skipped).
