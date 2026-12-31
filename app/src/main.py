#!/usr/bin/env python3
"""
Escaner EPA Venezuela.

Tres formas de encontrar un articulo del catalogo de EPA:

  1. La camara. El telefono reconoce el codigo con ML Kit (dentro del propio
     aparato, sin internet) y la app lo cruza con el catalogo.
  2. La voz. Se dicta el numero del articulo y el reconocedor del telefono lo
     convierte en digitos.
  3. El teclado, escribiendo el numero.

De la ficha de EPA ("VE-2432348") lo que importa es el numero: "2432348"
tambien encuentra el articulo.

Y si no se sabe el numero, se busca por nombre o marca ("taladro") y se elige
de la lista.

Si el codigo es de fabricante y EPA no lo publica, la app ofrece buscar el
articulo y guardar el vinculo, que queda aprendido para siempre.

Ejecutar:
    flet run app/src/main.py      # escritorio: sin camara, util para la interfaz
    flet build apk                # Android (ver README)
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import time
from pathlib import Path

import flet as ft

import paths
from lookup import Catalog, Match
from voz import a_digitos

try:  # extension Flutter de este repositorio (solo existe en el APK)
    from epa_scan import ScanView

    HAS_SCANNER = True
except Exception:  # pragma: no cover - escritorio sin la extension
    ScanView = None  # type: ignore[assignment]
    HAS_SCANNER = False

try:  # diagnostico del reloj Bluetooth (misma extension, solo en el APK)
    from epa_scan import RelojView

    HAS_RELOJ = True
except Exception:  # pragma: no cover - escritorio sin la extension
    RelojView = None  # type: ignore[assignment]
    HAS_RELOJ = False

try:  # reconocimiento de voz del sistema (flet-stt)
    import flet_stt

    HAS_VOICE = True
except Exception:  # pragma: no cover - escritorio sin flet-stt
    flet_stt = None  # type: ignore[assignment]
    HAS_VOICE = False

ACCENT = "#FF7A1A"
BG = "#0F1115"
CARD = "#1A1D24"
MUTED = "#9AA0AC"
GREEN = "#6EE7A8"
RED = "#FF8A8A"

log = logging.getLogger("app")

# En el APK la base se construye sola desde el CSV empaquetado (paths).
DB_PATH: Path | None = (
    Path(os.environ["EPA_DB"]) if os.environ.get("EPA_DB") else None
)

BADGES = {
    "sku": "Código interno",
    "numeros": "Número del código",
    "ean": "Vínculo guardado",
    "gtin": "GTIN sin dígito",
    "relleno": "Código con relleno",
    "embebido": "Código embebido",
    "search": "Elegido a mano",
}

# Atajos de las teclas multimedia del reloj (los eventos "tecla" traen
# "nombre", "codigo" y "accion"). Cada tecla puede asignarse una de estas
# acciones; "alternar dictacion" hace lo mismo que tocar el microfono:
# si esta escuchando, lo detiene; si no, lo inicia.
TECLA_ACCIONES = ("alternar dictacion", "dictar codigo", "detener dictacion", "ignorar")
TECLAS_RELOJ = {
    "PLAY": "dictar codigo",
    "PAUSE": "detener dictacion",
    "NEXT": "ignorar",
    "PREVIOUS": "ignorar",
    "STOP": "ignorar",
    "CAMERA": "ignorar",
    "HEADSET_HOOK": "ignorar",
    "VOLUME_UP": "ignorar",
    "VOLUME_DOWN": "ignorar",
}


def atajos_path() -> Path | None:
    """Archivo con los atajos tecla -> accion del reloj.

    Solo existe con la carpeta de datos que Flet entrega al APK; en el
    escritorio (sin ``FLET_APP_STORAGE_DATA``) no se persiste nada.
    """
    storage = os.environ.get("FLET_APP_STORAGE_DATA")
    if not storage:
        return None
    return Path(storage) / "atajos_reloj.json"


def cargar_atajos() -> dict[str, str]:
    """Lee los atajos guardados; lo que no valga se queda con su defecto."""
    atajos = dict(TECLAS_RELOJ)
    ruta = atajos_path()
    if ruta is None or not ruta.exists():
        return atajos
    try:
        datos = json.loads(ruta.read_text(encoding="utf-8"))
    except (OSError, ValueError):  # noqa: BLE001 - archivo inutilizable
        return atajos
    if not isinstance(datos, dict):
        return atajos
    for clave, accion in datos.items():
        if clave in TECLAS_RELOJ and accion in TECLA_ACCIONES:
            atajos[clave] = accion
    return atajos


def guardar_atajos(atajos: dict[str, str]) -> None:
    """Guarda los atajos; un fallo de escritura nunca debe tumbar la UI."""
    ruta = atajos_path()
    if ruta is None:
        return
    try:
        ruta.parent.mkdir(parents=True, exist_ok=True)
        ruta.write_text(
            json.dumps(atajos, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
    except OSError:  # noqa: BLE001 - sin carpeta escribible
        log.debug("No se pudieron guardar los atajos del reloj", exc_info=True)


def parse_detection(data) -> tuple[str, str]:
    """Normaliza lo que llega del lector: (codigo, formato)."""
    if isinstance(data, dict):
        return str(data.get("code") or "").strip(), str(data.get("format") or "")
    if isinstance(data, str):
        text = data.strip()
        if text.startswith("{"):
            try:
                payload = json.loads(text)
            except ValueError:
                return text, ""
            if isinstance(payload, dict):
                return (
                    str(payload.get("code") or "").strip(),
                    str(payload.get("format") or ""),
                )
        return text, ""
    return "", ""


class EpaScanner:
    """Pantalla unica: camara, voz, teclado y ficha del producto."""

    def __init__(self, page: ft.Page) -> None:
        self.page = page
        self.catalog: Catalog | None = None
        self.stt = None
        self._current: Match | None = None
        self._pending_code = ""
        self._last_code = ""
        self._last_time = 0.0
        self._dialog_open = False

        # Diagnostico en pantalla: sirve para saber que pasa en el telefono
        # (permisos, ultima lectura, error de la voz) sin conectar un cable.
        self.diag: dict[str, str] = {}

        # Estado de la voz: mientras se escucha, el microfono hace de boton de
        # parada, asi que hay que saber si hay una escucha en curso.
        self._listening = False
        self._stopping = False
        self._offline_voice = False
        self._partial = ""

        # Vista "Datos" (catalogo navegable + diagnostico).
        self._datos_abiertos = False
        self.data_query = ""
        self.data_search: ft.TextField | None = None
        self.data_list: ft.ListView | None = None
        self.data_count: ft.Text | None = None
        self.data_info: ft.Text | None = None
        self.data_view: ft.Control | None = None
        self.main_view: ft.Control | None = None
        self.root: ft.Container | None = None

        self.scanner = self._make_scanner()

        self.stats = ft.Text(value="Cargando catálogo…", size=12, color=MUTED)
        self.status = ft.Text(value="Preparando la cámara…", size=13, color=MUTED)
        # Latido visible: dice en todo momento si la camara responde. Sirve para
        # saber desde el propio telefono que pieza falla.
        self.probe = ft.Text(value="", size=10, color=MUTED, selectable=True)
        self._detect_count = 0
        self._last_raw = ""

        # --- vista previa: ocupa todo el alto disponible ------------------ #
        self.preview = ft.Container(
            expand=True,
            bgcolor=ft.Colors.BLACK,
            border_radius=22,
            clip_behavior=ft.ClipBehavior.ANTI_ALIAS,
            alignment=ft.Alignment.CENTER,
            content=self.scanner or self._preview_placeholder(),
        )

        self.torch_button = ft.IconButton(
            ft.Icons.FLASHLIGHT_OFF,
            icon_color=ft.Colors.WHITE,
            tooltip="Linterna",
            on_click=self._toggle_torch,
            visible=self.scanner is not None,
        )

        # --- entrada manual / por voz ------------------------------------ #
        self.field = ft.TextField(
            hint_text="Número o nombre del artículo (ej. 2432348, taladro)",
            expand=True,
            dense=True,
            border_radius=16,
            filled=True,
            bgcolor=CARD,
            keyboard_type=ft.KeyboardType.TEXT,
            on_submit=self._on_manual_submit,
        )
        self.mic = ft.IconButton(
            ft.Icons.MIC,
            icon_size=26,
            bgcolor=ACCENT,
            icon_color=ft.Colors.BLACK,
            tooltip="Dictar el número",
            on_click=self._mic_pressed,
        )
        self.search_button = ft.IconButton(
            ft.Icons.SEARCH,
            icon_size=26,
            tooltip="Buscar",
            on_click=self._on_manual_submit,
        )

        # --- recientes ---------------------------------------------------- #
        self.history = ft.Row(spacing=8, scroll=ft.ScrollMode.AUTO)
        self.recent_box = ft.Container(height=64, visible=False, content=self.history)

        # --- tarjeta de resultado (se rehace en cada busqueda) ------------ #
        self.result_image = ft.Image(
            src="", height=0, fit=ft.BoxFit.CONTAIN, visible=False
        )
        self.result_title = ft.Text("", size=17, weight=ft.FontWeight.BOLD)
        self.result_vendor = ft.Text("", size=12, color=MUTED)
        self.result_price = ft.Text(
            "", size=26, weight=ft.FontWeight.BOLD, color=ACCENT
        )
        self.result_meta = ft.Text("", size=12, color=MUTED)
        self.result_leido = ft.Text("", size=10, color=MUTED)
        self.result_badge = ft.Text("", size=10, color=ft.Colors.BLACK)
        self.result_card = ft.Container(visible=False)

        # --- panel "vincular" -------------------------------------------- #
        self.link_panel = ft.Container(visible=False)
        self.unknown_text = ft.Text("", size=14, weight=ft.FontWeight.BOLD)
        self.search_field = ft.TextField(
            label="Buscar por nombre o número",
            prefix_icon=ft.Icons.SEARCH,
            dense=True,
            border_radius=14,
            on_change=self._on_search,
        )
        self.candidates = ft.Column(spacing=4)

        # --- panel "buscar productos" (por nombre o marca) ---------------- #
        self.product_panel = ft.Container(visible=False)
        self.product_title = ft.Text(
            "Buscar productos", size=16, weight=ft.FontWeight.BOLD
        )
        self.product_search = ft.TextField(
            label="Nombre, marca o número (ej. taladro)",
            prefix_icon=ft.Icons.SEARCH,
            dense=True,
            border_radius=14,
            autofocus=True,
            on_change=self._on_product_search,
        )
        self.product_count = ft.Text("", size=12, color=MUTED)
        self.product_list = ft.Column(spacing=4)

        # --- panel "reloj": diagnostico Bluetooth (ver con que habla) ----- #
        # La vista nace una vez en build() y se monta en el overlay de la
        # pagina (fuera del BottomSheet): asi su cadena de padres siempre llega
        # a la pagina y los eventos "tecla" no la pierden ("Control must be
        # added to the page first") al abrir/cerrar el panel.
        self.reloj_view: ft.Control | None = None
        self.reloj_panel = ft.Container(visible=False)
        self.reloj_estado = ft.Text(
            "Pulsa «Buscar por Bluetooth» con el reloj encendido y cerca.",
            size=12,
            color=MUTED,
            selectable=True,
        )
        self.reloj_lista = ft.Column(spacing=4)
        self.reloj_detalle = ft.Text("", size=10, color=MUTED, selectable=True)
        self.reloj_escucha = ft.Text("", size=10, color=MUTED, selectable=True)
        self.reloj_teclas = ft.Text("", size=10, color=MUTED, selectable=True)
        self.reloj_volumen = ft.Text("", size=10, color=MUTED, selectable=True)
        self.reloj_perfiles = ft.Text(
            "", size=10, color=MUTED, selectable=True
        )
        self.reloj_voz = ft.Text("", size=10, color=MUTED, selectable=True)
        self.reloj_protocolo = ft.Text(
            "", size=10, color=MUTED, selectable=True
        )
        self.reloj_protocolo_hex = ft.TextField(
            label="Trama hexadecimal (opcional)",
            hint_text="DF 00 05 00 19 00 00 00 00",
            dense=True,
            border_radius=12,
            expand=True,
        )
        self.reloj_btn_buscar = ft.FilledButton(
            "Buscar por Bluetooth",
            icon=ft.Icons.BLUETOOTH_SEARCHING,
            on_click=self._reloj_buscar,
            expand=True,
        )
        self.reloj_btn_escuchar = ft.OutlinedButton(
            "Escuchar 15 s",
            icon=ft.Icons.HEARING,
            on_click=self._reloj_escuchar,
            disabled=True,
            expand=True,
        )
        self.reloj_btn_teclas = ft.OutlinedButton(
            "Probar botones",
            icon=ft.Icons.WATCH,
            on_click=self._reloj_teclas_click,
            expand=True,
        )
        self.reloj_btn_volumen = ft.OutlinedButton(
            "Probar rueda",
            icon=ft.Icons.VOLUME_UP,
            on_click=self._reloj_volumen_click,
            expand=True,
        )
        self.reloj_btn_perfiles = ft.OutlinedButton(
            "Perfiles Bluetooth",
            icon=ft.Icons.BLUETOOTH,
            on_click=self._reloj_perfiles_click,
            expand=True,
        )
        self.reloj_btn_voz = ft.OutlinedButton(
            "Probar voz del reloj",
            icon=ft.Icons.MIC,
            on_click=self._reloj_voz_click,
            expand=True,
        )
        self.reloj_btn_protocolo = ft.OutlinedButton(
            "Probar protocolo",
            icon=ft.Icons.SETTINGS_ETHERNET,
            on_click=self._reloj_protocolo_click,
            disabled=True,
            expand=True,
        )
        self.reloj_btn_raw = ft.OutlinedButton(
            "Enviar trama",
            icon=ft.Icons.SEND,
            on_click=self._reloj_raw_click,
            disabled=True,
        )
        self.reloj_dir = ft.TextField(
            label="Dirección del reloj (MAC)",
            hint_text="AA:BB:CC:DD:EE:FF",
            dense=True,
            border_radius=12,
            expand=True,
            on_submit=self._reloj_conectar_dir,
        )
        self.reloj_btn_dir = ft.OutlinedButton(
            "Conectar",
            icon=ft.Icons.LINK,
            on_click=self._reloj_conectar_dir,
        )
        self.reloj_conocidos = ft.Column(spacing=4)
        self._reloj_id = ""
        self._reloj_ocupado = False
        self._reloj_teclas_on = False
        self._reloj_teclas_log: list[str] = []
        self._reloj_volumen_on = False
        self._reloj_volumen_log: list[str] = []
        self._reloj_gen = 0
        self._reloj_abierto = False
        self._reloj_protocolo_hex_ultimo = ""
        # Atajos por tecla del reloj (ver TECLAS_RELOJ), guardados entre
        # sesiones para no perder lo que el usuario personalice.
        self._tecla_accion: dict[str, str] = cargar_atajos()
        self.reloj_button = ft.IconButton(
            ft.Icons.WATCH,
            tooltip="Reloj Bluetooth (diagnóstico)",
            on_click=self._open_reloj,
            visible=self._reloj_disponible(),
        )

        # UrlLauncher() se registra solo en la pagina al construirse.
        self.launcher = ft.UrlLauncher()

    # ------------------------------------------------------------------ #
    # construccion de la pantalla
    # ------------------------------------------------------------------ #
    def _make_scanner(self):
        """Crea la vista de camara si la extension esta disponible."""
        if not HAS_SCANNER or ScanView is None:
            return None
        return ScanView(on_detect=self._on_detect, expand=True)

    @staticmethod
    def _reloj_disponible() -> bool:
        """¿La extension trae el diagnostico Bluetooth (solo APK)?"""
        return bool(HAS_RELOJ and RelojView is not None)

    def _make_reloj(self):
        """Crea el puente Bluetooth si la extension esta disponible."""
        if not self._reloj_disponible():
            return None
        try:
            return RelojView(
                on_tecla=self._on_reloj_tecla,
                on_volumen=self._on_reloj_volumen,
            )
        except Exception:  # noqa: BLE001 - nunca debe tumbar la pantalla
            log.exception("No se pudo crear el diagnóstico del reloj")
            return None

    def _montar_reloj(self, vista) -> None:
        """Cuelga la vista del overlay de la pagina (raiz, sin BottomSheet)."""
        overlay = getattr(self.page, "overlay", None)
        if overlay is None:
            return
        try:
            if vista not in overlay:
                overlay.append(vista)
        except Exception:  # noqa: BLE001 - nunca debe tumbar la pantalla
            log.exception("No se pudo montar el diagnóstico del reloj")

    def _preview_placeholder(self) -> ft.Control:
        return ft.Container(
            alignment=ft.Alignment.CENTER,
            padding=20,
            content=ft.Column(
                [
                    ft.Icon(ft.Icons.QR_CODE_SCANNER, size=54, color=MUTED),
                    ft.Text(
                        "La cámara solo funciona en el teléfono",
                        size=13,
                        color=MUTED,
                        text_align=ft.TextAlign.CENTER,
                    ),
                    ft.Text(
                        "Aquí puedes probar el teclado y el micrófono.",
                        size=11,
                        color=MUTED,
                        text_align=ft.TextAlign.CENTER,
                    ),
                ],
                spacing=8,
                horizontal_alignment=ft.CrossAxisAlignment.CENTER,
            ),
        )

    def build(self) -> None:
        page = self.page
        page.title = "Escaner EPA"
        page.theme_mode = ft.ThemeMode.DARK
        page.theme = ft.Theme(color_scheme_seed=ACCENT)
        page.dark_theme = ft.Theme(color_scheme_seed=ACCENT)
        page.bgcolor = BG
        page.padding = 12
        page.horizontal_alignment = ft.CrossAxisAlignment.STRETCH

        header = ft.Row(
            [
                ft.Column(
                    [
                        ft.Text("Escaner EPA", size=22, weight=ft.FontWeight.BOLD),
                        self.stats,
                    ],
                    spacing=0,
                    expand=True,
                ),
                ft.IconButton(
                    ft.Icons.MANAGE_SEARCH,
                    tooltip="Buscar productos por nombre",
                    on_click=self._open_products_click,
                ),
                ft.IconButton(
                    ft.Icons.TABLE_ROWS,
                    tooltip="Ver los datos del catálogo",
                    on_click=self._open_data,
                ),
                self.reloj_button,
                self.torch_button,
            ],
            vertical_alignment=ft.CrossAxisAlignment.CENTER,
        )

        self.main_view = ft.Column(
            [
                header,
                self.preview,
                self.status,
                self.probe,
                ft.Row(
                    [self.field, self.mic, self.search_button],
                    spacing=6,
                    vertical_alignment=ft.CrossAxisAlignment.CENTER,
                ),
                self.recent_box,
            ],
            spacing=10,
            expand=True,
        )
        self.data_view = self._build_data_view()

        self.root = ft.Container(expand=True, content=self.main_view)

        self.reloj_view = self._make_reloj()
        if self.reloj_view is not None:
            self._montar_reloj(self.reloj_view)

        page.add(ft.SafeArea(expand=True, content=self.root))

    # ------------------------------------------------------------------ #
    # vista "datos"
    # ------------------------------------------------------------------ #
    def _build_data_view(self) -> ft.Control:
        self.data_search = ft.TextField(
            label="Buscar por nombre, marca o número",
            prefix_icon=ft.Icons.SEARCH,
            dense=True,
            border_radius=14,
            on_change=self._on_data_search,
        )
        self.data_count = ft.Text("", size=12, color=MUTED)
        self.data_list = ft.ListView(expand=True, spacing=4)
        self.data_info = ft.Text("", size=11, color=MUTED, selectable=True)

        return ft.Column(
            [
                ft.Row(
                    [
                        ft.IconButton(
                            ft.Icons.ARROW_BACK,
                            tooltip="Volver al escáner",
                            on_click=self._close_data,
                        ),
                        ft.Text(
                            "Datos del catálogo",
                            size=20,
                            weight=ft.FontWeight.BOLD,
                            expand=True,
                        ),
                        ft.IconButton(
                            ft.Icons.REFRESH,
                            tooltip="Actualizar",
                            on_click=self._refresh_data,
                        ),
                    ],
                    vertical_alignment=ft.CrossAxisAlignment.CENTER,
                ),
                self.data_search,
                self.data_count,
                ft.Container(expand=True, content=self.data_list),
                ft.Container(
                    bgcolor=CARD,
                    border_radius=14,
                    padding=10,
                    content=ft.Column(
                        [
                            ft.Text(
                                "Diagnóstico",
                                size=11,
                                weight=ft.FontWeight.BOLD,
                                color=MUTED,
                            ),
                            self.data_info,
                        ],
                        spacing=4,
                    ),
                ),
            ],
            spacing=8,
            expand=True,
        )

    def _open_data(self, _e=None) -> None:
        self._datos_abiertos = True
        if self.root is not None and self.data_view is not None:
            self.root.content = self.data_view
        self._camera("stop")
        self._run(self._fill_data)

    def _close_data(self, _e=None) -> None:
        self._datos_abiertos = False
        if self.root is not None and self.main_view is not None:
            self.root.content = self.main_view
        self._camera("start")
        self.page.update()

    def _on_data_search(self, e) -> None:
        self.data_query = (e.control.value if e is not None else "") or ""
        self._refresh_data()

    def _refresh_data(self, _e=None) -> None:
        self._run(self._fill_data)

    async def _fill_data(self) -> None:
        """Llena la lista con el catalogo y actualiza el diagnostico."""
        if self.catalog is None:
            if self.data_count is not None:
                self.data_count.value = "El catálogo todavía no está cargado"
            self.page.update()
            return

        query = self.data_query.strip()
        try:
            if query:
                rows = self.catalog.search(query, limit=60)
                total = len(rows)
                texto = (
                    f"{total} resultado(s) para «{query}»"
                    if total
                    else f"Sin resultados para «{query}»"
                )
            else:
                rows = self.catalog.browse(limit=60)
                info = self.catalog.stats()
                total = info["products"]
                texto = f"{total:,} códigos en el catálogo · mostrando {len(rows)}"
        except Exception as exc:  # noqa: BLE001 - base dañada
            log.exception("No se pudo leer el catalogo")
            if self.data_count is not None:
                self.data_count.value = f"No se pudo leer el catálogo: {exc}"
            self.page.update()
            return

        if self.data_count is not None:
            self.data_count.value = texto
        if self.data_list is not None:
            self.data_list.controls = [self._data_row(m) for m in rows]
        if self.data_info is not None:
            self.data_info.value = await self._diag_text()

        # La pantalla de datos puede haberse cerrado mientras se leia la base.
        if self._datos_abiertos:
            self.page.update()

    def _data_row(self, m: Match) -> ft.Control:
        detalle = f"{m.sku} · {m.price_str}"
        if not m.available:
            detalle += " · agotado"
        thumb = (
            ft.Image(src=m.image_url, width=44, height=44, fit=ft.BoxFit.CONTAIN)
            if m.image_url
            else ft.Icon(ft.Icons.INVENTORY_2, color=MUTED)
        )
        return ft.Container(
            bgcolor=CARD,
            border_radius=12,
            padding=ft.Padding.symmetric(horizontal=8, vertical=2),
            content=ft.ListTile(
                leading=thumb,
                title=ft.Text(m.title or m.sku, size=13, max_lines=2),
                subtitle=ft.Text(detalle, size=11, color=MUTED),
                on_click=lambda _e, match=m: self._show_match(match, "datos"),
            ),
        )

    async def _diag_text(self) -> str:
        """Lineas de diagnostico: catalogo, camara, voz y ultimo codigo."""
        lineas: list[str] = []
        if self.catalog is not None:
            info = self.catalog.stats()
            lineas.append(
                f"Catálogo: {info['products']:,} códigos · {info.get('learned', 0)} vínculos"
            )
            lineas.append(f"Base: {self.catalog.db_path}")

        if self.scanner is None:
            lineas.append("Cámara: no disponible en esta plataforma")
        else:
            try:
                st = await asyncio.wait_for(self.scanner.status(), timeout=6)
                if isinstance(st, str):
                    st = json.loads(st)
                st = st or {}
                lineas.append(
                    "Cámara: "
                    f"encendida={'sí' if st.get('running') else 'no'} · "
                    f"permiso={'sí' if st.get('permission') else 'no'} · "
                    f"error={st.get('error') or 'ninguno'}"
                )
                if st.get("frames") is not None:
                    lineas.append(
                        "Lector: "
                        f"fotogramas={st.get('frames', 0)} · "
                        f"fotos={st.get('shots', 0)} · "
                        f"barras={st.get('codes', 0)} · "
                        f"textos={st.get('texts', 0)} · "
                        f"lecturas={st.get('detections', 0)} · "
                        f"stream={'sí' if st.get('streaming') else 'no'}"
                    )
                    if st.get("last_text"):
                        lineas.append(f"Último número leído: {st.get('last_text')}")
            except Exception as exc:  # noqa: BLE001 - metodo nativo ausente
                lineas.append(f"Cámara: sin respuesta ({exc})")

        lineas.append(f"Voz: {self.diag.get('voz', 'sin probar')}")
        if self.diag.get("voz_offline"):
            lineas.append(f"Voz sin internet: {self.diag['voz_offline']}")
        lineas.append(f"Cámara: {self.diag.get('camara', 'sin lecturas todavía')}")
        return "\n".join(lineas)

    # ------------------------------------------------------------------ #
    # arranque
    # ------------------------------------------------------------------ #
    async def start(self) -> None:
        try:
            self.catalog = Catalog(DB_PATH or paths.database_path())
            self._refresh_stats()
        except Exception as exc:  # noqa: BLE001 - se muestra en pantalla
            log.exception("No se pudo abrir el catalogo")
            self._set_status(f"No se pudo abrir el catálogo: {exc}", error=True)
            self.page.update()
            return

        if self.scanner is not None:
            self._set_status("Apunta al código de barras")
        else:
            self._set_status("Escribe el número o dictalo con el micrófono")
        # La voz se prepara al pulsar el micrófono: asi el permiso no salta al
        # abrir la app y una espera del sistema no deja la pantalla a medias.
        self.diag["voz"] = "sin probar (toca el micrófono)"
        self.page.update()
        if self.scanner is not None:
            self._run(self._probe_loop)

    async def _probe_loop(self) -> None:
        """Refresca el latido con el estado real de la camara y la voz."""
        for vuelta in range(200):
            # La primera revision llega enseguida: es la que dice si la camara
            # arranco o si el permiso quedo pendiente.
            await asyncio.sleep(1.5 if vuelta == 0 else 4)
            try:
                await self._refresh_probe()
            except Exception:  # noqa: BLE001 - nunca debe tumbar la app
                log.debug("Latido falló", exc_info=True)

    async def _refresh_probe(self) -> None:
        cam = "cam: módulo no disponible"
        st: dict = {}
        if self.scanner is not None:
            try:
                crudo = await asyncio.wait_for(self.scanner.status(), timeout=6)
                if isinstance(crudo, str):
                    crudo = json.loads(crudo)
                st = crudo or {}
                cam = "cam: enc={e} perm={p} error={err}".format(
                    e="sí" if st.get("running") else "no",
                    p="sí" if st.get("permission") else "no",
                    err=st.get("error") or "ninguno",
                )
            except Exception as exc:  # noqa: BLE001 - extension sin respuesta
                cam = f"cam: sin respuesta ({type(exc).__name__})"

        voz = "escuchando" if self._listening else (
            "lista" if self.stt is not None else self.diag.get("voz", "sin probar")
        )
        fotos = st.get("shots", 0)
        fotogramas = st.get("frames", 0)
        barras = st.get("codes", 0)
        textos = st.get("texts", 0)
        texto = (
            f"{cam} · fotogramas={fotogramas} fotos={fotos}"
            f" · barras={barras} textos={textos} · voz: {voz}"
        )
        # Si llegan eventos pero no se pueden interpretar, el texto crudo lo
        # delata: es la diferencia entre «no llega nada» y «llega mal».
        if self._last_raw and self._detect_count == 0:
            texto += f" · crudo: {self._last_raw}"
        if texto != self.probe.value:
            self.probe.value = texto
            if not self._datos_abiertos:
                self.page.update()

    def _refresh_stats(self) -> None:
        if self.catalog is None:
            return
        info = self.catalog.stats()
        learned = info.get("learned") or 0
        self.stats.value = f"Venezuela · {info['products']:,} códigos" + (
            f" · {learned} vínculos" if learned else ""
        )

    async def _init_voice(self) -> None:
        if not HAS_VOICE or flet_stt is None:
            self.mic.icon = ft.Icons.MIC_OFF
            self.mic.tooltip = "La voz no está disponible en esta versión"
            self.diag["voz"] = "flet-stt no está instalado"
            return

        servicio = None
        try:
            # FletStt() es un servicio: se registra solo en la pagina activa.
            servicio = flet_stt.FletStt()
            self.stt = servicio

            # Si el servicio no quedo montado en la pagina, cualquier llamada
            # nativa falla. Se comprueba antes para no confundirlo con un
            # problema de permiso.
            try:
                _ = servicio.page
            except AttributeError:
                # Doble de prueba sin pagina: no hay nada que comprobar.
                pass
            except Exception as exc:  # noqa: BLE001 - servicio sin montar
                raise RuntimeError(f"servicio sin montar: {exc}") from exc

            # 8 s de margen para el resultado final: con los 2 s de fabrica se
            # perdian dictados buenos cuando el telefono tardaba en cerrar la
            # frase, y eso se veia como «no se escucho nada».
            ready = await asyncio.wait_for(
                servicio.initialize(final_timeout_seconds=8.0), timeout=30
            )
            if not ready:
                self.stt = None
                self.mic.icon = ft.Icons.MIC_OFF
                self.mic.tooltip = (
                    "Este teléfono no tiene reconocimiento de voz. "
                    "Instala «Google» y el idioma español en Ajustes → Voz."
                )
                self.diag["voz"] = "sin reconocedor en el teléfono"
                return

            # Texto que va llegando mientras se habla: es la prueba visible de
            # que el microfono si esta oyendo.
            try:
                servicio.on_result = self._on_partial
            except Exception:  # noqa: BLE001 - version sin ese evento
                log.debug("flet-stt sin on_result", exc_info=True)

            # Si el telefono tiene el modelo de espanol descargado se puede
            # dictar sin internet (on_device); si no, se usa el del sistema.
            self._offline_voice = False
            try:
                estado = await asyncio.wait_for(
                    servicio.offline_status("es_VE"), timeout=8
                )
                self._offline_voice = estado in ("installed", "available")
                self.diag["voz_offline"] = str(estado)
            except Exception as exc:  # noqa: BLE001 - consulta opcional
                self.diag["voz_offline"] = f"sin respuesta ({type(exc).__name__})"

            self.diag["voz"] = "listo"
            self.mic.icon = ft.Icons.MIC
            self.mic.tooltip = "Dictar el número del artículo"
        except Exception as exc:  # noqa: BLE001 - permiso denegado o sin motor
            detalle = f"{type(exc).__name__}: {exc}"
            log.warning("Voz no disponible: %s", detalle)
            self.stt = None
            self.mic.icon = ft.Icons.MIC_OFF

            # Se consulta el permiso real del teléfono: distingue «permiso
            # denegado» de «sin motor de voz», que se arreglan de forma
            # distinta. Si la consulta tampoco responde, se anota el fallo.
            permiso = "?"
            if servicio is not None:
                try:
                    permiso = "sí" if await servicio.has_permission() else "no"
                except Exception as exc2:  # noqa: BLE001
                    permiso = f"sin respuesta ({type(exc2).__name__})"

            self.mic.tooltip = f"Voz no disponible · {detalle}"
            self.diag["voz"] = f"{detalle} · permiso micrófono: {permiso}"

    # ------------------------------------------------------------------ #
    # utilidades
    # ------------------------------------------------------------------ #
    def _set_status(self, text: str, error: bool = False) -> None:
        self.status.value = text
        self.status.color = RED if error else MUTED

    def _run(self, coro_factory) -> None:
        """Agenda una corrutina desde un manejador sincrono de Flet.

        Se usa el bucle que ya esta corriendo en vez de `page.run_task`: en
        algunas versiones ese metodo exige una funcion de corrutina y rechaza
        un envoltorio, y el fallo quedaba tragado por el `except` de abajo.
        """
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            # Sin bucle (pruebas sincronas): no hay nada que agendar.
            log.debug("Sin bucle de eventos: tarea descartada")
            return
        try:
            loop.create_task(coro_factory())
        except Exception:  # noqa: BLE001 - nunca debe tumbar un manejador
            log.debug("No se pudo lanzar la tarea", exc_info=True)

    # ------------------------------------------------------------------ #
    # camara
    # ------------------------------------------------------------------ #
    async def _on_detect(self, e) -> None:
        """Lectura de la camara: se escribe en la casilla y se busca.

        Es `async` a proposito: Flet espera los manejadores de corrutina, asi
        que no hace falta crear tareas ni encadenar nada para que se ejecute.
        """
        raw = getattr(e, "data", None)
        self._last_raw = str(raw)[:160]
        if self._dialog_open:
            return
        code, fmt = parse_detection(raw)
        if not code:
            log.info("Lectura sin valor: %r", raw)
            self.diag["camara"] = f"lectura sin valor: {self._last_raw}"
            return
        log.info("Camara leyo %s (%s)", code, fmt)
        self._detect_count += 1
        self.diag["camara"] = f"última lectura: {code} ({fmt or 'sin formato'})"
        # Un número leído del texto impreso no se abre como «vincular» si no
        # existe: sería un panel por cada cifra que pase por delante.
        await self._handle_code(code, "camara", via_text=fmt == "texto")

    def _camera(self, action: str) -> None:
        """Detiene o reanuda la camara (para no gastar bateria con un panel)."""
        scanner = self.scanner
        if scanner is None:
            return

        async def run() -> None:
            try:
                await getattr(scanner, action)()
            except Exception:  # noqa: BLE001 - dispositivo sin camara/permiso
                log.debug("Camara %s fallo", action, exc_info=True)

        self._run(run)

    async def _toggle_torch(self, _e=None) -> None:
        if self.scanner is None:
            self._set_status("La linterna solo funciona en el teléfono")
            self.page.update()
            return
        try:
            state = await self.scanner.torch()
        except Exception as exc:  # noqa: BLE001
            log.warning("Linterna no disponible: %s", exc)
            state = "unavailable"

        if state == "on":
            self.torch_button.icon = ft.Icons.FLASHLIGHT_ON
            self.torch_button.icon_color = ACCENT
        elif state == "off":
            self.torch_button.icon = ft.Icons.FLASHLIGHT_OFF
            self.torch_button.icon_color = ft.Colors.WHITE
        else:
            self._set_status("Este teléfono no tiene linterna disponible")
        self.page.update()

    # ------------------------------------------------------------------ #
    # voz
    # ------------------------------------------------------------------ #
    def _on_partial(self, e) -> None:
        """Muestra lo que el teléfono va oyendo, sin esperar al final."""
        try:
            datos = json.loads(getattr(e, "data", "") or "{}")
        except ValueError:
            return
        if not isinstance(datos, dict):
            return
        texto = str(datos.get("text") or "").strip()
        if not texto or texto == self._partial:
            return
        self._partial = texto
        self.diag["voz"] = f"oyendo: {texto!r}"
        numeros = a_digitos(texto)
        self._set_status(f"Oigo: {numeros or texto}")
        try:
            self.page.update()
        except Exception:  # noqa: BLE001 - pagina cerrándose
            log.debug("Sin página para el texto parcial", exc_info=True)

    def _mic_pressed(self, _e=None) -> None:
        """Un toque empieza a escuchar; otro toque deja de escuchar.

        La escucha se lanza como tarea: si se esperara entera dentro del
        manejador, el segundo toque no llegaría hasta que terminara sola, que
        es justo lo que se quiere poder cortar.
        """
        if self._listening:
            self._set_status("Dejando de escuchar…")
            self.page.update()
            self._run(self._stop_listening)
            return
        self._run(self._listen)

    async def _stop_listening(self) -> None:
        """Corta el dictado conservando lo que ya se oyó."""
        self._stopping = True
        servicio = self.stt
        if servicio is None:
            return
        for accion in ("stop", "cancel"):
            try:
                await asyncio.wait_for(getattr(servicio, accion)(), timeout=6)
                return
            except Exception as exc:  # noqa: BLE001 - se prueba la otra
                log.info("No se pudo %s la escucha: %s", accion, exc)

    async def _listen(self, _e=None) -> None:
        """Dicta el número del artículo con el reconocedor del teléfono."""
        if self._listening:
            return
        self._listening = True
        self._stopping = False
        self._partial = ""
        # Si al arrancar no estaba disponible, se reintenta al pulsar: el
        # permiso del micrófono puede concederse después de abrir la app.
        if self.stt is None:
            await self._init_voice()
        try:
            if self.stt is None:
                reason = self.diag.get("voz") or self.mic.tooltip
                self._set_status(
                    f"Voz no disponible · {reason}" if reason else
                    "La voz no está disponible. Usa el teclado.",
                    error=True,
                )
                self.page.update()
                return

            self.mic.icon = ft.Icons.STOP
            self.mic.bgcolor = RED
            self.mic.tooltip = "Toca para dejar de escuchar"
            self._set_status("Escuchando… di el número (toca ⏹ para parar)")
            self.page.update()

            await self._dictar()
        finally:
            self._listening = False
            self._stopping = False
            # Sin motor de voz el icono queda marcado: es la pista de que hay
            # que instalarlo, no un boton normal.
            self.mic.icon = ft.Icons.MIC if self.stt is not None else ft.Icons.MIC_OFF
            self.mic.bgcolor = ACCENT
            self.mic.tooltip = (
                "Dictar el número" if self.stt is not None else self.mic.tooltip
            )
            try:
                self.page.update()
            except Exception:  # noqa: BLE001 - pagina cerrándose
                log.debug("Sin página al cerrar el dictado", exc_info=True)

    async def _dictar(self) -> None:
        """Una escucha; solo se reintenta si el fallo es del motor o idioma."""
        heard = ""
        error = ""
        # Primero como está configurado el teléfono; si el motor rechaza el
        # idioma, se prueba sin pedirlo. No se encadenan más intentos: tres
        # escuchas seguidas parecían «la voz no funciona».
        intentos: list[dict] = [{"locale_id": "es_VE"}]
        if self._offline_voice:
            intentos.insert(
                0,
                {
                    "locale_id": "es_VE",
                    "on_device": True,
                    "fallback_to_online": True,
                },
            )
        intentos.append({})

        for numero, opciones in enumerate(intentos, start=1):
            try:
                heard = await self.stt.recognize_once(
                    timeout=45,
                    listen_mode="confirmation",
                    listen_for_seconds=25,
                    pause_for_seconds=5,
                    partial_results=True,
                    **opciones,
                )
                if heard:
                    error = ""
                    break
            except Exception as exc:  # noqa: BLE001 - timeout, sin voz, sin permiso
                error = str(exc)
                log.info("Dictado intento %s falló: %s", numero, error)
                if self._stopping:
                    break
                # Un «no_result» significa que sí escuchó y no hubo números:
                # repetir la escucha molesta y no arregla nada.
                mensaje = error.lower()
                motor = any(
                    pista in mensaje
                    for pista in (
                        "language",
                        "locale",
                        "not supported",
                        "unavailable",
                        "busy",
                        "no_recognizer",
                    )
                )
                if not motor:
                    break
                self._set_status("Sigo escuchando… repite el número")
                self.page.update()

        self.diag["voz"] = (
            f"oído: {heard!r}" if heard else f"sin resultado ({error})"
        ) + (" · sin internet" if self._offline_voice else "")

        digits = a_digitos(heard or "")
        if digits:
            self.field.value = digits
            await self._handle_code(digits, "voz", force=True)
            return

        if self._stopping and not heard:
            self._set_status("Dictado detenido. Escribe el número.")
            return

        message = error.lower()
        if "permission" in message or "permiso" in message:
            self._set_status("Falta el permiso de micrófono", error=True)
        elif "no_result" in message or "timeout" in message or not heard:
            self._set_status(
                "No se escuchó nada. Toca el micrófono e inténtalo otra vez."
            )
        else:
            self._set_status(f'No entendí un número: "{heard}"', error=True)

    # ------------------------------------------------------------------ #
    # resolucion
    # ------------------------------------------------------------------ #
    async def _handle_code(
        self, code: str, source: str = "", force: bool = False, via_text: bool = False
    ) -> None:
        code = (code or "").strip()
        if not code:
            return

        now = time.time()
        if not force and code == self._last_code and now - self._last_time < 3.0:
            return
        self._last_code, self._last_time = code, now

        # Lo leido se escribe en la casilla: el usuario ve que la lectura
        # llego y puede corregirla a mano si hace falta.
        if source in ("camara", "voz"):
            digits = "".join(ch for ch in code if ch.isdigit())
            if digits:
                self.field.value = digits

        if self.catalog is None:
            self._set_status("El catálogo no está disponible", error=True)
            self.page.update()
            return

        self._set_status(f"Buscando {code}…")
        self.page.update()

        try:
            loop = asyncio.get_running_loop()
            match = await loop.run_in_executor(None, self.catalog.resolve, code)
        except RuntimeError:  # sin event loop (pruebas sincronas)
            match = self.catalog.resolve(code)
        except Exception:  # noqa: BLE001
            log.exception("Fallo al resolver %s", code)
            match = None

        if match:
            self._add_history(match, code)
            self._show_match(match, source)
        elif via_text:
            # Leído del texto impreso: se avisa sin abrir el panel de vincular.
            self._set_status(f"Leí {code}, pero no está en el catálogo")
        else:
            self._show_unknown(code)
        self.page.update()

    # ------------------------------------------------------------------ #
    # paneles
    # ------------------------------------------------------------------ #
    def _open_sheet(self, content: ft.Control, scroll: bool = False) -> None:
        if self._dialog_open:
            try:
                self.page.pop_dialog()
            except Exception:  # noqa: BLE001
                pass
        if scroll:
            # El BottomSheet normal no desplaza su contenido: se le da toda la
            # altura y se envuelve el panel en una columna desplazable, para
            # que las lecturas largas (GATT, paquetes) se puedan deslizar.
            cuerpo = ft.Container(
                content=ft.Column(
                    [content],
                    scroll=ft.ScrollMode.AUTO,
                    expand=True,
                    horizontal_alignment=ft.CrossAxisAlignment.STRETCH,
                ),
                padding=18,
                expand=True,
                bgcolor=CARD,
            )
            sheet = ft.BottomSheet(
                content=ft.SafeArea(
                    content=cuerpo,
                    avoid_intrusions_top=False,
                    avoid_intrusions_left=False,
                    avoid_intrusions_right=False,
                    avoid_intrusions_bottom=True,
                ),
                show_drag_handle=True,
                bgcolor=CARD,
                scrollable=True,
                fullscreen=True,
                on_dismiss=self._on_sheet_dismiss,
            )
        else:
            sheet = ft.BottomSheet(
                content=ft.Container(content=content, padding=18),
                show_drag_handle=True,
                bgcolor=CARD,
                scrollable=True,
                on_dismiss=self._on_sheet_dismiss,
            )
        self._dialog_open = True
        self.page.show_dialog(sheet)
        self._camera("stop")

    def _on_sheet_dismiss(self, _e=None) -> None:
        self._dialog_open = False
        self._reloj_detener()
        self._camera("start")

    def _close_sheet(self, _e=None) -> None:
        was_open = self._dialog_open
        self._dialog_open = False
        if was_open:
            try:
                self.page.pop_dialog()
            except Exception:  # noqa: BLE001
                pass
            self._reloj_detener()
            self._camera("start")

    # ------------------------------------------------------------------ #
    # reloj Bluetooth: diagnostico de conexion y botones
    # ------------------------------------------------------------------ #
    @staticmethod
    def _uuid_corto(valor: str) -> str:
        """Resume un UUID Bluetooth a su forma legible (0x1800 -> 1800)."""
        u = str(valor or "").lower()
        if (
            len(u) == 36
            and u.startswith("0000")
            and u.endswith("-0000-1000-8000-00805f9b34fb")
        ):
            return u[4:8]
        return u or "?"

    def _open_reloj(self, _e=None) -> None:
        """Abre el diagnostico del reloj Bluetooth (solo en el APK)."""
        if not self._reloj_disponible():
            return
        if self.reloj_view is None:
            self.reloj_view = self._make_reloj()
            if self.reloj_view is not None:
                self._montar_reloj(self.reloj_view)
        if self.reloj_view is None:
            return
        self._reloj_gen += 1
        self._reloj_abierto = True
        self._reloj_id = ""
        self._reloj_ocupado = False
        self._reloj_teclas_on = False
        self._reloj_teclas_log = []
        self._reloj_volumen_on = False
        self._reloj_volumen_log = []
        self.reloj_estado.value = (
            "Pulsa «Buscar por Bluetooth» con el reloj encendido y cerca."
        )
        self.reloj_estado.color = MUTED
        self.reloj_lista.controls = []
        self.reloj_detalle.value = ""
        self.reloj_escucha.value = ""
        self.reloj_escucha.color = MUTED
        self.reloj_teclas.value = ""
        self.reloj_teclas.color = MUTED
        self.reloj_volumen.value = ""
        self.reloj_volumen.color = MUTED
        self.reloj_perfiles.value = ""
        self.reloj_perfiles.color = MUTED
        self.reloj_voz.value = ""
        self.reloj_voz.color = MUTED
        self.reloj_protocolo.value = ""
        self.reloj_protocolo.color = MUTED
        self.reloj_protocolo_hex.value = ""
        self.reloj_dir.value = ""
        self.reloj_conocidos.controls = []
        self.reloj_btn_buscar.disabled = False
        self.reloj_btn_escuchar.disabled = True
        self.reloj_btn_escuchar.content = "Escuchar 15 s"
        self.reloj_btn_teclas.disabled = False
        self.reloj_btn_dir.disabled = False
        self.reloj_btn_teclas.content = "Probar botones"
        self.reloj_btn_volumen.disabled = False
        self.reloj_btn_volumen.content = "Probar rueda"
        self.reloj_btn_perfiles.disabled = False
        self.reloj_btn_voz.disabled = False
        self.reloj_btn_voz.content = "Probar voz del reloj"
        self.reloj_btn_protocolo.disabled = True
        self.reloj_btn_raw.disabled = True
        self.reloj_btn_protocolo.content = "Probar protocolo"
        self.reloj_panel.content = ft.Column(
            [
                ft.Row(
                    [
                        ft.Icon(ft.Icons.WATCH, size=18, color=ACCENT),
                        ft.Text(
                            "Reloj Bluetooth",
                            size=16,
                            weight=ft.FontWeight.BOLD,
                        ),
                        ft.Container(expand=True),
                        ft.TextButton(
                            "Cerrar", on_click=self._close_sheet
                        ),
                    ],
                    spacing=8,
                    vertical_alignment=ft.CrossAxisAlignment.CENTER,
                ),
                ft.Text(
                    "1) Cierra Duofit Pro (o fuerza su cierre): mientras el "
                    "reloj está conectado a ella no se anuncia. Enciende el "
                    "reloj, mantenlo cerca y pulsa «Buscar por Bluetooth» "
                    "(12 s).\n"
                    "2) Toca el reloj en la lista para ver sus servicios GATT. "
                    "Si no aparece, escribe su dirección MAC o toca un "
                    "dispositivo conocido del teléfono.\n"
                    "3) «Escuchar 15 s» recibe lo que el reloj notifique por sí "
                    "solo (algunos relojes solo responden si se les escribe un "
                    "comando o se pulsan sus botones). «Probar botones» mira "
                    "si sus botones llegan al teléfono como teclas multimedia "
                    "(con la música pausada en el teléfono; si la música suena "
                    "en el propio reloj, sus botones no salen hacia el "
                    "teléfono).\n"
                    "4) «Probar rueda» vigila los cambios de volumen del "
                    "teléfono: gira la rueda del reloj y verás cada salto "
                    "(nivel anterior → nuevo). «Perfiles Bluetooth» lista los "
                    "perfiles conectados (GATT, audio, HID, AVRCP…) para ver "
                    "por qué vía llega la rueda.\n"
                    "5) Con el reloj conectado, «Probar protocolo» habla el "
                    "protocolo Duofit Pro (servicio 6E400001, tramas DF/FD): "
                    "pide funciones, vincula, ajusta la hora y pide los "
                    "ajustes. «Enviar trama» manda los bytes hexadecimales "
                    "escritos tal cual, en trozos de 20.\n"
                    "6) «Probar voz del reloj» abre el micrófono manos libres "
                    "(HFP/SCO) si el reloj está conectado como auricular o "
                    "llamadas, graba 5 s y dice si llega voz y por qué "
                    "micrófono salió. Habla al reloj durante la prueba; si no "
                    "hay HFP conectado no se puede usar el micrófono del "
                    "reloj.",
                    size=11,
                    color=MUTED,
                ),
                ft.Row([self.reloj_btn_buscar], spacing=8),
                ft.Row(
                    [self.reloj_btn_escuchar, self.reloj_btn_teclas],
                    spacing=8,
                ),
                ft.Row(
                    [self.reloj_btn_volumen, self.reloj_btn_perfiles],
                    spacing=8,
                ),
                ft.Row(
                    [self.reloj_btn_voz],
                    spacing=8,
                ),
                ft.Row(
                    [self.reloj_btn_protocolo],
                    spacing=8,
                ),
                ft.Row(
                    [self.reloj_protocolo_hex, self.reloj_btn_raw],
                    spacing=8,
                    vertical_alignment=ft.CrossAxisAlignment.CENTER,
                ),
                self.reloj_estado,
                self.reloj_lista,
                self.reloj_escucha,
                self.reloj_teclas,
                self.reloj_volumen,
                self._tecla_atajos_row(),
                self.reloj_perfiles,
                self.reloj_voz,
                self.reloj_protocolo,
                self.reloj_detalle,
                ft.Text(
                    "¿No aparece en la búsqueda? Conecta por dirección "
                    "(Duofit Pro cerrada):",
                    size=11,
                    color=MUTED,
                ),
                ft.Row(
                    [self.reloj_dir, self.reloj_btn_dir],
                    spacing=8,
                    vertical_alignment=ft.CrossAxisAlignment.CENTER,
                ),
                self.reloj_conocidos,
            ],
            spacing=8,
            horizontal_alignment=ft.CrossAxisAlignment.STRETCH,
        )
        self.reloj_panel.visible = True
        self.result_card.visible = False
        self.link_panel.visible = False
        self.product_panel.visible = False
        self._open_sheet(self.reloj_panel, scroll=True)
        self._run(self._reloj_estado_async)
        self._run(self._reloj_conocidos_async)

    async def _reloj_estado_async(self) -> None:
        """Pregunta al telefono si el Bluetooth esta encendido."""
        view = self.reloj_view
        if view is None:
            return
        gen = self._reloj_gen
        try:
            res = await view.estado(self.page)
        except Exception as exc:  # noqa: BLE001
            res = {"ok": False, "error": str(exc)}
        if gen != self._reloj_gen or view is not self.reloj_view:
            return
        if not res.get("ok"):
            self.reloj_estado.value = (
                f"Bluetooth no disponible: {res.get('error') or 'error'}"
            )
            self.reloj_estado.color = RED
        else:
            ble = str(res.get("ble") or "")
            if ble == "poweredOn":
                self.reloj_estado.value = (
                    "Bluetooth encendido. Busca el reloj con «Buscar por "
                    "Bluetooth»."
                )
                self.reloj_estado.color = MUTED
            elif ble == "poweredOff":
                self.reloj_estado.value = (
                    "El Bluetooth del teléfono está apagado. Enciéndelo y "
                    "vuelve a intentar."
                )
                self.reloj_estado.color = RED
            elif ble == "unauthorized":
                self.reloj_estado.value = (
                    "Falta permiso de Bluetooth: pulsa «Buscar por Bluetooth» "
                    "y acepta."
                )
                self.reloj_estado.color = RED
            else:
                self.reloj_estado.value = (
                    f"Bluetooth: {ble or 'desconocido'}. Pulsa «Buscar por "
                    "Bluetooth»."
                )
                self.reloj_estado.color = MUTED
        self.page.update()

    @staticmethod
    def _normalizar_mac(texto: str) -> str:
        """'aabbccddeeff' o 'AA-BB-...' -> 'AA:BB:CC:DD:EE:FF'; si no, ''."""
        limpio = "".join(
            c for c in str(texto or "") if c not in ":- .\t"
        ).upper()
        if len(limpio) != 12:
            return ""
        if any(c not in "0123456789ABCDEF" for c in limpio):
            return ""
        return ":".join(limpio[i : i + 2] for i in range(0, 12, 2))

    def _reloj_conectar_dir(self, _e=None) -> None:
        """Conecta al reloj por la direccion MAC escrita a mano."""
        if self.reloj_view is None or self._reloj_ocupado:
            return
        mac = self._normalizar_mac(self.reloj_dir.value or "")
        if not mac:
            self.reloj_estado.value = (
                "La dirección debe tener 12 dígitos hexadecimales, por ejemplo "
                "AA:BB:CC:DD:EE:FF."
            )
            self.reloj_estado.color = RED
            self.page.update()
            return
        self.reloj_dir.value = mac
        self._reloj_conectar({"id": mac, "nombre": "(dirección manual)"})

    async def _reloj_conocidos_async(self) -> None:
        """Lista los dispositivos Bluetooth que el telefono ya conoce."""
        view = self.reloj_view
        if view is None:
            return
        gen = self._reloj_gen
        try:
            res = await view.dispositivos(self.page)
        except Exception as exc:  # noqa: BLE001
            res = {"ok": False, "error": str(exc)}
        if gen != self._reloj_gen or view is not self.reloj_view:
            return
        self.reloj_conocidos.controls = []
        if not res.get("ok"):
            if res.get("sin_permiso"):
                self.reloj_conocidos.controls = [
                    ft.Text(
                        "Aún sin permiso de Bluetooth: pulsa «Buscar por "
                        "Bluetooth» y acepta el permiso.",
                        size=10,
                        color=MUTED,
                    )
                ]
            self.page.update()
            return
        devs = [
            d
            for d in (res.get("dispositivos") or [])
            if isinstance(d, dict) and str(d.get("direccion") or "")
        ]
        if not devs:
            self.page.update()
            return
        self.reloj_conocidos.controls.append(
            ft.Text(
                "Dispositivos que ya conoce el teléfono (toca para conectar; "
                "con Duofit Pro cerrada):",
                size=10,
                color=MUTED,
            )
        )
        for d in devs[:10]:
            addr = str(d.get("direccion") or "")
            nombre = str(d.get("nombre") or "").strip() or "(sin nombre)"
            etiquetas = []
            if d.get("conectado"):
                etiquetas.append("conectado")
            if d.get("emparejado"):
                etiquetas.append("emparejado")
            extra = f" · {' / '.join(etiquetas)}" if etiquetas else ""
            self.reloj_conocidos.controls.append(
                ft.Container(
                    bgcolor=BG,
                    border_radius=10,
                    content=ft.ListTile(
                        dense=True,
                        leading=ft.Icon(ft.Icons.LINK, size=18, color=ACCENT),
                        title=ft.Text(nombre, size=12),
                        subtitle=ft.Text(
                            f"{addr}{extra}", size=10, color=MUTED
                        ),
                        on_click=lambda _e, a=addr, n=nombre: (
                            self._reloj_conectar_dir_a(a, n)
                        ),
                    ),
                )
            )
        self.page.update()

    def _reloj_conectar_dir_a(self, direccion: str, nombre: str) -> None:
        """Toca un dispositivo conocido: rellena la MAC y conecta."""
        if self.reloj_view is None or self._reloj_ocupado:
            return
        self.reloj_dir.value = direccion
        self._reloj_conectar({"id": direccion, "nombre": nombre})

    def _reloj_detener(self) -> None:
        """Al cerrar el panel corta escaneo, conexion y prueba de botones."""
        if (
            not self._reloj_abierto
            and not self._reloj_teclas_on
            and not self._reloj_volumen_on
        ):
            return
        self._reloj_abierto = False
        self._reloj_gen += 1
        self._reloj_ocupado = False
        self._reloj_teclas_on = False
        self._reloj_volumen_on = False
        self.reloj_btn_teclas.content = "Probar botones"
        self.reloj_btn_volumen.content = "Probar rueda"
        self.reloj_btn_escuchar.content = "Escuchar 15 s"
        self.reloj_btn_protocolo.content = "Probar protocolo"
        view = self.reloj_view
        if view is None:
            return

        async def _parar() -> None:
            try:
                await view.detener(self.page)
            except Exception:  # noqa: BLE001 - el panel ya se cerro
                pass

        self._run(_parar)

    def _reloj_buscar(self, _e=None) -> None:
        if self.reloj_view is None or self._reloj_ocupado:
            return
        self._run(self._reloj_buscar_async)

    async def _reloj_buscar_async(self) -> None:
        view = self.reloj_view
        if view is None:
            return
        gen = self._reloj_gen
        self._reloj_ocupado = True
        self.reloj_btn_buscar.disabled = True
        self.reloj_btn_escuchar.disabled = True
        self.reloj_btn_teclas.disabled = True
        self.reloj_btn_volumen.disabled = True
        self.reloj_btn_perfiles.disabled = True
        self.reloj_btn_dir.disabled = True
        self.reloj_btn_protocolo.disabled = True
        self.reloj_btn_raw.disabled = True
        self.reloj_estado.value = "Buscando dispositivos Bluetooth (12 s)…"
        self.reloj_estado.color = MUTED
        self.reloj_lista.controls = []
        self.reloj_detalle.value = ""
        self.reloj_escucha.value = ""
        self.page.update()
        try:
            res = await view.escanear(12, self.page)
        except Exception as exc:  # noqa: BLE001
            res = {"ok": False, "error": str(exc)}
        if gen != self._reloj_gen or view is not self.reloj_view:
            return
        self._reloj_ocupado = False
        self.reloj_btn_buscar.disabled = False
        self.reloj_btn_dir.disabled = False
        self.reloj_btn_teclas.disabled = False
        self.reloj_btn_volumen.disabled = False
        self.reloj_btn_perfiles.disabled = False
        self.reloj_btn_escuchar.disabled = not bool(self._reloj_id)
        self.reloj_btn_protocolo.disabled = not bool(self._reloj_id)
        self.reloj_btn_raw.disabled = not bool(self._reloj_id)
        self._run(self._reloj_conocidos_async)
        if not res.get("ok"):
            self.reloj_estado.value = (
                f"No se pudo escanear: {res.get('error') or 'error'}"
            )
            self.reloj_estado.color = RED
            self.page.update()
            return
        devices = res.get("dispositivos") or []
        total = int(res.get("total") or len(devices))
        if not devices:
            self.reloj_estado.value = (
                "No apareció ningún dispositivo. Cierra Duofit Pro (fuerza "
                "su cierre) y reintenta; si sigue igual, conecta por su "
                "dirección MAC."
            )
            self.reloj_estado.color = RED
            self.page.update()
            return
        self.reloj_estado.value = (
            f"{total} dispositivo(s). Toca el reloj en la lista para leer sus "
            "servicios GATT."
        )
        self.reloj_estado.color = MUTED
        self.reloj_lista.controls = [
            self._reloj_fila(d) for d in devices[:12] if isinstance(d, dict)
        ]
        self.page.update()

    def _reloj_fila(self, dev: dict) -> ft.Control:
        """Una fila de la lista de dispositivos Bluetooth encontrados."""
        nombre = str(dev.get("nombre") or "").strip() or "(sin nombre)"
        pid = str(dev.get("id") or "")
        rssi = dev.get("rssi", "")
        partes = [pid, f"{rssi} dBm"]
        servicios = [
            self._uuid_corto(str(s)) for s in (dev.get("servicios") or [])[:4]
        ]
        if servicios:
            partes.append("servicios: " + ", ".join(servicios))
        fabricante = dev.get("fabricante") or []
        if fabricante:
            partes.append(
                "fab: " + "; ".join(str(x) for x in list(fabricante)[:2])
            )
        return ft.Container(
            bgcolor=BG,
            border_radius=10,
            padding=ft.Padding.symmetric(horizontal=8, vertical=2),
            content=ft.ListTile(
                leading=ft.Icon(ft.Icons.WATCH, color=ACCENT),
                title=ft.Text(nombre, size=13),
                subtitle=ft.Text(
                    " · ".join(partes), size=10, color=MUTED, max_lines=3
                ),
                on_click=lambda _e, d=dict(dev): self._reloj_conectar(d),
            ),
        )

    def _reloj_conectar(self, dev: dict) -> None:
        if self.reloj_view is None or self._reloj_ocupado:
            return
        self._run(lambda: self._reloj_conectar_async(dev))

    async def _reloj_conectar_async(self, dev: dict) -> None:
        view = self.reloj_view
        if view is None:
            return
        pid = str(dev.get("id") or "")
        nombre = str(dev.get("nombre") or "").strip() or "(sin nombre)"
        if not pid:
            return
        gen = self._reloj_gen
        self._reloj_ocupado = True
        self._reloj_id = pid
        self.reloj_btn_buscar.disabled = True
        self.reloj_btn_escuchar.disabled = True
        self.reloj_btn_teclas.disabled = True
        self.reloj_btn_volumen.disabled = True
        self.reloj_btn_perfiles.disabled = True
        self.reloj_btn_dir.disabled = True
        self.reloj_btn_protocolo.disabled = True
        self.reloj_btn_raw.disabled = True
        self.reloj_protocolo.value = ""
        self.reloj_protocolo.color = MUTED
        self.reloj_estado.value = (
            f"Conectando a {nombre} y leyendo sus servicios…"
        )
        self.reloj_estado.color = MUTED
        self.reloj_detalle.value = ""
        self.reloj_escucha.value = ""
        self.reloj_escucha.color = MUTED
        self.reloj_teclas.value = ""
        self.reloj_teclas.color = MUTED
        self.page.update()
        try:
            res = await view.conectar(pid, self.page)
        except Exception as exc:  # noqa: BLE001
            res = {"ok": False, "error": str(exc)}
        if gen != self._reloj_gen or view is not self.reloj_view:
            return
        self._reloj_ocupado = False
        self.reloj_btn_buscar.disabled = False
        self.reloj_btn_teclas.disabled = False
        self.reloj_btn_volumen.disabled = False
        self.reloj_btn_perfiles.disabled = False
        self.reloj_btn_dir.disabled = False
        self.reloj_btn_protocolo.disabled = True
        self.reloj_btn_raw.disabled = True
        if not res.get("ok"):
            self._reloj_id = ""
            self.reloj_btn_escuchar.disabled = True
            self.reloj_estado.value = (
                f"No se pudo conectar: {res.get('error') or 'error'}.\n"
                "Si Duofit Pro está abierta o el reloj conectado a ella, "
                "ciérrala a la fuerza (Ajustes → Apps → Forzar detención) y "
                "reintenta; también puedes probar con la dirección MAC."
            )
            self.reloj_estado.color = RED
            self.page.update()
            return
        servicios = res.get("servicios") or []
        lineas = [
            f"Dispositivo: {nombre} ({pid})",
            f"Servicios GATT: {len(servicios)}",
        ]
        for svc in servicios:
            if not isinstance(svc, dict):
                continue
            lineas.append(f"• {self._uuid_corto(str(svc.get('uuid') or ''))}")
            for ch in svc.get("caracteristicas") or []:
                if not isinstance(ch, dict):
                    continue
                props = ", ".join(
                    str(p) for p in (ch.get("propiedades") or [])
                )
                lineas.append(
                    f"   – {self._uuid_corto(str(ch.get('uuid') or ''))} "
                    f"[{props}]"
                )
        lecturas = res.get("lecturas") or []
        if lecturas:
            lineas.append("")
            lineas.extend(str(x) for x in lecturas)
        texto = "\n".join(lineas)
        if len(texto) > 6000:
            texto = texto[:6000] + "\n…"
        self.reloj_detalle.value = texto
        self.reloj_btn_escuchar.disabled = False
        self.reloj_btn_protocolo.disabled = False
        self.reloj_btn_raw.disabled = False
        self.reloj_estado.value = (
            "Leído. La escucha de botones queda activa sola: pulsa los "
            "botones del reloj para dictar (PLAY alterna el micrófono). "
            "También puedes pulsar «Escuchar 15 s» para ver qué notifica "
            "el reloj (abre su app o mueve sus pantallas mientras escucha)."
        )
        self.reloj_estado.color = MUTED
        self.page.update()
        # Los botones del reloj llegan como teclas multimedia: sin abrir la
        # sesion no se oye nada, asi que al conectar ya se activa sola.
        self._run(self._reloj_teclas_activas)

    def _reloj_escuchar(self, _e=None) -> None:
        if self.reloj_view is None or self._reloj_ocupado or not self._reloj_id:
            return
        self._run(self._reloj_escuchar_async)

    async def _reloj_escuchar_async(self) -> None:
        view = self.reloj_view
        pid = self._reloj_id
        if view is None or not pid:
            return
        gen = self._reloj_gen
        self._reloj_ocupado = True
        self.reloj_btn_buscar.disabled = True
        self.reloj_btn_dir.disabled = True
        self.reloj_btn_escuchar.disabled = True
        self.reloj_btn_escuchar.content = "Escuchando…"
        self.reloj_btn_teclas.disabled = True
        self.reloj_btn_volumen.disabled = True
        self.reloj_btn_perfiles.disabled = True
        self.reloj_btn_protocolo.disabled = True
        self.reloj_btn_raw.disabled = True
        self.reloj_estado.value = (
            "Escuchando 15 s… abre la app del reloj o pulsa sus botones."
        )
        self.reloj_estado.color = MUTED
        self.reloj_escucha.color = MUTED
        self.reloj_escucha.value = (
            "Escuchando 15 s… (abre la app del reloj o pulsa sus botones)"
        )
        self.page.update()
        try:
            res = await view.escuchar(pid, 15, self.page)
        except Exception as exc:  # noqa: BLE001
            res = {"ok": False, "error": str(exc)}
        if gen != self._reloj_gen or view is not self.reloj_view:
            return
        self._reloj_ocupado = False
        self.reloj_btn_buscar.disabled = False
        self.reloj_btn_dir.disabled = False
        self.reloj_btn_escuchar.disabled = False
        self.reloj_btn_escuchar.content = "Escuchar 15 s"
        self.reloj_btn_teclas.disabled = False
        self.reloj_btn_volumen.disabled = False
        self.reloj_btn_perfiles.disabled = False
        self.reloj_btn_protocolo.disabled = not bool(self._reloj_id)
        self.reloj_btn_raw.disabled = not bool(self._reloj_id)
        if not res.get("ok"):
            self.reloj_estado.value = (
                f"No se pudo escuchar: {res.get('error') or 'error'}"
            )
            self.reloj_estado.color = RED
            self.reloj_escucha.value = ""
            self.page.update()
            return
        paquetes = res.get("paquetes") or []
        suscritos = [
            self._uuid_corto(str(x)) for x in (res.get("suscritos") or [])
        ]
        lineas = [
            "Suscrito a: "
            + (", ".join(suscritos) if suscritos else "ninguna característica")
        ]
        if not paquetes:
            lineas.append(
                "No llegaron notificaciones en 15 s. El reloj puede necesitar "
                "que le escriban un comando en su característica de escritura "
                "(p. ej. 6e400002) o que se pulsen sus botones; muchos no "
                "envían nada por sí solos."
            )
        for i, p in enumerate(
            [x for x in paquetes if isinstance(x, dict)][:40], start=1
        ):
            lineas.append(
                f"{i}. {self._uuid_corto(str(p.get('uuid') or ''))}: "
                f"{p.get('hex') or ''} · {p.get('ascii') or ''}"
            )
        self.reloj_escucha.value = "\n".join(lineas)
        self.reloj_estado.value = "Escucha terminada. Se desconectó del reloj."
        self.reloj_estado.color = MUTED
        self.page.update()

    def _reloj_protocolo_click(self, _e=None) -> None:
        """Prueba el protocolo Duofit Pro (DF/FD) con el reloj conectado."""
        if (
            self.reloj_view is None
            or self._reloj_ocupado
            or not self._reloj_id
        ):
            return
        self._run(lambda: self._reloj_protocolo_async("diagnostico", ""))

    def _reloj_raw_click(self, _e=None) -> None:
        """Manda una trama hexadecimal tal cual al reloj conectado."""
        if (
            self.reloj_view is None
            or self._reloj_ocupado
            or not self._reloj_id
        ):
            return
        datos = str(self.reloj_protocolo_hex.value or "").strip()
        if not datos:
            mensaje = (
                "Escribe una trama hexadecimal, por ejemplo: "
                "DF 00 05 00 19 00 00 00 00."
            )
            self.reloj_estado.value = mensaje
            self.reloj_estado.color = RED
            self.reloj_protocolo.value = mensaje
            self.reloj_protocolo.color = RED
            self.page.update()
            return
        self._reloj_protocolo_hex_ultimo = datos
        self._run(lambda: self._reloj_protocolo_async("raw", datos))

    @staticmethod
    def _reloj_protocolo_texto(accion: str, res: dict) -> str:
        """Arma el volcado legible de una prueba del protocolo Duofit Pro."""
        lineas = [f"Protocolo Duofit Pro · acción={accion}"]
        uart = res.get("uart")
        if isinstance(uart, dict):
            lineas.append(
                "Canal: servicio "
                f"{uart.get('servicio') or '?'} · escritura "
                f"{uart.get('escritura') or '?'} · notificación "
                f"{uart.get('notificacion') or '?'} · versión protocolo "
                f"{res.get('version') or '?'}"
            )
        lecturas = [
            str(x) for x in (res.get("lecturas") or []) if isinstance(x, str)
        ]
        if lecturas:
            lineas.append("Lecturas:")
            lineas.extend(f"  {x}" for x in lecturas)
        enviado = [
            str(x) for x in (res.get("enviado") or []) if isinstance(x, str)
        ]
        if enviado:
            lineas.append("Enviado:")
            lineas.extend(f"  {x}" for x in enviado)
        eventos = [e for e in (res.get("eventos") or []) if isinstance(e, dict)]
        if eventos:
            lineas.append(f"Respuestas del reloj ({len(eventos)}):")
            for ev in eventos[:80]:
                tipo = str(ev.get("tipo") or "")
                if tipo == "rx":
                    lineas.append(
                        f"  RX: {ev.get('hex') or ''} · "
                        f"{ev.get('ascii') or ''}"
                    )
                elif tipo == "DF":
                    lineas.append(
                        f"  DF: {ev.get('detalle') or ''} · payload="
                        f"{ev.get('payload') or ''} · ascii="
                        f"{ev.get('ascii') or ''}"
                    )
                elif tipo == "FD":
                    lineas.append(
                        f"  FD: {ev.get('detalle') or ''} · "
                        f"{ev.get('hex') or ''}"
                    )
                else:
                    det = str(ev.get("detalle") or "")
                    hx = str(ev.get("hex") or "")
                    etiqueta = tipo.upper() or "EVENTO"
                    extra = f" · {hx}" if hx else ""
                    lineas.append(f"  {etiqueta}: {det}{extra}")
            if len(eventos) > 80:
                lineas.append(f"  … {len(eventos) - 80} evento(s) más")
        else:
            lineas.append(
                "Sin respuestas del reloj (0 tramas DF/FD). Puede que el "
                "reloj no use este protocolo o que necesite otro comando."
            )
        texto = "\n".join(lineas)
        if len(texto) > 12000:
            texto = texto[:12000] + "\n…"
        return texto

    async def _reloj_protocolo_async(self, accion: str, datos_hex: str) -> None:
        view = self.reloj_view
        pid = self._reloj_id
        if view is None or not pid:
            return
        gen = self._reloj_gen
        self._reloj_ocupado = True
        self.reloj_btn_buscar.disabled = True
        self.reloj_btn_dir.disabled = True
        self.reloj_btn_escuchar.disabled = True
        self.reloj_btn_teclas.disabled = True
        self.reloj_btn_volumen.disabled = True
        self.reloj_btn_perfiles.disabled = True
        self.reloj_btn_protocolo.disabled = True
        self.reloj_btn_raw.disabled = True
        self.reloj_btn_protocolo.content = (
            "Probando…" if accion != "raw" else "Probar protocolo"
        )
        if accion == "raw":
            self.reloj_protocolo.value = (
                f"Enviando trama hexadecimal: {datos_hex}"
            )
        else:
            self.reloj_protocolo.value = "Probando protocolo Duofit Pro…"
        self.reloj_protocolo.color = MUTED
        self.reloj_estado.value = (
            "Enviando trama al reloj…"
            if accion == "raw"
            else "Probando protocolo Duofit Pro (DF/FD)…"
        )
        self.reloj_estado.color = MUTED
        self.page.update()
        try:
            res = await view.protocolo(pid, accion, datos_hex, page=self.page)
        except Exception as exc:  # noqa: BLE001
            res = {"ok": False, "error": str(exc)}
        if gen != self._reloj_gen or view is not self.reloj_view:
            return
        self._reloj_ocupado = False
        self.reloj_btn_buscar.disabled = False
        self.reloj_btn_dir.disabled = False
        self.reloj_btn_escuchar.disabled = not bool(self._reloj_id)
        self.reloj_btn_teclas.disabled = False
        self.reloj_btn_volumen.disabled = False
        self.reloj_btn_perfiles.disabled = False
        self.reloj_btn_protocolo.disabled = not bool(self._reloj_id)
        self.reloj_btn_raw.disabled = not bool(self._reloj_id)
        self.reloj_btn_protocolo.content = "Probar protocolo"
        if not res.get("ok"):
            self.reloj_estado.value = (
                "No se pudo probar el protocolo: "
                f"{res.get('error') or 'error'}"
            )
            self.reloj_estado.color = RED
            self.reloj_protocolo.value = self.reloj_estado.value
            self.reloj_protocolo.color = RED
            self.page.update()
            return
        self.reloj_protocolo.value = self._reloj_protocolo_texto(
            accion, res
        )
        self.reloj_protocolo.color = MUTED
        eventos = [
            e for e in (res.get("eventos") or []) if isinstance(e, dict)
        ]
        n_df = sum(1 for e in eventos if e.get("tipo") == "DF")
        n_fd = sum(1 for e in eventos if e.get("tipo") == "FD")
        if accion == "raw":
            self.reloj_estado.value = (
                "Trama enviada. "
                f"{n_df} respuesta(s) DF y {n_fd} ACK FD. Se desconectó "
                "del reloj."
            )
        else:
            self.reloj_estado.value = (
                "Protocolo Duofit Pro probado: "
                f"{n_df} respuesta(s) DF y {n_fd} ACK FD. Se desconectó "
                "del reloj."
            )
        self.reloj_estado.color = MUTED
        self.page.update()

    def _reloj_teclas_click(self, _e=None) -> None:
        if self.reloj_view is None or self._reloj_ocupado:
            return
        self._run(
            lambda: self._reloj_teclas_poner(not self._reloj_teclas_on)
        )

    async def _reloj_teclas_poner(self, activar: bool) -> None:
        """Abre o cierra la sesion multimedia que oye los botones del reloj."""
        view = self.reloj_view
        if view is None:
            return
        if activar == self._reloj_teclas_on:
            return
        gen = self._reloj_gen
        self._reloj_ocupado = True
        self.reloj_btn_teclas.disabled = True
        self.reloj_teclas.color = MUTED
        self.reloj_teclas.value = (
            "Activando escucha de botones…"
            if activar
            else "Deteniendo prueba…"
        )
        self.page.update()
        try:
            res = await view.teclas(activar, self.page)
        except Exception as exc:  # noqa: BLE001
            res = {"ok": False, "error": str(exc)}
        if gen != self._reloj_gen or view is not self.reloj_view:
            # El panel se cerro o cambio de generacion a medias: si la
            # sesion llego a abrirse, hay que cerrarla, o los botones del
            # reloj seguirian llegando a una pantalla que ya no la espera.
            if activar:
                self._run(lambda: self._parar_teclas(view))
            return
        self._reloj_ocupado = False
        self.reloj_btn_teclas.disabled = False
        if not res.get("ok"):
            self.reloj_teclas.color = RED
            self.reloj_teclas.value = (
                f"No se pudo: {res.get('error') or 'error'}"
            )
            self.page.update()
            return
        self._reloj_teclas_on = activar
        self.reloj_btn_teclas.content = (
            "Detener prueba" if activar else "Probar botones"
        )
        if activar:
            self._reloj_teclas_log = []
            self.reloj_teclas.color = MUTED
            self.reloj_teclas.value = (
                "Escuchando teclas… pulsa los botones del reloj. Solo llegan "
                "al teléfono si el reloj las envía como teclas multimedia "
                "(con la música pausada en el teléfono); si la música suena "
                "en el propio reloj, sus botones no salen hacia el teléfono."
            )
        else:
            if not self._reloj_teclas_log:
                self.reloj_teclas.value = (
                    "Prueba detenida. No llegó ninguna tecla."
                )
            else:
                self.reloj_teclas.value = "\n".join(self._reloj_teclas_log)
        self.page.update()

    async def _reloj_teclas_activas(self) -> None:
        """Activa la escucha de botones al conectar, si aun no esta puesta."""
        if (
            self.reloj_view is None
            or self._reloj_teclas_on
            or self._reloj_ocupado
            or not self._reloj_abierto
        ):
            return
        await self._reloj_teclas_poner(True)

    @staticmethod
    async def _parar_teclas(view) -> None:
        """Cierra la sesion multimedia si se abrio y el panel ya cerro."""
        try:
            await view.teclas(False, None)
        except Exception:  # noqa: BLE001 - el panel ya no existe
            log.debug("No se pudo cerrar la sesion de teclas", exc_info=True)

    def _tecla_atajos_row(self) -> ft.Control:
        """Selectores por tecla: que tecla hace que (se reparten en filas)."""
        return ft.Row(
            [
                ft.Container(
                    content=self._tecla_atajo_dd(k),
                    width=150,
                )
                for k in TECLAS_RELOJ
            ],
            spacing=6,
            run_spacing=6,
            wrap=True,
            vertical_alignment=ft.CrossAxisAlignment.CENTER,
        )

    def _tecla_atajo_dd(self, clave: str) -> ft.Dropdown:
        return ft.Dropdown(
            label=clave,
            options=[
                ft.DropdownOption(key=accion, text=accion)
                for accion in TECLA_ACCIONES
            ],
            value=self._tecla_accion.get(clave, "ignorar"),
            on_select=lambda e, clave=clave: self._set_tecla_accion(
                clave, self._tecla_evento_valor(e)
            ),
        )

    @staticmethod
    def _tecla_evento_valor(e) -> str:
        """Valor elegido en el Dropdown (Flet lo manda en data o value)."""
        valor = getattr(e, "data", None)
        if not isinstance(valor, str):
            valor = getattr(getattr(e, "control", None), "value", None)
        return valor if isinstance(valor, str) else ""

    def _set_tecla_accion(self, clave: str, accion: str) -> None:
        valido = accion in TECLA_ACCIONES
        if valido and self._tecla_accion.get(clave) != accion:
            self._tecla_accion[clave] = accion
            guardar_atajos(self._tecla_accion)

    def _on_reloj_tecla(self, e) -> None:
        """Aviso del telefono: llego una tecla multimedia (boton del reloj)."""
        datos = getattr(e, "data", None)
        if isinstance(datos, str):
            try:
                datos = json.loads(datos)
            except ValueError:
                datos = {}
        if not isinstance(datos, dict):
            datos = {}
        nombre = str(datos.get("nombre") or "TECLA")
        codigo = datos.get("codigo", "?")
        self._reloj_teclas_log.append(
            f"#{len(self._reloj_teclas_log) + 1} · {nombre} (código {codigo})"
        )
        del self._reloj_teclas_log[:-12]
        accion = self._tecla_accion.get(nombre, "ignorar")
        if accion == "alternar dictacion":
            # Igual que tocar el microfono: alterna la dictacion.
            self._mic_pressed()
        elif accion == "dictar codigo":
            # El reloj pide dictado: activa el microfono del telefono.
            # El usuario dicta el numero al telefono y la app lo busca.
            if HAS_VOICE and flet_stt is not None and self.stt is not None:
                self._run(self._listen)
            else:
                self._set_status(
                    "La voz no está disponible en este teléfono", error=True
                )
        elif accion == "detener dictacion":
            self._run(self._stop_listening)
        if self._reloj_teclas_on:
            self.reloj_teclas.value = "\n".join(self._reloj_teclas_log)
        try:
            self.page.update()
        except Exception:  # noqa: BLE001 - panel cerrado
            pass

    def _reloj_volumen_click(self, _e=None) -> None:
        if self.reloj_view is None or self._reloj_ocupado:
            return
        self._run(
            lambda: self._reloj_volumen_poner(not self._reloj_volumen_on)
        )

    async def _reloj_volumen_poner(self, activar: bool) -> None:
        """Activa o para la escucha de cambios de volumen (rueda)."""
        view = self.reloj_view
        if view is None:
            return
        if activar == self._reloj_volumen_on:
            return
        gen = self._reloj_gen
        self._reloj_ocupado = True
        self.reloj_btn_volumen.disabled = True
        self.reloj_volumen.color = MUTED
        self.reloj_volumen.value = (
            "Activando escucha de volumen…"
            if activar
            else "Deteniendo prueba…"
        )
        self.page.update()
        try:
            res = await view.volumen(activar, self.page)
        except Exception as exc:  # noqa: BLE001
            res = {"ok": False, "error": str(exc)}
        if gen != self._reloj_gen or view is not self.reloj_view:
            if activar:
                self._run(lambda: self._parar_volumen(view))
            return
        self._reloj_ocupado = False
        self.reloj_btn_volumen.disabled = False
        if not res.get("ok"):
            self.reloj_volumen.color = RED
            self.reloj_volumen.value = (
                f"No se pudo: {res.get('error') or 'error'}"
            )
            self.page.update()
            return
        self._reloj_volumen_on = activar
        self.reloj_btn_volumen.content = (
            "Detener rueda" if activar else "Probar rueda"
        )
        if activar:
            self._reloj_volumen_log = []
            estado = str(res.get("estado") or "").strip()
            inicial = f" (volumen actual {estado})" if estado else ""
            self.reloj_volumen.color = MUTED
            self.reloj_volumen.value = (
                f"Escuchando cambios de volumen{inicial}… gira la rueda "
                "del reloj. Si el volumen ya está al máximo, bájalo un "
                "poco antes para ver el cambio."
            )
        else:
            if not self._reloj_volumen_log:
                self.reloj_volumen.value = (
                    "Prueba detenida. No cambió el volumen del teléfono."
                )
            else:
                self.reloj_volumen.value = "\n".join(
                    self._reloj_volumen_log
                )
        self.page.update()

    @staticmethod
    async def _parar_volumen(view) -> None:
        """Cierra la escucha de volumen si se abrio y el panel ya cerro."""
        try:
            await view.volumen(False, None)
        except Exception:  # noqa: BLE001 - el panel ya no existe
            log.debug("No se pudo cerrar la escucha de volumen", exc_info=True)

    def _on_reloj_volumen(self, e) -> None:
        """Aviso del telefono: cambio el volumen (rueda del reloj)."""
        datos = getattr(e, "data", None)
        if isinstance(datos, str):
            try:
                datos = json.loads(datos)
            except ValueError:
                datos = {}
        if not isinstance(datos, dict):
            datos = {}
        nombre = str(datos.get("nombre") or "VOLUMEN")
        anterior = datos.get("anterior", "?")
        nivel = datos.get("nivel", "?")
        maximo = datos.get("maximo", "?")
        self._reloj_volumen_log.append(
            f"#{len(self._reloj_volumen_log) + 1} · VOLUMEN {nombre}: "
            f"{anterior} → {nivel} (máx {maximo})"
        )
        del self._reloj_volumen_log[:-12]
        if self._reloj_volumen_on:
            self.reloj_volumen.value = "\n".join(self._reloj_volumen_log)
        try:
            self.page.update()
        except Exception:  # noqa: BLE001 - panel cerrado
            pass

    def _reloj_perfiles_click(self, _e=None) -> None:
        if self.reloj_view is None or self._reloj_ocupado:
            return
        self._run(self._reloj_perfiles_async)

    async def _reloj_perfiles_async(self) -> None:
        """Lista los perfiles Bluetooth conectados del telefono."""
        view = self.reloj_view
        if view is None:
            return
        gen = self._reloj_gen
        self._reloj_ocupado = True
        self.reloj_btn_perfiles.disabled = True
        self.reloj_perfiles.color = MUTED
        self.reloj_perfiles.value = "Consultando perfiles Bluetooth…"
        self.page.update()
        try:
            res = await view.perfiles(self.page)
        except Exception as exc:  # noqa: BLE001
            res = {"ok": False, "error": str(exc)}
        if gen != self._reloj_gen or view is not self.reloj_view:
            return
        self._reloj_ocupado = False
        self.reloj_btn_perfiles.disabled = False
        if not res.get("ok"):
            self.reloj_perfiles.color = RED
            self.reloj_perfiles.value = (
                f"No se pudo: {res.get('error') or 'error'}"
            )
            self.page.update()
            return
        perfiles = [
            p for p in (res.get("perfiles") or []) if isinstance(p, dict)
        ]
        if not perfiles:
            self.reloj_perfiles.color = MUTED
            self.reloj_perfiles.value = (
                "No hay perfiles Bluetooth conectados ahora mismo."
            )
            self.page.update()
            return
        reloj = (self._reloj_id or "").upper()
        lineas = [f"Perfiles Bluetooth conectados ({len(perfiles)}):"]
        for p in perfiles:
            perfil = str(p.get("perfil") or p.get("codigo") or "?")
            direccion = str(p.get("direccion") or "?")
            nombre = str(p.get("nombre") or "").strip()
            etiqueta = f" ({nombre})" if nombre else ""
            marca = (
                " ← reloj"
                if reloj and direccion.upper() == reloj
                else ""
            )
            lineas.append(
                f"• {perfil} — {direccion}{etiqueta}{marca}"
            )
        self.reloj_perfiles.color = MUTED
        self.reloj_perfiles.value = "\n".join(lineas)
        self.page.update()

    def _reloj_voz_click(self, _e=None) -> None:
        if self.reloj_view is None or self._reloj_ocupado:
            return
        self._run(self._reloj_voz_async)

    async def _reloj_voz_async(self) -> None:
        """Prueba el micrófono del reloj por Bluetooth (HFP/SCO)."""
        view = self.reloj_view
        if view is None:
            return
        gen = self._reloj_gen
        self._reloj_ocupado = True
        self.reloj_btn_voz.disabled = True
        self.reloj_voz.color = MUTED
        self.reloj_voz.value = (
            "Grabando 5 s del micrófono del reloj… habla al reloj ahora. "
            "Si el reloj no está conectado como manos libres (HFP), avisará."
        )
        self.page.update()
        try:
            res = await view.voz(5, self.page)
        except Exception as exc:  # noqa: BLE001
            res = {"ok": False, "error": str(exc)}
        if gen != self._reloj_gen or view is not self.reloj_view:
            return
        self._reloj_ocupado = False
        self.reloj_btn_voz.disabled = False
        self.reloj_voz.value = self._reloj_voz_texto(res)
        if not res.get("ok"):
            self.reloj_voz.color = RED
        elif res.get("voz") and res.get("ruta_bluetooth"):
            self.reloj_voz.color = GREEN
        else:
            self.reloj_voz.color = MUTED
        self.page.update()

    @staticmethod
    def _reloj_voz_dispositivo(datos: dict) -> str:
        partes = [str(datos.get("tipo_nombre") or datos.get("tipo") or "?")]
        nombre = str(datos.get("nombre") or "").strip()
        if nombre:
            partes.append(f'"{nombre}"')
        direccion = str(datos.get("direccion") or "").strip()
        if direccion:
            partes.append(direccion)
        return " · ".join(partes)

    @classmethod
    def _reloj_voz_texto(cls, res: dict) -> str:
        """Resume la prueba de voz: ruta usada, niveles y si llegó voz."""
        if not isinstance(res, dict):
            return "No se pudo probar la voz: respuesta inválida."
        lineas = ["Prueba de voz del reloj (micrófono Bluetooth HFP/SCO):"]
        perfiles = [
            p for p in (res.get("perfiles") or []) if isinstance(p, dict)
        ]
        if perfiles:
            resumen = []
            for p in perfiles:
                etiqueta = str(p.get("perfil") or "?")
                nombre = str(p.get("nombre") or "").strip()
                direccion = str(p.get("direccion") or "").strip()
                extra = " · ".join(x for x in (nombre, direccion) if x)
                resumen.append(
                    f"{etiqueta} ({extra})" if extra else etiqueta
                )
            lineas.append("Perfiles de audio conectados: " + "; ".join(resumen))
        elif res.get("ok"):
            lineas.append("Perfiles de audio conectados: ninguno")
        elegido = res.get("dispositivo_elegido")
        if isinstance(elegido, dict):
            lineas.append(
                "Ruta Bluetooth: " + cls._reloj_voz_dispositivo(elegido)
            )
        ruteado = res.get("dispositivo_ruteado")
        if isinstance(ruteado, dict):
            lineas.append(
                "Micrófono usado: " + cls._reloj_voz_dispositivo(ruteado)
            )
        if res.get("ok"):
            fuente = str(res.get("fuente") or "?")
            max_db = res.get("max_db", "?")
            prom_db = res.get("prom_db", "?")
            picos = res.get("picos", 0)
            detectada = "SÍ" if res.get("voz") else "NO"
            lineas.append(
                f"Voz detectada: {detectada} · nivel máximo {max_db} dBFS · "
                f"promedio {prom_db} dBFS · picos {picos} · fuente {fuente}"
            )
            if res.get("ruta_bluetooth") is False or (
                isinstance(ruteado, dict) and not ruteado.get("bluetooth")
            ):
                lineas.append(
                    "Aviso: Android grabó con el micrófono del teléfono, "
                    "no con el del reloj."
                )
            elif res.get("aviso"):
                lineas.append("Aviso: " + str(res.get("aviso")))
        else:
            lineas.append(
                "No se pudo: " + str(res.get("error") or "error")
            )
        return "\n".join(lineas)

    def _show_match(self, m: Match, source: str = "") -> None:
        self._current = m
        badge = BADGES.get(m.matched_by, "Coincidencia")

        self.result_image = ft.Image(
            src=m.image_url or "",
            height=150,
            fit=ft.BoxFit.CONTAIN,
            visible=bool(m.image_url),
        )
        self.result_title.value = m.title
        self.result_vendor.value = " · ".join(
            part for part in (m.vendor, m.category) if part
        )
        self.result_price.value = m.price_str
        self.result_price.color = GREEN if m.available else RED
        self.result_meta.value = (
            f"Código EPA: {m.sku} · "
            f"{'Disponible' if m.available else 'Agotado'}"
        )
        self.result_leido.value = f"leído: {m.scanned_code}"
        self.result_badge.value = badge

        self.result_card.content = ft.Column(
            [
                self.result_image,
                self.result_title,
                self.result_vendor,
                ft.Row(
                    [
                        ft.Container(
                            content=self.result_badge,
                            bgcolor=ACCENT,
                            padding=ft.Padding(8, 3, 8, 3),
                            border_radius=20,
                        ),
                        self.result_leido,
                    ],
                    spacing=8,
                    vertical_alignment=ft.CrossAxisAlignment.CENTER,
                ),
                ft.Row(
                    [
                        self.result_price,
                        ft.Text(
                            "Disponible" if m.available else "Agotado",
                            size=12,
                            color=GREEN if m.available else RED,
                        ),
                    ],
                    alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                    vertical_alignment=ft.CrossAxisAlignment.CENTER,
                ),
                self.result_meta,
                ft.Row(
                    [
                        ft.FilledButton(
                            "Ver en EPA",
                            icon=ft.Icons.OPEN_IN_NEW,
                            on_click=self._open_product,
                            expand=True,
                        ),
                        ft.TextButton("Cerrar", on_click=self._close_sheet),
                    ],
                    spacing=8,
                ),
            ],
            spacing=8,
            horizontal_alignment=ft.CrossAxisAlignment.STRETCH,
        )
        self.result_card.visible = True
        self.link_panel.visible = False
        self.product_panel.visible = False
        self.reloj_panel.visible = False

        if source == "voz":
            self._set_status(f"Dictado: {m.sku}")
        elif source == "camara":
            self._set_status(f"Leído: {m.sku}")
        elif source == "vinculo":
            self._set_status(f"Vinculado: {m.scanned_code} → {m.sku}")
        elif source == "busqueda":
            self._set_status(f"Elegido: {m.sku}")
        else:
            self._set_status(f"Encontrado: {m.sku}")
        self._open_sheet(self.result_card)

    def _show_unknown(self, code: str) -> None:
        self._pending_code = code
        self._current = None
        self.unknown_text.value = f"No reconozco {code}"
        self.search_field.value = ""
        self.candidates.controls.clear()

        self.link_panel.content = ft.Column(
            [
                ft.Row(
                    [
                        ft.Icon(ft.Icons.LINK_OFF, size=18, color=ACCENT),
                        self.unknown_text,
                    ],
                    spacing=8,
                ),
                ft.Text(
                    "Busca el artículo y tócalo para vincular este código. "
                    "Se recuerda para siempre.",
                    size=12,
                    color=MUTED,
                ),
                self.search_field,
                self.candidates,
                ft.TextButton("Cerrar", on_click=self._close_sheet),
            ],
            spacing=10,
            horizontal_alignment=ft.CrossAxisAlignment.STRETCH,
        )
        self.link_panel.visible = True
        self.result_card.visible = False
        self.product_panel.visible = False
        self.reloj_panel.visible = False
        self._set_status("Código sin identificar")
        self._open_sheet(self.link_panel)

    async def _open_product(self, _e=None) -> None:
        if self._current is None or not self._current.url:
            return
        try:
            await self.launcher.launch_url(self._current.url)
        except Exception as exc:  # noqa: BLE001
            log.warning("No se pudo abrir el navegador: %s", exc)
            self._set_status(self._current.url)
            self.page.update()

    # ------------------------------------------------------------------ #
    # recientes
    # ------------------------------------------------------------------ #
    def _add_history(self, m: Match, code: str) -> None:
        chip = ft.Container(
            bgcolor=CARD,
            border_radius=14,
            padding=ft.Padding(10, 6, 10, 6),
            ink=True,
            on_click=lambda _e, match=m: self._show_recent(match),
            content=ft.Column(
                [
                    ft.Text(m.title[:24], size=11, max_lines=1),
                    ft.Text(
                        m.price_str,
                        size=11,
                        color=ACCENT,
                        weight=ft.FontWeight.BOLD,
                    ),
                ],
                spacing=1,
                tight=True,
            ),
        )
        chip.data = code
        self.history.controls = [
            chip,
            *[c for c in self.history.controls if getattr(c, "data", None) != code],
        ][:12]
        self.recent_box.visible = True

    def _show_recent(self, m: Match) -> None:
        self._show_match(m, "reciente")
        self.page.update()

    # ------------------------------------------------------------------ #
    # vincular codigo desconocido
    # ------------------------------------------------------------------ #
    def _on_search(self, e) -> None:
        if self.catalog is None:
            return
        query = (e.control.value or "").strip()
        self.candidates.controls.clear()
        if len(query) >= 3:
            self.candidates.controls.extend(
                self._candidate_row(m) for m in self.catalog.search(query, limit=10)
            )
        self.page.update()

    def _candidate_row(self, m: Match) -> ft.Control:
        return ft.Container(
            border_radius=12,
            padding=ft.Padding(10, 8, 10, 8),
            bgcolor=BG,
            ink=True,
            on_click=lambda _e, match=m: self._link(match),
            content=ft.Row(
                [
                    ft.Column(
                        [
                            ft.Text(m.title[:40], size=12, max_lines=1),
                            ft.Text(m.sku, size=10, color=MUTED),
                        ],
                        spacing=1,
                        expand=True,
                        tight=True,
                    ),
                    ft.Text(m.price_str, size=12, weight=ft.FontWeight.BOLD),
                ],
                spacing=8,
            ),
        )

    def _link(self, m: Match) -> None:
        if self.catalog is None or not self._pending_code:
            return
        code = self._pending_code
        if not self.catalog.link(code, m.sku, source="manual"):
            self._set_status("No se pudo guardar el vínculo", error=True)
            self.page.update()
            return

        self._pending_code = ""
        self.link_panel.visible = False
        self._refresh_stats()
        linked = Match(
            sku=m.sku,
            title=m.title,
            vendor=m.vendor,
            category=m.category,
            price=m.price,
            available=m.available,
            handle=m.handle,
            image_url=m.image_url,
            matched_by="ean",
            scanned_code=code,
            subcategory=m.subcategory,
            currency=m.currency,
            country=m.country,
            link=m.link,
        )
        self._add_history(linked, code)
        self._show_match(linked, "vinculo")
        self.page.update()

    # ------------------------------------------------------------------ #
    # teclado
    # ------------------------------------------------------------------ #
    async def _on_manual_submit(self, _e=None) -> None:
        """El campo hace dos cosas: número de artículo o búsqueda por nombre."""
        texto = (self.field.value or "").strip()
        if not texto:
            return
        if self._is_code(texto):
            self.field.value = ""
            await self._handle_code(texto, "teclado", force=True)
            return
        self.field.value = ""
        self._open_products(texto)

    @staticmethod
    def _is_code(texto: str) -> bool:
        """¿Es un número de artículo (o un EAN) y no un nombre?"""
        return bool(
            re.fullmatch(r"(?i)\s*(ve)?[-\s]?\d{4,14}\s*", texto or "")
        )

    # ------------------------------------------------------------------ #
    # buscar productos por nombre
    # ------------------------------------------------------------------ #
    def _open_products_click(self, _e=None) -> None:
        """Botón de la cabecera: abre el buscador con lo que haya escrito."""
        self._open_products(self.field.value or "")

    def _open_products(self, query: str = "") -> None:
        """Abre el buscador de productos, opcionalmente con una consulta."""
        if self.catalog is None:
            self._set_status("El catálogo no está disponible", error=True)
            self.page.update()
            return
        self.product_search.value = query
        self.product_panel.content = ft.Column(
            [
                ft.Row(
                    [
                        ft.Icon(ft.Icons.MANAGE_SEARCH, size=18, color=ACCENT),
                        self.product_title,
                    ],
                    spacing=8,
                ),
                self.product_search,
                self.product_count,
                self.product_list,
                ft.TextButton("Cerrar", on_click=self._close_sheet),
            ],
            spacing=10,
            horizontal_alignment=ft.CrossAxisAlignment.STRETCH,
        )
        self.product_panel.visible = True
        self.result_card.visible = False
        self.link_panel.visible = False
        self.reloj_panel.visible = False
        self._fill_products(query)
        self._open_sheet(self.product_panel)

    def _fill_products(self, query: str) -> None:
        """Rellena la lista de resultados para `query`."""
        self.product_list.controls.clear()
        query = (query or "").strip()
        if self.catalog is None:
            return
        if len(query) < 2:
            self.product_count.value = (
                "Escribe al menos 2 letras: nombre, marca o número."
            )
            encontrados: list[Match] = []
        else:
            try:
                encontrados = self.catalog.search(query, limit=30)
            except Exception:  # noqa: BLE001 - nunca debe tumbar la busqueda
                log.exception("Fallo buscando %r", query)
                encontrados = []
            if encontrados:
                self.product_count.value = (
                    f"{len(encontrados)} artículo(s) para «{query}»"
                    + (" (los primeros 30)" if len(encontrados) >= 30 else "")
                )
                self.product_list.controls.extend(
                    self._product_row(m) for m in encontrados
                )
            else:
                self.product_count.value = f"Sin resultados para «{query}»"
                self.product_list.controls.append(
                    ft.Text(
                        "Prueba con otra palabra: «taladro», «pintura», "
                        "«llave», o el número del artículo.",
                        size=12,
                        color=MUTED,
                    )
                )
        try:
            self.page.update()
        except Exception:  # noqa: BLE001 - pagina cerrándose
            log.debug("Sin página para la búsqueda", exc_info=True)

    def _on_product_search(self, e) -> None:
        self._fill_products(e.control.value or "")

    def _product_row(self, m: Match) -> ft.Control:
        """Fila de resultado: nombre, marca y precio; toca para abrir la ficha."""
        disponible = "Disponible" if m.available else "Agotado"
        return ft.Container(
            border_radius=12,
            padding=ft.Padding(10, 8, 10, 8),
            bgcolor=BG,
            ink=True,
            on_click=lambda _e, match=m: self._pick_product(match),
            content=ft.Row(
                [
                    ft.Column(
                        [
                            ft.Text(m.title[:60], size=12, max_lines=2),
                            ft.Text(
                                " · ".join(
                                    parte
                                    for parte in (m.sku, m.vendor, disponible)
                                    if parte
                                ),
                                size=10,
                                color=MUTED,
                                max_lines=1,
                            ),
                        ],
                        spacing=1,
                        expand=True,
                        tight=True,
                    ),
                    ft.Text(
                        m.price_str,
                        size=12,
                        weight=ft.FontWeight.BOLD,
                        color=GREEN if m.available else RED,
                    ),
                ],
                spacing=8,
                vertical_alignment=ft.CrossAxisAlignment.CENTER,
            ),
        )

    def _pick_product(self, m: Match) -> None:
        """Elegido de la lista: se abre su ficha como si se hubiera leído."""
        self._add_history(m, m.sku)
        self._show_match(m, "busqueda")
        self.page.update()


async def main(page: ft.Page) -> None:
    app = EpaScanner(page)
    app.build()
    await app.start()


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    ft.run(main)
