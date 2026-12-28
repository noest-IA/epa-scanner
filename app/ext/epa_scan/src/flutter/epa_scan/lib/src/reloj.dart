// Diagnostico del reloj Bluetooth (BLE) para el escaner de EPA.
//
// No envia nada a internet: solo usa el Bluetooth del telefono para
//   1. escanear dispositivos cercanos y ver como se anuncia el reloj,
//   2. conectarse y leer sus servicios/caracteristicas GATT (la "forma"
//      de la conexion que usa la app del fabricante),
//   3. escuchar unos segundos las notificaciones que mande el reloj,
//   4. probar si los botones del reloj llegan como teclas multimedia
//      (pista: la app del reloj normalmente reenvia esas teclas al
//      telefono; aqui se abren con una MediaSession en Android).

import 'dart:async';
import 'dart:convert';
import 'dart:io';
import 'dart:typed_data';

import 'package:flet/flet.dart';
import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:universal_ble/universal_ble.dart';

class RelojView extends StatefulWidget {
  final Control control;

  const RelojView({super.key, required this.control});

  @override
  State<RelojView> createState() => _RelojViewState();
}

class _RelojViewState extends State<RelojView> {
  static const MethodChannel _canalTeclas =
      MethodChannel('ve.epascanner.epa_scan/teclas');

  bool _teclasActivas = false;
  String _conectado = "";
  // Sube con cada "detener": las tareas en espera (escaneo/escucha) lo miran
  // para salir antes de tiempo y no pisar una operacion nueva.
  int _generacion = 0;

  @override
  void initState() {
    super.initState();
    widget.control.addInvokeMethodListener(_invoke);
    _canalTeclas.setMethodCallHandler(_desdeJava);
  }

  @override
  void dispose() {
    widget.control.removeInvokeMethodListener(_invoke);
    _canalTeclas.setMethodCallHandler(null);
    unawaited(_limpiar());
    super.dispose();
  }

  Future<dynamic> _desdeJava(MethodCall call) async {
    if (call.method == "tecla") {
      final Map<String, dynamic> datos = <String, dynamic>{};
      final dynamic args = call.arguments;
      if (args is Map) {
        args.forEach((dynamic k, dynamic v) {
          datos["$k"] = v;
        });
      }
      try {
        widget.control
            .triggerEventWithoutSubscribers("tecla", jsonEncode(datos));
      } catch (_) {
        // El panel ya se cerro: no hay a quien avisar.
      }
    }
    return null;
  }

  /// Corta lo que haya quedado a medias al cerrar el panel: escaneo,
  /// conexion y sesion de teclas. Las esperas en curso salen solas.
  Future<void> _limpiar() async {
    await _detener();
  }

  Future<Map<String, dynamic>> _detener() async {
    _generacion++;
    try {
      if (await UniversalBle.isScanning()) {
        await UniversalBle.stopScan();
      }
    } catch (_) {
      // Escritorio o Bluetooth apagado.
    }
    try {
      UniversalBle.onScanResult = null;
    } catch (_) {
      // Sin plataforma BLE.
    }
    try {
      UniversalBle.onValueChange = null;
    } catch (_) {
      // Sin plataforma BLE.
    }
    if (_conectado.isNotEmpty) {
      final String id = _conectado;
      _conectado = "";
      try {
        await UniversalBle.disconnect(id, timeout: const Duration(seconds: 4));
      } catch (_) {
        // Ya estaba desconectado.
      }
    }
    if (_teclasActivas) {
      _teclasActivas = false;
      try {
        await _canalTeclas.invokeMethod<String>("parar");
      } catch (_) {
        // Sin plugin (escritorio): nada que parar.
      }
    }
    return <String, dynamic>{"ok": true};
  }

  /// Espera en trozos de 100 ms y se corta si llega un "detener".
  Future<bool> _esperar(int segundos, int gen) async {
    for (int i = 0; i < segundos * 10; i++) {
      await Future<void>.delayed(const Duration(milliseconds: 100));
      if (_generacion != gen) {
        return false;
      }
    }
    return true;
  }

  // -- metodos que invoca Python ------------------------------------------ //
  Future<dynamic> _invoke(String name, dynamic args) async {
    final Map<String, dynamic> mapa =
        args is Map ? Map<String, dynamic>.from(args) : <String, dynamic>{};
    Map<String, dynamic> res;
    switch (name) {
      case "estado":
        res = await _estado();
        break;
      case "escanear":
        res = await _escanear(_entero(mapa["segundos"], 12, 4, 25));
        break;
      case "conectar":
        res = await _conectar("${mapa["id"] ?? ""}");
        break;
      case "escuchar":
        res = await _escuchar(
          "${mapa["id"] ?? ""}",
          _entero(mapa["segundos"], 15, 5, 40),
        );
        break;
      case "teclas":
        res = await _teclas(mapa["activar"] == true);
        break;
      case "dispositivos":
        res = await _dispositivos();
        break;
      case "detener":
        res = await _detener();
        break;
      default:
        res = <String, dynamic>{"ok": false, "error": "metodo desconocido"};
    }
    return jsonEncode(res);
  }

  static int _entero(dynamic valor, int porDefecto, int minimo, int maximo) {
    int n = porDefecto;
    if (valor is int) {
      n = valor;
    } else if (valor is num) {
      n = valor.toInt();
    } else if (valor is String) {
      n = int.tryParse(valor) ?? porDefecto;
    }
    if (n < minimo) {
      return minimo;
    }
    if (n > maximo) {
      return maximo;
    }
    return n;
  }

  Future<Map<String, dynamic>> _estado() async {
    try {
      final AvailabilityState st =
          await UniversalBle.getBluetoothAvailabilityState();
      return <String, dynamic>{
        "ok": true,
        "ble": st.name,
        "plataforma": Platform.operatingSystem,
      };
    } catch (error) {
      return <String, dynamic>{
        "ok": false,
        "ble": "error",
        "error": _short(error),
        "plataforma": Platform.operatingSystem,
      };
    }
  }

  /// Dispositivos Bluetooth que el telefono ya conoce (emparejados o con
  /// conexion GATT activa, p. ej. el reloj mientras lo usa su app). Sirve
  /// para conectar por direccion aunque el reloj no se anuncie en el escaneo.
  Future<Map<String, dynamic>> _dispositivos() async {
    try {
      final dynamic r =
          await _canalTeclas.invokeMethod<dynamic>("dispositivos");
      final List<Map<String, dynamic>> lista = <Map<String, dynamic>>[];
      if (r is List) {
        for (final dynamic e in r) {
          if (e is Map) {
            lista.add(Map<String, dynamic>.from(e));
          }
        }
      }
      lista.sort((Map<String, dynamic> a, Map<String, dynamic> b) {
        final int ca = (a["conectado"] == true) ? 0 : 1;
        final int cb = (b["conectado"] == true) ? 0 : 1;
        if (ca != cb) {
          return ca - cb;
        }
        final int ea = (a["emparejado"] == true) ? 0 : 1;
        final int eb = (b["emparejado"] == true) ? 0 : 1;
        if (ea != eb) {
          return ea - eb;
        }
        return "${a["nombre"] ?? ""}"
            .toLowerCase()
            .compareTo("${b["nombre"] ?? ""}".toLowerCase());
      });
      return <String, dynamic>{"ok": true, "dispositivos": lista};
    } on MissingPluginException {
      return <String, dynamic>{
        "ok": false,
        "sin_permiso": false,
        "error": "Solo disponible en el teléfono (Android)",
      };
    } on PlatformException catch (error) {
      return <String, dynamic>{
        "ok": false,
        "sin_permiso": error.code == "sin_permiso",
        "error": error.message ?? error.code,
      };
    } catch (error) {
      return <String, dynamic>{"ok": false, "error": _short(error)};
    }
  }

  Future<Map<String, dynamic>> _escanear(int segundos) async {
    final Map<String, Map<String, dynamic>> vistos =
        <String, Map<String, dynamic>>{};
    final int gen = _generacion;
    try {
      await UniversalBle.requestPermissions();
      if (_generacion != gen) {
        return <String, dynamic>{
          "ok": true,
          "dispositivos": <Map<String, dynamic>>[],
          "total": 0,
          "error": "",
        };
      }
      UniversalBle.onScanResult = (BleDevice d) {
        final String nombre = (d.name ?? "").trim();
        final int rssi = d.rssi ?? -127;
        final List<String> servicios = d.services.toList();
        final List<String> fabricante = d.manufacturerDataList
            .map((ManufacturerData m) =>
                "${m.companyIdRadix16}:${m.payloadRadix16}")
            .toList();
        final Map<String, String> datos = <String, String>{};
        d.serviceData.forEach((String k, Uint8List v) {
          datos[k] = _hex(v);
        });

        final Map<String, dynamic>? previo = vistos[d.deviceId];
        if (previo == null) {
          vistos[d.deviceId] = <String, dynamic>{
            "id": d.deviceId,
            "nombre": nombre,
            "rssi": rssi,
            "servicios": servicios,
            "fabricante": fabricante,
            "datos": datos,
            "emparejado": d.paired ?? false,
          };
        } else {
          if (nombre.isNotEmpty) {
            previo["nombre"] = nombre;
          }
          if (rssi > (previo["rssi"] as int)) {
            previo["rssi"] = rssi;
          }
          if (servicios.isNotEmpty) {
            previo["servicios"] = servicios;
          }
          if (fabricante.isNotEmpty) {
            previo["fabricante"] = fabricante;
          }
          if (datos.isNotEmpty) {
            previo["datos"] = datos;
          }
          previo["emparejado"] =
              (previo["emparejado"] as bool) || (d.paired ?? false);
        }
      };

      // Modo de baja latencia: escucha mas seguido que el modo equilibrado,
      // que puede tardar varios segundos en reportar un anuncio.
      await UniversalBle.startScan(
        platformConfig: PlatformConfig(
          android: AndroidOptions(scanMode: AndroidScanMode.lowLatency),
        ),
      );
      await _esperar(segundos, gen);
      if (_generacion == gen) {
        try {
          await UniversalBle.stopScan();
        } catch (_) {
          // Si ya se detuvo, no importa.
        }
      }

      final List<Map<String, dynamic>> lista =
          vistos.values.map((Map<String, dynamic> d) {
        return <String, dynamic>{
          "id": d["id"],
          "nombre": d["nombre"],
          "rssi": d["rssi"],
          "servicios": d["servicios"],
          "fabricante": d["fabricante"],
          "datos": d["datos"],
          "emparejado": d["emparejado"],
        };
      }).toList();

      lista.sort((Map<String, dynamic> a, Map<String, dynamic> b) {
        final int na = (a["nombre"] as String).isNotEmpty ? 0 : 1;
        final int nb = (b["nombre"] as String).isNotEmpty ? 0 : 1;
        if (na != nb) {
          return na - nb;
        }
        return (b["rssi"] as int).compareTo(a["rssi"] as int);
      });

      final List<Map<String, dynamic>> conNombre = lista
          .where((Map<String, dynamic> d) =>
              (d["nombre"] as String).isNotEmpty)
          .toList();
      final List<Map<String, dynamic>> sinNombre = lista
          .where((Map<String, dynamic> d) =>
              (d["nombre"] as String).isEmpty)
          .take(12)
          .toList();

      return <String, dynamic>{
        "ok": true,
        "dispositivos": <Map<String, dynamic>>[
          ...conNombre,
          ...sinNombre,
        ],
        "total": lista.length,
        "error": "",
      };
    } catch (error) {
      return <String, dynamic>{
        "ok": false,
        "error": _short(error),
        "dispositivos": <Map<String, dynamic>>[],
      };
    } finally {
      // Si "detener" corto el escaneo (o ya empezo otro), no tocar su estado.
      if (_generacion == gen) {
        try {
          UniversalBle.onScanResult = null;
          await UniversalBle.stopScan();
        } catch (_) {
          // Nada que detener.
        }
      }
    }
  }

  Future<Map<String, dynamic>> _conectar(String id) async {
    final Map<String, dynamic> res = <String, dynamic>{
      "ok": false,
      "servicios": <Map<String, dynamic>>[],
      "lecturas": <String>[],
      "error": "",
    };
    if (id.isEmpty) {
      res["error"] = "sin identificador de dispositivo";
      return res;
    }
    bool conectado = false;
    try {
      await UniversalBle.connect(id, timeout: const Duration(seconds: 15));
      conectado = true;
      _conectado = id;
      final List<BleService> svcs = await UniversalBle.discoverServices(
        id,
        timeout: const Duration(seconds: 15),
      );
      final List<Map<String, dynamic>> servicios =
          <Map<String, dynamic>>[];
      for (final BleService s in svcs) {
        final List<Map<String, dynamic>> chars = <Map<String, dynamic>>[];
        for (final BleCharacteristic c in s.characteristics) {
          chars.add(<String, dynamic>{
            "uuid": c.uuid,
            "propiedades": c.properties
                .map((CharacteristicProperty p) => p.name)
                .toList(),
          });
        }
        servicios.add(<String, dynamic>{
          "uuid": s.uuid,
          "caracteristicas": chars,
        });
      }
      res["servicios"] = servicios;
      res["lecturas"] = await _leerDatos(id, svcs);
      res["ok"] = true;
    } catch (error) {
      res["error"] = _short(error);
    } finally {
      if (_conectado == id) {
        _conectado = "";
      }
      if (conectado) {
        try {
          await UniversalBle.disconnect(id,
              timeout: const Duration(seconds: 5));
        } catch (_) {
          // Ya se cayo la conexion.
        }
      }
    }
    return res;
  }

  Future<List<String>> _leerDatos(String id, List<BleService> svcs) async {
    final List<String> out = <String>[];
    const Map<String, String> nombres = <String, String>{
      "2a00": "Nombre",
      "2a24": "Modelo",
      "2a26": "Firmware",
      "2a28": "Software",
      "2a29": "Fabricante",
      "2a50": "PnP",
      "2a19": "Batería",
    };
    for (final BleService s in svcs) {
      for (final BleCharacteristic c in s.characteristics) {
        final String corto = _corto(c.uuid);
        final String? etiqueta = nombres[corto];
        if (etiqueta == null) {
          continue;
        }
        if (!c.properties.contains(CharacteristicProperty.read)) {
          continue;
        }
        try {
          final Uint8List v = await UniversalBle.read(
            id,
            s.uuid,
            c.uuid,
            timeout: const Duration(seconds: 4),
          );
          String valor;
          if (corto == "2a19") {
            valor = v.isEmpty ? "" : "${v[0]} %";
          } else if (corto == "2a50") {
            valor = _hex(v);
          } else {
            valor = _ascii(v).trim();
          }
          out.add("$etiqueta ($corto): ${valor.isEmpty ? '(vacío)' : valor}");
        } catch (error) {
          out.add("$etiqueta ($corto): no se pudo leer (${_short(error)})");
        }
      }
    }
    if (out.isEmpty) {
      out.add("Sin lecturas estándar (el reloj no expone 180A/180F/1800 legibles).");
    }
    return out;
  }

  Future<Map<String, dynamic>> _escuchar(String id, int segundos) async {
    final List<Map<String, dynamic>> paquetes = <Map<String, dynamic>>[];
    final List<String> suscritos = <String>[];
    final Map<String, dynamic> res = <String, dynamic>{
      "ok": false,
      "paquetes": paquetes,
      "suscritos": suscritos,
      "error": "",
    };
    if (id.isEmpty) {
      res["error"] = "sin identificador de dispositivo";
      return res;
    }
    final int gen = _generacion;
    bool conectado = false;
    try {
      await UniversalBle.connect(id, timeout: const Duration(seconds: 15));
      conectado = true;
      _conectado = id;
      if (_generacion != gen) {
        res["error"] = "detenido";
        return res;
      }
      final List<BleService> svcs = await UniversalBle.discoverServices(
        id,
        timeout: const Duration(seconds: 15),
      );
      UniversalBle.onValueChange = (BleCharacteristicValue v) {
        if (_generacion != gen) {
          return;
        }
        if (paquetes.length < 80) {
          paquetes.add(<String, dynamic>{
            "uuid": v.characteristicId,
            "hex": _hex(v.value),
            "ascii": _ascii(v.value),
          });
        }
      };
      for (final BleService s in svcs) {
        for (final BleCharacteristic c in s.characteristics) {
          try {
            if (c.properties.contains(CharacteristicProperty.notify)) {
              await UniversalBle.subscribeNotifications(
                id,
                s.uuid,
                c.uuid,
                timeout: const Duration(seconds: 4),
              );
              suscritos.add(_corto(c.uuid));
            } else if (c.properties
                .contains(CharacteristicProperty.indicate)) {
              await UniversalBle.subscribeIndications(
                id,
                s.uuid,
                c.uuid,
                timeout: const Duration(seconds: 4),
              );
              suscritos.add(_corto(c.uuid));
            }
          } catch (_) {
            // Caracteristica que no deja suscribirse: se ignora.
          }
        }
      }
      final bool completo = await _esperar(segundos, gen);
      for (final BleService s in svcs) {
        for (final BleCharacteristic c in s.characteristics) {
          if (suscritos.contains(_corto(c.uuid))) {
            try {
              await UniversalBle.unsubscribe(
                id,
                s.uuid,
                c.uuid,
                timeout: const Duration(seconds: 2),
              );
            } catch (_) {
              // Se corta igual al desconectar.
            }
          }
        }
      }
      if (completo && _generacion == gen) {
        res["ok"] = true;
      } else {
        res["error"] = "detenido";
      }
    } catch (error) {
      res["error"] = _short(error);
    } finally {
      if (_generacion == gen) {
        try {
          UniversalBle.onValueChange = null;
        } catch (_) {
          // Sin plataforma BLE.
        }
      }
      if (_conectado == id) {
        _conectado = "";
      }
      if (conectado) {
        try {
          await UniversalBle.disconnect(id,
              timeout: const Duration(seconds: 5));
        } catch (_) {
          // Ya se cayo la conexion.
        }
      }
    }
    return res;
  }

  Future<Map<String, dynamic>> _teclas(bool activar) async {
    try {
      final String? r =
          await _canalTeclas.invokeMethod<String>(activar ? "empezar" : "parar");
      _teclasActivas = activar;
      return <String, dynamic>{"ok": true, "estado": r ?? ""};
    } on MissingPluginException {
      return <String, dynamic>{
        "ok": false,
        "error": "Solo disponible en el teléfono (Android)",
      };
    } catch (error) {
      return <String, dynamic>{"ok": false, "error": _short(error)};
    }
  }

  // -- utilidades ---------------------------------------------------------- //
  static String _hex(List<int> data) {
    final StringBuffer sb = StringBuffer();
    for (final int b in data) {
      sb.write(b.toRadixString(16).toUpperCase().padLeft(2, "0"));
      sb.write(" ");
    }
    return sb.toString().trim();
  }

  static String _ascii(List<int> data) {
    final StringBuffer sb = StringBuffer();
    for (final int b in data) {
      if (b >= 32 && b <= 126) {
        sb.writeCharCode(b);
      } else {
        sb.write("·");
      }
    }
    return sb.toString();
  }

  static String _corto(String uuid) {
    final String u = uuid.toLowerCase();
    if (u.length == 36 &&
        u.startsWith("0000") &&
        u.endsWith("-0000-1000-8000-00805f9b34fb")) {
      return u.substring(4, 8);
    }
    return u;
  }

  static String _short(Object error) {
    String texto = error.toString();
    if (texto.length > 200) {
      texto = "${texto.substring(0, 200)}…";
    }
    return texto;
  }

  @override
  Widget build(BuildContext context) {
    // Control invisible: solo presta los metodos BLE al panel de Python.
    return const SizedBox.shrink();
  }
}
