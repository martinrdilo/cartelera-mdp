# Calendario de eventos y Mis eventos

Objetivo: navegar los eventos de un mes por día, sin scroll infinito, y guardar a cuáles ir. De paso, la home se queda solo con Destacados.
Rama: `feat/calendario` (desde `main` @ e6ec2c3) · Runner: `.venv/bin/python -m pytest tests/ -q` · Diseño aprobado: `design/calendario-eventos/01-calendario.html` (local, fuera de git)

## Specs

- **S1 — Home sin filas.** "quiero sacar la fila de "grandes shows de la temporada". Que solamente queden los destacados del finde y la semana". Se van las dos filas (`r-grandes` y `r-noche`) y el link «Grandes» del menú; quedan Destacados y la agenda. Se borra el código que queda sin uso (render, JS, CSS y tests de las filas), no se oculta.
- **S2 — Página propia.** `calendario/index.html` generado por `build_site.py`, con URLs relativas (el sitio vive en el subdirectorio `/cartelera-mdp/`), su propio title, description, canonical y og. Mismo catálogo ya filtrado que la agenda. Un script propio; el payload no trae datos de la red.
- **S3 — Calendario.** "poder tocar un día y ver o que se desplieguen todos los eventos que hay en ese día" y "tocar dentro de ese evento y que sea ahora una ventana que muestre los detalles". Comportamiento del diseño aprobado: mes que empieza en lunes, contador por día, anterior/siguiente/Hoy, panel del día con flechas, día vacío con salto al día con eventos más cercano, ventana de detalle con afiche real, otras fechas, compra, cómo llegar, compartir y anterior/siguiente. Todos los meses con eventos son navegables.
- **S4 — Todas las fechas.** Un evento aparece en cada una de sus fechas (`dates`), no solo en la primera.
- **S5 — Filtros.** Gratis, Grandes shows y búsqueda por artista, show o sala actualizan los contadores y el panel; «Limpiar filtros» visible.
- **S6 — Estrella exigente.** La estrella de gran show y el filtro Grandes shows exigen sala `tier: "grande"`, que no sea un show menor (`is_minor`) y precio en el cuarto más caro del catálogo o sin publicar. (Solo con la sala, 26 de 31 días de enero tenían estrella.)
- **S7 — Arranque y link a un día.** Sin parámetros abre hoy (fecha de Mar del Plata, no la del build si quedó vieja); el hash `#dia=YYYY-MM-DD` abre ese día y se actualiza al navegar; atrás del navegador funciona. Un hash inválido cae en hoy.
- **S8 — Accesos.** Menú: «Agenda · Calendario · Salas». Atajo de la home, primero y destacado: «Elegí un día». En la agenda, control «Lista / Calendario» que lleva a la página (y vuelve). En pantallas donde el menú se oculta (≤980px), barra fija abajo: Inicio, Agenda, Calendario, en home y calendario, sin tapar contenido ni la planilla de filtros.
- **S9 — Mis eventos.** "no le llamaría "mi verano". Le llamaría "mis eventos"". Se guarda por evento y fecha en el navegador (`localStorage`, con respaldo en memoria). Corazón en el panel y en el detalle, marca en el día, vista ordenada por fecha con aviso cuando hay dos o más el mismo día, los pasados aparte, estado vacío que explica cómo guardar. Acceso en el menú (a la derecha, con número solo si hay guardados) y en la barra del celular. Un guardado que ya no está en el catálogo no se pierde en silencio.
- **S10 — Sin temporada ni ciudad.** "podría querer hacerlo durante todo el año. O pensando que el día de mañana no sólo pueda tener eventos de mar del plata". Los textos de la interfaz del calendario y de Mis eventos no dicen verano ni Mar del Plata (marca, title y metadatos sí pueden).
- **S11 — Accesible y sin JavaScript.** Teclado (flechas en la grilla, Escape cierra), foco visible y devuelto, nombres completos por día, `prefers-reduced-motion`; sin JS la página ofrece el link a la agenda.

## Tasks

- T1 — Home sin filas. `S1` · hecho · 8171b3f
- T2 — Página del calendario y accesos. `S2-S8 S10 S11` · hecho · 2409e20 + cad1655
- T3 — Mis eventos. `S9-S11` · hecho · 7390871
- T4 — Integración: build real, navegador compu/celular, README. hecho

## Log

- L1 (pedido): "una especie de calendario interactivo en el cual fácilmente yo pueda poder ver por día que eventos hay sin tener que estar scrolleando en una página infinita [...] poder tocar un día y ver o que se desplieguen todos los eventos que hay en ese día y poder verlos fácilmente digamos tocar dentro de de ese evento y que sea ahora una ventana que muestre los detalles [...] quiero planificar a cuáles puedo ir qué días"
- L2: "me parece bien! Pero no le llamaría "mi verano". Le llamaría "mis eventos". los estas acostando a qué sólo sea de la temporada pero podría querer hacerlo durante todo el año. O pensando que el día de mañana no sólo pueda tener eventos de mar del plata en el sitio."
- L3 (aprobación de accesos, página propia y arranque en hoy): "dale, me parece bien. Ademas, quiero sacar la fila de "grandes shows de la temporada". Que solamente queden los destacados del finde y la semana"
- L4 (interpretación): «solamente queden los destacados» saca también «Esta noche»; el calendario abre en hoy y cubre ese uso.
- L5 (T2): S6 medida con datos reales: solo sala grande dejaba 26 de 31 días de enero con estrella; con show no menor y precio ≥ p75 o desconocido quedan 11. Un día pasado sin catálogo no dice «0 eventos». `data/venues.json` y `verify/*` cambiaron por otro trabajo simultáneo: fuera de estos commits.
- L6 (T3): el slug de un evento lleva su primera fecha futura, así que cambia cuando pasa una función (4 shows de enero). Un guardado se reengancha por título + sala + fecha; probado con un build al 2027-01-10. Los pasados no dicen «Ya no figura». En ≤980px el acceso a Mis eventos vive solo en la barra de abajo.
