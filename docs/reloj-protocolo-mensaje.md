# Protocolo Duofit Pro: enviar un mensaje al reloj (messagePush)

Documento derivado del análisis de la APK `Duofit Pro-2.0.1` (JADX) del
reloj Duofit Pro y del parser de tramas del código de la app Escáner EPA
(`reloj.dart`, `_protocolo` / `procesarDf`). Sirve para enviar un mensaje
desde la app Escáner EPA al reloj, por ejemplo la respuesta del escáner
(código encontrado, nombre, precio, etc.).

## 1. Canal

El reloj se conecta por GATT con el servicio Duofit:

- Servicio: `6E400001-B5A3-F393-E0A9-E50E24DCCA9F`
- Escritura: `6E400002-B5A3-F393-E0A9-E50E24DCCA9F`
- Notificación: `6E400003-B5A3-F393-E0A9-E50E24DCCA9F`

Las tramas del protocolo se escriben en la característica de escritura
(`6E400002`) en trozos de 20 bytes. El reloj contesta con una trama `FD`
(ACK).

## 2. Formato de trama `DF`

Para tramas `DF` (solicitud), el parser del proyecto lee:

| offset | tamaño | contenido |
|---:|---:|---|
| [0] | 1 | `0xDF` (223) |
| [1:3] | 2 | longitud total (big endian) = `payload_len + 5` |
| [3] | 1 | suma (checksum): `(suma de todos los demás bytes) & 0xFF` |
| [4] | 1 | id del comando |
| [5] | 1 | versión del protocolo (1) |
| [6] | 1 | subcomando |
| [7:9] | 2 | longitud del payload (big endian) |
| [9:] | payload_len | payload |

Para `messagePush`: comando = `2` (`COMMAND_ID_SETTING_ORDER`),
subcomando = `18` (`0x12`).

Para la trama `FD` (ACK) el layout es: `[0]=0xFD`, `[1:3]=total`,
`[3]=checksum`, `[4]=cmd`, `[5]=key`, `[6:8]=idx`, `[8]=estado`.

## 3. Payload de messagePush

`SettingIssuedUtils.messagePush(int type, String content)`:

- `content` se convierte a UTF-8 y se trunca a 196 bytes.
- El payload tiene 3 bytes de cabecera: `[type, 0, 0]`, seguidos de los bytes
  del contenido UTF-8.

El tipo `13` corresponde a "Other" (mensaje genérico). Por ejemplo, para
enviar `"Código VE-2432348: Taladro"`:

```python
import struct

def frame_df(cmd, sub, payload):
    total = len(payload) + 5
    body = bytes([cmd, 1, sub]) + struct.pack(">H", len(payload)) + payload
    pre = bytes([0xDF]) + struct.pack(">H", total)
    checksum = (sum(pre) + sum(body)) & 0xFF
    return pre + bytes([checksum]) + body

def message_push_frame(text, msg_type=13):
    content = text.encode("utf-8")[:196]
    payload = bytes([msg_type, 0, 0]) + content
    return frame_df(2, 18, payload)
```

Verificación con el ejemplo conocido del protocolo (`DF 00 09 B0 19 01
00 00 04 AA 00 00 00`):

```python
frame = frame_df(25, 0, bytes([0xAA, 0x00, 0x00, 0x00]))
hexs = " ".join(f"{b:02X}" for b in frame)
assert hexs.startswith("DF 00 09 B0 19 01 00 00 04 AA 00 00 00"), hexs
```

## 4. Verificación

- La trama resultante debe empezar por `DF 00 <len> <checksum> 02 01 12 <plen_hi> <plen_lo>`.
- Envíala por la característica de escritura `6E400002` en trozos de 20
  bytes (igual que las demás tramas del protocolo).
- El reloj debería responder con una trama `FD` (ACK) o con un `DF`
  (confirmación).

## 5. Referencias en el código de Duofit Pro

- `com.lianhezhuli.doufitpro.ble.IssuedUtil#getSendByte`
- `com.lianhezhuli.doufitpro.ble.SettingIssuedUtils#messagePush`
- `com.lianhezhuli.doufitpro.ble.MsgPushHelper#onAppMsgReceive`

Y en el código de la app Escáner EPA (Dart):

- `app/ext/epa_scan/src/flutter/epa_scan/lib/src/reloj.dart`
  (`_protocolo`, `procesarDf`, `_tramaAck`)
