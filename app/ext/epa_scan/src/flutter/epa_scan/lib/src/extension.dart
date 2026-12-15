// Camara + lector de codigos de barras para el escaner de EPA.
//
// Usa ML Kit (paquete mobile_scanner) en vez de decodificar fotos en Python:
// el telefono reconoce el codigo dentro del propio aparato, en tiempo real y
// sin enviar imagenes a ninguna parte.

import 'dart:convert';

import 'package:flet/flet.dart';
import 'package:flutter/material.dart';
import 'package:mobile_scanner/mobile_scanner.dart';

class Extension extends FletExtension {
  @override
  Widget? createWidget(Key? key, Control control) {
    if (control.type == "EpaScanView") {
      return ScanView(key: key, control: control);
    }
    return null;
  }
}

class ScanView extends StatefulWidget {
  final Control control;

  const ScanView({super.key, required this.control});

  @override
  State<ScanView> createState() => _ScanViewState();
}

class _ScanViewState extends State<ScanView> with WidgetsBindingObserver {
  final MobileScannerController _camera = MobileScannerController(
    // Sin limite de fotogramas: cada imagen se analiza, a costa de algo mas de
    // bateria. Con `normal` el detector podia saltarse etiquetas pequeñas.
    detectionSpeed: DetectionSpeed.unrestricted,
    torchEnabled: false,
    // Sin lista de formatos: ML Kit intenta todos (EAN, UPC, Code128, Code39,
    // Code93, ITF, Codabar, DataMatrix, PDF417, Aztec y QR). Restringirla hacia
    // que una etiqueta con un formato distinto no se leyera nunca.
  );

  // Si la app detuvo la camara a proposito (panel abierto), no se reanuda
  // sola al volver del segundo plano.
  bool _resumeOnForeground = true;

  // El estado de la linterna llega por un stream asincrono, asi que se guarda
  // lo que el usuario pidio para que el boton responda al instante.
  bool _torchOn = false;

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addObserver(this);
    widget.control.addInvokeMethodListener(_invoke);
  }

  @override
  void dispose() {
    WidgetsBinding.instance.removeObserver(this);
    widget.control.removeInvokeMethodListener(_invoke);
    _camera.dispose();
    super.dispose();
  }

  // Con un controlador propio la app debe soltar la camara al pasar a segundo
  // plano: si no, Android puede cortar el proceso o dejar el sensor encendido.
  @override
  void didChangeAppLifecycleState(AppLifecycleState state) {
    switch (state) {
      case AppLifecycleState.resumed:
        if (_resumeOnForeground) {
          _safeStart();
        }
      case AppLifecycleState.inactive:
      case AppLifecycleState.hidden:
      case AppLifecycleState.paused:
      case AppLifecycleState.detached:
        _safeStop();
    }
  }

  bool get _busy =>
      _camera.value.isRunning || _camera.value.isStarting;

  Future<void> _safeStart() async {
    if (_busy) {
      return;
    }
    try {
      await _camera.start();
    } catch (_) {
      // Sin permiso o sin camara: la interfaz lo muestra en errorBuilder.
    }
  }

  Future<void> _safeStop() async {
    if (!_busy) {
      return;
    }
    try {
      await _camera.stop();
    } catch (_) {
      // Nada que hacer: la camara ya estaba detenida.
    }
  }

  Future<dynamic> _invoke(String name, dynamic args) async {
    try {
      switch (name) {
        case "torch":
          await _camera.toggleTorch();
          _torchOn = !_torchOn;
          return _torchOn ? "on" : "off";
        case "start":
          _resumeOnForeground = true;
          await _safeStart();
          return "started";
        case "stop":
          _resumeOnForeground = false;
          await _safeStop();
          return "stopped";
        case "status":
          final MobileScannerState value = _camera.value;
          return jsonEncode(<String, dynamic>{
            "running": value.isRunning,
            "starting": value.isStarting,
            "permission": value.hasCameraPermission,
            "torch": _torchOn,
            "error": value.error == null
                ? ""
                : "${value.error!.errorCode.name}: "
                    "${value.error!.errorDetails?.message ?? ''}",
          });
      }
    } catch (error) {
      return "error: $error";
    }
    return null;
  }

  void _onDetect(BarcodeCapture capture) {
    for (final code in capture.barcodes) {
      // displayValue rellena los huecos que rawValue deja en algunos formatos.
      final String? value = (code.rawValue ?? code.displayValue)?.trim();
      if (value == null || value.isEmpty) {
        continue;
      }
      // Se envia sin exigir que Flet tenga el manejador marcado: el chequeo
      // interno de triggerEvent descartaba la lectura en silencio si la
      // propiedad on_detect no llegaba como `true`.
      widget.control.triggerEventWithoutSubscribers(
        "detect",
        jsonEncode(<String, String>{
          "code": value,
          "format": code.format.name,
        }),
      );
      break;
    }
  }

  @override
  Widget build(BuildContext context) {
    return LayoutControl(
      control: widget.control,
      // El widget nativo necesita medidas finitas: si el padre entrega alto o
      // ancho infinito, Flutter no dibuja nada (pantalla vacia). Aqui se
      // resuelve con el tamaño de la pantalla como respaldo.
      child: LayoutBuilder(
        builder: (BuildContext context, BoxConstraints outer) {
          final Size screen = MediaQuery.sizeOf(context);
          final double width =
              outer.maxWidth.isFinite && outer.maxWidth > 0
                  ? outer.maxWidth
                  : screen.width;
          final double height =
              outer.maxHeight.isFinite && outer.maxHeight > 0
                  ? outer.maxHeight
                  : width * 0.75;
          return SizedBox(
            width: width,
            height: height,
            child: _scanner(context),
          );
        },
      ),
    );
  }

  Widget _scanner(BuildContext context) {
    return MobileScanner(
      controller: _camera,
      fit: BoxFit.cover,
      tapToFocus: true,
      onDetect: _onDetect,
      overlayBuilder: (BuildContext context, BoxConstraints inner) {
        final Size box = inner.biggest;
        if (!box.width.isFinite || !box.height.isFinite) {
          return const SizedBox.shrink();
        }
        // Marco solo decorativo: ML Kit lee el cuadro completo, que es mas
        // tolerante con codigos pequeños o torcidos.
        final Rect frame = Rect.fromCenter(
          center: Offset(box.width / 2, box.height / 2),
          width: box.width * 0.86,
          height: box.height * 0.34,
        );
        return IgnorePointer(
            child: Stack(
              children: <Widget>[
                Positioned.fromRect(
                  rect: frame,
                  child: DecoratedBox(
                    decoration: BoxDecoration(
                      border: Border.all(
                        color: const Color(0xE6FFFFFF),
                        width: 2,
                      ),
                      borderRadius: BorderRadius.circular(16),
                    ),
                  ),
                ),
                Positioned(
                  left: 0,
                  right: 0,
                  bottom: 14,
                  child: Center(
                    child: Container(
                      padding: const EdgeInsets.symmetric(
                        horizontal: 12,
                        vertical: 6,
                      ),
                      decoration: BoxDecoration(
                        color: const Color(0x99000000),
                        borderRadius: BorderRadius.circular(20),
                      ),
                      child: const Text(
                        'Apunta al codigo de barras',
                        style: TextStyle(
                          color: Color(0xFFEDEFF3),
                          fontSize: 12,
                        ),
                      ),
                    ),
                  ),
                ),
              ],
            ),
          );
        },
        placeholderBuilder: (BuildContext context) => const ColoredBox(
          color: Color(0xFF101114),
          child: Center(
            child: SizedBox(
              width: 28,
              height: 28,
              child: CircularProgressIndicator(
                strokeWidth: 2,
                color: Color(0xFFFF7A1A),
              ),
            ),
          ),
        ),
        errorBuilder: (BuildContext context, MobileScannerException error) {
          final String detail = error.errorDetails?.message ??
              error.errorCode.name.replaceAll('_', ' ');
          return ColoredBox(
            color: const Color(0xFF101114),
            child: Center(
              child: Padding(
                padding: const EdgeInsets.all(22),
                child: Column(
                  mainAxisSize: MainAxisSize.min,
                  children: <Widget>[
                    const Icon(
                      Icons.videocam_off_outlined,
                      color: Color(0xFF9AA0AC),
                      size: 46,
                    ),
                    const SizedBox(height: 12),
                    const Text(
                      'No se pudo abrir la camara',
                      textAlign: TextAlign.center,
                      style: TextStyle(
                        color: Color(0xFFEDEFF3),
                        fontSize: 14,
                        fontWeight: FontWeight.bold,
                      ),
                    ),
                    const SizedBox(height: 6),
                    Text(
                      detail,
                      textAlign: TextAlign.center,
                      style: const TextStyle(
                        color: Color(0xFF9AA0AC),
                        fontSize: 12,
                      ),
                    ),
                    const SizedBox(height: 4),
                    const Text(
                      'Revisa el permiso de camara en Ajustes.',
                      textAlign: TextAlign.center,
                      style: TextStyle(
                        color: Color(0xFF9AA0AC),
                        fontSize: 12,
                      ),
                    ),
                  ],
                ),
              ),
            ),
          );
        },
    );
  }
}
