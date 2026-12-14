"""Camara con lector de codigos de barras nativo (ML Kit) para Flet.

El control `ScanView` dibuja la vista previa de la camara y avisa por
`on_detect` cada vez que el telefono reconoce un codigo. El evento entrega un
JSON con el texto leido y el formato:

    {"code": "7591234567890", "format": "ean13"}

La deteccion ocurre en el dispositivo: no se envia ninguna imagen a internet.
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
