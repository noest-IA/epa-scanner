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
  bool _volumenActivo = false;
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
    if (call.method == "tecla" || call.method == "volumen") {
      final Map<String, dynamic> datos = <String, dynamic>{};
      final dynamic args = call.arguments;
      if (args is Map) {
        args.forEach((dynamic k, dynamic v) {
          datos["$k"] = v;
        });
      }
      try {
        widget.control
            .triggerEventWithoutSubscribers(call.method, jsonEncode(datos));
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

  Future<Map<String, dynamic>> _detener({bool pararTeclas = true}) async {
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
    if (pararTeclas && _teclasActivas) {
      _teclasActivas = false;
      try {
        await _canalTeclas.invokeMethod<String>("parar");
      } catch (_) {
        // Sin plugin (escritorio): nada que parar.
      }
    }
    if (pararTeclas && _volumenActivo) {
      _volumenActivo = false;
      try {
        await _canalTeclas.invokeMethod<String>("parar_volumen");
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
      case "volumen":
        res = await _volumen(mapa["activar"] == true);
        break;
      case "voz":
        res = await _voz(_entero(mapa["segundos"], 5, 3, 10));
        break;
      case "perfiles":
        res = await _perfiles();
        break;
      case "dispositivos":
        res = await _dispositivos();
        break;
      case "protocolo":
        res = await _protocolo(
          "${mapa["id"] ?? ""}",
          "${mapa["accion"] ?? "diagnostico"}",
          "${mapa["hex"] ?? ""}",
        );
        break;
      case "notificar":
        try {
          await _canalTeclas.invokeMethod("notificar", mapa);
          res = <String, dynamic>{"ok": true};
        } catch (error) {
          res = <String, dynamic>{"ok": false, "error": "$error"};
        }
        break;
      case "mic":
        try {
          final Object? hay = await _canalTeclas.invokeMethod("mic", mapa);
          res = <String, dynamic>{"ok": true, "reloj": hay == true};
        } catch (error) {
          res = <String, dynamic>{"ok": false, "error": "$error"};
        }
        break;
      case "hablar":
        try {
          final Object? bien = await _canalTeclas.invokeMethod("hablar", mapa);
          res = <String, dynamic>{"ok": bien == true};
        } catch (error) {
          res = <String, dynamic>{"ok": false, "error": "$error"};
        }
        break;
      case "cancelar":
        res = await _detener(pararTeclas: false);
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

  // -- protocolo Duofit Pro (tramas DF/FD por 6E400001/2/3) --------------- //
  static const String _prefijoEscritura = "6e400002";
  static const String _prefijoNotificacion = "6e400003";

  Future<Map<String, dynamic>> _protocolo(
    String id,
    String accion,
    String hex,
  ) async {
    final String modo = accion.trim().toLowerCase();
    final List<String> lecturas = <String>[];
    final List<String> enviado = <String>[];
    final List<Map<String, dynamic>> eventos = <Map<String, dynamic>>[];
    final List<String> servicios = <String>[];
    final Map<String, dynamic> res = <String, dynamic>{
      "ok": false,
      "accion": modo,
      "servicios": servicios,
      "lecturas": lecturas,
      "enviado": enviado,
      "eventos": eventos,
      "error": "",
    };
    if (id.isEmpty) {
      res["error"] = "sin identificador de dispositivo";
      return res;
    }
    const Set<String> modos = <String>{
      "diagnostico",
      "funciones",
      "bind",
      "hora",
      "ajustes",
      "historial",
      "pasos",
      "tiempo_real",
      "buscar",
      "info",
      "raw",
      "mensaje",
    };
    if (!modos.contains(modo)) {
      res["error"] = "acción desconocida: $modo";
      return res;
    }
    if (modo == "mensaje" && hex.trim().isEmpty) {
      res["error"] = "mensaje vacío";
      return res;
    }
    List<int>? datosRaw;
    if (modo == "raw") {
      datosRaw = _hexABytes(hex);
      if (datosRaw == null || datosRaw.isEmpty) {
        res["error"] = "trama hexadecimal inválida o vacía";
        return res;
      }
    }
    final int gen = _generacion;
    bool conectado = false;
    String svcUart = "";
    String charWrite = "";
    String charNotify = "";
    int version = 1;
    List<int>? rx;
    int rxTotal = 0;

    void agregarEvento(Map<String, dynamic> ev) {
      if (eventos.length < 400) {
        eventos.add(ev);
      } else if (eventos.length == 400) {
        eventos.add(<String, dynamic>{
          "tipo": "aviso",
          "detalle": "… más eventos omitidos",
        });
      }
    }

    void procesarFd(List<int> buf) {
      int suma = 0;
      for (int i = 0; i < buf.length; i++) {
        if (i != 3) {
          suma = (suma + (buf[i] & 0xFF)) & 0xFF;
        }
      }
      final bool valida = (buf[3] & 0xFF) == suma;
      final int cmd = buf[4] & 0xFF;
      final int key = buf[5] & 0xFF;
      final int idx = ((buf[6] & 0xFF) << 8) | (buf[7] & 0xFF);
      final int estado = buf[8] & 0xFF;
      agregarEvento(<String, dynamic>{
        "tipo": "FD",
        "cmd": cmd,
        "key": key,
        "indice": idx,
        "estado": estado,
        "valida": valida,
        "hex": _hex(buf),
        "detalle": _describirFd(cmd, key, idx, estado, valida),
      });
    }

    void procesarDf(List<int> buf) {
      int suma = 0;
      for (int i = 0; i < buf.length; i++) {
        if (i != 3) {
          suma = (suma + (buf[i] & 0xFF)) & 0xFF;
        }
      }
      final bool valida = (buf[3] & 0xFF) == suma;
      final int cmd = buf[4] & 0xFF;
      final int key = buf[6] & 0xFF;
      final int plen = ((buf[7] & 0xFF) << 8) | (buf[8] & 0xFF);
      final List<int> payload =
          buf.length > 9 ? buf.sublist(9) : <int>[];
      agregarEvento(<String, dynamic>{
        "tipo": "DF",
        "cmd": cmd,
        "key": key,
        "largo": payload.length,
        "valida": valida,
        "hex": _hex(buf),
        "payload": _hex(payload),
        "ascii": _ascii(payload),
        "detalle": _describirDf(cmd, key, payload, plen, valida),
      });
      if (svcUart.isNotEmpty &&
          charWrite.isNotEmpty &&
          _generacion == gen) {
        final Uint8List ack = valida
            ? _tramaAck(cmd, key, 0, 1)
            : _tramaAck(cmd, key, 3, 0);
        unawaited(_ackSeguro(id, svcUart, charWrite, ack, gen));
      }
    }

    void procesarNotificacion(List<int> datos) {
      final List<int> crudo = <int>[];
      for (final int b in datos) {
        crudo.add(b & 0xFF);
      }
      if (crudo.isEmpty) {
        return;
      }
      agregarEvento(<String, dynamic>{
        "tipo": "rx",
        "hex": _hex(crudo),
        "ascii": _ascii(crudo),
      });
      final List<int>? actual = rx;
      if (actual == null) {
        final int cab = crudo[0];
        if (cab == 0xDF) {
          if (crudo.length < 3) {
            return;
          }
          final int len = (crudo[1] << 8) | crudo[2];
          final int total = len + 4;
          if (total < 9 || total > 20000) {
            agregarEvento(<String, dynamic>{
              "tipo": "error",
              "detalle": "cabecera DF con longitud inválida ($len)",
            });
            return;
          }
          if (crudo.length >= total) {
            if (crudo.length > total) {
              agregarEvento(<String, dynamic>{
                "tipo": "aviso",
                "detalle":
                    "sobran ${crudo.length - total} byte(s) tras una trama DF",
              });
            }
            procesarDf(crudo.sublist(0, total));
          } else {
            final List<int> buf = List<int>.filled(total, 0);
            for (int i = 0; i < crudo.length; i++) {
              buf[i] = crudo[i];
            }
            rx = buf;
            rxTotal = crudo.length;
          }
        } else if (cab == 0xFD) {
          if (crudo.length >= 9) {
            procesarFd(crudo.sublist(0, 9));
          } else {
            agregarEvento(<String, dynamic>{
              "tipo": "aviso",
              "detalle": "FD incompleto (${crudo.length} B)",
            });
          }
        } else {
          agregarEvento(<String, dynamic>{
            "tipo": "otro",
            "hex": _hex(crudo),
            "ascii": _ascii(crudo),
            "detalle": "datos que no son DF/FD",
          });
        }
      } else {
        for (final int b in crudo) {
          if (rxTotal < actual.length) {
            actual[rxTotal] = b;
            rxTotal++;
          }
        }
        if (rxTotal >= actual.length) {
          rx = null;
          rxTotal = 0;
          procesarDf(actual);
        }
      }
    }

    Future<bool> pausa(int ms) async {
      final int pasos = ms ~/ 100;
      for (int i = 0; i < pasos; i++) {
        await Future<void>.delayed(const Duration(milliseconds: 100));
        if (_generacion != gen) {
          return false;
        }
      }
      return true;
    }

    try {
      await UniversalBle.connect(id, timeout: const Duration(seconds: 15));
      conectado = true;
      _conectado = id;
      final List<BleService> svcs = await UniversalBle.discoverServices(
        id,
        timeout: const Duration(seconds: 15),
      );
      for (final BleService s in svcs) {
        final List<String> chars = <String>[];
        for (final BleCharacteristic c in s.characteristics) {
          final String corto = _corto(c.uuid);
          chars.add(corto);
          if (corto.startsWith(_prefijoEscritura) && charWrite.isEmpty) {
            charWrite = c.uuid;
            svcUart = s.uuid;
          } else if (corto.startsWith(_prefijoNotificacion) &&
              charNotify.isEmpty) {
            charNotify = c.uuid;
            if (svcUart.isEmpty) {
              svcUart = s.uuid;
            }
          }
        }
        final String extra = chars.isEmpty ? "" : " [${chars.join(", ")}]";
        servicios.add("${_corto(s.uuid)}$extra");
      }
      if (svcUart.isEmpty || charWrite.isEmpty || charNotify.isEmpty) {
        res["error"] =
            "no se encontró el canal Duofit 6E400001/2/3 en el reloj";
        return res;
      }
      try {
        await UniversalBle.requestMtu(
          id,
          28,
          timeout: const Duration(seconds: 3),
        );
      } catch (_) {
        // El MTU es opcional: con paquetes de 20 bytes alcanza.
      }
      if (_generacion != gen) {
        res["error"] = "detenido";
        return res;
      }
      UniversalBle.onValueChange = (BleCharacteristicValue v) {
        if (_generacion != gen) {
          return;
        }
        if (v.characteristicId.toLowerCase() != charNotify.toLowerCase()) {
          return;
        }
        procesarNotificacion(v.value);
      };
      await UniversalBle.subscribeNotifications(
        id,
        svcUart,
        charNotify,
        timeout: const Duration(seconds: 5),
      );
      final Map<String, dynamic> info = await _leerInfoProtocolo(id, svcs);
      for (final dynamic linea in (info["lineas"] as List<dynamic>)) {
        lecturas.add("$linea");
      }
      version = info["version"] as int;
      if (_generacion != gen) {
        res["error"] = "detenido";
        return res;
      }

      final List<Map<String, dynamic>> pasos = <Map<String, dynamic>>[];
      if (modo == "raw") {
        pasos.add(<String, dynamic>{
          "etiqueta": "trama manual",
          "bytes": datosRaw,
          "espera": 2500,
        });
      } else if (modo == "diagnostico") {
        pasos.addAll(<Map<String, dynamic>>[
          <String, dynamic>{
            "etiqueta": "pedir funciones (25/0)",
            "cmd": 25,
            "key": 0,
            "payload": <int>[],
            "espera": 1200,
          },
          <String, dynamic>{
            "etiqueta": "vincular (3/0)",
            "cmd": 3,
            "key": 0,
            "payload": _asciiBytes("EPA00001"),
            "espera": 1200,
          },
          <String, dynamic>{
            "etiqueta": "fecha y hora (2/1)",
            "cmd": 2,
            "key": 1,
            "payload": _payloadHora(DateTime.now()),
            "espera": 1200,
          },
          <String, dynamic>{
            "etiqueta": "pedir ajustes (9/0)",
            "cmd": 9,
            "key": 0,
            "payload": <int>[],
            "espera": 2500,
          },
        ]);
      } else if (modo == "funciones") {
        pasos.add(<String, dynamic>{
          "etiqueta": "pedir funciones (25/0)",
          "cmd": 25,
          "key": 0,
          "payload": <int>[],
          "espera": 1500,
        });
      } else if (modo == "bind") {
        pasos.add(<String, dynamic>{
          "etiqueta": "vincular (3/0)",
          "cmd": 3,
          "key": 0,
          "payload": _asciiBytes("EPA00001"),
          "espera": 1500,
        });
      } else if (modo == "hora") {
        pasos.add(<String, dynamic>{
          "etiqueta": "fecha y hora (2/1)",
          "cmd": 2,
          "key": 1,
          "payload": _payloadHora(DateTime.now()),
          "espera": 1500,
        });
      } else if (modo == "ajustes") {
        pasos.add(<String, dynamic>{
          "etiqueta": "pedir ajustes (9/0)",
          "cmd": 9,
          "key": 0,
          "payload": <int>[],
          "espera": 2500,
        });
      } else if (modo == "historial") {
        pasos.add(<String, dynamic>{
          "etiqueta": "sincronizar historial (5/1)",
          "cmd": 5,
          "key": 1,
          "payload": <int>[],
          "espera": 4000,
        });
      } else if (modo == "pasos") {
        pasos.add(<String, dynamic>{
          "etiqueta": "pasos de hoy (5/10)",
          "cmd": 5,
          "key": 10,
          "payload": <int>[],
          "espera": 2500,
        });
      } else if (modo == "tiempo_real") {
        final bool activar = hex.trim() != "0";
        pasos.add(<String, dynamic>{
          "etiqueta": activar
              ? "pasos en tiempo real: activar (5/6)"
              : "pasos en tiempo real: apagar (5/6)",
          "cmd": 5,
          "key": 6,
          "payload": <int>[activar ? 1 : 0],
          "espera": 2000,
        });
      } else if (modo == "buscar") {
        pasos.addAll(<Map<String, dynamic>>[
          <String, dynamic>{
            "etiqueta": "buscar pulsera: vibrar (2/11)",
            "cmd": 2,
            "key": 11,
            "payload": <int>[1],
            "espera": 1500,
          },
          <String, dynamic>{
            "etiqueta": "buscar pulsera: parar (2/11)",
            "cmd": 2,
            "key": 11,
            "payload": <int>[0],
            "espera": 800,
          },
        ]);
      } else if (modo == "mensaje") {
        // messagePush (comando 2, subcomando 18): la app Duofit muestra en
        // el reloj el texto como notificacion. Payload: [13, 0, 0] + UTF-8.
        final List<int> contenido = <int>[];
        for (final int r in hex.trim().runes) {
          final List<int> bytes = utf8.encode(String.fromCharCode(r));
          if (contenido.length + bytes.length > 196) {
            break;
          }
          contenido.addAll(bytes);
        }
        pasos.add(<String, dynamic>{
          "etiqueta": "mensaje al reloj (2/18)",
          "cmd": 2,
          "key": 18,
          "payload": <int>[13, 0, 0, ...contenido],
          "espera": 1800,
        });
      }

      bool ok = true;
      for (final Map<String, dynamic> paso in pasos) {
        if (_generacion != gen) {
          res["error"] = "detenido";
          return res;
        }
        final String etiqueta = paso["etiqueta"] as String;
        if (paso["bytes"] != null) {
          final List<int> bytes = paso["bytes"] as List<int>;
          enviado.add("$etiqueta → ${_hex(bytes)}");
          try {
            await _escribirTramas(id, svcUart, charWrite, bytes, gen);
          } catch (error) {
            res["error"] = "fallo al escribir $etiqueta: ${_short(error)}";
            ok = false;
            break;
          }
        } else {
          final int cmd = paso["cmd"] as int;
          final int key = paso["key"] as int;
          final List<int> payload = paso["payload"] as List<int>;
          final Uint8List trama = _tramaDf(cmd, key, payload, version);
          enviado.add("$etiqueta → ${_hex(trama)}");
          try {
            await _escribirTramas(id, svcUart, charWrite, trama, gen);
          } catch (error) {
            res["error"] = "fallo al escribir $etiqueta: ${_short(error)}";
            ok = false;
            break;
          }
        }
        final bool sigue = await pausa((paso["espera"] as int?) ?? 1500);
        if (!sigue) {
          res["error"] = "detenido";
          return res;
        }
      }
      if (!ok) {
        return res;
      }
      if (modo == "info") {
        final bool sigue = await pausa(1500);
        if (!sigue) {
          res["error"] = "detenido";
          return res;
        }
      }
      res["version"] = version;
      res["uart"] = <String, dynamic>{
        "servicio": svcUart,
        "escritura": charWrite,
        "notificacion": charNotify,
      };
      res["ok"] = true;
    } catch (error) {
      res["ok"] = false;
      res["error"] = _short(error);
    } finally {
      if (_generacion == gen) {
        try {
          UniversalBle.onValueChange = null;
        } catch (_) {
          // Sin plataforma BLE.
        }
        if (conectado && svcUart.isNotEmpty && charNotify.isNotEmpty) {
          try {
            await UniversalBle.unsubscribe(
              id,
              svcUart,
              charNotify,
              timeout: const Duration(seconds: 2),
            );
          } catch (_) {
            // Se corta igual al desconectar.
          }
        }
      }
      if (_conectado == id) {
        _conectado = "";
      }
      if (conectado) {
        try {
          await UniversalBle.disconnect(
            id,
            timeout: const Duration(seconds: 5),
          );
        } catch (_) {
          // Ya se cayo la conexion.
        }
      }
    }
    return res;
  }

  Future<void> _escribirTramas(
    String id,
    String svc,
    String chr,
    List<int> datos,
    int gen,
  ) async {
    int off = 0;
    while (off < datos.length) {
      if (_generacion != gen) {
        return;
      }
      final int fin =
          (off + 20 < datos.length) ? off + 20 : datos.length;
      final Uint8List trozo = Uint8List.fromList(datos.sublist(off, fin));
      await UniversalBle.write(
        id,
        svc,
        chr,
        trozo,
        withoutResponse: true,
        timeout: const Duration(seconds: 4),
      );
      off = fin;
      if (off < datos.length) {
        await Future<void>.delayed(const Duration(milliseconds: 25));
      }
    }
  }

  Future<void> _ackSeguro(
    String id,
    String svc,
    String chr,
    List<int> datos,
    int gen,
  ) async {
    try {
      await _escribirTramas(id, svc, chr, datos, gen);
    } catch (_) {
      // El ACK es cortesia del protocolo; si falla, el diagnostico sigue.
    }
  }

  Future<Map<String, dynamic>> _leerInfoProtocolo(
    String id,
    List<BleService> svcs,
  ) async {
    final List<String> lineas = <String>[];
    int version = 1;
    const Map<String, String> nombres = <String, String>{
      "2a27": "Versión protocolo",
      "2a26": "Firmware",
      "2a28": "Funciones (2a28)",
      "2a25": "Plataforma",
      "2a19": "Batería",
    };
    bool hayInfo = false;
    for (final BleService s in svcs) {
      for (final BleCharacteristic c in s.characteristics) {
        final String corto = _corto(c.uuid);
        final String? etiqueta = nombres[corto];
        if (etiqueta == null) {
          continue;
        }
        hayInfo = true;
        if (!c.properties.contains(CharacteristicProperty.read)) {
          lineas.add("$etiqueta ($corto): sin propiedad read");
          continue;
        }
        try {
          final Uint8List v = await UniversalBle.read(
            id,
            s.uuid,
            c.uuid,
            timeout: const Duration(seconds: 4),
          );
          if (corto == "2a19") {
            lineas.add("$etiqueta ($corto): ${v.isEmpty ? '?' : v[0]} %");
          } else if (corto == "2a28") {
            lineas.add(
              "$etiqueta ($corto): ${_hex(v)} · ${_describirFunciones(v)}",
            );
          } else {
            final String txt = _ascii(v).trim();
            lineas.add(
              "$etiqueta ($corto): ${txt.isEmpty ? '(vacío)' : txt}"
              " · ${_hex(v)}",
            );
            if (corto == "2a27") {
              version = _versionProtocolo(v, 1);
            }
          }
        } catch (error) {
          lineas.add("$etiqueta ($corto): no se pudo leer (${_short(error)})");
        }
      }
    }
    if (!hayInfo) {
      lineas.add(
        "El reloj no expone 2A27/2A26/2A28/2A25/2A19 legibles.",
      );
    }
    return <String, dynamic>{"lineas": lineas, "version": version};
  }

  static List<int> _asciiBytes(String texto) {
    final List<int> out = <int>[];
    for (final int r in texto.runes) {
      out.add(r & 0xFF);
    }
    return out;
  }

  static List<int> _payloadHora(DateTime ahora) {
    final int year = ahora.year - 2000;
    final int month = ahora.month;
    final int day = ahora.day;
    final int hour = ahora.hour;
    final int minute = ahora.minute;
    final int second = ahora.second;
    return <int>[
      ((year << 2) + (month >> 2)) & 0xFF,
      (((month & 3) << 6) + (day << 1) + (hour >> 4)) & 0xFF,
      (((hour & 15) << 4) + (minute >> 2)) & 0xFF,
      (((minute & 3) << 6) + second) & 0xFF,
    ];
  }

  static Uint8List _tramaDf(
    int cmd,
    int key,
    List<int> payload,
    int version,
  ) {
    final int plen = payload.length;
    final int largo = plen + 5;
    final List<int> raw = <int>[
      0xDF,
      (largo >> 8) & 0xFF,
      largo & 0xFF,
      cmd & 0xFF,
      version & 0xFF,
      key & 0xFF,
      (plen >> 8) & 0xFF,
      plen & 0xFF,
    ];
    for (final int b in payload) {
      raw.add(b & 0xFF);
    }
    int suma = 0;
    for (final int b in raw) {
      suma = (suma + b) & 0xFF;
    }
    final List<int> out = <int>[];
    out.addAll(raw.sublist(0, 3));
    out.add(suma);
    out.addAll(raw.sublist(3));
    return Uint8List.fromList(out);
  }

  static Uint8List _tramaAck(int cmd, int key, int idx, int status) {
    final List<int> b = <int>[
      0xFD,
      0x00,
      0x05,
      0x00,
      cmd & 0xFF,
      key & 0xFF,
      (idx >> 8) & 0xFF,
      idx & 0xFF,
      status & 0xFF,
    ];
    int suma = 0;
    for (int i = 0; i < b.length; i++) {
      if (i != 3) {
        suma = (suma + b[i]) & 0xFF;
      }
    }
    b[3] = suma;
    return Uint8List.fromList(b);
  }

  static List<int>? _hexABytes(String texto) {
    final StringBuffer sb = StringBuffer();
    for (final int r in texto.runes) {
      final bool sep = r == 0x20 ||
          r == 0x09 ||
          r == 0x0A ||
          r == 0x0D ||
          r == 0x2C ||
          r == 0x3A ||
          r == 0x2D;
      if (sep) {
        continue;
      }
      final bool hex = (r >= 0x30 && r <= 0x39) ||
          (r >= 0x41 && r <= 0x46) ||
          (r >= 0x61 && r <= 0x66);
      if (!hex) {
        return null;
      }
      sb.writeCharCode(r);
    }
    final String limpio = sb.toString();
    if (limpio.isEmpty || limpio.length.isOdd) {
      return null;
    }
    final List<int> out = <int>[];
    for (int i = 0; i < limpio.length; i += 2) {
      final int? b = int.tryParse(limpio.substring(i, i + 2), radix: 16);
      if (b == null) {
        return null;
      }
      out.add(b);
    }
    return out;
  }

  static int _versionProtocolo(List<int> v, int porDefecto) {
    final StringBuffer sb = StringBuffer();
    for (final int b in v) {
      if (b >= 0x30 && b <= 0x39) {
        sb.writeCharCode(b);
      } else if (sb.isNotEmpty) {
        break;
      } else if (b == 0x56 || b == 0x76 || b == 0x2E || b == 0x20) {
        // v, V, punto o espacio iniciales: se ignoran.
      } else {
        return porDefecto;
      }
    }
    final int? n = int.tryParse(sb.toString());
    if (n == null || n < 1 || n > 255) {
      return porDefecto;
    }
    return n;
  }

  static int _intBE(List<int> b, int inicio, int n) {
    int v = 0;
    for (int i = 0; i < n && inicio + i < b.length; i++) {
      v = (v << 8) | (b[inicio + i] & 0xFF);
    }
    return v;
  }

  static String _describirFunciones(List<int> p) {
    if (p.isEmpty || (p[0] & 0xFF) != 0xAA) {
      return "formato desconocido";
    }
    final List<String> partes = <String>[];
    if (p.length >= 2) {
      final int b1 = p[1] & 0xFF;
      if ((b1 & 0x80) != 0) {
        partes.add("BLE3");
      }
      if ((b1 & 0x40) != 0) {
        partes.add("contactos");
      }
      if ((b1 & 0x10) != 0) {
        partes.add("temperatura");
      }
      if ((b1 & 0x08) != 0) {
        partes.add("hora24");
      }
      if ((b1 & 0x04) != 0) {
        partes.add("unidad");
      }
      if ((b1 & 0x02) != 0) {
        partes.add("idioma");
      }
      if ((b1 & 0x01) != 0) {
        partes.add("oxígeno");
      }
    }
    if (p.length >= 3) {
      final int b2 = p[2] & 0xFF;
      if ((b2 & 0x80) != 0) {
        partes.add("esfera_set");
      }
      if ((b2 & 0x40) != 0) {
        partes.add("esfera_custom");
      }
      if ((b2 & 0x20) != 0) {
        partes.add("esfera_push");
      }
      partes.add("resolución=${b2 & 0x0F}");
    }
    if (p.length >= 4) {
      final int b3 = p[3] & 0xFF;
      partes.add("vibración=${(b3 & 0x40) != 0}");
      partes.add("forma=${b3 & 0x0F}");
    }
    return partes.isEmpty ? "sin bits conocidos" : partes.join(", ");
  }

  static String _nombreCmd(int cmd) {
    switch (cmd) {
      case 1:
        return "OTA";
      case 2:
        return "AJUSTE";
      case 3:
        return "VINCULAR";
      case 4:
        return "DESVINCULAR";
      case 5:
        return "DEPORTE";
      case 6:
        return "RESET";
      case 7:
        return "TEST";
      case 8:
        return "ALARMA";
      case 9:
        return "AJUSTES";
      case 10:
        return "LECTURA_FLASH";
      case 11:
        return "TEST_DISPOSITIVO";
      case 12:
        return "CONTROL";
      case 13:
        return "FABRICA";
      case 14:
        return "MONTAJE_BT";
      case 15:
        return "ESFERA";
      case 17:
        return "AGUA";
      case 18:
        return "AVISOS";
      case 19:
        return "OTA_NUEVO";
      case 20:
        return "SEDENTARISMO";
      case 25:
        return "FUNCIONES";
      case 26:
        return "FUNCION";
      default:
        return "CMD_$cmd";
    }
  }

  static String _nombreAjuste(int key) {
    switch (key) {
      case 1:
        return "hora";
      case 2:
        return "alarma";
      case 3:
        return "objetivo_pasos";
      case 4:
        return "perfil";
      case 5:
        return "sedentarismo";
      case 6:
        return "muñeca";
      case 7:
        return "notificaciones";
      case 8:
        return "ahorro";
      case 9:
        return "brillo";
      case 10:
        return "emparejamiento";
      case 11:
        return "buscar_pulsera";
      case 12:
        return "foto";
      case 13:
        return "corazón";
      case 14:
        return "tensión";
      case 15:
        return "sueño";
      case 17:
        return "llamadas";
      case 18:
        return "mensajes";
      case 19:
        return "clima";
      case 20:
        return "no_molestar";
      case 21:
        return "idioma";
      case 22:
        return "pulso_auto";
      case 24:
        return "temp_auto";
      case 25:
        return "temperatura";
      case 26:
        return "hora_24h";
      case 27:
        return "unidad";
      case 28:
        return "oxígeno";
      case 29:
        return "clima_día";
      case 30:
        return "unidad_temp";
      case 31:
        return "sos";
      case 33:
        return "agua";
      case 34:
        return "aviso_nuevo";
      case 35:
        return "clima_7";
      case 36:
        return "nombre";
      case 38:
        return "pago";
      case 39:
        return "social";
      case 58:
        return "luz_todo_día";
      case 59:
        return "dnd_todo_día";
      default:
        return "sub_$key";
    }
  }

  static String _nombreSport(int key) {
    switch (key) {
      case 1:
        return "sincronizar todo";
      case 2:
        return "pasos por hora";
      case 3:
        return "sueño";
      case 4:
        return "corazón";
      case 5:
        return "tensión";
      case 6:
        return "pasos tiempo real";
      case 7:
        return "inicio historial";
      case 8:
        return "fin historial";
      case 9:
        return "resultado sueño";
      case 10:
        return "pasos de hoy";
      case 12:
        return "pasos hoy (resumen)";
      case 13:
        return "temperatura";
      case 14:
        return "oxígeno";
      case 15:
        return "modo deporte";
      default:
        return "sub_$key";
    }
  }

  static String _describirFd(
    int cmd,
    int key,
    int idx,
    int estado,
    bool valida,
  ) {
    String detalle;
    if (cmd == 2) {
      detalle = "AJUSTE ${_nombreAjuste(key)}";
    } else if (cmd == 3) {
      detalle = "VINCULAR (bind)";
    } else if (cmd == 4) {
      detalle = "DESVINCULAR";
    } else if (cmd == 5) {
      detalle = "DEPORTE ${_nombreSport(key)}";
    } else if (cmd == 9) {
      detalle = "AJUSTES (respuesta)";
    } else if (cmd == 15) {
      detalle = "ESFERA sub_$key";
    } else if (cmd == 25) {
      detalle = "FUNCIONES (respuesta)";
    } else {
      detalle = "${_nombreCmd(cmd)} key=$key";
    }
    final String res = estado == 1 ? "OK" : "estado=$estado";
    final String pref = valida ? "" : "¡suma inválida! ";
    return "$pref$detalle · $res · idx=$idx";
  }

  static String _describirDf(
    int cmd,
    int key,
    List<int> payload,
    int plen,
    bool valida,
  ) {
    final StringBuffer sb = StringBuffer();
    if (!valida) {
      sb.write("¡suma inválida! ");
    }
    if (cmd == 5) {
      sb.write("DEPORTE ${_nombreSport(key)}");
      if (key == 12 && payload.length >= 12) {
        final int pasos = _intBE(payload, 0, 4);
        final int campo2 = _intBE(payload, 4, 4);
        final int campo3 = _intBE(payload, 8, 4);
        sb.write(" · pasos=$pasos · campo2=$campo2 · campo3=$campo3");
      }
    } else if (cmd == 9) {
      sb.write("AJUSTES (datos del reloj)");
    } else if (cmd == 25) {
      sb.write("FUNCIONES");
      if (payload.isNotEmpty) {
        sb.write(" · ${_describirFunciones(payload)}");
      }
    } else if (cmd == 8) {
      sb.write("ALARMA");
    } else if (cmd == 17) {
      sb.write("AGUA");
    } else if (cmd == 18) {
      sb.write("AVISOS");
    } else if (cmd == 20) {
      sb.write("SEDENTARISMO");
    } else if (cmd == 15) {
      sb.write("ESFERA/$key");
    } else if (cmd == 19) {
      sb.write("OTA/$key");
    } else {
      sb.write("${_nombreCmd(cmd)}/$key");
    }
    sb.write(" · ${payload.length} B");
    if (plen != payload.length) {
      sb.write(" (cabecera dice $plen)");
    }
    return sb.toString();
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

  Future<Map<String, dynamic>> _volumen(bool activar) async {
    try {
      final String? r = await _canalTeclas.invokeMethod<String>(
        activar ? "empezar_volumen" : "parar_volumen",
      );
      _volumenActivo = activar;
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

  Future<Map<String, dynamic>> _voz(int segundos) async {
    try {
      final dynamic r = await _canalTeclas.invokeMethod<dynamic>(
        "probar_voz",
        <String, dynamic>{"segundos": segundos},
      );
      if (r is Map) {
        return Map<String, dynamic>.from(r);
      }
      return <String, dynamic>{
        "ok": false,
        "error": "respuesta invalida del telefono",
      };
    } on MissingPluginException {
      return <String, dynamic>{
        "ok": false,
        "error": "Solo disponible en el telefono (Android)",
      };
    } catch (error) {
      return <String, dynamic>{"ok": false, "error": _short(error)};
    }
  }

  Future<Map<String, dynamic>> _perfiles() async {
    try {
      final dynamic r = await _canalTeclas.invokeMethod<dynamic>("perfiles");
      final List<Map<String, dynamic>> lista = <Map<String, dynamic>>[];
      if (r is List) {
        for (final dynamic e in r) {
          if (e is Map) {
            lista.add(Map<String, dynamic>.from(e));
          }
        }
      }
      return <String, dynamic>{
        "ok": true,
        "perfiles": lista,
        "error": "",
      };
    } on MissingPluginException {
      return <String, dynamic>{
        "ok": false,
        "perfiles": <Map<String, dynamic>>[],
        "error": "Solo disponible en el teléfono (Android)",
      };
    } catch (error) {
      return <String, dynamic>{
        "ok": false,
        "perfiles": <Map<String, dynamic>>[],
        "error": _short(error),
      };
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
