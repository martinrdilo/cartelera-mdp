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
- T2 — Fila "Grandes shows de la temporada" con filtro `big` en cliente, sin fila Gratis, encabezado y docs. `S5 S6 S7` · pendiente

## Log

- L1 (2026-11-30, pedido): "la verdad, no me gusta que hayan quedado las filas "gratis" y "Grandes shows de verano" como las unicas filas con imagenes. Son muy poco relevantes. En que se basa "Grandes shows de verano" para elegir esos show? Y lo mismo me pregunto con el slide de destacados... En que se basa para elegir esos show y no otros? Porponeme  un rediseño para eso."
- L2 (2026-11-30): propuesta del agente (tiers de sala, puntaje de relevancia, editorial.json, Gratis como chip). Respuesta: "dale, hacelo." Se toman las recomendaciones del agente en las tres decisiones abiertas. No se reintroduce "Este finde"/"Esta semana" por la decisión previa de agenda-liviana S1.
- L3: T1 = 4c49c9e (468 líneas, ~84 son el JSON de salas: pasa el corte de ~400). Destacados con el snapshot del 30/11: Luciano Pereyra, Cruzando el Charco (Arena), Iván Noble, Skay, Liliana Felipe, Banda Sinfónica, Dennis Chambers, Perfume Casino. Corte del slice: T1 solo; T2 en commit aparte.
- L4: decisión de T2: `hide` saca el evento de las filas, pero "Ver todos" de Grandes puede mostrarlo en la agenda (hide no toca la agenda, S4). Es la única excepción a "Ver todos = lo que muestra la fila".
