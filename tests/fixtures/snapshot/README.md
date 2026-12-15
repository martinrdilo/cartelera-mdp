# Corpus congelado para los tests del sitio

Copia byte a byte de la corrida del pipeline que dejó el repo en `783ecba`
(`chore(data): snapshot final sin duplicados y cierre del documento`). No se
regenera a mano: si hace falta un corpus nuevo, se copia otra corrida y se
actualiza `ANCHOR` en `tests/snapshot_fixture.py`.

| Archivo | Origen |
|---|---|
| `events_normalized.json` | `data/events_normalized.json` de esa corrida |
| `events_deduped.json` | `data/events_deduped.json` de esa corrida |
| `last_run.json` | `data/last_run.json` de esa corrida |

- **Commit de origen:** `783ecba`
- **Corrida del pipeline:** `2026-12-13T17:59:00+00:00` (14:59 en Mar del Plata)
- **ANCHOR:** `2026-12-13` — el día en que terminó la corrida y una noche real
  del corpus (11 filas, 12 destacados), así que «Esta noche», el finde y el hero
  tienen datos.

`data/venues.json` y `data/social_post_checks.json` no se copian acá: están
versionados y `tests/snapshot_fixture.py` arma el directorio de datos de los
tests con estas tres copias y esos dos archivos.
