# Portada por relevancia: destacados y "Grandes shows" con criterio

Objetivo: que los Destacados y la fila de grandes shows elijan por relevancia real (tamaño de sala, cuántas fuentes lo publican, precio relativo, funciones) en vez de "tiene flyer y link". Gratis deja de ser fila con afiches.
Rama: `feat/portada-relevancia` (desde `main` cb302b6) · Runner: `.venv/bin/python -m pytest tests/ -q`

## Specs

- **S1 — Tamaño de sala.** `data/venues.json` admite `"tier": "grande" | "media"` por sala (sin campo = chica). Clasificación inicial propuesta por el agente, para que el usuario la corrija.
- **S2 — Puntaje de relevancia.** Una sola función: sala grande +40, media +15; +8 por cada fuente extra que publica el evento (tope 24); precio ≥ p90 del catálogo +20, ≥ p75 +12, ≥ p50 +5; más de una función +8. Flyer y link de entradas no suman puntos.
- **S3 — Destacados.** Próximos 10 días, solo con flyer, ordenados por relevancia (desempate: fecha, hora, título), uno por sala. "En que se basa para elegir esos show y no otros?"
- **S4 — Editorial manual.** `data/editorial.json` opcional con `pin` y `hide` (slugs). `pin` entra primero en Destacados; `hide` sale de Destacados y de las filas (no de la agenda). Slugs inexistentes se informan en el resumen del build.
- **S5 — Grandes shows de la temporada.** Reemplaza a "Grandes shows de verano" ("En que se basa "Grandes shows de verano" para elegir esos show?"): eventos posteriores a este finde que son "grandes" (flyer, link de entradas, pagos, y sala grande o relevancia ≥ 40), ordenados por relevancia, tope 12. "Ver todos" muestra exactamente ese conjunto en la agenda (filtro `big` + desde la primera fecha).
- **S6 — Gratis fuera de la portada.** "no me gusta que hayan quedado las filas "gratis" y "Grandes shows de verano" como las unicas filas con imagenes. Son muy poco relevantes." Se quita la fila Gratis y su ancla del encabezado; Gratis sigue como chip de la agenda. El ancla "Verano" pasa a "Grandes".
- **S7 — Compatibilidad.** "Esta noche" sin cambios; no vuelve "Este finde" (decisión de `agenda-liviana.md` S1). Se conservan filtros, conteos, accesibilidad y build sin red, solo stdlib.

## Tasks

- T1 — Tiers de sala, `relevance()`, Destacados por relevancia y `editorial.json`. `S1 S2 S3 S4` · hecho · 4c49c9e
- T2 — Fila "Grandes shows de la temporada" con filtro `big` en cliente, sin fila Gratis, encabezado y docs. `S5 S6 S7` · hecho · b7220b7

## Log

- L1 (2026-11-30, pedido): "la verdad, no me gusta que hayan quedado las filas "gratis" y "Grandes shows de verano" como las unicas filas con imagenes. Son muy poco relevantes. En que se basa "Grandes shows de verano" para elegir esos show? Y lo mismo me pregunto con el slide de destacados... En que se basa para elegir esos show y no otros? Porponeme  un rediseño para eso."
- L2 (2026-11-30): propuesta del agente (tiers de sala, puntaje de relevancia, editorial.json, Gratis como chip). Respuesta: "dale, hacelo." Se toman las recomendaciones del agente en las tres decisiones abiertas. No se reintroduce "Este finde"/"Esta semana" por la decisión previa de agenda-liviana S1.
- L3: T1 = 4c49c9e (468 líneas, ~84 son el JSON de salas: pasa el corte de ~400). Destacados con el snapshot del 30/11: Luciano Pereyra, Cruzando el Charco (Arena), Iván Noble, Skay, Liliana Felipe, Banda Sinfónica, Dennis Chambers, Perfume Casino. Corte del slice: T1 solo; T2 en commit aparte.
- L4: decisión de T2: `hide` saca el evento de las filas, pero "Ver todos" de Grandes puede mostrarlo en la agenda (hide no toca la agenda, S4). Es la única excepción a "Ver todos = lo que muestra la fila".
- L5 (2026-11-30, T2): "Grandes shows de la temporada" reemplaza al riel de Verano. `is_big(event, cutoffs)` = afiche + link de entradas + pago + (sala grande o `relevance` ≥ `BIG_RELEVANCE` = 40); candidatos posteriores al finde, ordenados por relevancia (desempate fecha, hora, título), tope 12 y subtítulo con el total de candidatos y el mes del primero. "Ver todos" pide `big` + `from:<primera fecha de todos los candidatos>` (no solo de las 12 tarjetas) y cada fila de la agenda publica `data-big`. Se va la fila Gratis (sigue como chip) y el ancla "Verano" pasa a "Grandes"; el filtro `flyer`, que solo alimentaba Verano, se elimina de filas, `filter.js` y `app.js`. `hide` saca al evento de ambos rieles (L4). Build con `--today 2026-11-30`: el encabezado queda Agenda/Salas/Grandes y se renderiza solo Grandes (62 shows · desde Diciembre 2026 · entradas a la venta; primeras tarjetas Solomun, Camelphat, Volkoder & Son of Son, Argy, Seru Girán por Lebón y Aznar, No Te Va Gustar, Miss Monique at Mute). 1014 tests en verde.
- L6 (2026-11-30, revisión del padre): con el snapshot real, Mute Club ocupaba 7 de 12 tarjetas de Grandes. Se agrega `spread_by_venue` (máximo 2 por sala en la primera pasada, relleno después) con su test. Fila resultante: Solomun, Camelphat, Seru Girán, No Te Va Gustar, The Police Men, Ian Lucas, Loco Dice, Los Abuelos de la Nada, Flor Bertotti… Verificado en el navegador: "Ver todos" deja 62 eventos ("Desde el 7/12 · Grandes shows"), nav Agenda/Salas/Grandes. Suite: 1015 passed.
- L7 (2026-11-30): revisión nativa aprobada (review-15aec4f27437c4f5, lentes readability+reliability). Hallazgos informativos atendidos: R2-001 (bandas de precio en un solo orden), R2-003 (README documenta la excepción de hide), R3-001 (test de build con pin/hide reales). R2-002 (defaults de big_slugs) queda como seguimiento.
- L8 (2026-12-02, pedido): "quiero que pongamos mas cantidad de shows en destacados y en grandes show de la temporada". Elegido: destacados 8→12 (`FEATURED_LIMIT`), Grandes 12→24 (`GRANDES_LIMIT` nuevo; "Esta noche" sigue con `RAIL_LIMIT` = 12). Suite 1016 passed.
