package ve.epascanner.epa_scan;

// Canal nativo minimo para "oir" las teclas multimedia que lleguen al
// telefono (por ejemplo, los botones de musica del reloj cuando su app las
// reenvia con AudioManager.dispatchMediaKeyEvent). Se abre una MediaSession
// en pausa: si ninguna otra app esta reproduciendo, Android le entrega esas
// teclas aqui y se avisan a Dart -> Python.

import android.Manifest;
import android.bluetooth.BluetoothAdapter;
import android.bluetooth.BluetoothDevice;
import android.bluetooth.BluetoothManager;
import android.bluetooth.BluetoothProfile;
import android.content.Context;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.media.session.MediaSession;
import android.media.session.PlaybackState;
import android.os.Build;
import android.os.Handler;
import android.os.Looper;
import android.view.KeyEvent;

import androidx.annotation.NonNull;

import java.util.ArrayList;
import java.util.HashMap;
import java.util.List;
import java.util.Map;
import java.util.Set;

import io.flutter.embedding.engine.plugins.FlutterPlugin;
import io.flutter.plugin.common.MethodCall;
import io.flutter.plugin.common.MethodChannel;

public class EpaRelojPlugin implements FlutterPlugin, MethodChannel.MethodCallHandler {
    private static final String CANAL = "ve.epascanner.epa_scan/teclas";

    private MethodChannel canal;
    private Context contexto;
    private MediaSession sesion;

    @Override
    public void onAttachedToEngine(@NonNull FlutterPluginBinding binding) {
        contexto = binding.getApplicationContext();
        canal = new MethodChannel(binding.getBinaryMessenger(), CANAL);
        canal.setMethodCallHandler(this);
    }

    @Override
    public void onDetachedFromEngine(@NonNull FlutterPluginBinding binding) {
        cerrarSesion();
        if (canal != null) {
            canal.setMethodCallHandler(null);
            canal = null;
        }
        contexto = null;
    }

    @Override
    public void onMethodCall(@NonNull MethodCall call, @NonNull MethodChannel.Result result) {
        if ("empezar".equals(call.method)) {
            try {
                abrirSesion();
                result.success("ok");
            } catch (Exception e) {
                result.error("teclas", e.toString(), null);
            }
        } else if ("parar".equals(call.method)) {
            cerrarSesion();
            result.success("ok");
        } else if ("dispositivos".equals(call.method)) {
            listarDispositivos(result);
        } else {
            result.notImplemented();
        }
    }

    // Dispositivos que el telefono ya conoce: emparejados en Ajustes o con
    // una conexion GATT abierta (por ejemplo, el reloj mientras su app lo usa).
    // Asi se obtiene la direccion MAC aunque el reloj no se anuncie al escanear.
    private void listarDispositivos(MethodChannel.Result result) {
        if (contexto == null) {
            result.success(new ArrayList<Map<String, Object>>());
            return;
        }
        if (Build.VERSION.SDK_INT >= 31
                && contexto.checkSelfPermission(Manifest.permission.BLUETOOTH_CONNECT)
                        != PackageManager.PERMISSION_GRANTED) {
            result.error("sin_permiso", "Falta el permiso de dispositivos cercanos", null);
            return;
        }
        BluetoothManager gestor = (BluetoothManager) contexto.getSystemService(Context.BLUETOOTH_SERVICE);
        BluetoothAdapter adaptador = gestor == null ? null : gestor.getAdapter();
        if (adaptador == null || !adaptador.isEnabled()) {
            result.success(new ArrayList<Map<String, Object>>());
            return;
        }
        Map<String, Map<String, Object>> porDireccion = new HashMap<>();
        try {
            Set<BluetoothDevice> vinculados = adaptador.getBondedDevices();
            if (vinculados != null) {
                for (BluetoothDevice d : vinculados) {
                    agregarDispositivo(porDireccion, d, false);
                }
            }
        } catch (SecurityException ignored) {
            // Sin permiso para los emparejados: se intenta al menos con los conectados.
        }
        try {
            List<BluetoothDevice> conectados = gestor.getConnectedDevices(BluetoothProfile.GATT);
            if (conectados != null) {
                for (BluetoothDevice d : conectados) {
                    agregarDispositivo(porDireccion, d, true);
                }
            }
        } catch (Exception ignored) {
            // Algunos fabricantes no exponen las conexiones GATT de otras apps.
        }
        result.success(new ArrayList<>(porDireccion.values()));
    }

    private static void agregarDispositivo(
            Map<String, Map<String, Object>> porDireccion,
            BluetoothDevice d,
            boolean conectado) {
        if (d == null) {
            return;
        }
        String direccion;
        try {
            direccion = d.getAddress();
        } catch (SecurityException e) {
            return;
        }
        if (direccion == null || direccion.isEmpty()) {
            return;
        }
        Map<String, Object> datos = porDireccion.get(direccion);
        if (datos == null) {
            datos = new HashMap<>();
            datos.put("direccion", direccion);
            String nombre;
            try {
                nombre = d.getName();
            } catch (SecurityException e) {
                nombre = null;
            }
            datos.put("nombre", nombre == null ? "" : nombre);
            boolean emparejado;
            try {
                emparejado = d.getBondState() == BluetoothDevice.BOND_BONDED;
            } catch (SecurityException e) {
                emparejado = false;
            }
            datos.put("emparejado", emparejado);
            datos.put("conectado", conectado);
            porDireccion.put(direccion, datos);
        } else if (conectado) {
            datos.put("conectado", true);
        }
    }

    private void abrirSesion() {
        cerrarSesion();
        if (contexto == null) {
            throw new IllegalStateException("sin contexto");
        }
        final MediaSession nueva = new MediaSession(contexto, "EscanerEPA");
        nueva.setFlags(
                MediaSession.FLAG_HANDLES_MEDIA_BUTTONS
                        | MediaSession.FLAG_HANDLES_TRANSPORT_CONTROLS);
        nueva.setCallback(new MediaSession.Callback() {
            @Override
            public boolean onMediaButtonEvent(@NonNull Intent intent) {
                KeyEvent evento = intent.getParcelableExtra(Intent.EXTRA_KEY_EVENT);
                if (evento == null) {
                    return false;
                }
                // Solo la pulsacion inicial: evita duplicar cada tecla con su
                // soltado o con la repeticion de una pulsacion larga.
                if (evento.getAction() == KeyEvent.ACTION_DOWN
                        && evento.getRepeatCount() == 0) {
                    avisar(evento.getKeyCode());
                }
                return true;
            }
        }, new Handler(Looper.getMainLooper()));

        PlaybackState estado = new PlaybackState.Builder()
                .setActions(
                        PlaybackState.ACTION_PLAY
                                | PlaybackState.ACTION_PAUSE
                                | PlaybackState.ACTION_PLAY_PAUSE
                                | PlaybackState.ACTION_STOP
                                | PlaybackState.ACTION_SKIP_TO_NEXT
                                | PlaybackState.ACTION_SKIP_TO_PREVIOUS)
                .setState(
                        PlaybackState.STATE_PAUSED,
                        PlaybackState.PLAYBACK_POSITION_UNKNOWN,
                        0f)
                .build();
        nueva.setPlaybackState(estado);
        nueva.setActive(true);
        sesion = nueva;
    }

    private void cerrarSesion() {
        if (sesion != null) {
            try {
                sesion.setActive(false);
            } catch (Exception ignored) {
                // ya inactiva
            }
            try {
                sesion.release();
            } catch (Exception ignored) {
                // ya liberada
            }
            sesion = null;
        }
    }

    private void avisar(int codigo) {
        if (canal == null) {
            return;
        }
        Map<String, Object> datos = new HashMap<>();
        datos.put("codigo", codigo);
        datos.put("accion", "DOWN");
        datos.put("nombre", nombreTecla(codigo));
        canal.invokeMethod("tecla", datos);
    }

    private static String nombreTecla(int codigo) {
        switch (codigo) {
            case KeyEvent.KEYCODE_MEDIA_PLAY_PAUSE:
                return "PLAY_PAUSE";
            case KeyEvent.KEYCODE_MEDIA_PLAY:
                return "PLAY";
            case KeyEvent.KEYCODE_MEDIA_PAUSE:
                return "PAUSE";
            case KeyEvent.KEYCODE_MEDIA_NEXT:
                return "NEXT";
            case KeyEvent.KEYCODE_MEDIA_PREVIOUS:
                return "PREVIOUS";
            case KeyEvent.KEYCODE_MEDIA_STOP:
                return "STOP";
            case KeyEvent.KEYCODE_MEDIA_FAST_FORWARD:
                return "FAST_FORWARD";
            case KeyEvent.KEYCODE_MEDIA_REWIND:
                return "REWIND";
            case KeyEvent.KEYCODE_VOLUME_UP:
                return "VOLUME_UP";
            case KeyEvent.KEYCODE_VOLUME_DOWN:
                return "VOLUME_DOWN";
            case KeyEvent.KEYCODE_CAMERA:
                return "CAMERA";
            case KeyEvent.KEYCODE_HEADSETHOOK:
                return "HEADSET_HOOK";
            case KeyEvent.KEYCODE_ENTER:
                return "ENTER";
            case KeyEvent.KEYCODE_BACK:
                return "BACK";
            default:
                return "TECLA_" + codigo;
        }
    }
}
