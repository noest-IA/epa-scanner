// Camara + lector para el escaner de EPA.
//
// Dos lectores, los dos dentro del APK y sin internet:
//   * codigo de barras (ML Kit Barcode): etiquetas de fabricante / EAN.
//   * texto impreso  (ML Kit Text Recognition): el numero del articulo
//     (por ejemplo "2432348" de VE-2432348), que casi nunca lleva codigo de
//     barras propio: va escrito en la etiqueta de la estanteria.
//
// Se usan fotos (no solo el flujo de video) porque la foto llega con toda la
// resolucion y con la rotacion ya corregida por la camara: es lo que hace que
// el texto pequeno se pueda leer. El flujo de video se mantiene para que el
// codigo de barras responda al instante.
//
// El widget dibuja un contador visible (fotogramas/fotos/barras/textos) para
// poder diagnosticar desde la propia pantalla, sin conectar el telefono.

import 'dart:async';
import 'dart:convert';
import 'dart:io';
import 'dart:typed_data';

import 'package:camera/camera.dart';
import 'package:flet/flet.dart';
import 'package:flutter/material.dart';
import 'package:google_mlkit_barcode_scanning/google_mlkit_barcode_scanning.dart';
import 'package:google_mlkit_text_recognition/google_mlkit_text_recognition.dart';

import 'reloj.dart';

class Extension extends FletExtension {
  @override
  Widget? createWidget(Key? key, Control control) {
    if (control.type == "EpaScanView") {
      return ScanView(key: key, control: control);
    }
    if (control.type == "EpaRelojView") {
      return RelojView(key: key, control: control);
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
  // Un lector para el video y otro para las fotos: asi la foto (que tarda mas)
  // no deja sin analizar los fotogramas.
  final BarcodeScanner _bars = BarcodeScanner(
    formats: const <BarcodeFormat>[BarcodeFormat.all],
  );
  final BarcodeScanner _barsFoto = BarcodeScanner(
    formats: const <BarcodeFormat>[BarcodeFormat.all],
  );
  final TextRecognizer _ocr = TextRecognizer(
    script: TextRecognitionScript.latin,
  );

  CameraController? _camera;
  Timer? _photoTimer;
  Timer? _watchdog;

  bool _opening = false;
  bool _disposed = false;
  bool _streaming = false;
  bool _permissionDenied = false;
  bool _resumeOnForeground = true;
  bool _torchOn = false;
  bool _busyFrame = false;
  bool _busyShot = false;

  String _error = "";
  String _lastCode = "";
  String _lastText = "";
  int _frames = 0;
  int _shots = 0;
  int _codes = 0;
  int _texts = 0;
  int _ocrReads = 0;
  int _detections = 0;
  int _photoFails = 0;
  DateTime _lastFrame = DateTime.fromMillisecondsSinceEpoch(0);
  DateTime _lastAnalysis = DateTime.fromMillisecondsSinceEpoch(0);

  // Un numero leido por OCR solo se publica si aparece en dos fotos seguidas:
  // asi no se dispara una busqueda por cualquier cifra que pase por delante.
  final Map<String, int> _textHits = <String, int>{};
  static final RegExp _numero = RegExp(r'(?<!\d)(\d{6,9})(?!\d)');

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addObserver(this);
    widget.control.addInvokeMethodListener(_invoke);
    unawaited(_open());
  }

  @override
  void dispose() {
    _disposed = true;
    WidgetsBinding.instance.removeObserver(this);
    widget.control.removeInvokeMethodListener(_invoke);
    unawaited(_teardown());
    unawaited(_bars.close());
    unawaited(_barsFoto.close());
    unawaited(_ocr.close());
    super.dispose();
  }

  @override
  void didChangeAppLifecycleState(AppLifecycleState state) {
    switch (state) {
      case AppLifecycleState.resumed:
        if (_resumeOnForeground && _camera == null) {
          unawaited(_open());
        }
      case AppLifecycleState.inactive:
      case AppLifecycleState.hidden:
      case AppLifecycleState.paused:
      case AppLifecycleState.detached:
        unawaited(_teardown());
    }
  }

  // -- ciclo de vida de la camara ---------------------------------------- //
  Future<void> _teardown() async {
    _photoTimer?.cancel();
    _photoTimer = null;
    _watchdog?.cancel();
    _watchdog = null;
    _streaming = false;
    final CameraController? cam = _camera;
    _camera = null;
    if (cam != null) {
      try {
        await cam.dispose();
      } catch (_) {
        // Ya estaba cerrada.
      }
    }
    if (mounted) {
      setState(() {});
    }
  }

  Future<void> _open() async {
    if (_opening || _disposed) {
      return;
    }
    _opening = true;
    try {
      final List<CameraDescription> cameras = await availableCameras();
      if (cameras.isEmpty) {
        _fail("el telefono no informa de ninguna camara");
        return;
      }
      CameraDescription chosen = cameras.first;
      for (final CameraDescription c in cameras) {
        if (c.lensDirection == CameraLensDirection.back) {
          chosen = c;
          break;
        }
      }
      final CameraController cam = CameraController(
        chosen,
        ResolutionPreset.veryHigh,
        enableAudio: false,
        imageFormatGroup: ImageFormatGroup.yuv420,
      );
      await cam.initialize();
      if (_disposed) {
        await cam.dispose();
        return;
      }
      _camera = cam;
      _error = "";
      _permissionDenied = false;

      try {
        await cam.setFocusMode(FocusMode.auto);
      } catch (_) {
        // Algunos telefonos no dejan cambiar el enfoque: sigue el automatico.
      }

      // El video solo lee codigos de barras; el texto va por las fotos.
      try {
        await cam.startImageStream(_onFrame);
        _streaming = true;
      } catch (_) {
        _streaming = false;
      }

      _watchdog = Timer.periodic(
        const Duration(seconds: 2),
        (_) => _checkStream(),
      );
      _startPhotoMode();
      if (mounted) {
        setState(() {});
      }
    } catch (error) {
      final String detalle = _short(error);
      if (detalle.toLowerCase().contains("denied") ||
          detalle.toLowerCase().contains("permission")) {
        _permissionDenied = true;
      }
      _fail(detalle);
    } finally {
      _opening = false;
    }
  }

  /// Si el flujo no trae fotogramas, se anota (la foto sigue funcionando).
  void _checkStream() {
    if (_streaming &&
        _camera != null &&
        DateTime.now().difference(_lastFrame) > const Duration(seconds: 4)) {
      _streaming = false;
      final CameraController? cam = _camera;
      if (cam != null) {
        unawaited(cam.stopImageStream().catchError((Object _) {}));
      }
      if (mounted) {
        setState(() {});
      }
    }
  }

  /// Las fotos van siempre encendidas: son las que leen el numero impreso.
  void _startPhotoMode() {
    _photoTimer?.cancel();
    _photoTimer = Timer.periodic(
      const Duration(milliseconds: 1600),
      (_) => unawaited(_shoot()),
    );
    unawaited(_shoot());
  }

  // -- captura y decodificacion ------------------------------------------ //
  Future<void> _shoot() async {
    final CameraController? cam = _camera;
    if (cam == null || !cam.value.isInitialized || _busyShot || _disposed) {
      return;
    }
    _busyShot = true;
    String ruta = "";
    try {
      final XFile foto = await cam.takePicture();
      ruta = foto.path;
      _shots++;
      _photoFails = 0;

      final List<Barcode> codigos =
          await _barsFoto.processImage(InputImage.fromFilePath(ruta));
      if (!_emitirBarras(codigos)) {
        // Sin codigo de barras: se busca el numero impreso.
        await _leerTexto(ruta);
      }
    } catch (error) {
      _photoFails++;
      _error = _short(error);
    } finally {
      if (ruta.isNotEmpty) {
        try {
          // La foto es temporal: sin borrarla la cache crece cada minuto.
          final File archivo = File(ruta);
          if (await archivo.exists()) {
            await archivo.delete();
          }
        } catch (_) {
          // El sistema limpia la cache si no se puede borrar.
        }
      }
      _busyShot = false;
      if (mounted) {
        setState(() {});
      }
    }
  }

  Future<void> _leerTexto(String ruta) async {
    try {
      final RecognizedText texto =
          await _ocr.processImage(InputImage.fromFilePath(ruta));
      _ocrReads++;
      _candidatoDeTexto(texto);
    } catch (error) {
      _error = _short(error);
    }
  }

  /// Busca un numero de articulo en el texto leido y lo publica al repetirse.
  void _candidatoDeTexto(RecognizedText texto) {
    final Map<String, int> vistos = <String, int>{};
    for (final TextBlock bloque in texto.blocks) {
      for (final TextLine linea in bloque.lines) {
        for (final Match m in _numero.allMatches(linea.text)) {
          final String numero = m.group(1) ?? "";
          if (numero.length < 6 || numero.startsWith("0")) {
            continue; // anios, telefonos, codigos postales
          }
          vistos[numero] = (vistos[numero] ?? 0) + 1;
        }
      }
    }
    if (vistos.isEmpty) {
      return;
    }
    final List<String> numeros = vistos.keys.toList()
      ..sort((String a, String b) {
        final int repetido = (vistos[b] ?? 0).compareTo(vistos[a] ?? 0);
        return repetido != 0 ? repetido : b.length.compareTo(a.length);
      });
    final String elegido = numeros.first;
    _lastText = elegido;
    _textHits[elegido] = (_textHits[elegido] ?? 0) + 1;
    _textHits.removeWhere(
      (String clave, int veces) => clave != elegido && veces < 2,
    );
    if ((_textHits[elegido] ?? 0) >= 2) {
      _textHits.remove(elegido);
      _texts++;
      _publicar(elegido, "texto");
    }
  }

  void _onFrame(CameraImage image) {
    _frames++;
    _lastFrame = DateTime.now();
    if (_busyFrame || _disposed) {
      return;
    }
    final DateTime now = DateTime.now();
    if (now.difference(_lastAnalysis) < const Duration(milliseconds: 400)) {
      return;
    }
    if (image.format.group != ImageFormatGroup.yuv420 || image.planes.length < 3) {
      return;
    }
    final CameraController? cam = _camera;
    if (cam == null) {
      return;
    }
    _lastAnalysis = now;
    _busyFrame = true;

    Uint8List bytes;
    try {
      bytes = _toNv21(image);
    } catch (error) {
      _busyFrame = false;
      _error = _short(error);
      return;
    }

    final InputImage input = InputImage.fromBytes(
      bytes: bytes,
      metadata: InputImageMetadata(
        size: Size(image.width.toDouble(), image.height.toDouble()),
        rotation: _rotation(cam.description.sensorOrientation),
        format: InputImageFormat.nv21,
        bytesPerRow: image.planes[0].bytesPerRow,
      ),
    );

    _bars
        .processImage(input)
        .then(_emitirBarras)
        .catchError((Object error) {
          _error = _short(error);
          return false;
        })
        .whenComplete(() {
          _busyFrame = false;
        });
  }

  bool _emitirBarras(List<Barcode> codes) {
    for (final Barcode code in codes) {
      final String? value = (code.rawValue ?? code.displayValue)?.trim();
      if (value == null || value.isEmpty) {
        continue;
      }
      _codes++;
      _publicar(value, code.format.name);
      return true;
    }
    return false;
  }

  void _publicar(String valor, String formato) {
    _lastCode = valor;
    _error = "";
    _detections++;
    widget.control.triggerEventWithoutSubscribers(
      "detect",
      jsonEncode(<String, String>{"code": valor, "format": formato}),
    );
    if (mounted) {
      setState(() {});
    }
  }

  InputImageRotation _rotation(int grados) {
    switch (grados) {
      case 90:
        return InputImageRotation.rotation90deg;
      case 180:
        return InputImageRotation.rotation180deg;
      case 270:
        return InputImageRotation.rotation270deg;
      default:
        return InputImageRotation.rotation0deg;
    }
  }

  /// YUV420 (3 planos) -> NV21, que es lo que espera ML Kit en Android.
  Uint8List _toNv21(CameraImage image) {
    final int width = image.width;
    final int height = image.height;
    final int ySize = width * height;
    final Uint8List out = Uint8List(ySize + (width * height) ~/ 2);

    final y = image.planes[0];
    int pos = 0;
    if (y.bytesPerRow == width) {
      out.setRange(0, ySize, y.bytes);
      pos = ySize;
    } else {
      for (int row = 0; row < height; row++) {
        final int start = row * y.bytesPerRow;
        out.setRange(pos, pos + width, y.bytes, start);
        pos += width;
      }
    }

    final u = image.planes[1];
    final v = image.planes[2];
    final int uvRowStride = u.bytesPerRow;
    final int uvPixelStride = u.bytesPerPixel ?? 1;
    int uv = ySize;
    for (int row = 0; row < height ~/ 2; row++) {
      final int rowStart = row * uvRowStride;
      for (int col = 0; col < width ~/ 2; col++) {
        final int idx = rowStart + col * uvPixelStride;
        if (idx >= v.bytes.length || idx >= u.bytes.length || uv + 1 >= out.length) {
          return out;
        }
        out[uv++] = v.bytes[idx];
        out[uv++] = u.bytes[idx];
      }
    }
    return out;
  }

  // -- metodos que invoca Python ----------------------------------------- //
  Future<dynamic> _invoke(String name, dynamic args) async {
    switch (name) {
      case "torch":
        final CameraController? cam = _camera;
        if (cam == null || !cam.value.isInitialized) {
          return "unavailable";
        }
        _torchOn = !_torchOn;
        try {
          await cam.setFlashMode(_torchOn ? FlashMode.torch : FlashMode.off);
        } catch (_) {
          _torchOn = false;
          return "unavailable";
        }
        return _torchOn ? "on" : "off";
      case "stop":
        _resumeOnForeground = false;
        await _teardown();
        return "stopped";
      case "start":
        _resumeOnForeground = true;
        await _open();
        return "started";
      case "status":
        final CameraController? cam = _camera;
        return jsonEncode(<String, dynamic>{
          "running": cam != null && cam.value.isInitialized,
          "permission": !_permissionDenied,
          "error": _error,
          "frames": _frames,
          "shots": _shots,
          "codes": _codes,
          "texts": _texts,
          "ocr": _ocrReads,
          "photo_fails": _photoFails,
          "detections": _detections,
          "streaming": _streaming,
          "torch": _torchOn,
          "last": _lastCode,
          "last_text": _lastText,
          "opening": _opening,
        });
    }
    return null;
  }

  String _short(Object error) {
    String texto = error.toString();
    if (texto.startsWith("CameraException(")) {
      texto = texto.substring("CameraException(".length);
    }
    if (texto.length > 120) {
      texto = "${texto.substring(0, 120)}…";
    }
    return texto;
  }

  void _fail(String detalle) {
    _error = detalle;
    if (mounted) {
      setState(() {});
    }
  }

  // -- interfaz ----------------------------------------------------------- //
  @override
  Widget build(BuildContext context) {
    return LayoutControl(
      control: widget.control,
      child: LayoutBuilder(
        builder: (BuildContext context, BoxConstraints cons) {
          final Size pantalla = MediaQuery.sizeOf(context);
          final double ancho = cons.maxWidth.isFinite && cons.maxWidth > 0
              ? cons.maxWidth
              : pantalla.width;
          final double alto = cons.maxHeight.isFinite && cons.maxHeight > 0
              ? cons.maxHeight
              : ancho * 0.75;
          return SizedBox(
            width: ancho,
            height: alto,
            child: _cuerpo(context),
          );
        },
      ),
    );
  }

  Widget _cuerpo(BuildContext context) {
    final CameraController? cam = _camera;
    if (cam == null || !cam.value.isInitialized) {
      return ColoredBox(
        color: const Color(0xFF101114),
        child: Center(
          child: Padding(
            padding: const EdgeInsets.all(22),
            child: Column(
              mainAxisSize: MainAxisSize.min,
              children: <Widget>[
                const Icon(
                  Icons.videocam_outlined,
                  color: Color(0xFF9AA0AC),
                  size: 44,
                ),
                const SizedBox(height: 10),
                Text(
                  _error.isEmpty
                      ? (cam == null
                          ? 'Abriendo la cámara…'
                          : 'Preparando la cámara…')
                      : 'No se pudo abrir la cámara:\n$_error',
                  textAlign: TextAlign.center,
                  style: TextStyle(
                    color: _error.isEmpty
                        ? const Color(0xFF9AA0AC)
                        : const Color(0xFFFF8A8A),
                    fontSize: 13,
                  ),
                ),
              ],
            ),
          ),
        ),
      );
    }

    return ClipRect(
      child: Stack(
        fit: StackFit.expand,
        children: <Widget>[
          Center(child: CameraPreview(cam)),
          Positioned(
            left: 8,
            right: 8,
            bottom: 8,
            child: Container(
              padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 6),
              decoration: BoxDecoration(
                color: const Color(0xB3000000),
                borderRadius: BorderRadius.circular(14),
              ),
              child: Text(
                'fotogramas=$_frames · fotos=$_shots'
                ' · barras=$_codes · textos=$_texts'
                '${_lastText.isEmpty ? '' : ' · leyó $_lastText'}'
                '${_error.isEmpty ? '' : ' · $_error'}',
                textAlign: TextAlign.center,
                style: const TextStyle(color: Color(0xFFEDEFF3), fontSize: 10),
              ),
            ),
          ),
        ],
      ),
    );
  }
}
