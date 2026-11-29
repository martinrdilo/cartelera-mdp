# Agenda más arriba, flyers que cargan y recuadros con nombre

Objetivo: tres ajustes pedidos tras probar la rama `feat/filtros-agenda`.
Rama: `feat/agenda-liviana` (desde `feat/filtros-agenda` f577d8f, sin push) · Runner: `.venv/bin/python -m pytest tests/ -q`
Fuentes: `build_site.py` (HTML), `site_assets/style.css`, `site_assets/app.js`, `tests/`. `site/` es salida generada. Tokens: `design/system.md`.

## Specs

- **S1 — Agenda más arriba.** "La agenda quedo muy abajo. ¿porqué hay tantas filas que muestran enventos? no podes reducir la cantidad de filas para que la agenda no quede tan abajo?" Medido: la agenda arranca a ~3.930 px (1440 px de ancho) porque hay 5 rieles de ~570 px. Decisión: quedan 3 rieles — "Esta noche", "Gratis" y "Grandes shows de verano". Se quitan "Este finde" (repite la vista por defecto de la agenda y el atajo "Ir directo") y "En <sala>" (arbitrario). Además las tarjetas de riel pasan a 6 por vista (hoy 5) para que cada riel sea más bajo. Objetivo: la agenda empieza por encima de ~2.400 px a 1440 px; medirlo y reportarlo. Se conservan: "Ver todos", flechas, scroll-snap, mínimo de 3 eventos por riel, los destacados.
- **S2 — Flyers que no cargan.** "Hay algunos eventos que si tienen imagenes pero sin embargo no se cargan, como este: "Luciano Pereyra - Tour te sigo amando"". Causa verificada: `puntomardelplata.com` (22 flyers) responde 403 cuando el navegador envía un `Referer` de otro sitio y 200 sin él. Solución: `referrerpolicy="no-referrer"` en TODAS las `<img>` de eventos (filas, rieles, slides y su fondo difuminado), incluidas las que crea `app.js`. Sin tocar los enlaces salientes (que conserven su referer). 5 URLs dan 404 de verdad (passline, turismomardelplata): esas siguen cayendo al recuadro de respaldo.
- **S3 — Recuadro sin flyer con el nombre del evento.** "En los eventos que no haya imágenes, tratemos de poner el nombre del evento en la recuadro del evento. En la agenda es mas dificil porque la imagen es mas chica. Pero eso de mostras las iniciales o solo 2 letras no me gusta. No se entiende qué es." El recuadro sin imagen muestra el título (`display_title`) en vez de las iniciales, en las tarjetas de riel, el slide del hero y la miniatura de la agenda (64×80). Texto con salto de palabra y recorte con puntos suspensivos (`line-clamp`) sin desbordar; en la agenda se mantiene el tamaño de la miniatura y la tipografía no baja de 0.68rem. Se conserva el color por sala (`t0–t3`). El mismo resultado cuando la imagen falla en el navegador (`onerror` en `app.js`). Se elimina `initials()` y `data-initials` si quedan sin uso.
- **S4 — Compatibilidad.** Se conservan el filtrado, los conteos, la accesibilidad (los recuadros siguen `aria-hidden`; el título ya está al lado), `loading="lazy"`, sin scroll horizontal a 390 px, build sin red y solo stdlib.

## Tasks

- T1 — Rieles 5→3 y 6 por vista. `S1` · hecho · 89f6e9c (agenda a 2.555 px; objetivo ~2.400 no alcanzado)
- T2 — `referrerpolicy="no-referrer"` en todas las imágenes de eventos. `S2` · hecho · 89f6e9c
- T3 — Recuadro con el nombre del evento. `S3` · hecho · 89f6e9c

## Log

- L1 (2026-11-29, pedido): "Bien, me gusta. Me gustaria seguir cambiando algunas cosas. - La agenda quedo muy abajo. ¿porqué hay tantas filas que muestran enventos? no podes reducir la cantidad de filas para que la agenda no quede tan abajo? - Hay algunos eventos que si tienen imagenes pero sin embargo no se cargan, como este: "Luciano Pereyra - Tour te sigo amando" - En los eventos que no haya imágenes, tratemos de poner el nombre del evento en la recuadro del evento. En la agenda es mas dificil porque la imagen es mas chica. Pero eso de mostras las iniciales o solo 2 letras no me gusta. No se entiende qué es."
- L2: medición tras T1: la agenda arranca a 2.555 px (antes 3.932). Siguiente paso posible si se quiere más: 7 tarjetas por vista y menos separación entre rieles (~2.390), o quitar otro riel.
