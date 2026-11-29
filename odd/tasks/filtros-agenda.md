# Filtros de la agenda

Objetivo: llevar los filtros al diseño elegido `design/filtros-agenda/01-barra-en-la-agenda.html` (barra fija en la agenda) y unificar su comportamiento.
Rama: `feat/filtros-agenda` (desde `origin/main` ddef321) · Runner: `.venv/bin/python -m pytest tests/ -q`
Fuentes: `build_site.py` (HTML), `site_assets/style.css`, `site_assets/app.js`. `site/` es salida generada. Tokens: `design/system.md`.

## Specs

- **S1 — Destacados de altura fija.** "cuando vas recorriendo los disintos destacados, el slide se agranda. Me parece que es por la cantidad de caracteres del titulo del evento. Eso no puede pasar. Tienen que ser todos iguales."
- **S2 — Comportamiento uniforme.** Respuesta elegida: "Ninguno oculta nada; bajan a la agenda". Días, meses, Gratis, Con entrada online, salas y búsqueda solo filtran la agenda; ninguno oculta los destacados ni las filas ("Esta noche", "Este finde", "Gratis", etc.). Al aplicar cualquiera de esos controles por acción del usuario, la página lleva a la agenda (scroll al inicio de la agenda, respetando `prefers-reduced-motion`).
- **S3 — Barra fija en la agenda (artboard 01).** Los filtros se mudan del intro a la agenda, debajo del título "La agenda", en una barra fija (sticky bajo el encabezado) con dos filas con nombre:
  - **Cuándo**: control segmentado con las pestañas de día existentes (Finde, días del finde, Próx. finde) + **"Mes ▾"** (desplegable con los meses y sus cantidades; al elegir uno el botón muestra el mes y queda activo) + **Todo**; a la derecha el buscador de la agenda "Buscar artista, show o sala".
  - **Filtrar**: Gratis, Con entrada online y **"Sala: todas ▾"** (desplegable con buscador de salas, ordenadas por cantidad; al elegir una muestra "Sala: <nombre>"). A la derecha el contador "N eventos · <resumen>" y "Limpiar filtros" (solo con filtros activos).
  - La fila de meses separada de "La agenda" desaparece (los meses viven en "Mes ▾").
- **S4 — Atajos arriba.** En el intro, en lugar de la barra, una fila "Ir directo" con atajos que llevan a la agenda ya filtrada: Este finde (n), Próximo finde (n), Gratis (n).
- **S5 — Celular.** "Cuándo" queda visible con scroll horizontal; Gratis, entrada online y sala van en una hoja inferior abierta por "Filtros" con la cantidad de filtros activos, que confirma con "Ver N eventos". Sin scroll horizontal de página a 390 px; objetivos táctiles ≥ 44 px.
- **S6 — Compatibilidad.** Se conservan los contadores por pestaña, la persistencia de "entrada online", el salto automático a "Todo" cuando el día queda vacío, el hook de analítica, accesibilidad (aria-pressed/expanded, Escape cierra desplegables y devuelve el foco), la búsqueda del encabezado y los "Ver todos" de los rieles (que ahora llevan a la agenda filtrada sin ocultar nada).

## Tasks

- T1 — Altura fija del carrusel de destacados. `S1` · hecho · 4aaabd8
- T2 — Barra fija en la agenda, atajos, desplegables de mes y sala, comportamiento uniforme, celular, tests y docs. `S2–S6` · hecho · b0e29ce, 8f38566 (corrección de la revisión: conteo de meses y Salas del encabezado), 20dc57a (foco y altura de la barra)

## Log

- L1 (2026-11-29, pedido): "Algunas cosas que estoy notando al probar la app - parte de destacados, cuando vas recorriendo los disintos destacados, el slide se agranda. Me parece que es por la cantidad de caracteres del titulo del evento. Eso no puede pasar. Tienen que ser todos iguales. [...] - No me gusta mucho como quedó la parte de los filtros, la podemos rediseñar un poco? - ¿porque cuando presiono los filtros por sala, desaparecen los detacados y las filas que dicen "esta noche", "este finde", "gratis", "grandes eventos", y cuando presiono los filtros por dias no desaparecen (finde, sabado, domingo, prox finde) ? no entiendo el funcionamiento de esos botones?¿"
- L2: comportamiento elegido: "Ninguno oculta nada; bajan a la agenda". Rediseño: "Propuestas visuales primero". Diseño `design/filtros-agenda/` con 01-barra-en-la-agenda, 02-buscador-en-frase, 03-panel-cuando-que.
- L3: "vamos con la opcion 1. Es la que mas me gusta." → elegido 01-barra-en-la-agenda.html; 02 y 03 quedan como alternativas.
- L4: revisión nativa aprobada (lineage review-1b3afabad580eaa7) tras corregir R2-001 y R2-002; se resolvieron también las observaciones R2-003/R3-002 (altura al cambiar el tamaño) y R3-003 (foco tras elegir sala).
