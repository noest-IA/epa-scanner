"""Camara con ML Kit y diagnostico Bluetooth del reloj para Flet.

El control `ScanView` dibuja la vista previa de la camara y avisa por
`on_detect` cada vez que el telefono reconoce un codigo. El evento entrega un
JSON con el texto leido y el formato:

    {"code": "7591234567890", "format": "ean13"}

La deteccion ocurre en el dispositivo: no se envia ninguna imagen a internet.

`RelojView` no dibuja nada: expone al panel Python el Bluetooth del telefono
(escanear, conectar por direccion, leer GATT, escuchar notificaciones), la
sesion multimedia que oye los botones del reloj, la escucha de cambios de
volumen (para ver la rueda) y los perfiles Bluetooth conectados.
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

    Si se pasa ``page`` se invoca por la sesion de la pagina directamente
    (``page.session.invoke_method``), sin depender de que el control resuelva
    su ancestro ``page`` (los controles dentro de un dialogo pueden perderlo).
    """

    on_tecla: Optional[ft.ControlEventHandler["RelojView"]] = None
    on_volumen: Optional[ft.ControlEventHandler["RelojView"]] = None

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

    async def _llamar(
        self, method_name: str, arguments=None, page=None, timeout=10
    ):
        if page is not None:
            return await page.session.invoke_method(
                self._i, method_name, arguments, timeout=timeout
            )
        return await self._invoke_method(
            method_name=method_name, arguments=arguments
        )

    async def estado(self, page=None) -> dict:
        """Estado del Bluetooth: encendido, apagado, sin permiso..."""
        return self._dict(await self._llamar("estado", page=page))

    async def escanear(self, segundos: int = 12, page=None) -> dict:
        """Busca dispositivos BLE cercanos y devuelve sus anuncios."""
        res = await self._llamar(
            "escanear", {"segundos": int(segundos)}, page=page
        )
        return self._dict(res)

    async def dispositivos(self, page=None) -> dict:
        """Dispositivos que el telefono ya conoce (emparejados o conectados)."""
        return self._dict(await self._llamar("dispositivos", page=page))

    async def notificar(self, titulo: str, texto: str, page=None) -> dict:
        """Muestra una notificacion de Android (el reloj puede reenviarla)."""
        res = await self._llamar(
            "notificar", {"titulo": str(titulo), "texto": str(texto)}, page=page
        )
        return self._dict(res)

    async def mic(self, activar: bool, page=None) -> dict:
        """Usa (o libera) el microfono del manos libres Bluetooth (HFP/SCO)."""
        res = await self._llamar("mic", {"activar": bool(activar)}, page=page)
        return self._dict(res)

    async def hablar(self, texto: str, page=None) -> dict:
        """Lee un texto en voz alta por el manos libres; espera a que termine."""
        res = await self._llamar(
            "hablar", {"texto": str(texto)}, page=page, timeout=35
        )
        return self._dict(res)

    async def mensaje(self, device_id: str, texto: str, page=None) -> dict:
        """Envia un mensaje al reloj (messagePush 2/18 por el canal Duofit)."""
        res = await self._llamar(
            "protocolo",
            {
                "id": str(device_id),
                "accion": "mensaje",
                "hex": str(texto),
            },
            page=page,
            timeout=35,
        )
        return self._dict(res)

    async def conectar(self, device_id: str, page=None) -> dict:
        """Conecta, lee servicios GATT y datos estandar; luego desconecta."""
        res = await self._llamar(
            "conectar", {"id": str(device_id)}, page=page
        )
        return self._dict(res)

    async def escuchar(
        self, device_id: str, segundos: int = 15, page=None
    ) -> dict:
        """Se suscribe a las notificaciones del reloj y anota lo que llegue."""
        res = await self._llamar(
            "escuchar",
            {"id": str(device_id), "segundos": int(segundos)},
            page=page,
        )
        return self._dict(res)

    async def teclas(self, activar: bool = True, page=None) -> dict:
        """Abre/cierra la sesion multimedia que oye los botones del reloj."""
        res = await self._llamar(
            "teclas", {"activar": bool(activar)}, page=page
        )
        return self._dict(res)

    async def volumen(self, activar: bool = True, page=None) -> dict:
        """Escucha cambios de volumen del telefono (prueba de la rueda)."""
        res = await self._llamar(
            "volumen", {"activar": bool(activar)}, page=page
        )
        return self._dict(res)

    async def voz(self, segundos: int = 5, page=None) -> dict:
        """Prueba el microfono del reloj por Bluetooth (HFP/SCO).

        Abre la ruta de comunicacion, graba unos segundos con AudioRecord y
        devuelve los niveles y si se detecto voz y por que dispositivo salio.
        """
        res = await self._llamar(
            "voz", {"segundos": int(segundos)}, page=page
        )
        return self._dict(res)

    async def perfiles(self, page=None) -> dict:
        """Lista los perfiles Bluetooth conectados ahora mismo."""
        return self._dict(await self._llamar("perfiles", page=page))

    async def protocolo(
        self,
        device_id: str,
        accion: str = "diagnostico",
        datos_hex: str = "",
        page=None,
    ) -> dict:
        """Prueba el protocolo Duofit Pro (tramas DF/FD por 6E400001/2/3).

        Acciones: diagnostico, funciones, bind, hora, ajustes, historial,
        pasos, tiempo_real, buscar, info, raw (con ``datos_hex``) y mensaje
        (``datos_hex`` es el texto a enviar al reloj con messagePush).
        """
        res = await self._llamar(
            "protocolo",
            {
                "id": str(device_id),
                "accion": str(accion),
                "hex": str(datos_hex),
            },
            page=page,
        )
        return self._dict(res)

    async def cancelar(self, page=None) -> dict:
        """Corta escaneo/conexion BLE sin cerrar la sesion de teclas."""
        return self._dict(await self._llamar("cancelar", page=page))

    async def detener(self, page=None) -> dict:
        """Corta escaneo, conexion y sesion de teclas en curso."""
        return self._dict(await self._llamar("detener", page=page))
