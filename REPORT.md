# Reporte — extracción de eventos musicales MDP (pipeline v2)

Corrida real del 2026-10-14 (UTC), end-to-end con `run_pipeline.py` (rename del `run_spike.py` del spike). Todo lo que sigue sale de `data/` (crudo por fuente, normalizado, clusters y `last_run.json`). Fetches: ~18 requests en el run, ~1 req/s, solo lectura.

## 1. Números

| Fuente | Crudos | Normalizados | Notas |
|---|---:|---:|---|
| Municipal (EMTUR) | 101 | 101 | Música 93 + Festivales 8; Cena/Show/Peña devolvió 0 (sin eventos cargados). 11 páginas de música + 1 de festivales. |
| Articket | 57 | 57 | De 77 eventos del JSON, 57 con lugar en MDP. |
| CultuTickets | 19 | 19 | De 22 del JSON, 20 en MDP. |
| Club TRI | 19 | 19 | Home = agenda completa. |
| **Total** | **197** | **197** | **146 únicos post-dedupe** |

**Antes/después (spike → v2):**

| Métrica | Spike | v2 |
|---|---:|---:|
| Únicos post-dedupe | 147 | **146** |
| Clusters de duplicados | 41 | 41 |
| Pares en clusters | 59 | 60 |
| Eventos multi-fecha (`occurrences` > 1) | 0 | **13** |
| Fechas de ocurrencia totales | 197 | **237** |
| Venues resueltos por registry | — | **197/197** (42 strings crudos → 30 venues) |
| `recurrence_unknown` / `multi_date_incomplete` | — | 0 / 0 |

**Dedupe v2:** 41 clusters (92 eventos involucrados, 51 reducciones → 146 únicos); 11 pares con join exacto por slug (ClubTri ↔ Articket) y 49 por fuzzy. Por fuentes: articket+municipal 15, cultutickets+municipal 13, triple 9, clubtri+municipal 2, articket+clubtri 2. 10 clusters tienen 3+ eventos.

- **Match nuevo de v2:** `municipal:Tan Biónica` (rango 21–22/11) ↔ `articket:TAN-BIONICA-EN-MAR-DEL-PLATA-22-11` por intersección de `occurrences`. El vendedor publica una página por fecha y el gate viejo (fecha de inicio) no veía la segunda. El cluster quedó de 3 miembros (las dos páginas de Articket + municipal).
- **Sin regresiones:** los 59 pares del spike siguen todos; el diff de pares da 0 perdidos y 1 agregado.

**Multi-fecha v2:** 13 eventos → 40 fechas extra:
- Municipal: 133 fechas de ocurrencia en total (11 eventos multi-fecha expandidos a 43, rangos con días de semana).
- Articket: 2 eventos `unica_fecha=false` enriquecidos a 10 fechas (MAR DEL ENCIENDE RECARGADO: 6 funciones; ZAMBAYONNY: 4).

## 2. Cobertura

| Fuente | Qué aporta | Rol en la cartelera |
|---|---|---|
| Municipal (EMTUR) | 101 eventos, 38 lugares, precios en texto y gratuidad; sin links de compra. | La red más amplia: publica la agenda de salas y también de Club TRI, Vorterix, Abbey Road y Brew House. |
| Articket | 57 eventos con slug, precio desde, imagen y link de compra. | Vendedor dominante en MDP (Abbey Road, Vorterix, Club TRI, Polideportivo). |
| CultuTickets | 20 eventos, casi todos de Ciudad Cultural Brew House. | Cubre Brew House, que no aparece en Articket. |
| Club TRI | 19 eventos con hora, estado de precio y link de compra externo. | Detalle fino de un venue clave; 11 de sus links son slugs de Articket. |

**Solapamientos verificables** (título — fuentes, evidencia):

| Evento | Fuentes | Evidencia |
|---|---|---|
| Dante Spinetta @ Club TRI, 14/11 | municipal + articket + clubtri | slug `dante-spinetta-club-tri` + fuzzy 100 |
| An Espil @ Club TRI, 20/11 | municipal + articket + clubtri | slug `an-espil-en-club-tri` + fuzzy 100 |
| Rey Garufa @ Brew House, 05/12 | municipal + cultutickets | fuzzy 100 (alias de venue) |
| Tan Biónica @ Polideportivo Islas Malvinas, 21–22/11 | municipal + articket (x2) | intersección de `occurrences` + fuzzy 100 |
| Una Obra Redonda @ Brew House, 16/10 | municipal + cultutickets | fuzzy 100 (prefijo de fecha limpiado) |

El patrón fuerte se mantiene: la agenda municipal republica casi toda la grilla de los venues grandes, y el slug de compra de ClubTri/Articket permite join exacto. Los clusters que dependían de alias de venue (Brew House, Abbey Road, Polideportivo, Villa Victoria, Sheraton) ahora los sostiene el registry, sin parches hardcodeados.

## 3. Calidad de datos

**Resuelto**

- **Encoding:** el municipal se decodifica ISO-8859-1 explícito; acentos intactos ("Álex Ubago", "El Príncipe Idiota", "Rocío Quiroz").
- **Años inferidos (ClubTri):** 19 fechas sin año, regla "año actual, rueda al próximo si está más de 1 día en el pasado". Resultado coherente: 2026-10-14 → 2026-12-12, sin rollovers falsos.
- **CultuTickets publica "Mar de Plata"** (sin la "l") en `lugar`: sin contemplar el typo, el filtro MDP daba 0 eventos. Resuelto aceptando ambas grafías (20 eventos recuperados).
- **Títulos de CultuTickets con prefijo de fecha:** se limpian solo para comparar; sin esto había 1 falso positivo y 1 match perdido.
- **Precios:** Articket/CultuTickets exponen `entradas_online_desde` (0 nulos); municipal parsea `$` del bloque Entrada (90/101) y gratuidad explícita (6 libres).
- **Umbral 85 tuneado con datos:** el par "29 de OCT ZICA" vs "JUEV 29 DE OCT ARIEL EL TRAIDOR" (78.3, eventos distintos el mismo día) queda separado; bajarlo a ~70 los fusionaría.
- **Multi-fecha municipal (v2):** regla en `lib/occurrences.py`: un segmento con días de semana listados expande una ocurrencia por día dentro del rango; un día único es fecha exacta y siempre rinde su fecha (la etiqueta de día de semana de la fuente se ignora porque no es confiable: 3 eventos del corpus con etiqueta inconsistente quedaban en `occurrences: []` silencioso; corregido, +3 fechas); un rango multi-día sin días de semana no se inventa (`occurrences: []` + `recurrence_unknown: true`), y una expansión multi-día sin fechas también queda flageada. En el corpus real los 11 eventos multi-fecha traen días de semana: 0 `recurrence_unknown`.
- **Multi-fecha Articket (v2):** la página de detalle lista todas las funciones en el `<select name="fechas_evento">`; el JSON-LD `schema.org/Event` solo trae `startDate`/`endDate` (verificado en vivo: con `unica_fecha=false` igual expone una sola fecha). Se usa el select como fuente primaria y el JSON-LD como fallback (primera fecha + `multi_date_incomplete: true`). 2/2 eventos enriquecidos, 0 incompletos.
- **Canónico de venues (v2):** `data/venues.json` (30 venues) + `lib/venues.py` resuelven los 42 strings crudos distintos del corpus (197/197 eventos). La normalización (casefold, sin acentos, sin puntuación) resuelve variantes como "Teatro Municipal Colon" sin alias extra.

**Pendiente / conocido**

- **Falsos negativos de fuzzy:** "Patricia Luca - Ahora Solo Faltas Tú." vs "Patricia Lucas" (municipal duplicado interno, 72.7) y "Sebastián Molina presenta Vivo Arjona" vs "VIVO ARJONA EN MAR DEL PLATA" (64.6). Quedan sin cluster; la solución es canónico de títulos, no bajar el umbral.
- **Fallback de fechas:** si un evento no tiene `occurrences` (rango sin recurrencia o detalle fallido), el dedupe vuelve a igualdad de `date_start`; un vendedor con una fecha distinta al inicio del rango podría no matchear. Es la regla conservadora documentada.
- **Dependencia del select de Articket:** si cambia la estructura del detalle, el fallback JSON-LD deja solo la primera fecha (+ flag); la corrida no se rompe.
- **Horas discrepantes en clusters:** 4 casos (ej. Cantamos Fatal 22:00 vs 23:30). Falta regla de precedencia (¿vendedor gana?).
- **Municipal sin foto:** 28/101 eventos sin imagen → `source_event_id` por hash (mdp-<sha1>); el resto usa el id embebido en la foto.
- **Sin hora:** 6 eventos municipal (el sitio lista solo el día).
- **Precios nulos:** municipal 11 (texto de entrada vacío/ambiguo); Club TRI 19 (solo estado "Gratis"/"Sólo en puerta"/"Comprar"; el precio vive en el vendedor).
- **Fecha basura en la fuente:** "Recital de Violin y Piano..." (municipal) cargado 29/01/2029 — con $16000 y miércoles 21:00 es casi seguro un typo de la fuente. No se corrige: se reporta.
- **token_set_ratio es permisivo con subconjuntos** (títulos cortos municipal matchean títulos largos del vendedor); aceptable porque el gate venue+fecha lo contiene.
- **Clusters multi-fecha son transitivos:** las dos páginas por fecha de un vendedor se unen al evento municipal vía union-find y quedan en un cluster de 3+ miembros; el consumidor decide con `dates` (unión) cómo renderizar una fila por fecha.

## 4. Canónico de venues

En v2 `data/venues.json` tenía 30 venues con los alias observados en `data/raw/*.json` y la dirección cuando el corpus la expone. `lib/venues.py` resuelve por normalización exacta + alias, con fallback a la parte antes de la primera coma (los strings crudos traen dirección). Cobertura: 42 strings crudos distintos → 0 sin resolver; los no conocidos caen al nombre normalizado (nunca bloquean el dedupe).

Grupos de alias notables:

| Venue | Variantes observadas |
|---|---|
| Ciudad Cultural Brew House | "Brew House", "Ciudad Cultural Brew House" |
| Abbey Road | "Abbey Road", "Abbey Road - Concert Bar" |
| Teatro Municipal Colón | "Teatro Municipal Colón" / "Colon" (los acentos los resuelve la normalización) |
| Villa Victoria Ocampo | "Villa Victoria Ocampo", "Centro Cultural Victoria Ocampo. Villa Victoria" |
| Polideportivo Islas Malvinas | "Polideportivo Islas Malvinas", "Estadio Polideportivo Islas Malvinas" |
| Chauvin | "Chauvin", "Microteatro Chauvin" |
| Teatro Auditorium | "Teatro Auditorium - Sala Roberto J. Payró" y "Sala Gregorio Nachman" comparten venue |
| Sheraton Mar del Plata | "Sheraton Mar del Plata", "Sheraton Mar del Plata - Auditorium Victoria Ocampo" |

**Oddity del Sheraton:** el municipal publica el hall como "Sheraton Mar del Plata - Auditorium Victoria Ocampo" (Alem 4221). Es el Sheraton, no Villa Victoria (Matheu 1851): el registry los mantiene separados y hay test de que no se cruzan.

## 5. Limitaciones y próximos pasos

- **Canónico de venues** quedó hecho: 42 strings → 30 venues, 100% resuelto, sin lista hardcodeada en el dedupe.
- **Multi-fecha** quedó hecho para lo que las fuentes exponen (rangos municipal con días + detalle Articket). Si aparece un rango sin recurrencia, el sistema lo flagea en vez de inventar.
- **Slug como join de primera clase:** solo ClubTri lo expone; sumar Plateanet/Ticketek daría joins exactos para municipal ↔ vendedores.
- **Fuentes duras fuera de alcance:** Plateanet sigue fuera de alcance directo (Incapsula/hCaptcha). La ola 3 lo cubre solo de forma indirecta, vía los links de Cual Pinta y Eleven Flow. Bandsintown e Instagram quedaron descartados por falta de un camino de enumeración. Bombo quedó cubierto en la ola 1; Auditorium, Colón y TuEntrada en la ola 2; Cual Pinta, Eleven Flow y Passline en la ola 3 (sección 8).
- **Reglas de precedencia** por campo (título, hora, precio) cuando hay conflicto entre fuentes; hoy el cluster guarda todo y decide el consumidor.
- **Cobertura del municipal:** 11 páginas de música son el tope práctico actual; verificar si el tope de 15 páginas alcanza en temporada alta (enero).
- **Operación:** `scripts/daily.sh` + `data/last_run.json` dejan la corrida diaria lista para cron/systemd; falta decidir dónde corre (deploy) y sumar alerta si el exit code no es 0.

## 6. Ola 1 de fuentes (v3)

Corrida real del 2026-10-23T00:26Z, end-to-end con `run_pipeline.py` (482 s; el enriquecimiento de Punto con una ficha por evento es la parte lenta). Fetch real, solo lectura, ~1 req/s.

| Fuente | Crudos | Normalizados | Notas |
|---|---:|---:|---|
| Municipal (EMTUR) | 73 | 73 | Música + festivales; la agenda municipal cambió respecto de v2 |
| Articket | 67 | 67 | Vendedor dominante; 9 funciones nuevas de Ticketek se solapan con éste |
| CultuTickets | 19 | 19 | Brew House |
| Club TRI | 19 | 19 | Detalle de sala |
| Venti | 12 | 12 | Quba, Sheraton/La Vin, Zwan, Casinos; filtro por coordenadas |
| Ticketek | 9 | 9 | Bendu Arena, Teatro Tronador, Radio City |
| Bombo | 7 | 7 | Mute Club de Mar y The County; se descartó el "Poker Pass" (bundle, no evento) |
| Punto Mar del Plata | 84 | 84 | Agenda local de música; link de venta desde el JSON-LD de cada ficha |
| **Total** | **298** | **298** | **187 únicos post-dedupe** |

- **81 clusters** de duplicados (192 eventos involucrados, 111 reducciones → 187 únicos). Los clusters nuevos incluyen tripletes municipal+punto+ticketek (Dillom, Divididos, Abel Pintos, La Delio Valdez/La K'onga) y municipal+punto+venti (La Vin, Vinmusic).
- **Cobertura nueva:** Arena Mardel Plata (Venti/Ticketek/Punto), Bendu Arena (Ticketek/Punto), Mute Club de Mar y The County (Bombo), Quba/Zwan/Casinos (Venti), y 84 eventos de música de Punto con salas chicas que la agenda municipal no publica.
- **Dedupe v3:** hosts nuevos (`venti.live`, `wearebombo.com`, `tuentrada.com`, `plateanet.com`, `unica-cartelera.com.ar`), limpieza de fechas embebidas en títulos ("22.10", "31/10"), contención de tokens significativos y prefijo de artista. Casos que antes quedaban duplicados y ahora cierran: Diego Torres, Sergio Dalma, Baglietto Vital, Patricia Luca/Lucas, Cruzando el Charco, Martín Masiello. El sitio agrega un guard final (mismo venue + título normalizado + fecha compartida) y la corrida real verifica **0 tripletas duplicadas**.
- **Venues:** `data/venues.json` pasa de 30 a 40 venues (Arena, Bendu Arena, Mute, The County, Quba, Zwan, Casinos, Auditorium Laureti Puerto, Mole Club, etc.). Resolución: 295/298; los 3 restantes son nombres de productora de Bombo (`SINERGIA`, `Antesala`), que se muestran tal cual y no bloquean el dedupe.
- **Pendiente:** 16 buckets venue+fecha tienen más de una fila; la mayoría son funciones distintas (dos shows en Club TRI, dos en Colón, dos Candlelight). Quedan falsos negativos difíciles por títulos de artistas con spelling muy distinto. La ola 2 quedó cubierta en la sección 7; la ola 3 (Plateanet, medios/redes) sigue pendiente.

## 7. Ola 2 de fuentes (v4)

Corrida real del 2026-10-23T03:37Z, end-to-end con `run_pipeline.py` (334 s). Fetch real, solo lectura, ~1 req/s.

| Fuente | Crudos | Normalizados | Notas |
|---|---:|---:|---|
| Municipal (EMTUR) | 73 | 73 | Música + festivales |
| Articket | 67 | 67 | Vendedor dominante |
| CultuTickets | 19 | 19 | Brew House |
| Club TRI | 19 | 19 | Detalle de sala |
| Venti | 12 | 12 | Quba, Sheraton/La Vin, Zwan, Casinos |
| Ticketek | 9 | 9 | Bendu Arena, Teatro Tronador, Radio City |
| Bombo | 7 | 7 | Mute Club de Mar y The County |
| Punto Mar del Plata | 83 | 83 | Agenda local de música con link de venta |
| **Auditorium** | **37** | **37** | 7 páginas de programación + una ficha por actividad; salas mapeadas al venue canónico |
| **Teatro Colón** | **28** | **28** | Página mensual de octubre; precios es-AR, gratis y año inferido |
| **TuEntrada** | **1** | **1** | PAREN LA MANO en el Polideportivo Islas Malvinas (07/11 21:00) |
| **Total** | **363** | **363** | **245 únicos post-dedupe** |

- **Auditorium:** 7 páginas de `/programacion?page=N` (37 actividades) más una ficha por evento. Las salas se mapean a dos venues canónicos (Teatro Auditorium y Teatro Auditorium Laureti Puerto); además se sumó Teatro Enrique Carreras para TuEntrada. El detalle solo aporta vendedor (Plateanet) y gratis/pago: no publica precios.
- **Teatro Colón:** la página mensual trae 28 eventos. La línea "Viernes 16 a las 19 y 21:30 hs" se toma como un evento con hora 19:00 (dos funciones el mismo día, una fila por fecha). Precio mínimo en es-AR, entrada libre y vendedor Fever cuando la ficha lo indica.
- **TuEntrada:** hoy publica 1 evento MDP. La búsqueda server-rendered se filtra por ciudad y las sesiones salen del payload RSC de la ficha; si el detalle falla, la tarjeta aporta fecha y venue.
- **Dedupe:** 87 clusters (205 eventos involucrados, 118 reducciones → 245 únicos). Los clusters nuevos incluyen Auditorium+municipal (Todas en ella), Auditorium+punto (Amniótika), Colón+municipal (Banda Sinfónica, Orquesta Sinfónica, Orquesta de Tango, Una Mujer Todo el Tango, Arte vs Arte) y Colón+punto (Tango Furia).
- **Corrección de falsos positivos:** la primera corrida agrupó 7 clusters del festival de cine del Auditorium (películas distintas con el prefijo "41° Festival Internacional de Cine:") y un par de listados de Venti. El fuzzy ahora solo une eventos de fuentes distintas; dentro de una misma fuente exige slug de ticketera o título normalizado exacto. Resultado: **0 clusters same-source**, las 23 películas del festival quedan como filas separadas y el sitio sigue con **0 tripletas duplicadas**.
- **Sitio:** build con `--today 2026-10-23`: 225 filas próximas, 36 del finde, 42 venues; las etiquetas Auditorium, Teatro Colón y TuEntrada aparecen en la página.
- **Venues:** `data/venues.json` suma las salas del Auditorium, `Teatro Enrique Carreras` y el alias `Polideportivo Mar De Plata` → Islas Malvinas. Resolución 360/363; los 3 sin resolver siguen siendo nombres de productora de Bombo (`SINERGIA`, `Antesala`).
- **Pendiente:** Plateanet para la ola 3 (Incapsula/hCaptcha; estrategia manual o acuerdo). TuEntrada hoy tiene volumen bajo; conviene volver a medirlo en temporada. La ola 3 quedó cubierta en la sección 8.

## 8. Ola 3 de fuentes (v5)

Corrida real del 2026-10-24T16:10Z, end-to-end con `run_pipeline.py` (363 s; los collectors corren en paralelo y la corrida secuencial equivalente tardaba 813 s). Fetch real, solo lectura, ~1 req/s. La ola 3 cambió de forma respecto del plan original: Plateanet sigue bloqueado y los medios locales no publican datos estructurados, así que las fuentes que entraron son tres agendas/vendedores relevados en el spike.

| Fuente | Crudos | Normalizados | Notas |
|---|---:|---:|---|
| Municipal (EMTUR) | 73 | 73 | Música + festivales |
| Articket | 63 | 63 | Vendedor dominante |
| CultuTickets | 19 | 19 | Brew House |
| Club TRI | 20 | 20 | Detalle de sala |
| Venti | 12 | 12 | Quba, Sheraton/La Vin, Zwan, Casinos |
| Ticketek | 9 | 9 | Bendu Arena, Teatro Tronador, Radio City |
| Bombo | 7 | 7 | Mute Club de Mar y The County |
| Punto Mar del Plata | 78 | 78 | Agenda local con link de venta |
| Auditorium | 39 | 39 | 7 páginas + ficha por actividad |
| Teatro Colón | 28 | 28 | Página mensual de octubre |
| TuEntrada | 1 | 1 | PAREN LA MANO en el Polideportivo |
| **Cual Pinta** | **73** | **73** | **Sitemap + ficha JSON-LD; 44 con precio, 14 gratis, 47 con link de venta; 71 categorías no musicales filtradas** |
| **Eleven Flow** | **53** | **53** | **Listado server-rendered + `MusicEvent` JSON-LD; 52 con link de venta** |
| **Passline** | **4** | **4** | **Lista curada de venues; 4 con precio** |
| **Total** | **480** | **480** | **272 únicos post-dedupe** |

- **Cual Pinta:** 73 eventos vigentes relevados desde `sitemap.xml`; el listado `/proximos` topea en 30 y no pagina, así que la enumeración va por sitemap. La ficha trae JSON-LD `Event` (fecha con offset, venue + dirección + geo, precio, imagen) y el único link de venta externo. Vendedores observados: Venti 11, Articket 8, CultuTickets 6, Passline 3, Ticketek 2, Plateanet 1, Bombo 1; 41 eventos no tienen link de venta (link al sitio del venue o ninguno). Se descartaron 71 eventos de categorías no musicales: Deportes, Gastronomía, Feria, Feria del libro, Seminario, Cursos, Taller, Charlas, Convención y cosplay, Encuentro comunitario, Social, Playa & Outdoor, Cine, Festival de cine, Preestreno, Stand-up, Danza, Teatro, Teatro infantil, Fiesta, Fiesta de disfraces y Halloween. Se conservaron Música, Recital, Concierto clásico, Festival, Sesión de DJ, Boliche, Bar y Cena show. El teatro del Teatro Colón y el cine del Auditorium siguen entrando por sus propios collectors.
- **Eleven Flow:** 53 recitales; la ficha trae un `MusicEvent` JSON-LD completo. Es la única vía observada a eventos que solo vende Plateanet. Todos los eventos publican `offers.price = 0` como placeholder (la ficha solo muestra "Comprar entradas"), así que el normalizador trata el cero como precio desconocido, no como gratis.
- **Passline:** vendedor real con 4 eventos MDP (Roomie 30/10 y 31/10, Zwan 07/11, Jones 18/12). `/eventos` está detrás de Queue-it y no hay índice por ciudad, así que el descubrimiento usa una lista curada de slugs de venue (Roomie, Zwan, Mr. Jones, La Caseta, Villa Victoria). La fecha viene en español (`Viernes 30 de Octubre 2026 - 23:30 hrs`) y el precio de la tabla de tickets (`$20.000`).
- **Plateanet:** sigue cerrado. Home, fichas, `api.plateanet.com` y el host mobile devuelven el challenge de Incapsula; el único artefacto abierto es `sitemap.txt` con 378 URLs `/obra/` sin ciudad, venue ni fecha. Su inventario entra solo por los links de Cual Pinta y Eleven Flow, y `seller` se deriva del host del link.
- **Medios y redes:** 0223, El Marplatense, La Capital, Infobrisas y Qué Digital publican prosa sin JSON-LD ni `<time>`: descartados. Bandsintown devuelve 403 (Cloudflare y API) y no permite enumerar por ciudad; Instagram/Facebook requieren Graph API autenticada.
- **Dedupe:** 117 clusters (325 eventos involucrados, 208 reducciones → 272 únicos); 1 cluster same-source legítimo (El Jefe del Jefe, slug de Plateanet), ninguno por fuzzy débil. Joins nuevos: Sol Feige (Cual Pinta + Eleven Flow), Mateo Moreno (Articket + Eleven Flow + Punto), Tan Biónica (municipal + Articket + Punto + Cual Pinta + Eleven Flow), Felicitas Colina (Cual Pinta + Eleven Flow).
- **Corrección de falsos positivos (festival):** Eleven Flow titula cada película "41 FESTIVAL INTERNACIONAL DE CINE - <película>" y el prefijo compartido hizo que el fuzzy cross-source uniera films distintos (la primera corrida colapsó 6 clusters con 3-6 películas cada uno). Se corrigió `lib/dedupe.py` con dos guardas: `_series_prefix_conflict` rechaza el match cuando el prefijo común tiene ≥3 tokens y las colas difieren; y el union-find impide que un bridge cross-source una dos títulos distintos de la misma fuente (regla same-source transitiva). Resultado: las 25 películas del Auditorium quedan separadas, 9 unen con su gemela de Eleven Flow y el sitio no pierde films.
- **Corrección tras verificación independiente:** el verificador detectó que la guarda same-source transitiva partía clusters correctos (Patricia Lucas, Amniótika) y que Hairspray quedaba duplicado entre venues. Se corrigió: la guarda acepta señales fuertes (slug de ticketera compartido, contención de tokens del núcleo, título de un solo token); `extract_slug` usa el primer segmento en Ticketek (su URL termina con el venue, no con el evento); el join por slug ahora cruza venues; el ruido de edición ("Vol. 3", "Volumen III", "Edición III") se ignora para el matching; y Cual Pinta toma la sala del Auditorium nombrada en la descripción ("sala Jorge Laureti"). Los 5 casos del verificador quedaron como regresión en `tests/test_wave3_semantic_duplicates.py`.
- **Venues:** `data/venues.json` pasó de 41 a 73 venues. Se sumaron alias para Roxy Radio City, Brewhouse Puerto, Auditorium, Teatro Vorterix, Quba cafe del mar, Sala Café Teatral Emilio Alfaro, Foyer, POLIDEPORTIVO, Gran Hotel Provincial, Mute Club/Ruta 11 Alfar y The County ("Buenos Aires 7600"), más 20 venues nuevos (Antares, Brewhouse Olavarria, Nevermind, Club Méle, Bohr, Hoffen, Hops, Glow, Estelares La Perla, Heller, Club Einstein, hoteles, Dickens, Sarasanegro, Plaza Mitre, Bahia Varese, etc.). Resolución: 474/480; los 6 sin resolver son direcciones sueltas de Cual Pinta, el nombre de productora de Bombo (`Antesala`) y el typo "Mar de Plata" de Eleven Flow.
- **Sitio:** build con `--today 2026-10-24`: **241 filas próximas, 31 del finde, 50 venues, 0 tripletas duplicadas**; las etiquetas Cual Pinta, Eleven Flow y Passline aparecen en la página.
- **Pendiente:** Cual Pinta agrega ~73 fichas por corrida; con los collectors en paralelo el pipeline quedó en 264-363 s según la red (antes 813 s secuencial). Passline depende de una lista curada de venues. Plateanet sigue necesitando acuerdo o carga manual.

## 9. Ola 4 de fuentes (v6)

Corrida real del 2026-10-24T18:58Z, end-to-end con `run_pipeline.py` (**395,6 s**; los 16 collectors corren en paralelo). Fetch real, solo lectura. La ola suma dos fuentes: **Qué Hacemos** (metabuscador con API abierta) y **Chauvin** (plataforma Fanz).

| Fuente | Crudos | Normalizados | Notas |
|---|---:|---:|---|
| Municipal (EMTUR) | 73 | 73 | Música + festivales |
| Articket | 63 | 63 | Vendedor dominante |
| CultuTickets | 19 | 19 | Brew House |
| Club TRI | 21 | 21 | Detalle de sala |
| Venti | 12 | 12 | Quba, Sheraton/La Vin, Zwan, Casinos |
| Ticketek | 9 | 9 | Bendu Arena, Teatro Tronador, Radio City |
| Bombo | 7 | 7 | Mute Club de Mar y The County |
| Punto Mar del Plata | 78 | 78 | Agenda local con link de venta |
| Auditorium | 39 | 39 | 7 páginas + ficha por actividad |
| Teatro Colón | 28 | 28 | Página mensual de octubre |
| TuEntrada | 1 | 1 | PAREN LA MANO en el Polideportivo |
| Cual Pinta | 73 | 73 | Sitemap + ficha JSON-LD |
| Eleven Flow | 53 | 53 | Listado + `MusicEvent` JSON-LD |
| Passline | 4 | 4 | Lista curada de venues |
| **Qué Hacemos** | **133** | **133** | **API abierta por ventanas de fecha; 94 con precio y 133 con link; puente a Plateanet/Dogma/Alpogo/Bandsintown** |
| **Chauvin (Fanz)** | **12** | **12** | **`__NEXT_DATA__` + JSON-LD; fechas UTC → ART** |
| **Total** | **626** | **626** | **313 únicos post-dedupe** |

- **Qué Hacemos:** el descubrimiento va por `GET /api/v1/events/?province=Buenos Aires&date_from=...&date_to=...&limit=1000` en **ventanas de 4 días** sobre un horizonte de 180 días (45 requests). El endpoint no tiene filtro de ciudad ni paginación: la ciudad se filtra en el cliente y, si una ventana toca el tope de 1000, se parte recursivamente por fecha. El registro completo ya trae `price`, `link`, `source`, `venue` y `address`, así que **no hay request por evento**. Filtro music-first: se conservan `recital`, `festival` y `electronica`; los `otro` entran solo si el link es de un vendedor musical (`passline.com`, `getdogma.app`, `alpogo.com`). Resultado: recital 85, electrónica 18, festival 18, otro 12. La fuente **no publica hora** (`time` queda nulo) y `ticket_url` viene siempre nulo: el link de venta se deriva de `link` y el vendedor del host. Aporta **15 eventos de vendedores que no tocamos** (Plateanet 2, Dogma 6, Bandsintown 4, Alpogo 3) más 5 de Passline que las páginas de venue no exponen.
- **Corrección de rendimiento:** la primera versión pedía el detalle por evento (`/events/{id}`). La latencia medida fue 0,1–20 s por request y la corrida se fue a **577 s**. Con ventanas de fecha el mismo inventario entra en 45 requests y la corrida bajó a **395,6 s**.
- **Chauvin (Fanz):** el home server-rendered trae `__NEXT_DATA__.props.pageProps.events` con el inventario completo del tenant (12 eventos) en un solo request. `Dates[].start` viene en **UTC** y se convierte a ART (-03): SUONA `2026-10-31T00:00:00Z` es el viernes 30/10 a las 21:00. `cheapestVisibleTicket` es nulo en los 12, así que el precio sale del JSON-LD `Event.offers.price` de la ficha (12 requests). 6 de los 12 ya estaban cubiertos por Punto/Cual Pinta/municipal/Articket; los otros 6 son nuevos (4 musicales: Cabaret Concert, Soy Sofía, Festival de Voces Creativas, Joystik).
- **Passline (acompañante descartado):** ampliar la lista de venues no aporta. Las páginas `/venue/<slug>` sólo enlazan **4** eventos hoy (Roomie 2, Zwan 1, Jones 1), los marginales existen como ficha pero no están enlazados desde ningún venue, `sitemap.xml` no lista eventos y `/eventos` sigue detrás de Queue-it. Esos eventos entran igual por Qué Hacemos con `seller=Passline`.
- **Descartados en el spike:** **ticketmas.ar** devuelve 429 + Vercel Security Checkpoint en home, `robots.txt` y ficha (no se evade); sus shows ya entran por Club TRI, Cual Pinta y Punto. **Abbey Road** tiene 8 eventos vigentes y **0 marginales**. **Séptimo Fuego** (8 marginales) y **Cuatro Elementos** (10 eventos) son Fanz pero casi todo teatro/infantil: fuera de scope. **Fever** tiene 6 eventos reales, 3 marginales y 2 ya están en Qué Hacemos; aporta 1 solo (The Jazz Room Nueva Orleans).
- **Dedupe:** 141 clusters (454 eventos involucrados → 313 únicos). Los 9 clusters del festival ahora unen **tres** filas (Auditorium + Eleven Flow + Qué Hacemos) sin mezclar películas distintas; el único cluster same-source es Solomun (Bandsintown + Dogma, mismo día y sala en Mute). Qué Hacemos participa en 92 clusters.
- **Venues:** `data/venues.json` pasó de 73 a **79** venues. Se sumaron `Color Humano`, `Baum Playa Grande`, `Stadium Complejo La Normandina`, `Teatro El Telón`, `Teatro Victoria` y `La Carpa`, más los alias `Glow`, `Alfar` y `Casino Central`. Resolución: **612/626**; los 14 sin resolver son nombres de ciudad de Bandsintown ("Mar de Plata", "Mar del Plata"), zonas ("Playa Grande"), la productora de Bombo (`Antesala`), una dirección suelta de Cual Pinta ("Av. Luro 2451") y un evento sin venue.
- **Sitio:** build con `--today 2026-10-24`: **282 filas próximas, 36 del finde, 61 venues, 0 tripletas duplicadas**; las etiquetas Qué Hacemos y Chauvin aparecen en la página.
- **Suite:** **547 tests** en verde (487 de la ola 3 + 15 de Qué Hacemos + 39 de Fanz + 2 de sellers + 4 de aceptación de la ola 4). Los tests de aceptación de las olas 2 y 3 se volvieron agnósticos a los totales del snapshot (consistencia interna + invariantes estructurales) para que cada ola no los rompa.
- **Pendiente:** Qué Hacemos no expone hora ni link de compra directo; el `source` del evento queda como `quehacemos` aunque el vendedor real sea Plateanet/Dogma/etc. (el `seller` sí es correcto). Fanz queda con un solo tenant curado; sumar Séptimo Fuego o Cuatro Elementos es una línea, pero hoy son teatro/infantil.

## 10. Correcciones de agenda (v7)

Pares duplicados reportados en el sitio publicado (S4) y la dirección de Casa
Chasqui (S3c). Medido con el snapshot versionado de la rama (743 eventos, copia
estable en `/tmp/cmdp-run/data-before/events_normalized.json`): el dedupe pasa
de **187 a 190 clusters** (504 eventos en clusters, eran 488), **0 clusters
previos rotos** y **12 clusters nuevos o ampliados**.

Una revisión independiente encontró un falso positivo del pase de fila de
artista: en Auditorio 20/12, «CANCIONES DEL ALMA» (Plateanet 32489) se unía al
show de «ENSAMBLE PIZZICATO» (Plateanet 33381) porque la agenda ya tenía una
fila de artista en ese cluster. El pase ahora exige identidad de ficha: si la
fila trae su propio `ticket_url` y ningún miembro comparte ese slug, no une; y
si el cluster ya tiene otra fila de artista sola de la misma agenda, tampoco,
salvo que el título del show nombre a ambos (CCAVE 11/12). «Nicolas Rada»
sigue uniendo a Nick Warren; «Wild Nothing» sigue uniendo a «Mardel Pop»
(Brew House 13/02) porque no trae ficha ni otra fila de artista de Qué Hacemos
que lo contradiga. Medido de nuevo sobre el snapshot actual (756 eventos,
`data/events_normalized.json`): el dedupe pasa de **201 a 206 clusters** contra
`origin/main` (557 eventos en clusters, eran 536), **0 clusters previos rotos**
y **15 clusters nuevos o ampliados**. El único cambio de membresía de esta
corrección es el falso positivo: «CANCIONES DEL ALMA» vuelve a su tarjeta y
«ENSAMBLE PIZZICATO» conserva la suya.

- **Reglas nuevas:** el slug de Flashpass toma el segmento después de
  `/eventos/` (Dogma agrega un segmento de vendedor; une Mind Against); un
  nombre de fiesta de dos tokens ya no es «débil» por tener un token corto (une
  Fiesta Plop Bom); el mismo conjunto de tokens en otro orden une «Nick Warren
  - Sunset Night» con «Sunset Night - Nick Warren»; una fila de competidor que
  es solo un nombre de artista se une al único evento con ficha real de su sala
  y fecha, con guardas de horario y de identidad de ficha (no si trae su propia
  página de venta o si la agenda ya publicó otra fila de artista sola; Nicolas
  Rada dentro de Sunset Night); la marca más una palabra de formato o de sala
  une «WASABI FEST» con «WASABI La Fiesta mas Picante» y «Sunset en Gardens»
  con «SUNSET ELECTRÓNICA»; y «Seru Girán por Lebón y Aznar» acredita a David
  Lebón en el título.
- **Uniones nuevas fuera de los pares reportados**, para juzgar falsos
  positivos: CCAVE 11/12 «Isla Mujeres» + «Mora y los Metegoles» (el cluster
  que L7 de `fuentes-sin-link.md` dejó abierto), Dogma→Flashpass 12/12 «Vuelos
  1er Aniversario» + «Fideles» (la misma ficha de venta) y «Miguelle and Tons»
  dentro del evento de UMANO 22/01 que ya figuraba como duplicado en L6.
  Quedan separados el contraejemplo de la fila de artista (REY GARUFA 20:00 vs
  LA KUPPE 23:59, Brew House 26/12) y «WASABI AFTER BEACH».
- **Casa Chasqui (S3c):** el único dato del corpus es
  `address: "Zona Complejo Universitario, Mar del Plata"` del crudo de Qué
  Hacemos; el registro guarda «Zona Complejo Universitario» (sin ciudad, como
  el resto) para que la ficha muestre «Dónde» y «Cómo llegar». No hay calle ni
  altura en ninguna fuente del repo.
