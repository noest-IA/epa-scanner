// Camara + lector de codigos de barras para el escaner de EPA.
//
// No se usa el analizador del paquete de la camara: aqui se toman los
// fotogramas y se pasan a ML Kit (que viene dentro del APK y funciona sin
// internet). Si el telefono no entrega fotogramas en stream, la app cambia
// sola a "modo foto": captura una imagen cada poco y la decodifica igual.
//
// El widget dibuja ademas un contador visible (fotos/lecturas) para poder
// diagnosticar desde la propia pantalla, sin conectar el telefono a nada.

import 'dart:async';
import 'dart:convert';
import 'dart:io';
import 'dart:typed_data';

import 'package:camera/camera.dart';
import 'package:flet/flet.dart';
import 'package:flutter/material.dart';
import 'package:google_mlkit_barcode_scanning/google_mlkit_barcode_scanning.dart';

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
  final BarcodeScanner _scanner = BarcodeScanner(
    formats: const <BarcodeFormat>[BarcodeFormat.all],
  );

  CameraController? _camera;
  Timer? _photoTimer;
  Timer? _watchdog;

  bool _opening = false;
  bool _busy = false;
  bool _disposed = false;
  bool _streaming = false;
  bool _permissionDenied = false;
  bool _resumeOnForeground = true;
  bool _torchOn = false;

  String _error = "";
  String _lastCode = "";
  int _frames = 0;
  int _shots = 0;
  int _detections = 0;
  DateTime _lastFrame = DateTime.fromMillisecondsSinceEpoch(0);
  DateTime _lastAnalysis = DateTime.fromMillisecondsSinceEpoch(0);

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
    unawaited(_scanner.close());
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
        ResolutionPreset.medium,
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

      // Primero se intenta el flujo de fotogramas (sin sonido de obturador).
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
      if (!_streaming) {
        _startPhotoMode();
      }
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

  /// Si el stream no trae fotogramas, se cambia a capturar fotos.
  void _checkStream() {
    if (_streaming &&
        _camera != null &&
        DateTime.now().difference(_lastFrame) > const Duration(seconds: 4)) {
      _streaming = false;
      final CameraController? cam = _camera;
      if (cam != null) {
        unawaited(cam.stopImageStream().catchError((Object _) {}));
      }
      _startPhotoMode();
    }
  }

  void _startPhotoMode() {
    _photoTimer?.cancel();
    _photoTimer = Timer.periodic(
      const Duration(milliseconds: 1200),
      (_) => unawaited(_shoot()),
    );
    unawaited(_shoot());
  }

  // -- captura y decodificacion ------------------------------------------ //
  Future<void> _shoot() async {
    final CameraController? cam = _camera;
    if (cam == null || !cam.value.isInitialized || _busy || _disposed) {
      return;
    }
    _busy = true;
    try {
      final foto = await cam.takePicture();
      _shots++;
      final List<Barcode> codes = await _scanner.processImage(
        InputImage.fromFilePath(foto.path),
      );
      try {
        // La foto es temporal: si no se borra, ocupa varios MB por minuto.
        final File archivo = File(foto.path);
        if (await archivo.exists()) {
          await archivo.delete();
        }
      } catch (_) {
        // El sistema limpia la cache si no se puede borrar.
      }
      _emit(codes);
    } catch (error) {
      _error = _short(error);
      if (mounted) {
        setState(() {});
      }
    } finally {
      _busy = false;
    }
  }

  void _onFrame(CameraImage image) {
    _frames++;
    _lastFrame = DateTime.now();
    if (_busy || _disposed) {
      return;
    }
    final DateTime now = DateTime.now();
    if (now.difference(_lastAnalysis) < const Duration(milliseconds: 250)) {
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
    _busy = true;

    Uint8List bytes;
    try {
      bytes = _toNv21(image);
    } catch (error) {
      _busy = false;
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

    _scanner
        .processImage(input)
        .then(_emit)
        .catchError((Object error) {
          _error = _short(error);
        })
        .whenComplete(() {
          _busy = false;
        });
  }

  void _emit(List<Barcode> codes) {
    for (final Barcode code in codes) {
      final String? value = (code.rawValue ?? code.displayValue)?.trim();
      if (value == null || value.isEmpty) {
        continue;
      }
      _detections++;
      _lastCode = value;
      _error = "";
      widget.control.triggerEventWithoutSubscribers(
        "detect",
        jsonEncode(<String, String>{
          "code": value,
          "format": code.format.name,
        }),
      );
      break;
    }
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
          "detections": _detections,
          "streaming": _streaming,
          "torch": _torchOn,
          "last": _lastCode,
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
                'fotogramas=$_frames · fotos=$_shots · lecturas=$_detections'
                '${_streaming ? '' : ' · modo foto'}'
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
