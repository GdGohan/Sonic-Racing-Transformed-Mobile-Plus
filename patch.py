#!/usr/bin/env python3
"""Adiciona o front end Android (GdGohan Edition) ao clone. Uso: python3 patch.py <pasta_do_repo>"""
import pathlib, sys

root = pathlib.Path(sys.argv[1]).resolve()

def edit(rel, old, new):
    p = root / rel
    s = p.read_text()
    if new in s:
        return
    if old not in s:
        sys.exit(f"patch.py: trecho não encontrado em {rel}: {old!r} (o upstream mudou)")
    p.write_text(s.replace(old, new, 1))

def write(rel, text):
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text)

MAIN = r'''// Front end Android (NativeActivity) - GdGohan Edition
#include <EGL/egl.h>
#include <EGL/eglext.h>
#include <aaudio/AAudio.h>
#include <android/log.h>
#include <android/sensor.h>
#include <android_native_app_glue.h>
#include <dlfcn.h>
#include <sys/stat.h>
#include <unistd.h>
#include <cstdio>
#include <cstring>
#include "android/android.h"
#include "audio_sink.h"
#include "game_app.h"
#include "gl_bridge.h"
#include "host_config.h"
#include "host_thread.h"
#include "zip_extract.h"

namespace A = guest::android;
namespace {
android_app* g_app;
bool g_booted = false;
int g_es = 2;

struct Sink : guest::AudioSink {
    AAudioStream* s = nullptr;
    guest::AudioSinkStats st;
    ~Sink() override { if (s) { AAudioStream_requestStop(s); AAudioStream_close(s); } }
    bool write(const void* pcm, uint32_t frames) override {
        st.frames_written += frames;
        return AAudioStream_write(s, pcm, (int32_t)frames, 1000000000LL) >= 0;
    }
    guest::AudioSinkStats stats() const override { return st; }
};
std::unique_ptr<guest::AudioSink> make_sink(int rate, int ch, int bits, std::string* err) {
    AAudioStreamBuilder* b = nullptr;
    auto k = std::make_unique<Sink>();
    if (bits != 16 || AAudio_createStreamBuilder(&b) != AAUDIO_OK) { *err = "AAudio indisponivel"; return nullptr; }
    AAudioStreamBuilder_setSampleRate(b, rate);
    AAudioStreamBuilder_setChannelCount(b, ch);
    AAudioStreamBuilder_setFormat(b, AAUDIO_FORMAT_PCM_I16);
    AAudioStreamBuilder_setPerformanceMode(b, AAUDIO_PERFORMANCE_MODE_LOW_LATENCY);
    aaudio_result_t r = AAudioStreamBuilder_openStream(b, &k->s);
    AAudioStreamBuilder_delete(b);
    if (r != AAUDIO_OK || AAudioStream_requestStart(k->s) != AAUDIO_OK) { *err = "AAudio falhou"; return nullptr; }
    return k;
}

// O jogo pede contexto ES 2; tenta ES 3 (efeitos do port) e cai para ES 2.
EGLContext create_context(EGLDisplay d, EGLConfig c, EGLContext share, const EGLint*) {
    const EGLint a[] = {EGL_CONTEXT_CLIENT_VERSION, g_es, EGL_NONE};
    return eglCreateContext(d, c, share, a);
}
void* get_proc(const char* name) {
    if (!std::strcmp(name, "eglCreateContext")) return (void*)&create_context;
    static void* libs[] = {dlopen("libEGL.so", RTLD_NOW), dlopen("libGLESv3.so", RTLD_NOW), dlopen("libGLESv2.so", RTLD_NOW)};
    for (void* l : libs)
        if (l) if (void* p = dlsym(l, name)) return p;
    return (void*)eglGetProcAddress(name);
}
int probe_es() {
    EGLDisplay d = eglGetDisplay(EGL_DEFAULT_DISPLAY);
    eglInitialize(d, nullptr, nullptr);
    const EGLint ca[] = {EGL_RENDERABLE_TYPE, EGL_OPENGL_ES3_BIT_KHR, EGL_NONE};
    EGLConfig c; EGLint n = 0;
    if (!eglChooseConfig(d, ca, &c, 1, &n) || n < 1) return 2;
    const EGLint xa[] = {EGL_CONTEXT_CLIENT_VERSION, 3, EGL_NONE};
    EGLContext x = eglCreateContext(d, c, EGL_NO_CONTEXT, xa);
    if (x == EGL_NO_CONTEXT) return 2;
    eglDestroyContext(d, x);
    return 3;
}

void on_cmd(android_app*, int32_t cmd) {
    if (!g_booted) return;
    if (cmd == APP_CMD_PAUSE) app::request_pause();
    if (cmd == APP_CMD_RESUME) app::request_resume();
}
int32_t on_input(android_app*, AInputEvent* e) {
    if (!g_booted) return 0;
    if (AInputEvent_getType(e) == AINPUT_EVENT_TYPE_KEY) {
        int k = AKeyEvent_getKeyCode(e);
        if (k == AKEYCODE_VOLUME_UP || k == AKEYCODE_VOLUME_DOWN) return 0;
        A::push_key(AKeyEvent_getAction(e), k);
        return 1;
    }
    if ((AInputEvent_getSource(e) & AINPUT_SOURCE_JOYSTICK) == AINPUT_SOURCE_JOYSTICK) {
        float ax[48];
        for (int i = 0; i < 48; ++i) ax[i] = AMotionEvent_getAxisValue(e, i, 0);
        A::push_joystick(ax);
        return 1;
    }
    int raw = AMotionEvent_getAction(e), act = raw & AMOTION_EVENT_ACTION_MASK;
    size_t idx = (raw & AMOTION_EVENT_ACTION_POINTER_INDEX_MASK) >> AMOTION_EVENT_ACTION_POINTER_INDEX_SHIFT;
    auto send = [&](int a, size_t i) {
        A::push_touch(a, AMotionEvent_getPointerId(e, i), AMotionEvent_getX(e, i), AMotionEvent_getY(e, i));
    };
    if (act == AMOTION_EVENT_ACTION_MOVE) for (size_t i = 0; i < AMotionEvent_getPointerCount(e); ++i) send(2, i);
    else if (act == AMOTION_EVENT_ACTION_DOWN || act == AMOTION_EVENT_ACTION_POINTER_DOWN) send(0, idx);
    else send(1, idx);
    return 1;
}
ASensorEventQueue* g_sensors;
void pump(int timeout) {
    int ev; android_poll_source* src;
    while (ALooper_pollOnce(timeout, nullptr, &ev, (void**)&src) >= 0) {
        if (src) src->process(g_app, src);
        if (ev == LOOPER_ID_USER) {
            ASensorEvent s;
            while (ASensorEventQueue_getEvents(g_sensors, &s, 1) > 0)
                A::set_accelerometer(s.acceleration.x, s.acceleration.y, s.acceleration.z);
        }
        if (g_app->destroyRequested) _exit(0);
        timeout = 0;
    }
}
}  // namespace

void android_main(android_app* state) {
    g_app = state;
    state->onAppCmd = on_cmd;
    state->onInputEvent = on_input;
    while (!state->window) pump(-1);
    std::string base = state->activity->externalDataPath;
    for (const char* d : {"/original", "/original/obb", "/original/lib", "/original/lib/armeabi-v7a", "/userdata"})
        mkdir((base + d).c_str(), 0770);
    chdir(base.c_str());
    freopen((base + "/log.txt").c_str(), "w", stderr);
    setvbuf(stderr, nullptr, _IOLBF, 0);

    ASensorManager* sm = ASensorManager_getInstanceForPackage("gg.gdgohan.saart");
    g_sensors = ASensorManager_createEventQueue(sm, state->looper, LOOPER_ID_USER, nullptr, nullptr);
    if (const ASensor* acc = ASensorManager_getDefaultSensor(sm, ASENSOR_TYPE_ACCELEROMETER)) {
        ASensorEventQueue_enableSensor(g_sensors, acc);
        ASensorEventQueue_setEventRate(g_sensors, acc, 16666);
    }

    // O boot roda numa thread com pilha grande (o codigo recompilado usa a pilha do host).
    // O looper continua nesta thread; o ciclo de vida e entregue pela thread do jogo.
    g_es = probe_es();
    auto& cfg = guest::host_config();
    cfg.original_dir = base + "/original";
    cfg.run_dir = base + "/userdata";
    cfg.addon_file = cfg.original_dir + "/SAARTplus.zip";  // opcional (SASRT+); sem o arquivo usa so o OBB
    cfg.gamepad = true;
    cfg.width = ANativeWindow_getWidth(state->window);
    cfg.height = ANativeWindow_getHeight(state->window);
    cfg.gl = guest::HostConfig::Gl::kHost;
    cfg.aa_mode = g_es == 3 ? 1.0f : 0.0f;
    if (g_es == 2) { cfg.fsr = false; cfg.sun_lit = false; cfg.pc_water = false; cfg.normal_maps = false;
                     cfg.ssao = cfg.shadows = cfg.bloom = cfg.motion_blur = 0; }
    fprintf(stderr, "OpenGL ES %d, %dx%d\n", g_es, cfg.width, cfg.height);

    static guest::GlPlatform gl;
    gl.get_proc = get_proc;
    gl.native_display = (void*)EGL_DEFAULT_DISPLAY;
    gl.native_window = state->window;
    guest::gl_set_platform(gl);
    guest::set_audio_sink_factory(make_sink);

    std::string lib = cfg.original_dir + "/lib/armeabi-v7a/libASN_App_Android_10_Unity.so", err;
    if (access(lib.c_str(), R_OK) != 0 &&
        !app::zip_extract(cfg.original_dir + "/game.apk", "lib/armeabi-v7a/libASN_App_Android_10_Unity.so", lib, &err)) {
        __android_log_print(ANDROID_LOG_ERROR, "saart", "coloque game.apk em %s (%s)", cfg.original_dir.c_str(), err.c_str());
        fprintf(stderr, "coloque game.apk em original/ e o .obb em original/obb/: %s\n", err.c_str());
        ANativeActivity_finish(state->activity);
        for (;;) pump(-1);
    }
    guest::HostThread game([lib] {
        app::BootOptions o; o.lib_path = lib;
        std::string e;
        if (!app::boot(o, &e)) { fprintf(stderr, "boot falhou: %s\n", e.c_str()); _exit(1); }
        g_booted = true;
        while (!A::finish_requested()) { app::process_lifecycle(); usleep(10000); }
        _exit(0);
    });
    for (;;) pump(-1);
}
'''

JAVA = r'''package gg.gdgohan.saart;

import android.app.Activity;
import android.content.Intent;
import android.database.Cursor;
import android.net.Uri;
import android.os.Bundle;
import android.provider.OpenableColumns;
import android.view.WindowManager;
import android.widget.Button;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.TextView;
import java.io.File;
import java.io.FileOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.security.MessageDigest;
import java.util.Locale;
import java.util.zip.ZipEntry;
import java.util.zip.ZipFile;

/** Tela inicial: importa APK, OBB e SASRT+.zip com o seletor do Android. */
public class LauncherActivity extends Activity {
    static final int APK = 1, OBB = 2, ADDON = 3;
    static final String LIB = "lib/armeabi-v7a/libASN_App_Android_10_Unity.so";
    static volatile boolean busy;
    TextView status;
    final Button[] picks = new Button[3];
    Button play;

    static String t(String pt, String en) {
        return Locale.getDefault().getLanguage().equals("pt") ? pt : en;
    }

    File original() { return new File(getExternalFilesDir(null), "original"); }
    File apk() { return new File(original(), "game.apk"); }
    File addon() { return new File(original(), "SAARTplus.zip"); }
    boolean hasObb() {
        String[] l = new File(original(), "obb").list();
        if (l != null) for (String n : l) if (n.toLowerCase(Locale.ROOT).endsWith(".obb")) return true;
        return false;
    }

    @Override protected void onCreate(Bundle b) {
        super.onCreate(b);
        LinearLayout box = new LinearLayout(this);
        box.setOrientation(LinearLayout.VERTICAL);
        box.setPadding(48, 48, 48, 48);
        status = new TextView(this);
        status.setTextSize(16);
        box.addView(status);
        String[] names = {t("Selecionar APK", "Pick APK"), t("Selecionar OBB", "Pick OBB"),
                          t("Selecionar SASRT+.zip (opcional)", "Pick SASRT+.zip (optional)")};
        for (int i = 0; i < 3; i++) {
            final int code = i + 1;
            picks[i] = new Button(this);
            picks[i].setText(names[i]);
            picks[i].setOnClickListener(v -> {
                Intent in = new Intent(Intent.ACTION_OPEN_DOCUMENT);
                in.addCategory(Intent.CATEGORY_OPENABLE);
                in.setType("*/*");
                startActivityForResult(in, code);
            });
            box.addView(picks[i]);
        }
        play = new Button(this);
        play.setText(t("JOGAR", "PLAY"));
        play.setOnClickListener(v -> startActivity(new Intent(this, android.app.NativeActivity.class)));
        box.addView(play);
        ScrollView sv = new ScrollView(this);
        sv.addView(box);
        setContentView(sv);
        refresh(null);
    }

    @Override protected void onResume() {
        super.onResume();
        refresh(null);
    }

    void refresh(String msg) {
        boolean a = apk().isFile(), o = hasObb(), z = addon().isFile();
        status.setText("APK: " + (a ? "OK" : "-") + "\\nOBB: " + (o ? "OK" : "-") + "\\nSASRT+: " + (z ? "OK" : "-")
                + (msg == null ? "" : "\\n\\n" + msg));
        for (Button p : picks) p.setEnabled(!busy);
        play.setEnabled(!busy && a && o);
    }

    @Override protected void onActivityResult(int code, int result, Intent data) {
        if (result != RESULT_OK || data == null || data.getData() == null || busy) return;
        Uri uri = data.getData();
        busy = true;
        getWindow().addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);
        refresh(t("Copiando... nao feche o app", "Copying... keep the app open"));
        new Thread(() -> {
            String msg;
            try {
                importFile(code, uri);
                msg = t("Importado.", "Imported.");
            } catch (Exception e) {
                msg = t("Erro: ", "Error: ") + e.getMessage();
            }
            final String m = msg;
            busy = false;
            runOnUiThread(() -> {
                getWindow().clearFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);
                refresh(m);
            });
        }).start();
    }

    void importFile(int code, Uri uri) throws Exception {
        String name = "file";
        long size = 0;
        try (Cursor c = getContentResolver().query(uri, null, null, null, null)) {
            if (c != null && c.moveToFirst()) {
                name = c.getString(c.getColumnIndexOrThrow(OpenableColumns.DISPLAY_NAME));
                int s = c.getColumnIndex(OpenableColumns.SIZE);
                if (s >= 0) size = c.getLong(s);
            }
        }
        String ext = code == APK ? ".apk" : code == OBB ? ".obb" : ".zip";
        if (!name.toLowerCase(Locale.ROOT).endsWith(ext))
            throw new IOException(t("escolha um arquivo ", "pick a file ending in ") + ext);
        File obbDir = new File(original(), "obb");
        if (!obbDir.isDirectory() && !obbDir.mkdirs()) throw new IOException("mkdir");
        if (size > original().getUsableSpace()) throw new IOException(t("sem espaco livre", "not enough free space"));

        File tmp = new File(original(), "import.part");
        try {
            try (InputStream in = getContentResolver().openInputStream(uri);
                 OutputStream out = new FileOutputStream(tmp)) {
                byte[] buf = new byte[1 << 20];
                long done = 0, shown = 0;
                for (int n; (n = in.read(buf)) > 0; ) {
                    out.write(buf, 0, n);
                    done += n;
                    if (done - shown >= 32 << 20) {
                        shown = done;
                        final long mb = done >> 20;
                        runOnUiThread(() -> refresh(t("Copiando... ", "Copying... ") + mb + " MB"));
                    }
                }
            }
            if (code == APK) checkApk(tmp);
            else new ZipFile(tmp).close();  // OBB e add-on sao zips

            File dest = apk();
            if (code == ADDON) dest = addon();
            if (code == OBB) {
                File[] old = obbDir.listFiles();
                if (old != null) for (File f : old) f.delete();
                dest = new File(obbDir, new File(name).getName());
            }
            if (!tmp.renameTo(dest)) throw new IOException("rename");
            if (code == APK) new File(original(), LIB).delete();  // o nativo extrai de novo
        } finally {
            tmp.delete();
        }
    }

    /** A biblioteca tem de ser a mesma usada na recompilacao. */
    void checkApk(File f) throws Exception {
        byte[] b = new byte[64];
        try (InputStream in = getAssets().open("lib.sha256")) {
            for (int off = 0, n; off < 64 && (n = in.read(b, off, 64 - off)) > 0; off += n) { }
        }
        String want = new String(b, "US-ASCII");
        MessageDigest md = MessageDigest.getInstance("SHA-256");
        try (ZipFile z = new ZipFile(f)) {
            ZipEntry e = z.getEntry(LIB);
            if (e == null) throw new IOException(t("APK sem a biblioteca armeabi-v7a do jogo", "APK has no armeabi-v7a game library"));
            try (InputStream in = z.getInputStream(e)) {
                byte[] buf = new byte[1 << 16];
                for (int n; (n = in.read(buf)) > 0; ) md.update(buf, 0, n);
            }
        }
        StringBuilder hex = new StringBuilder();
        for (byte x : md.digest()) hex.append(String.format("%02x", x & 255));
        if (!hex.toString().equals(want))
            throw new IOException(t("APK de outra versao; use o mesmo do GAME_APK_URL",
                                    "different version; use the same APK as GAME_APK_URL"));
    }
}
'''

MANIFEST = '''<?xml version="1.0" encoding="utf-8"?>
<manifest xmlns:android="http://schemas.android.com/apk/res/android" package="gg.gdgohan.saart"
    android:versionCode="1" android:versionName="0.1">
    <uses-sdk android:minSdkVersion="26" android:targetSdkVersion="34"/>
    <uses-feature android:glEsVersion="0x00020000" android:required="true"/>
    <application android:label="SASRT GdGohan Edition" android:hasCode="true" android:icon="@mipmap/ic_launcher" android:isGame="true"
        android:extractNativeLibs="true">
        <activity android:name=".LauncherActivity" android:exported="true"
            android:configChanges="orientation|screenSize|screenLayout|keyboard|keyboardHidden|navigation|uiMode"
            android:theme="@android:style/Theme.DeviceDefault.NoActionBar">
            <intent-filter>
                <action android:name="android.intent.action.MAIN"/>
                <category android:name="android.intent.category.LAUNCHER"/>
            </intent-filter>
        </activity>
        <activity android:name="android.app.NativeActivity" android:exported="false" android:process=":game"
            android:screenOrientation="sensorLandscape"
            android:configChanges="orientation|screenSize|screenLayout|keyboard|keyboardHidden|navigation|uiMode"
            android:theme="@android:style/Theme.NoTitleBar.Fullscreen">
            <meta-data android:name="android.app.lib_name" android:value="saart"/>
        </activity>
    </application>
</manifest>
'''

CMAKE = '''
# ---- Android (patch.py) ----
if(ANDROID)
  set(GLUE ${ANDROID_NDK}/sources/android/native_app_glue)
  add_library(saart SHARED platform/android/android_main.cpp platform/common/game_app.cpp
    platform/common/zip_extract.cpp ${GLUE}/android_native_app_glue.c)
  target_include_directories(saart PRIVATE platform/common ${GLUE})
  target_link_libraries(saart PRIVATE runtime android log EGL GLESv2 aaudio dl z)
  target_link_options(saart PRIVATE -u ANativeActivity_onCreate -Wl,-z,max-page-size=16384)
  set_target_properties(runtime platform_desktop lifted PROPERTIES POSITION_INDEPENDENT_CODE ON)
  target_compile_options(lifted PRIVATE -g0)
endif()
'''

write("platform/android/android_main.cpp", MAIN)
write("platform/android/AndroidManifest.xml", MANIFEST)
write("platform/android/java/gg/gdgohan/saart/LauncherActivity.java", JAVA)
edit("CMakeLists.txt", "elseif(NOT SAART_IOS)", "elseif(NOT SAART_IOS AND NOT ANDROID)")
if "# ---- Android (patch.py)" not in (root / "CMakeLists.txt").read_text():
    with open(root / "CMakeLists.txt", "a") as f:
        f.write(CMAKE)
print("patch.py: ok")
