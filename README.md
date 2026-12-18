# cartelera-mdp — pipeline de extracción

Pipeline local que extrae eventos musicales reales de Mar del Plata desde 16 fuentes (agenda municipal EMTUR, Articket, CultuTickets, Club TRI, Venti, Ticketek, Bombo, Auditorium, Teatro Colón, TuEntrada, Cual Pinta, Eleven Flow, Passline, Qué Hacemos, Chauvin y CCAVE), los normaliza a un esquema común, expande los eventos multi-fecha y detecta duplicados entre fuentes usando un canónico de venues. Sirve para medir cobertura, calidad de datos y esfuerzo de dedupe antes de invertir en producto, y alimenta el sitio estático de la Fase 2 (`build_site.py`). Resultados: ver `REPORT.md`.

## Camino rápido

1. Crear entorno e instalar dependencias:

   ```bash
   uv venv .venv
   uv pip install --python .venv/bin/python -r requirements.txt
   ```

2. Correr los tests de lógica pura (venues, fechas, ocurrencias, dedupe, runner y sitio):

   ```bash
   .venv/bin/python -m pytest tests/ -q
   ```

3. Correr el pipeline completo (fetch real, ~1 req/s; tarda varios minutos porque Auditorium enriquece cada ficha con su detalle):

   ```bash
   .venv/bin/python run_pipeline.py
   ```

4. Revisar resultados: `data/events_normalized.json` (eventos con `occurrences`), `data/events_deduped.json` (clusters de duplicados con evidencia), `data/last_run.json` (resumen de la corrida) y `data/raw/<fuente>.json` (crudo por fuente).

## Corrida diaria

`scripts/daily.sh` corre el pipeline desde la raíz del repo y agrega la salida a `logs/daily.log` (crea `logs/` si falta). Sale con el código del pipeline: `0` cuando escribió el snapshot —aunque ninguna fuente se haya refrescado y todo venga de los últimos datos buenos (`[stale]` en el log, `stale_sources` en `data/last_run.json`)— y `1` cuando no hay nada publicable o cuando un `normalize()` falla, porque eso es un bug de parser y no una caída de red. La evidencia de cada fuente caída queda en `data/raw/<fuente>.error.json`. Los datos previos tampoco se versionan: son los que dejó la corrida anterior, en local en el mismo `data/` y en CI en su caché. Si el run no tiene los crudos previos, la fuente atrasada conserva los eventos que publicó esa corrida anterior (`data/events_normalized.json`).

El schedule no se instala solo; ejemplos:

- cron, todos los días 08:00:

  ```cron
  0 8 * * * /home/martin/workspace/cartelera-mdp/scripts/daily.sh
  ```

- systemd de usuario: `~/.config/systemd/user/cartelera-mdp.service` con `Type=oneshot` y `ExecStart=/home/martin/workspace/cartelera-mdp/scripts/daily.sh`, más un `cartelera-mdp.timer` con `OnCalendar=daily` y `systemctl --user enable --now cartelera-mdp.timer`.

## Web local

El sitio estático (Fase 2) se genera desde los datos del pipeline, sin red y solo con la stdlib:

```bash
.venv/bin/python build_site.py                      # escribe site/ (index.html + assets/ + favicon.svg)
.venv/bin/python build_site.py --today 2026-10-14   # fecha fija, para probar ventanas y filtros
python -m http.server -d site                       # http://localhost:8000
```

La página es una sola vista «Mar de noche»: rieles de intención arriba y la agenda completa por día debajo.

- **Solo música.** La cartelera publica únicamente eventos de música. El build descarta automáticamente todo evento cuyo tipo (`show_type`) sea no-música —`NON_MUSIC_TYPES`: `teatro`, `humor`, `danza` o `infantil`, por palabras del título o por categoría cruda `Teatro` de la fuente (comparada con `normalize_key`, cubre los `category.parent = Teatro` de Ticketek hoy y a futuro)—. `data/editorial.json` (versionado, `{"pin": [], "hide": [], "exclude": [...], "music": [...], "excludeTitles": [...]}`) tiene la revisión curada: `exclude` saca por completo ese slug del sitio publicado —agenda, hero, rieles, intro y estadísticas, opciones de filtros, payload y JSON-LD—; `excludeTitles` saca cualquier evento cuyo `normalize_key(display_title + title)` contenga la frase normalizada, aunque cambie el slug o la fecha; `music` recupera por slug la música revisada que `show_type` tipificó como no-música (override), y queda publicada con tipo `musica`; `pin` y `hide` conservan su comportamiento sobre destacados y rieles. `editorial_unmatched` avisa los slugs inexistentes de `pin`, `hide`, `exclude` y `music` y los patrones de `excludeTitles` sin ningún evento que matchee, calculados contra el catálogo previo al filtro. Todos los eventos publicados quedan con tipo `musica`.
- **Un solo tema, «Mar de noche».** Azul noche de fondo, superficies navy, coral para las acciones y espuma para gratis, foco y acentos. No hay conmutador claro/oscuro ni script de tema: el tema es el único y los tokens viven en `site_assets/style.css`. Sin fuentes ni recursos externos, con `prefers-reduced-motion` respetado.
- **Encabezado e intro.** Barra fija translúcida con la marca (ola, «Cartelera.» y «Mar del Plata»), anclas a Agenda, Salas y —solo si el riel de grandes shows se renderiza— Grandes, y buscador por banda, sala o dirección con el atajo `/`. «Salas» abre el selector de sala de la agenda (desplegable en escritorio, hoja inferior en el celular). Debajo, la intro trae la fecha del finde, el título con el acento en serif itálica, las estadísticas reales (shows, salas, gratis, ticketeras) y la fila **«Ir directo»** con atajos a la agenda ya filtrada: Este finde, Próximo finde y Gratis, cada uno con su cantidad.
- **Barra fija de la agenda.** Debajo del título «La agenda» vive una barra pegada bajo el encabezado, con dos filas con nombre. **Cuándo**: el control segmentado con «Finde», los días del finde, «Próx. finde», **«Mes ▾»** (desplegable con los meses y sus cantidades; al elegir uno el botón muestra el mes) y «Todo», más el buscador de la agenda. **Filtrar**: «Gratis», «Con entrada online», **«Sala: todas ▾»** (desplegable con buscador y las 55 salas del registro ordenadas por cantidad), **«Tipo: todos ▾»** (desplegable con los tipos que tienen eventos y su cantidad; solo se renderiza si el catálogo tiene dos o más tipos, así que con la cartelera solo-música no aparece) y, a la derecha, el contador «N eventos · resumen» con «Limpiar filtros» cuando hay algo aplicado. Los meses ya no tienen su propia fila en el encabezado de la agenda, y los chips de salas y el cajón «Más salas» desaparecieron. Día, finde y mes siguen siendo toggles: al volver a tocar la pestaña activa se vuelve a «Todo»; cada pestaña trae su cantidad y los contadores se recalculan al filtrar.
- **Filtros y comportamiento uniforme.** Todo se resuelve en el navegador y sin recargar. Ningún control oculta los destacados ni los rieles: días, meses, Gratis, Con entrada online, salas, tipo y búsqueda solo filtran la agenda y, al aplicarse, llevan al inicio de la agenda (respetando `prefers-reduced-motion`). La búsqueda del encabezado y la de la agenda comparten la consulta; escribir filtra en el lugar y confirmar (Enter o blur) salta a la agenda. Solo «Con entrada online» se recuerda en `localStorage` (clave propia) y sobrevive a las recargas; la vista de día y el resto de los filtros no se guardan. Si un filtro deja vacío el día elegido, la vista salta a «Todo» con las coincidencias; si no hay ninguna, aparece el estado vacío con «Limpiar filtros».
- **Tipo de espectáculo.** La cartelera publicada es solo de música, así que cada fila publica `data-type="musica"` y cada entrada del payload lleva `type: "musica"`; el catálogo tiene un solo tipo. Por eso el selector «Tipo: todos ▾» de la barra (y el select «Tipo» de la hoja del celular) solo se renderiza cuando el catálogo tiene dos o más tipos (`type_options(events)`): con una sola música no se muestra. Conserva su comportamiento cuando una llamada directa a `render_index()` recibe eventos de varios tipos —Música, Teatro, Humor, Danza o Infantil—: muestra solo los tipos que tienen eventos, con su cantidad, y elegir otra vez el tipo activo lo quita; con un tipo elegido, las filas sin tipo se ocultan. La clasificación por evento (`show_type`) sigue siendo una sola, en este orden: primero las palabras del título —Infantil: infantil, niños/niñas, chicos, peques, familia/familiar, títeres, papá noel; Humor: stand up/standup, humor, humorista, comedia, impro; Danza: danza, ballet, baile; Teatro: obra, teatro, musical, monólogo, unipersonal (palabra entera, sin distinguir acentos ni mayúsculas, y en ese orden)—; si el título no dice nada, la categoría que publica la fuente —`category.parent` de Ticketek (Teatro/Musica), la sección de la agenda municipal (`musica`/`festivales`) y el chip de Cual Pinta (Música, Recital, Sesión de DJ, Concierto clásico, Rave), todos como Música—; y si tampoco hay categoría, el evento queda sin tipo. El build publicado normaliza a Música todo lo que queda después de los filtros. Los géneros musicales quedan para una etapa posterior: acá hay un solo tipo por show.
- **Celular (≤760 px).** «Cuándo» queda a la vista y se desplaza en horizontal, sin scroll horizontal de página. Gratis, entrada online, sala y tipo (este último solo si hay más de un tipo) se mudan a una hoja inferior que abre el botón «Filtros» con la cantidad de filtros activos, y confirma con «Ver N eventos»; al lado queda un ícono de búsqueda que enfoca el buscador del encabezado. Los objetivos táctiles de la barra miden al menos 44 px.
- **Hero de destacados.** Doce eventos de los próximos 10 días se muestran de a uno, ordenados por **relevancia** y con hasta dos por sala: afiche 4:5 inclinado, fondo desenfocado del mismo afiche, kicker «Destacado · n de N», fecha, hora, sala, ticketera, «Sacar entrada», Compartir y precio; si el precio no se informó pero hay link de compra, ese lugar lo ocupa «Ver precio», que abre la misma ficha. El filtro es el estricto: afiche, link de entradas, que no sea un show menor, `is_free: false` y un precio conocido mayor a $0. Un show gratis, uno de $0 o uno con el precio sin informar queda fuera de los destacados aunque sí pueda entrar en «Grandes shows», que acepta el precio sin informar (ver *Relevancia*). Dos excepciones deliberadas: un slug de `pin` en `data/editorial.json` entra primero aunque no cumpla el filtro, y cuando el catálogo no llega a doce shows distintos la segunda pasada de relleno puede repetir sala, nunca con un evento que no cumpla el filtro. Puntos y flechas accesibles por teclado, sin autoplay; si falta el flyer o falla la carga, se muestra una pieza tipográfica. Los filtros nunca lo ocultan.
- **Relevancia.** Un mismo puntaje ordena los destacados y la fila de grandes shows: sala grande +40 o mediana +15 (campo opcional `tier: "grande" | "media"` en `data/venues.json`; sin campo, sala chica), +8 por cada ticketera o fuente primaria extra que publica el evento (tope 24), sin contar las agendas de descubrimiento —las competidoras y la municipal—: siguen publicando el evento y la municipal, que no es competidora, sigue pudiendo mostrarse como «Fuente», pero no suman. Precio en el p90/p75/p50 del catálogo +10/+6/+3 y +8 si tiene más de una función, contando todas las funciones del mismo show (misma sala y mismo título visible), aunque la fuente publique cada una como un evento aparte. Tener flyer o link de entradas no suma: casi todos los eventos lo tienen. Los shows menores —título con tributo, homenaje, cover(s), tribute, Candlelight, taller, workshop, masterclass, seminario, curso, karaoke u open mic (palabra entera, sin importar acentos ni mayúsculas), o una residencia: cuatro o más funciones en una sala chica— restan 30, no suman las funciones, nunca entran a los destacados y nunca son «grandes». Un tributo que no lo dice en el título se puede sacar con `hide`. `data/editorial.json` (versionado; si falta, el build arranca sin overrides) permite curar a mano con slugs de eventos en `pin`, `hide`, `exclude` y `music`, y con frases normalizadas en `excludeTitles`; `pin` entra primero en los destacados aunque esté lejos o no cumpla el filtro, `hide` lo saca de destacados y rieles (no de la agenda), `exclude` lo saca por completo del sitio publicado, `excludeTitles` lo saca por título normalizado aunque cambie de slug o fecha y `music` lo rescata del filtro automático de tipo no-música. El build avisa los slugs de `pin`, `hide`, `exclude` y `music` y los patrones de `excludeTitles` que ya no existen o no matchean ningún evento, calculados contra el catálogo previo al filtro.
- **Rieles por intención.** Debajo del hero, dos rieles horizontales con scroll-snap y flechas, seis tarjetas por vista en escritorio: «Esta noche» (o el próximo día con eventos) y «Grandes shows de la temporada» —eventos posteriores a este finde con afiche, link de entradas, que no sean gratis ni cuesten $0 (un precio sin informar sí entra) y sala grande o relevancia ≥ 40, ordenados por relevancia, tope de 24 y como mucho dos por sala mientras haya grandes de otras salas—. Un show con varias funciones ocupa una sola tarjeta, en los destacados y en las filas: la función más próxima con «+N fechas»; en la agenda cada función sigue en su día. Cada tarjeta trae afiche 4:5 o una pieza tipográfica con el título del evento, día y hora, sala y precio («Gratis» en espuma; «Sin info de precio» cuando ninguna fuente lo dijo, o «Ver precio» con link directo a la ticketera cuando hay venta y el precio falta); cada riel ofrece «Ver todos», que aplica el filtro equivalente y baja a la agenda sin ocultar nada: el de Grandes pide los grandes desde la primera fecha del conjunto, exactamente lo que muestran sus tarjetas, salvo los eventos ocultos con `hide` en `data/editorial.json`, que salen de la fila pero siguen en la agenda. Gratis ya no es un riel: sigue como chip de la agenda. Un riel con menos de tres eventos no se muestra. Los afiches se piden con `referrerpolicy="no-referrer"`: algunos servidores de flyers (por ejemplo `puntomardelplata.com`) responden 403 si el navegador manda el `Referer` de la cartelera.
- **La agenda completa.** Debajo de los rieles: encabezado «La agenda», la barra fija de filtros, encabezados de día con el número en serif itálica (pegados debajo de la barra al scrollear) y filas como superficies: miniatura 4:5 o una pieza tipográfica con el título del evento (recortado, sin desbordar), hora en mono, título, sala y ticketera, precio, «Entradas» y el chevron del detalle expansible (fechas, dirección con link a mapas, origen y acciones de compra y compartir). El precio no inventa un canal: «en puerta» solo aparece si la fuente lo dice y, sin dato, la fila dice «Sin info de precio»; con link de compra y sin precio, la celda es «Ver precio» y abre esa misma ficha. El botón de compra del detalle nombra al vendedor («Comprar en Bombo ↗»), nunca al host crudo salvo que no haya vendedor conocido, y un evento que solo llega por una agenda competidora y cuyo aviso apunta a una fuente primaria suma «Ver en <fuente> ↗» (por ejemplo «Ver en Bandsintown»): es solo un link al original, la página no se lee. El estado vacío permite limpiar los filtros.
- **Títulos legibles.** La ticketera suele mandar títulos en mayúsculas con la fecha pegada ("SANTO PECADO EN ABBEY ROAD 16-10"); el sitio muestra una versión legible y conserva el título crudo en los datos.

## Verificación de datos

`verify/` audita la fidelidad de lo publicado —precio, fecha y link de compra— contra el payload de origen, y busca duplicados que el dedupe dejó pasar, tanto entre eventos como entre las filas ya fusionadas del sitio. Es de solo lectura: nunca escribe `data/` ni `site/`.

Los snapshots son salida del pipeline y no se versionan, así que `python -m verify` necesita una corrida previa —local o restaurada de la caché de CI—: sin `data/events_normalized.json` corta con `verify: missing file`.

```bash
.venv/bin/python -m verify                # suite offline: snapshot + rebuild + duplicados
.venv/bin/python -m verify snapshot       # invariantes del snapshot de la última corrida
.venv/bin/python -m verify rebuild        # re-deriva desde data/raw/ (si existe)
.venv/bin/python -m verify duplicates     # pares que quedaron fuera de todo cluster
.venv/bin/python -m verify links          # red: estado HTTP de cada link
.venv/bin/python -m verify live --source ticketek   # red: re-colecta una fuente y compara
.venv/bin/python -m verify social         # navegador: ¿el post de Instagram abre sin sesión?
```

| Capa | Red | Qué prueba |
|---|---|---|
| `snapshot` | no | Esquema, fechas, ocurrencias, precio, moneda, link/vendedor, unicidad de `source_event_id`, contadores y membresía del dedupe, y coherencia del merge multi-fuente del sitio (precio de un vendedor con link de otro). |
| `social` | sí (navegador) | Abre cada permalink de post social del snapshot en un contexto sin cookies y anota en `data/social_post_checks.json` si la página renderiza el post o «Post isn't available». El build publica como «Fuente» solo los posts que ese archivo marca `available`: sin veredicto, el post no es link. Necesita `pip install playwright && playwright install chromium`; los veredictos se versionan, así que el deploy no depende de Instagram. |
| `rebuild` | no | Re-ejecuta `normalize` sobre `data/raw/*.json` y compara campo por campo contra `events_normalized.json`: detecta ediciones manuales y drift de parsers. Se saltea si `data/raw/` no existe (es gitignored). |
| `duplicates` | no | Mismo slug de ticket en clusters distintos (error), mismo venue + fecha + título parecido entre fuentes (warning) y pares duplicados entre las filas que el sitio publicaría (`duplicates.site_rows`, error): **el mismo id de vendedor** —el id opaco de Bombo (`/evento/<hex>` y `/evento/<slug>-<hex>` son el mismo evento, query string y fragmento fuera), el número final de Flashpass/Alpogo, la página `/evento/<evento>` de Venti y la ficha `/web/event/<id>` de Dogma, más la página que un origen publica y otra fila linkea como ticket—; **la misma noche con un arranque antes de las 06:00** en la misma sala (o con la sala escrita distinto, si las dos comparten una palabra) y un token significativo del título en común; o **título visible idéntico en la misma noche**, aunque la sala se escriba distinto. La noche es la operativa y es exacta (`lib.dedupe.night_date`: un arranque de 00:00 a 05:59 pertenece al día anterior), con dos ambigüedades acotadas: un arranque a las 00:00 es «esa noche» y puentea contra una fila con hora real, y una fila sin hora puede responder la fecha vecina. No dispara en las funciones distintas que comparten ficha y no es un detector de toda duplicación: un par sin id de vendedor, sin hora, sin cruce de medianoche y con títulos que no comparten palabra depende del clustering. Arma el catálogo real con `build_site.collect_site_events`, así que juzga la fusión de clusters que ve el visitante. |
| `links` | sí | `HTTP >= 400`, fallos de red, esquemas inválidos y redirecciones que abandonan la ficha. |
| `live` | sí | Colecta una fuente ahora y la compara con el snapshot; respeta el pacing de cada collector. |

Salida y códigos: `0` sin errores (los warnings no fallan), `1` con al menos un `error` —incluido `duplicates.site_rows`, el guard de filas del sitio, que corre en la suite offline `python -m verify`—, `2` por fallo interno o entrada inválida. `--strict` promueve los warnings a falla y `--json` emite `version`, `summary` y `findings` con evidencia por hallazgo.

Límites conocidas:

- `rebuild` re-parsea fechas relativas ("sábado 14 de noviembre") contra la fecha de hoy. Los eventos con año inferido se reportan como `rebuild.time_dependent` (warning), no como error.
- Articket multi-fecha toma `occurrences` y `date_end` de la página de detalle: la reconstrucción offline los exime por evento y lo informa como `rebuild.network_derived`.
- `links` y `live` quedan fuera de la suite offline y de CI: son diagnóstico manual, no gates de publicación.

## Deploy

`.github/workflows/deploy.yml` publica el sitio en GitHub Pages:

- Se dispara con cada push a `main`, a mano (`workflow_dispatch`) y todos los días a las 08:00 de Mar del Plata (`0 11 * * *` en UTC).
- Restaura y guarda la caché del pipeline (`data/raw/`, `data/dogma_index.json`, `data/events_normalized.json`, `data/events_deduped.json` y `data/last_run.json`): como los snapshots no se versionan, la caché es el respaldo de la corrida anterior para las fuentes caídas, el guard de achicamiento y el índice incremental de Dogma.
- Corre el pipeline con `continue-on-error: true`: si una fuente falla, el runner reutiliza sus últimos datos crudos buenos (`data/raw/<fuente>.json`), la marca como `stale` en `data/last_run.json` y publica igual el resto. Una caída total sale `1` y no pisa la caché de la corrida anterior cuando no hay caché restaurada; con caché caliente repone los datos de la corrida anterior y sale `0` (un éxito degradado, a propósito: una fuente muerta no debe vaciar el sitio publicado).
- Solo si el paso del pipeline terminó en `success` **y** escribió `data/events_normalized.json` corren el build y el deploy; cualquier otra corrida deja intacto el deploy anterior. El test del archivo solo no alcanzaría: con caché caliente el snapshot de la corrida anterior ya está en `data/` antes de arrancar, así que un pipeline fallido (bug de parser, error de normalize, sin outputs) publicaría datos viejos como si fueran de hoy.
- Genera `site/` con `build_site.py`, lo sube con `actions/upload-pages-artifact` y el job `deploy` lo publica con `actions/deploy-pages` en el environment `github-pages`.
- URL: <https://martinrdilo.github.io/cartelera-mdp/> — requiere Pages con source "GitHub Actions" en Settings → Pages (una sola vez).

## Estructura

| Archivo | Rol |
|---|---|
| `collectors/municipal.py` | Agenda EMTUR: HTML ISO-8859-1, `tipo` 11/16/19, paginado hasta página vacía (tope 15); segmenta cada rango con sus días de semana. |
| `collectors/muchticket.py` | Articket + CultuTickets: JSON `GET /obtener_eventos/?cantidad_eventos=500`, filtro Mar del Plata; enriquece multi-fecha desde la página de detalle. |
| `collectors/clubtri.py` | Home de clubtri.com = agenda; fechas "Mié 14 de Octubre" con inferencia de año. |
| `collectors/venti.py` | API JSON de Venti (Arena/La Vin/Quba/electrónica); filtra MDP por coordenadas del venue (si el evento trae `venue: null`, por el `placeName` del evento, que acepta «Mardel Plata» sin espacios) y convierte UTC a hora local. |
| `collectors/ticketek.py` | Búsqueda JSON de Ticketek + nodo CMS por show; fechas y precios desde `google_structured_data` (Bendu Arena, Tronador, Radio City). |
| `collectors/bombo.py` | Búsqueda JSON de Bombo + detalle JSON-LD para electrónica (Mute, The County); descarta pases y bundles. |
| `collectors/auditorium.py` | Agenda Drupal del Teatro Auditorium (`?page=N`, 6 actividades por página); fechas desde los pares `<time>` de cada tarjeta, salas mapeadas al venue canónico y detalle para vendedor/gratis. |
| `collectors/colon.py` | Programación mensual del Teatro Colón (Drupal 7, HTML plano en dos columnas); precios en es-AR, entrada libre y año inferido por ventana de 180 días. |
| `collectors/tuentrada.py` | Búsqueda server-rendered de TuEntrada filtrada a Mar del Plata; sesiones desde el payload RSC de la ficha, con fallback a la tarjeta. |
| `collectors/cualpinta.py` | Agenda de Cual Pinta: enumeración por `sitemap.xml` (144 fichas), JSON-LD `Event` en la ficha, categoría por chip y link de venta externo. |
| `collectors/elevenflow.py` | Agenda de Eleven Flow: listado server-rendered (53 shows) + `MusicEvent` JSON-LD en la ficha; descarta `endDate` anterior al inicio. |
| `collectors/passline.py` | Vendedor Passline: el listado y las páginas de productora están detrás de Queue-it, así que rastrea fichas de evento. Semillas: venues MDP curados (Roomie, Zwan, Jones, La Caseta, Villa Victoria) y los links de Passline de eventos futuros del snapshot anterior; desde cada ficha de Mar del Plata sigue los «otros eventos de la productora» (hasta `MAX_DETAILS` fichas por corrida) y descarta las de otra ciudad por la línea de región («Buenos Aires, MAR DEL PLATA»). Fechas en español y precio es-AR desde la tabla de tickets. |
| `collectors/flashpass.py` | Vendedor Flashpass: enumera `sitemap.xml` (fichas `/eventos/`, primero las que dicen `mar-del-plata`, hasta `MAX_DETAILS`), lee el JSON-LD `Event` (precio `AggregateOffer.lowPrice`) y `eventData.event` (`starts_at` UTC → hora de Buenos Aires) y filtra Mar del Plata por coordenadas (incluye Chapadmalal). |
| `collectors/dogma.py` | Dogma (`getdogma.app`) como **puntero**: no vende, así que no es fuente visible. Enumera `sitemap/events.xml`, lee cada ficha y se queda con los eventos de Mar del Plata que traen `ticketsUrl` a un vendedor real (Passline, Venti, Bombo): el `ticket_url` del evento es ese link y el vendedor sale del host. Índice incremental en `data/dogma_index.json` (fichas vistas, `lastmod`, si son MDP y si tienen puntero) para no repetir 718 fichas en cada corrida; es caché pura, no se versiona y CI la conserva entre corridas. |
| `collectors/quehacemos.py` | Metabuscador Qué Hacemos: ventanas de 4 días sobre la API abierta (`province=Buenos Aires`), filtro de ciudad en cliente, split recursivo si una ventana toca el tope de 1000 y filtro music-first por `event_type` + whitelist de vendedores para `otro`. |
| `collectors/fanz.py` | Plataforma Fanz (white-label): inventario completo del tenant en `__NEXT_DATA__`, fechas UTC → ART y precio desde el JSON-LD de la ficha. Dos tenants: Chauvin y CCAVE (la plataforma es de Chauvin; el vendedor es el del tenant). |
| `lib/schema.py` | `Event`: esquema normalizado único (fuente, título, lugar, fechas ISO, `occurrences`, hora, precio, link de compra, etc.). |
| `lib/dates.py` | Parsing de `dd/mm/yyyy` y fechas en español sin año; extracción de hora. |
| `lib/sellers.py` | Mapa host → vendedor compartido por los collectors que ven links de venta (Articket, Plateanet, Passline, etc.). |
| `lib/occurrences.py` | Expansión multi-fecha: rangos municipal por día de semana y detalle Articket (select `fechas_evento` / JSON-LD). |
| `lib/venues.py` | Registry de venues: normalización y resolución por alias (`data/venues.json`). |
| `lib/dedupe.py` | Dedupe por venue canónico + intersección de `occurrences`: slug de ticket (incluida la ficha de Flashpass con segmento de vendedor), fuzzy de títulos, contención de tokens, prefijo de artista, permutación del billing, serie con formato/sala, crédito «por <artista>» y fila de artista sola en el único evento real de la sala y fecha. |
| `run_pipeline.py` | Orquesta collect → normalize → enrich → dedupe y escribe `data/` (atómico; una fuente caída reutiliza sus datos previos y queda `stale`; una fuente que publica menos de la mitad que en la corrida anterior (con al menos 5 eventos antes) queda en `shrunk_sources` y avisa por stderr sin fallar la corrida; un fallo de parseo o una caída total abortan sin pisar outputs). |
| `scripts/daily.sh` | Corrida diaria con log; insumo para cron/systemd. |
| `build_site.py` | Genera el sitio estático en `site/`: merge de clusters, agenda por día, destacado, títulos legibles, SEO y assets. |
| `verify/` | Verificador de solo lectura: invariantes del snapshot, re-derivación desde `data/raw/`, duplicados no detectados (eventos y filas del sitio) y chequeos de red opt-in. |
| `site_assets/` | Fuente del CSS (tema único «Mar de noche»), el JS (barra fija de filtros con desplegables de mes, sala y tipo, hoja inferior en el celular, búsqueda, hero, rieles, detalle, compartir) y el favicon; `build_site.py` los copia a `site/`. |
| `.github/workflows/deploy.yml` | Deploy diario del sitio a GitHub Pages (pipeline best-effort + build + Pages). |
| `tests/` | Pytest: venues, fechas, ocurrencias, municipal, dedupe, runner y sitio. Los tests del sitio construyen desde el corpus congelado en `tests/fixtures/snapshot/`, no desde `data/`. |

Cada collector expone `collect() -> list[dict]` (crudo) y `normalize(records) -> list[Event]`, y declara sus fuentes en `SOURCE` (o `SOURCES`, como MuchTicket). Si `collect()` falla, el runner reutiliza `data/raw/<fuente>.json`, la marca `stale` y publica el resto; si `normalize()` falla (bug de parser) o no queda ninguna fuente con datos, aborta sin pisar los outputs y sale `1`.

## Notas

- Solo lectura sobre sitios externos; UA `cartelera-mdp-pipeline/0.2 (local research)` y ~1 req/s.
- `.venv/`, `data/raw/` y `logs/` no se versionan. Los snapshots que escribe el pipeline (`data/events_normalized.json`, `data/events_deduped.json`, `data/last_run.json` y `data/dogma_index.json`) tampoco: son salida de la corrida y en CI viven en la caché. Sí se versionan el registro curado `data/venues.json`, la lista curada `data/editorial.json` y `data/social_post_checks.json`, que commitea CI.
- **Dedupe:** un cluster por venue canónico + intersección de fechas + slug o título (fuzzy, contención de tokens, prefijo de artista, permutación del billing, serie con formato/sala y crédito «por <artista>»); una fila de descubrimiento que solo trae el nombre del artista se une al único evento de la sala y fecha cuando ese evento tiene una ficha real y los horarios no se contradicen. El sitio aplica además un guard final: mismo venue + título normalizado + fecha compartida nunca se renderiza dos veces.
- **Fuentes de la ola 1:** Venti, Ticketek y Bombo (Punto MDP salió en 2026-11-30: bloqueó el acceso y el sitio dejó de estar disponible). **Ola 2:** Auditorium, Teatro Colón y TuEntrada. **Ola 3:** Cual Pinta, Eleven Flow y Passline. **Ola 4:** Qué Hacemos y Chauvin (Fanz). **Ola 5:** CCAVE, segundo tenant de Fanz (su boletería propia, no la de Chauvin). Plateanet sigue fuera de alcance directo (Incapsula/hCaptcha): su inventario entra por los links de Cual Pinta, Eleven Flow y Qué Hacemos, que es la única vía abierta observada a sus fichas.
- **Competidores:** Cual Pinta, Eleven Flow y Qué Hacemos (`AGGREGATOR_SOURCES` en `lib/sources.py`, junto con la precedencia de campos y las etiquetas de fuente) son agendas competidoras. Siguen alimentando el descubrimiento y los datos del evento (y el link de compra externo al que apuntan), pero nunca aparecen como «Fuente» en el sitio: ni linkeadas ni nombradas. Para medir cuánto dependemos de ellas, `.venv/bin/python scripts/aggregator_coverage.py` agrupa por host de compra los eventos que solo llegan por un competidor; «collector propio: sí» indica que ya scrapeamos esa boletera y el evento se escapó (listado incompleto o dedupe), «no» es candidata a collector directo.
- Decisiones de tuning y limitaciones conocidas: ver `REPORT.md`.
