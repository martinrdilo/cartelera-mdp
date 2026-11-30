# Pipeline resiliente y punto sin API

Objetivo: que una fuente caída no congele el sitio, y volver a leer la agenda de puntomardelplata.com sin usar su API cerrada.
Rama: `fix/pipeline-fuentes` (desde `main` d6000a6) · Runner: `.venv/bin/python -m pytest tests/ -q`
Fuentes: `run_pipeline.py`, `collectors/punto.py`, `tests/`. Build sin red salvo los collectors.

## Specs

- **S1 — Una fuente caída no aborta el run.** Hoy `run_pipeline.py:162-170` aborta y devuelve 1 si cualquier colector falla, antes de escribir nada; por eso el deploy del 28/11 (clubtri, SSL) y los del 28/11 23:05 y 29/11 (punto, 403) publicaron el snapshot del 19/11. Nuevo comportamiento: si un colector falla en la recolección, se reutilizan sus últimos datos crudos buenos (`data/raw/<source>.json`), se normalizan y el run sigue. Cada módulo declara sus fuentes (`SOURCE`, o `SOURCES` como `muchticket`). Si no hay datos previos de esa fuente, se registra el error y el run sigue con las demás; si al final no queda ninguna fuente con datos, exit 1 sin sobrescribir. Si falla la **normalización** de un módulo (bug de parser, no caída de red) se aborta como hoy.
- **S2 — Evidencia y reporte del estado por fuente.** Se sigue escribiendo `data/raw/<source>.error.json` con el error real. `data/last_run.json` agrega `stale_sources` y por fuente `"stale": true` cuando se usaron datos previos, para que el pie del sitio y los logs lo digan. El log imprime `[stale] <source>: usando datos previos (<error>)`. El snapshot publicado (`events_normalized.json`, `events_deduped.json`) conserva su forma.
- **S3 — Exit code del pipeline.** Sale 0 cuando se escribió el snapshot, aunque haya fuentes con datos previos, porque las demás fuentes sí se refrescan y el deploy debe publicar. Sale 1 solo si no hay nada publicable.
- **S4 — punto sin la API.** `puntomardelplata.com` cerró `/api/*` con un token emitido por la página (`403 "Los datos de puntomardelplata.com son para usar en el sitio."`) y su `robots.txt` declara `Disallow: /api/`: no se elude. El colector pasa a leer el HTML público: el listado `/actividades` (paginado con `?pagina=N`, SSR, tarjetas `<a href="/actividades/<slug>-<id>" class="card">` con `<span class="date">`, `<h3>` y `<img>`) para descubrir eventos, y el detalle de cada uno (`<script id="schema-event">` JSON-LD) para fechas, hora, sala, precio y ticketera, exactamente el mismo bloque que `parse_detail` ya consume. Se mantiene el filtro de categoría que daba `categoria=1` (la tarjeta publica su categoría) y el pacing ~1 req/s.
- **S5 — Mismo contrato de datos.** El raw de `punto` conserva el shape que consume `normalize()` (`titulo`, `desde`, `hasta`, `horaInicio`, `lugar`, `locacionNombre`, `foto`, `codigo`, `slug`, `detail`) o se adapta `normalize()` a las claves nuevas; los campos del evento no cambian (`source_event_id`, `title`, `venue_*`, `date_start`/`date_end`, `occurrences`, `time`, `is_free`, precios, `ticket_url`, `seller`, `image_url`, `raw_url`). Se conservan la deduplicación, `enrich_occurrences`, el registro de salas y el `last_run.json`.
- **S6 — Compatibilidad.** Se mantienen `loading="lazy"`, sin red en tests (fixtures locales), y setup sin dependencias nuevas.

## Tasks

- T1 — Resiliencia por fuente en `run_pipeline.py`, estado en `last_run.json`, logs y tests. `S1 S2 S3` · hecho · 0873df3
- T2 — Colector de `punto` por HTML + JSON-LD, fixtures y tests. `S4 S5` · hecho · 0873df3
- T3 — Verificación: correr el pipeline real, confirmar que `punto` recolecta y que una fuente caída no borra el resto. `S1–S6` · hecho · 0873df3 (pipeline real: 352 eventos únicos, punto 72/72, ninguna fuente atrasada, 4m25s)

## Log

- L1 (2026-11-29, pedido): "si por favor, investiga que pasó." → causa: la API de puntomardelplata exige el header `X-Punto` que emite la página y su robots.txt prohíbe `/api/`; `run_pipeline.py` aborta todo si falla una fuente, y el deploy del 28/11 ya había fallado por clubtri (SSL). Sitio publicado con datos del 19/11/2026.
- L2 (2026-11-29, decisión): "Arreglar la resiliencia por fuente" + "Pasar a leer el HTML público".
- L3: corrida real del pipeline: 599 registros crudos, 597 eventos, 352 únicos (antes 324), `punto` 72 eventos, `stale_sources` vacío, 4m25s. Snapshot y tests de aceptación actualizados al run.
- L4: revisión nativa detenida por el proveedor (`native_stop_required`, causas R3-002/R4-001 con causalidad desconocida). Se corrigieron igual los hallazgos reales del informe: el rango "2 sep - 30 nov" caía en 2027 (ahora el fin ancla el año), un run con todas las fuentes vacías ya no sobrescribe el snapshot, y `MAX_RETRIES` pasó a `MAX_ATTEMPTS` con la documentación de códigos de salida alineada.
- L5: revisión nativa aprobada (lineage review-178a18fc31f54b4c) tras corregir los dos hallazgos bloqueantes: el guard de publicación miraba los registros crudos y un colector con registros sin fecha podía publicar un snapshot vacío; ahora mira los eventos normalizados. El START anterior había fallado por presupuesto de contexto, así que el snapshot de datos quedó en un commit aparte (los datos son un artefacto generado).
- L6: quedaron como follow-up los avisos no bloqueantes: fallback de fecha de un día ("24 oct" visto en noviembre pasa a 2027), `has_next` cuenta también el enlace "Anterior", el fallback de la tarjeta no aporta fin/hora cuando el detalle viene parcial, el listado no reintenta ante 429 y la documentación de códigos de salida menciona un caso de más.
- L7: el deploy de la PR #13 publicó 337 únicos, pero `punto` volvió a fallar (403) desde las IPs de GitHub Actions y sus eventos se perdieron: `data/raw/` no se versiona, así que el respaldo por crudo nunca aplica en CI. Se agregó el respaldo por eventos del snapshot, con dos correcciones de la revisión: una caída total (todos los colectores fallan) sigue siendo exit 1 sin sobrescribir, y el estado stale/failed se decide por fuente, no por módulo.
- L8: el respaldo suma los eventos recuperados en vez de reemplazar la lista del módulo; si ninguna fuente se refrescó, publica igual los últimos datos buenos y sale 1 para que el run de CI se vea rojo.
- L9: el validador rechazó que una caída total saliera con error si publicaba datos recuperados: se adoptó como publicación degradada exitosa (exit 0), con el aviso en el log y en `stale_sources`.
