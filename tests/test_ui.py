#!/usr/bin/env python3
"""Prueba de humo de la interfaz, sin Flutter ni camara real.

Construye todos los controles de Flet (que validan sus propios tipos al
crearse) y ejercita el flujo camara / voz / teclado / vincular contra una base
temporal, usando dobles de prueba para la camara y el reconocedor de voz.

Ejecutar:  python tests/test_ui.py
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "app" / "src"))
sys.path.insert(0, str(ROOT / "tests"))

import flet as ft  # noqa: E402

import main as app_module  # noqa: E402
from test_lookup import build_fixture  # noqa: E402


class FakePage:
    """Superficie minima de ft.Page que usa la app."""

    def __init__(self) -> None:
        self.title = ""
        self.padding = 0
        self.scroll = None
        self.horizontal_alignment = None
        self.theme_mode = None
        self.theme = None
        self.dark_theme = None
        self.bgcolor = None
        self.services: list = []
        self.controls: list = []
        self.overlay: list = []
        self.dialogs: list = []
        self.updates = 0

    def add(self, *controls) -> None:
        self.controls.extend(controls)

    def update(self) -> None:
        self.updates += 1

    def run_task(self, handler, *args, **kwargs):
        return asyncio.get_running_loop().create_task(handler(*args, **kwargs))

    def show_dialog(self, dialog) -> None:
        dialog.open = True
        self.dialogs.append(dialog)

    def pop_dialog(self):
        if not self.dialogs:
            return None
        dialog = self.dialogs.pop()
        dialog.open = False
        return dialog


class FakeScanner(ft.Column):
    """Sustituye al control nativo: solo anota start/stop/torch."""

    def __init__(self, on_detect=None, **kwargs) -> None:
        super().__init__(controls=[], **kwargs)
        self.on_detect = on_detect
        self.started = 0
        self.stopped = 0
        self.torch_state = "off"

    async def start(self) -> None:
        self.started += 1

    async def stop(self) -> None:
        self.stopped += 1

    async def torch(self) -> str:
        self.torch_state = "on" if self.torch_state == "off" else "off"
        return self.torch_state

    async def status(self) -> dict:
        return {
            "running": self.started > self.stopped,
            "permission": True,
            "torch": self.torch_state == "on",
            "error": "",
        }


class FakeReloj(ft.Column):
    """Doble del control nativo del reloj: respuestas BLE prefijadas."""

    estado_inicial = {"ok": True, "ble": "poweredOn", "plataforma": "android"}

    def __init__(self, on_tecla=None, on_volumen=None, **kwargs) -> None:
        super().__init__(controls=[], **kwargs)
        self.on_tecla = on_tecla
        self.on_volumen = on_volumen
        self.estado_res = dict(type(self).estado_inicial)
        self.escanear_res = {
            "ok": True,
            "dispositivos": [
                {
                    "id": "AA:BB:CC:DD:EE:FF",
                    "nombre": "PRO 11 ULTRA 3 SET",
                    "rssi": -55,
                    "servicios": ["0000fee7-0000-1000-8000-00805f9b34fb"],
                    "fabricante": ["0x0e1a:0x0102"],
                    "datos": {},
                    "emparejado": False,
                },
                {
                    "id": "11:22:33:44:55:66",
                    "nombre": "",
                    "rssi": -80,
                    "servicios": [],
                    "fabricante": [],
                    "datos": {},
                    "emparejado": False,
                },
            ],
            "total": 2,
            "error": "",
        }
        self.conectar_res = {
            "ok": True,
            "servicios": [
                {
                    "uuid": "6e400001-b5a3-f393-e0a9-e50e24dcca9e",
                    "caracteristicas": [
                        {
                            "uuid": "6e400002-b5a3-f393-e0a9-e50e24dcca9e",
                            "propiedades": ["write", "writeWithoutResponse"],
                        },
                        {
                            "uuid": "6e400003-b5a3-f393-e0a9-e50e24dcca9e",
                            "propiedades": ["notify"],
                        },
                    ],
                },
                {
                    "uuid": "0000180f-0000-1000-8000-00805f9b34fb",
                    "caracteristicas": [
                        {
                            "uuid": "00002a19-0000-1000-8000-00805f9b34fb",
                            "propiedades": ["read"],
                        }
                    ],
                },
            ],
            "lecturas": ["Batería (2a19): 84 %"],
            "error": "",
        }
        self.escuchar_res = {
            "ok": True,
            "paquetes": [
                {
                    "uuid": "6e400003-b5a3-f393-e0a9-e50e24dcca9e",
                    "hex": "AB 00 04 FF 92 01",
                    "ascii": "·",
                }
            ],
            "suscritos": ["6e400003-b5a3-f393-e0a9-e50e24dcca9e"],
            "error": "",
        }
        self.teclas_res = {"ok": True, "estado": "ok"}
        self.mic_res = {"ok": True, "reloj": True}
        self.hablar_res = {"ok": True}
        self.notificar_res = {"ok": True}
        self.mensaje_res = {"ok": True}
        self.volumen_res = {"ok": True, "estado": "7/15"}
        self.perfiles_res = {
            "ok": True,
            "perfiles": [
                {
                    "codigo": 7,
                    "perfil": "GATT",
                    "direccion": "AA:BB:CC:DD:EE:FF",
                    "nombre": "PRO 11 ULTRA 3 SET",
                },
                {
                    "codigo": 12,
                    "perfil": "AVRCP control",
                    "direccion": "12:34:56:78:9A:BC",
                    "nombre": "Audífonos",
                },
            ],
            "error": "",
        }
        self.voz_res = {
            "ok": True,
            "segundos": 5,
            "perfiles": [
                {
                    "codigo": 1,
                    "perfil": "Auriculares (HFP, manos libres)",
                    "direccion": "AA:BB:CC:DD:EE:FF",
                    "nombre": "PRO 11 ULTRA 3 SET",
                }
            ],
            "dispositivo_elegido": {
                "tipo": 3,
                "tipo_nombre": "Bluetooth SCO (manos libres HFP)",
                "nombre": "PRO 11 ULTRA 3 SET",
                "direccion": "AA:BB:CC:DD:EE:FF",
                "bluetooth": True,
            },
            "dispositivo_ruteado": {
                "tipo": 3,
                "tipo_nombre": "Bluetooth SCO (manos libres HFP)",
                "nombre": "PRO 11 ULTRA 3 SET",
                "direccion": "AA:BB:CC:DD:EE:FF",
                "bluetooth": True,
            },
            "ruta_bluetooth": True,
            "metodo": "setCommunicationDevice",
            "fuente": "VOICE_COMMUNICATION",
            "muestras": 80000,
            "bloques": 50,
            "max_db": -18.5,
            "prom_db": -38.2,
            "picos": 14,
            "voz": True,
            "error": "",
        }
        self.protocolo_res = {
            "ok": True,
            "accion": "diagnostico",
            "servicio": "6e400001-b5a3-f393-e0a9-e50e24dcca9f",
            "uart": {
                "servicio": "6e400001-b5a3-f393-e0a9-e50e24dcca9f",
                "escritura": "6e400002-b5a3-f393-e0a9-e50e24dcca9f",
                "notificacion": "6e400003-b5a3-f393-e0a9-e50e24dcca9f",
            },
            "version": 1,
            "lecturas": [
                "Versión protocolo (2a27): V1.2 · 56 31 2E 32"
            ],
            "enviado": [
                "pedir funciones (25/0) → "
                "DF 00 05 B0 19 01 00 00 00 04 AA 00 00 00"
            ],
            "eventos": [
                {
                    "tipo": "rx",
                    "hex": "DF 00 09 B0 19 01 00 00 04 AA 00 00 00",
                    "ascii": "·",
                },
                {
                    "tipo": "DF",
                    "cmd": 25,
                    "key": 0,
                    "largo": 4,
                    "valida": True,
                    "hex": "DF 00 09 B0 19 01 00 00 04 AA 00 00 00",
                    "payload": "AA 00 00 00",
                    "ascii": "·",
                    "detalle": "FUNCIONES · BLE3, hora24 · 4 B",
                },
                {
                    "tipo": "FD",
                    "cmd": 3,
                    "key": 0,
                    "indice": 0,
                    "estado": 1,
                    "valida": True,
                    "hex": "FD 00 05 06 03 00 00 00 01",
                    "detalle": "VINCULAR (bind) · OK · idx=0",
                },
            ],
            "error": "",
        }
        self.dispositivos_res = {
            "ok": True,
            "dispositivos": [
                {
                    "direccion": "AA:BB:CC:DD:EE:FF",
                    "nombre": "PRO 11 ULTRA 3 SET",
                    "emparejado": True,
                    "conectado": True,
                },
                {
                    "direccion": "12:34:56:78:9A:BC",
                    "nombre": "Audífonos",
                    "emparejado": True,
                    "conectado": False,
                },
            ],
        }
        self.escaneos: list[int] = []
        self.conectados: list[str] = []
        self.escuchas: list[tuple[str, int]] = []
        self.teclas_llamadas: list[bool] = []
        self.volumen_llamadas: list[bool] = []
        self.perfiles_llamadas: int = 0
        self.voz_llamadas: list[int] = []
        self.protocolos: list[tuple[str, str, str]] = []
        self.mic_llamadas: list[bool] = []
        self.hablado: list[str] = []
        self.notificados: list[tuple[str, str]] = []
        self.mensajes: list[tuple[str, str]] = []
        self.vinculados: int = 0
        self.detenidos: int = 0
        self.cancelados: int = 0
        self.teclas_activas: bool = False
        self.volumen_activas: bool = False
        self.paginas: list = []

    def _pagina(self, page) -> None:
        self.paginas.append(page)

    async def estado(self, page=None) -> dict:
        self._pagina(page)
        return dict(self.estado_res)

    async def escanear(self, segundos: int = 12, page=None) -> dict:
        self._pagina(page)
        self.escaneos.append(segundos)
        return dict(self.escanear_res)

    async def dispositivos(self, page=None) -> dict:
        self._pagina(page)
        self.vinculados += 1
        return dict(self.dispositivos_res)

    async def conectar(self, device_id: str, page=None) -> dict:
        self._pagina(page)
        self.conectados.append(device_id)
        return dict(self.conectar_res)

    async def escuchar(
        self, device_id: str, segundos: int = 15, page=None
    ) -> dict:
        self._pagina(page)
        self.escuchas.append((device_id, segundos))
        return dict(self.escuchar_res)

    async def teclas(self, activar: bool = True, page=None) -> dict:
        self._pagina(page)
        self.teclas_llamadas.append(activar)
        self.teclas_activas = activar
        return dict(self.teclas_res)

    async def volumen(self, activar: bool = True, page=None) -> dict:
        self._pagina(page)
        self.volumen_llamadas.append(activar)
        if self.volumen_res.get("ok"):
            self.volumen_activas = activar
        return dict(self.volumen_res)

    async def perfiles(self, page=None) -> dict:
        self._pagina(page)
        self.perfiles_llamadas += 1
        return dict(self.perfiles_res)

    async def voz(self, segundos: int = 5, page=None) -> dict:
        self._pagina(page)
        self.voz_llamadas.append(segundos)
        return dict(self.voz_res)

    async def protocolo(
        self,
        device_id: str,
        accion: str = "diagnostico",
        datos_hex: str = "",
        page=None,
    ) -> dict:
        self._pagina(page)
        self.protocolos.append((device_id, accion, datos_hex))
        return dict(self.protocolo_res)

    async def mic(self, activar: bool = True, page=None) -> dict:
        self._pagina(page)
        self.mic_llamadas.append(activar)
        return dict(self.mic_res)

    async def hablar(self, texto: str, page=None) -> dict:
        self._pagina(page)
        self.hablado.append(texto)
        return dict(self.hablar_res)

    async def notificar(
        self, titulo: str, texto: str, page=None
    ) -> dict:
        self._pagina(page)
        self.notificados.append((titulo, texto))
        return dict(self.notificar_res)

    async def mensaje(
        self, device_id: str, texto: str, page=None
    ) -> dict:
        self._pagina(page)
        self.mensajes.append((device_id, texto))
        return dict(self.mensaje_res)

    async def cancelar(self, page=None) -> dict:
        self._pagina(page)
        self.cancelados += 1
        return {"ok": True}

    async def detener(self, page=None) -> dict:
        self._pagina(page)
        self.detenidos += 1
        if self.teclas_activas:
            self.teclas_llamadas.append(False)
            self.teclas_activas = False
        if self.volumen_activas:
            self.volumen_llamadas.append(False)
            self.volumen_activas = False
        return {"ok": True}


class SttRoto:
    """Doble de flet_stt con el motor averiado: initialize() lanza error."""

    @property
    def page(self):
        return object()

    async def initialize(self, **_opciones) -> bool:
        raise ValueError("motor ausente")

    async def has_permission(self) -> bool:
        return True


class SttFrases:
    """Doble de flet_stt que devuelve una frase distinta en cada escucha."""
    def __init__(self, frases) -> None:
        self.frases = list(frases)
        self.cancelados = 0

    async def recognize_once(self, **_opciones) -> str:
        return self.frases.pop(0) if self.frases else ""

    async def cancel(self) -> None:
        self.cancelados += 1


class FakeStt:
    """Sustituye a flet_stt.FletStt: devuelve una frase fija."""
    def __init__(self, said: str = "", fail: str = "") -> None:
        self.said = said
        self.fail = fail
        self.ready = 0
        self.offline = "unavailable"
        self.options: dict = {}
        self.stopped = 0
        self.cancelled = 0

    async def initialize(self, **_opciones) -> bool:
        self.ready += 1
        return True

    async def offline_status(self, _locale: str = "") -> str:
        return self.offline

    async def recognize_once(self, **options):
        self.options = options
        if self.fail:
            raise app_module.flet_stt.SttError(self.fail)
        return self.said

    async def stop(self) -> None:
        self.stopped += 1

    async def cancel(self) -> None:
        self.cancelled += 1


def main() -> int:
    failures = 0

    def check(name: str, condition, detail="") -> None:
        nonlocal failures
        ok = bool(condition)
        print(f"{'PASS' if ok else 'FAIL'}  {name}" + (f"  ({detail})" if detail else ""))
        if not ok:
            failures += 1

    def eq(name: str, got, expected) -> None:
        nonlocal failures
        ok = got == expected
        print(f"{'PASS' if ok else 'FAIL'}  {name}: {got!r}")
        if not ok:
            print(f"      esperado: {expected!r}")
            failures += 1

    # --- normalizacion de lo que entrega el lector nativo ---------------- #
    eq("lector entrega JSON",
       app_module.parse_detection(json.dumps({"code": "7591234567890", "format": "ean13"})),
       ("7591234567890", "ean13"))
    eq("lector entrega dict",
       app_module.parse_detection({"code": " 2432348 ", "format": "code128"}),
       ("2432348", "code128"))
    eq("lector entrega texto plano",
       app_module.parse_detection("VE-2432348"), ("VE-2432348", ""))
    eq("lector entrega nada", app_module.parse_detection(None), ("", ""))

    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)

    with tempfile.TemporaryDirectory() as tmp:
        db = Path(tmp) / "fixture.sqlite"
        build_fixture(db)
        app_module.DB_PATH = db

        # --- sin camara ni voz (escritorio) ------------------------------ #
        app_module.HAS_SCANNER = False
        app_module.HAS_VOICE = False
        app_module.ScanView = None
        app_module.HAS_RELOJ = False
        app_module.RelojView = None

        page = FakePage()
        app = app_module.EpaScanner(page)
        app.build()
        check("UI agregada a la pagina", len(page.controls) == 1)
        check("sin camara no hay vista de escaneo", app.scanner is None)
        check("linterna oculta sin camara", not app.torch_button.visible)
        check("sin extension el boton del reloj esta oculto",
              not app.reloj_button.visible)
        app._open_reloj()
        check("sin extension no abre el panel del reloj",
              not app.reloj_panel.visible)

        async def run() -> None:
            await app.start()
            check("stats poblado", "Venezuela" in app.stats.value, app.stats.value)
            check("sin camara sugiere teclado", "micrófono" in app.status.value,
                  app.status.value)
            check("microfono activo al abrir (la voz se prueba al pulsar)",
                  app.mic.icon == ft.Icons.MIC, app.mic.tooltip)

            # sin flet-stt, el primer toque explica por que no hay voz
            await app._listen()
            check("sin voz avisa al pulsar",
                  "no está" in app.status.value, app.status.value)
            check("microfono marcado sin voz", app.mic.icon == ft.Icons.MIC_OFF)

            # con flet-stt pero con el motor roto, el error real se muestra
            app_module.HAS_VOICE = True
            app_module.flet_stt = SimpleNamespace(FletStt=SttRoto)
            app.stt = None
            await app._listen()
            check("voz muestra el error real", "motor ausente" in app.status.value,
                  app.status.value)
            check("voz informa el permiso del telefono",
                  "permiso micrófono: sí" in app.diag["voz"], app.diag["voz"])
            app_module.HAS_VOICE = False
            app_module.flet_stt = None
            app.stt = None

            # teclado: se escribe solo el numero, como en la ficha
            await app._handle_code("2432348", "teclado", force=True)
            check("tarjeta visible", app.result_card.visible)
            check("codigo VE encontrado por su numero",
                  "VE-2432348" in app.result_meta.value, app.result_meta.value)
            check("precio en dolares", app.result_price.value == "$35.90",
                  app.result_price.value)
            check("panel de resultado abierto", len(page.dialogs) == 1)
            check("uno de recientes", len(app.history.controls) == 1)

            app._close_sheet()
            check("panel de resultado cerrado", len(page.dialogs) == 0)

            # codigo de fabricante desconocido -> flujo vincular
            await app._handle_code("7501234567890", "camara", force=True)
            check("panel vincular visible", app.link_panel.visible)
            check("codigo pendiente guardado", app._pending_code == "7501234567890")

            app.search_field.value = "taladro"
            app._on_search(SimpleNamespace(control=app.search_field))
            check("candidatos listados", len(app.candidates.controls) >= 1,
                  f"{len(app.candidates.controls)}")

            chosen = app.catalog.search("100024880")[0]
            app._link(chosen)
            check("vinculo guardado", app.catalog.resolve("7501234567890") is not None)
            check("vinculos en stats", "1 vínculos" in app.stats.value, app.stats.value)
            check("panel cerrado tras vincular", not app.link_panel.visible)

            # voz: se dicta digito por digito
            stt = FakeStt(said="dos cuatro tres dos tres cuatro ocho")
            app_module.flet_stt = SimpleNamespace(FletStt=lambda: stt,
                                                  SttError=RuntimeError)
            app_module.HAS_VOICE = True
            await app._init_voice()
            check("voz inicializada", app.stt is stt and stt.ready == 1)

            await app._listen()
            check("dictado escribe el numero", app.field.value == "2432348",
                  app.field.value)
            check("dictado encuentra el articulo",
                  "VE-2432348" in app.result_meta.value, app.result_meta.value)
            check("microfono vuelve a su icono", app.mic.icon == ft.Icons.MIC)

            # voz sin numeros: avisa y no rompe
            app.stt = FakeStt(said="no tengo idea")
            await app._listen()
            check("dictado sin numeros avisa", "No entendí" in app.status.value,
                  app.status.value)

            app.stt = FakeStt(fail="no_result")
            await app._listen()
            check("dictado sin resultado avisa", "No se escuchó" in app.status.value,
                  app.status.value)

            # dictado por palabras clave: «codigo» graba y «punto» busca
            stt_clave = SttFrases([
                "código",
                "dos cuatro tres dos tres cuatro ocho",
                "punto",
            ])
            app.stt = stt_clave
            app.field.value = ""
            await app._listen()
            check("palabras clave: codigo graba y punto busca",
                  app.field.value == "2432348"
                  and "VE-2432348" in app.result_meta.value
                  and app._grabando_voz is False,
                  f"{app.field.value} {app.result_meta.value} "
                  f"{app._grabando_voz}")
            check("palabras clave: libera el reconocedor entre frases",
                  stt_clave.cancelados >= 3, stt_clave.cancelados)

            # en una sola frase: «codigo ... punto»
            app.stt = FakeStt(said="código dos cuatro tres dos tres cuatro ocho punto")
            app.field.value = ""
            await app._listen()
            check("palabras clave en una frase",
                  app.field.value == "2432348"
                  and "VE-2432348" in app.result_meta.value,
                  f"{app.field.value} {app.result_meta.value}")

            # sin «punto» no busca todavia; al acabar la escucha no deja colgado
            app.stt = SttFrases(["codigo 2432348"])
            app.field.value = ""
            app._grabando_voz = False
            app._buffer_voz = ""
            await app._dictar()
            check("palabras clave: guarda lo dictado sin buscar",
                  app.field.value == "2432348"
                  and app._grabando_voz is True
                  and app._buffer_voz == "2432348"
                  and "Grabando código" in app.status.value,
                  f"{app.field.value} {app._grabando_voz} "
                  f"{app._buffer_voz} {app.status.value}")
            app._grabando_voz = False
            app._buffer_voz = ""

            # lo que se va oyendo se muestra sin esperar al final
            app._on_partial(
                SimpleNamespace(data=json.dumps({"text": "dos cuatro tres"}))
            )
            check("parcial muestra los digitos", "Oigo: 243" in app.status.value,
                  app.status.value)

            # el segundo toque deja de escuchar y conserva lo ya oido
            stt_parar = FakeStt(said="2432348")
            app.stt = stt_parar
            app._listening = True
            app._mic_pressed()
            await asyncio.sleep(0.1)
            check("segundo toque detiene la escucha", stt_parar.stopped == 1,
                  f"stop={stt_parar.stopped} cancel={stt_parar.cancelled}")
            check("microfono listo tras detener", app.mic.icon == ft.Icons.MIC,
                  app.mic.icon)
            app._listening = False

            # numero leido del texto impreso que no existe: avisa sin panel
            app._close_sheet()
            await app._handle_code("9999999", "camara", force=True, via_text=True)
            check("texto desconocido no abre vincular", not app.link_panel.visible)
            check("texto desconocido avisa",
                  "no está en el catálogo" in app.status.value, app.status.value)

            # el mismo numero leido del texto si encuentra el articulo
            await app._handle_code("2432348", "camara", force=True, via_text=True)
            check("texto leido encuentra el articulo",
                  "VE-2432348" in app.result_meta.value, app.result_meta.value)
            app._close_sheet()

            # --- buscar productos por nombre ----------------------------- #
            check("un numero se reconoce como codigo", app._is_code("2432348"))
            check("VE- con guion tambien es codigo", app._is_code("VE-2432348"))
            check("un nombre no es codigo", not app._is_code("taladro"))
            check("nombre con cifras no es codigo", not app._is_code("taladro 1/2"))

            app.field.value = "taladro"
            await app._on_manual_submit()
            check("busqueda por nombre abre el panel", app.product_panel.visible)
            check("busqueda por nombre lista resultados",
                  len(app.product_list.controls) >= 1,
                  f"{len(app.product_list.controls)} filas")
            check("busqueda por nombre cuenta los resultados",
                  "artículo(s) para «taladro»" in app.product_count.value,
                  app.product_count.value)

            # tocar una fila abre su ficha
            elegido = app.catalog.search("taladro", limit=1)[0]
            app._pick_product(elegido)
            check("elegido de la lista abre la ficha", app.result_card.visible)
            check("elegido de la lista avisa", "Elegido:" in app.status.value,
                  app.status.value)
            check("elegido de la lista cierra el buscador",
                  not app.product_panel.visible)
            app._close_sheet()

            # el boton de la cabecera abre el buscador vacio
            app.field.value = ""
            app._open_products_click()
            check("boton de cabecera abre el buscador", app.product_panel.visible)
            check("buscador pide al menos 2 letras",
                  "2 letras" in app.product_count.value, app.product_count.value)

            # filtro en vivo: escribe y la lista se rehace
            app._on_product_search(
                SimpleNamespace(control=SimpleNamespace(value="taladro"))
            )
            check("filtro en vivo busca",
                  "artículo(s) para «taladro»" in app.product_count.value,
                  app.product_count.value)
            check("filtro en vivo deja el taladro",
                  len(app.product_list.controls) >= 1,
                  f"{len(app.product_list.controls)} filas")

            # sin resultados
            app._on_product_search(SimpleNamespace(control=SimpleNamespace(value="zzzz")))
            check("sin resultados avisa", "Sin resultados" in app.product_count.value,
                  app.product_count.value)
            app._close_sheet()

            # el numero escrito sigue yendo directo a la ficha
            app.field.value = "2432348"
            await app._on_manual_submit()
            check("el numero sigue resolviendo directo",
                  "VE-2432348" in app.result_meta.value, app.result_meta.value)
            app._close_sheet()

            # --- vista "Ver datos" ------------------------------------- #
            app._open_data()
            await asyncio.sleep(0.05)
            check("vista datos abierta", app.root.content is app.data_view)
            check("lista con el catalogo", len(app.data_list.controls) == 3,
                  f"{len(app.data_list.controls)}")
            check("resumen con el total", "3 códigos" in app.data_count.value,
                  app.data_count.value)
            check("diagnostico presente", "Catálogo:" in app.data_info.value,
                  app.data_info.value[:60])

            app.data_search.value = "taladro"
            app._on_data_search(SimpleNamespace(control=app.data_search))
            await asyncio.sleep(0.05)
            check("filtro en datos", "resultado" in app.data_count.value,
                  app.data_count.value)
            check("filtro deja el taladro", len(app.data_list.controls) >= 1)

            app._close_data()
            check("vuelve al escaner", app.root.content is app.main_view)

            if app.catalog is not None:
                app.catalog.close()

        loop.run_until_complete(run())
        check("la pagina se refresca", page.updates > 0, f"{page.updates} updates")

        # --- con camara (doble de prueba del control nativo) ------------- #
        app_module.HAS_SCANNER = True
        app_module.ScanView = FakeScanner
        page2 = FakePage()
        app2 = app_module.EpaScanner(page2)
        app2.build()
        check("vista de camara montada", isinstance(app2.scanner, FakeScanner))
        check("linterna visible con camara", app2.torch_button.visible)
        check("preview contiene la camara", app2.preview.content is app2.scanner)

        async def run_camera() -> None:
            from lookup import Catalog

            app2.catalog = Catalog(db)
            app2._refresh_stats()

            event = SimpleNamespace(
                data=json.dumps({"code": "2432348", "format": "ean13"})
            )
            await app2._on_detect(event)
            await asyncio.sleep(0.05)
            check("detectado por camara", app2.result_card.visible)
            check("el codigo leido se escribe en la casilla",
                  app2.field.value == "2432348", app2.field.value)
            check("camara detenida con panel abierto", app2.scanner.stopped == 1,
                  f"{app2.scanner.stopped}")
            check("la lectura queda en el diagnostico",
                  "2432348" in app2.diag.get("camara", ""),
                  app2.diag.get("camara", ""))
            check("se cuentan las lecturas", app2._detect_count == 1,
                  f"{app2._detect_count}")

            app2._close_sheet()
            await asyncio.sleep(0.05)
            check("camara reanudada al cerrar", app2.scanner.started >= 1,
                  f"{app2.scanner.started}")

            # mientras hay un panel abierto se ignoran lecturas nuevas
            await app2._handle_code("2432348", "teclado", force=True)
            await app2._on_detect(event)
            await asyncio.sleep(0.05)
            check("lecturas ignoradas con panel abierto", app2.scanner.stopped == 2,
                  f"{app2.scanner.stopped}")

            await app2._toggle_torch()
            check("linterna encendida",
                  app2.torch_button.icon == ft.Icons.FLASHLIGHT_ON)
            await app2._toggle_torch()
            check("linterna apagada",
                  app2.torch_button.icon == ft.Icons.FLASHLIGHT_OFF)

            app2.catalog.close()

        loop.run_until_complete(run_camera())

        # --- reloj Bluetooth: conexion, dictado y respuesta --- #
        app_module.HAS_SCANNER = False
        app_module.ScanView = None
        app_module.HAS_RELOJ = True
        app_module.RelojView = FakeReloj

        page3 = FakePage()
        app3 = app_module.EpaScanner(page3)
        app3.build()
        check("boton del reloj visible con la extension", app3.reloj_button.visible)
        check("vista del reloj creada y montada en el overlay",
              isinstance(app3.reloj_view, FakeReloj)
              and app3.reloj_view in page3.overlay)
        check("sin botones de diagnostico en la app",
              not any(
                  hasattr(app3, nombre)
                  for nombre in (
                      "reloj_btn_escuchar",
                      "reloj_btn_teclas",
                      "reloj_btn_protocolo",
                      "reloj_btn_raw",
                      "reloj_btn_volumen",
                      "reloj_btn_perfiles",
                      "reloj_btn_voz",
                  )
              ))

        async def run_reloj() -> None:
            from lookup import Catalog

            app3.catalog = Catalog(db)

            # El arranque automatico del dictado se comprueba aparte para que
            # las conexiones de esta prueba no lancen escuchas en segundo plano.
            auto_llamadas: list[bool] = []

            async def _auto_falso() -> None:
                auto_llamadas.append(True)

            original_auto = app3._iniciar_dictado_reloj
            app3._iniciar_dictado_reloj = _auto_falso

            # --- conectar al reloj --------------------------------------- #
            app3._open_reloj()
            await asyncio.sleep(0.05)
            check("panel del reloj abierto",
                  app3.reloj_panel.visible and len(page3.dialogs) == 1)
            hoja = page3.dialogs[0]
            cuerpo = hoja.content
            if isinstance(cuerpo, ft.SafeArea):
                cuerpo = cuerpo.content
            check("panel del reloj desplazable a pantalla completa",
                  hoja.fullscreen is True
                  and hoja.scrollable is True
                  and isinstance(cuerpo, ft.Container)
                  and isinstance(cuerpo.content, ft.Column)
                  and cuerpo.content.scroll == ft.ScrollMode.AUTO
                  and cuerpo.content.controls == [app3.reloj_panel],
                  f"{hoja.fullscreen} {hoja.scrollable}")
            check("vista del reloj reutilizada y fuera del panel",
                  isinstance(app3.reloj_view, FakeReloj)
                  and app3.reloj_view is not None
                  and app3.reloj_view not in app3.reloj_panel.content.controls)
            check("llamadas del reloj pasan la pagina",
                  bool(app3.reloj_view.paginas)
                  and all(p is page3 for p in app3.reloj_view.paginas))
            check("estado de Bluetooth encendido",
                  "Bluetooth encendido" in app3.reloj_estado.value,
                  app3.reloj_estado.value)
            check("atajos de teclas dentro del panel",
                  any(
                      isinstance(c, ft.Row) and getattr(c, "wrap", None) is True
                      for c in app3.reloj_panel.content.controls
                  ))

            view = app3.reloj_view
            view.mic_res = {"ok": True, "reloj": False}
            app3._reloj_buscar()
            await asyncio.sleep(0.05)
            check("escaneo pide 12 s", view.escaneos == [12], str(view.escaneos))
            check("consulta los dispositivos conocidos del telefono",
                  view.vinculados >= 2, str(view.vinculados))
            check("lista de dispositivos conocidos",
                  len(app3.reloj_conocidos.controls) == 3
                  and "AA:BB:CC:DD:EE:FF"
                  in app3.reloj_conocidos.controls[1].content.subtitle.value
                  and "conectado" in app3.reloj_conocidos.controls[1].content.subtitle.value,
                  str(len(app3.reloj_conocidos.controls)))
            check("lista con los dispositivos",
                  len(app3.reloj_lista.controls) == 2,
                  str(len(app3.reloj_lista.controls)))
            check("aviso de dispositivos",
                  "2 dispositivo(s)" in app3.reloj_estado.value,
                  app3.reloj_estado.value)

            # tocar la primera fila conecta y lee el GATT
            fila = app3.reloj_lista.controls[0]
            fila.content.on_click(None)
            await asyncio.sleep(0.05)
            check("conecta al dispositivo elegido",
                  view.conectados == ["AA:BB:CC:DD:EE:FF"],
                  str(view.conectados))
            detalle = app3.reloj_detalle.value
            check("GATT con servicio y caracteristica",
                  "6e400001-b5a3-f393-e0a9-e50e24dcca9e" in detalle
                  and "– 6e400003-b5a3-f393-e0a9-e50e24dcca9e [notify]" in detalle,
                  detalle[:220])
            check("GATT resume UUID corto",
                  "• 180f" in detalle and "– 2a19 [read]" in detalle,
                  detalle[:220])
            check("lectura de bateria",
                  "Batería (2a19): 84 %" in detalle, detalle[:220])
            check("MAC del reloj recordada al conectar",
                  app3._reloj_id == "AA:BB:CC:DD:EE:FF", app3._reloj_id)
            check("escucha de botones activa sola al conectar",
                  view.teclas_llamadas == [True] and view.teclas_activas,
                  str(view.teclas_llamadas))
            check("conectar el reloj lanza el dictado automatico",
                  auto_llamadas == [True], str(auto_llamadas))
            check("aviso de conexion con dictado y respuesta",
                  "Conectado" in app3.reloj_estado.value
                  and "PLAY" in app3.reloj_estado.value
                  and "reloj" in app3.reloj_estado.value,
                  app3.reloj_estado.value)

            # --- botones del reloj (teclas multimedia) ------------------- #
            llamadas = []
            original_mic = app3._mic_pressed
            original_run = app3._run
            original_stt = app3.stt
            app3._mic_pressed = lambda _e=None: llamadas.append("toggle")
            app3._run = lambda f: llamadas.append(f)
            app3.stt = FakeStt(said="2432348")
            check("PLAY por defecto pide dictar codigo",
                  app3._tecla_accion.get("PLAY") == "dictar codigo",
                  str(app3._tecla_accion.get("PLAY")))
            app3._on_reloj_tecla(
                SimpleNamespace(
                    data=json.dumps(
                        {"codigo": 13, "nombre": "PLAY", "accion": "DOWN"}
                    )
                )
            )
            check("PLAY con accion dictar codigo inicia dictado",
                  llamadas == [app3._listen], str(llamadas))
            llamadas.clear()
            app3._tecla_accion["PLAY"] = "alternar dictacion"
            app3._on_reloj_tecla(
                SimpleNamespace(
                    data=json.dumps(
                        {"codigo": 13, "nombre": "PLAY", "accion": "DOWN"}
                    )
                )
            )
            check("PLAY con accion alternar dictacion llama al micro",
                  llamadas == ["toggle"], str(llamadas))
            llamadas.clear()
            app3._tecla_accion["PLAY"] = "dictar codigo"
            app3._tecla_accion["PAUSE"] = "detener dictacion"
            app3._on_reloj_tecla(
                SimpleNamespace(
                    data=json.dumps(
                        {"codigo": 13, "nombre": "PAUSE", "accion": "DOWN"}
                    )
                )
            )
            check("PAUSE con accion detener dictacion para",
                  llamadas == [app3._stop_listening], str(llamadas))
            app3._mic_pressed = original_mic
            app3._run = original_run
            app3.stt = original_stt

            # --- microfono del reloj (HFP/SCO), TTS y avisos ------------- #
            view.mic_res = {"ok": True, "reloj": True}
            ok = await app3._mic_reloj(True)
            check("microfono del reloj detectado",
                  ok is True and view.mic_llamadas[-1] is True,
                  f"{ok} {view.mic_llamadas}")
            view.mic_res = {"ok": True, "reloj": False}
            ok = await app3._mic_reloj(True)
            check("sin manos libres usa el microfono del telefono",
                  ok is False and view.mic_llamadas[-1] is True,
                  f"{ok} {view.mic_llamadas}")
            await app3._mic_reloj(False)
            check("microfono liberado al terminar",
                  view.mic_llamadas[-1] is False, str(view.mic_llamadas))
            view.mic_res = {"ok": True, "reloj": True}

            # Al conectar empieza a dictar solo, igual que si se pulsara el
            # boton del microfono: con HFP usa el reloj y sin HFP el telefono.
            iniciados = []
            original_listen = app3._listen

            async def _falso_listen(_e=None, *, esperar_reloj=False) -> None:
                iniciados.append(esperar_reloj)

            app3._listen = _falso_listen
            app3._iniciar_dictado_reloj = original_auto
            view.mic_res = {"ok": True, "reloj": False}
            await app3._iniciar_dictado_reloj()
            check("conexion inicia el dictado aunque no haya HFP",
                  iniciados == [True], str(iniciados))
            view.mic_res = {"ok": True, "reloj": True}
            await app3._iniciar_dictado_reloj()
            check("conexion con HFP tambien inicia el dictado solo",
                  iniciados == [True, True], str(iniciados))
            app3._listen = original_listen
            app3._iniciar_dictado_reloj = _auto_falso
            # Para el resto de conexiones de esta prueba no hay HFP.
            view.mic_res = {"ok": True, "reloj": False}

            await app3._hablar("Hola desde el escaner")
            check("respuesta leida en voz alta por el reloj",
                  view.hablado[-1] == "Hola desde el escaner",
                  str(view.hablado))
            await app3._notificar("Titulo", "Texto")
            check("aviso de Android con el resultado",
                  view.notificados[-1] == ("Titulo", "Texto"),
                  str(view.notificados))
            await app3._mensaje_reloj("hola reloj")
            check("mensaje al reloj por messagePush",
                  view.mensajes[-1] == ("AA:BB:CC:DD:EE:FF", "hola reloj"),
                  str(view.mensajes))

            # _listen usa el reloj (manos libres) si hay HFP conectado
            stt_prev = app3.stt
            app3.stt = FakeStt(said="")
            dictado_reloj = []
            original_continuo = app3._dictar_continuo

            async def _falso_continuo() -> None:
                dictado_reloj.append(True)

            view.mic_res = {"ok": True, "reloj": True}
            app3._dictar_continuo = _falso_continuo
            await app3._listen()
            check("_listen dicta por el microfono del reloj",
                  dictado_reloj == [True]
                  and view.mic_llamadas[-2:] == [True, False]
                  and "reloj" in app3.status.value,
                  f"{dictado_reloj} {view.mic_llamadas} {app3.status.value}")

            # En el arranque automatico se reintenta el manos libres unas veces
            # antes de caer al microfono del telefono.
            dictado_reloj.clear()
            original_mic_reloj = app3._mic_reloj
            respuestas = [False, True]

            async def _mic_secuencia(activar: bool, esperar: bool = True) -> bool:
                return respuestas.pop(0) if respuestas else True

            app3._mic_reloj = _mic_secuencia
            await app3._listen(esperar_reloj=True)
            check("arranque automatico reintenta el microfono del reloj",
                  dictado_reloj == [True] and "reloj" in app3.status.value,
                  f"{dictado_reloj} {app3.status.value}")
            app3._mic_reloj = original_mic_reloj
            app3._dictar_continuo = original_continuo
            app3.stt = stt_prev
            view.mic_res = {"ok": True, "reloj": False}

            # manos libres: pausa/activar, codigo, respuesta hablada y avisos
            class SttGuion:
                def __init__(self, respuestas) -> None:
                    self.respuestas = list(respuestas)

                async def recognize_once(self, **_opciones) -> str:
                    if self.respuestas:
                        return self.respuestas.pop(0)
                    app3._stopping = True
                    return ""

            app3._reloj_id = "AA:BB:CC:DD:EE:FF"
            app3.stt = SttGuion([
                "pausa",
                "activar",
                "dos cuatro tres dos tres cuatro ocho",
                "terminar",
            ])
            view.hablado.clear()
            view.notificados.clear()
            view.mensajes.clear()
            app3._pausa = False
            app3._stopping = False
            await asyncio.wait_for(app3._dictar_continuo(), timeout=8)
            await asyncio.sleep(0.05)
            check("manos libres guia con pausa y activacion",
                  any("Dime el código" in t for t in view.hablado)
                  and any("En pausa" in t for t in view.hablado)
                  and any("Activado" in t for t in view.hablado),
                  str(view.hablado))
            check("codigo dictado se responde en voz alta",
                  any("$35.90" in t and "disponible" in t
                      for t in view.hablado),
                  str(view.hablado))
            check("resultado notificado en el telefono",
                  bool(view.notificados)
                  and "$35.90" in view.notificados[-1][1],
                  str(view.notificados))
            check("resultado enviado al reloj",
                  bool(view.mensajes)
                  and view.mensajes[-1][0] == "AA:BB:CC:DD:EE:FF"
                  and "$35.90" in view.mensajes[-1][1],
                  str(view.mensajes))
            check("pausa se limpia al salir de manos libres",
                  app3._pausa is False)
            app3._close_sheet()
            await asyncio.sleep(0.05)

            # codigo de voz que no existe: avisa en voz, telefono y reloj
            view.hablado.clear()
            view.notificados.clear()
            view.mensajes.clear()
            app3._respuesta = ""
            await app3._handle_code("9999999", "voz", force=True)
            await app3._hablar(app3._respuesta)
            await asyncio.sleep(0.05)
            check("codigo desconocido de voz avisa y responde",
                  "No encontré" in app3._respuesta
                  and app3._respuesta in view.hablado,
                  app3._respuesta)
            check("codigo desconocido notifica y envia al reloj",
                  view.notificados[-1] == ("No encontrado", "Código 9999999")
                  and bool(view.mensajes)
                  and "No encontré" in view.mensajes[-1][1],
                  f"{view.notificados} {view.mensajes}")
            app3._close_sheet()
            await asyncio.sleep(0.05)

            # cerrar el panel corta BLE pero deja los botones activos
            app3._open_reloj()
            await asyncio.sleep(0.05)
            check("reabrir reutiliza la vista y reconecta",
                  app3.reloj_view is view and app3.reloj_panel.visible)
            app3._reloj_conectar({"id": "AA:BB:CC:DD:EE:FF", "nombre": "R"})
            await asyncio.sleep(0.05)
            teclas_antes = list(view.teclas_llamadas)
            cancelados_antes = view.cancelados
            app3._close_sheet()
            await asyncio.sleep(0.05)
            check("cerrar el panel no apaga los botones del reloj",
                  view.teclas_llamadas == teclas_antes
                  and all(teclas_antes)
                  and view.cancelados == cancelados_antes + 1
                  and app3._reloj_abierto is False,
                  f"{view.teclas_llamadas} {view.cancelados} "
                  f"{app3._reloj_abierto}")
            await app3._reloj_teclas_activas()
            check("teclas del reloj siguen activas con el panel cerrado",
                  view.teclas_llamadas[-1] is True and view.teclas_activas,
                  str(view.teclas_llamadas))

            # --- errores de conexion ------------------------------------- #
            app3._open_reloj()
            await asyncio.sleep(0.05)
            vista = app3.reloj_view
            check("reabrir reutiliza la misma vista del reloj", vista is view)
            escanear_ok = vista.escanear_res
            conectar_ok = vista.conectar_res
            vista.escanear_res = {"ok": False, "error": "permiso denegado"}
            app3._reloj_buscar()
            await asyncio.sleep(0.05)
            check("error de escaneo visible",
                  "permiso denegado" in app3.reloj_estado.value,
                  app3.reloj_estado.value)
            check("error de escaneo en rojo",
                  app3.reloj_estado.color == app_module.RED)

            # conectar fallido explica que se cierre la app del reloj
            vista.conectar_res = {"ok": False, "error": "GATT 133"}
            vista2 = app3.reloj_view
            app3._reloj_conectar({"id": "AA:BB:CC:DD:EE:FF", "nombre": "Reloj"})
            await asyncio.sleep(0.05)
            check("error de conexion explica cerrar la app del reloj",
                  "GATT 133" in app3.reloj_estado.value
                  and "ciérrala" in app3.reloj_estado.value,
                  app3.reloj_estado.value)
            check("error de conexion limpia la MAC guardada",
                  app3._reloj_id == "", app3._reloj_id)
            check("vista usada en la conexion",
                  vista2.conectados[-1] == "AA:BB:CC:DD:EE:FF")
            app3._close_sheet()
            vista.escanear_res = escanear_ok
            vista.conectar_res = conectar_ok

            # sin Bluetooth encendido lo avisa al abrir
            estado_ok = vista.estado_res
            vista.estado_res = {
                "ok": True,
                "ble": "poweredOff",
                "plataforma": "android",
            }
            app3._open_reloj()
            await asyncio.sleep(0.05)
            check("bluetooth apagado se avisa",
                  "apagado" in app3.reloj_estado.value,
                  app3.reloj_estado.value)
            check("bluetooth apagado en rojo",
                  app3.reloj_estado.color == app_module.RED)
            app3._close_sheet()
            vista.estado_res = estado_ok

            # escaneo sin resultados
            app3._open_reloj()
            await asyncio.sleep(0.05)
            vista = app3.reloj_view
            vista.escanear_res = {"ok": True, "dispositivos": [], "total": 0}
            app3._reloj_buscar()
            await asyncio.sleep(0.05)
            check("escaneo vacio avisa",
                  "No apareció ningún dispositivo" in app3.reloj_estado.value
                  and "Duofit" in app3.reloj_estado.value,
                  app3.reloj_estado.value)
            app3._close_sheet()
            vista.escanear_res = escanear_ok

            # conectar por direccion MAC (a mano o tocando un conocido)
            app3._open_reloj()
            await asyncio.sleep(0.05)
            vista = app3.reloj_view
            fila_conocida = app3.reloj_conocidos.controls[1]
            fila_conocida.content.on_click(None)
            await asyncio.sleep(0.05)
            check("tocar un dispositivo conocido rellena la MAC y conecta",
                  app3.reloj_dir.value == "AA:BB:CC:DD:EE:FF"
                  and vista.conectados[-1] == "AA:BB:CC:DD:EE:FF"
                  and "Servicios GATT: 2" in app3.reloj_detalle.value
                  and app3._reloj_id == "AA:BB:CC:DD:EE:FF",
                  f"{app3.reloj_dir.value} {vista.conectados} {app3._reloj_id}")
            app3._close_sheet()

            app3._open_reloj()
            await asyncio.sleep(0.05)
            vista = app3.reloj_view
            conectados_antes = len(vista.conectados)
            app3.reloj_dir.value = "123"
            app3._reloj_conectar_dir()
            await asyncio.sleep(0.05)
            check("MAC invalida avisa en rojo",
                  "12 dígitos" in app3.reloj_estado.value
                  and app3.reloj_estado.color == app_module.RED
                  and len(vista.conectados) == conectados_antes,
                  app3.reloj_estado.value)
            app3.reloj_dir.value = "aabbccddeeff"
            app3._reloj_conectar_dir()
            await asyncio.sleep(0.05)
            check("MAC en minusculas se normaliza y conecta",
                  app3.reloj_dir.value == "AA:BB:CC:DD:EE:FF"
                  and len(vista.conectados) == conectados_antes + 1
                  and vista.conectados[-1] == "AA:BB:CC:DD:EE:FF"
                  and "(dirección manual)" in app3.reloj_detalle.value,
                  f"{app3.reloj_dir.value} {vista.conectados}")
            app3._close_sheet()

            # --- autoconexion al abrir con reloj ya vinculado ------------ #
            auto = app_module.EpaScanner(FakePage())
            check("sin reloj vinculado no se autoactiva el dictado",
                  await auto._auto_reloj() is None)

            # El control real llama por la sesion de la pagina: funciona
            # aunque el control no tenga cadena de padres (causa del error
            # "Control must be added to the page first" en v1.6.1).
            ext_src = str(ROOT / "app" / "ext" / "epa_scan" / "src")
            if ext_src not in sys.path:
                sys.path.insert(0, ext_src)
            try:
                from epa_scan import RelojView as RealRelojView

                class SesionFalsa:
                    def __init__(self) -> None:
                        self.llamadas: list = []
                        self.timeouts: list = []

                    async def invoke_method(
                        self, control_id, method_name, args=None, timeout=None
                    ):
                        self.llamadas.append((control_id, method_name, args))
                        self.timeouts.append(timeout)
                        if method_name == "estado":
                            return json.dumps(
                                {"ok": True, "ble": "poweredOn",
                                 "plataforma": "android"}
                            )
                        if method_name == "escanear":
                            return json.dumps(
                                {"ok": True, "dispositivos": [], "total": 0}
                            )
                        return json.dumps({"ok": True})

                class PaginaFalsa:
                    def __init__(self) -> None:
                        self.session = SesionFalsa()

                real = RealRelojView()
                pag = PaginaFalsa()
                check("reloj real: estado por la sesion",
                      (await real.estado(pag)).get("ble") == "poweredOn")
                await real.escanear(12, pag)
                await real.dispositivos(pag)
                await real.conectar("AA:BB:CC:DD:EE:FF", pag)
                await real.escuchar("AA:BB:CC:DD:EE:FF", 15, pag)
                await real.teclas(True, pag)
                await real.volumen(True, pag)
                await real.perfiles(pag)
                await real.voz(5, pag)
                await real.detener(pag)
                await real.protocolo(
                    "AA:BB:CC:DD:EE:FF", "raw", "DF 00 05", pag
                )
                await real.notificar("T", "X", pag)
                await real.mic(True, pag)
                await real.hablar("hola", pag)
                await real.mensaje("AA:BB:CC:DD:EE:FF", "hola reloj", pag)
                await real.cancelar(pag)
                nombres = [m for _, m, _ in pag.session.llamadas]
                check("reloj real: metodos por sesion",
                      nombres == ["estado", "escanear", "dispositivos",
                                  "conectar", "escuchar", "teclas",
                                  "volumen", "perfiles", "voz", "detener",
                                  "protocolo", "notificar", "mic", "hablar",
                                  "protocolo", "cancelar"],
                      str(nombres))
                check("reloj real: argumentos completos",
                      pag.session.llamadas[1][2] == {"segundos": 12}
                      and pag.session.llamadas[3][2]
                      == {"id": "AA:BB:CC:DD:EE:FF"}
                      and pag.session.llamadas[4][2]
                      == {"id": "AA:BB:CC:DD:EE:FF", "segundos": 15}
                      and pag.session.llamadas[5][2] == {"activar": True}
                      and pag.session.llamadas[6][2] == {"activar": True}
                      and pag.session.llamadas[7][2] is None
                      and pag.session.llamadas[8][2] == {"segundos": 5}
                      and pag.session.llamadas[10][2]
                      == {"id": "AA:BB:CC:DD:EE:FF", "accion": "raw",
                          "hex": "DF 00 05"}
                      and pag.session.llamadas[11][2]
                      == {"titulo": "T", "texto": "X"}
                      and pag.session.llamadas[12][2] == {"activar": True}
                      and pag.session.llamadas[13][2] == {"texto": "hola"}
                      and pag.session.llamadas[14][2]
                      == {"id": "AA:BB:CC:DD:EE:FF", "accion": "mensaje",
                          "hex": "hola reloj"}
                      and pag.session.llamadas[15][2] is None,
                      str(pag.session.llamadas))
                check("reloj real: hablar y mensaje esperan mas",
                      pag.session.timeouts[13] == 35
                      and pag.session.timeouts[14] == 35,
                      str(pag.session.timeouts))
                check("reloj real: mismo id de control",
                      all(cid == real._i
                          for cid, _, _ in pag.session.llamadas))
            except Exception as exc:  # noqa: BLE001
                check(f"reloj real invocable: {exc}", False)

            app3.catalog.close()

        loop.run_until_complete(run_reloj())

        # --- atajos tecla -> accion: personalizacion y persistencia --- #
        old_storage = os.environ.get("FLET_APP_STORAGE_DATA")
        with tempfile.TemporaryDirectory() as tmp:
            os.environ["FLET_APP_STORAGE_DATA"] = tmp
            try:
                check("atajos por defecto sin archivo",
                      app_module.cargar_atajos()
                      == dict(app_module.TECLAS_RELOJ),
                      str(app_module.cargar_atajos()))

                app_module.guardar_atajos(
                    {"PLAY": "detener dictacion", "NEXT": "alternar dictacion"}
                )
                ruta = app_module.atajos_path()
                check("atajos guardados en la carpeta del APK",
                      ruta is not None and ruta.exists(),
                      str(ruta))
                leidos = app_module.cargar_atajos()
                check("atajos leidos del archivo",
                      leidos.get("PLAY") == "detener dictacion"
                      and leidos.get("NEXT") == "alternar dictacion"
                      and leidos.get("PAUSE") == "detener dictacion",
                      str(leidos))

                # valores basura o claves ajenas se ignoran
                ruta.write_text(
                    json.dumps({"PLAY": "volar", "X": "alternar dictacion"}),
                    encoding="utf-8",
                )
                check("atajos invalidos caen al defecto",
                      app_module.cargar_atajos()
                      == dict(app_module.TECLAS_RELOJ),
                      str(app_module.cargar_atajos()))
                ruta.write_text("{{{", encoding="utf-8")
                check("atajos rotos no rompen la app",
                      app_module.cargar_atajos()
                      == dict(app_module.TECLAS_RELOJ),
                      str(app_module.cargar_atajos()))

                # la app nueva arranca con lo que el usuario dejo
                ruta.write_text(
                    json.dumps({"PLAY": "detener dictacion"}),
                    encoding="utf-8",
                )
                app4 = app_module.EpaScanner(FakePage())
                check("app nueva hereda los atajos guardados",
                      app4._tecla_accion.get("PLAY") == "detener dictacion",
                      str(app4._tecla_accion))
                dd = app4._tecla_atajo_dd("PLAY")
                check("selector de tecla refleja el atajo",
                      dd.value == "detener dictacion"
                      and [(o.key, o.text) for o in dd.options]
                      == [(a, a) for a in app_module.TECLA_ACCIONES],
                      f"{dd.value} {list(dd.options)}")
                hoja_dd = app4._tecla_atajos_row()
                check("atajos en filas que caben en el telefono",
                      hoja_dd.wrap is True
                      and all(
                          isinstance(c, ft.Container)
                          and c.width == 150
                          and isinstance(c.content, ft.Dropdown)
                          for c in hoja_dd.controls
                      ),
                      str(getattr(hoja_dd, "wrap", None)))

                app4._set_tecla_accion("NEXT", "alternar dictacion")
                check("cambiar tecla guarda enseguida",
                      app_module.cargar_atajos().get("NEXT")
                      == "alternar dictacion",
                      str(app_module.cargar_atajos()))
                antes = app4._tecla_accion.get("NEXT")
                app4._set_tecla_accion("NEXT", "no existe")
                check("accion desconocida se ignora",
                      app4._tecla_accion.get("NEXT") == antes,
                      str(app4._tecla_accion))

                # MAC del reloj recordada entre sesiones
                check("reloj sin archivo arranca vacio",
                      app_module.cargar_reloj_id() == "")
                app_module.guardar_reloj_id("AA:BB:CC:DD:EE:FF")
                ruta_reloj = app_module.reloj_id_path()
                check("MAC del reloj guardada en la carpeta del APK",
                      ruta_reloj is not None and ruta_reloj.exists(),
                      str(ruta_reloj))
                check("MAC del reloj leida del archivo",
                      app_module.cargar_reloj_id() == "AA:BB:CC:DD:EE:FF",
                      app_module.cargar_reloj_id())
                ruta_reloj.write_text("{{{", encoding="utf-8")
                check("reloj con archivo roto no rompe la app",
                      app_module.cargar_reloj_id() == "")
            finally:
                if old_storage is None:
                    os.environ.pop("FLET_APP_STORAGE_DATA", None)
                else:
                    os.environ["FLET_APP_STORAGE_DATA"] = old_storage

        # --- cerrar el panel con la sesion de teclas a medias --- #
        class RelojLento(FakeReloj):
            """teclas() tarda: da tiempo a que el panel se cierre antes."""

            async def teclas(self, activar: bool = True, page=None) -> dict:
                self._pagina(page)
                await asyncio.sleep(0.15)
                self.teclas_llamadas.append(activar)
                self.teclas_activas = activar
                return dict(self.teclas_res)

            async def detener(self, page=None) -> dict:
                # No toca teclas_llamadas: cerrar el panel cancela el BLE
                # pero no apaga los botones del reloj.
                self._pagina(page)
                self.detenidos += 1
                return {"ok": True}

        page4 = FakePage()
        app_module.HAS_RELOJ = True
        app_module.RelojView = RelojLento
        app5 = app_module.EpaScanner(page4)
        app5.build()

        async def run_cierre_rapido() -> None:
            app5._open_reloj()
            await asyncio.sleep(0.05)
            vista5 = app5.reloj_view
            # Esta prueba mira la sesion de teclas, no el arranque del dictado.
            vista5.mic_res = {"ok": True, "reloj": False}

            async def _auto_noop() -> None:
                return None

            app5._iniciar_dictado_reloj = _auto_noop
            app5._reloj_conectar({"id": "AA:BB:CC:DD:EE:FF", "nombre": "R"})
            # El panel se cierra mientras teclas(True) sigue en vuelo.
            await asyncio.sleep(0.05)
            app5._close_sheet()
            await asyncio.sleep(0.5)
            check("cerrar con la sesion a medias la conserva activa",
                  vista5.teclas_llamadas == [True]
                  and vista5.teclas_activas
                  and vista5.cancelados == 1,
                  f"{vista5.teclas_llamadas} {vista5.cancelados}")
            check("el panel queda cerrado",
                  not app5._reloj_abierto and not app5.reloj_panel.visible,
                  f"{app5._reloj_abierto} {app5.reloj_panel.visible}")

        loop.run_until_complete(run_cierre_rapido())

        app_module.HAS_SCANNER = False
        app_module.ScanView = None
        app_module.HAS_VOICE = False
        app_module.HAS_RELOJ = False
        app_module.RelojView = None

    loop.close()
    print("\nOK" if failures == 0 else f"\n{failures} fallo(s)")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
