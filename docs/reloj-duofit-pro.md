# Análisis de la APK Duofit Pro (reloj)

Documento con los hallazgos de la decompilación JADX de `Duofit Pro-2.0.1`
sobre el reloj BLE y sus teclas multimedia. Sirve para entender qué datos
está disponible y cómo se controla el reloj desde la app del escáner.

## 1. Conexión BLE

- **Servicio:** `6E400001-B5A3-F393-E0A9-E50E24DCCA9F`
- **Características:**
  - `6E400002-B5A3-F393-E0A9-E50E24DCCA9F` (write)
  - `6E400003-B5A3-F393-E0A9-E50E24DCCA9F` (notify)
- **Estándar GATT** (leíbles sin protocolo "issued"):
  - `00002A19-0000-1000-8000-00805F9B34FB` (batería)
  - `00002A26-0000-1000-8000-00805F9B34FB` (firmware/visión)
  - `00002A27-0000-1000-8000-00805F9B34FB` (visión)
  - `00002A28-0000-1000-8000-00805F9B34FB` (función del dispositivo)
  - `00002A25-0000-1000-8000-00805F9B34FB` (plataforma)
  - Servicios: `0000180A-0000-1000-8000-00805F9B34FB` (versión),
    `0000180F-0000-1000-8000-00805F9B34FB` (batería)
- **OTA:** servicio `6E40FF01-B5A3-F393-E0A9-E50E24DCCA9E`, characteristic
  write `6E40FF02-B5A3-F393-E0A9-E50E24DCCA9E`.

## 2. Protocolo de tramas ("issued")

Las tramas de control usan el header `0xDF` (solicitud) o `0xFD` (respuesta).

Solicitud (`IssuedUtil.getSendByte`):
```
[0]     0xDF (ACK_HEADER = -33)
[1:3]   longitud total de la trama (big endian) = payload_len + 5
[3]     checksum (suma de todos los demás bytes & 0xFF)
[4]     command id (byte)
[5]     versión del protocolo (1)
[6]     subcomando (byte)
[7:9]   longitud del payload (big endian)
[9..]   payload
```

Para `messagePush`: comando `2`, subcomando `18`, payload `[13, 0, 0] + texto
UTF-8` (máx. 196 bytes). Ver `docs/reloj-protocolo-mensaje.md`.

Comandos (`CommandID`):
| id | comando |
|---:|---|
| 1 | OTA |
| 2 | orden de ajustes (setting order) |
| 3 | enlazar bangle (bandle) |
| 4 | desenlazar (unbandle) |
| 5 | información deportiva (sport info) |
| 6 | reset |
| 7 | test de fábrica |
| 8 | reloj/alarm clock |
| 9 | ajustes del dispositivo |
| 10 | leer flash |
| 11 | test del dispositivo |
| 12 | control del dispositivo |
| 13 | restaurar fábrica |
| 15 | cara de reloj |
| 17 | recordatorio de bebida |
| 18 | nueva recordatorio |
| 19 | OTA nueva |
| 20 | recordatorio sedentario |
| 25 | obtener funciones |
| 26 | obtener función |

## 3. Teclas multimedia

El plugin nativo (`EpaRelojPlugin`) recibe los media keys del reloj y los
reenvía al teléfono con el nombre legible:

| KeyEvent | nombre enviado |
|---|---|
| `KEYCODE_MEDIA_PLAY` | PLAY |
| `KEYCODE_MEDIA_PLAY_PAUSE` | PLAY_PAUSE |
| `KEYCODE_MEDIA_PAUSE` | PAUSE |
| `KEYCODE_MEDIA_NEXT` | NEXT |
| `KEYCODE_MEDIA_PREVIOUS` | PREVIOUS |
| `KEYCODE_MEDIA_STOP` | STOP |
| `KEYCODE_MEDIA_FAST_FORWARD` | FAST_FORWARD |
| `KEYCODE_MEDIA_REWIND` | REWIND |
| `KEYCODE_VOLUME_UP` | VOLUME_UP |
| `KEYCODE_VOLUME_DOWN` | VOLUME_DOWN |
| `KEYCODE_CAMERA` | CAMERA |
| `KEYCODE_HEADSETHOOK` | HEADSET_HOOK |

## 4. Uso desde la app del escáner

- Cerrar Duofit Pro mientras el reloj esté conectado: sin esto el reloj no
  se anuncia en el escaneo BLE.
- El reloj debe estar encendido y cerca del teléfono.
- Si no se anuncia, conectar por dirección MAC (12 dígitos hexadecimales).
- Las teclas multimedia solo llegan como eventos "tecla" cuando la sesión
  multimedia del teléfono está activa. Esa sesión **se abre sola al
  conectar** al reloj y se mantiene activa aunque se cierre el panel.
- En la app, cada tecla tiene un atajo configurable en el panel del reloj
  (ver `TECLAS_RELOJ` en `app/src/main.py`): por defecto
  `PLAY` pide dictar el código y `PAUSE` detiene la dictación. La elección se
  guarda en `atajos_reloj.json` dentro de la carpeta de datos del APK y se
  vuelve a cargar al arrancar.
- El **micrófono del reloj** se usa como manos libres Bluetooth (HFP/SCO):
  el plugin nativo (`micReloj`) pone `MODE_IN_COMMUNICATION` y dirige la
  captura al dispositivo SCO (`setCommunicationDevice` en Android 12+ o
  `startBluetoothSco` en versiones anteriores; si el dispositivo SCO aún no
  aparece, espera hasta 2,5 s a que Android lo exponga). Al conectar el reloj
  la app **inicia el dictado sola**, igual que el botón del micrófono: usa el
  micrófono del reloj si hay HFP/SCO (reintentando unos segundos tras la
  conexión BLE) y, si no, el del teléfono. No hace falta pulsar PLAY ni el
  micrófono. El reconocedor del sistema escucha en modo continuo, se libera entre
  frase y frase (`cancel`) para no quedar sorda 8 s, y la app habla por el
  altavoz del reloj (`hablar` con `TextToSpeech` y
  `USAGE_VOICE_COMMUNICATION`). El dictado entiende las palabras clave
  «codigo» (empieza a grabar) y «punto» (cierra la grabacion y busca),
  aceptando variantes por prefijo («codigos», «punto final»), tanto en manos
  libres como en el microfono del telefono; los digitos sueltos siguen
  funcionando sin palabras clave.
- La **respuesta** se muestra en el teléfono (ficha + notificación Android),
  se lee por voz y se envía al reloj con `messagePush` (comando 2,
  subcomando 18, payload `[13,0,0]+UTF-8` por `6E400002` en trozos de
  20 bytes). La MAC del reloj se recuerda en `reloj.json`.

## 5. Rueda de volumen y perfiles Bluetooth (análisis)

La rueda del reloj no genera notificaciones BLE por `6E400003` ni teclas de
`MediaSession`: Android cambia el volumen multimedia directamente (por AVRCP
o HID). El plugin nativo conserva soporte de `ContentObserver` sobre
`Settings.System` (eventos `volumen` con `nombre`, `anterior`, `nivel`,
`maximo` y `sube`) y de listado de dispositivos conectados por perfil
(`BluetoothManager.getConnectedDevices`: HFP, A2DP, AVRCP, HID, GATT, etc.),
aunque el panel actual de la app ya no muestra botones de diagnóstico para
ellos: la app queda centrada en la conexión al reloj y en el flujo de
dictado/respuesta.
