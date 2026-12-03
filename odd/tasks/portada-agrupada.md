# Portada agrupada: un show por tarjeta, relevancia más fina y filtro por tipo

Objetivo: que un show con varias funciones no se repita en Destacados ni en las filas, que la relevancia penalice shows poco convocantes y que la agenda se pueda filtrar por tipo de espectáculo.
Rama: `feat/portada-agrupada` (desde 8351efb, ya en `origin/main`) · Runner: `.venv/bin/python -m pytest tests/ -q`

## Specs

- **S1 — Un show, una tarjeta.** "hay eventos que se siguen repitiendo" (ejemplo: "Ellas Son Tango." en Teatro Auditorium, Mié 6 y Vie 8, dos tarjetas iguales). Decisión: "Una tarjeta en filas/destacados" — agrupar por sala + título en Destacados y filas, con la próxima fecha y "+N fechas"; la agenda día por día sigue mostrando cada función en su día.
- **S2 — Funciones del show en la relevancia.** Las funciones agrupadas cuentan como "más de una función" (+8) en `relevance()`.
- **S3 — Heurística mejorada.** "Me parece que tenemos que buscar otra manera o mejorar la forma en que elegimos los destacados. Hay varios de esos eventos que no son muy relevantes. Lo mismo para "Grandes shows de la temporada"". Decisión: "Heurística mejorada" — penalizar tributos, homenajes, covers, talleres y residencias; menos peso al precio.
- **S4 — Filtro por tipo.** "¿Deberiamos agregar un filtro por genero musical? ¿hasta cuantos generos musicales agregamos, teniendo en cuenta que hoy existen muchos y musicos con muy variados estilos?" Decisión: "Tipo primero, géneros después" — filtro de agenda Música / Teatro / Humor / Danza / Infantil; los grupos musicales quedan para una etapa posterior.

## Tasks

- T1 — Agrupar funciones en Destacados y filas, "+N fechas", relevancia por show. `S1 S2` · hecho · 0bc89d1 + 96a20b3 (corrección R3-001)
- T2 — Penalizaciones y peso del precio en `relevance()`. `S3` · hecho · (commit T2)
- T3 — Clasificar tipo de espectáculo y chip/filtro en la agenda. `S4` · pendiente

## Log

- L1 (2026-12-02, pedido): "Varias cosas a mejorar que estoy observado: - hay eventos que se siguen repitiendo, te paso un ejemplo en imagen: [Image#1] - Me parece que tenemos que buscar otra manera o mejorar la forma en que elegimos los destacados. Hay varios de esos eventos que no son muy relevantes. Lo mismo para "Grandes shows de la temporada" - ¿Deberiamos agregar un filtro por genero musical? ¿hasta cuantos generos musicales agregamos, teniendo en cuenta que hoy existen muchos y musicos con muy variados estilos?"
- L2 (2026-12-02): diagnóstico del agente: `quehacemos` publica cada función como evento aparte (mismo título, sala y link de Plateanet); `collapse_exact_duplicates` solo une filas con una fecha compartida, así que cada función es una tarjeta y nunca suma los +8 de varias funciones. Decisiones del usuario: S1 una tarjeta en filas/destacados, S3 heurística mejorada, S4 tipo primero y géneros después.
- L3 (T1): `annotate_runs` marca en cada fila `run_dates` (todas las fechas de sala + título visible); `relevance()` usa esas fechas para los +8; `one_per_show` deja la primera fila de cada show en Destacados y Grandes (el subtítulo de Grandes cuenta shows); tarjetas y slide muestran «+N fechas». «Esta noche» no cambia (ya es una sola noche). Build real `--today 2026-12-02`: antes «Ellas Son Tango.» salía dos veces en Grandes, ahora una; destacados iguales. Suite 1028 passed.
- L4 (T2): `is_minor()` = título con tributo(s), tribute, homenaje(s), cover(s), candlelight, taller(es), workshop(s), masterclass, seminario(s), curso(s), karaoke u open mic (palabra entera sobre `normalize_key`), o residencia (≥ 4 fechas del show en sala chica). Un show menor resta 30 y no suma funciones, se ordena detrás de todos (`_relevance_key`) y nunca es grande. Bandas de precio p50/p75/p90 bajan de 5/12/20 a 3/6/10. Tests de relevancia viejos recalibrados a los nuevos puntajes. Build real: Grandes pasa de 62 a 46 candidatos y salen los Candlelight; «The Police Men» queda (su título no dice tributo: se saca con `hide`); Zambayonny (4 sábados en Ogham) cuenta como residencia. Suite 1039 passed.
