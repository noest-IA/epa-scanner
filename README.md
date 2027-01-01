# Escáner de códigos EPA (Venezuela)

App en Python + Flet que identifica productos del catálogo de **EPA Venezuela**
de tres maneras: con la **cámara**, dictando el **número con la voz** o
escribiéndolo en el **teclado**.

Muestra nombre, categoría, precio, disponibilidad e imagen, y un botón para
abrir la ficha en `ve.epaenlinea.com`.

| Dato | Valor |
|---|---|
| Códigos únicos | **7.242** |
| Códigos con formato `VE-xxxxxxx` | 7.229 |
| Con imagen | 7.242 |
| Disponibles | 5.192 |
| Moneda | USD |

## Cómo encuentra el artículo

Del código que muestra la ficha (`VE-2432348`) lo que importa es el **número**:
`2432348`, `VE-2432348` y `ve 2432348` dan el mismo resultado.

Ese número puede llegar de tres formas:

| Entrada | Ejemplo | Cómo funciona |
|---|---|---|
| Cámara (código de barras) | EAN de la etiqueta | el video se analiza con ML Kit **dentro del teléfono** (sin internet) y el resultado se cruza con el catálogo |
| Cámara (número impreso) | `2432348` escrito en la etiqueta | cada 1,6 s se toma una foto y ML Kit Text Recognition busca números de 6 a 9 cifras; se acepta cuando aparece en dos fotos seguidas |
| Voz | «dos cuatro tres dos tres cuatro ocho» o «código … punto» | el reconocedor del teléfono pasa voz a texto y `voz.py` convierte las palabras en dígitos; con «código» empieza a grabar y con «punto» cierra y busca |
| Teclado | `2432348` | se busca directo |
| Buscar por nombre | «taladro», «pintura» | en la misma casilla: si no es un número, sale la lista de artículos (nombre, marca, precio) y se toca el que sea |

La misma casilla sirve para todo: si lo escrito es un número (o `VE-2432348`) va directo a la ficha; si son letras, abre la **búsqueda de productos** con los resultados en vivo. El botón 🔍 de la cabecera abre ese buscador con lo que haya escrito.

**Dictado por palabras clave**: al dictar (con el micrófono del teléfono o del reloj) se puede decir **«código»** (o «códigos») para empezar a grabar y **«punto»** (o «punto final») para terminar de grabar y lanzar la búsqueda. Por ejemplo: «código dos cuatro tres dos tres cuatro ocho punto». Los dígitos dichos entre ambas palabras se van acumulando en la casilla aunque el reconocedor los devuelva en frases separadas; el dictado directo de dígitos sin palabras clave sigue funcionando igual que antes. En manos libres, mientras se está grabando no se pausa por silencio y tampoco se busca hasta oír «punto».

El número del artículo (`VE-2432348`) va **impreso como texto**, no dentro de un
código de barras propio: por eso la app lee las dos cosas. Un número leído del
texto que no exista en el catálogo solo se avisa en la línea de estado, sin
abrir el panel *Vincular*.

EPA no publica los códigos de barras de fábrica en su catálogo, así que cuando
llega un EAN que no está vinculado la app abre el panel **Vincular**: buscas el
artículo, lo tocas y el vínculo `EAN → código interno` queda guardado para
siempre (tabla `ean_map`). También resuelve sola, por heurística, las etiquetas
que rellenan el código interno con ceros (`0001000242865` → `100024286`) o que
lo embeben en un código más largo.

## Ver los datos

El botón **▤** de la cabecera abre la pantalla *Datos del catálogo*:

- lista los 7.242 códigos (disponibles primero) y busca por nombre, marca o
  número mientras escribes;
- al tocar un artículo se abre la misma ficha del escáner (precio, foto,
  enlace a `ve.epaenlinea.com`);
- al pie muestra un **diagnóstico**: total de códigos, ruta de la base, si la
  cámara está encendida y con permiso, el error nativo si lo hubiera, el
  estado de la voz y la última lectura de la cámara.

Ese diagnóstico es lo primero que hay que mirar si la cámara o el micrófono no
responden en un teléfono concreto: dice exactamente qué pieza falló.

## Reloj Bluetooth: dictado y respuesta

El botón ⌚ de la cabecera (solo en el APK) abre el panel *Reloj Bluetooth*.
La app usa el reloj Duofit Pro (`E69b_d-watch_dfk[ultra]_sstyle1_240x296_doufit
pro-v1.2`) para **dictar el código por su micrófono** y **recibir la respuesta
en el reloj y en el teléfono**; no hay botones de diagnóstico en el panel:

- **Conectar el reloj**: pulsa **Buscar por Bluetooth** (escanea 12 s en modo
  de baja latencia) y toca el reloj en la lista, o escribe su dirección MAC /
  toca un dispositivo que ya conoce el teléfono. Hay que **cerrar Duofit Pro**
  (mejor forzando su cierre en Ajustes → Apps) antes de buscar: mientras el
  reloj está conectado a su app deja de anunciarse por Bluetooth. El campo de
  dirección acepta `AA:BB:CC:DD:EE:FF`, `AA-BB-…` o 12 dígitos seguidos.
  Al conectar se leen los servicios y características GATT (UUID y
  propiedades) y los datos estándar legibles (nombre, modelo, firmware,
  fabricante, batería). La MAC del reloj se guarda en el teléfono
  (`reloj.json`) para las siguientes sesiones.
- **Botones del reloj**: al conectar se activa sola la sesión multimedia de
  Android que oye las teclas del reloj (`PLAY_PAUSE`, `NEXT`, `PREVIOUS`, …)
  y se mantiene activa aunque se cierre el panel. La tecla `PLAY` inicia o
  detiene el dictado y `PAUSE` lo detiene; en el panel hay un selector por
  tecla (`PLAY`, `PAUSE`, `NEXT`, `PREVIOUS`, `STOP`, `CAMERA`,
  `HEADSET_HOOK`, `VOLUME_UP`, `VOLUME_DOWN`) para elegir qué hace cada una
  (*dictar código*, *alternar dictación*, *detener dictación* o *ignorar*).
  La elección se guarda en `atajos_reloj.json`.
- **Micrófono del reloj (manos libres)**: **al conectar el reloj la app
  empieza a dictar sola**, exactamente igual que si se pulsara el botón del
  micrófono (no hace falta pulsar PLAY ni el micrófono). Si el reloj está como
  manos libres Bluetooth (HFP/SCO), dirige la captura a su micrófono con
  `AudioManager` (ruta SCO en Android 12+ o `startBluetoothSco` en versiones
  anteriores, con unos reintentos breves mientras Android expone el
  dispositivo); si no hay HFP, dicta por el micrófono del teléfono. En modo
  manos libres el dictado es continuo: la app saluda por voz, escucha códigos
  uno tras otro (también «código … punto»), libera el reconocedor entre frase
  y frase para no quedar sorda mientras se habla, se pone **En pausa** al oír
  «pausa» o «terminar» y se reanuda con «activar». Las palabras clave toleran
  variantes como «códigos», «código» o «punto final».
- **Respuesta en el teléfono**: al encontrar el artículo se muestra su ficha
  (como siempre) y se envía una notificación de Android con nombre, precio,
  disponibilidad y código; si no se encuentra, también se avisa.
- **Respuesta en el reloj**: la app lee la respuesta en voz alta por el
  altavoz del reloj (`TextToSpeech` con audio de comunicación) y además envía
  un mensaje al reloj con el protocolo propietario Duofit (`messagePush`,
  comando 2 / subcomando 18 por el servicio `6E400001`, escritura
  `6E400002` y notificación `6E400003`). El payload es `[13, 0, 0] + texto
  UTF-8` (máx. 196 bytes) dentro de una trama `DF` en trozos de 20 bytes; el
  detalle del formato está en
  [`docs/reloj-protocolo-mensaje.md`](docs/reloj-protocolo-mensaje.md).
- **Autoarranque**: si el teléfono ya vinculó el reloj antes, al abrir la app
  (3 s después) comprueba si hay manos libres conectado y, si lo hay, activa
  las teclas y empieza a dictar solo. Al conectar el reloj desde el panel
  también se activan las teclas y, si hay HFP/SCO, arranca el dictado.

El reloj solo habla el protocolo propietario Duofit (`6E400001/2/3`, tramas
`DF`/`FD`); no tiene cámara ni un canal estándar de texto. La vista que habla
con el Bluetooth se monta en el overlay de la página (fuera del panel
emergente), así que abrir, cerrar y reabrir el panel no rompe sus llamadas ni
la escucha de botones. Las lecturas largas del GATT se pueden seleccionar y
copiar.

## Latido en la pantalla principal

Debajo del estado hay una línea pequeña que se refresca sola cada pocos
segundos y resume lo que el teléfono está viendo de verdad:

```
cam: enc=sí perm=sí error=ninguno · fotogramas=48 fotos=9 · barras=1 textos=1 · voz: listo
```

- `fotogramas` son las imágenes de video que se analizan (solo código de
  barras) y `fotos` las capturas hechas cada 1,6 s (código de barras **y**
  número impreso, con toda la resolución y la rotación ya corregida).
- `barras` cuenta los códigos de barras reconocidos y `textos` los números
  impresos aceptados. Si los dos se quedan en `0` con `fotos` subiendo, el
  problema está en el encuadre o en la etiqueta, no en la app.
- Si llega un evento que no se puede interpretar, aparece además
  `crudo: …` con el texto tal cual llegó.
- Si la voz falla, muestra el error real (`ValueError: …`,
  `TimeoutError: …`), el permiso de micrófono que reporta el teléfono y si
  hay modelo de español descargado para dictar **sin internet**.

La misma información se ve sobre la propia imagen de la cámara
(`fotogramas=… · fotos=… · barras=… · textos=…`), así que no hace falta entrar
en menús.

El micrófono funciona como botón de dos toques: el primero empieza a escuchar
(y el icono se vuelve ⏹), el segundo deja de escuchar y aprovecha lo que ya se
oyó. Mientras escucha, la línea de estado va mostrando lo que el teléfono
entiende (`Oigo: 243`), así se ve al instante si el micrófono está captando.

## Estructura

```
epa-scanner/
  scraper/ve_scraper.py        extractor Venezuela (Magento GraphQL) -> SQLite + CSV
  app/src/main.py              interfaz Flet (cámara + voz + teclado)
  app/src/lookup.py            motor de resolución (interno + externo)
  app/src/paths.py             base del APK: CSV de assets -> SQLite local
  app/src/voz.py               palabras en español -> dígitos
  app/ext/epa_scan/            extensión Flutter: cámara + ML Kit (barras y texto)
                               y reloj Duofit (BLE + teclas + HFP/SCO + TTS)
  app/pyproject.toml           configuración de `flet build`
  app/src/assets/epa_ve.csv    catálogo empaquetado (2,4 MB)
  tests/                       pruebas sin red ni cámara
  .github/workflows/           compilación del APK en GitHub Actions
```

La cámara y la voz son **nativas**: la extensión `epa_scan` usa
`camera` + `google_mlkit_barcode_scanning` + `google_mlkit_text_recognition`
(ML Kit) y la voz usa `flet-stt` (`speech_to_text`, el reconocedor del
sistema). Ni las imágenes ni el audio salen del teléfono, y los dos lectores
de ML Kit vienen dentro del APK: funcionan sin internet.

## 1. Construir la base de códigos

Solo librería estándar:

```powershell
cd scraper
python ve_scraper.py                    # Venezuela, catálogo completo
python ve_scraper.py --page-size 400 --delay 0.4
```

| Flag | Para qué sirve |
|---|---|
| `--delay 0.4` | Segundos entre peticiones. Súbelo si aparece `HTTP 429`. |
| `--resume` | Continúa desde la última página guardada. |
| `--max-pages N` | Prueba rápida con N páginas. |
| `--rebuild-only` | No descarga nada: regenera catálogo y CSV desde lo ya guardado. |
| `--reset` | Borra la base y empieza de cero. |

`ve.epaenlinea.com` corre Magento y expone el catálogo por GraphQL; el `sku` de
GraphQL es exactamente el «Código:» de la ficha. El extractor abre sesión
primero (cookies) y después consulta por páginas.

## 2. Ejecutar en el escritorio

```powershell
pip install -r requirements.txt
flet run app/src/main.py
```

Sin la extensión nativa no hay cámara, pero el teclado, el buscador y el panel
*Vincular* funcionan: sirve para probar la interfaz.

## 3. Compilar el APK

### GitHub Actions (recomendada, sin instalar nada)

1. Repo → **Actions** → **Build APK** → **Run workflow**.
2. Al terminar, entra al run y descarga el artefacto `epa-scanner-apk`.
3. Descomprime y instala `app-release.apk` en el teléfono.

El workflow instala JDK 17, Python 3.12 y Flet 1.1.4, y compila con
`flet build apk --permissions camera microphone`.

### En tu máquina

```powershell
cd app
flet build apk --permissions camera microphone
```

Requiere JDK 17 y el SDK de Android. El resultado queda en `app/build/apk`.

Al arrancar por primera vez, la app convierte el CSV empaquetado en una base
SQLite propia (los assets del APK son de solo lectura). Son 7.242 filas: menos
de un segundo.

### Permisos

| Permiso | Para qué |
|---|---|
| `CAMERA` | leer el código de barras con ML Kit |
| `RECORD_AUDIO` | dictar el número del artículo |
| `MODIFY_AUDIO_SETTINGS` | dirigir el micrófono y el altavoz al manos libres del reloj (HFP/SCO) |
| `POST_NOTIFICATIONS` | mostrar la respuesta como notificación de Android (Android 13+) |
| `BLUETOOTH_SCAN` | buscar dispositivos BLE (conexión con el reloj, Android 12+) |
| `BLUETOOTH_CONNECT` | conectarse, leer el GATT y enviar mensajes al reloj (Android 12+) |
| `ACCESS_FINE_LOCATION` | escaneo BLE en Android 11 y anteriores |
| `BLUETOOTH` / `BLUETOOTH_ADMIN` | escaneo BLE en Android 11 y anteriores (los aporta `universal_ble` con `maxSdkVersion=30`) |

Si el teléfono niega un permiso, la app sigue funcionando con las otras dos
entradas y lo avisa en pantalla.

## 4. Pruebas

```powershell
python tests/test_lookup.py    # motor de resolución
python tests/test_paths.py     # CSV de assets -> base del APK
python tests/test_voz.py       # palabras en español -> dígitos y «código … punto»
python tests/test_ui.py        # construcción de la UI y flujos
```

`test_lookup` cubre: código interno exacto, solo números, ruido (mayúsculas,
espacios, guiones), EAN sin mapear, EAN vinculado, GTIN con y sin dígito
verificador válido, relleno de ceros, código embebido, búsqueda manual y
deduplicación por SKU.

`test_ui` construye todos los controles de Flet (que validan tipos al crearse) y
ejercita cámara (con un doble de prueba), dictado, panel de resultado, panel
*Vincular*, buscador de productos, reloj Duofit (conexión, GATT, atajos de
botones, micrófono manos libres, dictado continuo con pausa/activar, TTS,
notificación y mensaje `messagePush`, con un doble del control nativo y una
prueba de las llamadas por la sesión de la página) e historial, sin abrir
ventana ni usar el teléfono.

## Compatibilidad

- **Flet 1.1.4** (probado con Flutter 3.47.9). `page.launch_url` ya no existe: se
  usa el servicio `ft.UrlLauncher()`. Los permisos se declaran al compilar, no
  desde Python.
- **camera 0.11.4** + **google_mlkit_barcode_scanning 0.15.0** (ML Kit):
  Android 6.0+ (API 23).
- **flet-stt 0.3.0**: usa el servicio de voz del sistema. En Android sin datos
  funciona si el idioma español está descargado (Ajustes → Voz → Reconocimiento
  sin conexión).
- **universal_ble 3.1.0**: Bluetooth LE (escaneo, GATT, notificaciones) para
  conectar el reloj y enviarle mensajes `messagePush`. Fijado en 3.1.0 porque
  3.1.1+ arrastra `bluez 0.9` → `dbus 0.8`, incompatible con el `battery_plus`
  de Flet 1.1.4 (`dbus 0.7`). El plugin Java propio (`EpaRelojPlugin`) abre una
  `MediaSession` en pausa para oír las teclas multimedia de los botones, lista
  los dispositivos Bluetooth conocidos, dirige la captura y la voz al manos
  libres (HFP/SCO), lee la respuesta con `TextToSpeech` y muestra la
  notificación Android con el resultado.

## Notas de uso responsable

- `robots.txt` del sitio permite el catálogo de productos; el extractor respeta
  el ritmo con `--delay` y reintenta con backoff ante `429`.
- Uso personal o interno. No redistribuyas el catálogo ni lo uses para revender
  datos.
