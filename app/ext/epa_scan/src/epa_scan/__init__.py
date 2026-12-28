"""Camara con ML Kit y diagnostico Bluetooth del reloj para Flet.

El control `ScanView` dibuja la vista previa de la camara y avisa por
`on_detect` cada vez que el telefono reconoce un codigo. El evento entrega un
JSON con el texto leido y el formato:

    {"code": "7591234567890", "format": "ean13"}

La deteccion ocurre en el dispositivo: no se envia ninguna imagen a internet.

`RelojView` no dibuja nada: expone al panel Python el Bluetooth del telefono
(escanear, conectar por direccion, leer GATT, escuchar notificaciones) y la
sesion multimedia que oye los botones del reloj.
"""

from typing import Optional

import json

import flet as ft


@ft.control("EpaScanView")
class ScanView(ft.LayoutControl):
    """Vista de camara con lector de codigos de barras (ML Kit)."""

    on_detect: Optional[ft.ControlEventHandler["ScanView"]] = None

    async def torch(self) -> str:
        """Enciende o apaga la linterna. Devuelve on/off/unavailable."""
        result = await self._invoke_method(method_name="torch")
        return str(result or "unavailable")

    async def start(self) -> None:
        """Reanuda la camara (por ejemplo al cerrar un panel)."""
        await self._invoke_method(method_name="start")

    async def stop(self) -> None:
        """Detiene la camara para no gastar bateria con un panel abierto."""
        await self._invoke_method(method_name="stop")

    async def status(self) -> dict:
        """Estado real de la camara: encendida, permiso y error.

        Sirve para el diagnostico en pantalla cuando la camara no responde.
        """
        result = await self._invoke_method(method_name="status")
        if isinstance(result, str):
            try:
                return json.loads(result)
            except ValueError:
                return {"raw": result}
        return result or {}


@ft.control("EpaRelojView")
class RelojView(ft.LayoutControl):
    """Diagnostico del reloj Bluetooth (BLE): escanear, GATT y teclas.

    No dibuja nada: es el puente hacia el Bluetooth del telefono y hacia la
    MediaSession que escucha las teclas multimedia. Todos los metodos
    devuelven un dict con ``ok`` y, si falla, ``error``.
    """

    on_tecla: Optional[ft.ControlEventHandler["RelojView"]] = None

    @staticmethod
    def _dict(result) -> dict:
        if isinstance(result, dict):
            return result
        if isinstance(result, str):
            try:
                data = json.loads(result)
            except ValueError:
                return {"ok": False, "error": result}
            if isinstance(data, dict):
                return data
        return {"ok": False, "error": "sin respuesta del teléfono"}

    async def estado(self) -> dict:
        """Estado del Bluetooth: encendido, apagado, sin permiso..."""
        return self._dict(await self._invoke_method(method_name="estado"))

    async def escanear(self, segundos: int = 12) -> dict:
        """Busca dispositivos BLE cercanos y devuelve sus anuncios."""
        res = await self._invoke_method(
            method_name="escanear", arguments={"segundos": int(segundos)}
        )
        return self._dict(res)

    async def dispositivos(self) -> dict:
        """Dispositivos que el telefono ya conoce (emparejados o conectados)."""
        return self._dict(await self._invoke_method(method_name="dispositivos"))

    async def conectar(self, device_id: str) -> dict:
        """Conecta, lee servicios GATT y datos estandar; luego desconecta."""
        res = await self._invoke_method(
            method_name="conectar", arguments={"id": str(device_id)}
        )
        return self._dict(res)

    async def escuchar(self, device_id: str, segundos: int = 15) -> dict:
        """Se suscribe a las notificaciones del reloj y anota lo que llegue."""
        res = await self._invoke_method(
            method_name="escuchar",
            arguments={"id": str(device_id), "segundos": int(segundos)},
        )
        return self._dict(res)

    async def teclas(self, activar: bool = True) -> dict:
        """Abre/cierra la sesion multimedia que oye los botones del reloj."""
        res = await self._invoke_method(
            method_name="teclas", arguments={"activar": bool(activar)}
        )
        return self._dict(res)
