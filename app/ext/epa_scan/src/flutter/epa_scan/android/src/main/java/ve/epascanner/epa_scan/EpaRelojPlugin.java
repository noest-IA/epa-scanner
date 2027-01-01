package ve.epascanner.epa_scan;

// Canal nativo minimo para "oir" las teclas multimedia que lleguen al
// telefono (por ejemplo, los botones de musica del reloj cuando su app las
// reenvia con AudioManager.dispatchMediaKeyEvent). Se abre una MediaSession
// en pausa: si ninguna otra app esta reproduciendo, Android le entrega esas
// teclas aqui y se avisan a Dart -> Python.

import android.Manifest;
import android.app.Activity;
import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.bluetooth.BluetoothAdapter;
import android.bluetooth.BluetoothDevice;
import android.bluetooth.BluetoothManager;
import android.bluetooth.BluetoothProfile;
import android.content.Context;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.database.ContentObserver;
import android.media.AudioAttributes;
import android.media.AudioDeviceInfo;
import android.media.AudioFormat;
import android.media.AudioManager;
import android.media.AudioRecord;
import android.media.MediaRecorder;
import android.media.session.MediaSession;
import android.media.session.PlaybackState;
import android.net.Uri;
import android.os.Build;
import android.os.Handler;
import android.os.Looper;
import android.os.SystemClock;
import android.provider.Settings;
import android.speech.tts.TextToSpeech;
import android.speech.tts.UtteranceProgressListener;
import android.view.KeyEvent;

import androidx.annotation.NonNull;

import java.util.ArrayList;
import java.util.HashMap;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;

import io.flutter.embedding.engine.plugins.FlutterPlugin;
import io.flutter.embedding.engine.plugins.activity.ActivityAware;
import io.flutter.embedding.engine.plugins.activity.ActivityPluginBinding;
import io.flutter.plugin.common.MethodCall;
import io.flutter.plugin.common.MethodChannel;

public class EpaRelojPlugin implements FlutterPlugin, MethodChannel.MethodCallHandler, ActivityAware {
    private static final String CANAL = "ve.epascanner.epa_scan/teclas";

    private MethodChannel canal;
    private Context contexto;
    private Activity actividad;
    private MediaSession sesion;
    private ContentObserver observadorVolumen;
    private final Map<Integer, Integer> volumenAnterior = new LinkedHashMap<>();
    private int siguienteAviso = 1;
    private TextToSpeech voz;
    private boolean vozLista = false;
    private MethodChannel.Result esperaVoz;
    private String textoVoz;
    private final Handler principal = new Handler(Looper.getMainLooper());

    // Flujos de audio que se vigilan cuando se prueba la rueda del reloj.
    // La rueda suele cambiar el volumen multimedia (AVRCP/HID), pero se
    // anotan tambien timbre, notificaciones, alarma y llamada por si acaso.
    private static final int[] FLUJOS_VOLUMEN = new int[] {
            AudioManager.STREAM_MUSIC,
            AudioManager.STREAM_RING,
            AudioManager.STREAM_NOTIFICATION,
            AudioManager.STREAM_ALARM,
            AudioManager.STREAM_VOICE_CALL,
    };

    @Override
    public void onAttachedToActivity(@NonNull ActivityPluginBinding binding) {
        actividad = binding.getActivity();
    }

    @Override
    public void onReattachedToActivityForConfigChanges(@NonNull ActivityPluginBinding binding) {
        actividad = binding.getActivity();
    }

    @Override
    public void onDetachedFromActivityForConfigChanges() {
        actividad = null;
    }

    @Override
    public void onDetachedFromActivity() {
        actividad = null;
    }

    private static AudioDeviceInfo buscarScoComunicacion(AudioManager audio) {
        try {
            for (AudioDeviceInfo d : audio.getAvailableCommunicationDevices()) {
                if (d.getType() == AudioDeviceInfo.TYPE_BLUETOOTH_SCO) {
                    return d;
                }
            }
        } catch (Exception ignored) {
            // Algun fabricante no expone la lista.
        }
        return null;
    }

    private boolean hayMicrofonoSco(AudioManager audio) {
        try {
            for (AudioDeviceInfo d : audio.getDevices(AudioManager.GET_DEVICES_INPUTS)) {
                if (d.getType() == AudioDeviceInfo.TYPE_BLUETOOTH_SCO) {
                    return true;
                }
            }
        } catch (Exception ignored) {
            // Lista vacia.
        }
        return false;
    }

    private boolean hfpConectado() {
        try {
            BluetoothManager gestor = (BluetoothManager) contexto.getSystemService(
                    Context.BLUETOOTH_SERVICE);
            if (gestor != null) {
                List<BluetoothDevice> conectados = gestor.getConnectedDevices(
                        BluetoothProfile.HEADSET);
                return conectados != null && !conectados.isEmpty();
            }
        } catch (Exception ignored) {
            // Sin permiso o sin BluetoothManager.
        }
        return false;
    }

    // Dirige el microfono al manos libres Bluetooth (el reloj) o lo libera.
    @SuppressWarnings("deprecation")
    private boolean micReloj(boolean activar) {
        if (contexto == null) {
            return false;
        }
        // La pantalla se mantiene encendida mientras se usa el reloj.
        if (actividad != null) {
            if (activar) {
                actividad.getWindow().addFlags(
                        android.view.WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);
            } else {
                actividad.getWindow().clearFlags(
                        android.view.WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);
            }
        }
        AudioManager audio = (AudioManager) contexto.getSystemService(Context.AUDIO_SERVICE);
        if (audio == null) {
            return false;
        }
        if (!activar) {
            if (Build.VERSION.SDK_INT >= 31) {
                audio.clearCommunicationDevice();
            } else {
                audio.stopBluetoothSco();
                audio.setBluetoothScoOn(false);
            }
            audio.setMode(AudioManager.MODE_NORMAL);
            return true;
        }
        audio.setMode(AudioManager.MODE_IN_COMMUNICATION);
        if (Build.VERSION.SDK_INT >= 31) {
            AudioDeviceInfo sco = buscarScoComunicacion(audio);
            if (sco != null && audio.setCommunicationDevice(sco)) {
                return true;
            }
            // Si aun no aparece como dispositivo de comunicacion, abre SCO a
            // la manera clasica y espera un momento a que Android lo exponga.
            if (hfpConectado() || hayMicrofonoSco(audio)) {
                try {
                    audio.startBluetoothSco();
                    audio.setBluetoothScoOn(true);
                } catch (Exception ignored) {
                    // SCO no disponible.
                }
                long limite = SystemClock.elapsedRealtime() + 2500;
                while (SystemClock.elapsedRealtime() < limite) {
                    sco = buscarScoComunicacion(audio);
                    if (sco != null && audio.setCommunicationDevice(sco)) {
                        return true;
                    }
                    SystemClock.sleep(150);
                }
            }
        } else {
            // Android 11 y anteriores: se abre SCO si hay un manos libres (HFP)
            // conectado o ya aparece la entrada SCO, y se espera a la ruta.
            if (hfpConectado() || hayMicrofonoSco(audio)) {
                try {
                    audio.startBluetoothSco();
                    audio.setBluetoothScoOn(true);
                } catch (Exception ignored) {
                    // SCO no disponible.
                }
                long limite = SystemClock.elapsedRealtime() + 2500;
                while (SystemClock.elapsedRealtime() < limite) {
                    if (hayMicrofonoSco(audio)) {
                        return true;
                    }
                    SystemClock.sleep(150);
                }
            }
        }
        audio.setMode(AudioManager.MODE_NORMAL);
        return false;
    }

    // Lee la respuesta en voz alta y contesta cuando termina de hablar.
    private void hablar(String texto, MethodChannel.Result result) {
        terminarVoz(false);
        esperaVoz = result;
        textoVoz = texto;
        if (voz == null) {
            voz = new TextToSpeech(contexto, estado -> principal.post(() -> {
                if (estado != TextToSpeech.SUCCESS || voz == null) {
                    voz = null;
                    terminarVoz(false);
                    return;
                }
                if (voz.setLanguage(new Locale("es", "VE")) < 0) {
                    voz.setLanguage(new Locale("es", "ES"));
                }
                // Audio de llamada: sale por el manos libres (el reloj).
                voz.setAudioAttributes(new AudioAttributes.Builder()
                        .setUsage(AudioAttributes.USAGE_VOICE_COMMUNICATION)
                        .setContentType(AudioAttributes.CONTENT_TYPE_SPEECH)
                        .build());
                voz.setOnUtteranceProgressListener(new UtteranceProgressListener() {
                    @Override
                    public void onStart(String id) {
                    }

                    @Override
                    public void onDone(String id) {
                        principal.post(() -> terminarVoz(true));
                    }

                    @Override
                    public void onError(String id) {
                        principal.post(() -> terminarVoz(false));
                    }
                });
                vozLista = true;
                decir();
            }));
        } else if (vozLista) {
            decir();
        }
    }

    private void decir() {
        if (voz.speak(textoVoz, TextToSpeech.QUEUE_FLUSH, null, "epa") != TextToSpeech.SUCCESS) {
            terminarVoz(false);
        }
    }

    private void terminarVoz(boolean bien) {
        if (esperaVoz != null) {
            MethodChannel.Result r = esperaVoz;
            esperaVoz = null;
            r.success(bien);
        }
    }

    // Aviso del sistema con el producto leido; la app del reloj puede reenviarlo.
    private void notificar(String titulo, String texto, MethodChannel.Result result) {
        if (contexto == null) {
            result.error("aviso", "Sin contexto", null);
            return;
        }
        if (Build.VERSION.SDK_INT >= 33
                && contexto.checkSelfPermission("android.permission.POST_NOTIFICATIONS")
                        != PackageManager.PERMISSION_GRANTED) {
            if (actividad != null) {
                actividad.requestPermissions(
                        new String[] {"android.permission.POST_NOTIFICATIONS"}, 7101);
            }
            result.error("sin_permiso", "Falta el permiso de notificaciones", null);
            return;
        }
        NotificationManager gestor =
                (NotificationManager) contexto.getSystemService(Context.NOTIFICATION_SERVICE);
        if (gestor == null) {
            result.error("aviso", "Sin gestor de notificaciones", null);
            return;
        }
        Notification.Builder aviso;
        if (Build.VERSION.SDK_INT >= 26) {
            gestor.createNotificationChannel(new NotificationChannel(
                    "epa_resultados", "Resultados", NotificationManager.IMPORTANCE_HIGH));
            aviso = new Notification.Builder(contexto, "epa_resultados");
        } else {
            aviso = new Notification.Builder(contexto);
        }
        aviso.setSmallIcon(android.R.drawable.ic_dialog_info)
                .setContentTitle(titulo)
                .setContentText(texto)
                .setAutoCancel(true);
        gestor.notify(siguienteAviso++, aviso.build());
        result.success("ok");
    }

    @Override
    public void onAttachedToEngine(@NonNull FlutterPluginBinding binding) {
        contexto = binding.getApplicationContext();
        canal = new MethodChannel(binding.getBinaryMessenger(), CANAL);
        canal.setMethodCallHandler(this);
    }

    @Override
    public void onDetachedFromEngine(@NonNull FlutterPluginBinding binding) {
        cerrarSesion();
        pararVolumen();
        if (voz != null) {
            voz.shutdown();
            voz = null;
            vozLista = false;
        }
        if (canal != null) {
            canal.setMethodCallHandler(null);
            canal = null;
        }
        contexto = null;
        actividad = null;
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
        } else if ("perfiles".equals(call.method)) {
            listarPerfiles(result);
        } else if ("empezar_volumen".equals(call.method)) {
            try {
                result.success(empezarVolumen());
            } catch (Exception e) {
                result.error("volumen", e.toString(), null);
            }
        } else if ("parar_volumen".equals(call.method)) {
            pararVolumen();
            result.success("ok");
        } else if ("probar_voz".equals(call.method)) {
            probarVoz(call, result);
        } else if ("notificar".equals(call.method)) {
            try {
                notificar((String) call.argument("titulo"), (String) call.argument("texto"), result);
            } catch (Exception e) {
                result.error("aviso", e.toString(), null);
            }
        } else if ("mic".equals(call.method)) {
            try {
                result.success(micReloj(Boolean.TRUE.equals(call.argument("activar"))));
            } catch (Exception e) {
                result.error("mic", e.toString(), null);
            }
        } else if ("hablar".equals(call.method)) {
            try {
                hablar((String) call.argument("texto"), result);
            } catch (Exception e) {
                esperaVoz = null;
                result.error("voz", e.toString(), null);
            }
        } else {
            result.notImplemented();
        }
    }

    // ------------------------------------------------------------------ //
    // Prueba del microfono del reloj por Bluetooth clasico (HFP/SCO).
    // El reloj que reproduce musica o llamadas por si mismo suele exponer su
    // microfono como auricular manos libres (HFP); Android solo lo entrega a
    // traves de una ruta de comunicacion (SCO). Se abre esa ruta, se graba
    // unos segundos con AudioRecord y se mide el nivel para ver si llega voz.
    // ------------------------------------------------------------------ //
    private void probarVoz(final MethodCall call, final MethodChannel.Result result) {
        int segundos = 5;
        Object arg = call.argument("segundos");
        if (arg instanceof Number) {
            segundos = ((Number) arg).intValue();
        }
        final int duracion = Math.max(3, Math.min(10, segundos));
        new Thread(new Runnable() {
            @Override
            public void run() {
                Map<String, Object> salida;
                try {
                    salida = vozDelReloj(duracion);
                } catch (Throwable e) {
                    Map<String, Object> error = new HashMap<>();
                    error.put("ok", false);
                    error.put("error", "fallo interno: " + e);
                    salida = error;
                }
                final Map<String, Object> resultado = salida;
                new Handler(Looper.getMainLooper()).post(new Runnable() {
                    @Override
                    public void run() {
                        result.success(resultado);
                    }
                });
            }
        }, "epa-voz-reloj").start();
    }

    private static String nombreTipoAudio(int tipo) {
        switch (tipo) {
            case AudioDeviceInfo.TYPE_BUILTIN_EARPIECE:
                return "auricular del telefono";
            case AudioDeviceInfo.TYPE_BUILTIN_SPEAKER:
                return "altavoz del telefono";
            case AudioDeviceInfo.TYPE_WIRED_HEADSET:
                return "auriculares con cable";
            case AudioDeviceInfo.TYPE_WIRED_HEADPHONES:
                return "auriculares con cable";
            case AudioDeviceInfo.TYPE_BLUETOOTH_SCO:
                return "Bluetooth SCO (manos libres HFP)";
            case AudioDeviceInfo.TYPE_BLUETOOTH_A2DP:
                return "Bluetooth A2DP (solo salida)";
            case AudioDeviceInfo.TYPE_USB_DEVICE:
                return "USB";
            case AudioDeviceInfo.TYPE_USB_HEADSET:
                return "auriculares USB";
            case AudioDeviceInfo.TYPE_BUILTIN_MIC:
                return "microfono del telefono";
            case AudioDeviceInfo.TYPE_TELEPHONY:
                return "telefonia";
            case AudioDeviceInfo.TYPE_REMOTE_SUBMIX:
                return "mezcla remota";
            case AudioDeviceInfo.TYPE_BLE_HEADSET:
                return "Bluetooth LE (auriculares)";
            case AudioDeviceInfo.TYPE_BLE_SPEAKER:
                return "Bluetooth LE (altavoz)";
            default:
                return "tipo " + tipo;
        }
    }

    private static boolean esBluetoothAudio(int tipo) {
        return tipo == AudioDeviceInfo.TYPE_BLUETOOTH_SCO
                || tipo == AudioDeviceInfo.TYPE_BLUETOOTH_A2DP
                || tipo == AudioDeviceInfo.TYPE_BLE_HEADSET
                || tipo == AudioDeviceInfo.TYPE_BLE_SPEAKER;
    }

    private static boolean esMicrofonoBluetooth(int tipo) {
        return tipo == AudioDeviceInfo.TYPE_BLUETOOTH_SCO
                || tipo == AudioDeviceInfo.TYPE_BLE_HEADSET;
    }

    private static Map<String, Object> describirAudio(AudioDeviceInfo d) {
        Map<String, Object> m = new HashMap<>();
        int tipo = d.getType();
        m.put("id", d.getId());
        m.put("tipo", tipo);
        m.put("tipo_nombre", nombreTipoAudio(tipo));
        CharSequence producto = d.getProductName();
        m.put("nombre", producto == null ? "" : producto.toString());
        String direccion = "";
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.P) {
            try {
                direccion = d.getAddress();
            } catch (Exception ignored) {
                direccion = "";
            }
        }
        m.put("direccion", direccion == null ? "" : direccion);
        m.put("bluetooth", esBluetoothAudio(tipo));
        return m;
    }

    private static String resumenLista(List<Map<String, Object>> lista) {
        if (lista.isEmpty()) {
            return "ninguno";
        }
        StringBuilder sb = new StringBuilder();
        for (Map<String, Object> m : lista) {
            if (sb.length() > 0) {
                sb.append(", ");
            }
            sb.append(m.get("tipo_nombre"));
            Object nom = m.get("nombre");
            if (nom != null && !nom.toString().isEmpty()) {
                sb.append(" (").append(nom).append(")");
            }
        }
        return sb.toString();
    }

    private Map<String, Object> vozDelReloj(int segundos) {
        Map<String, Object> res = new HashMap<>();
        res.put("ok", false);
        res.put("error", "");
        res.put("segundos", segundos);
        if (contexto == null) {
            res.put("error", "sin contexto");
            return res;
        }
        if (Build.VERSION.SDK_INT >= 23
                && contexto.checkSelfPermission(Manifest.permission.RECORD_AUDIO)
                        != PackageManager.PERMISSION_GRANTED) {
            res.put("error", "Falta el permiso de microfono: toca el microfono de la app una vez y acepta el permiso");
            res.put("sin_permiso", true);
            return res;
        }
        AudioManager audio = (AudioManager) contexto.getSystemService(Context.AUDIO_SERVICE);
        if (audio == null) {
            res.put("error", "sin servicio de audio");
            return res;
        }

        // Perfiles clasicos de audio conectados (el microfono del reloj va por
        // HFP; A2DP solo lleva musica hacia el reloj, no voz hacia el telefono).
        List<Map<String, Object>> perfiles = new ArrayList<>();
        boolean hfpConectado = false;
        try {
            BluetoothManager gestor = (BluetoothManager) contexto.getSystemService(Context.BLUETOOTH_SERVICE);
            if (gestor != null) {
                int[] codigos = new int[] { BluetoothProfile.HEADSET, BluetoothProfile.A2DP };
                for (int codigo : codigos) {
                    String nombrePerfil = codigo == BluetoothProfile.HEADSET
                            ? "Auriculares (HFP, manos libres)"
                            : "Audio A2DP (solo salida)";
                    try {
                        List<BluetoothDevice> conectados = gestor.getConnectedDevices(codigo);
                        if (conectados == null) {
                            continue;
                        }
                        for (BluetoothDevice d : conectados) {
                            if (d == null) {
                                continue;
                            }
                            Map<String, Object> m = new HashMap<>();
                            m.put("codigo", codigo);
                            m.put("perfil", nombrePerfil);
                            String direccion = "";
                            String nombre = "";
                            try {
                                direccion = d.getAddress();
                            } catch (SecurityException ignored) {
                                // sin permiso
                            }
                            try {
                                nombre = d.getName();
                            } catch (SecurityException ignored) {
                                // sin permiso
                            }
                            m.put("direccion", direccion == null ? "" : direccion);
                            m.put("nombre", nombre == null ? "" : nombre);
                            perfiles.add(m);
                            if (codigo == BluetoothProfile.HEADSET) {
                                hfpConectado = true;
                            }
                        }
                    } catch (SecurityException ignored) {
                        // Sin BLUETOOTH_CONNECT: se vera en entradas/eleccion.
                    }
                }
            }
        } catch (Exception ignored) {
            // Algun fabricante no expone BluetoothManager.
        }
        res.put("perfiles", perfiles);

        // Entradas de audio que ve Android ahora mismo.
        List<Map<String, Object>> entradas = new ArrayList<>();
        boolean hayEntradaBt = false;
        try {
            for (AudioDeviceInfo d : audio.getDevices(AudioManager.GET_DEVICES_INPUTS)) {
                Map<String, Object> m = describirAudio(d);
                entradas.add(m);
                if (esMicrofonoBluetooth(d.getType())) {
                    hayEntradaBt = true;
                }
            }
        } catch (Exception ignored) {
            // Lista vacia.
        }
        res.put("entradas", entradas);

        // Dispositivo de comunicacion Bluetooth disponible (Android 12+).
        AudioDeviceInfo elegido = null;
        String metodo = "";
        boolean commPuesto = false;
        boolean scoIniciado = false;
        try {
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S) {
                try {
                    for (AudioDeviceInfo d : audio.getAvailableCommunicationDevices()) {
                        if (esMicrofonoBluetooth(d.getType())) {
                            elegido = d;
                            break;
                        }
                    }
                } catch (Exception ignored) {
                    // Sin lista de dispositivos de comunicacion.
                }
                if (elegido != null) {
                    commPuesto = audio.setCommunicationDevice(elegido);
                    metodo = "setCommunicationDevice";
                } else {
                    // Algunos fabricantes solo abren SCO con la API clasica.
                    try {
                        audio.startBluetoothSco();
                        audio.setBluetoothScoOn(true);
                        scoIniciado = true;
                    } catch (Exception ignored) {
                        // SCO no disponible.
                    }
                }
            } else if (hfpConectado || hayEntradaBt) {
                try {
                    audio.startBluetoothSco();
                    audio.setBluetoothScoOn(true);
                    scoIniciado = true;
                } catch (Exception ignored) {
                    // SCO no disponible.
                }
            }

            // Esperar a que aparezca la ruta Bluetooth (hasta 4 s).
            long limite = SystemClock.elapsedRealtime() + 4000;
            while (SystemClock.elapsedRealtime() < limite) {
                if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S && elegido == null) {
                    try {
                        for (AudioDeviceInfo d : audio.getAvailableCommunicationDevices()) {
                            if (esMicrofonoBluetooth(d.getType())) {
                                elegido = d;
                                commPuesto = audio.setCommunicationDevice(elegido);
                                metodo = "setCommunicationDevice";
                                break;
                            }
                        }
                    } catch (Exception ignored) {
                        // Reintentar.
                    }
                }
                if (elegido != null && commPuesto) {
                    break;
                }
                if (elegido == null && scoIniciado) {
                    try {
                        for (AudioDeviceInfo d : audio.getDevices(AudioManager.GET_DEVICES_INPUTS)) {
                            if (esMicrofonoBluetooth(d.getType())) {
                                elegido = d;
                                metodo = metodo.isEmpty() ? "startBluetoothSco" : metodo;
                                break;
                            }
                        }
                    } catch (Exception ignored) {
                        // Reintentar.
                    }
                }
                if (elegido != null) {
                    break;
                }
                SystemClock.sleep(150);
            }
        } catch (Exception ignored) {
            // Se informa mas abajo.
        }

        res.put("dispositivo_elegido", elegido == null ? null : describirAudio(elegido));
        res.put("metodo", metodo);

        if (elegido == null && !hfpConectado && !hayEntradaBt) {
            String aviso = "No se encontro el microfono Bluetooth del reloj: no hay ningun dispositivo manos libres (HFP) conectado al telefono.";
            if (!entradas.isEmpty()) {
                aviso += " Entradas de audio disponibles: " + resumenLista(entradas) + ".";
            }
            res.put("error", aviso);
            limpiarRutaVoz(audio, scoIniciado, commPuesto);
            return res;
        }

        // Grabar con la fuente de comunicacion (la que usa la ruta SCO/HFP).
        int minBuf = AudioRecord.getMinBufferSize(
                16000, AudioFormat.CHANNEL_IN_MONO, AudioFormat.ENCODING_PCM_16BIT);
        if (minBuf <= 0) {
            minBuf = 3200;
        }
        int bufBytes = Math.max(minBuf * 2, 6400);
        AudioRecord grabador = null;
        int fuenteUsada = 0;
        int[] fuentes = new int[] {
                MediaRecorder.AudioSource.VOICE_COMMUNICATION,
                MediaRecorder.AudioSource.MIC,
        };
        for (int fuente : fuentes) {
            try {
                AudioRecord prueba = new AudioRecord(
                        fuente, 16000,
                        AudioFormat.CHANNEL_IN_MONO,
                        AudioFormat.ENCODING_PCM_16BIT,
                        bufBytes);
                if (prueba.getState() == AudioRecord.STATE_INITIALIZED) {
                    grabador = prueba;
                    fuenteUsada = fuente;
                    break;
                }
                prueba.release();
            } catch (Exception ignored) {
                // Probar la siguiente fuente.
            }
        }
        if (grabador == null) {
            res.put("error", "No se pudo abrir el microfono del telefono (AudioRecord no inicializo).");
            limpiarRutaVoz(audio, scoIniciado, commPuesto);
            return res;
        }

        try {
            if (Build.VERSION.SDK_INT >= 23 && elegido != null) {
                try {
                    grabador.setPreferredDevice(elegido);
                } catch (Exception ignored) {
                    // La ruta de comunicacion ya lo selecciona.
                }
            }
            grabador.startRecording();
            SystemClock.sleep(150);
            AudioDeviceInfo ruteado = null;
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.N) {
                try {
                    ruteado = grabador.getRoutedDevice();
                } catch (Exception ignored) {
                    // Sin informacion de ruta.
                }
            }
            if (ruteado != null) {
                res.put("dispositivo_ruteado", describirAudio(ruteado));
            }
            boolean rutaBluetooth = ruteado != null
                    ? esMicrofonoBluetooth(ruteado.getType())
                    : (elegido != null && (commPuesto || scoIniciado));
            res.put("ruta_bluetooth", rutaBluetooth);
            int corto = Math.max(800, 1600); // ~0.1 s a 16 kHz
            short[] buffer = new short[corto];
            long fin = SystemClock.elapsedRealtime() + segundos * 1000L;
            long totalMuestras = 0;
            double sumaCuadrados = 0;
            double maxDb = -120.0;
            double mejorRms = 0.0;
            int picosVoz = 0;
            int bloques = 0;
            while (SystemClock.elapsedRealtime() < fin) {
                int leidos = grabador.read(buffer, 0, buffer.length);
                if (leidos <= 0) {
                    if (leidos == AudioRecord.ERROR_INVALID_OPERATION
                            || leidos == AudioRecord.ERROR_BAD_VALUE) {
                        break;
                    }
                    continue;
                }
                double suma = 0.0;
                for (int i = 0; i < leidos; i++) {
                    double v = buffer[i];
                    suma += v * v;
                }
                double rms = Math.sqrt(suma / leidos);
                double db = 20.0 * Math.log10(Math.max(rms, 1.0) / 32768.0);
                if (db > maxDb) {
                    maxDb = db;
                    mejorRms = rms;
                }
                if (db >= -45.0) {
                    picosVoz++;
                }
                sumaCuadrados += suma;
                totalMuestras += leidos;
                bloques++;
            }
            res.put("fuente", fuenteUsada == MediaRecorder.AudioSource.VOICE_COMMUNICATION
                    ? "VOICE_COMMUNICATION" : "MIC");
            res.put("muestras", totalMuestras);
            res.put("bloques", bloques);
            res.put("max_db", Math.round(maxDb * 10.0) / 10.0);
            res.put("prom_db", totalMuestras > 0
                    ? Math.round((20.0 * Math.log10(Math.max(Math.sqrt(sumaCuadrados / totalMuestras), 1.0) / 32768.0)) * 10.0) / 10.0
                    : -120.0);
            res.put("picos", picosVoz);
            boolean hayVoz = picosVoz >= 2 && mejorRms > 1.0;
            res.put("voz", hayVoz);
            res.put("ok", true);
            if (!rutaBluetooth) {
                res.put("aviso", "Android envio la grabacion al microfono del telefono, no al reloj (no se abrio la ruta Bluetooth SCO/HFP).");
            } else if (!commPuesto && !hfpConectado && !scoIniciado) {
                res.put("aviso", "No se pudo activar la ruta Bluetooth; el audio puede venir del microfono del telefono.");
            }
        } catch (SecurityException e) {
            res.put("error", "permiso de microfono denegado");
            res.put("sin_permiso", true);
        } catch (Exception e) {
            res.put("error", "fallo al grabar: " + e);
        } finally {
            try {
                grabador.stop();
            } catch (Exception ignored) {
                // no estaba grabando
            }
            try {
                grabador.release();
            } catch (Exception ignored) {
                // ya liberado
            }
            limpiarRutaVoz(audio, scoIniciado, commPuesto);
        }
        return res;
    }

    private static void limpiarRutaVoz(AudioManager audio, boolean scoIniciado, boolean commPuesto) {
        if (audio == null) {
            return;
        }
        try {
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S && commPuesto) {
                audio.clearCommunicationDevice();
            }
        } catch (Exception ignored) {
            // ya limpio
        }
        try {
            if (scoIniciado) {
                audio.stopBluetoothSco();
                audio.setBluetoothScoOn(false);
            }
        } catch (Exception ignored) {
            // ya detenido
        }
    }

    // Perfiles Bluetooth conectados ahora mismo (GATT, audio, HID, AVRCP...).
    // Sirve para ver por que via llega la rueda del reloj al telefono.
    private void listarPerfiles(MethodChannel.Result result) {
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
        if (gestor == null) {
            result.success(new ArrayList<Map<String, Object>>());
            return;
        }
        Object[][] perfiles = new Object[][] {
                {Integer.valueOf(1), "Auriculares (HFP)"},
                {Integer.valueOf(2), "Audio A2DP"},
                {Integer.valueOf(4), "HID (control remoto)"},
                {Integer.valueOf(5), "PAN"},
                {Integer.valueOf(6), "PBAP"},
                {Integer.valueOf(7), "GATT"},
                {Integer.valueOf(8), "GATT servidor"},
                {Integer.valueOf(9), "MAP"},
                {Integer.valueOf(10), "SAP"},
                {Integer.valueOf(11), "A2DP receptor"},
                {Integer.valueOf(12), "AVRCP control"},
                {Integer.valueOf(13), "AVRCP destino"},
                {Integer.valueOf(16), "Auriculares cliente"},
                {Integer.valueOf(19), "HID dispositivo"},
                {Integer.valueOf(22), "LE Audio"},
        };
        List<Map<String, Object>> salida = new ArrayList<>();
        for (Object[] par : perfiles) {
            int codigo = ((Integer) par[0]).intValue();
            String nombrePerfil = (String) par[1];
            try {
                List<BluetoothDevice> conectados = gestor.getConnectedDevices(codigo);
                if (conectados == null) {
                    continue;
                }
                for (BluetoothDevice d : conectados) {
                    if (d == null) {
                        continue;
                    }
                    Map<String, Object> datos = new HashMap<>();
                    datos.put("codigo", codigo);
                    datos.put("perfil", nombrePerfil);
                    String direccion;
                    String nombre;
                    try {
                        direccion = d.getAddress();
                    } catch (SecurityException e) {
                        direccion = "";
                    }
                    try {
                        nombre = d.getName();
                    } catch (SecurityException e) {
                        nombre = null;
                    }
                    datos.put("direccion", direccion == null ? "" : direccion);
                    datos.put("nombre", nombre == null ? "" : nombre);
                    salida.add(datos);
                }
            } catch (SecurityException e) {
                result.error("sin_permiso", "Falta el permiso de dispositivos cercanos", null);
                return;
            } catch (Exception ignored) {
                // Perfil no soportado por este telefono o no accesible.
            }
        }
        result.success(salida);
    }

    private static String nombreFlujo(int flujo) {
        switch (flujo) {
            case AudioManager.STREAM_MUSIC:
                return "MUSICA";
            case AudioManager.STREAM_RING:
                return "TIMBRE";
            case AudioManager.STREAM_NOTIFICATION:
                return "NOTIFICACIONES";
            case AudioManager.STREAM_ALARM:
                return "ALARMA";
            case AudioManager.STREAM_VOICE_CALL:
                return "LLAMADA";
            default:
                return "FLUJO_" + flujo;
        }
    }

    private String empezarVolumen() {
        pararVolumen();
        if (contexto == null) {
            throw new IllegalStateException("sin contexto");
        }
        AudioManager audio = (AudioManager) contexto.getSystemService(Context.AUDIO_SERVICE);
        if (audio == null) {
            throw new IllegalStateException("sin audio");
        }
        for (int flujo : FLUJOS_VOLUMEN) {
            volumenAnterior.put(flujo, audio.getStreamVolume(flujo));
        }
        Handler principal = new Handler(Looper.getMainLooper());
        observadorVolumen = new ContentObserver(principal) {
            @Override
            public void onChange(boolean selfChange) {
                revisarVolumen();
            }

            @Override
            public void onChange(boolean selfChange, Uri uri) {
                revisarVolumen();
            }
        };
        contexto.getContentResolver().registerContentObserver(
                Settings.System.CONTENT_URI, true, observadorVolumen);
        int actual = audio.getStreamVolume(AudioManager.STREAM_MUSIC);
        int maximo = audio.getStreamMaxVolume(AudioManager.STREAM_MUSIC);
        return actual + "/" + maximo;
    }

    private void revisarVolumen() {
        if (contexto == null || observadorVolumen == null) {
            return;
        }
        AudioManager audio = (AudioManager) contexto.getSystemService(Context.AUDIO_SERVICE);
        if (audio == null) {
            return;
        }
        for (int flujo : FLUJOS_VOLUMEN) {
            Integer ant = volumenAnterior.get(flujo);
            int nivel;
            int maximo;
            try {
                nivel = audio.getStreamVolume(flujo);
                maximo = audio.getStreamMaxVolume(flujo);
            } catch (Exception ignored) {
                continue;
            }
            if (ant == null || ant == nivel) {
                volumenAnterior.put(flujo, nivel);
                continue;
            }
            volumenAnterior.put(flujo, nivel);
            final Map<String, Object> datos = new HashMap<>();
            datos.put("flujo", flujo);
            datos.put("nombre", nombreFlujo(flujo));
            datos.put("anterior", ant);
            datos.put("nivel", nivel);
            datos.put("maximo", maximo);
            datos.put("sube", nivel > ant);
            if (canal != null) {
                final MethodChannel c = canal;
                new Handler(Looper.getMainLooper()).post(new Runnable() {
                    @Override
                    public void run() {
                        try {
                            c.invokeMethod("volumen", datos);
                        } catch (Exception ignored) {
                            // El motor Flutter ya se cerro.
                        }
                    }
                });
            }
        }
    }

    private void pararVolumen() {
        if (observadorVolumen != null && contexto != null) {
            try {
                contexto.getContentResolver().unregisterContentObserver(observadorVolumen);
            } catch (Exception ignored) {
                // ya estaba quitado
            }
        }
        observadorVolumen = null;
        volumenAnterior.clear();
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
