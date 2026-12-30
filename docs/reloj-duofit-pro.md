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
[1:3]   longitud total de la trama (big endian)
[3]     command id (byte)
[4]     versión del protocolo (1)
[5]     subcomando (byte)
[6:8]  longitud del payload (big endian)
[8..]  payload
```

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
  conectar** al reloj (el botón "Probar botones" queda para detenerla y
  volver a abrirla); al cerrar el panel se cierra con ella.
- En la app, cada tecla tiene un atajo configurable en el panel del reloj
  (ver `TECLAS_RELOJ` en `app/src/main.py`): por defecto
  `PLAY` alterna la dictación (lo mismo que tocar el micrófono) y `PAUSE`
  la detiene. La elección se guarda en `atajos_reloj.json` dentro de la
  carpeta de datos del APK y se vuelve a cargar al arrancar.

## 5. Rueda de volumen y perfiles Bluetooth

La rueda del reloj no genera notificaciones BLE por `6E400003` ni teclas de
`MediaSession`: Android cambia el volumen multimedia directamente (por AVRCP
o HID). Para observarla, el plugin nativo registra un `ContentObserver` sobre
`Settings.System` mientras «Probar rueda» está activo y compara el volumen de
los flujos de música, timbre, notificaciones, alarma y llamada. Cada cambio se
emite como evento `volumen` con `nombre`, `anterior`, `nivel`, `maximo` y
`sube`; el panel lo muestra como `VOLUMEN MUSICA: 7 → 8 (máx 15)`.

«Perfiles Bluetooth» consulta `BluetoothManager.getConnectedDevices` para los
perfiles clásicos y GATT (HFP, A2DP, AVRCP, HID, GATT, etc.) y devuelve la
lista de dispositivos conectados; el panel marca con `← reloj` los que
coinciden con la MAC conectada. Así se ve si la rueda entra por HID, AVRCP o
por otro perfil.
