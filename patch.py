#!/usr/bin/env python3
"""Adiciona o front end Android (GdGohan Edition) ao clone. Uso: python3 patch.py <pasta_do_repo>"""
import pathlib, sys

if len(sys.argv) < 2:
    sys.exit("Uso: python3 patch.py <pasta_do_repo> [android-arm64|android-armv7|android-x86_64|ios|windows|linux]")

root = pathlib.Path(sys.argv[1]).resolve()
if not root.is_dir():
    sys.exit(f"patch.py: repositorio nao encontrado: {root}")
if not root.is_dir():
    sys.exit(f"patch.py: repositorio nao encontrado: {root}")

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

# Windows: "long" tem 32 bits, entao fseek/ftell falham em arquivos acima de 2 GiB e o SAARTplus.zip (~2,6 GB)
# nao era lido. Chamada no fim, depois de todas as mudancas no obb_overlay.cpp (o win_lan.py copia o do Android).
def fix_large_zips():
    p = root / "runtime/obb_overlay.cpp"
    s = p.read_text(encoding="utf-8")
    if "zseek(" in s or "std::fseek(" not in s:  # ja corrigido, ou o armv7 usa o proprio seek64
        return
    lines = s.replace("(uint64_t)std::ftell(f)", "ztell(f)").split("\n")
    s = "\n".join(l.replace("std::fseek(", "zseek(").replace("(long)", "(uint64_t)") if "std::fseek(" in l else l for l in lines)
    helpers = """static int zseek(std::FILE* f, uint64_t off, int whence) {
#ifdef _WIN32
    return _fseeki64(f, (long long)off, whence);
#else
    return std::fseek(f, (long)off, whence);
#endif
}
static uint64_t ztell(std::FILE* f) {
#ifdef _WIN32
    return (uint64_t)_ftelli64(f);
#else
    return (uint64_t)std::ftell(f);
#endif
}

"""
    assert "namespace guest {\n" in s, "patch.py: obb_overlay.cpp mudou"
    p.write_text(s.replace("namespace guest {\n", helpers + "namespace guest {\n", 1), encoding="utf-8")

# plataforma: python3 patch.py <repo> [android-arm64|android-armv7|android-x86_64|ios|windows|linux]
PLATFORM = sys.argv[2] if len(sys.argv) > 2 else "android-arm64"
if PLATFORM not in ("android-arm64", "android-armv7", "android-x86_64", "ios", "windows", "linux"):
    sys.exit(f"patch.py: plataforma desconhecida: {PLATFORM}")

# ---- crash do multiplayer: "call at 0x004e0f94 returned to 0x0f4e0f98" ----
# Network_SetAvailableUpgrades (0x005626d0 = arquivo 0x5526d0 + 0x10000) marca um bit por upgrade num buffer de
# 40 bytes na pilha (320 bits, o tamanho enviado pela rede) sem conferir o limite. Com mais de 320 upgrades,
# os bits passam do buffer e sujam o endereco de retorno. Limita a contagem a 320 so durante essa funcao.
edit("tools/lift_overrides.txt", "# guest address   name                                    why\n",
     "# guest address   name                                    why\n"
     "0x005626d0        _Z28Network_SetAvailableUpgradesv          limita o bitmask a 320 upgrades (overrides.cpp)\n")
_p = root / "runtime/overrides.cpp"
if "upgrades_capped" not in _p.read_text():
    _p.write_text(_p.read_text() + r'''
extern "C" {
void fn_005626d0_orig(CPUState* c);
extern void (*override_fn_005626d0)(CPUState* c);
}
namespace {
void upgrades_capped(CPUState* c) {
    uint32_t p, mgr, n = 0;
    std::memcpy(&p, g_guest_mem + 0x947448u, 4);  // GOT -> ponteiro global do gerenciador de upgrades
    std::memcpy(&mgr, g_guest_mem + p, 4);
    if (mgr) std::memcpy(&n, g_guest_mem + mgr + 0xa8, 4);
    const uint32_t cap = 320;
    if (n > cap) {
        std::fprintf(stderr, "[upgrades] %u no total, enviando so os primeiros %u\n", n, cap);
        std::memcpy(g_guest_mem + mgr + 0xa8, &cap, 4);
    }
    fn_005626d0_orig(c);
    if (n > cap) std::memcpy(g_guest_mem + mgr + 0xa8, &n, 4);
}
const bool upgrades_capped_on = (override_fn_005626d0 = upgrades_capped, true);
}  // namespace
''')

# ---- Windows: abrir com dois cliques (sem argumentos) e jogar sem limite de tempo ----
if PLATFORM == "windows":
    _GM = "platform/desktop/game_main.cpp"
    edit("CMakeLists.txt", "platform/desktop/audio_wasapi.cpp\n      platform/common/game_app.cpp)",
         "platform/desktop/audio_wasapi.cpp\n      platform/common/game_app.cpp platform/common/zip_extract.cpp)")
    edit(_GM, '#include "lifted_rt.h"\n', r'''#include "lifted_rt.h"
#include "zip_extract.h"
#include <filesystem>
#define NOMINMAX
#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <commdlg.h>  // OPENFILENAMEA: fica de fora com WIN32_LEAN_AND_MEAN
''')
    edit(_GM, "int main(int argc, char** argv) {\n", r'''int main(int argc, char** argv) {
    // dois cliques: tudo fica na pasta do .exe
    static std::vector<std::string> play_args;
    static std::vector<char*> play_argv;
    if (argc < 2) {
        namespace fs = std::filesystem;
        char self[MAX_PATH] = {0};
        GetModuleFileNameA(nullptr, self, MAX_PATH);
        std::error_code ec;
        fs::current_path(fs::path(self).parent_path(), ec);
        fs::create_directories("original/obb", ec);
        fs::create_directories("original/lib/armeabi-v7a", ec);
        fs::create_directories("saves", ec);
        const char* lib = "original/lib/armeabi-v7a/libASN_App_Android_10_Unity.so";
        // caminho ABSOLUTO da lib: os dialogos abaixo mudam o diretorio atual do processo
        // (sem OFN_NOCHANGEDIR), e argv[1] relativo ia procurar a lib na pasta do zip
        // selecionado -> "[host] FAIL: cannot open original/lib/.../libASN_App_Android_10_Unity.so"
        static std::string lib_abs = (fs::path(self).parent_path() / lib).string();
        std::string why;
        if (!fs::exists(lib) && !app::zip_extract("original/game.apk", "lib/armeabi-v7a/libASN_App_Android_10_Unity.so", lib, &why)) {
            // sem nome fixo: pede o game.apk no explorador (filter .apk)
            OPENFILENAMEA ofn{sizeof(ofn)};
            char apkpath[MAX_PATH] = "original\\game.apk";
            ofn.hwndOwner = nullptr; ofn.lpstrFile = apkpath; ofn.nMaxFile = MAX_PATH;
            ofn.lpstrFilter = "APK do jogo (*.apk)\0*.apk\0Todos os arquivos (*.*)\0*.*\0";
            ofn.lpstrTitle = "Selecione o game.apk";
            ofn.Flags = OFN_FILEMUSTEXIST | OFN_PATHMUSTEXIST | OFN_NOCHANGEDIR;  // nao mudar o diretorio atual
            if (!GetOpenFileNameA(&ofn) || !app::zip_extract(apkpath, "lib/armeabi-v7a/libASN_App_Android_10_Unity.so", lib, &why)) {
                MessageBoxA(nullptr, "Selecione o game.apk do Sonic & All-Stars Racing Transformed.", "SASRT", MB_ICONERROR);
                return 1;
            }
            std::error_code ec2;
            fs::copy_file(apkpath, "original/game.apk", fs::copy_options::overwrite_existing, ec2);
        }
        if (!fs::exists(lib)) {
            MessageBoxA(nullptr, "Nao foi possivel extrair a lib do jogo do game.apk selecionado.", "SASRT", MB_ICONERROR);
            return 1;
        }
        std::freopen("log.txt", "w", stderr);
        std::setvbuf(stderr, nullptr, _IONBF, 0);
        std::string width = "1280", height = "720", language = "auto";
        bool fullscreen = false, plus = true;
        if (FILE* f = std::fopen("config.ini", "r")) {
            char line[128], k[32], v[32];
            while (std::fgets(line, sizeof line, f)) {
                if (std::sscanf(line, " %31[^= ] = %31s", k, v) != 2) continue;
                const std::string key = k, val = v;
                if (key == "width") width = val;
                else if (key == "height") height = val;
                else if (key == "fullscreen") fullscreen = val == "1";
                else if (key == "sasrtplus") plus = val == "1";
                else if (key == "language") language = val;
            }
            std::fclose(f);
        }
        if (fullscreen) _putenv_s("SASRT_FULLSCREEN", "1");
        if (fs::exists("showfps")) guest::host_config().show_fps = true;
        static const char* langs[][3] = {{"CH","zh","CN"},{"RU","ru","RU"},{"PT","pt","BR"},{"SP","es","ES"},{"EN","en","US"},
            {"JP","ja","JP"},{"FR","fr","FR"},{"GE","de","DE"},{"IT","it","IT"},{"KO","ko","KR"}};
        std::string code = language;
        if (code == "auto") {  // idioma do Windows
            char iso[9] = {0};
            GetLocaleInfoA(LOCALE_USER_DEFAULT, LOCALE_SISO639LANGNAME, iso, sizeof iso);
            for (auto& l : langs) if (std::string(iso) == l[1]) code = l[0];
        }
        for (auto& l : langs)
            if (code == l[0]) { _putenv_s("SAART_LANGUAGE", l[1]); _putenv_s("SAART_COUNTRY", l[2]); }
        _putenv_s("SAART_GAME_LANGUAGE", code.c_str());  // textos do SASRT+ (so em ingles) por cima da traducao do OBB
        if (plus && fs::exists("original/SAARTplus.zip")) guest::host_config().addon_file = "original/SAARTplus.zip";
        if (plus) {
            // addon sem nome fixo: usa o SAARTplus.zip se existir; senao pede no explorador.
            // Se nao selecionar nenhum, segue sem addon (o guard do setup_world_tour
            // roda o setup uma vez so e nao crasha nas planilhas mobile ausentes).
            if (fs::exists("original/SAARTplus.zip")) {
                guest::host_config().addon_file = "original/SAARTplus.zip";
            } else {
                OPENFILENAMEA ofn{sizeof(ofn)};
                char addonpath[MAX_PATH] = "original\\SAARTplus.zip";
                ofn.hwndOwner = nullptr; ofn.lpstrFile = addonpath; ofn.nMaxFile = MAX_PATH;
                ofn.lpstrFilter = "Addon SASRT+ (*.zip)\0*.zip\0Todos os arquivos (*.*)\0*.*\0";
                ofn.lpstrTitle = "Selecione o SAARTplus.zip (Cancelar = jogar sem o addon)";
                ofn.Flags = OFN_FILEMUSTEXIST | OFN_PATHMUSTEXIST | OFN_NOCHANGEDIR;  // nao mudar o diretorio atual
                if (GetOpenFileNameA(&ofn) && std::string(addonpath).find(".apk") == std::string::npos) {
                    guest::host_config().addon_file = addonpath;
                    std::error_code ec3;
                    fs::copy_file(addonpath, "original/SAARTplus.zip", fs::copy_options::overwrite_existing, ec3);
                }
            }
        }
        play_args = {argv[0], lib_abs, "--run-dir", "saves", "--size", width + "x" + height, "--stubs", "saves/stubs.txt",
                     "--frames", "18446744073709551615", "--timeout", "1000000000"};
        for (auto& a : play_args) play_argv.push_back(a.data());
        play_argv.push_back(nullptr);
        argc = (int)play_args.size();
        argv = play_argv.data();
    }
''')
    # tela cheia sem borda
    _DW = "platform/desktop/desktop_window_win32.cpp"
    edit(_DW, "    DWORD style = WS_OVERLAPPED | WS_CAPTION | WS_SYSMENU | WS_MINIMIZEBOX;\n    RECT r{0, 0, w, h};\n    AdjustWindowRect(&r, style, FALSE);\n",
         r'''    DWORD style = WS_OVERLAPPED | WS_CAPTION | WS_SYSMENU | WS_MINIMIZEBOX;
    const bool fullscreen = std::getenv("SASRT_FULLSCREEN") != nullptr;
    if (fullscreen) {
        SetProcessDPIAware();
        style = WS_POPUP;
        w = GetSystemMetrics(SM_CXSCREEN);
        h = GetSystemMetrics(SM_CYSCREEN);
    }
    RECT r{0, 0, w, h};
    AdjustWindowRect(&r, style, FALSE);
''')
    edit(_DW, "style, CW_USEDEFAULT, CW_USEDEFAULT,", "style, fullscreen ? 0 : CW_USEDEFAULT, fullscreen ? 0 : CW_USEDEFAULT,")

    # idioma: o NDK emulado respondia sempre en_US
    _N = "runtime/android/ndk.cpp"
    edit(_N, "    F(AConfiguration_getLanguage) { st8(c->r[1], 'e'); st8(c->r[1] + 1, 'n'); } END,\n",
         '''    F(AConfiguration_getLanguage) { const char* v = std::getenv("SAART_LANGUAGE"); if (!v || !v[0] || !v[1]) v = "en"; st8(c->r[1], v[0]); st8(c->r[1] + 1, v[1]); } END,\n''')
    edit(_N, "    F(AConfiguration_getCountry) { st8(c->r[1], 'U'); st8(c->r[1] + 1, 'S'); } END,\n",
         '''    F(AConfiguration_getCountry) { const char* v = std::getenv("SAART_COUNTRY"); if (!v || !v[0] || !v[1]) v = "US"; st8(c->r[1], v[0]); st8(c->r[1] + 1, v[1]); } END,\n''')
    _s = (root / _N).read_text()
    if "#include <cstdlib>" not in _s:
        (root / _N).write_text(_s.replace("#include <cstring>\n", "#include <cstring>\n#include <cstdlib>\n", 1))

    # launcher (PowerShell, ja vem no Windows)
    write("platform/desktop/launcher/Launch SASRTMP.bat",
          '@echo off\r\nstart "" powershell -NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File "%~dp0Launcher.ps1"\r\n')
    write("platform/desktop/launcher/Launcher.ps1", r'''Add-Type -AssemblyName System.Windows.Forms, System.Drawing
$dir = $PSScriptRoot
$ini = Join-Path $dir 'config.ini'
$cfg = @{ width = '1280'; height = '720'; fullscreen = '0'; language = 'auto'; sasrtplus = '1' }
if (Test-Path $ini) { Get-Content $ini | ForEach-Object { $k, $v = $_ -split '=', 2; if ($v) { $cfg[$k.Trim()] = $v.Trim() } } }

$form = New-Object Windows.Forms.Form -Property @{ Text = 'SASRT GdGohan Edition'; ClientSize = '320,210'; FormBorderStyle = 'FixedDialog'; MaximizeBox = $false; StartPosition = 'CenterScreen' }
function Label($text, $y) { $form.Controls.Add((New-Object Windows.Forms.Label -Property @{ Text = $text; Location = "15,$($y + 3)"; Width = 90 })) }
function Combo($y, $items, $value) {
    $c = New-Object Windows.Forms.ComboBox -Property @{ Location = "110,$y"; Width = 190; DropDownStyle = 'DropDownList' }
    [void]$c.Items.AddRange($items)
    $c.SelectedItem = $value
    if ($c.SelectedIndex -lt 0) { $c.SelectedIndex = 0 }
    $form.Controls.Add($c); $c
}
Label 'Idioma' 15
$lang = Combo 15 @('auto', 'PT', 'EN', 'SP', 'FR', 'GE', 'IT', 'JP', 'KO', 'CH', 'RU') $cfg.language
Label 'Resolucao' 50
$res = Combo 50 @('1280x720', '1600x900', '1920x1080', '2560x1440') "$($cfg.width)x$($cfg.height)"
$full = New-Object Windows.Forms.CheckBox -Property @{ Text = 'Tela cheia'; Location = '110,85'; Width = 190; Checked = ($cfg.fullscreen -eq '1') }
$plus = New-Object Windows.Forms.CheckBox -Property @{ Text = 'Usar SASRT+'; Location = '110,110'; Width = 190; Checked = ($cfg.sasrtplus -eq '1') }
function Check($text, $y, $file) {
    $c = New-Object Windows.Forms.CheckBox -Property @{ Text = $text; Location = "110,$y"; Width = 200; Checked = (Test-Path (Join-Path $dir $file)); Tag = $file }
    $form.Controls.Add($c); $c
}
$opts = @((Check 'Mostrar FPS' 430 'showfps'), (Check 'Liberar tudo' 455 'saves\cheat_unlock'), (Check '99999 estrelas/moedas' 480 'saves\cheat_99999'))
$binds = @(@('cima','Cima',38), @('baixo','Baixo',40), @('esquerda','Esquerda',37), @('direita','Direita',39), @('acelerar','Acelerar',87), @('frear','Frear',83),
    @('a','Botao A',90), @('b','Botao B',88), @('x','Botao X',67), @('y','Botao Y',86), @('l1','L1',81), @('r1','R1',69), @('start','Start',13), @('select','Select',9), @('voltar','Voltar',27))
function Show-Keys {
    $file = Join-Path $dir 'keys.ini'
    $saved = @{}
    if (Test-Path $file) { Get-Content $file | ForEach-Object { $k, $v = $_ -split '=', 2; if ($v) { $saved[$k] = [int]$v } } }
    $f = New-Object Windows.Forms.Form -Property @{ Text = 'Teclado (clique no campo e aperte a tecla)'; ClientSize = '320,480'; StartPosition = 'CenterParent'; AutoScroll = $true }
    $boxes = @(); $y = 10
    foreach ($b in $binds) {
        $f.Controls.Add((New-Object Windows.Forms.Label -Property @{ Text = $b[1]; Location = "15,$($y + 3)"; Width = 100 }))
        $vk = if ($saved.ContainsKey($b[0])) { $saved[$b[0]] } else { $b[2] }
        $t = New-Object Windows.Forms.TextBox -Property @{ Location = "120,$y"; Width = 170; ReadOnly = $true; Tag = $vk; Text = ([Windows.Forms.Keys]$vk).ToString() }
        $t.Add_PreviewKeyDown({ $_.IsInputKey = $true })
        $t.Add_KeyDown({ $this.Tag = $_.KeyValue; $this.Text = $_.KeyCode.ToString(); $_.SuppressKeyPress = $true })
        $f.Controls.Add($t); $boxes += $t; $y += 28
    }
    $ok = New-Object Windows.Forms.Button -Property @{ Text = 'Salvar'; Location = "15,$($y + 10)"; Width = 130 }
    $ok.Add_Click({ Set-Content $file @(for ($i = 0; $i -lt $binds.Count; $i++) { "$($binds[$i][0])=$($boxes[$i].Tag)" }); $f.Close() })
    $def = New-Object Windows.Forms.Button -Property @{ Text = 'Padrao'; Location = "160,$($y + 10)"; Width = 130 }
    $def.Add_Click({ Remove-Item $file -ErrorAction SilentlyContinue; $f.Close() })
    $f.Controls.Add($ok); $f.Controls.Add($def)
    [void]$f.ShowDialog()
}
$kb = New-Object Windows.Forms.Button -Property @{ Text = 'Teclado...'; Location = '110,510'; Size = '190,30' }
$kb.Add_Click({ Show-Keys })
$form.Controls.Add($kb)
$play = New-Object Windows.Forms.Button -Property @{ Text = 'Jogar'; Location = '110,150'; Size = '190,40' }
$play.Add_Click({
    [void](New-Item -ItemType Directory -Force -Path (Join-Path $dir 'saves'))
    foreach ($o in $opts) {
        $p = Join-Path $dir $o.Tag
        if ($o.Checked) { [void](New-Item -ItemType File -Force -Path $p) } else { Remove-Item $p -ErrorAction SilentlyContinue }
    }
})
$play.Add_Click({
    $w, $h = $res.SelectedItem -split 'x'
    Set-Content $ini @("width=$w", "height=$h", "fullscreen=$([int]$full.Checked)", "language=$($lang.SelectedItem)", "sasrtplus=$([int]$plus.Checked)")
    Start-Process (Join-Path $dir 'saart_run.exe') -WorkingDirectory $dir
    $form.Close()
})
$form.Controls.AddRange(@($full, $plus, $play))
$form.AcceptButton = $play
$form.ClientSize = '320,555'
$form.AutoScroll = $true
[void]$form.ShowDialog()
''')
    # teclado como gamepad, configuravel pelo launcher (keys.ini: acao=codigo da tecla)
    edit(_DW, "int keycode_for_vk(WPARAM vk) {\n    switch (vk) {", r"""struct Bind { const char* name; int key; WPARAM vk; };
Bind g_binds[] = {
    {"cima", kDpadUp, VK_UP}, {"baixo", kDpadDown, VK_DOWN}, {"esquerda", kDpadLeft, VK_LEFT}, {"direita", kDpadRight, VK_RIGHT},
    {"a", kButtonA, 'Z'}, {"b", kButtonB, 'X'}, {"x", kButtonX, 'C'}, {"y", kButtonY, 'V'}, {"l1", kButtonL1, 'Q'}, {"r1", kButtonR1, 'E'},
    {"start", kButtonStart, VK_RETURN}, {"select", kButtonSelect, VK_TAB}, {"voltar", kKeyBack, VK_ESCAPE},
    {"acelerar", 0, 'W'}, {"frear", 0, 'S'},
};
void load_binds() {
    static bool done = false;
    if (done) return;
    done = true;
    FILE* f = std::fopen("keys.ini", "r");
    if (!f) return;
    char line[64], name[32];
    unsigned vk = 0;
    while (std::fgets(line, sizeof line, f))
        if (std::sscanf(line, "%31[^=]=%u", name, &vk) == 2)
            for (Bind& b : g_binds)
                if (std::string(name) == b.name) b.vk = vk;
    std::fclose(f);
}
WPARAM vk_of(const char* name) {
    load_binds();
    for (const Bind& b : g_binds)
        if (std::string(name) == b.name) return b.vk;
    return 0;
}
bool is_bound(WPARAM vk) {
    load_binds();
    for (const Bind& b : g_binds)
        if (b.vk == vk) return true;
    return false;
}

int keycode_for_vk(WPARAM vk) {
    if (is_bound(vk)) {
        for (const Bind& b : g_binds)
            if (b.vk == vk) return b.key;
    }
    switch (vk) {  // atalhos extras""")
    _p = root / _DW
    _s = _p.read_text()
    _a, _b = _s.index("    switch (vk) {  // atalhos extras"), _s.index("// Combined gamepad state")
    _s = _s[:_a] + "    switch (vk) {  // atalhos extras\n    case VK_SPACE: return kButtonA;\n    case VK_BACK: return kKeyBack;\n    }\n    return 0;\n}\n\n" + _s[_b:]
    _p.write_text(_s)
    edit(_DW, """    g_kbd.axes[kAxisX] = (held(VK_RIGHT, 'D') ? 1.0f : 0.0f) - (held(VK_LEFT, 'A') ? 1.0f : 0.0f);
    g_kbd.axes[kAxisY] = (held(VK_DOWN, 0) ? 1.0f : 0.0f) - (held(VK_UP, 0) ? 1.0f : 0.0f);
    g_kbd.axes[kAxisRTrigger] = held('W', 0) ? 1.0f : 0.0f;
    g_kbd.axes[kAxisLTrigger] = held('S', 0) ? 1.0f : 0.0f;
""", """    const WPARAM alt_r = is_bound('D') ? 0 : 'D', alt_l = is_bound('A') ? 0 : 'A';
    g_kbd.axes[kAxisX] = (held(vk_of("direita"), alt_r) ? 1.0f : 0.0f) - (held(vk_of("esquerda"), alt_l) ? 1.0f : 0.0f);
    g_kbd.axes[kAxisY] = (held(vk_of("baixo"), 0) ? 1.0f : 0.0f) - (held(vk_of("cima"), 0) ? 1.0f : 0.0f);
    g_kbd.axes[kAxisRTrigger] = held(vk_of("acelerar"), 0) ? 1.0f : 0.0f;
    g_kbd.axes[kAxisLTrigger] = held(vk_of("frear"), 0) ? 1.0f : 0.0f;
""")
    edit(_DW, "        bool axis_key = w == 'A' || w == 'D' || w == 'W' || w == 'S';\n",
         "        bool axis_key = w == 'A' || w == 'D' || is_bound(w);\n")
    # ---- gamepad sempre ligado no Windows: o teclado e o controle XInput (Xbox 360 etc.) valem como um so ----
    # O front end lia os dois mas nunca avisava o jogo (gl_set_gamepad_connected): ele ficava no modo toque e nao
    # lia o gamepad na corrida. Agora faz como o iOS: avisa, cursor nos menus e gatilhos tambem como L2/R2.
    edit(_DW, '#include "android/android.h"\n', '#include "android/android.h"\n#include "host_config.h"\n#include "pad_cursor.h"\n')
    edit(_DW, "    kButtonX = 99, kButtonY = 100, kButtonL1 = 102, kButtonR1 = 103, kButtonStart = 108, kButtonSelect = 109,\n",
         "    kButtonX = 99, kButtonY = 100, kButtonL1 = 102, kButtonR1 = 103, kButtonStart = 108, kButtonSelect = 109,\n"
         "    kButtonL2 = 104, kButtonR2 = 105,\n")
    edit(_DW, "    now.keys.insert(g_xpad.keys.begin(), g_xpad.keys.end());\n",
         """    now.keys.insert(g_xpad.keys.begin(), g_xpad.keys.end());
    if (now.axes[kAxisLTrigger] > 0.3f) now.keys.insert(kButtonL2);
    if (now.axes[kAxisRTrigger] > 0.3f) now.keys.insert(kButtonR2);
    // menus: setas / analogico esquerdo movem um cursor e o A toca onde ele esta (na corrida nao muda nada)
    bool a_button = now.keys.count(kButtonA) != 0;
    guest::pad_cursor_update(GetTickCount64() / 1000.0, guest::host_config().gamepad, &now.axes[kAxisX], &now.axes[kAxisY], &a_button);
    if (!a_button) now.keys.erase(kButtonA);
""")
    # procura o controle nas 4 portas (nem sempre ele e o jogador 1)
    edit(_DW, "    connected = g_xinput_get_state(0, &st) == 0;\n",
         """    static DWORD slot = 0;
    connected = connected && g_xinput_get_state(slot, &st) == 0;
    for (DWORD i = 0; i < 4 && !connected; ++i)
        if (g_xinput_get_state(i, &st) == 0) slot = i, connected = true;
""")
    # ligado mesmo sem controle (teclado); --no-gamepad volta ao modo toque
    edit(_DW, "    poll_xinput();\n    flush_pad();\n",
         "    guest::gl_set_gamepad_connected(guest::host_config().gamepad);\n    poll_xinput();\n    flush_pad();\n")
    edit(_DW, "        SetCapture(h);\n        g_mouse_down = true;\n",
         "        guest::pad_cursor_finger();\n        SetCapture(h);\n        g_mouse_down = true;\n")
    print("patch.py: Windows (launcher, tela cheia e idioma) ok")

# Windows com llvm-mingw (traz o pthread): o que o MSVC incluia sozinho
if PLATFORM == "windows":
    write("runtime/win_compat.h", '''#pragma once
#include <cmath>
#include <cstdlib>
#include <cstring>
inline void* memmem(const void* hay, size_t hn, const void* needle, size_t nn) {
    const char* h = static_cast<const char*>(hay);
    if (!nn) return const_cast<char*>(h);
    for (size_t i = 0; i + nn <= hn; ++i)
        if (!std::memcmp(h + i, needle, nn)) return const_cast<char*>(h + i);
    return nullptr;
}
''')
    edit("CMakeLists.txt", "if(WIN32)\n  add_compile_definitions(_CRT_SECURE_NO_WARNINGS)\n",
         "if(WIN32)\n  add_compile_definitions(_CRT_SECURE_NO_WARNINGS)\n"
         "  string(APPEND CMAKE_CXX_FLAGS \" -include \\\"${CMAKE_SOURCE_DIR}/runtime/win_compat.h\\\"\")\n"
         "  add_link_options(-static)\n")

    # selecao de arquivos usa comdlg32 (GetOpenFileNameA)
    edit("CMakeLists.txt", "target_link_libraries(saart_run PRIVATE ole32 dbghelp psapi)",
         "target_link_libraries(saart_run PRIVATE ole32 dbghelp psapi comdlg32)")

    # crash PC mesmo COM o SAARTplus.zip: o get_worksheet devolvia o resultado
    # de GetWorksheetByHash sem conferir -- se a planilha mobile nao esta no
    # zip (build --single/tune, ou addon renomeado/errado), vinha ponteiro
    # invalido e o jogo morria no strlen (guest 0x44). Agora: se a busca por
    # hash voltar vazia, volta para a planilha normal do jogo (WTEvents/
    # WTChapterInfo originais) em vez do ponteiro invalido. O setup roda as
    # duas vezes, mas a segunda le as mesmas tabelas do console e o
    # mobile_ready fica falso -- sem crash, sem Mobile Tour.
    edit("runtime/mobile_tour.cpp",
         '            c->r[0] = guest_invoke(c, kGetWorksheetByHash, {c->r[0], sumohash((name == "WTEvents" ? "WTEventsMobile" : "WTChapterInfoMobile"))});\n',
         '''            uint32_t ws = guest_invoke(c, kGetWorksheetByHash, {c->r[0], sumohash((name == "WTEvents" ? "WTEventsMobile" : "WTChapterInfoMobile"))});
            if (!ws) ws = guest_invoke(c, kGetWorksheetByHash, {c->r[0], sumohash(name.c_str())});  // planilha mobile ausente: usa a original
            c->r[0] = ws;
''')

# iOS: o game.apk vai dentro do app (como game.pak) e e copiado para Documents/original na primeira abertura
if PLATFORM == "ios":
    edit("platform/ios/ios_files.mm", "std::vector<std::string> organize_documents() {\n    std::vector<std::string> log;\n",
         '''std::vector<std::string> organize_documents() {
    std::vector<std::string> log;
    NSString* bundled = [NSBundle.mainBundle pathForResource:@"game" ofType:@"pak"];
    if (bundled && !exists(original_dir() + "/game.apk")) {
        mkdirs(original_dir());
        if ([[NSFileManager defaultManager] copyItemAtPath:bundled toPath:ns(original_dir() + "/game.apk") error:nil])
            log.push_back("bundled game.apk copied");
    }
''')

# fora do Android so entra a correcao acima: o resto (launcher, LAN, Bluetooth) e especifico do Android
# ---- PC (e qualquer plataforma sem o guard): sem SASRT+ o setup do World Tour roda UMA vez so ----
# Crash do PC (2027-01-01, saves/crash_20270101_140256.txt): sem o SAARTplus.zip,
# addon_file fica vazio e o setup_world_tour do upstream roda DUAS vezes -- a
# segunda com g_loading_mobile=true, pedindo as planilhas WTEventsMobile/
# WTChapterInfoMobile ao GetWorksheet, que nao existem sem o addon. A busca
# devolve ponteiro invalido e o jogo morre no strlen (leitura do guest 0x44,
# thread entry 0x0034c30c, via fn_004e3e84_orig em setup_world_tour).
# O guard que evita isso so era aplicado no bloco Android (depois do
# sys.exit das outras plataformas), entao o Windows ficava sem ele.
# Aplicado aqui, antes do sys.exit, vale para windows/linux/ios tambem.
# Com o addon presente o comportamento nao muda (roda as duas vezes).
edit("runtime/mobile_tour.cpp", "    const uint32_t lr = c->r[14];\n    fn_004e3e84_orig(c);\n",
     "    const uint32_t lr = c->r[14];\n    if (host_config().addon_file.empty()) { fn_004e3e84_orig(c); return; }\n    fn_004e3e84_orig(c);\n")

# rede de seguranca de shaders (vale para windows/linux/ios tambem): se o programa nao ligar,
# TODOS os shaders dele voltam ao fonte do jogo. Sem isto no Windows, um fragmento patcheado
# que pedia saart_wp sem o vertice correspondente derrubava o jogo (raise/SIGTRAP apos o
# "program 185 failed to link", crash 20270101_151249). Fica ANTES do sys.exit de proposito.
# rede de seguranca: se o programa nao ligar, TODOS os shaders dele voltam ao fonte do jogo
# (no modo leve o fragment shader pedia saart_wp e o vertex shader, sem o sol do port, nao entregava)
edit("runtime/gles_host.cpp", "NameMap<std::string> g_unpatched_src;",
     "NameMap<std::string> g_game_src;       // fonte do jogo de todo shader alterado\nNameMap<std::string> g_unpatched_src;")
edit("runtime/gles_host.cpp", "                g_unpatched_src[c->r[0]] = src;  // restored if the patched source fails to compile\n",
     "                g_unpatched_src[c->r[0]] = src;  // restored if the patched source fails to compile\n                g_game_src[c->r[0]] = src;\n")
edit("runtime/gles_host.cpp", "        } else {\n            gl.glShaderSource(c->r[0], n, strs.data(), lens);\n",
     "        } else {\n            { std::lock_guard<std::mutex> lk(g_mu); g_game_src.erase(c->r[0]); }\n            gl.glShaderSource(c->r[0], n, strs.data(), lens);\n")
edit("runtime/gles_host.cpp", "        log_link_failure(c->r[0]);\n        warm_program_linked(c->r[0]);",
     r"""        {
            I ok = 1;
            gl.glGetProgramiv(c->r[0], 0x8B82, &ok);
            if (!ok) {
                U ids[8] = {};
                I na = 0, back = 0;
                gl.glGetAttachedShaders(c->r[0], 8, &na, ids);
                for (I k = 0; k < na && k < 8; ++k) {
                    std::string game;
                    {
                        std::lock_guard<std::mutex> lk(g_mu);
                        auto it = g_game_src.find(ids[k]);
                        if (it != g_game_src.end()) game = it->second;
                    }
                    if (game.empty()) continue;
                    const char* one = game.c_str();
                    gl.glShaderSource(ids[k], 1, &one, nullptr);
                    gl.glCompileShader(ids[k]);
                    { std::lock_guard<std::mutex> lk(g_mu); g_game_src.erase(ids[k]); }
                    ++back;
                }
                if (back) {
                    gl.glLinkProgram(c->r[0]);
                    I ok2 = 1;
                    gl.glGetProgramiv(c->r[0], 0x8B82, &ok2);
                    if (ok2) host_log("[fallback] program " + std::to_string(c->r[0]) + " religado com os shaders do jogo\n");
                    else host_log("[fallback] program " + std::to_string(c->r[0]) + " AINDA nao ligou nem com os shaders do jogo\n");
                }
            }
        }
        log_link_failure(c->r[0]);
        warm_program_linked(c->r[0]);""")

# ==== vale para todas as plataformas (antes so no Android) ====
# ---- 99999 estrelas/moedas e liberar tudo (aplicado quando o save carrega) ----
MT = "runtime/mobile_tour.cpp"
write("tools/cheat_syms.py", r'''import sys
from elftools.elf.elffile import ELFFile

with open(sys.argv[1], "rb") as f:
    syms = [(s.name, s["st_value"]) for s in ELFFile(f).get_section_by_name(".dynsym").iter_symbols() if s["st_value"]]
out = []
for tag, want in (("STARS", "GetStarsAvailable"), ("RINGS", "GetRingsAvailable")):
    found = [x for x in syms if want in x[0]]
    if len(found) != 1:
        print("candidatos:", [n for n, _ in syms if ("Star" in n or "Ring" in n) and ("Profile" in n or "Progress" in n)])
        sys.exit(f"cheat_syms: {want}: {len(found)} simbolos")
    name, addr = found[0]
    print(name, hex(addr))
    out.append(f"constexpr uint32_t kGet{tag} = {hex((addr & ~1) + 0x10000)};")
    out.append(f"constexpr uint32_t kThis{tag} = {'0x654' if 'OtherProgress' in name else '0'};")
open("runtime/cheat_syms.h", "w").write("#pragma once\n#include <cstdint>\n" + "\n".join(out) + "\n")
''')
edit(MT, '#include "host_config.h"', '#include <unistd.h>\n#include "cheat_syms.h"\n#include "host_config.h"')
edit(MT, "void profile_load(CPUState* c) {", r'''bool cheat_on(const char* name) { return access((host_config().run_dir + "/" + name).c_str(), F_OK) == 0; }
// leva o valor que o jogo mostra ate 99999: mede o efeito do campo no getter do proprio jogo (nao assume o formato)
void set_currency(CPUState* c, uint32_t getter, uint32_t self, uint32_t field, const char* what) {
    constexpr int32_t kWant = 99999, kStep = 2000;
    const uint32_t raw = ld32(field);
    const int32_t v0 = (int32_t)guest_invoke(c, getter, {self});
    st32(field, raw + kStep);
    const int32_t v1 = (int32_t)guest_invoke(c, getter, {self});
    if (v1 == v0) {
        st32(field, raw);
        host_log(std::string("[cheat] ") + what + ": campo nao afeta o valor, nada mudado\n");
        return;
    }
    st32(field, raw + (uint32_t)(int32_t)((int64_t)(kWant - v0) * kStep / (v1 - v0)));
    host_log(std::string("[cheat] ") + what + " = " + std::to_string((int32_t)guest_invoke(c, getter, {self})) + "\n");
}
void apply_cheats(CPUState* c) {
    const uint32_t prof = ld32(kProfile);
    if (prof && cheat_on("cheat_99999")) {
        set_currency(c, kGetSTARS, prof + kThisSTARS, prof + 0x654, "estrelas");
        set_currency(c, kGetRINGS, prof + kThisRINGS, prof + 0x670, "moedas");
    }
    if (!cheat_on("cheat_unlock")) return;
    static const char* const kRacers[] = {"tails", "knuckles", "amy", "aiai", "meemee", "beat", "bdjoe", "ulala", "alexkidd", "segabot",
        "rou", "cre", "jet", "wav", "sto", "vec", "sil", "bla", "esp", "gum", "dragon", "pudding", "amigo", "nights", "reala",
        "joemusashi", "vyse", "gilius", "wreckitralph", "shadow", "metalsonic", "eggman"};
    for (const char* n : kRacers) {
        const uint32_t h = sumohash(n), eco = guest_invoke(c, 0x00492c2c, {h});  // GetCharactersEconomyInfo
        if (eco && ld32(eco + 4) == h) st8(eco + 9, 1), st8(eco + 0xc, 0);
    }
    for (uint32_t i = 0, n = ld32(kNumGPs); i < n && i < 10; ++i)
        if (const uint32_t gp = ld32(kGPs + 4 * i)) st8(gp + 8, 1);
    for (uint32_t i = 0, n = ld32(kNumEvents); i < n && i < kMaxEvents; ++i)
        if (const uint32_t e = ld32(kEvents + 4 * i)) st8(e + 0x11c, 1);
    for (const std::vector<uint32_t>* set : {&g_console.chapters, &g_mobile.chapters})
        for (uint32_t ch : *set)
            if (ch) st8(ch + 9, 1), st8(ch + 0xa, 1);
    host_log("[cheat] tudo liberado\n");
}
void profile_load(CPUState* c) {''')
edit(MT, "    set_rings_request(c);\n", "    set_rings_request(c);\n    apply_cheats(c);\n")
edit(MT, "if (kTestUnlocked) return true;", 'if (kTestUnlocked || cheat_on("cheat_unlock")) return true;')
# ---- sem SASRT+: a bolha do menu continua sendo o Daily Challenge do jogo, nao o Mobile Tour ----
edit("runtime/overrides.cpp", "    for (uint32_t h : kDailyHidden) hide_scene_object(",
     "    if (host_config().addon_file.empty()) return;\n    for (uint32_t h : kDailyHidden) hide_scene_object(")
edit("runtime/overrides.cpp", "    if (c->r[1] == kDailyArea) {",
     "    if (c->r[1] == kDailyArea && !host_config().addon_file.empty()) {")

# ---- com o LAN ligado, o balao volta a ser o Multiplayer original (o port o trocava por Corrida Rapida) ----
_QR = "runtime/quick_race.cpp"
edit(_QR, 'void quick_race_tap(CPUState* c) {\n    if (c->r[1] != kBubbleArea) return fn_004c03c8_orig(c);\n', r'''void quick_race_tap(CPUState* c) {
    if (c->r[1] != kBubbleArea) return fn_004c03c8_orig(c);
    if (std::getenv("SAART_LAN")) {  // multiplayer original, sem a trava de desbloqueio
        g_in_tap = true;
        fn_004c03c8_orig(c);
        g_in_tap = false;
        return;
    }
''')
edit(_QR, 'void quick_race_menu(CPUState* c, uint32_t menu) {\n',
     'void quick_race_menu(CPUState* c, uint32_t menu) {\n    if (std::getenv("SAART_LAN")) return;  // rotulo e icone originais\n')
# fora do toque a trava tambem sai, para o balao nao aparecer bloqueado
edit(_QR, '    if (!g_in_tap) return fn_004c0398_orig(c);\n',
     '    if (!g_in_tap && !std::getenv("SAART_LAN")) return fn_004c0398_orig(c);\n')

# ---- multiplayer com SASRT+: o Finish do menu ainda desviava o balao para a Corrida Rapida ----
# Liberar o toque e o rotulo nao bastava: com corridas ja concluidas no save (o caso do SASRT+), main_finish
# escolhia um evento do World Tour e largava direto.
edit(_QR, '    const std::vector<uint32_t> races = finished_races(), racers = owned_racers(c);\n',
     '    if (std::getenv("SAART_LAN")) return fn_004c3d80_orig(c);  // multiplayer original\n'
     '    const std::vector<uint32_t> races = finished_races(), racers = owned_racers(c);\n')

# ---- rotulo "Corrida Rapida": o menu refeito voltava a mostrar "Multiplayer" ----
# O rotulo so era trocado quando o numero do estado mudava (e so no PreUpdate). Agora e reaplicado sempre.
edit(_QR, '    const uint32_t state = ld32(menu + 8);\n    if (state == g_label_state) return;\n    g_label_state = state;\n',
     '    (void)menu;  // reaplica sempre: o menu refeito volta a "Multiplayer"\n')
edit(_QR, '    guest_invoke(c, kSetTexture, {sm, kIconObject, sumohash("saartplus_quick_race_flag")});\n',
     '    if (!host_config().addon_file.empty())  // a bandeira so existe no SASRT+\n'
     '        guest_invoke(c, kSetTexture, {sm, kIconObject, sumohash("saartplus_quick_race_flag")});\n')
edit(_QR, '#include "gl_bridge.h"\n', '#include "gl_bridge.h"\n#include "host_config.h"\n')
edit("runtime/overrides.cpp", "    invite_slot(c);\n    autorace_main_menu(c, self);  // (the interactive",
     "    invite_slot(c);\n    quick_race_menu(c, self);\n    autorace_main_menu(c, self);  // (the interactive")

# fora do Android so entra a correcao acima: o resto (launcher, LAN, Bluetooth) e especifico do Android
if not PLATFORM.startswith("android"):
    fix_large_zips()
    print(f"patch.py: ok ({PLATFORM}, so a correcao do crash)")
    sys.exit(0)

MAIN = r'''// Front end Android (NativeActivity) - GdGohan Edition
#include <EGL/egl.h>
#include <EGL/eglext.h>
#include <adrenotools/driver.h>
#include <vulkan/vulkan.h>
#include <sys/resource.h>
#include <string>
#include <android/log.h>
#include <android/sensor.h>
#include <android_native_app_glue.h>
#include <dlfcn.h>
#include <initializer_list>
#include <jni.h>
#include <pthread.h>
#include <atomic>
#include <fstream>
#include <map>
#include <vector>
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
#include <dlfcn.h>
#include <initializer_list>
#include <signal.h>
#include <ucontext.h>
#include <unistd.h>
#include <unwind.h>

namespace guest { void gl_replace_window(void* window); }

namespace A = guest::android;
extern "C" void (*guest_fatal_hook)(const char* msg);

// ---- registro de crash no log.txt (equivalente ao ios_crash.mm) ----
namespace {
struct Trace { int n; };
void print_pc(int i, uintptr_t pc) {
    Dl_info d{};
    if (dladdr((void*)pc, &d) && d.dli_fname)
        dprintf(2, "  #%02d %s +0x%lx %s\n", i, d.dli_fname, (unsigned long)(pc - (uintptr_t)d.dli_fbase),
                d.dli_sname ? d.dli_sname : "");
    else
        dprintf(2, "  #%02d %p\n", i, (void*)pc);
}
_Unwind_Reason_Code on_frame(_Unwind_Context* c, void* arg) {
    Trace* t = (Trace*)arg;
    const uintptr_t pc = _Unwind_GetIP(c);
    if (pc) print_pc(t->n++, pc);
    return t->n < 40 ? _URC_NO_REASON : _URC_END_OF_STACK;
}
void backtrace_log() { Trace t{0}; _Unwind_Backtrace(on_frame, &t); }
struct sigaction g_old[NSIG];
void on_signal(int sig, siginfo_t* si, void* uc) {
    dprintf(2, "*** CRASH sinal %d, endereco %p\n", sig, si ? si->si_addr : nullptr);
#if defined(__aarch64__)
    const auto& m = ((ucontext_t*)uc)->uc_mcontext;
    print_pc(90, m.pc);        // onde falhou
    print_pc(91, m.regs[30]);  // quem chamou
#endif
    backtrace_log();
    sigaction(sig, &g_old[sig], nullptr);  // devolve ao Android (tombstone)
    raise(sig);
}
void on_guest_fatal(const char* msg) {
    dprintf(2, "*** ERRO FATAL do jogo: %s\n", msg);
    backtrace_log();
}
void install_crash_log() {
    struct sigaction a{};
    a.sa_sigaction = on_signal;
    a.sa_flags = SA_SIGINFO;
    for (int sig : {SIGSEGV, SIGBUS, SIGILL, SIGFPE, SIGABRT}) sigaction(sig, &a, &g_old[sig]);
    guest_fatal_hook = on_guest_fatal;
}
}  // namespace
namespace {
android_app* g_app;
bool g_booted = false;
int g_es = 2;
int g_rotation = 1, g_steer = -1;
ANativeWindow* g_window = nullptr;
std::string g_settings;

// ---- Java (metodos estaticos da LauncherActivity) ----
pthread_key_t g_env_key;
JNIEnv* env() {
    JNIEnv* e = nullptr;
    if (g_app->activity->vm->GetEnv((void**)&e, JNI_VERSION_1_6) == JNI_OK) return e;
    g_app->activity->vm->AttachCurrentThread(&e, nullptr);
    pthread_setspecific(g_env_key, e);  // solta a thread quando ela terminar
    return e;
}
jclass g_java;
jmethodID g_text, g_vibrate, g_rot;
void java_init() {
    pthread_key_create(&g_env_key, [](void*) { g_app->activity->vm->DetachCurrentThread(); });
    JNIEnv* e = env();
    jobject act = g_app->activity->clazz;
    jobject loader = e->CallObjectMethod(act, e->GetMethodID(e->GetObjectClass(act), "getClassLoader", "()Ljava/lang/ClassLoader;"));
    jclass cl = (jclass)e->CallObjectMethod(loader,
        e->GetMethodID(e->GetObjectClass(loader), "loadClass", "(Ljava/lang/String;)Ljava/lang/Class;"),
        e->NewStringUTF("gg.gdgohan.saart.LauncherActivity"));
    g_java = (jclass)e->NewGlobalRef(cl);
    g_text = e->GetStaticMethodID(g_java, "text", "([BF)[B");
    g_vibrate = e->GetStaticMethodID(g_java, "vibrate", "(Landroid/content/Context;I)V");
    g_rot = e->GetStaticMethodID(g_java, "rotation", "(Landroid/app/Activity;)I");
}
struct Sink : guest::AudioSink {
    jobject track = nullptr;
    jmethodID write_id = nullptr, release_id = nullptr, under_id = nullptr;
    uint64_t next_report = 0;
    int bytes_per_frame = 4;
    guest::AudioSinkStats st;
    ~Sink() override {
        if (!track) return;
        env()->CallVoidMethod(track, release_id);
        env()->DeleteGlobalRef(track);
    }
    bool write(const void* pcm, uint32_t frames) override {
        st.frames_written += frames;
        JNIEnv* e = env();
        const jsize n = (jsize)(frames * bytes_per_frame);
        jbyteArray a = e->NewByteArray(n);
        e->SetByteArrayRegion(a, 0, n, (const jbyte*)pcm);
        const int w = e->CallIntMethod(track, write_id, a, 0, n);
        e->DeleteLocalRef(a);
        if (under_id && st.frames_written >= next_report) {  // ~a cada 5 s de som
            next_report = st.frames_written + 240000;
            fprintf(stderr, "[audio] bloco de %u frames, underruns do aparelho: %d\n", frames, e->CallIntMethod(track, under_id));
        }
        return w >= 0;
    }
    guest::AudioSinkStats stats() const override { return st; }
};
std::unique_ptr<guest::AudioSink> make_sink(int rate, int ch, int bits, std::string* err) {
    setpriority(PRIO_PROCESS, 0, -16);  // thread de audio: prioridade de audio do Android
    JNIEnv* e = env();
    jobject t = bits == 16 ? e->CallStaticObjectMethod(g_java, e->GetStaticMethodID(g_java, "audio", "(II)Landroid/media/AudioTrack;"), rate, ch) : nullptr;
    if (e->ExceptionCheck() || !t) { e->ExceptionClear(); *err = "AudioTrack falhou"; return nullptr; }
    auto k = std::make_unique<Sink>();
    k->bytes_per_frame = ch * 2;
    k->track = e->NewGlobalRef(t);
    jclass c = e->GetObjectClass(t);
    k->write_id = e->GetMethodID(c, "write", "([BII)I");
    k->release_id = e->GetMethodID(c, "release", "()V");
    k->under_id = e->GetMethodID(c, "getUnderrunCount", "()I");  // Android 7+
    if (e->ExceptionCheck()) { e->ExceptionClear(); k->under_id = nullptr; }
    e->DeleteLocalRef(c);
    e->DeleteLocalRef(t);
    return k;
}
bool rasterize(const std::string& s, float size, int* w, int* h, std::vector<uint8_t>* mask) {
    *w = *h = 0;
    mask->clear();
    if (s.empty()) return true;
    JNIEnv* e = env();
    if (e->PushLocalFrame(8) != 0) return false;
    jbyteArray in = e->NewByteArray((jsize)s.size());
    e->SetByteArrayRegion(in, 0, (jsize)s.size(), (const jbyte*)s.data());
    jbyteArray out = (jbyteArray)e->CallStaticObjectMethod(g_java, g_text, in, size);
    bool ok = !e->ExceptionCheck() && out;
    if (!ok) e->ExceptionClear();
    else {
        std::vector<uint8_t> v((size_t)e->GetArrayLength(out));
        e->GetByteArrayRegion(out, 0, (jsize)v.size(), (jbyte*)v.data());
        *w = v[0] | v[1] << 8;
        *h = v[2] | v[3] << 8;
        mask->assign(v.begin() + 4, v.end());
    }
    e->PopLocalFrame(nullptr);
    return ok;
}
void rumble() {
    static int last = 0, tick = 0;
    float amp = 0, sharp = 0;
    bool engine = false;
    int v = g_booted && !app::paused() && guest::gl_rumble_mix(&amp, &sharp, &engine) ? (int)(amp * 255) : 0;
    if (v > 255) v = 255;
    if (v < 12) v = 0;
    if ((v == 0 && last == 0) || (v != 0 && ++tick < 3 && abs(v - last) < 40)) return;
    tick = 0;
    last = v;
    env()->CallStaticVoidMethod(g_java, g_vibrate, g_app->activity->clazz, v);
}
void poll_rotation() {
    static int n = 0;
    if (n++ % 30 == 0) g_rotation = env()->CallStaticIntMethod(g_java, g_rot, g_app->activity->clazz);
}

// ---- opcoes gravadas pelo menu EXTRA OPTIONS do jogo ----
std::map<std::string, double> g_saved;
void load_settings() {
    std::ifstream f(g_settings);
    std::string k;
    double v;
    while (f >> k >> v) g_saved[k] = v;
}
void save_value(const char* key, double v, bool) {
    g_saved[key] = v;
    std::ofstream f(g_settings, std::ios::trunc);
    for (auto& kv : g_saved) f << kv.first << ' ' << kv.second << '\n';
}
double saved(const char* k, double def) {
    auto it = g_saved.find(k);
    return it == g_saved.end() ? def : it->second;
}
void apply_config(guest::HostConfig& c) {
    // valores fixos iguais aos do front end iOS
    c.ui_fit = true;
    // bloco fixo do front end iOS (platform/ios/ios_app.mm)
    c.gpu_profile = 4;
    c.aniso = 16, c.aniso_force = 16;
    c.shadow_cache = true, c.slope_share = true;
    c.dbg_glint = true, c.dbg_vertex_alpha = true, c.dbg_live_lights = true, c.dbg_vita_tonemap = true;
    c.tonemap_bias = 1.3f, c.tonemap_vibrance = 0.0f, c.tone_saturation = 1.1f;
    c.highlight_strength = 0.25f, c.light_gain = 2.0f, c.shadow_strength = 0.7f, c.shadow_near = 45.0f;
    c.paint_reflect = 2.0f, c.fov_scale = (float)saved("fov_scale", 1.3);
    c.menu_light = 1.5f, c.menu_shine = 6.0f, c.object_light = 0.8f;
    c.pvs_sector_culling = true, c.dbg_track_specular = true, c.dbg_water13 = true;
    c.hud_park_cull = true, c.bridge_reveal = true, c.colour_grading = true, c.blue_shift = true, c.heat_response = true;
    c.shade_tint = 1.0f, c.normal_maps = true, c.sun_lit = true, c.normal_flip = false;
    c.haze = true, c.haze_level = 0.5f, c.haze_amount = 0.4f;
    c.shadow_far_trim = false, c.shadow_trim_dist = 250.0f, c.shadow_soft_mul = 1.6f;
    c.contact_shade = true, c.contact_strength = 0.9f;
    c.pc_water = true, c.water_swells = 1.0f, c.wave_size = 3.0f, c.wave_strength = 2.0f, c.water_sparkle = 0.5f;
    c.water_flow_rot = 0, c.water_waves = 2.0f, c.expert_speed = 1.25f;
    c.motion_blur = 0;
    c.bloom_strength = (float)saved("bloom_strength", 0.5);
    c.radial_blur_reach = 1.0f;
    c.fsr_sharpness = (float)saved("fsr_sharpness", 1.0);
    c.ssao_pc = true, c.ssao_scale = 2, c.ssao_radius = 2.0f, c.ssao_strength = 1.5f, c.ssao_strength_base = 0.749f;
    c.haze_strength = 1.0f, c.shadow_ambient = 0.25f, c.point_light_gain = 1.0f, c.kart_sun = 0.3f;
    c.normal_strength = 0.5f, c.tone_contrast = 1.0f;
    c.pc_falloff = true, c.auto_exposure = true, c.shadow_depth16 = false;
    // ajustaveis; sombras e AO comecam desligados (GPUs modestas)
    const int shadow = (int)saved("shadow_level", 0), ao = (int)saved("ao_level", 0);
    c.shadows = shadow > 0;
    c.sun_only = shadow <= 0;
    c.shadow_quality = (float)(shadow < 1 ? 1 : shadow);
    c.ssao = ao > 0;
    c.ao_quarter = ao == 1;
    c.hdr = saved("hdr", 0) != 0;
    c.edr_peak = c.edr_scene = 0.0f;  // sem tela HDR neste front end
    c.render_scale = (float)saved("render_scale", 0.7);
    c.render_mp_cap = (float)saved("render_mp_cap", 1.2);
    c.race_fps = (float)saved("fps", 60);
    c.aa_mode = (float)saved("aa_mode", 1);
    if (c.aa_mode > 5) c.aa_mode = 1;  // MetalFX nao existe no Android
    c.fsr = saved("fsr", 0) != 0;
    c.bloom = saved("bloom_pc", 1) != 0;
    c.bloom_pc = c.bloom != 0;
    c.radial_blur = saved("radial_blur", 1) != 0;
    c.show_fps = saved("show_fps", 0) != 0;
    c.rumble = saved("rumble", 1) != 0;
    c.foliage = saved("foliage", 1) > 0.5 ? 1.0f : 0.0f;
    c.button_alpha = (float)saved("button_alpha", 1);
    c.sdr_brightness = (float)saved("sdr_brightness", 1);
    c.ssao_timing = saved("perf_timing", 0) != 0;
    auto& m = c.settings;
    m.shadow_level = (float)shadow, m.ao_level = (float)ao;
    m.render_scale = (float)saved("render_scale", 0.7);
    m.hdr = c.hdr != 0;
    m.full_width = true;  // a tela inteira ja e usada
    c.save_value = save_value;
}

// O jogo pede contexto ES 2; tenta ES 3 (efeitos do port) e cai para ES 2.
// o driver aceita esta GPU? cria uma instancia Vulkan 1.1 e procura um dispositivo
bool driver_works(void* vk, uint32_t* version) {
    auto gipa = (PFN_vkGetInstanceProcAddr)dlsym(vk, "vkGetInstanceProcAddr");
    if (!gipa) return false;
    auto create = (PFN_vkCreateInstance)gipa(VK_NULL_HANDLE, "vkCreateInstance");
    if (!create) return false;
    VkApplicationInfo app{VK_STRUCTURE_TYPE_APPLICATION_INFO};
    app.apiVersion = VK_MAKE_VERSION(1, 1, 0);
    VkInstanceCreateInfo ci{VK_STRUCTURE_TYPE_INSTANCE_CREATE_INFO};
    ci.pApplicationInfo = &app;
    VkInstance inst = VK_NULL_HANDLE;
    const VkResult r = create(&ci, nullptr, &inst);
    if (r != VK_SUCCESS) { fprintf(stderr, "[driver] vkCreateInstance = %d\n", (int)r); return false; }
    auto devices = (PFN_vkEnumeratePhysicalDevices)gipa(inst, "vkEnumeratePhysicalDevices");
    auto destroy = (PFN_vkDestroyInstance)gipa(inst, "vkDestroyInstance");
    uint32_t n = 0;
    bool ok = devices && devices(inst, &n, nullptr) == VK_SUCCESS && n > 0;
    if (ok) {
        std::vector<VkPhysicalDevice> list(n);
        auto props = (PFN_vkGetPhysicalDeviceProperties)gipa(inst, "vkGetPhysicalDeviceProperties");
        ok = props && devices(inst, &n, list.data()) == VK_SUCCESS;
        if (ok) {
            VkPhysicalDeviceProperties p{};
            props(list[0], &p);
            *version = p.apiVersion;
            fprintf(stderr, "[driver] %s: Vulkan %u.%u\n", p.deviceName, VK_VERSION_MAJOR(p.apiVersion),
                    VK_VERSION_MINOR(p.apiVersion));
        }
    }
    if (destroy) destroy(inst, nullptr);
    return ok;
}
// Driver Vulkan importado (Turnip / PanVK): o ANGLE recebe o libvulkan aberto pelo adrenotools
void load_custom_driver(const std::string& internal) {
    const std::string dir = internal + "/driver/";
    std::ifstream f(dir + "name.txt");
    std::string name;
    if (!std::getline(f, name) || name.empty()) return;
    Dl_info d{};
    if (!dladdr((void*)&load_custom_driver, &d) || !d.dli_fname) return;
    std::string hooks = d.dli_fname;
    hooks.erase(hooks.rfind('/') + 1);
    // o Turnip/Mesa escreve no log.txt o motivo de uma falha na inicializacao
    setenv("MESA_LOG", "file", 1);
    setenv("TU_DEBUG", "startup,noconform", 1);  // noconform: libera Vulkan 1.1+ na a610
    void* vk = adrenotools_open_libvulkan(RTLD_NOW, ADRENOTOOLS_DRIVER_CUSTOM, internal.c_str(), hooks.c_str(),
                                          dir.c_str(), name.c_str(), nullptr, nullptr);
    if (!vk) {
        fprintf(stderr, "[driver] %s nao abriu (exige Android 9+): usando o driver do aparelho\n", name.c_str());
        return;
    }
    uint32_t version = 0;
    if (!driver_works(vk, &version)) {
        fprintf(stderr, "[driver] %s nao inicializou neste aparelho: usando o driver do aparelho\n", name.c_str());
        return;
    }
    char h[32];
    snprintf(h, sizeof h, "%p", vk);
    setenv("SAART_LIBVULKAN_HANDLE", h, 1);
    fprintf(stderr, "[driver] pedido: %s (confira o GL_RENDERER abaixo)\n", name.c_str());
}
decltype(&eglCreateContext) g_create_context = nullptr;
EGLContext create_context(EGLDisplay d, EGLConfig c, EGLContext share, const EGLint*) {
    const EGLint a[] = {EGL_CONTEXT_CLIENT_VERSION, g_es, EGL_NONE};
    return g_create_context(d, c, share, a);
}
bool g_angle = false;  // ANGLE (GLES sobre Vulkan) em vez do driver do aparelho
void* get_proc(const char* name) {
    static void* libs[3];
    static bool loaded = false;
    if (!loaded) {
        loaded = true;
        if (g_angle) {
            libs[0] = dlopen("libEGL_angle.so", RTLD_NOW | RTLD_LOCAL);
            libs[1] = dlopen("libGLESv2_angle.so", RTLD_NOW | RTLD_LOCAL);
            if (!libs[0] || !libs[1]) {
                fprintf(stderr, "[angle] nao carregou (%s): usando o OpenGL ES do aparelho\n", dlerror());
                g_angle = false;
                libs[0] = libs[1] = nullptr;
            } else {
                // se o ANGLE nao inicializa, volta ao OpenGL ES do aparelho em vez de fechar
                auto display = (decltype(&eglGetDisplay))dlsym(libs[0], "eglGetDisplay");
                auto init = (decltype(&eglInitialize))dlsym(libs[0], "eglInitialize");
                if (display && init && init(display(EGL_DEFAULT_DISPLAY), nullptr, nullptr)) {
                    fprintf(stderr, "[angle] carregado\n");
                } else {
                    fprintf(stderr, "[angle] nao inicializou: usando o OpenGL ES do aparelho\n");
                    g_angle = false;
                    libs[0] = libs[1] = nullptr;
                }
            }
        }
        if (!g_angle) {
            libs[0] = dlopen("libEGL.so", RTLD_NOW);
            libs[1] = dlopen("libGLESv3.so", RTLD_NOW);
            libs[2] = dlopen("libGLESv2.so", RTLD_NOW);
        }
    }
    if (!std::strcmp(name, "eglCreateContext")) {
        g_create_context = (decltype(&eglCreateContext))dlsym(libs[0], name);
        return (void*)&create_context;
    }
    for (void* l : libs)
        if (l) if (void* p = dlsym(l, name)) return p;
    if (g_angle) {
        auto gpa = (void* (*)(const char*))dlsym(libs[0], "eglGetProcAddress");
        return gpa ? gpa(name) : nullptr;
    }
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

void on_cmd(android_app* a, int32_t cmd) {
    if (cmd == APP_CMD_INIT_WINDOW && a->window) {
        // a janela antiga morre ao minimizar: entrega a nova para a thread de desenho
        if (g_window) guest::gl_replace_window(a->window);
        g_window = a->window;
    }
    if (!g_booted) return;
    if (cmd == APP_CMD_PAUSE) app::request_pause();
    if (cmd == APP_CMD_RESUME) app::request_resume();
}
int32_t on_input(android_app*, AInputEvent* e) {
    if (!g_booted) return 0;
    if (AInputEvent_getType(e) == AINPUT_EVENT_TYPE_KEY) {
        int k = AKeyEvent_getKeyCode(e);
        if (k == AKEYCODE_VOLUME_UP || k == AKEYCODE_VOLUME_DOWN) return 0;
        if ((AInputEvent_getSource(e) & AINPUT_SOURCE_GAMEPAD) == AINPUT_SOURCE_GAMEPAD) guest::gl_set_gamepad_connected(true);
        A::push_key(AKeyEvent_getAction(e), k);
        return 1;
    }
    if ((AInputEvent_getSource(e) & AINPUT_SOURCE_JOYSTICK) == AINPUT_SOURCE_JOYSTICK) {
        float ax[48];
        for (int i = 0; i < 48; ++i) ax[i] = AMotionEvent_getAxisValue(e, i, 0);
        guest::gl_set_gamepad_connected(true);
        A::push_joystick(ax);
        return 1;
    }
    int raw = AMotionEvent_getAction(e), act = raw & AMOTION_EVENT_ACTION_MASK;
    size_t idx = (raw & AMOTION_EVENT_ACTION_POINTER_INDEX_MASK) >> AMOTION_EVENT_ACTION_POINTER_INDEX_SHIFT;
    auto send = [&](int a, size_t i) {
        A::push_touch(a, AMotionEvent_getPointerId(e, i), AMotionEvent_getX(e, i), AMotionEvent_getY(e, i));
    };
    guest::gl_set_gamepad_connected(false);  // tocou na tela: botoes de toque voltam
    const float W = (float)guest::host_config().width, H = (float)guest::host_config().height;
    for (size_t i = 0; i < AMotionEvent_getPointerCount(e); ++i) {
        const int id = AMotionEvent_getPointerId(e, i);
        const float x = AMotionEvent_getX(e, i) / W, y = AMotionEvent_getY(e, i) / H;
        const bool down = (act == AMOTION_EVENT_ACTION_DOWN || act == AMOTION_EVENT_ACTION_POINTER_DOWN) && i == idx;
        const bool up = act == AMOTION_EVENT_ACTION_CANCEL ||
                        ((act == AMOTION_EVENT_ACTION_UP || act == AMOTION_EVENT_ACTION_POINTER_UP) && i == idx);
        if (down && g_steer < 0 && x < 0.5f) g_steer = id;
        if (id == g_steer) {
            guest::gl_set_steer_touch(x, y, !up);
            if (up) g_steer = -1;
        }
    }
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
            {
                const float x = s.acceleration.x, y = s.acceleration.y;
                const float up[4] = {y, x, -y, -x}, right[4] = {x, -y, -x, y};
                A::set_accelerometer(up[g_rotation & 3], -right[g_rotation & 3], s.acceleration.z);
            }
        }
        if (g_app->destroyRequested) _exit(0);
        timeout = 0;
    }
}
}  // namespace

void android_main(android_app* state) {
    g_app = state;
    java_init();
    state->onAppCmd = on_cmd;
    state->onInputEvent = on_input;
    while (!state->window) pump(-1);
    std::string base = state->activity->externalDataPath;
    for (const char* d : {"/original", "/original/obb", "/original/lib", "/original/lib/armeabi-v7a", "/userdata"})
        mkdir((base + d).c_str(), 0770);
    chdir(base.c_str());
    freopen((base + "/log.txt").c_str(), "w", stderr);
    setvbuf(stderr, nullptr, _IOLBF, 0);
    install_crash_log();

    ASensorManager* sm = ASensorManager_getInstance();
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
    g_settings = cfg.run_dir + "/port_settings.txt";
    load_settings();
    apply_config(cfg);
    A::set_text_rasterizer(rasterize);
    const bool es2 = access((base + "/es2").c_str(), F_OK) == 0;
    if (es2) g_es = 2;
    if (es2 || access((base + "/compat").c_str(), F_OK) == 0) {
        // modo de teste: sem os efeitos do port, e todo erro GL vai para o log
        cfg.sun_lit = cfg.sun_only = cfg.pc_water = cfg.normal_maps = cfg.haze = cfg.contact_shade = false;
        cfg.fsr = cfg.blue_shift = cfg.colour_grading = cfg.radial_blur = cfg.dbg_vita_tonemap = false;
        cfg.dbg_live_lights = cfg.dbg_glint = cfg.dbg_track_specular = false;
        cfg.shadows = cfg.ssao = cfg.bloom = cfg.hdr = 0;
        cfg.bloom_pc = false;
        cfg.aa_mode = cfg.kart_sun = 0.0f;
        fprintf(stderr, "[teste] modo de compatibilidade\n");
    }
    if (access((base + "/noaddon").c_str(), F_OK) == 0) {
        cfg.addon_file.clear();
        fprintf(stderr, "[teste] sem SASRT+\n");
    }
    if (!cfg.addon_file.empty() && access(cfg.addon_file.c_str(), F_OK) != 0) cfg.addon_file.clear();
    if (access((base + "/lite").c_str(), F_OK) == 0) {
        // aparelhos fracos: sem os efeitos do port, resolucao menor, 30 FPS
        cfg.sun_lit = cfg.sun_only = cfg.pc_water = cfg.normal_maps = cfg.haze = cfg.contact_shade = false;
        cfg.colour_grading = cfg.radial_blur = cfg.port_shaders = cfg.bloom_pc = false;
        cfg.shadows = cfg.ssao = cfg.bloom = cfg.hdr = 0;
        cfg.render_scale = 0.5f, cfg.race_fps = 30.0f, cfg.aa_mode = 0.0f, cfg.fsr = false;
        cfg.foliage = cfg.kart_sun = 0.0f;
        cfg.paint_reflect = 1.0f, cfg.gpu_profile = 1;
        fprintf(stderr, "[teste] modo leve\n");
    }
    if (es2 || g_es == 2 || access((base + "/compat").c_str(), F_OK) == 0)
        cfg.port_shaders = false;  // sem os efeitos, os shaders com brilho por pixel nao ligam
    if (g_es == 2) { cfg.save_value = nullptr; cfg.aa_mode = 0.0f; cfg.fsr = false; cfg.sun_lit = false; cfg.pc_water = false; cfg.normal_maps = false;
                     cfg.ssao = cfg.shadows = cfg.bloom = cfg.motion_blur = 0; }
    fprintf(stderr, "OpenGL ES %d, %dx%d\n", g_es, cfg.width, cfg.height);

    g_angle = access((base + "/angle").c_str(), F_OK) == 0;
    if (g_angle) {
        setenv("ANGLE_DEFAULT_PLATFORM", "vulkan", 1);
        load_custom_driver(state->activity->internalDataPath);
    }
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
    for (;;) {
        pump(16);
        poll_rotation();
        rumble();
    }
}
'''

JAVA = r'''package gg.gdgohan.saart;

import android.app.Activity;
import android.content.Intent;
import android.database.Cursor;
import android.content.Context;
import android.graphics.Bitmap;
import android.media.AudioFormat;
import android.media.AudioManager;
import android.media.AudioTrack;
import android.os.Build;
import android.widget.CheckBox;
import android.graphics.Canvas;
import android.graphics.Paint;
import android.os.VibrationEffect;
import android.os.Vibrator;
import java.nio.ByteBuffer;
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
import java.util.Locale;
import java.util.zip.ZipEntry;
import java.util.zip.ZipFile;

/** Tela inicial: importa APK, OBB e SASRT+.zip com o seletor do Android. */
public class LauncherActivity extends Activity {
    /** A NativeActivity do jogo em tela cheia imersiva: sem barras de status e de navegacao. */
    public static class Game extends android.app.NativeActivity {
        @Override
        protected void onCreate(android.os.Bundle state) {
            super.onCreate(state);
            if (Build.VERSION.SDK_INT >= 28) {  // usa a area do recorte (notch / camera)
                WindowManager.LayoutParams lp = getWindow().getAttributes();
                lp.layoutInDisplayCutoutMode = WindowManager.LayoutParams.LAYOUT_IN_DISPLAY_CUTOUT_MODE_SHORT_EDGES;
                getWindow().setAttributes(lp);
            }
            immersive();  // antes de a janela existir, para o jogo ja nascer no tamanho final
        }

        @Override
        public void onWindowFocusChanged(boolean focus) {
            super.onWindowFocusChanged(focus);
            if (focus) immersive();  // volta a esconder depois de um dialogo ou de um deslize
        }

        private void immersive() {
            if (getActionBar() != null) getActionBar().hide();
            getWindow().getDecorView().setSystemUiVisibility(
                    android.view.View.SYSTEM_UI_FLAG_LAYOUT_STABLE
                    | android.view.View.SYSTEM_UI_FLAG_LAYOUT_HIDE_NAVIGATION
                    | android.view.View.SYSTEM_UI_FLAG_LAYOUT_FULLSCREEN
                    | android.view.View.SYSTEM_UI_FLAG_HIDE_NAVIGATION
                    | android.view.View.SYSTEM_UI_FLAG_FULLSCREEN
                    | android.view.View.SYSTEM_UI_FLAG_IMMERSIVE_STICKY);
        }
    }

    static final int OBB = 2, ADDON = 3, DRIVER = 5, EXPORT_SAVE = 6, IMPORT_SAVE = 7;
    static final String LIB = "lib/armeabi-v7a/libASN_App_Android_10_Unity.so";
    static volatile boolean busy;
    TextView status;
    final Button[] picks = new Button[3];
    Button play;

    /** Texto do jogo: 4 bytes (largura, altura) + mascara de cobertura. */
    static byte[] text(byte[] utf8, float size) throws Exception {
        String s = new String(utf8, "UTF-8");
        Paint p = new Paint(Paint.ANTI_ALIAS_FLAG);
        p.setTextSize(size);
        Paint.FontMetrics m = p.getFontMetrics();
        int w = (int) Math.ceil(p.measureText(s)), h = (int) Math.ceil(m.descent - m.ascent);
        if (w <= 0 || h <= 0 || w > 4096 || h > 1024) return new byte[4];
        Bitmap b = Bitmap.createBitmap(w, h, Bitmap.Config.ALPHA_8);
        new Canvas(b).drawText(s, 0, -m.ascent, p);
        int row = b.getRowBytes();
        ByteBuffer px = ByteBuffer.allocate(row * h);
        b.copyPixelsToBuffer(px);
        byte[] out = new byte[4 + w * h];
        out[0] = (byte) w; out[1] = (byte) (w >> 8); out[2] = (byte) h; out[3] = (byte) (h >> 8);
        for (int y = 0; y < h; y++) System.arraycopy(px.array(), y * row, out, 4 + y * w, w);
        b.recycle();
        return out;
    }

    static void vibrate(Context c, int amplitude) {
        Vibrator v = (Vibrator) c.getSystemService(Context.VIBRATOR_SERVICE);
        if (v == null || !v.hasVibrator()) return;
        if (amplitude <= 0) v.cancel();
        else if (Build.VERSION.SDK_INT >= 26) v.vibrate(VibrationEffect.createOneShot(100, amplitude));
        else v.vibrate(100);
    }

    static AudioTrack audio(int rate, int ch) {
        int mask = ch == 1 ? AudioFormat.CHANNEL_OUT_MONO : AudioFormat.CHANNEL_OUT_STEREO;
        int min = AudioTrack.getMinBufferSize(rate, mask, AudioFormat.ENCODING_PCM_16BIT);
        AudioTrack t = new AudioTrack(AudioManager.STREAM_MUSIC, rate, mask, AudioFormat.ENCODING_PCM_16BIT,
                Math.max(min * 3, 16384), AudioTrack.MODE_STREAM);  // folga contra estalos
        t.play();
        return t;
    }

    void toggle(LinearLayout box, String label, String file) {
        final File f = new File(getExternalFilesDir(null), file);
        CheckBox c = new CheckBox(this);
        c.setText(label);
        c.setChecked(f.exists());
        c.setOnCheckedChangeListener((v, on) -> {
            try {
                f.getParentFile().mkdirs();
                if (on) f.createNewFile(); else f.delete();
            } catch (IOException e) {
                status.setText(e.getMessage());
            }
        });
        box.addView(c);
    }

    static int rotation(Activity a) {
        return a.getWindowManager().getDefaultDisplay().getRotation();
    }

    static String t(String pt, String en) {
        return Locale.getDefault().getLanguage().equals("pt") ? pt : en;
    }

    File original() { return new File(getExternalFilesDir(null), "original"); }
    File apk() { return new File(original(), "game.apk"); }
    File addon() { return new File(original(), "SAARTplus.zip"); }
    File tune() { return new File(original(), "SAARTplus_tune.zip"); }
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
        String[] names = {t("Selecionar OBB", "Pick OBB"),
                          t("Selecionar SASRT+.zip (opcional)", "Pick SASRT+.zip (optional)"),
                          t("Selecionar SASRT+_tune.zip (se tiver)", "Pick SASRT+_tune.zip (if any)")};
        for (int i = 0; i < names.length; i++) {
            final int code = i + 2;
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
        play.setOnClickListener(v -> startActivity(new Intent(this, Game.class)));
        box.addView(play);

        // Seletor de idioma usando os codigos internos reconhecidos pelo jogo.
        final String[] languageLabels = {"System Default", "Chinese (Ch)", "Russian (Ru)",
                "Portuguese (Pt)", "Spanish (Sp)", "English (En)", "Japanese (Jp)",
                "French (Fr)", "German (Ge)", "Italian (It)", "Korean (Ko)"};
        final String[] languageCodes = {"auto", "CH", "RU", "PT", "SP", "EN", "JP", "FR", "GE", "IT", "KO"};
        TextView languageTitle = new TextView(this);
        languageTitle.setText(t("Idioma do jogo", "Game language"));
        box.addView(languageTitle);
        android.widget.Spinner languageSpinner = new android.widget.Spinner(this);
        languageSpinner.setAdapter(new android.widget.ArrayAdapter<String>(this,
                android.R.layout.simple_spinner_dropdown_item, languageLabels));
        final File languageFile = new File(getExternalFilesDir(null), "userdata/language.txt");
        String selectedLanguage = "auto";
        try (java.io.BufferedReader reader = new java.io.BufferedReader(new java.io.FileReader(languageFile))) {
            String value = reader.readLine(); if (value != null) selectedLanguage = value.trim();
        } catch (IOException ignored) { }
        int selectedIndex = 0;
        for (int i = 0; i < languageCodes.length; i++) if (languageCodes[i].equals(selectedLanguage)) selectedIndex = i;
        languageSpinner.setSelection(selectedIndex);
        languageSpinner.setOnItemSelectedListener(new android.widget.AdapterView.OnItemSelectedListener() {
            boolean first = true;
            @Override public void onNothingSelected(android.widget.AdapterView<?> parent) { }
            @Override public void onItemSelected(android.widget.AdapterView<?> parent, android.view.View view, int position, long id) {
                if (first) { first = false; return; }
                try {
                    File dir = languageFile.getParentFile(); if (!dir.isDirectory() && !dir.mkdirs()) throw new IOException("mkdir");
                    try (java.io.FileWriter writer = new java.io.FileWriter(languageFile, false)) { writer.write(languageCodes[position] + "\n"); }
                    status.setText(t("Idioma salvo. Reinicie o jogo para aplicar.", "Language saved. Restart the game to apply."));
                } catch (IOException e) { status.setText(e.getMessage()); }
            }
        });
        box.addView(languageSpinner);
        toggle(box, t("Sem efeitos gráficos (mais rápido)", "No graphics effects (faster)"), "compat");
        toggle(box, t("Teste: sem SASRT+", "Test: without SASRT+"), "noaddon");
        toggle(box, t("Modo leve (aparelhos fracos)", "Light mode (slow devices)"), "lite");
        toggle(box, t("Forçar OpenGL ES 2.0", "Force OpenGL ES 2.0"), "es2");
        toggle(box, t("Usar ANGLE (Vulkan)", "Use ANGLE (Vulkan)"), "angle");
        toggle(box, t("99999 estrelas e moedas", "99999 stars and rings"), "userdata/cheat_99999");
        toggle(box, t("Liberar tudo", "Unlock everything"), "userdata/cheat_unlock");
        Button drv = new Button(this);
        drv.setText(t("Importar driver Turnip/PanVK (.zip, modo ANGLE)", "Import Turnip/PanVK driver (.zip, ANGLE mode)"));
        drv.setOnClickListener(v -> {
            Intent in = new Intent(Intent.ACTION_OPEN_DOCUMENT);
            in.addCategory(Intent.CATEGORY_OPENABLE);
            in.setType("*/*");
            startActivityForResult(in, DRIVER);
        });
        box.addView(drv);
        Button noDrv = new Button(this);
        noDrv.setText(t("Remover driver importado", "Remove imported driver"));
        noDrv.setOnClickListener(v -> {
            clearDriver();
            refresh(t("Usando o driver do aparelho.", "Using the system driver."));
        });
        box.addView(noDrv);
        Button exp = new Button(this);
        exp.setText(t("Exportar save", "Export save"));
        exp.setOnClickListener(v -> {
            Intent in = new Intent(Intent.ACTION_CREATE_DOCUMENT);
            in.addCategory(Intent.CATEGORY_OPENABLE);
            in.setType("application/zip");
            in.putExtra(Intent.EXTRA_TITLE, "SASRT-save.zip");
            startActivityForResult(in, EXPORT_SAVE);
        });
        box.addView(exp);
        Button imp = new Button(this);
        imp.setText(t("Importar save", "Import save"));
        imp.setOnClickListener(v -> {
            Intent in = new Intent(Intent.ACTION_OPEN_DOCUMENT);
            in.addCategory(Intent.CATEGORY_OPENABLE);
            in.setType("*/*");
            startActivityForResult(in, IMPORT_SAVE);
        });
        box.addView(imp);
        Button log = new Button(this);
        log.setText(t("Copiar log", "Copy log"));
        log.setOnClickListener(v -> copyLog());
        box.addView(log);
        ScrollView sv = new ScrollView(this);
        sv.addView(box);
        setContentView(sv);
        prepareGame();
        refresh(null);
    }

    /** Copia o jogo embutido (assets/game.pak) para original/game.apk na 1a vez e apos atualizar. */
    void prepareGame() {
        if (busy) return;
        busy = true;
        new Thread(() -> {
            String err = null;
            try {
                String id;
                try (java.io.BufferedReader r = new java.io.BufferedReader(new java.io.InputStreamReader(getAssets().open("game.id")))) {
                    id = r.readLine();
                }
                File dir = original(), mark = new File(dir, "game.id");
                if (!dir.isDirectory() && !dir.mkdirs()) throw new IOException("mkdir");
                String have = null;
                if (mark.isFile()) try (java.io.BufferedReader r = new java.io.BufferedReader(new java.io.FileReader(mark))) {
                    have = r.readLine();
                }
                if (!apk().isFile() || !id.equals(have)) {
                    File tmp = new File(dir, "game.part");
                    try (InputStream in = getAssets().open("game.pak"); OutputStream out = new FileOutputStream(tmp)) {
                        byte[] buf = new byte[1 << 20];
                        for (int n; (n = in.read(buf)) > 0; ) out.write(buf, 0, n);
                    }
                    if (!tmp.renameTo(apk())) throw new IOException("rename");
                    new File(dir, LIB).delete();  // o nativo extrai de novo
                    try (OutputStream o = new FileOutputStream(mark)) { o.write(id.getBytes("UTF-8")); }
                }
            } catch (Exception e) {
                err = t("Erro ao preparar o jogo: ", "Could not prepare the game: ") + e.getMessage();
            }
            final String m = err;
            busy = false;
            runOnUiThread(() -> refresh(m));
        }).start();
    }

    @Override protected void onResume() {
        super.onResume();
        refresh(null);
    }

    /** Ultimos 60 KB do log.txt na area de transferencia. */
    void copyLog() {
        try (java.io.RandomAccessFile f = new java.io.RandomAccessFile(new File(getExternalFilesDir(null), "log.txt"), "r")) {
            byte[] b = new byte[(int) Math.min(f.length(), 60000)];
            f.seek(f.length() - b.length);
            f.readFully(b);
            android.content.ClipboardManager cm = (android.content.ClipboardManager) getSystemService(CLIPBOARD_SERVICE);
            cm.setPrimaryClip(android.content.ClipData.newPlainText("log", new String(b, "UTF-8")));
            refresh(t("Log copiado.", "Log copied."));
        } catch (Exception e) {
            refresh(t("Sem log: ", "No log: ") + e.getMessage());
        }
    }

    void refresh(String msg) {
        boolean a = apk().isFile(), o = hasObb(), z = addon().isFile();
        status.setText(t("Jogo: ", "Game: ") + (a && !busy ? "OK" : "...") + "\nOBB: " + (o ? "OK" : "-") + "\nSASRT+: " + (z ? "OK" : "-")
                + "\nDriver: " + (driverName() == null ? t("do aparelho", "system") : driverName())
                + (msg == null ? "" : "\n\n" + msg));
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
                if (code == EXPORT_SAVE) {
                    exportSave(uri);
                    msg = t("Save exportado.", "Save exported.");
                } else if (code == IMPORT_SAVE) {
                    importSave(uri);
                    msg = t("Save importado.", "Save imported.");
                } else {
                    importFile(code, uri);
                    msg = t("Importado.", "Imported.");
                }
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
        if (code == DRIVER) {
            if (!name.toLowerCase(Locale.ROOT).endsWith(".zip"))
                throw new IOException(t("escolha um arquivo .zip", "pick a .zip file"));
            importDriver(uri);
            return;
        }
        String ext = code == OBB ? ".obb" : ".zip";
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
            new ZipFile(tmp).close();  // OBB e add-on sao zips

            File dest = addon();
            if (code == 4) dest = tune();
            // zip unico ja traz os ajustes: um tune antigo teria prioridade sobre ele
            if (code == ADDON) try (ZipFile z = new ZipFile(tmp)) {
                if (z.getEntry("data/hd/saartplus/tune_build.txt") != null) tune().delete();
            }
            if (code == OBB) {
                File[] old = obbDir.listFiles();
                if (old != null) for (File f : old) f.delete();
                dest = new File(obbDir, new File(name).getName());
            }
            if (!tmp.renameTo(dest)) throw new IOException("rename");
        } finally {
            tmp.delete();
        }
    }

    File saveDir() { return new File(getExternalFilesDir(null), "userdata"); }

    /** Fora do save: caches de shaders, opcoes de cheat e a copia parcial. */
    static boolean isSave(String name) {
        return !name.startsWith("saartplus_warm") && !name.startsWith("saartplus_cut") && !name.startsWith("cheat_");
    }

    void zipDir(File dir, String prefix, java.util.zip.ZipOutputStream z) throws IOException {
        File[] list = dir.listFiles();
        if (list == null) return;
        byte[] buf = new byte[1 << 16];
        for (File f : list) {
            if (!isSave(f.getName())) continue;
            if (f.isDirectory()) { zipDir(f, prefix + f.getName() + "/", z); continue; }
            z.putNextEntry(new ZipEntry(prefix + f.getName()));
            try (InputStream in = new java.io.FileInputStream(f)) {
                for (int n; (n = in.read(buf)) > 0; ) z.write(buf, 0, n);
            }
            z.closeEntry();
        }
    }

    void writeSave(OutputStream out) throws IOException {
        try (java.util.zip.ZipOutputStream z = new java.util.zip.ZipOutputStream(out)) {
            z.putNextEntry(new ZipEntry("sasrt_save.txt"));
            z.closeEntry();
            zipDir(saveDir(), "userdata/", z);
        }
    }

    void exportSave(Uri uri) throws IOException {
        writeSave(getContentResolver().openOutputStream(uri, "wt"));
    }

    /** Caminho dentro de userdata/, em qualquer nivel do zip; null se a entrada nao for dela. */
    static String userPath(String name) {
        final int i = ("/" + name).indexOf("/userdata/");
        if (i < 0) return null;
        final String rel = name.substring(i + "userdata/".length());
        return rel.length() == 0 ? null : rel;
    }

    void importSave(Uri uri) throws IOException {
        File tmp = new File(getExternalFilesDir(null), "save.part");
        byte[] buf = new byte[1 << 16];
        try {
            try (InputStream in = getContentResolver().openInputStream(uri); OutputStream out = new FileOutputStream(tmp)) {
                for (int n; (n = in.read(buf)) > 0; ) out.write(buf, 0, n);
            }
            try (ZipFile z = new ZipFile(tmp)) {
                // vale o exportado ou um zip feito a mao da pasta userdata
                boolean found = false;
                for (java.util.Enumeration<? extends ZipEntry> it = z.entries(); it.hasMoreElements(); )
                    found |= userPath(it.nextElement().getName()) != null;
                if (!found)
                    throw new IOException(t("o zip nao tem a pasta userdata", "the zip has no userdata folder"));
                // copia do save atual, caso o importado seja o errado
                writeSave(new FileOutputStream(new File(getExternalFilesDir(null), "save_backup.zip")));
                String root = saveDir().getCanonicalPath() + File.separator;
                java.util.Enumeration<? extends ZipEntry> all = z.entries();
                while (all.hasMoreElements()) {
                    ZipEntry e = all.nextElement();
                    final String rel = userPath(e.getName());
                    if (e.isDirectory() || rel == null) continue;
                    File f = new File(saveDir(), rel);
                    if (!f.getCanonicalPath().startsWith(root)) throw new IOException("zip");
                    f.getParentFile().mkdirs();
                    try (InputStream in = z.getInputStream(e); OutputStream out = new FileOutputStream(f)) {
                        for (int n; (n = in.read(buf)) > 0; ) out.write(buf, 0, n);
                    }
                }
            }
        } finally {
            tmp.delete();
        }
    }

    File driverDir() { return new File(getFilesDir(), "driver"); }  // interno: o Android permite dlopen

    void clearDriver() {
        File[] old = driverDir().listFiles();
        if (old != null) for (File f : old) f.delete();
    }

    String driverName() {
        try (java.io.BufferedReader r = new java.io.BufferedReader(new java.io.FileReader(new File(driverDir(), "name.txt")))) {
            return r.readLine();
        } catch (IOException e) {
            return null;
        }
    }

    /** Pacote no formato AdrenoTools: .so (+ meta.json com "libraryName"). */
    void importDriver(Uri uri) throws Exception {
        File dir = driverDir();
        if (!dir.isDirectory() && !dir.mkdirs()) throw new IOException("mkdir");
        clearDriver();
        String lib = null, meta = null;
        java.util.List<String> libs = new java.util.ArrayList<>();
        try (java.util.zip.ZipInputStream z = new java.util.zip.ZipInputStream(getContentResolver().openInputStream(uri))) {
            byte[] buf = new byte[1 << 16];
            for (ZipEntry e; (e = z.getNextEntry()) != null; ) {
                if (e.isDirectory()) continue;
                String n = new File(e.getName()).getName();  // sem caminhos do zip
                if (!n.endsWith(".so") && !n.equals("meta.json")) continue;
                File out = new File(dir, n);
                try (OutputStream o = new FileOutputStream(out)) {
                    for (int k; (k = z.read(buf)) > 0; ) o.write(buf, 0, k);
                }
                if (n.endsWith(".so")) {
                    libs.add(n);
                    out.setReadOnly();
                } else {
                    try (java.io.RandomAccessFile r = new java.io.RandomAccessFile(out, "r")) {
                        byte[] m = new byte[(int) r.length()];
                        r.readFully(m);
                        meta = new String(m, "UTF-8");
                    }
                }
            }
        }
        if (meta != null) lib = new org.json.JSONObject(meta).optString("libraryName", null);
        if (lib == null) for (String n : libs) if (n.startsWith("libvulkan") || n.startsWith("vulkan.")) lib = n;
        if (lib == null && libs.size() == 1) lib = libs.get(0);
        if (lib == null || !libs.contains(lib)) {
            clearDriver();
            throw new IOException(t("zip sem driver Vulkan (.so)", "no Vulkan driver (.so) in the zip"));
        }
        try (OutputStream o = new FileOutputStream(new File(dir, "name.txt"))) {
            o.write(lib.getBytes("UTF-8"));
        }
    }

}
'''

MANIFEST = '''<?xml version="1.0" encoding="utf-8"?>
<manifest xmlns:android="http://schemas.android.com/apk/res/android" package="gg.gdgohan.saart"
    android:versionCode="1" android:versionName="0.1">
    <uses-sdk android:minSdkVersion="21" android:targetSdkVersion="34"/>
    <uses-permission android:name="android.permission.VIBRATE"/>
    <uses-feature android:glEsVersion="0x00020000" android:required="true"/>
    <application android:label="SASRT GdGohan Edition" android:hasCode="true" android:icon="@mipmap/ic_launcher" android:isGame="true"
        android:allowAudioPlaybackCapture="true" android:maxAspectRatio="4.0"
        android:extractNativeLibs="true">
        <meta-data android:name="android.max_aspect" android:value="4.0"/>
        <activity android:name=".LauncherActivity" android:exported="true"
            android:configChanges="orientation|screenSize|screenLayout|keyboard|keyboardHidden|navigation|uiMode"
            android:theme="@android:style/Theme.DeviceDefault.NoActionBar">
            <intent-filter>
                <action android:name="android.intent.action.MAIN"/>
                <category android:name="android.intent.category.LAUNCHER"/>
            </intent-filter>
        </activity>
        <activity android:name=".LauncherActivity$Game" android:exported="false" android:process=":game"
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
  add_subdirectory(${CMAKE_SOURCE_DIR}/libadrenotools adrenotools)
  target_link_libraries(saart PRIVATE runtime adrenotools android log EGL GLESv2 dl z)
  target_link_options(saart PRIVATE -u ANativeActivity_onCreate -Wl,-z,max-page-size=16384)
  set_target_properties(runtime platform_desktop lifted PROPERTIES POSITION_INDEPENDENT_CODE ON)
  target_compile_options(lifted PRIVATE -g0)
endif()
'''

GL = "runtime/gles_host.cpp"
edit(GL, "std::vector<I> attribs(U p) {", r'''// Android: a superficie da janela e refeita quando o app volta do segundo plano
std::atomic<void*> g_next_window{nullptr};
P g_win_dpy = nullptr, g_win_cfg = nullptr, g_win_ctx = nullptr;
U g_win_handle = 0;
std::vector<I> g_win_attribs;
void swap_window() {  // chamada na thread de desenho
    void* w = g_next_window.exchange(nullptr);
    if (!w || !g_win_handle) return;
    std::lock_guard<std::mutex> lk(g_mu);
    g_platform.native_window = (decltype(g_platform.native_window))w;
    P old = g_handles[g_win_handle];
    gl.eglMakeCurrent(g_win_dpy, nullptr, nullptr, nullptr);
    gl.eglDestroySurface(g_win_dpy, old);
    P s = gl.eglCreateWindowSurface(g_win_dpy, g_win_cfg, g_platform.native_window,
                                    g_win_attribs.empty() ? nullptr : g_win_attribs.data());
    if (!s) { host_log("[gl] nova superficie falhou\\n"); g_next_window = w; return; }
    g_handle_of.erase(old);
    g_handles[g_win_handle] = s;
    g_handle_of[s] = g_win_handle;
    gl.eglMakeCurrent(g_win_dpy, s, s, g_win_ctx);
    gl.eglSwapInterval(g_win_dpy, host_config().vsync ? 1 : 0);
    host_log("[gl] superficie da janela refeita\\n");
}

std::vector<I> attribs(U p) {''')
edit(GL, "        c->r[0] = handle_of(s); } END,\n    F(eglCreateContext)", """        c->r[0] = handle_of(s);
        g_win_handle = c->r[0];
        g_win_dpy = g_handles[ld_dpy];
        g_win_cfg = g_handles[ld_cfg];
        g_win_attribs = a; } END,
    F(eglCreateContext)""")
edit(GL, "    F(eglCreateWindowSurface) {  // (dpy, config, ANativeWindow*, attribs)\n        std::lock_guard<std::mutex> lk(g_mu);\n",
     "    F(eglCreateWindowSurface) {  // (dpy, config, ANativeWindow*, attribs)\n        std::lock_guard<std::mutex> lk(g_mu);\n        const U ld_dpy = c->r[0], ld_cfg = c->r[1];\n")
edit(GL, "        if (ok) gl_context_current(x);\n", "        if (ok) gl_context_current(x);\n        if (ok && x && c->r[1] == g_win_handle) g_win_ctx = x;\n")
edit(GL, "        P d, s;\n        { std::lock_guard<std::mutex> lk(g_mu); d = host_of(c, c->r[0]); s = host_of(c, c->r[1]); }\n        uint64_t n",
         "        if (c->r[1] == g_win_handle) swap_window();\n        P d, s;\n        { std::lock_guard<std::mutex> lk(g_mu); d = host_of(c, c->r[0]); s = host_of(c, c->r[1]); }\n        uint64_t n")
edit(GL, "void gl_set_platform(const GlPlatform& p_in) {",
     "void gl_replace_window(void* window) { g_next_window = window; }\n\nvoid gl_set_platform(const GlPlatform& p_in) {")

# sem o SASRT+ nao existem as planilhas do Mobile Tour: rodar o setup so uma vez
edit("runtime/mobile_tour.cpp", "    const uint32_t lr = c->r[14];\n    fn_004e3e84_orig(c);\n",
     "    const uint32_t lr = c->r[14];\n    if (host_config().addon_file.empty()) { fn_004e3e84_orig(c); return; }\n    fn_004e3e84_orig(c);\n")

# audio: o aviso "bloco tocado" sai no ritmo do som, como no OpenSL real. Em rajadas, o mixer do
# jogo nao enchia o bloco a tempo e o anterior tocava de novo (voz robotica)
edit("runtime/opensl.cpp", "        {\n            std::lock_guard<std::mutex> lk(g_report_mu);\n            ++g_report.buffers_played;",
     """        if (sink && frame_bytes) {
            const auto period = std::chrono::microseconds((uint64_t)bytes * 1000000000ull / ((uint64_t)frame_bytes * p->rate_mhz));
            const auto late = std::chrono::steady_clock::now() - 2 * period;  // ate 2 blocos de folga
            next += period;
            if (next < late) next = late;
            std::this_thread::sleep_until(next);
        }
        {
            std::lock_guard<std::mutex> lk(g_report_mu);
            ++g_report.buffers_played;""")

# opcao para deixar os shaders de brilho e reflexo como sao no jogo
edit("runtime/host_config.h", "    bool sun_only = false;", "    bool port_shaders = true;\n    bool sun_only = false;")
edit("runtime/gles_host.cpp", "            if (!sp.empty()) {\n                std::lock_guard<std::mutex> lk(g_mu);\n                g_spec_orig[c->r[0]] = cur;",
     "            if (!sp.empty() && host_config().port_shaders) {\n                std::lock_guard<std::mutex> lk(g_mu);\n                g_spec_orig[c->r[0]] = cur;")
edit("runtime/gles_host.cpp", "std::string pr = patch_paint_reflect_fs(patched.empty() ? src : patched);",
     "std::string pr = host_config().port_shaders ? patch_paint_reflect_fs(patched.empty() ? src : patched) : std::string();")

write("platform/android/android_main.cpp", MAIN)
write("platform/android/AndroidManifest.xml", MANIFEST)
write("platform/android/java/gg/gdgohan/saart/LauncherActivity.java", JAVA)
edit("CMakeLists.txt", "elseif(NOT SAART_IOS)", "elseif(NOT SAART_IOS AND NOT ANDROID)")
if "# ---- Android (patch.py)" not in (root / "CMakeLists.txt").read_text():
    with open(root / "CMakeLists.txt", "a") as f:
        f.write(CMAKE)
print("patch.py: ok")

# ---- contador de FPS: canto superior esquerdo, amarelo inclinado com contorno, como o HUD ----
FPS = "runtime/gl_fps.cpp"
_t = (root / FPS).read_text()
_a, _b = _t.index("// Rasterizes `text` at one texel"), _t.index("struct Saved {")
edit(FPS, _t[_a:_b], r"""// 4 texels por ponto da fonte, inclinado, degrade amarelo -> laranja e contorno escuro
void upload_text(const std::string& text) {
    const int k4 = 4, edge = 3, pad = edge + 1, adv = 6 * k4, gh = 7 * k4, lean = gh / 4;
    const size_t heat_at = text.find("  ");
    const int th = g_thermal.load();
    g_tex_w = pad * 2 + (int)text.size() * adv + lean;
    g_tex_h = pad * 2 + gh;
    std::vector<int> ink((size_t)g_tex_w * g_tex_h, 0);  // 0 vazio, 1 numero, 2 palavra de calor
    for (size_t k = 0; k < text.size(); ++k) {
        const uint8_t* rows = glyph(text[k]);
        if (!rows) continue;
        for (int y = 0; y < gh; ++y)
            for (int x = 0; x < 5 * k4; ++x)
                if (rows[y / k4] & (0x10 >> (x / k4)))
                    ink[(size_t)(pad + y) * g_tex_w + pad + (int)k * adv + x + (gh - 1 - y) / 4] =
                        heat_at != std::string::npos && k > heat_at ? 2 : 1;
    }
    std::vector<uint8_t> px((size_t)g_tex_w * g_tex_h * 4, 0);
    for (int y = 0; y < g_tex_h; ++y)
        for (int x = 0; x < g_tex_w; ++x) {
            uint8_t* p = &px[((size_t)y * g_tex_w + x) * 4];
            const int v = ink[(size_t)y * g_tex_w + x];
            if (v == 2 && th >= 0 && th <= 3) {
                p[0] = kHeatRgb[th][0], p[1] = kHeatRgb[th][1], p[2] = kHeatRgb[th][2], p[3] = 255;
            } else if (v) {
                p[0] = 255, p[1] = (uint8_t)std::clamp(240 - (y - pad) * 130 / gh, 110, 240), p[2] = 20, p[3] = 255;
            } else {
                for (int dy = -edge; dy <= edge && !p[3]; ++dy)
                    for (int dx = -edge; dx <= edge; ++dx) {
                        const int xx = x + dx, yy = y + dy;
                        if (dx * dx + dy * dy <= edge * edge + 1 && xx >= 0 && yy >= 0 && xx < g_tex_w && yy < g_tex_h &&
                            ink[(size_t)yy * g_tex_w + xx]) {
                            p[0] = 20, p[1] = 12, p[2] = 50, p[3] = 255;
                            break;
                        }
                    }
            }
        }
    gl.glBindTexture(0x0DE1, g_tex);
    gl.glPixelStorei(0x0CF5, 1);  // UNPACK_ALIGNMENT
    gl.glTexImage2D(0x0DE1, 0, 0x1908, g_tex_w, g_tex_h, 0, 0x1908, 0x1401, px.data());
    gl.glTexParameteri(0x0DE1, 0x2801, 0x2601);  // LINEAR
    gl.glTexParameteri(0x0DE1, 0x2800, 0x2601);
    gl.glTexParameteri(0x0DE1, 0x2802, 0x812F);  // CLAMP_TO_EDGE
    gl.glTexParameteri(0x0DE1, 0x2803, 0x812F);
    g_text = text;
}

""")
edit(FPS, "int bw = g_tex_w * dot, bh = g_tex_h * dot;", "int bh = dot * 13, bw = g_tex_w * bh / g_tex_h;")
edit(FPS, "int x1 = w - margin - cfg.safe_right, x0 = x1 - bw;", "int x0 = margin + cfg.safe_right, x1 = x0 + bw;")
edit(FPS, "x1 = (float)hc.width - 3.0f * dot - (float)hc.safe_right,", "x1 = 3.0f * dot + (float)hc.safe_right + 73.0f * dot,")
edit("platform/android/android_main.cpp", '    A::set_text_rasterizer(rasterize);\n',
     '    A::set_text_rasterizer(rasterize);\n    if (access((base + "/showfps").c_str(), F_OK) == 0) cfg.show_fps = true;\n')
_J = "platform/android/java/gg/gdgohan/saart/LauncherActivity.java"
edit(_J, '        toggle(box, t("Forçar OpenGL ES 2.0"', '        toggle(box, t("Mostrar FPS", "Show FPS"), "showfps");\n        toggle(box, t("Forçar OpenGL ES 2.0"')

# ---- "sem efeitos": corta so o que pesa; a iluminacao do port fica (a pista do SASRT+ depende dela) ----
_M = "platform/android/android_main.cpp"
_t = (root / _M).read_text()
_a = _t.index("    if (es2 || access((base + \"/compat\").c_str(), F_OK) == 0) {")
_b = _t.index("    if (access((base + \"/noaddon\")")
edit(_M, _t[_a:_b], r"""    if (es2) {
        cfg.sun_lit = cfg.sun_only = cfg.pc_water = cfg.normal_maps = cfg.haze = cfg.contact_shade = false;
        cfg.fsr = cfg.blue_shift = cfg.colour_grading = cfg.radial_blur = cfg.dbg_vita_tonemap = false;
        cfg.dbg_live_lights = cfg.dbg_glint = cfg.dbg_track_specular = false;
        cfg.shadows = cfg.ssao = cfg.bloom = cfg.hdr = 0;
        cfg.bloom_pc = false;
        cfg.aa_mode = cfg.kart_sun = 0.0f;
    } else if (access((base + "/compat").c_str(), F_OK) == 0) {
        // como SOMBRAS DESLIGADAS no menu do jogo (sun_only), e sem os efeitos de tela
        cfg.sun_only = true;
        cfg.shadows = cfg.ssao = cfg.bloom = cfg.hdr = cfg.motion_blur = 0;
        cfg.bloom_pc = cfg.radial_blur = cfg.contact_shade = cfg.pc_water = false;
        cfg.aa_mode = 0.0f;
        fprintf(stderr, "[teste] sem efeitos pesados\n");
    }
""")
edit(_M, 'if (es2 || g_es == 2 || access((base + "/compat").c_str(), F_OK) == 0)', 'if (es2 || g_es == 2)')

# ---- regra unica para as 3 opcoes: com SASRT+ a iluminacao do port fica; sem ele, a original do jogo ----
edit(_M, r'    fprintf(stderr, "OpenGL ES %d, %dx%d\n", g_es, cfg.width, cfg.height);', r'''    if (g_es == 2 || access((base + "/compat").c_str(), F_OK) == 0 || access((base + "/lite").c_str(), F_OK) == 0) {
        const bool sasrt = !cfg.addon_file.empty();
        cfg.sun_lit = cfg.sun_only = cfg.port_shaders = sasrt;
        if (sasrt) cfg.dbg_track_specular = true;
        else cfg.normal_maps = cfg.haze = cfg.dbg_live_lights = cfg.dbg_glint = false, cfg.kart_sun = 0.0f;
        fprintf(stderr, "[teste] iluminacao: %s\n", sasrt ? "port (SASRT+)" : "original do jogo");
    }
    fprintf(stderr, "OpenGL ES %d, %dx%d\n", g_es, cfg.width, cfg.height);''')

# ---- sem SASRT+: tira os espacos do fim da selecao que so repetem personagens ----
edit("runtime/overrides.cpp", "        uint32_t n = std::min(ld32(c->r[0] + kMenuHelperTileCount), kCharSelectSlots);\n",
     r'''        uint32_t n = std::min(ld32(c->r[0] + kMenuHelperTileCount), kCharSelectSlots);
        if (host_config().addon_file.empty()) {
            const uint32_t all = n;
            auto repeated = [&](uint32_t i) {
                for (uint32_t k = 0; k < i; ++k)
                    if (ld32(images + 4 * k) == ld32(images + 4 * i)) return true;
                return false;
            };
            while (n > 1 && repeated(n - 1)) --n;
            if (n != all) st32(c->r[0] + kMenuHelperTileCount, n);
            host_log("[charselect] sem SASRT+: " + std::to_string(all) + " espacos, " + std::to_string(n) + " mantidos\n");
        }
''')

# ---- sem SASRT+: bloqueado mantem o retrato normal (a silhueta preta so existe no SASRT+) ----
edit("runtime/overrides.cpp", "if (img != ld32(eco + kEconImage) || !lk)\n",
     "if (img != ld32(eco + kEconImage) || !lk || host_config().addon_file.empty())\n")

# ---- "Player 1" da corrida e da sala -> nome da licenca (escolhido no launcher) ----
_ov = root / "tools/lift_overrides.txt"
_ov.write_text(_ov.read_text().rstrip("\n") + "\n0x005c350c        _ZN17Race_GameTypeBase13GetPlayerNameEiPc        nome da licenca na corrida\n0x0076b288        _ZNK7SumoNet9NetLocals7GetNameEi        nome da licenca na sala\n")
edit("runtime/mobile_tour.cpp", "void mobile_tour_install() {\n",
     r"""void license_name(uint32_t p, const char* prefix) {
    const char* name = std::getenv("SAART_NAME");
    if (!p || !name || !*name) return;
    char* out = reinterpret_cast<char*>(g_guest_mem + p);
    if (std::strncmp(out, prefix, std::strlen(prefix)) != 0) return;
    const size_t n = std::min<size_t>(std::strlen(name), 15);  // o jogo guarda ate 15 letras
    std::memcpy(out, name, n);
    out[n] = 0;
}
void race_player_name(CPUState* c) {  // Race_GameTypeBase::GetPlayerName(int, char*)
    const uint32_t out = c->r[2], lr = c->r[14];
    fn_005c350c_orig(c);
    license_name(out, "Player 1");
    c->r[15] = lr;
}
void net_local_name(CPUState* c) {  // SumoNet::NetLocals::GetName(int): o nome enviado aos outros
    const uint32_t self = c->r[0], i = c->r[1], lr = c->r[14];
    fn_0076b288_orig(c);
    if (c->r[0] == self + i * 0x70 + 0x10) license_name(c->r[0], "Player");  // so o texto guardado no proprio registro
    c->r[15] = lr;
}

void mobile_tour_install() {
    override_fn_005c350c = race_player_name;
    override_fn_0076b288 = net_local_name;
""")
edit("runtime/mobile_tour.cpp", "void fn_004c34d0_orig(CPUState* c);\n",
     "void fn_005c350c_orig(CPUState* c);\nextern void (*override_fn_005c350c)(CPUState* c);\n"
     "void fn_0076b288_orig(CPUState* c);\nextern void (*override_fn_0076b288)(CPUState* c);\n"
     "void fn_004c34d0_orig(CPUState* c);\n")

# ---- diagnostico [foto]: a sala em rede local passa pela busca de foto do jogo? (so registra, nao muda nada) ----
_ov.write_text(_ov.read_text().rstrip("\n") + "\n0x007809e4        _ZN7SumoNet10NetManager19FetchProfilePicture        diagnostico da foto na sala\n"
               "0x00771d8c        _ZN7SumoNet14NetMatchPlayer6UpdateEv        diagnostico da foto na sala\n"
               "0x0049d8c8        _ZN9ciOSLobby21UpdateFetchingPictureEj        diagnostico da foto na sala\n")
_FOTO = ("007809e4", "00771d8c", "0049d8c8")
edit("runtime/mobile_tour.cpp", "void mobile_tour_install() {\n",
     r"""void photo_fetch(CPUState* c) {  // NetManager::FetchProfilePicture(id, callback, dono)
    static int n = 0;
    if (n++ < 20) host_log("[foto] busca pedida: callback " + std::to_string(c->r[2]) + " dono " + std::to_string(c->r[3]) + "\n");
    fn_007809e4_orig(c);
    if (n <= 20) host_log("[foto] busca devolveu " + std::to_string(c->r[0]) + "\n");
}
void photo_player(CPUState* c) {  // NetMatchPlayer::Update: estado da foto de cada jogador
    static uint32_t seen[16];
    static int n = 0;
    const uint32_t self = c->r[0];
    bool known = false;
    for (int i = 0; i < n; ++i) known |= seen[i] == self;
    if (!known && n < 16) {
        seen[n++] = self;
        host_log("[foto] jogador " + std::to_string(self) + " estado " + std::to_string(ld32(self + 0x134)) + "\n");
    }
    fn_00771d8c_orig(c);
}
void photo_lobby(CPUState* c) {  // ciOSLobby::UpdateFetchingPicture(vaga)
    static uint32_t seen = 0;
    const uint32_t slot = c->r[1];
    if (slot < 4 && !(seen & (1u << slot))) {
        seen |= 1u << slot;
        host_log("[foto] sala desenha a vaga " + std::to_string(slot) + "\n");
    }
    fn_0049d8c8_orig(c);
}

void mobile_tour_install() {
    override_fn_007809e4 = photo_fetch;
    override_fn_00771d8c = photo_player;
    override_fn_0049d8c8 = photo_lobby;
""")
edit("runtime/mobile_tour.cpp", "void fn_004c34d0_orig(CPUState* c);\n",
     "".join("void fn_%s_orig(CPUState* c);\nextern void (*override_fn_%s)(CPUState* c);\n" % (a, a) for a in _FOTO)
     + "void fn_004c34d0_orig(CPUState* c);\n")

# ---- a sua foto na vaga local da sala ----
_ov.write_text(_ov.read_text().rstrip("\n") + "\n0x00562dd0        _Z29Network_LobbyGetPlayerPicturej        foto local na sala\n"
               "0x003fa59c        _ZN17SumoUser_Platform20CreateProfilePictureEv        guarda a textura da foto\n")
edit("runtime/mobile_tour.cpp", "void mobile_tour_install() {\n",
     r"""uint32_t g_my_picture = 0;  // SlTexture* criado a partir da mesma foto usada na licenca
void picture_created(CPUState* c) {  // SumoUser_Platform::CreateProfilePicture
    const uint32_t self = c->r[0], lr = c->r[14];
    fn_003fa59c_orig(c);
    g_my_picture = ld32(self + 0x88);
    host_log("[foto] textura propria " + std::to_string(g_my_picture) + "\n");
    c->r[15] = lr;
}
void lobby_picture(CPUState* c) {  // Network_LobbyGetPlayerPicture(vaga) -> SlTexture*
    const uint32_t slot = c->r[0], lr = c->r[14];
    const bool local = guest_invoke(c, 0x00562e9c, {slot}) != 0;  // Network_LobbyIsLocal
    static uint32_t logged = 0;
    if (slot < 4 && !(logged & (1u << slot))) {
        logged |= 1u << slot;
        host_log("[foto] vaga " + std::to_string(slot) + (local ? " local" : " remota") + ", textura " + std::to_string(g_my_picture) + "\n");
    }
    if (local && g_my_picture) {
        c->r[0] = g_my_picture;
        c->r[15] = lr;
        return;
    }
    c->r[0] = slot;
    c->r[14] = lr;
    fn_00562dd0_orig(c);
    c->r[15] = lr;
}

void mobile_tour_install() {
    override_fn_003fa59c = picture_created;
    override_fn_00562dd0 = lobby_picture;
""")
edit("runtime/mobile_tour.cpp", "void fn_004c34d0_orig(CPUState* c);\n",
     "".join("void fn_%s_orig(CPUState* c);\nextern void (*override_fn_%s)(CPUState* c);\n" % (a, a) for a in ("003fa59c", "00562dd0"))
     + "void fn_004c34d0_orig(CPUState* c);\n")

# ---- teste de shaders e resolucao dentro do jogo ----
_JV = _J  # LauncherActivity.java
edit(_M, "void android_main(android_app* state) {", r'''namespace guest { void gl_set_frame_hook(void (*hook)(uint64_t)); void gl_set_ssao(int mode); }

std::string g_live_file;

// boot = true: aplica tudo; durante o jogo so o que muda sem recompilar shader
void live_apply(bool boot) {
    std::map<std::string, float> v;
    { std::ifstream f(g_live_file); std::string k; float x; while (f >> k >> x) v[k] = x; }
    auto g = [&](const char* k, float d) { auto i = v.find(k); return i == v.end() ? d : i->second; };
    auto& c = guest::host_config();
    c.radial_blur = g("blur", 0) != 0;
    c.colour_grading = g("grading", 0) != 0;
    c.foliage = g("foliage", 0);
    c.light_debug = g("luz", 0);
    guest::gl_set_ssao((int)g("ssao", 0));
    if (!boot) return;
    c.ssao = (int)g("ssao", 0);
    c.render_scale = g("escala", 0.5f);
    c.aa_mode = g("aa", 0);
    c.fsr = g("fsr", 0) != 0;
    c.bloom = c.bloom_pc = g("bloom", 0) != 0;
    c.shadows = g("sombras", 0) != 0;
    c.sun_only = !c.shadows;
    c.sun_lit = c.port_shaders = g("luzport", 1) != 0;
    c.normal_maps = g("relevo", 0) != 0;
    c.haze = g("neblina", 0) != 0;
    c.pc_water = g("agua", 0) != 0;
}

void live_frame(uint64_t n) {
    static std::string last;
    if (n % 30) return;
    std::ifstream f(g_live_file);
    std::string now((std::istreambuf_iterator<char>(f)), std::istreambuf_iterator<char>());
    if (now == last) return;
    last = now;
    live_apply(false);
    fprintf(stderr, "[teste-vivo] frame %llu:\n%s", (unsigned long long)n, now.c_str());
}

void android_main(android_app* state) {''')
edit(_M, r'    fprintf(stderr, "OpenGL ES %d, %dx%d\n", g_es, cfg.width, cfg.height);', r'''    if (g_es != 2 && access((base + "/livetest").c_str(), F_OK) == 0) {
        g_live_file = base + "/livetest.txt";
        live_apply(true);
        cfg.save_value = nullptr;  // o teste nao grava por cima das suas opcoes
        guest::gl_set_frame_hook(live_frame);
    }
    fprintf(stderr, "OpenGL ES %d, %dx%d\n", g_es, cfg.width, cfg.height);''')
_t = (root / _M).read_text()
(root / _M).write_text("#include <map>\n#include <fstream>\n#include <iterator>\n" + _t)

edit(_JV, "if (focus) immersive();  // volta a esconder depois de um dialogo ou de um deslize\n        }\n", r'''if (focus) immersive();  // volta a esconder depois de um dialogo ou de um deslize
            if (focus && panel == null && new java.io.File(getExternalFilesDir(null), "livetest").exists()) testPanel();
        }

        private android.widget.PopupWindow panel;
        // {chave, nome, precisa reabrir, valores...}; o primeiro valor e o minimo
        private static final String[][] TESTS = {
            {"blur", "Borrão", "0", "0", "1"}, {"grading", "Correção de cor", "0", "0", "1"},
            {"foliage", "Vegetação", "0", "0", "1"}, {"luz", "Luz: 0 normal, 23 sem sol, 11 sem neblina", "0", "0", "23", "11"},
            {"ssao", "Oclusão (AO)", "0", "0", "1"}, {"escala", "Resolução", "1", "0.5", "0.6", "0.7", "0.9", "0.3", "0.4"},
            {"aa", "Anti-aliasing (1 FXAA, 5 TAA)", "1", "0", "1", "5"}, {"fsr", "FSR", "1", "0", "1"},
            {"bloom", "Bloom", "1", "0", "1"}, {"sombras", "Sombras", "1", "0", "1"},
            {"luzport", "Luz do port", "1", "1", "0"}, {"relevo", "Relevo", "1", "0", "1"},
            {"neblina", "Neblina", "1", "0", "1"}, {"agua", "Água PC", "1", "0", "1"},
        };

        private void testPanel() {
            final java.io.File file = new java.io.File(getExternalFilesDir(null), "livetest.txt");
            final java.util.Properties p = new java.util.Properties();
            try (java.io.FileReader r = new java.io.FileReader(file)) { p.load(r); } catch (Exception e) { /* primeira vez */ }
            final android.widget.LinearLayout list = new android.widget.LinearLayout(this);
            list.setOrientation(android.widget.LinearLayout.VERTICAL);
            for (final String[] t : TESTS) {
                final android.widget.Button b = new android.widget.Button(this);
                final String name = t[1] + (t[2].equals("1") ? " (reabrir)" : "") + ": ";
                b.setAllCaps(false);
                b.setText(name + p.getProperty(t[0], t[3]));
                b.setOnClickListener(x -> {
                    String cur = p.getProperty(t[0], t[3]);
                    int i = 3;
                    while (i < t.length && !t[i].equals(cur)) i++;
                    String next = t[i + 1 >= t.length ? 3 : i + 1];
                    p.setProperty(t[0], next);
                    b.setText(name + next);
                    try (java.io.FileWriter w = new java.io.FileWriter(file)) {
                        for (String k : p.stringPropertyNames()) w.write(k + " " + p.getProperty(k) + "\n");
                    } catch (Exception e) { android.util.Log.e("saart", "livetest", e); }
                });
                list.addView(b);
            }
            final android.widget.ScrollView scroll = new android.widget.ScrollView(this);
            scroll.addView(list);
            scroll.setBackgroundColor(0xC0000000);
            scroll.setVisibility(android.view.View.GONE);
            android.widget.Button open = new android.widget.Button(this);
            open.setText("TESTE");
            android.widget.LinearLayout root = new android.widget.LinearLayout(this);
            root.setOrientation(android.widget.LinearLayout.VERTICAL);
            root.addView(open);
            root.addView(scroll);
            panel = new android.widget.PopupWindow(root, -2, -2, false);
            open.setOnClickListener(x -> {
                boolean show = scroll.getVisibility() != android.view.View.VISIBLE;
                scroll.setVisibility(show ? android.view.View.VISIBLE : android.view.View.GONE);
                panel.update(-2, show ? getWindow().getDecorView().getHeight() * 4 / 5 : -2);
            });
            panel.showAtLocation(getWindow().getDecorView(), android.view.Gravity.TOP | android.view.Gravity.RIGHT, 0, 0);
        }
''')
edit(_JV, 'toggle(box, t("Mostrar FPS", "Show FPS"), "showfps");', 'toggle(box, t("Mostrar FPS", "Show FPS"), "showfps");\n        toggle(box, t("Testar shaders e resolução no jogo", "In-game shader and resolution test"), "livetest");')

# ---- luz leve (modos de otimizacao) + pagina de graficos no launcher ----
edit("runtime/host_config.h", "    bool port_shaders = true;\n", "    bool port_shaders = true;\n    bool lite_light = false;  // sol + ceu + GI por vertice, sem lampadas nem normal map\n    float lite_gain = 1.0f;  // intensidade da luz leve\n")

_LITE = r'''varying mediump vec3 saart_vs;
varying mediump float saart_vg;
varying mediump float saart_zv;
lowp vec4 saart_lmf(lowp vec4 v) {
  saart_lm = v.xyz;
  if (saart_sun.w < 0.5) return v;
  if (saart_sun.w > 2.5) { saart_sf = 0.0; return v; }
  if (saart_sun.w > 1.5) { saart_sf = saart_sun.x * smoothstep(0.2, 0.45, max(v.r, max(v.g, v.b))); return v; }
  mediump float m = max(v.r, max(v.g, v.b));
  mediump vec3 s = saart_vs * smoothstep(0.1, 0.45, m);
  mediump vec3 sky = saart_sky * saart_vg;
  if (saart_aoc > 0.0) { mediump float ref = max(max(saart_sky.r, max(saart_sky.g, saart_sky.b)), 0.15); sky *= mix(1.0, clamp((m - 0.098) / (ref - 0.098), 0.0, 1.0), saart_aoc); }
  mediump vec3 l = sky + s;
  if (saart_lit.r + saart_lit.g + saart_lit.b > 0.0) l = min(l, saart_lit) + max(l - saart_lit, vec3(0.0)) * 0.3;
  mediump float top = max(saart_lit.r, max(saart_lit.g, saart_lit.b));
  if (top > 0.6) { mediump float k = 0.6 / top; l *= k; s *= k; }
  if (saart_sun.w > 1.001) { mediump float ow = smoothstep(saart_sun.w - 1.0, saart_sun.w - 0.85, m); l = mix(v.rgb * (saart_bake > 0.0 ? saart_bake : 1.0), l, ow); s *= ow; }
  if (saart_zv > 0.01) { l = v.rgb * saart_zv; s = vec3(0.0); }
  saart_sf = dot(s, vec3(0.3, 0.59, 0.11)) / max(dot(l, vec3(0.3, 0.59, 0.11)), 0.001);
  return vec4(min(l * SAART_GANHO, vec3(1.9)), v.a);
}
'''
_A = '    if (out.find("GL_OES_standard_derivatives") == std::string::npos) {\n        size_t ver'
edit(GL, _A, '''    if (host_config().lite_light) {
        const std::string tail = "  return vec4(min(l, vec3(1.9)), v.a);\\n}\\n";
        const size_t a = out.find("lowp vec4 saart_lmf(lowp vec4 v) {\\n"), b = out.find(tail);
        if (a != std::string::npos && b != std::string::npos && a < b)
            out.replace(a, b + tail.size() - a, R"LITE(''' + _LITE + ''')LITE");
        const size_t gn = out.find("SAART_GANHO");
        if (gn != std::string::npos) out.replace(gn, 11, std::to_string(host_config().lite_gain));
    }
''' + _A)
edit(GL, "std::string patch_kart_lights_fs(const std::string& src) {\n",
     "std::string patch_kart_lights_fs(const std::string& src) {\n    if (std::smatch a; host_config().lite_light && !rx_search(src, a, kAmbientLit) && !rx_search(src, a, kAmbientFirst) && !rx_search(src, a, kAmbientOnly)) return \"\";\n")

# luz por vertice
edit(GL, "                      (facecam && out.find(\"uniform mediump float saart_sfx;\") == std::string::npos ? \"uniform mediump float saart_sfx;\\n\" : \"\"));\n",
     "                      (facecam && out.find(\"uniform mediump float saart_sfx;\") == std::string::npos ? \"uniform mediump float saart_sfx;\\n\" : \"\"));\n" + r'''    if (host_config().lite_light) {
        const bool gi = out.find("saart_gion") == std::string::npos;
        std::string body = "mediump float saart_n2 = dot(saart_wn, saart_wn);\n  highp vec3 saart_nn = saart_n2 > 1e-4 ? saart_wn * inversesqrt(saart_n2) : vec3(0.0, 1.0, 0.0);\n"
            "  saart_vs = saart_sun.xyz * (saart_n2 > 1e-4 ? max(dot(saart_nn, saart_sund), 0.0) : 0.7);\n  saart_vg = 1.0;\n";
        if (gi) body += "  if (saart_gion > 0.5 && saart_gidim.w != 0.0) saart_vg = saart_gie(saart_wp, saart_nn);\n";
        body += "  saart_zv = 0.0;\n  for (int i = 0; i < 6; i++) {\n    if (float(i) >= saart_zn) break;\n"
            "    if (all(greaterThanEqual(saart_wp, saart_zmin[i].xyz)) && all(lessThanEqual(saart_wp, saart_zmax[i].xyz))) { saart_zv = max(saart_zmin[i].w, 0.0); break; }\n  }\n  ";
        out.insert(out.rfind("gl_Position ="), body);
        out.insert(out.rfind("void main ()"), std::string(gi ? kGiDecl : "") +
            "uniform mediump vec4 saart_sun;\nuniform highp vec3 saart_sund;\nuniform highp vec4 saart_zmin[6];\nuniform highp vec4 saart_zmax[6];\nuniform mediump float saart_zn;\n"
            "varying mediump vec3 saart_vs;\nvarying mediump float saart_vg;\nvarying mediump float saart_zv;\n");
    }
''')
# brilho: o do jogo, por vertice, so com a forca reduzida (uma multiplicacao)
edit(GL, "std::string patch_specular_vs(const std::string& src) {\n    if (!host_config().dbg_glint) return \"\";\n",
     "std::string patch_specular_vs(const std::string& src) {\n    if (!host_config().dbg_glint || host_config().lite_light) return \"\";\n")
edit(GL, "    if (src.find(\"varying mediump vec3 \" + m[1].str() + \";\") == std::string::npos) return \"\";\n",
     "    if (src.find(\"varying mediump vec3 \" + m[1].str() + \";\") == std::string::npos) return \"\";\n" + r'''    if (host_config().lite_light)
        return src.substr(0, (size_t)m.position(0)) + m[1].str() + " * 0.25 * " + factor + ")" + src.substr((size_t)(m.position(0) + m.length(0)));
''')
# reflexo: o do jogo, sem patch
edit(GL, "std::string patch_paint_reflect_fs(const std::string& src) {\n",
     "std::string patch_paint_reflect_fs(const std::string& src) {\n    if (host_config().lite_light) return \"\";\n")

# modos de otimizacao: com SASRT+ usam a luz leve
edit(_M, "        cfg.sun_lit = cfg.sun_only = cfg.port_shaders = sasrt;\n        if (sasrt) cfg.dbg_track_specular = true;\n",
     "        cfg.sun_lit = cfg.sun_only = cfg.port_shaders = cfg.lite_light = sasrt;\n        if (sasrt) cfg.normal_maps = cfg.haze = cfg.dbg_live_lights = cfg.dbg_track_specular = false, cfg.kart_sun = 0.0f, cfg.dbg_glint = true, cfg.paint_reflect = 1.0f;\n")

# graphics.txt (pagina Graficos) vale por cima de tudo
_P = r'    fprintf(stderr, "OpenGL ES %d, %dx%d\n", g_es, cfg.width, cfg.height);'
edit(_M, _P, r'''    if (std::ifstream gf{base + "/graphics.txt"}; gf && g_live_file.empty()) {
        std::map<std::string, float> v;
        { std::string k; float x; while (gf >> k >> x) v[k] = x; }
        auto g = [&](const char* k, float d) { auto i = v.find(k); return i == v.end() ? d : i->second; };
        const bool es3 = g_es != 2, sasrt = !cfg.addon_file.empty();
        const int luz = sasrt && (int)g("luz", 1) < 1 ? 1 : (int)g("luz", 1), sombra = es3 ? (int)g("sombras", 0) : 0, ao = es3 ? (int)g("ao", 0) : 0;
        cfg.render_scale = g("escala", 0.7f);
        cfg.race_fps = g("fps", 60);
        cfg.sun_lit = cfg.port_shaders = sasrt && luz > 0;
        cfg.lite_light = luz == 1;
        cfg.lite_gain = g("forca", 1.0f);
        cfg.shadows = sasrt && luz == 2 && sombra > 0;
        cfg.sun_only = cfg.sun_lit && !cfg.shadows;
        cfg.shadow_quality = (float)(sombra > 0 ? sombra : 1);
        cfg.ssao = ao > 0; cfg.ao_quarter = ao == 1;
        cfg.aa_mode = es3 ? g("aa", 1) : 0.0f;
        cfg.fsr = es3 && g("fsr", 0) != 0;
        cfg.render_mp_cap = g("mp", cfg.render_mp_cap);
        cfg.fov_scale = g("fov", cfg.fov_scale);
        cfg.gpu_profile = (int)g("perfil", (float)cfg.gpu_profile);
        const int aniso = (int)g("aniso", (float)cfg.aniso_force);
        cfg.aniso = aniso, cfg.aniso_force = aniso > 1 ? aniso : 0;
        cfg.colour_grading = es3 && g("grading", cfg.colour_grading ? 1.0f : 0.0f) != 0;
        cfg.bloom = es3 && g("bloom", 0) != 0; cfg.bloom_pc = cfg.bloom != 0;
        cfg.radial_blur = es3 && g("blur", 0) != 0;
        const bool full = es3 && sasrt && luz == 2;
        cfg.normal_maps = full && g("relevo", 0) != 0;
        cfg.haze = full && g("neblina", 0) != 0;
        cfg.pc_water = es3 && g("agua", 0) != 0;
        cfg.contact_shade = cfg.dbg_live_lights = cfg.dbg_track_specular = full;
        cfg.dbg_glint = cfg.sun_lit;
        cfg.paint_reflect = cfg.lite_light ? 1.0f : 2.0f;
        cfg.kart_sun = full ? 0.3f : 0.0f;
        cfg.foliage = g("vegetacao", 1);
        cfg.hdr = full ? 1 : 0;  // a luz PC passa de 1: precisa do alvo HDR (como no iOS)
        cfg.save_value = nullptr;  // quem manda e a pagina do launcher
        fprintf(stderr, "[graficos] graphics.txt aplicado (luz %d, escala %.2f)\n", luz, cfg.render_scale);
    }
''' + _P)

edit(_J, '        toggle(box, t("Sem efeitos gráficos',
     '        Button gfx = new Button(this);\n        gfx.setText(t("Gráficos", "Graphics"));\n        gfx.setOnClickListener(v -> graphics());\n        box.addView(gfx);\n        toggle(box, t("Sem efeitos gráficos')

edit(_J, '    static int rotation(Activity a) {', r'''    // {chave, nome pt, nome en, "valor:rotulo|..."}
    static final String[][] GFX = {
        {"escala", "Resolução", "Resolution", "0.3:30%|0.4:40%|0.5:50%|0.6:60%|0.7:70%|0.85:85%|1:100%"},
        {"mp", "Limite de pixels", "Pixel cap", "0.4:0.4 MP|0.65:0.65 MP|0.9:0.9 MP|1.2:1.2 MP|1.8:1.8 MP|2.2:2.2 MP|0:Off"},
        {"fps", "FPS", "FPS", "30:30|40:40|60:60"},
        {"fov", "Campo de visão", "Field of view", "1:1.0x|1.1:1.1x|1.2:1.2x|1.3:1.3x"},
        {"perfil", "Perfil de GPU do jogo", "Game GPU profile", "0:0|1:1|2:2|3:3|4:4"},
        {"aniso", "Filtro anisotrópico", "Anisotropic filtering", "1:Off|2:2x|4:4x|8:8x|16:16x"},
        {"vegetacao", "Vegetação", "Foliage", "0:Off|1:On"},
        {"luz", "Iluminação (SASRT+)", "Lighting (SASRT+)", "1:Leve / Light|2:PC"},
        {"forca", "Intensidade da luz leve", "Light strength", "0.55:55%|0.7:70%|0.85:85%|1:100%"},
        {"sombras", "Sombras (só luz PC)", "Shadows (PC light only)", "0:Off|1:1|2:2|3:3"},
        {"ao", "Oclusão (AO)", "Ambient occlusion", "0:Off|1:1|2:2"},
        {"relevo", "Relevo (só luz PC)", "Normal maps (PC light only)", "0:Off|1:On"},
        {"neblina", "Neblina (só luz PC)", "Haze (PC light only)", "0:Off|1:On"},
        {"aa", "Anti-aliasing", "Anti-aliasing", "0:Off|1:FXAA|5:TAA"},
        {"fsr", "FSR (ampliação)", "FSR upscaling", "0:Off|1:On"},
        {"bloom", "Brilho (bloom)", "Bloom", "0:Off|1:On"},
        {"blur", "Borrão de velocidade", "Radial blur", "0:Off|1:On"},
        {"grading", "Correção de cor", "Color grading", "0:Off|1:On"},
        {"agua", "Água do PC", "PC water", "0:Off|1:On"},
    };
    // {nome pt, nome en, valores na ordem de GFX}; os 5 primeiros sao niveis, o resto aparelhos
    static final String[][] PRESETS = {
        {"Mínimo", "Minimum", "1 0.4 30 1 1 1 0 1 1 0 0 0 0 0 0 0 0 0 0"},
        {"Baixo", "Low", "1 0.65 30 1.1 1 1 0 1 1 0 0 0 0 0 0 0 0 1 0"},
        {"Médio", "Medium", "1 0.9 60 1.1 2 2 1 1 1 0 0 0 0 1 0 0 0 1 0"},
        {"Alto", "High", "1 1.8 60 1.3 3 4 1 2 1 1 1 1 0 1 0 1 0 1 1"},
        {"Máximo", "Maximum", "1 0 60 1.3 4 16 1 2 1 3 2 1 1 5 0 1 1 1 1"},
        {"Adreno forte: SD 8 Gen 2 (740)", "Adreno high-end: SD 8 Gen 2 (740)", "1 2.2 60 1.3 4 8 1 2 1 2 1 1 1 5 0 1 0 1 1"},
        {"Adreno médio: SD 778G (642L)", "Adreno mid-range: SD 778G (642L)", "1 0.9 60 1.1 2 4 1 1 1 0 0 0 0 1 0 0 0 1 0"},
        {"Adreno fraco: SD 680 / A05s (610)", "Adreno low-end: SD 680 / A05s (610)", "1 0.9 30 1.1 1 2 1 1 1 0 0 0 0 0 0 0 0 1 0"},
        {"Mali forte: Dimensity 9300 (G720 MC12)", "Mali high-end: Dimensity 9300 (G720 MC12)", "1 2.2 60 1.3 4 8 1 2 1 3 2 1 1 5 0 1 0 1 1"},
        {"Mali médio: Dimensity 1080 (G68 MC4)", "Mali mid-range: Dimensity 1080 (G68 MC4)", "1 0.9 60 1.1 2 2 1 1 1 0 0 0 0 0 0 0 0 1 0"},
        {"Mali fraco: Helio G85 (G52 MC2)", "Mali low-end: Helio G85 (G52 MC2)", "1 0.4 30 1 0 1 0 1 1 0 0 0 0 0 0 0 0 0 0"},
        {"PowerVR forte: Tensor G5 (DXT-48-1536)", "PowerVR high-end: Tensor G5 (DXT-48-1536)", "1 1.8 60 1.2 4 8 1 2 1 1 1 1 0 1 0 1 0 1 1"},
        {"PowerVR médio: Dimensity 930 (BXM-8-256)", "PowerVR mid-range: Dimensity 930 (BXM-8-256)", "1 0.65 30 1.1 1 2 0 1 1 0 0 0 0 0 0 0 0 1 0"},
        {"PowerVR fraco: Helio G35 (GE8320)", "PowerVR low-end: Helio G35 (GE8320)", "1 0.4 30 1 0 1 0 1 0.85 0 0 0 0 0 0 0 0 0 0"},
    };
    // {primeira chave da secao, nome pt, nome en}
    static final String[][] SECTIONS = {
        {"escala", "Tela e desempenho", "Screen and performance"}, {"perfil", "Geometria e texturas", "Geometry and textures"},
        {"luz", "Iluminação e sombras", "Lighting and shadows"}, {"aa", "Efeitos", "Effects"},
    };

    void header(LinearLayout list, String text) {
        TextView h = new TextView(this);
        h.setText(text);
        h.setTextSize(20);
        h.setTypeface(null, android.graphics.Typeface.BOLD);
        h.setPadding(0, 32, 0, 8);
        list.addView(h);
    }

    void graphics() {
        final File f = new File(getExternalFilesDir(null), "graphics.txt");
        final java.util.Properties p = new java.util.Properties();
        try (java.io.FileReader r = new java.io.FileReader(f)) { p.load(r); } catch (IOException e) { /* primeira vez */ }
        final android.app.Dialog d = new android.app.Dialog(this, android.R.style.Theme_DeviceDefault_NoActionBar);
        LinearLayout list = new LinearLayout(this);
        list.setOrientation(LinearLayout.VERTICAL);
        list.setPadding(48, 48, 48, 48);
        final android.widget.Spinner[] rows = new android.widget.Spinner[GFX.length];
        for (int k = 0; k < PRESETS.length; k++) {
            if (k == 0) header(list, t("Níveis", "Levels"));
            if (k == 5) header(list, t("Perfis de aparelho (ponto de partida)", "Device profiles (starting point)"));
            final String[] values = PRESETS[k][2].split(" ");
            Button b = new Button(this);
            b.setText(t(PRESETS[k][0], PRESETS[k][1]));
            b.setOnClickListener(v -> { for (int i = 0; i < rows.length; i++) pick(rows[i], GFX[i][3], values[i]); });
            list.addView(b);
        }
        for (int i = 0; i < GFX.length; i++) {
            for (String[] sec : SECTIONS) if (sec[0].equals(GFX[i][0])) header(list, t(sec[1], sec[2]));
            TextView label = new TextView(this);
            label.setText(t(GFX[i][1], GFX[i][2]));
            list.addView(label);
            String[] opts = GFX[i][3].split("\\|");
            String[] shown = new String[opts.length];
            for (int j = 0; j < opts.length; j++) shown[j] = opts[j].substring(opts[j].indexOf(':') + 1);
            rows[i] = new android.widget.Spinner(this);
            rows[i].setAdapter(new android.widget.ArrayAdapter<String>(this, android.R.layout.simple_spinner_dropdown_item, shown));
            pick(rows[i], GFX[i][3], p.getProperty(GFX[i][0], PRESETS[2][2].split(" ")[i]));
            list.addView(rows[i]);
        }
        Button save = new Button(this);
        save.setText(t("Salvar", "Save"));
        save.setOnClickListener(v -> {
            try (java.io.FileWriter w = new java.io.FileWriter(f)) {
                for (int i = 0; i < GFX.length; i++)
                    w.write(GFX[i][0] + " " + GFX[i][3].split("\\|")[rows[i].getSelectedItemPosition()].split(":")[0] + "\n");
                d.dismiss();
            } catch (IOException e) {
                status.setText(e.getMessage());
            }
        });
        list.addView(save);
        Button auto = new Button(this);
        auto.setText(t("Automático (usar menu do jogo)", "Automatic (use in-game menu)"));
        auto.setOnClickListener(v -> { f.delete(); d.dismiss(); });
        list.addView(auto);
        android.widget.ScrollView scroll = new android.widget.ScrollView(this);
        scroll.addView(list);
        d.setContentView(scroll);
        d.show();
    }

    static void pick(android.widget.Spinner s, String options, String value) {
        String[] o = options.split("\\|");
        for (int j = 0; j < o.length; j++)
            if (Float.parseFloat(o[j].split(":")[0]) == Float.parseFloat(value)) s.setSelection(j);
    }

    static int rotation(Activity a) {''')

# ---- proporcao da tela: cheia, 16:9 ou 4:3 ----
edit(_J, "immersive();  // antes de a janela existir, para o jogo ja nascer no tamanho final\n",
     "immersive();  // antes de a janela existir, para o jogo ja nascer no tamanho final\n            aspect();\n")
edit(_J, "        private void immersive() {", r'''        private void aspect() {
            int mode = readAspect(this);
            if (mode == 0) return;
            android.graphics.Point p = new android.graphics.Point();
            getWindowManager().getDefaultDisplay().getRealSize(p);
            int sw = Math.max(p.x, p.y), sh = Math.min(p.x, p.y);
            float r = mode == 1 ? 16f / 9f : 4f / 3f;
            int h = sh, w = Math.round(h * r);
            if (w > sw) { w = sw; h = Math.round(w / r); }
            getWindow().addFlags(WindowManager.LayoutParams.FLAG_DIM_BEHIND);
            WindowManager.LayoutParams lp = getWindow().getAttributes();
            lp.dimAmount = 1f;  // barras pretas
            lp.gravity = android.view.Gravity.CENTER;
            lp.width = w;
            lp.height = h;
            getWindow().setAttributes(lp);
        }

        private void immersive() {''')
edit(_J, '        box.addView(gfx);\n', '''        box.addView(gfx);
        final Button asp = new Button(this);
        final String[] shapes = {t("Tela: cheia", "Screen: fullscreen"), t("Tela: 16:9", "Screen: 16:9"), t("Tela: 4:3", "Screen: 4:3")};
        asp.setText(shapes[readAspect(this)]);
        asp.setOnClickListener(v -> {
            int next = (readAspect(this) + 1) % 3;
            try (java.io.FileWriter w = new java.io.FileWriter(new File(getExternalFilesDir(null), "aspect"))) {
                w.write(Integer.toString(next));
                asp.setText(shapes[next]);
            } catch (IOException e) {
                status.setText(e.getMessage());
            }
        });
        box.addView(asp);
''')
edit(_J, '    static int rotation(Activity a) {', '''    static int readAspect(Context c) {
        try (java.io.FileReader r = new java.io.FileReader(new File(c.getExternalFilesDir(null), "aspect"))) {
            int v = r.read() - '0';
            return v == 1 || v == 2 ? v : 0;
        } catch (IOException e) {
            return 0;
        }
    }

    static int rotation(Activity a) {''')

# ---- apagar o save (com confirmacao e copia) e restaurar ----
edit(_J, '        box.addView(imp);\n', r'''        box.addView(imp);
        Button del = new Button(this);
        del.setText(t("Apagar save", "Delete save"));
        del.setOnClickListener(v -> new android.app.AlertDialog.Builder(this)
                .setTitle(t("Apagar save?", "Delete save?"))
                .setMessage(t("Feche o jogo antes. O progresso será apagado; uma cópia fica guardada para restaurar.",
                              "Close the game first. Progress will be deleted; a copy is kept so you can restore it."))
                .setNegativeButton(t("Cancelar", "Cancel"), null)
                .setPositiveButton(t("Apagar", "Delete"), (d, w) -> deleteSave())
                .show());
        box.addView(del);
        Button undo = new Button(this);
        undo.setText(t("Restaurar save apagado", "Restore deleted save"));
        undo.setOnClickListener(v -> {
            File copy = new File(getExternalFilesDir(null), "save_deleted.zip");
            if (busy) return;
            if (!copy.isFile()) { refresh(t("Não há save apagado.", "No deleted save.")); return; }
            try {
                importSave(Uri.fromFile(copy));
                refresh(t("Save restaurado.", "Save restored."));
            } catch (IOException e) {
                refresh(t("Erro: ", "Error: ") + e.getMessage());
            }
        });
        box.addView(undo);
''')
edit(_J, '    File saveDir() {', r'''    /** Ha progresso no save? (as opcoes do port nao contam) */
    static boolean hasProgress(File dir) {
        File[] list = dir.listFiles();
        if (list != null) for (File f : list) {
            if (!isSave(f.getName()) || f.getName().equals("port_settings.txt")) continue;
            if (f.isFile() || hasProgress(f)) return true;
        }
        return false;
    }

    static void deleteProgress(File dir) throws IOException {
        File[] list = dir.listFiles();
        if (list != null) for (File f : list) {
            if (!isSave(f.getName()) || f.getName().equals("port_settings.txt")) continue;
            if (f.isDirectory()) { deleteProgress(f); f.delete(); }
            else if (!f.delete()) throw new IOException(f.getName());
        }
    }

    void deleteSave() {
        if (busy) return;
        if (!hasProgress(saveDir())) { refresh(t("Não há save para apagar.", "No save to delete.")); return; }
        try {
            // so apaga depois de a copia ter sido gravada
            writeSave(new FileOutputStream(new File(getExternalFilesDir(null), "save_deleted.zip")));
            deleteProgress(saveDir());
            refresh(t("Save apagado.", "Save deleted."));
        } catch (IOException e) {
            refresh(t("Erro: ", "Error: ") + e.getMessage());
        }
    }

    File saveDir() {''')

# ---- modo leve sem lampadas no chao (opcional): o laco some do shader na compilacao ----
edit("runtime/host_config.h", "    bool port_shaders = true;\n", "    bool port_shaders = true;\n    bool lite_lamps = true;\n")
edit(GL, "                sl = patch_kart_lights_fs(cur);\n", r'''                sl = patch_kart_lights_fs(cur);
                if (host_config().lite_light && !host_config().lite_lamps)
                    if (const size_t at = sl.find("a + saart_fl() + s;"); at != std::string::npos) sl.replace(at, 19, "a + s;");
''')

# ---- registro de FPS (opcional): acumula na memoria e grava uma linha a cada ~10 s ----
edit(_M, "void android_main(android_app* state) {", r'''std::string g_fps_file;

void frame_hook(uint64_t n) {
    using clock = std::chrono::steady_clock;
    static clock::time_point last;
    static std::vector<float> ms;
    static double total = 0, elapsed = 0;
    const auto now = clock::now();
    const float d = std::chrono::duration<float, std::milli>(now - last).count();
    last = now;
    if (d < 2000.0f) ms.push_back(d), total += d;  // pausas ficam de fora
    if (total >= 10000.0 && !ms.empty()) {
        elapsed += total / 1000.0;
        const size_t k = ms.size() * 99 / 100;
        std::nth_element(ms.begin(), ms.begin() + k, ms.end());
        const float worst = *std::max_element(ms.begin(), ms.end());
        if (FILE* f = fopen(g_fps_file.c_str(), "a")) {
            fprintf(f, "%.0f,%.1f,%.1f,%.0f\n", elapsed, ms.size() * 1000.0 / total, 1000.0f / ms[k], worst);
            fclose(f);
        }
        ms.clear(), total = 0;
    }
    if (!g_live_file.empty()) live_frame(n);
}

void android_main(android_app* state) {''')
edit(_M, _P, r'''    if (access((base + "/nolamps").c_str(), F_OK) == 0) cfg.lite_lamps = false;
    if (access((base + "/fpslog").c_str(), F_OK) == 0) {
        g_fps_file = base + "/fps.csv";
        struct stat st{};  // guarda as sessoes anteriores para comparar; recomeca acima de 256 KB
        const bool fresh = stat(g_fps_file.c_str(), &st) != 0 || st.st_size > 256 * 1024;
        if (FILE* f = fopen(g_fps_file.c_str(), fresh ? "w" : "a")) {
            fprintf(f, "# escala=%.2f limite_mp=%.2f fps=%.0f luz=%s aa=%.0f fsr=%d gles=%d angle=%d sem_lampadas=%d\n",
                    cfg.render_scale, cfg.render_mp_cap, cfg.race_fps,
                    !cfg.sun_lit ? "original" : cfg.lite_light ? "leve" : "pc", cfg.aa_mode, (int)(cfg.fsr != 0), g_es,
                    (int)(access((base + "/angle").c_str(), F_OK) == 0), (int)!cfg.lite_lamps);
            fputs("segundos,fps_medio,fps_1_baixo,pior_quadro_ms\n", f);
            fclose(f);
        }
        guest::gl_set_frame_hook(frame_hook);
    }
''' + _P)
_t = (root / _M).read_text()
if "#include <chrono>" not in _t:
    (root / _M).write_text("#include <algorithm>\n#include <chrono>\n#include <cstdio>\n#include <vector>\n" + _t)

# ---- as opcoes globais antigas viraram os niveis da pagina Graficos; deteccao de GPU ----
edit(_J, '        toggle(box, t("Sem efeitos gráficos (mais rápido)", "No graphics effects (faster)"), "compat");\n',
     r'''        migrateOldModes();
        toggle(box, t("Iluminação leve: sem lâmpadas no chão (teste)", "Light lighting: no floor lamps (test)"), "nolamps");
        toggle(box, t("Gravar FPS em arquivo", "Record FPS to file"), "fpslog");
        Button fps = new Button(this);
        fps.setText(t("Copiar registro de FPS", "Copy FPS record"));
        fps.setOnClickListener(v -> copyFile("fps.csv"));
        box.addView(fps);
''')
edit(_J, '        toggle(box, t("Modo leve (aparelhos fracos)", "Light mode (slow devices)"), "lite");\n', '')
edit(_J, 'log.setOnClickListener(v -> copyLog());', 'log.setOnClickListener(v -> copyFile("log.txt"));')
edit(_J, 'void copyLog() {', 'void copyFile(String name) {')
edit(_J, 'new File(getExternalFilesDir(null), "log.txt"), "r"', 'new File(getExternalFilesDir(null), name), "r"')
edit(_J, 't("Log copiado.", "Log copied.")', 't("Copiado.", "Copied.")')
edit(_J, '        prepareGame();\n        refresh(null);\n', '        prepareGame();\n        refresh(null);\n        offerProfile();\n')
edit(_J, '        list.addView(save);\n', r'''        list.addView(save);
        final int found = profileFor(gpuName());
        Button detect = new Button(this);
        detect.setText(t("Usar perfil da minha GPU: ", "Use my GPU's profile: ") + t(PRESETS[found][0], PRESETS[found][1]));
        detect.setOnClickListener(v -> {
            String[] values = PRESETS[found][2].split(" ");
            for (int i = 0; i < rows.length; i++) pick(rows[i], GFX[i][3], values[i]);
        });
        list.addView(detect, 0);
''')
edit(_J, '    void graphics() {', r'''    /** GL_RENDERER do driver do aparelho, num contexto fora da tela. */
    static String gpuName() {
        android.opengl.EGLDisplay d = android.opengl.EGL14.eglGetDisplay(android.opengl.EGL14.EGL_DEFAULT_DISPLAY);
        int[] version = new int[2], n = new int[1];
        if (!android.opengl.EGL14.eglInitialize(d, version, 0, version, 1)) return "";
        android.opengl.EGLConfig[] c = new android.opengl.EGLConfig[1];
        int[] want = {android.opengl.EGL14.EGL_RENDERABLE_TYPE, android.opengl.EGL14.EGL_OPENGL_ES2_BIT,
                android.opengl.EGL14.EGL_SURFACE_TYPE, android.opengl.EGL14.EGL_PBUFFER_BIT, android.opengl.EGL14.EGL_NONE};
        if (!android.opengl.EGL14.eglChooseConfig(d, want, 0, c, 0, 1, n, 0) || n[0] == 0) return "";
        android.opengl.EGLContext ctx = android.opengl.EGL14.eglCreateContext(d, c[0], android.opengl.EGL14.EGL_NO_CONTEXT,
                new int[]{android.opengl.EGL14.EGL_CONTEXT_CLIENT_VERSION, 2, android.opengl.EGL14.EGL_NONE}, 0);
        android.opengl.EGLSurface s = android.opengl.EGL14.eglCreatePbufferSurface(d, c[0],
                new int[]{android.opengl.EGL14.EGL_WIDTH, 1, android.opengl.EGL14.EGL_HEIGHT, 1, android.opengl.EGL14.EGL_NONE}, 0);
        String name = null;
        if (android.opengl.EGL14.eglMakeCurrent(d, s, s, ctx))
            name = android.opengl.GLES20.glGetString(android.opengl.GLES20.GL_RENDERER);
        android.opengl.EGL14.eglMakeCurrent(d, android.opengl.EGL14.EGL_NO_SURFACE, android.opengl.EGL14.EGL_NO_SURFACE, android.opengl.EGL14.EGL_NO_CONTEXT);
        android.opengl.EGL14.eglDestroySurface(d, s);
        android.opengl.EGL14.eglDestroyContext(d, ctx);
        return name == null ? "" : name;
    }

    /** Indice em PRESETS; GPU desconhecida = Medio. */
    static int profileFor(String gpu) {
        java.util.regex.Matcher m = java.util.regex.Pattern.compile("Adreno\\D*(\\d{3})").matcher(gpu);
        if (m.find()) {
            int n = Integer.parseInt(m.group(1));
            return n >= 730 ? 5 : n >= 640 ? 6 : 7;
        }
        if (gpu.contains("Mali") || gpu.contains("Immortalis"))
            return gpu.matches(".*(Immortalis|G7[1-9]\\d|G9\\d\\d|G1-).*") ? 8 : gpu.matches(".*(G57|G68|G6\\d\\d|G7[6-8]).*") ? 9 : 10;
        if (gpu.contains("PowerVR") || gpu.contains("IMG"))
            return gpu.matches(".*(DXT|CXT).*") ? 11 : gpu.matches(".*(BXM|BXE).*") ? 12 : 13;
        return 2;
    }

    void writePreset(int k) {
        String[] values = PRESETS[k][2].split(" ");
        try (java.io.FileWriter w = new java.io.FileWriter(new File(getExternalFilesDir(null), "graphics.txt"))) {
            for (int i = 0; i < GFX.length; i++) w.write(GFX[i][0] + " " + values[i] + "\n");
        } catch (IOException e) {
            status.setText(e.getMessage());
        }
    }

    /** "Modo leve" e "Sem efeitos" marcados antes viram Minimo e Baixo. */
    void migrateOldModes() {
        File dir = getExternalFilesDir(null), lite = new File(dir, "lite"), compat = new File(dir, "compat");
        if ((lite.exists() || compat.exists()) && !new File(dir, "graphics.txt").exists()) writePreset(lite.exists() ? 0 : 1);
        lite.delete();
        compat.delete();
    }

    /** Uma vez so, e nunca por cima de uma configuracao salva. */
    void offerProfile() {
        File dir = getExternalFilesDir(null), asked = new File(dir, "gpu_asked");
        if (asked.exists() || new File(dir, "graphics.txt").exists()) return;
        String gpu = gpuName();
        final int k = profileFor(gpu);
        try { asked.createNewFile(); } catch (IOException e) { return; }
        new android.app.AlertDialog.Builder(this)
                .setTitle("GPU: " + gpu)
                .setMessage(t("Aplicar o perfil ", "Apply the profile ") + t(PRESETS[k][0], PRESETS[k][1]) + "?")
                .setNegativeButton(t("Agora não", "Not now"), null)
                .setPositiveButton(t("Aplicar", "Apply"), (d, w) -> writePreset(k))
                .show();
    }

    void graphics() {''')

# ---- foto de perfil: escolher no launcher, com recorte quadrado (grava avatar.png 256x256) ----
edit(_J, '        box.addView(status);\n', r'''        box.addView(status);
        final android.widget.ImageView face = new android.widget.ImageView(this);
        photo = face;
        int side = (int) (96 * getResources().getDisplayMetrics().density);
        box.addView(face, new LinearLayout.LayoutParams(side, side));
        showPhoto();
        Button pickFace = new Button(this);
        pickFace.setText(t("Foto de perfil", "Profile photo"));
        pickFace.setOnClickListener(v -> {
            Intent in = new Intent(Intent.ACTION_OPEN_DOCUMENT);
            in.addCategory(Intent.CATEGORY_OPENABLE);
            in.setType("image/*");
            startActivityForResult(in, PHOTO);
        });
        box.addView(pickFace);
        Button noFace = new Button(this);
        noFace.setText(t("Remover foto", "Remove photo"));
        noFace.setOnClickListener(v -> { avatar().delete(); showPhoto(); });
        box.addView(noFace);
''')
edit(_J, '    @Override protected void onActivityResult(int code, int result, Intent data) {\n',
     r'''    @Override protected void onActivityResult(int code, int result, Intent data) {
        if (code == PHOTO) {
            if (result == RESULT_OK && data != null && data.getData() != null) loadPhoto(data.getData());
            return;
        }
''')
edit(_J, '    static int rotation(Activity a) {', r'''    static final int PHOTO = 8, PHOTO_SIZE = 256;
    android.widget.ImageView photo;

    File avatar() { return new File(getExternalFilesDir(null), "avatar.png"); }

    void showPhoto() {
        photo.setImageBitmap(android.graphics.BitmapFactory.decodeFile(avatar().getPath()));
        photo.setVisibility(avatar().isFile() ? android.view.View.VISIBLE : android.view.View.GONE);
    }

    static Bitmap turn(Bitmap b, int degrees) {
        if (degrees == 0) return b;
        android.graphics.Matrix m = new android.graphics.Matrix();
        m.postRotate(degrees);
        return Bitmap.createBitmap(b, 0, 0, b.getWidth(), b.getHeight(), m, true);
    }

    /** Le a imagem reduzida (ate 1024 px) e ja na orientacao da camera. */
    Bitmap readImage(Uri uri) throws IOException {
        android.graphics.BitmapFactory.Options o = new android.graphics.BitmapFactory.Options();
        o.inJustDecodeBounds = true;
        try (InputStream in = getContentResolver().openInputStream(uri)) {
            android.graphics.BitmapFactory.decodeStream(in, null, o);
        }
        o.inSampleSize = 1;
        while (Math.max(o.outWidth, o.outHeight) / o.inSampleSize > 1024) o.inSampleSize *= 2;
        o.inJustDecodeBounds = false;
        Bitmap b;
        try (InputStream in = getContentResolver().openInputStream(uri)) {
            b = android.graphics.BitmapFactory.decodeStream(in, null, o);
        }
        if (b == null) throw new IOException(t("imagem não reconhecida", "unknown image format"));
        if (Build.VERSION.SDK_INT >= 24) try (InputStream in = getContentResolver().openInputStream(uri)) {
            int e = new android.media.ExifInterface(in).getAttributeInt(android.media.ExifInterface.TAG_ORIENTATION, 1);
            b = turn(b, e == 3 ? 180 : e == 6 ? 90 : e == 8 ? 270 : 0);
        } catch (IOException e) { /* sem EXIF */ }
        return b;
    }

    void loadPhoto(Uri uri) {
        new Thread(() -> {
            try {
                final Bitmap b = readImage(uri);
                runOnUiThread(() -> {
                    if (isFinishing()) return;
                    if (b.getWidth() == b.getHeight()) savePhoto(Bitmap.createScaledBitmap(b, PHOTO_SIZE, PHOTO_SIZE, true));
                    else cropPhoto(b);
                });
            } catch (Exception | OutOfMemoryError e) {
                runOnUiThread(() -> refresh(t("Erro: ", "Error: ") + e.getMessage()));
            }
        }).start();
    }

    void savePhoto(Bitmap b) {
        try (OutputStream o = new FileOutputStream(avatar())) {
            b.compress(Bitmap.CompressFormat.PNG, 100, o);
        } catch (IOException e) {
            refresh(t("Erro: ", "Error: ") + e.getMessage());
        }
        showPhoto();
    }

    /** Arraste para mover e use dois dedos para aproximar; o quadrado e o que fica. */
    static final class Crop extends android.view.View {
        Bitmap image;
        float scale, x, y, side, left, top, lastX, lastY, lastSpan;
        final Paint paint = new Paint(Paint.FILTER_BITMAP_FLAG | Paint.ANTI_ALIAS_FLAG);

        Crop(Context c, Bitmap b) { super(c); image = b; }

        float minScale() { return side / Math.min(image.getWidth(), image.getHeight()); }

        void reset() {
            side = Math.min(getWidth(), getHeight()) * 0.9f;
            left = (getWidth() - side) / 2;
            top = (getHeight() - side) / 2;
            scale = minScale();
            x = (getWidth() - image.getWidth() * scale) / 2;
            y = (getHeight() - image.getHeight() * scale) / 2;
            invalidate();
        }

        /** A imagem sempre cobre o quadrado inteiro. */
        void clamp() {
            x = Math.min(left, Math.max(left + side - image.getWidth() * scale, x));
            y = Math.min(top, Math.max(top + side - image.getHeight() * scale, y));
        }

        @Override protected void onSizeChanged(int w, int h, int oldW, int oldH) { reset(); }

        void draw(Canvas c, float dx, float dy, float k) {
            android.graphics.Matrix m = new android.graphics.Matrix();
            m.setScale(scale * k, scale * k);
            m.postTranslate(dx, dy);
            c.drawBitmap(image, m, paint);
        }

        @Override protected void onDraw(Canvas c) {
            draw(c, x, y, 1);
            Paint shade = new Paint();
            shade.setColor(0xB0000000);
            c.drawRect(0, 0, getWidth(), top, shade);
            c.drawRect(0, top + side, getWidth(), getHeight(), shade);
            c.drawRect(0, top, left, top + side, shade);
            c.drawRect(left + side, top, getWidth(), top + side, shade);
            shade.setColor(0xFFFFFFFF);
            shade.setStyle(Paint.Style.STROKE);
            shade.setStrokeWidth(4);
            c.drawRect(left, top, left + side, top + side, shade);
        }

        @Override public boolean onTouchEvent(android.view.MotionEvent e) {
            int act = e.getActionMasked(), n = e.getPointerCount();
            float cx = 0, cy = 0, span = 0;
            for (int i = 0; i < n; i++) { cx += e.getX(i) / n; cy += e.getY(i) / n; }
            for (int i = 0; i < n; i++) span += (float) Math.hypot(e.getX(i) - cx, e.getY(i) - cy) / n;
            if (act == android.view.MotionEvent.ACTION_MOVE) {
                if (n > 1 && lastSpan > 10) {
                    float next = Math.max(minScale(), Math.min(minScale() * 8, scale * span / lastSpan));
                    x = cx - (cx - x) * next / scale;
                    y = cy - (cy - y) * next / scale;
                    scale = next;
                }
                x += cx - lastX;
                y += cy - lastY;
                clamp();
                invalidate();
            } else if (act == android.view.MotionEvent.ACTION_POINTER_UP) {
                // o dedo que saiu nao conta no proximo movimento
                cx = 0; cy = 0; span = 0;
                for (int i = 0; i < n; i++) if (i != e.getActionIndex()) { cx += e.getX(i) / (n - 1); cy += e.getY(i) / (n - 1); }
                for (int i = 0; i < n; i++) if (i != e.getActionIndex()) span += (float) Math.hypot(e.getX(i) - cx, e.getY(i) - cy) / (n - 1);
            }
            lastX = cx; lastY = cy; lastSpan = span;
            return true;
        }

        Bitmap result() {
            Bitmap out = Bitmap.createBitmap(PHOTO_SIZE, PHOTO_SIZE, Bitmap.Config.ARGB_8888);
            float k = PHOTO_SIZE / side;
            draw(new Canvas(out), (x - left) * k, (y - top) * k, k);
            return out;
        }
    }

    void cropPhoto(Bitmap b) {
        final android.app.Dialog d = new android.app.Dialog(this, android.R.style.Theme_DeviceDefault_NoActionBar);
        final Crop crop = new Crop(this, b);
        LinearLayout all = new LinearLayout(this), row = new LinearLayout(this);
        all.setOrientation(LinearLayout.VERTICAL);
        all.addView(crop, new LinearLayout.LayoutParams(-1, 0, 1));
        String[] names = {t("Cancelar", "Cancel"), t("Girar", "Rotate"), t("Salvar", "Save")};
        for (int i = 0; i < names.length; i++) {
            final int what = i;
            Button button = new Button(this);
            button.setText(names[i]);
            button.setOnClickListener(v -> {
                if (what == 1) { crop.image = turn(crop.image, 90); crop.reset(); return; }
                if (what == 2) savePhoto(crop.result());
                d.dismiss();
            });
            row.addView(button, new LinearLayout.LayoutParams(0, -2, 1));
        }
        all.addView(row);
        d.setContentView(all);
        d.show();
    }

    static int rotation(Activity a) {''')

# o "Modo leve" virou o nivel Minimo em Graficos: tira a caixa antiga do menu
_s = (root / _J).read_text(encoding="utf-8")
_old = '        toggle(box, t("Modo leve (aparelhos fracos)", "Light mode (slow devices)"), "lite");\n'
assert _s.count(_old) == 1, "caixa do modo leve"
(root / _J).write_text(_s.replace(_old, ""), encoding="utf-8")

# ---- foto no cartao de licenca: o jogo ja pede a foto ao Java (SumoUser_Platform::CreateProfilePicture) ----
# Responde GetProfilePictureInformation / GetProfilePicture com o avatar.rgba (256x256) gravado pelo launcher.
_JNI = "runtime/android/jni.cpp"
edit(_JNI, '    if (n == "getOwnerName") return new_string("Player");\n',
     r'''    if (n == "getOwnerName") return new_string("Player");
    if (n == "GetProfilePictureInformation" || n == "GetProfilePicture") {
        static uint32_t bmp = 0;  // um so bitmap, relido do arquivo a cada pedido
        const char* path = std::getenv("SAART_AVATAR");
        std::vector<char> raw(256 * 256 * 4);
        FILE* f = path ? std::fopen(path, "rb") : nullptr;
        const bool ok = f && std::fread(raw.data(), 1, raw.size(), f) == raw.size();
        if (f) std::fclose(f);
        if (!ok) return 0;  // sem foto: o quadrado fica vazio, como antes
        if (n == "GetProfilePictureInformation") {
            uint32_t point = new_object("android/graphics/Point");
            Obj* p = obj(c, point);
            p->fields[field_id("android/graphics/Point", "x", "I")] = 256;
            p->fields[field_id("android/graphics/Point", "y", "I")] = 256;
            return point;
        }
        if (!bmp) {
            const uint32_t pixels = guest_malloc((uint32_t)raw.size());
            if (!pixels) return 0;
            bmp = new_object("android/graphics/Bitmap");
            pin(bmp);
            g_bitmaps[bmp] = Bitmap{256, 256, pixels};
        }
        std::memcpy(g_guest_mem + g_bitmaps[bmp].pixels, raw.data(), raw.size());
        return bmp;
    }
''')
_s = (root / _JNI).read_text()
if "#include <cstdlib>" not in _s:
    (root / _JNI).write_text(_s.replace("#include <", "#include <cstdlib>\n#include <", 1))
edit(_M, '    A::set_text_rasterizer(rasterize);\n',
     '    A::set_text_rasterizer(rasterize);\n    setenv("SAART_AVATAR", (base + "/avatar.rgba").c_str(), 1);\n')

# o launcher grava tambem os pixels crus, que o jogo le
_s = (root / _J).read_text(encoding="utf-8")
def _java(old, new):
    global _s
    assert _s.count(old) == 1, old
    _s = _s.replace(old, new)
_java('    void showPhoto() {\n', r'''    File avatarRaw() { return new File(getExternalFilesDir(null), "avatar.rgba"); }

    void writeRaw(Bitmap b) throws IOException {
        Bitmap c = b.copy(Bitmap.Config.ARGB_8888, false);
        java.nio.ByteBuffer pixels = java.nio.ByteBuffer.allocate(PHOTO_SIZE * PHOTO_SIZE * 4);
        c.copyPixelsToBuffer(pixels);
        try (OutputStream o = new FileOutputStream(avatarRaw())) {
            o.write(pixels.array());
        }
    }

    void showPhoto() {
        if (avatar().isFile() && !avatarRaw().isFile()) {  // foto salva pela versao anterior
            Bitmap old = android.graphics.BitmapFactory.decodeFile(avatar().getPath());
            if (old != null) try { writeRaw(old); } catch (IOException e) { avatarRaw().delete(); }
        }
''')
_java('            b.compress(Bitmap.CompressFormat.PNG, 100, o);\n',
      '            b.compress(Bitmap.CompressFormat.PNG, 100, o);\n            writeRaw(b);\n')
_java('v -> { avatar().delete(); showPhoto(); }', 'v -> { avatar().delete(); avatarRaw().delete(); showPhoto(); }')
(root / _J).write_text(_s, encoding="utf-8")

# ---- multiplayer LAN (teste): sockets UDP reais, IP da VPN e IP do amigo; so com o arquivo "lan" ----
_IO = "runtime/guest_io.cpp"
_LAN = r'''// LAN: so UDP/IPv4, e so quando SAART_LAN existe. Sem isso os sockets continuam desligados.
#include <chrono>
#include <map>
#include <arpa/inet.h>
#include <cerrno>
#include <cstdlib>
#include <fcntl.h>
#include <linux/sockios.h>
#include <net/if.h>
#include <netinet/in.h>
#include <sys/ioctl.h>
#include <sys/socket.h>
#include <unistd.h>
#include <cstring>
#include <mutex>
#include <set>
#include <string>
#include <vector>

namespace lan {
struct Iface { std::string name; uint32_t ip, bcast; };
inline bool on() { return std::getenv("SAART_LAN") != nullptr; }
std::mutex mu;
std::set<int> socks;  // descritores do host, entregues ao jogo somados a kBase
constexpr int kBase = 0x40000000;
int host_fd(int guest) {
    std::lock_guard<std::mutex> lk(mu);
    return socks.count(guest - kBase) ? guest - kBase : -1;
}
std::vector<Iface> ifaces() {
    std::vector<Iface> out;
    const int s = ::socket(AF_INET, SOCK_DGRAM, 0);
    if (s < 0) return out;
    ifreq list[32];
    ifconf conf{};
    conf.ifc_len = sizeof list;
    conf.ifc_req = list;
    if (::ioctl(s, SIOCGIFCONF, &conf) == 0)
        for (int i = 0; i < conf.ifc_len / (int)sizeof(ifreq); i++) {
            ifreq q = list[i];
            const uint32_t ip = ((sockaddr_in*)&q.ifr_addr)->sin_addr.s_addr;
            if (::ioctl(s, SIOCGIFFLAGS, &q) != 0 || !(q.ifr_flags & IFF_UP) || (q.ifr_flags & IFF_LOOPBACK)) continue;
            if (::ioctl(s, SIOCGIFNETMASK, &q) != 0) continue;
            const uint32_t mask = ((sockaddr_in*)&q.ifr_netmask)->sin_addr.s_addr;
            out.push_back({list[i].ifr_name, ip, mask == 0xFFFFFFFFu ? 0u : (ip | ~mask)});
        }
    ::close(s);
    return out;
}
// VPN (ZeroTier usa tun) antes do Wi-Fi/ponto de acesso, e estes antes da rede movel
int rank(const std::string& n) {
    if (n.rfind("tun", 0) == 0 || n.rfind("zt", 0) == 0) return 0;
    if (n.rfind("wlan", 0) == 0 || n.rfind("ap", 0) == 0 || n.rfind("swlan", 0) == 0 || n.rfind("eth", 0) == 0 || n.rfind("bt", 0) == 0) return 1;
    return 2;
}
ssize_t send(int s, const void* data, size_t n, int flags, const sockaddr_in& to) {
    if (to.sin_addr.s_addr != INADDR_BROADCAST)
        return ::sendto(s, data, n, flags, (const sockaddr*)&to, sizeof to);
    // 255.255.255.255 so sai por uma rede: repete no broadcast de cada uma e no IP do amigo
    std::vector<uint32_t> targets{INADDR_BROADCAST};
    for (const Iface& i : ifaces())
        if (i.bcast) targets.push_back(i.bcast);
    // VPN no Android (tun) nao entrega broadcast: tambem chama cada endereco da faixa /24, 1x por segundo
    static std::map<uint16_t, std::chrono::steady_clock::time_point> swept;
    const auto now = std::chrono::steady_clock::now();
    if (now - swept[to.sin_port] >= std::chrono::seconds(1)) {
        swept[to.sin_port] = now;
        for (const Iface& i : ifaces()) {
            if (rank(i.name) != 0) continue;
            const uint32_t me = ntohl(i.ip);
            for (uint32_t h = 1; h < 255; h++)
                if (h != (me & 255u)) targets.push_back(htonl((me & 0xFFFFFF00u) | h));
        }
    }
    const char* peer = std::getenv("SAART_PEER");
    in_addr a{};
    if (peer && ::inet_pton(AF_INET, peer, &a) == 1) targets.push_back(a.s_addr);
    bool sent = false;
    for (uint32_t ip : targets) {
        sockaddr_in t = to;
        t.sin_addr.s_addr = ip;
        sent |= ::sendto(s, data, n, flags, (const sockaddr*)&t, sizeof t) == (ssize_t)n;
    }
    return sent ? (ssize_t)n : -1;
}
}  // namespace lan

extern "C" uint32_t saart_lan_ip() {
    if (!lan::on()) return 0;
    uint32_t ip = 0;
    int best = 9;
    for (const lan::Iface& i : lan::ifaces())
        if (lan::rank(i.name) < best) best = lan::rank(i.name), ip = i.ip;
    return ip;
}

'''
_s = (root / _IO).read_text()
_i = _s.index("#include \"lifted_rt.h\"\n") + len("#include \"lifted_rt.h\"\n")
_s = _s[:_i] + _LAN + _s[_i:]

def _stub(name, code):
    global _s
    head = "    F(%s) { " % name
    assert _s.count(head) == 1, name
    _s = _s.replace(head, "    F(%s) {\n        %s\n        " % (name, code))

_stub("socket", r'''if (lan::on() && c->r[0] == AF_INET && (c->r[1] & 0xF) == SOCK_DGRAM) {
            const int s = ::socket(AF_INET, SOCK_DGRAM, 0);
            if (s < 0) { set_guest_errno(errno); c->r[0] = 0xFFFFFFFFu; return; }
            std::lock_guard<std::mutex> lk(lan::mu);
            lan::socks.insert(s);
            c->r[0] = (uint32_t)(lan::kBase + s); return; }''')
_stub("bind", r'''if (const int s = lan::host_fd((int)c->r[0]); s >= 0) {
            sockaddr_in a{};
            std::memcpy(&a, g_guest_mem + c->r[1], sizeof a);
            const int one = 1;
            ::setsockopt(s, SOL_SOCKET, SO_REUSEADDR, &one, sizeof one);
            const int r = ::bind(s, (const sockaddr*)&a, sizeof a);
            if (r) set_guest_errno(errno);
            c->r[0] = (uint32_t)r; return; }''')
_stub("setsockopt", r'''if (const int s = lan::host_fd((int)c->r[0]); s >= 0) {
            uint32_t len;
            std::memcpy(&len, g_guest_mem + c->r[13], 4);
            const int r = ::setsockopt(s, (int)c->r[1], (int)c->r[2], g_guest_mem + c->r[3], len);
            if (r) set_guest_errno(errno);
            c->r[0] = (uint32_t)r; return; }''')
_stub("sendto", r'''if (const int s = lan::host_fd((int)c->r[0]); s >= 0) {
            uint32_t at;
            std::memcpy(&at, g_guest_mem + c->r[13], 4);
            sockaddr_in a{};
            std::memcpy(&a, g_guest_mem + at, sizeof a);
            const ssize_t r = lan::send(s, g_guest_mem + c->r[1], c->r[2], (int)c->r[3], a);
            if (r < 0) set_guest_errno(errno);
            c->r[0] = (uint32_t)r; return; }''')
_stub("recvfrom", r'''if (const int s = lan::host_fd((int)c->r[0]); s >= 0) {
            uint32_t at, lenp;
            std::memcpy(&at, g_guest_mem + c->r[13], 4);
            std::memcpy(&lenp, g_guest_mem + c->r[13] + 4, 4);
            sockaddr_in a{};
            socklen_t al = sizeof a;
            const ssize_t r = ::recvfrom(s, g_guest_mem + c->r[1], c->r[2], (int)c->r[3], (sockaddr*)&a, &al);
            if (r < 0) set_guest_errno(errno);
            else if (at && lenp) {
                const uint32_t n = sizeof a;
                std::memcpy(g_guest_mem + at, &a, sizeof a);
                std::memcpy(g_guest_mem + lenp, &n, 4);
            }
            c->r[0] = (uint32_t)r; return; }''')
_stub("fcntl", r'''if (const int s = lan::host_fd((int)c->r[0]); s >= 0) {
            const int r = c->r[1] == F_SETFL ? ::fcntl(s, F_SETFL, (c->r[2] & 0x800) ? O_NONBLOCK : 0) : 0;
            c->r[0] = (uint32_t)r; return; }''')
_head = "    F(close) {\n"
assert _s.count(_head) == 1
_s = _s.replace(_head, _head + r'''        if (const int s = lan::host_fd((int)c->r[0]); s >= 0) {
            std::lock_guard<std::mutex> lk(lan::mu);
            lan::socks.erase(s);
            ::close(s);
            c->r[0] = 0; return;
        }
''')
(root / _IO).write_text(_s)

# o jogo pergunta o proprio IP ao Java (NetUtils.GetWifiIpAddress)
edit(_JNI, '    if (n == "getOwnerName") return new_string("Player");\n',
     '    if (n == "getOwnerName") return new_string("Player");\n    if (n == "GetWifiIpAddress") return saart_lan_ip();\n')
_s = (root / _JNI).read_text()
_s = _s.replace('#include "android.h"\n', '#include "android.h"\nextern "C" uint32_t saart_lan_ip();\n', 1)
assert "extern \"C\" uint32_t saart_lan_ip();" in _s
(root / _JNI).write_text(_s)

edit(_M, '    A::set_text_rasterizer(rasterize);\n', r'''    A::set_text_rasterizer(rasterize);
    if (access((base + "/lan").c_str(), F_OK) == 0) {
        setenv("SAART_LAN", "1", 1);
        char peer[64] = {0};
        if (FILE* f = fopen((base + "/lanpeer.txt").c_str(), "r")) {
            if (fscanf(f, "%63s", peer) == 1) setenv("SAART_PEER", peer, 1);
            fclose(f);
        }
    }
''')

# permissao de rede e opcoes no launcher
_MAN = "platform/android/AndroidManifest.xml"
edit(_MAN, '    <uses-permission android:name="android.permission.VIBRATE"/>\n',
     '    <uses-permission android:name="android.permission.VIBRATE"/>\n    <uses-permission android:name="android.permission.INTERNET"/>\n')
edit(_J, '        box.addView(noFace);\n', r'''        box.addView(noFace);
        toggle(box, t("Multiplayer LAN/VPN/Bluetooth (teste)", "LAN/VPN/Bluetooth multiplayer (test)"), "lan");
        final android.widget.EditText peer = new android.widget.EditText(this);
        peer.setSingleLine(true);
        peer.setHint(t("IP do amigo na VPN (opcional)", "Friend's VPN IP (optional)"));
        final File peerFile = new File(getExternalFilesDir(null), "lanpeer.txt");
        try (java.io.BufferedReader r = new java.io.BufferedReader(new java.io.FileReader(peerFile))) {
            peer.setText(r.readLine());
        } catch (IOException e) { /* ainda nao salvo */ }
        peer.addTextChangedListener(new android.text.TextWatcher() {
            public void beforeTextChanged(CharSequence s, int a, int b, int c) { }
            public void onTextChanged(CharSequence s, int a, int b, int c) { }
            public void afterTextChanged(android.text.Editable s) {
                try (java.io.FileWriter w = new java.io.FileWriter(peerFile)) {
                    w.write(s.toString().trim());
                } catch (IOException e) { /* sem armazenamento */ }
            }
        });
        box.addView(peer);
        box.setFocusableInTouchMode(true);  // o teclado nao abre sozinho
''')

# ---- diagnostico do save: cada caminho do jogo vai uma vez para o run.log (gravacao, ou leitura e se existe) ----
edit(_IO, '    *host_path = host_config().run_dir + p;\n    return true;\n', r'''    *host_path = host_config().run_dir + p;
    {
        static std::mutex m;
        static std::set<std::string> seen;
        std::lock_guard<std::mutex> lk(m);
        if (seen.size() < 200 && seen.insert((write ? "w" : "r") + p).second) {
            std::error_code ec;
            std::fprintf(stderr, "[save] %s %s (%s)\n", write ? "gravar" : "ler", p.c_str(),
                         fs::exists(*host_path, ec) ? "existe" : "nao existe");
        }
    }
    return true;
''')

# ---- nome do jogador (aparece na licenca), escolhido no launcher ----
edit(_JNI, '    if (n == "getOwnerName") return new_string("Player");\n', r'''    if (n == "getOwnerName") {
        const char* name = std::getenv("SAART_NAME");
        return new_string(name ? name : "Player");
    }
''')
edit(_M, '    A::set_text_rasterizer(rasterize);\n', r'''    A::set_text_rasterizer(rasterize);
    if (FILE* f = fopen((base + "/playername.txt").c_str(), "r")) {
        char name[64] = {0};
        if (fgets(name, sizeof name, f) && name[0] && name[0] != '\n') {
            name[strcspn(name, "\r\n")] = 0;
            setenv("SAART_NAME", name, 1);
        }
        fclose(f);
    }
''')
edit(_J, '        box.addView(noFace);\n', r'''        box.addView(noFace);
        final android.widget.EditText nick = new android.widget.EditText(this);
        nick.setSingleLine(true);
        nick.setHint(t("Nome do jogador (Player)", "Player name (Player)"));
        nick.setFilters(new android.text.InputFilter[] {new android.text.InputFilter.LengthFilter(15)});
        final File nickFile = new File(getExternalFilesDir(null), "playername.txt");
        try (java.io.BufferedReader r = new java.io.BufferedReader(new java.io.InputStreamReader(
                new java.io.FileInputStream(nickFile), "UTF-8"))) {
            nick.setText(r.readLine());
        } catch (IOException e) { /* ainda nao salvo */ }
        nick.addTextChangedListener(new android.text.TextWatcher() {
            public void beforeTextChanged(CharSequence s, int a, int b, int c) { }
            public void onTextChanged(CharSequence s, int a, int b, int c) { }
            public void afterTextChanged(android.text.Editable s) {
                try (java.io.Writer w = new java.io.OutputStreamWriter(new FileOutputStream(nickFile), "UTF-8")) {
                    w.write(s.toString().trim());
                } catch (IOException e) { /* sem armazenamento */ }
            }
        });
        box.addView(nick);
        box.setFocusableInTouchMode(true);
''')

# ---- Bluetooth so com pareamento: o Java leva os datagramas por RFCOMM; o jogo ve os IPs 10.77.0.1/.2 ----
# Quadro C++ <-> Java em 127.0.0.1:47800: ida [porta origem][porta destino][dados], volta [porta origem][dados]
edit(_IO, "int host_fd(int guest) {", r'''constexpr uint16_t kBtPort = 47800;
int bt() { const char* v = std::getenv("SAART_BT"); return v ? std::atoi(v) : 0; }  // 1 = cria, 2 = entra
uint32_t bt_ip(int n) { return htonl(0x0A4D0000u + (uint32_t)n); }
int host_fd(int guest) {''')
edit(_IO, "ssize_t send(int s, const void* data, size_t n, int flags, const sockaddr_in& to) {\n",
     r'''ssize_t send(int s, const void* data, size_t n, int flags, const sockaddr_in& to) {
    const uint32_t d = to.sin_addr.s_addr;
    if (bt() && (d == INADDR_BROADCAST || d == bt_ip(3 - bt()) || d == bt_ip(255))) {
        sockaddr_in me{};
        socklen_t ml = sizeof me;
        ::getsockname(s, (sockaddr*)&me, &ml);
        if (!me.sin_port) {
            sockaddr_in any{};
            any.sin_family = AF_INET;
            ::bind(s, (const sockaddr*)&any, sizeof any);
            ml = sizeof me;
            ::getsockname(s, (sockaddr*)&me, &ml);
        }
        std::vector<uint8_t> f(n + 4);
        std::memcpy(&f[0], &me.sin_port, 2);
        std::memcpy(&f[2], &to.sin_port, 2);
        std::memcpy(f.data() + 4, data, n);
        sockaddr_in br{};
        br.sin_family = AF_INET;
        br.sin_port = htons(kBtPort);
        br.sin_addr.s_addr = htonl(INADDR_LOOPBACK);
        return ::sendto(s, f.data(), f.size(), flags, (const sockaddr*)&br, sizeof br) < 0 ? -1 : (ssize_t)n;
    }
''')
edit(_IO, "}  // namespace lan\n", r'''ssize_t recv(int s, void* out, size_t n, int flags, sockaddr_in* from, socklen_t* fl) {
    if (!bt()) return ::recvfrom(s, out, n, flags, (sockaddr*)from, fl);
    std::vector<uint8_t> f(n + 2);
    const ssize_t r = ::recvfrom(s, f.data(), f.size(), flags, (sockaddr*)from, fl);
    if (r < 0) return r;
    if (r >= 2 && from->sin_port == htons(kBtPort) && from->sin_addr.s_addr == htonl(INADDR_LOOPBACK)) {
        std::memcpy(&from->sin_port, f.data(), 2);
        from->sin_addr.s_addr = bt_ip(3 - bt());
        std::memcpy(out, f.data() + 2, r - 2);
        return r - 2;
    }
    const size_t k = (size_t)r < n ? (size_t)r : n;
    std::memcpy(out, f.data(), k);
    return (ssize_t)k;
}
}  // namespace lan
''')
edit(_IO, "    if (!lan::on()) return 0;\n", "    if (!lan::on()) return 0;\n    if (lan::bt()) return lan::bt_ip(lan::bt());\n")
edit(_IO, "::recvfrom(s, g_guest_mem + c->r[1], c->r[2], (int)c->r[3], (sockaddr*)&a, &al);",
     "lan::recv(s, g_guest_mem + c->r[1], c->r[2], (int)c->r[3], &a, &al);")
edit(_IO, "::setsockopt(s, SOL_SOCKET, SO_REUSEADDR, &one, sizeof one);\n",
     "::setsockopt(s, SOL_SOCKET, SO_REUSEADDR, &one, sizeof one);\n"
     "            if (lan::bt()) a.sin_addr.s_addr = INADDR_ANY;  // o IP virtual nao existe no aparelho\n")

edit(_M, '    A::set_text_rasterizer(rasterize);\n', r'''    A::set_text_rasterizer(rasterize);
    if (FILE* f = fopen((base + "/btmode").c_str(), "r")) {
        char mode[8] = {0};
        if (fscanf(f, "%7s", mode) == 1) {
            setenv("SAART_LAN", "1", 1);
            setenv("SAART_BT", strcmp(mode, "host") == 0 ? "1" : "2", 1);
        }
        fclose(f);
    }
''')

edit(_MAN, '    <uses-permission android:name="android.permission.INTERNET"/>\n',
     '    <uses-permission android:name="android.permission.INTERNET"/>\n'
     '    <uses-permission android:name="android.permission.BLUETOOTH" android:maxSdkVersion="30"/>\n'
     '    <uses-permission android:name="android.permission.BLUETOOTH_CONNECT"/>\n')

# a ponte roda no processo do jogo (":game")
edit(_J, '            aspect();\n        }\n', r'''            aspect();
            BtBridge.start(this);
        }
''')
edit(_J, '    public static class Game extends android.app.NativeActivity {\n', r'''    static final class BtBridge {
        static final java.util.UUID ID = java.util.UUID.fromString("7b0e6c1a-5d2f-4c8e-9a41-53414152542d");
        private static boolean started;

        static synchronized void start(final Activity a) {
            if (started) return;
            final String[] cfg;
            try (java.io.BufferedReader r = new java.io.BufferedReader(new java.io.FileReader(
                    new File(a.getExternalFilesDir(null), "btmode")))) {
                cfg = r.readLine().trim().split(" ");
            } catch (Exception e) { return; }  // Bluetooth desligado
            started = true;
            new Thread(() -> run(a, cfg)).start();
        }

        static void toast(final Activity a, final String s) {
            a.runOnUiThread(() -> android.widget.Toast.makeText(a, s, android.widget.Toast.LENGTH_LONG).show());
        }

        static void run(Activity a, String[] cfg) {
            final java.util.concurrent.ArrayBlockingQueue<byte[]> out = new java.util.concurrent.ArrayBlockingQueue<>(64);
            try {
                final java.net.InetAddress lo = java.net.InetAddress.getByName("127.0.0.1");
                final java.net.DatagramSocket udp = new java.net.DatagramSocket(47800, lo);
                new Thread(() -> {  // jogo -> fila; cheia ou sem conexao, descarta como o UDP
                    byte[] buf = new byte[65535];
                    try {
                        while (true) {
                            java.net.DatagramPacket p = new java.net.DatagramPacket(buf, buf.length);
                            udp.receive(p);
                            out.offer(java.util.Arrays.copyOf(buf, p.getLength()));
                        }
                    } catch (IOException e) { android.util.Log.w("saart-bt", e); }
                }).start();
                android.bluetooth.BluetoothAdapter bt = android.bluetooth.BluetoothAdapter.getDefaultAdapter();
                android.bluetooth.BluetoothServerSocket server = null;
                while (true) {
                    android.bluetooth.BluetoothSocket s = null;
                    Thread writer = null;
                    try {
                        if (cfg[0].equals("host")) {
                            if (server == null) server = bt.listenUsingRfcommWithServiceRecord("SAART", ID);
                            toast(a, "Bluetooth: esperando o amigo...");
                            s = server.accept();
                        } else {
                            s = bt.getRemoteDevice(cfg[1]).createRfcommSocketToServiceRecord(ID);
                            s.connect();
                        }
                        toast(a, "Bluetooth: conectado");
                        final java.io.DataOutputStream o = new java.io.DataOutputStream(
                                new java.io.BufferedOutputStream(s.getOutputStream()));
                        out.clear();
                        writer = new Thread(() -> {
                            try {
                                while (true) {
                                    byte[] f = out.take();
                                    o.writeShort(f.length);
                                    o.write(f);
                                    o.flush();
                                }
                            } catch (Exception e) { /* conexao encerrada */ }
                        });
                        writer.start();
                        java.io.DataInputStream in = new java.io.DataInputStream(s.getInputStream());
                        while (true) {
                            byte[] f = new byte[in.readUnsignedShort()];
                            in.readFully(f);
                            if (f.length < 4) continue;
                            int port = (f[2] & 255) << 8 | (f[3] & 255);
                            f[2] = f[0];
                            f[3] = f[1];
                            udp.send(new java.net.DatagramPacket(f, 2, f.length - 2, lo, port));
                        }
                    } catch (IOException e) {
                        android.util.Log.w("saart-bt", e);
                    } finally {
                        if (writer != null) writer.interrupt();
                        if (s != null) try { s.close(); } catch (IOException e) { /* ja fechado */ }
                    }
                    Thread.sleep(2000);  // tenta de novo
                }
            } catch (Exception e) {
                android.util.Log.e("saart-bt", "ponte parou", e);
                toast(a, "Bluetooth falhou: " + e.getMessage());
            }
        }
    }

    public static class Game extends android.app.NativeActivity {
''')

edit(_J, '        box.addView(peer);\n', r'''        box.addView(peer);
        final File btFile = new File(getExternalFilesDir(null), "btmode");
        final Button btButton = new Button(this);
        btButton.setText(t("Bluetooth: ", "Bluetooth: ") + (btFile.exists() ? t("ligado", "on") : t("desligado", "off")));
        btButton.setOnClickListener(v -> btMenu(btFile, btButton));
        box.addView(btButton);
''')
edit(_J, '    File original() {', r'''    void btMenu(final File file, final Button button) {
        if (Build.VERSION.SDK_INT >= 31 && checkSelfPermission("android.permission.BLUETOOTH_CONNECT")
                != android.content.pm.PackageManager.PERMISSION_GRANTED) {
            requestPermissions(new String[] {"android.permission.BLUETOOTH_CONNECT"}, 77);
            return;  // toque de novo depois de permitir
        }
        android.bluetooth.BluetoothAdapter bt = android.bluetooth.BluetoothAdapter.getDefaultAdapter();
        if (bt == null || !bt.isEnabled()) {
            android.widget.Toast.makeText(this, t("Ligue o Bluetooth", "Turn Bluetooth on"), android.widget.Toast.LENGTH_LONG).show();
            return;
        }
        final java.util.ArrayList<String> names = new java.util.ArrayList<>(), values = new java.util.ArrayList<>();
        names.add(t("Desligado", "Off"));
        values.add(null);
        names.add(t("Criar sala", "Host"));
        values.add("host");
        for (android.bluetooth.BluetoothDevice d : bt.getBondedDevices()) {
            names.add(t("Entrar: ", "Join: ") + d.getName());
            values.add("join " + d.getAddress());
        }
        new android.app.AlertDialog.Builder(this).setItems(names.toArray(new String[0]), (dialog, i) -> {
            if (values.get(i) == null) file.delete();
            else try (java.io.FileWriter w = new java.io.FileWriter(file)) {
                w.write(values.get(i));
            } catch (IOException e) { return; }
            button.setText("Bluetooth: " + names.get(i));
        }).show();
    }

    File original() {''')

# ---- x86_64: o libadrenotools (driver Vulkan importado) so existe em arm64 ----
if PLATFORM in ("android-x86_64", "android-armv7"):
    edit(_M, '#include <adrenotools/driver.h>\n', '#if defined(__aarch64__)\n#include <adrenotools/driver.h>\n#endif\n')
    _t = (root / _M).read_text()
    _a = _t.index("void load_custom_driver(const std::string& internal) {\n")
    _b = _t.index("\n}\n", _a)
    _o = _t.index("{\n", _a) + 2
    (root / _M).write_text(_t[:_o] + "#if defined(__aarch64__)\n" + _t[_o:_b] + "\n#else\n    (void)internal;\n#endif" + _t[_b:])
    edit("CMakeLists.txt", "  add_subdirectory(${CMAKE_SOURCE_DIR}/libadrenotools adrenotools)\n", "  # libadrenotools: so em arm64\n")
    edit("CMakeLists.txt", "PRIVATE runtime adrenotools android", "PRIVATE runtime android")


# ---- idioma/regiao: propagar o locale efetivo do Android ao NDK emulado ----
_M = "platform/android/android_main.cpp"
_m_path = root / _M
_m_text = _m_path.read_text(encoding="utf-8")
_locale_anchor = '    setvbuf(stderr, nullptr, _IOLBF, 0);\n'
_locale_code = r'''    setvbuf(stderr, nullptr, _IOLBF, 0);

    // O runtime emula AConfiguration; transmitir o locale real do Android antes do boot.
    // activity->env e da thread principal do Java; android_main roda em outra thread.
    if (JNIEnv* jni = env()) {
        JNIEnv* env = jni;
        jclass locale_cls = env->FindClass("java/util/Locale");
        if (locale_cls) {
            jmethodID get_default = env->GetStaticMethodID(locale_cls, "getDefault", "()Ljava/util/Locale;");
            jmethodID get_language = env->GetMethodID(locale_cls, "getLanguage", "()Ljava/lang/String;");
            jmethodID get_country = env->GetMethodID(locale_cls, "getCountry", "()Ljava/lang/String;");
            jobject locale = get_default ? env->CallStaticObjectMethod(locale_cls, get_default) : nullptr;
            auto read_locale_part = [&](jmethodID method) -> std::string {
                if (!locale || !method || env->ExceptionCheck()) { if (env->ExceptionCheck()) env->ExceptionClear(); return {}; }
                jstring value = (jstring)env->CallObjectMethod(locale, method);
                if (env->ExceptionCheck()) { env->ExceptionClear(); return {}; }
                if (!value) return {};
                const char* chars = env->GetStringUTFChars(value, nullptr);
                std::string result = chars ? chars : "";
                if (chars) env->ReleaseStringUTFChars(value, chars);
                env->DeleteLocalRef(value);
                return result;
            };
            std::string language = read_locale_part(get_language);
            std::string country = read_locale_part(get_country);

            // O Launcher pode escolher um dos identificadores internos do SASRT.
            // "auto" conserva o locale do Android; uma escolha manual prevalece.
            std::string game_language;
            if (FILE* lf = fopen((base + "/userdata/language.txt").c_str(), "r")) {
                char selected[16] = {0};
                if (fscanf(lf, "%15s", selected) == 1) game_language = selected;
                fclose(lf);
            }
            struct LanguageMap { const char* code; const char* locale; const char* region; };
            static const LanguageMap language_map[] = {
                {"CH", "zh", "CN"}, {"RU", "ru", "RU"}, {"PT", "pt", "BR"},
                {"SP", "es", "ES"}, {"EN", "en", "US"}, {"JP", "ja", "JP"},
                {"FR", "fr", "FR"}, {"GE", "de", "DE"}, {"IT", "it", "IT"},
                {"KO", "ko", "KR"}
            };
            if (!game_language.empty() && game_language != "auto") {
                bool found = false;
                for (const auto& item : language_map) if (game_language == item.code) {
                    language = item.locale; country = item.region; found = true; break;
                }
                if (!found) fprintf(stderr, "[locale] codigo manual desconhecido: %s; usando idioma do Android\n", game_language.c_str());
            }
            if (!language.empty()) setenv("SAART_LANGUAGE", language.c_str(), 1);
            if (!country.empty()) setenv("SAART_COUNTRY", country.c_str(), 1);
            if (!game_language.empty()) setenv("SAART_GAME_LANGUAGE", game_language.c_str(), 1);
            if (locale) env->DeleteLocalRef(locale);
            env->DeleteLocalRef(locale_cls);
            fprintf(stderr, "[locale] Android: %s_%s\n", language.empty() ? "en" : language.c_str(),
                    country.empty() ? "US" : country.c_str());
        } else if (env->ExceptionCheck()) env->ExceptionClear();
    }
'''
if '[locale] Android:' not in _m_text:
    if _locale_anchor not in _m_text:
        sys.exit("patch.py: ponto para inicializar locale Android nao encontrado")
    _m_text = _m_text.replace(_locale_anchor, _locale_code, 1)
_m_path.write_text(_m_text, encoding="utf-8")

_NDK = "runtime/android/ndk.cpp"
_ndk_path = root / _NDK
_ndk_text = _ndk_path.read_text(encoding="utf-8")
_ndk_text = _ndk_text.replace("#include <cstring>\n", "#include <cstring>\n#include <cstdlib>\n", 1) if "#include <cstdlib>" not in _ndk_text else _ndk_text
_ndk_old = "    F(AConfiguration_getLanguage) { st8(c->r[1], 'e'); st8(c->r[1] + 1, 'n'); } END,\n    F(AConfiguration_getCountry) { st8(c->r[1], 'U'); st8(c->r[1] + 1, 'S'); } END,"
_ndk_new = r'''    F(AConfiguration_getLanguage) {
        const char* language = std::getenv("SAART_LANGUAGE");
        if (!language || !language[0]) language = "en";
        st8(c->r[1], (uint8_t)language[0]);
        st8(c->r[1] + 1, (uint8_t)(language[1] ? language[1] : 0));
    } END,
    F(AConfiguration_getCountry) {
        const char* country = std::getenv("SAART_COUNTRY");
        if (!country || !country[0]) country = "US";
        st8(c->r[1], (uint8_t)country[0]);
        st8(c->r[1] + 1, (uint8_t)(country[1] ? country[1] : 0));
    } END,'''
if _ndk_old in _ndk_text:
    _ndk_text = _ndk_text.replace(_ndk_old, _ndk_new, 1)
elif 'std::getenv("SAART_LANGUAGE")' not in _ndk_text:
    sys.exit("patch.py: implementacao fixa de AConfiguration nao encontrada")
_ndk_path.write_text(_ndk_text, encoding="utf-8")

# ---- correcoes finais: apresentacao de frames ----
# Nao suprimir eglSwapBuffers em frames classificados como repetidos.
_GL = "runtime/gles_host.cpp"
_gl_path = root / _GL
_gl_text = _gl_path.read_text(encoding="utf-8")
_gl_old = 'g_skip_present = frozen && now_ms() - g_driving_ms.load() < 500;'
_gl_new = 'g_skip_present = false;  // SASRT+: preservar todos os swaps e a cadencia de apresentacao'
if _gl_old in _gl_text:
    _gl_text = _gl_text.replace(_gl_old, _gl_new, 1)
elif _gl_new not in _gl_text:
    sys.exit("patch.py: gles_host.cpp mudou: regra g_skip_present nao encontrada")
_gl_path.write_text(_gl_text, encoding="utf-8")

# Diagnostico do estado LAN lido no arranque.
_M = "platform/android/android_main.cpp"
_m_path = root / _M
_m_text = _m_path.read_text(encoding="utf-8")
_anchor = '        setenv("SAART_LAN", "1", 1);\n'
_log = '        setenv("SAART_LAN", "1", 1);\n        fprintf(stderr, "[multiplayer] LAN/VPN ativado; menu original habilitado\\n");\n'
if _anchor in _m_text and _log not in _m_text:
    _m_text = _m_text.replace(_anchor, _log, 1)
_m_path.write_text(_m_text, encoding="utf-8")
print("patch.py: correcoes finais aplicadas (multiplayer e frame presentation)")

# ---- mod loader: arquivos avulsos por cima do OBB (e do SASRT+) ----
# O launcher junta os mods ativos em mods/mods.zip; o jogo ve OBB + SASRT+ + mods como um so OBB.
# Nada e reescrito no OBB nem no SAARTplus.zip.
_OV = "runtime/obb_overlay.cpp"
_s = (root / _OV).read_text(encoding="utf-8")
if "SAART_MODS" not in _s:
    _a = _s.index("class Merged : public ObbView {")
    _b = _s.index("namespace {\nbool zip_read(")
    _s = _s[:_a] + r'''class Merged : public ObbView {
public:
    std::vector<std::unique_ptr<Zip>> layers;  // [0] = OBB; depois SASRT+ e mods (o ultimo vence)
    std::vector<uint64_t> base;                // onde comecam os dados de cada camada
    std::vector<uint8_t> tail;                 // diretorio central novo + fim, a partir de base_tail
    uint64_t base_tail = 0;
    std::mutex mu;

    uint64_t size() const override { return base_tail + tail.size(); }
    size_t read(uint64_t pos, void* dst, size_t n) override {
        std::lock_guard<std::mutex> lk(mu);
        uint8_t* out = (uint8_t*)dst;
        size_t done = 0;
        while (done < n && pos < size()) {
            size_t k;
            if (pos < base_tail) {
                size_t i = layers.size() - 1;
                while (pos < base[i]) --i;
                const uint64_t end = base[i] + layers[i]->cd_offset;
                k = (size_t)std::min<uint64_t>(n - done, end - pos);
                std::fseek(layers[i]->f, (long)(pos - base[i]), SEEK_SET);
                k = std::fread(out + done, 1, k, layers[i]->f);
            } else {
                k = (size_t)std::min<uint64_t>(n - done, size() - pos);
                std::memcpy(out + done, &tail[(size_t)(pos - base_tail)], k);
            }
            if (k == 0) break;
            done += k;
            pos += k;
        }
        g_obb_bytes.fetch_add(done, std::memory_order_relaxed);
        return done;
    }
    ~Merged() override {
        for (auto& z : layers)
            if (z->f) std::fclose(z->f);
    }
};

}  // namespace

uint64_t obb_bytes_read() { return g_obb_bytes.load(std::memory_order_relaxed); }

std::shared_ptr<ObbView> ObbView::open(const std::string& obb_path, const std::string& addon_path) {
    std::vector<std::string> extra;
    const char* mods = std::getenv("SAART_MODS");
    for (const std::string& p : {addon_path, std::string(mods ? mods : "")}) {
        if (p.empty()) continue;
        if (FILE* probe = std::fopen(p.c_str(), "rb")) std::fclose(probe), extra.push_back(p);
    }
    if (extra.empty()) return nullptr;  // sem SASRT+ nem mods: o OBB puro
    auto m = std::make_shared<Merged>();
    auto obb = std::make_unique<Zip>();
    const bool obb_ok = obb->load(obb_path);
    const std::string obb_error = obb->error;
    m->layers.push_back(std::move(obb));
    if (!obb_ok) {
        host_log("[obb] " + obb_path + ": " + obb_error + "; nothing merged\n");
        return nullptr;
    }
    m->base.push_back(0);
    size_t addon_layer = (size_t)-1;
    for (const std::string& p : extra) {
        auto z = std::make_unique<Zip>();
        if (!z->load(p)) {
            host_log("[obb] " + p + ": " + z->error + "; not merged\n");
            if (z->f) std::fclose(z->f);
            continue;
        }
        const size_t layer_index = m->layers.size();
        if (p == addon_path) addon_layer = layer_index;
        m->base.push_back(m->base.back() + m->layers.back()->cd_offset);
        m->layers.push_back(std::move(z));
    }
    if (m->layers.size() == 1) return nullptr;
    m->base_tail = m->base.back() + m->layers.back()->cd_offset;
    static const std::string kDeletePrefix = "SAARTPLUS_DELETE/";
    const auto marker = [](const std::string& n) { return n.compare(0, kDeletePrefix.size(), kDeletePrefix) == 0; };
    std::map<std::string, size_t> winner;  // nome -> camada que entrega o arquivo
    for (size_t i = 0; i < m->layers.size(); ++i) {
        for (auto& e : m->layers[i]->entries)
            if (marker(e.first)) winner.erase(e.first.substr(kDeletePrefix.size()));
        for (auto& e : m->layers[i]->entries)
            if (!marker(e.first)) winner[e.first] = i;
    }
    if (addon_layer != (size_t)-1) {
        // Com SASRT+ ativo, nao deixar arquivos de idioma exclusivos do OBB vencerem.
        static const std::set<std::string> lang_codes = {"EN", "CH", "RU", "PO", "PT", "SP", "JP", "FR", "GE", "IT", "KO"};
        for (auto it = winner.begin(); it != winner.end();) {
            const std::string& name = it->first;
            const bool lang_stz = name.size() >= 7 && name.compare(name.size() - 4, 4, ".stz") == 0 &&
                name[name.size() - 7] == '_' && lang_codes.count(name.substr(name.size() - 6, 2));
            // so tira a traducao do OBB quando o SASRT+ tem o ingles do mesmo arquivo; o resto fica de reserva
            bool covered = false;
            if (it->second == 0 && lang_stz && name.substr(name.size() - 6, 2) != "EN") {
                const auto en = winner.find(name.substr(0, name.size() - 6) + "EN.stz");
                covered = en != winner.end() && en->second != 0;
            }
            if (covered) it = winner.erase(it);
            else ++it;
        }
    }
    // um _EN.stz de mod tambem vence o texto traduzido do SASRT+/OBB (se o mod nao trouxer a traducao)
    const char* lang_env = std::getenv("SAART_GAME_LANGUAGE");
    const std::string lang = lang_env ? lang_env : "";
    const size_t top = m->layers.size() - 1;
    if (!lang.empty() && lang != "EN" && top != addon_layer) {
        const std::string sfx = lang == "PT" ? "PO" : lang;
        for (auto& e : m->layers[top]->entries) {
            const std::string& en = e.first;
            if (en.size() < 7 || en.compare(en.size() - 7, 7, "_EN.stz") != 0) continue;
            auto w = winner.find(en.substr(0, en.size() - 7) + "_" + sfx + ".stz");
            if (w != winner.end() && w->second != top) winner.erase(w);
        }
    }
    size_t count = 0, added = 0;
    for (size_t i = 0; i < m->layers.size(); ++i) {
        Zip& z = *m->layers[i];
        for (auto& e : z.entries) {
            auto w = winner.find(e.first);
            if (w == winner.end() || w->second != i) continue;
            const size_t n = z.record_size(e.second), at = m->tail.size();
            m->tail.insert(m->tail.end(), z.cd.begin() + (long)e.second, z.cd.begin() + (long)(e.second + n));
            const uint64_t off = u32(&m->tail[at + 42]) + m->base[i];
            if (off > 0xffffffffull) {
                host_log("[obb] merged OBB would pass 4 GiB; nothing merged\n");
                return nullptr;
            }
            put32(&m->tail[at + 42], (uint32_t)off);
            ++count;
            if (i) ++added;
        }
    }
    // Com SASRT+ ativo, arquivos de idioma e fallback EN sao obtidos exclusivamente
    // da camada SASRT+; nao reutilizar variantes localizadas que existam apenas no OBB.
    size_t aliases = 0;
    const char* selected = std::getenv("SAART_GAME_LANGUAGE");
    const std::string language = selected ? selected : "";
    static const std::set<std::string> supported = {"CH", "RU", "PT", "SP", "JP", "FR", "GE", "IT", "KO"};
    static const std::set<std::string> language_suffixes = {"EN", "CH", "RU", "PO", "PT", "SP", "JP", "FR", "GE", "IT", "KO"};
    const auto is_language_stz = [&](const std::string& name) {
        if (name.size() < 7 || name.compare(name.size() - 4, 4, ".stz") != 0) return false;
        const std::string code = name.substr(name.size() - 6, 2);
        return name[name.size() - 7] == '_' && language_suffixes.count(code) != 0;
    };
    if (supported.count(language)) {
        const std::string suffix = language == "PT" ? "PO" : language;
        // o _EN.stz da camada que venceu (mod antes do SASRT+); com SASRT+, nunca o do OBB
        for (const auto& w : winner) {
            const std::string& en = w.first;
            if (en.size() < 7 || en.compare(en.size() - 7, 7, "_EN.stz") != 0) continue;
            if (w.second == 0 && addon_layer != (size_t)-1) continue;
            const std::string local = en.substr(0, en.size() - 7) + "_" + suffix + ".stz";
            if (winner.count(local)) continue;
            Zip& z = *m->layers[w.second];
            for (auto& e : z.entries) {
                if (e.first != en) continue;
                const size_t n = z.record_size(e.second), at = m->tail.size();
                m->tail.insert(m->tail.end(), z.cd.begin() + (long)e.second, z.cd.begin() + (long)(e.second + n));
                std::memcpy(&m->tail[at + 46], local.data(), local.size());
                put32(&m->tail[at + 42], (uint32_t)(u32(&m->tail[at + 42]) + m->base[w.second]));
                ++aliases;
                break;
            }
        }
        if (aliases) host_log("[obb] language fallback: " + std::to_string(aliases) + " " + language + " STZ mapped to English\n");
    }
    count += aliases;
    const uint64_t cd_size = m->tail.size();
    if (count > 0xfffe || m->base_tail + cd_size + 22 > 0xffffffffull) {
        host_log("[obb] merged OBB too large for a 32-bit zip; nothing merged\n");
        return nullptr;
    }
    uint8_t eocd[22] = {};
    put32(eocd, 0x06054b50);
    put16(eocd + 8, (uint16_t)count);
    put16(eocd + 10, (uint16_t)count);
    put32(eocd + 12, (uint32_t)cd_size);
    put32(eocd + 16, (uint32_t)m->base_tail);
    m->tail.insert(m->tail.end(), eocd, eocd + 22);
    char b[200];
    std::snprintf(b, sizeof b, "[obb] merged %zu layers: %zu files from SASRT+/mods, %zu from the OBB (%.1f MB)\n",
                  m->layers.size(), added, count - added - aliases, (double)m->size() / 1e6);
    host_log(b);
    return m;
}

''' + _s[_b:]
    # arquivos que o port le direto (data/hd/saartplus/...): o mod tambem vence
    for _old, _new in (
            ('    static bool tried = false;\n    std::lock_guard<std::mutex> lk(mu);\n    if (!tried) {\n        tried = true;\n',
             '    static bool tried = false;\n    static Zip* mod = nullptr;\n    std::lock_guard<std::mutex> lk(mu);\n'
             '    if (!tried) {\n        tried = true;\n'
             '        if (const char* p = std::getenv("SAART_MODS")) {\n'
             '            mod = new Zip;\n'
             '            if (!mod->load(p)) { if (mod->f) std::fclose(mod->f); delete mod; mod = nullptr; }\n'
             '        }\n'),
            ('    if (zip_read(tune, name, out)) return true;\n',
             '    if (zip_read(mod, name, out)) return true;\n    if (zip_read(tune, name, out)) return true;\n')):
        assert _s.count(_old) == 1, _old
        _s = _s.replace(_old, _new)
    _s = _s.replace('#include <cstdio>\n', '#include <cstdio>\n#include <cstdlib>\n', 1)
    (root / _OV).write_text(_s, encoding="utf-8")

edit(_M, '    A::set_text_rasterizer(rasterize);\n',
     '    A::set_text_rasterizer(rasterize);\n    setenv("SAART_MODS", (base + "/mods/mods.zip").c_str(), 1);\n')

# tela de mods no launcher
edit(_J, '        box.addView(gfx);\n', '''        box.addView(gfx);
        Button modsButton = new Button(this);
        modsButton.setText("Mods");
        modsButton.setOnClickListener(v -> startActivity(new Intent(this, Mods.class)));
        box.addView(modsButton);
''')

edit(_J, '    File original() {', r'''    /** Mods: importar, ordenar por prioridade e aplicar. Cada mod e uma pasta em mods/. */
    public static class Mods extends Activity {
        private static final int ZIP = 1, FOLDER = 2;

        private interface Job { String run() throws Exception; }

        private File root, mods;
        private final java.util.List<String> order = new java.util.ArrayList<>();  // "+nome" ou "-nome", o de cima vence
        private LinearLayout page;
        private boolean busy;

        @Override protected void onCreate(Bundle state) {
            super.onCreate(state);
            root = getExternalFilesDir(null);
            mods = new File(root, "mods");
            mods.mkdirs();
            page = new LinearLayout(this);
            page.setOrientation(LinearLayout.VERTICAL);
            page.setPadding(48, 48, 48, 48);
            ScrollView scroll = new ScrollView(this);
            scroll.setFitsSystemWindows(true);
            scroll.addView(page);
            setContentView(scroll);
            load();
        }

        private void load() {
            order.clear();
            try (java.io.BufferedReader r = new java.io.BufferedReader(new java.io.InputStreamReader(
                    new java.io.FileInputStream(new File(mods, "order.txt")), "UTF-8"))) {
                for (String l; (l = r.readLine()) != null; )
                    if (l.length() > 1 && new File(mods, l.substring(1)).isDirectory()) order.add(l);
            } catch (IOException e) { /* primeira vez */ }
            File[] found = mods.listFiles();  // pastas copiadas na mao tambem valem
            if (found != null)
                for (File f : found)
                    if (f.isDirectory() && !order.contains("+" + f.getName()) && !order.contains("-" + f.getName()))
                        order.add(0, "+" + f.getName());
            show();
        }

        private void save() {
            try (java.io.Writer w = new java.io.OutputStreamWriter(new FileOutputStream(new File(mods, "order.txt")), "UTF-8")) {
                for (String l : order) w.write(l + "\n");
            } catch (IOException e) {
                message(e.toString());
            }
        }

        private Button button(String text, Runnable then) {
            Button b = new Button(this);
            b.setText(text);
            b.setOnClickListener(v -> then.run());
            return b;
        }

        private void show() {
            page.removeAllViews();
            TextView help = new TextView(this);
            help.setText(t("O mod de cima tem prioridade. Depois de mudar algo, toque em Aplicar.\nEstrutura: os mesmos caminhos do OBB (data/...).",
                    "The top mod has priority. After any change, tap Apply.\nLayout: the same paths as in the OBB (data/...)."));
            page.addView(help);
            page.addView(button(t("Importar .zip", "Import .zip"), () -> pick(ZIP)));
            page.addView(button(t("Importar pasta", "Import folder"), () -> pick(FOLDER)));
            for (int i = 0; i < order.size(); i++) {
                final int at = i;
                final String name = order.get(i).substring(1);
                LinearLayout row = new LinearLayout(this);
                CheckBox on = new CheckBox(this);
                on.setText(name);
                on.setChecked(order.get(i).startsWith("+"));
                on.setOnCheckedChangeListener((v, is) -> {
                    order.set(at, (is ? "+" : "-") + name);
                    save();
                });
                row.addView(on, new LinearLayout.LayoutParams(0, -2, 1));
                row.addView(button("↑", () -> move(at, -1)), new LinearLayout.LayoutParams(130, -2));
                row.addView(button("↓", () -> move(at, 1)), new LinearLayout.LayoutParams(130, -2));
                row.addView(button("X", () -> new android.app.AlertDialog.Builder(this)
                        .setMessage(t("Apagar ", "Delete ") + name + "?")
                        .setPositiveButton(t("Apagar", "Delete"), (d, w) -> run(() -> {
                            delete(new File(mods, name));
                            return t("Apagado. Toque em Aplicar.", "Deleted. Tap Apply.");
                        }))
                        .setNegativeButton(t("Cancelar", "Cancel"), null).show()), new LinearLayout.LayoutParams(130, -2));
                page.addView(row);
            }
            page.addView(button(t("Aplicar", "Apply"), () -> {
                save();
                run(this::apply);
            }));
        }

        private void move(int at, int by) {
            if (at + by < 0 || at + by >= order.size()) return;
            java.util.Collections.swap(order, at, at + by);
            save();
            show();
        }

        /** Nomes das entradas do OBB e do SASRT+, por caminho em minusculas e tambem pelo "data/..." interno. */
        private java.util.Map<String, java.util.Set<String>> known() throws IOException {
            File original = new File(root, "original");
            java.util.List<File> zips = new java.util.ArrayList<>();
            File[] obbs = new File(original, "obb").listFiles();
            if (obbs != null)
                for (File f : obbs)
                    if (f.getName().toLowerCase(Locale.ROOT).endsWith(".obb")) zips.add(f);
            if (zips.isEmpty()) throw new IOException(t("importe o OBB primeiro", "import the OBB first"));
            for (String n : new String[] {"SAARTplus.zip", "SAARTplus_tune.zip"})
                if (new File(original, n).isFile()) zips.add(new File(original, n));
            java.util.Map<String, java.util.Set<String>> known = new java.util.HashMap<>();
            for (File f : zips) {
                try (ZipFile z = new ZipFile(f)) {
                    for (java.util.Enumeration<? extends ZipEntry> it = z.entries(); it.hasMoreElements(); ) {
                        String exact = it.nextElement().getName(), low = exact.toLowerCase(Locale.ROOT);
                        if (exact.endsWith("/") || exact.startsWith("SAARTPLUS_DELETE/")) continue;
                        alias(known, low, exact);
                        for (String head : new String[] {"data/common/", "data/hd/"})
                            if (low.startsWith(head + "data/")) alias(known, low.substring(head.length()), exact);
                    }
                }
            }
            return known;
        }

        private static void alias(java.util.Map<String, java.util.Set<String>> map, String key, String exact) {
            java.util.Set<String> s = map.get(key);
            if (s == null) map.put(key, s = new java.util.LinkedHashSet<>());
            s.add(exact);
        }

        private static void walk(File folder, String prefix, java.util.Map<String, File> into) {
            File[] all = folder.listFiles();
            if (all == null) return;
            for (File f : all) {
                if (f.isDirectory()) walk(f, prefix + f.getName() + "/", into);
                else into.put(prefix + f.getName(), f);
            }
        }

        private String apply() throws IOException {
            java.util.Map<String, java.util.Set<String>> known = known();
            java.util.Map<String, File> chosen = new java.util.LinkedHashMap<>();  // entrada -> arquivo do mod
            java.util.List<String> added = new java.util.ArrayList<>(), ignored = new java.util.ArrayList<>();
            int replaced = 0;
            for (String line : order) {  // o primeiro a pedir um arquivo fica com ele
                if (!line.startsWith("+")) continue;
                java.util.Map<String, File> own = new java.util.TreeMap<>();
                walk(new File(mods, line.substring(1)), "", own);
                for (java.util.Map.Entry<String, File> e : own.entrySet()) {
                    String path = e.getKey(), low = "/" + path.toLowerCase(Locale.ROOT);
                    int data = low.indexOf("/data/");  // a pasta que embrulha o mod fica de fora
                    if (data < 0) {
                        ignored.add(path);
                        continue;
                    }
                    String wanted = path.substring(data);
                    java.util.Set<String> targets = known.get(wanted.toLowerCase(Locale.ROOT));
                    if (targets == null) {
                        if (!chosen.containsKey(wanted)) {
                            chosen.put(wanted, e.getValue());
                            added.add(wanted);
                        }
                        continue;
                    }
                    for (String target : targets) {
                        if (chosen.containsKey(target)) continue;
                        chosen.put(target, e.getValue());
                        replaced++;
                    }
                }
            }
            File zip = new File(mods, "mods.zip"), part = new File(mods, "mods.zip.part");
            if (chosen.isEmpty()) {
                if (zip.exists() && !zip.delete()) throw new IOException("delete");
            } else {
                byte[] buf = new byte[1 << 16];
                // sem compressao: o port le direto os arquivos soltos dele
                try (java.util.zip.ZipOutputStream z = new java.util.zip.ZipOutputStream(
                        new java.io.BufferedOutputStream(new FileOutputStream(part)))) {
                    for (java.util.Map.Entry<String, File> e : chosen.entrySet()) {
                        java.util.zip.CRC32 crc = new java.util.zip.CRC32();
                        long size = 0;
                        try (InputStream in = new java.io.FileInputStream(e.getValue())) {
                            for (int n; (n = in.read(buf)) > 0; size += n) crc.update(buf, 0, n);
                        }
                        ZipEntry entry = new ZipEntry(e.getKey());
                        entry.setMethod(ZipEntry.STORED);
                        entry.setSize(size);
                        entry.setCompressedSize(size);
                        entry.setCrc(crc.getValue());
                        z.putNextEntry(entry);
                        try (InputStream in = new java.io.FileInputStream(e.getValue())) {
                            for (int n; (n = in.read(buf)) > 0; ) z.write(buf, 0, n);
                        }
                        z.closeEntry();
                    }
                }
                if (!part.renameTo(zip)) throw new IOException("rename");
            }
            StringBuilder s = new StringBuilder(t("Substituídos: ", "Replaced: ") + replaced
                    + t("\nNovos: ", "\nNew: ") + added.size() + t("\nIgnorados (fora de data/): ", "\nIgnored (not under data/): ") + ignored.size());
            added.addAll(ignored);
            for (int i = 0; i < added.size() && i < 8; i++) s.append("\n  ").append(added.get(i));
            return s.toString();
        }

        static void delete(File file) {
            File[] all = file.listFiles();
            if (all != null) for (File f : all) delete(f);
            file.delete();
        }

        private void message(String text) {
            new android.app.AlertDialog.Builder(this).setMessage(text).setPositiveButton("OK", null).show();
        }

        /** Trabalho longo fora da tela; o jogo nao pode estar rodando enquanto os arquivos mudam. */
        private void run(Job job) {
            if (busy) return;
            busy = true;
            android.app.ActivityManager manager = (android.app.ActivityManager) getSystemService(ACTIVITY_SERVICE);
            java.util.List<android.app.ActivityManager.RunningAppProcessInfo> running = manager.getRunningAppProcesses();
            if (running != null)
                for (android.app.ActivityManager.RunningAppProcessInfo p : running)
                    if (p.processName.endsWith(":game")) android.os.Process.killProcess(p.pid);
            final android.app.AlertDialog wait = new android.app.AlertDialog.Builder(this)
                    .setMessage(t("Trabalhando... não feche.", "Working... do not close.")).setCancelable(false).show();
            getWindow().addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);
            new Thread(() -> {
                String result;
                try {
                    result = job.run();
                } catch (Exception e) {
                    result = t("Falhou: ", "Failed: ") + e.getMessage();
                }
                final String text = result;
                runOnUiThread(() -> {
                    busy = false;
                    if (isDestroyed()) return;
                    wait.dismiss();
                    getWindow().clearFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);
                    load();
                    message(text);
                });
            }).start();
        }

        private void pick(int what) {
            Intent intent = new Intent(what == ZIP ? Intent.ACTION_OPEN_DOCUMENT : Intent.ACTION_OPEN_DOCUMENT_TREE);
            if (what == ZIP) intent.addCategory(Intent.CATEGORY_OPENABLE).setType("*/*");
            startActivityForResult(intent, what);
        }

        private String nameOf(Uri uri) {
            try (Cursor c = getContentResolver().query(uri, new String[] {OpenableColumns.DISPLAY_NAME}, null, null, null)) {
                if (c != null && c.moveToFirst())
                    return c.getString(0).replaceAll("(?i)\\.zip$", "").replaceAll("[/\\\\\\n]", "_");
            }
            return "mod";
        }

        @Override protected void onActivityResult(int what, int result, Intent data) {
            if (result != RESULT_OK || data == null || data.getData() == null) return;
            final Uri uri = data.getData();
            run(() -> {
                Uri top = what == FOLDER ? android.provider.DocumentsContract.buildDocumentUriUsingTree(
                        uri, android.provider.DocumentsContract.getTreeDocumentId(uri)) : uri;
                String name = nameOf(top).replaceFirst("^\\.+", "");
                if (name.isEmpty() || name.startsWith("mods.zip") || name.equals("order.txt")) name = "mod";
                File into = new File(mods, name);
                if (into.exists()) throw new IOException(t("já existe um mod com esse nome", "a mod with this name already exists"));
                File part = new File(root, "mod.part");
                delete(part);
                part.mkdirs();
                if (what == FOLDER) {
                    tree(uri, android.provider.DocumentsContract.getTreeDocumentId(uri), part);
                } else {
                    try (java.util.zip.ZipInputStream zip = new java.util.zip.ZipInputStream(getContentResolver().openInputStream(uri))) {
                        byte[] buf = new byte[1 << 16];
                        for (ZipEntry e; (e = zip.getNextEntry()) != null; ) {
                            File out = new File(part, e.getName().replace('\\', '/'));
                            if (!out.getCanonicalPath().startsWith(part.getCanonicalPath() + "/"))
                                throw new IOException(t("zip inválido", "invalid zip"));
                            if (e.isDirectory()) continue;
                            out.getParentFile().mkdirs();
                            try (OutputStream o = new FileOutputStream(out)) {
                                for (int n; (n = zip.read(buf)) > 0; ) o.write(buf, 0, n);
                            }
                        }
                    }
                }
                // se a pasta escolhida ja e a "data", ela continua com esse nome dentro do mod
                if (name.equalsIgnoreCase("data")) {
                    into.mkdirs();
                    if (!part.renameTo(new File(into, "data"))) throw new IOException("rename");
                } else if (!part.renameTo(into)) {
                    throw new IOException("rename");
                }
                return t("Importado: ", "Imported: ") + name + t(". Toque em Aplicar.", ". Tap Apply.");
            });
        }

        private void tree(Uri uri, String id, File into) throws IOException {
            Uri children = android.provider.DocumentsContract.buildChildDocumentsUriUsingTree(uri, id);
            String[] columns = {android.provider.DocumentsContract.Document.COLUMN_DOCUMENT_ID,
                    android.provider.DocumentsContract.Document.COLUMN_DISPLAY_NAME,
                    android.provider.DocumentsContract.Document.COLUMN_MIME_TYPE};
            byte[] buf = new byte[1 << 16];
            try (Cursor c = getContentResolver().query(children, columns, null, null, null)) {
                while (c != null && c.moveToNext()) {
                    String name = c.getString(1);
                    if (name.contains("/") || name.equals("..") || name.equals(".")) continue;
                    File out = new File(into, name);
                    if (android.provider.DocumentsContract.Document.MIME_TYPE_DIR.equals(c.getString(2))) {
                        out.mkdirs();
                        tree(uri, c.getString(0), out);
                    } else {
                        try (InputStream in = getContentResolver().openInputStream(
                                     android.provider.DocumentsContract.buildDocumentUriUsingTree(uri, c.getString(0)));
                             OutputStream o = new FileOutputStream(out)) {
                            for (int n; (n = in.read(buf)) > 0; ) o.write(buf, 0, n);
                        }
                    }
                }
            }
        }
    }

    File original() {''')

edit(_MAN, '        <activity android:name=".LauncherActivity$Game"',
     '        <activity android:name=".LauncherActivity$Mods" android:exported="false"\n'
     '            android:configChanges="orientation|screenSize|screenLayout|keyboard|keyboardHidden|navigation|uiMode"\n'
     '            android:theme="@android:style/Theme.DeviceDefault"/>\n'
     '        <activity android:name=".LauncherActivity$Game"')
print("patch.py: mod loader e multiplayer ok")

# ---- graficos: VSync, limitador de quadros e mais ajustes na pagina do launcher ----
import re
edit("runtime/host_config.h", "    bool vsync = false;", "    bool frame_limit = false;  // Android: segura cada quadro por 1 / race_fps nas corridas\n    bool vsync = false;")
_GL = "runtime/gles_host.cpp"
edit(_GL, "        {\n            PerfScope swap_(kPerfSwap);\n",
     r'''        if (host_config().frame_limit && host_config().racing_now && host_config().race_fps >= 20.0f) {
            // limitador: quadros em intervalos iguais (o passo da fisica ja e 1 / race_fps)
            static std::chrono::steady_clock::time_point next;
            const auto period = std::chrono::duration_cast<std::chrono::steady_clock::duration>(
                std::chrono::duration<double>(1.0 / host_config().race_fps));
            const auto now = std::chrono::steady_clock::now();
            next += period;
            if (next < now || next > now + period) next = now;  // atrasado ou primeiro quadro: nao acumula
            else std::this_thread::sleep_until(next);
        }
        {
            PerfScope swap_(kPerfSwap);
''')
_s = (root / _GL).read_text(encoding="utf-8")
if "#include <thread>" not in _s:
    (root / _GL).write_text(_s.replace("#include <", "#include <thread>\n#include <", 1), encoding="utf-8")

edit(_M, '        cfg.save_value = nullptr;  // quem manda e a pagina do launcher\n',
     r'''        cfg.vsync = g("vsync", 0) != 0;
        cfg.frame_limit = g("limite", 0) != 0;
        cfg.fsr_sharpness = g("nitidez", cfg.fsr_sharpness);
        cfg.bloom_strength = g("forcabloom", cfg.bloom_strength);
        cfg.contact_shade = full && g("contato", 1) != 0;
        cfg.dbg_live_lights = full && g("lampadas", 1) != 0;
        cfg.water_waves = g("ondas", cfg.water_waves);
        cfg.save_value = nullptr;  // quem manda e a pagina do launcher
''')

_s = (root / _J).read_text(encoding="utf-8")
if '{"vsync",' not in _s:
    _rows = '''        {"vsync", "VSync", "VSync", "0:Off|1:On"},
        {"limite", "Limitador de quadros (usa o FPS escolhido)", "Frame limiter (uses the chosen FPS)", "0:Off|1:On"},
        {"nitidez", "Nitidez do FSR", "FSR sharpness", "0:0%|0.5:50%|1:100%"},
        {"forcabloom", "Intensidade do brilho", "Bloom strength", "0.25:25%|0.5:50%|0.75:75%|1:100%"},
        {"contato", "Sombra sob os karts (só luz PC)", "Shade under karts (PC light only)", "0:Off|1:On"},
        {"lampadas", "Luzes dinâmicas (só luz PC)", "Dynamic lights (PC light only)", "0:Off|1:On"},
        {"ondas", "Ondas da água do PC", "PC water swells", "0:Off|1:100%|2:200%"},
'''
    _a = _s.index("    static final String[][] GFX = {")
    _b = _s.index("\n    };\n", _a) + 1
    _s = _s[:_b] + _rows + _s[_b:]
    # cada nivel / perfil ganha os valores das linhas novas, na mesma ordem
    _a = _s.index("    static final String[][] PRESETS = {")
    _b = _s.index("\n    };\n", _a)
    _block, _n = re.subn(r'("[01](?: [0-9.]+){18})"\}', r'\1 0 0 1 0.5 1 1 2"}', _s[_a:_b])
    assert _n >= 10 and _n == _s[_a:_b].count('{"'), "perfis de graficos mudaram"
    _s = _s[:_a] + _block + _s[_b:]
    _old = '{"aa", "Efeitos", "Effects"},'
    assert _s.count(_old) == 1, "secoes de graficos"
    _s = _s.replace(_old, _old + ' {"vsync", "Quadros e extras", "Frames and extras"},')
    (root / _J).write_text(_s, encoding="utf-8")
print("patch.py: graficos (vsync e limitador) ok")

# ---- 32 bits (armeabi-v7a), EXPERIMENTAL ----
# O mesmo codigo recompilado, com o mapa de memoria do jogo compactado para caber num processo de 32 bits.
if PLATFORM == "android-armv7":
    _LAY = "runtime/guest_layout.h"
    edit(_LAY, "constexpr uint32_t kHeapBase = 0x10000000;\nconstexpr uint32_t kHeapLimit = 0x70000000;\n",
         "constexpr uint32_t kHeapBase = 0x01000000;   // 32 bits: heap de 624 MiB\n"
         "constexpr uint32_t kHeapLimit = 0x28000000;\n")
    edit(_LAY, "constexpr uint32_t kMainStackTop = 0x7F000000;", "constexpr uint32_t kMainStackTop = 0x30000000;")
    edit("runtime/guest_memory.h", "static constexpr uint64_t kSmallSpaceSize = 1ull << 31;",
         "static constexpr uint64_t kSmallSpaceSize = 0x30000000ull;  // 32 bits: 768 MiB")
    _MEM = "runtime/guest_memory.cpp"
    edit(_MEM, "    if (!force_small)\n        base_ =", "    if (!force_small && sizeof(void*) > 4)\n        base_ =")
    # guarda pequena: nao gastar outro bloco grande do pouco espaco de enderecos
    edit(_MEM, "for (uint64_t g = kSmallSpaceSize; g >=", "for (uint64_t g = 64ull << 20; g >=")
    # 1 << 32 nao cabe em uintptr_t de 32 bits
    for _f in ("runtime/gl_shadows.cpp", "runtime/gles_host.cpp"):
        _s = (root / _f).read_text(encoding="utf-8")
        (root / _f).write_text(_s.replace("uintptr_t(1) << 32", "uint64_t(1) << 32"), encoding="utf-8")
    # arquivos grandes (OBB + SASRT+ podem passar de 2 GiB). fseeko de 64 bits so existe no Android 7 em 32 bits,
    # entao o OBB virtual le direto pelo descritor com lseek64/read (desde o Android 5).
    _s = (root / _OV).read_text(encoding="utf-8")
    _s = _s.replace("std::fseek(", "seek64(").replace("std::fread(", "read64(").replace("(uint64_t)std::ftell(f)", "tell64(f)")
    _s = "\n".join(_l.replace("(long)", "(off64_t)") if "seek64(" in _l else _l for _l in _s.split("\n"))
    _helpers = r"""
// 32 bits: offsets de 64 bits sem stdio (todas as leituras destes arquivos passam por aqui)
static int seek64(std::FILE* f, off64_t off, int whence) { return lseek64(fileno(f), off, whence) < 0 ? -1 : 0; }
static uint64_t tell64(std::FILE* f) { return (uint64_t)lseek64(fileno(f), 0, SEEK_CUR); }
static size_t read64(void* dst, size_t size, size_t count, std::FILE* f) {
    size_t done = 0;
    const size_t want = size * count;
    while (done < want) {
        const ssize_t r = ::read(fileno(f), (uint8_t*)dst + done, want - done);
        if (r <= 0) break;
        done += (size_t)r;
    }
    return size ? done / size : 0;
}
"""
    assert _s.count("namespace guest {\n") >= 1 and "std::ftell(" not in _s
    _s = _s.replace("namespace guest {\n", "#include <sys/types.h>\n#include <unistd.h>\n" + _helpers + "\nnamespace guest {\n", 1)
    (root / _OV).write_text(_s, encoding="utf-8")
    print("patch.py: 32 bits (experimental) ok")

# ---- Android TV: banner e entrada na tela inicial (os recursos sao gerados no build.yml) ----
edit(_MAN, 'android:isGame="true"', 'android:isGame="true" android:banner="@drawable/banner"')
edit(_MAN, '                <category android:name="android.intent.category.LAUNCHER"/>\n',
     '                <category android:name="android.intent.category.LAUNCHER"/>\n'
     '                <category android:name="android.intent.category.LEANBACK_LAUNCHER"/>\n')
edit(_MAN, '    <uses-permission android:name="android.permission.INTERNET"/>\n',
     '    <uses-permission android:name="android.permission.INTERNET"/>\n'
     '    <uses-feature android:name="android.software.leanback" android:required="false"/>\n'
     '    <uses-feature android:name="android.hardware.touchscreen" android:required="false"/>\n')
print("patch.py: Android TV ok")

# ---- controle e controle remoto de TV: cursor nos menus (o mesmo do iOS) ----
edit(_M, '#include "gl_bridge.h"\n', '#include "gl_bridge.h"\n#include "pad_cursor.h"\n')
edit(_M, 'int32_t on_input(android_app*, AInputEvent* e) {\n', r'''// so a thread do looper mexe nisto
float g_axes[48];
bool g_pad = false, g_remote = false, g_pad_a = false, g_ok = false;
bool g_up = false, g_down = false, g_left = false, g_right = false;

void pad_poll() {
    if (!g_booted) return;
    float a[48];
    std::memcpy(a, g_axes, sizeof a);
    bool button = g_pad_a || g_ok;
    bool gas = false, brake = false;
    if (g_remote) {
        const bool driving = guest::gl_play_state() == 0;
        a[0] = (float)((int)g_right - (int)g_left);
        a[1] = driving ? 0.0f : (float)((int)g_down - (int)g_up);
        brake = driving && g_down;
        gas = driving && !g_down;  // controle remoto: acelera sozinho
    }
    const double now = std::chrono::duration<double>(std::chrono::steady_clock::now().time_since_epoch()).count();
    guest::pad_cursor_update(now, g_pad, &a[0], &a[1], &button);
    static bool sent_a = false, sent_gas = false, sent_brake = false;
    static float sent[48];
    if (gas) a[18] = 1.0f;    // gatilho direito
    if (brake) a[17] = 1.0f;  // gatilho esquerdo
    if (std::memcmp(a, sent, sizeof a) != 0) { A::push_joystick(a); std::memcpy(sent, a, sizeof a); }
    if (button != sent_a) A::push_key(button ? 0 : 1, AKEYCODE_BUTTON_A), sent_a = button;
    if (gas != sent_gas) A::push_key(gas ? 0 : 1, AKEYCODE_BUTTON_R2), sent_gas = gas;
    if (brake != sent_brake) A::push_key(brake ? 0 : 1, AKEYCODE_BUTTON_L2), sent_brake = brake;
}

// true: a tecla fica para o pad_poll
bool pad_key(AInputEvent* e, int k) {
    const bool down = AKeyEvent_getAction(e) == AKEY_EVENT_ACTION_DOWN;
    const bool gamepad = (AInputEvent_getSource(e) & AINPUT_SOURCE_GAMEPAD) == AINPUT_SOURCE_GAMEPAD;
    if (k == AKEYCODE_BUTTON_A) { g_pad = true, g_pad_a = down; return true; }
    if (gamepad) { g_pad = true, g_remote = false; return false; }
    bool* dir = k == AKEYCODE_DPAD_UP ? &g_up : k == AKEYCODE_DPAD_DOWN ? &g_down
              : k == AKEYCODE_DPAD_LEFT ? &g_left : k == AKEYCODE_DPAD_RIGHT ? &g_right
              : (k == AKEYCODE_DPAD_CENTER || k == AKEYCODE_ENTER) ? &g_ok : nullptr;
    if (dir) {
        *dir = down, g_pad = g_remote = true;
        guest::gl_set_gamepad_connected(true);
        return true;
    }
    if (k == AKEYCODE_MEDIA_PLAY_PAUSE) { A::push_key(AKeyEvent_getAction(e), AKEYCODE_BUTTON_START); return true; }
    return false;
}

int32_t on_input(android_app*, AInputEvent* e) {
''')
edit(_M, '        A::push_key(AKeyEvent_getAction(e), k);\n        return 1;\n',
     '        if (!pad_key(e, k)) A::push_key(AKeyEvent_getAction(e), k);\n        return 1;\n')
edit(_M, '        guest::gl_set_gamepad_connected(true);\n        A::push_joystick(ax);\n',
     '        guest::gl_set_gamepad_connected(true);\n        std::memcpy(g_axes, ax, sizeof g_axes);\n        g_pad = true, g_remote = false;\n')
edit(_M, '    guest::gl_set_gamepad_connected(false);  // tocou na tela: botoes de toque voltam\n',
     '    guest::gl_set_gamepad_connected(false);  // tocou na tela: botoes de toque voltam\n    g_pad = g_remote = false;\n    guest::pad_cursor_finger();\n')
edit(_M, '        pump(16);\n        poll_rotation();\n', '        pump(16);\n        pad_poll();\n        poll_rotation();\n')
# gamepad no Android: gatilhos tambem como L2/R2 (como no iOS: so com os eixos nao acelerava nem freava) e o
# direcional, que o Xbox 360 manda como eixo (HAT) e nao como tecla
edit(_M, '    if (std::memcmp(a, sent, sizeof a) != 0) { A::push_joystick(a);',
     r"""    if (!g_remote) {
        a[17] = std::max(a[17], a[23]);  // alguns controles mandam BRAKE / GAS no lugar dos gatilhos
        a[18] = std::max(a[18], a[22]);
        brake = a[17] > 0.3f;
        gas = a[18] > 0.3f;
    }
    const bool hat[4] = {a[16] < -0.5f, a[16] > 0.5f, a[15] < -0.5f, a[15] > 0.5f};
    const int hat_key[4] = {AKEYCODE_DPAD_UP, AKEYCODE_DPAD_DOWN, AKEYCODE_DPAD_LEFT, AKEYCODE_DPAD_RIGHT};
    static bool sent_hat[4];
    for (int i = 0; i < 4; ++i)
        if (hat[i] != sent_hat[i]) A::push_key(hat[i] ? 0 : 1, hat_key[i]), sent_hat[i] = hat[i];
    if (std::memcmp(a, sent, sizeof a) != 0) { A::push_joystick(a);""")
print("patch.py: controle remoto e cursor ok")

# ---- foto dos amigos na sala (LAN/VPN/Bluetooth): cada aparelho manda a sua foto, em 128x128, por um canal UDP proprio ----
# v2: a foto fica chaveada pelo IP do peer (from.sin_addr), NAO pelo nome: nomes iguais/truncados em 15 nao colidem mais.
# O nome do pacote vira so dica; a vaga do jogo e resolvida por nome exato -> posicao entre as vagas remotas -> foto unica (sole).
edit(_IO, '}  // namespace lan\n', r'''
constexpr uint16_t kPhotoPort = 45871;
constexpr int kSide = 128, kChunk = 1024, kChunks = kSide * kSide * 3 / kChunk;  // 48 pedacos
struct Packet {
    char magic[4];  // "SFT1"
    uint8_t type, idx;  // type: 1 = pedaco, 2 = recebi tudo
    uint8_t hash[4];
    char name[16];
    uint8_t data[kChunk];
};
constexpr size_t kHead = sizeof(Packet) - kChunk;
struct Photo { uint32_t hash = 0; uint64_t got = 0; std::vector<uint8_t> rgb; std::string name; uint32_t ip = 0; bool done() const { return got == (1ull << kChunks) - 1; } };
std::set<uint32_t> peers;            // IPs que ja mandaram pacotes do jogo (protegido por mu)
std::map<uint32_t, Photo> photos;       // IP do peer (sin_addr) -> foto (protegido por mu)
std::vector<uint32_t> peer_order;       // IPs na ordem em que mandaram foto (protegido por mu)

bool my_photo(std::vector<uint8_t>* rgb, uint32_t* hash) {
    const char* path = std::getenv("SAART_AVATAR");
    FILE* f = path ? std::fopen(path, "rb") : nullptr;
    if (!f) return false;
    std::vector<uint8_t> raw(256 * 256 * 4);
    const bool ok = std::fread(raw.data(), 1, raw.size(), f) == raw.size();
    std::fclose(f);
    if (!ok) return false;
    rgb->resize(kSide * kSide * 3);
    uint32_t h = 2166136261u;
    for (int y = 0; y < kSide; y++)
        for (int x = 0; x < kSide; x++)
            for (int k = 0; k < 3; k++) {  // media de 2x2
                const size_t p = (size_t)(y * 2 * 256 + x * 2) * 4 + k;
                const uint8_t v = (uint8_t)((raw[p] + raw[p + 4] + raw[p + 1024] + raw[p + 1028]) / 4);
                (*rgb)[(size_t)(y * kSide + x) * 3 + k] = v;
                h = (h ^ v) * 16777619u;
            }
    *hash = h;
    return true;
}

void photo_thread() {
    const int s = ::socket(AF_INET, SOCK_DGRAM, 0);
    sockaddr_in me{};
    me.sin_family = AF_INET;
    me.sin_port = htons(kPhotoPort);
    const timeval tv{0, 200000};
    if (s < 0 || ::bind(s, (const sockaddr*)&me, sizeof me) != 0) {
        std::fprintf(stderr, "[foto] canal da foto nao abriu\n");
        if (s >= 0) ::close(s);
        return;
    }
    ::setsockopt(s, SOL_SOCKET, SO_RCVTIMEO, &tv, sizeof tv);
    using clock = std::chrono::steady_clock;
    std::map<uint32_t, clock::time_point> acked;  // IP -> quando confirmou
    std::vector<uint8_t> mine;
    uint32_t myhash = 0;
    const bool have = my_photo(&mine, &myhash);
    const char* nm = std::getenv("SAART_NAME");
    const std::string myname = std::string(nm ? nm : "Player").substr(0, 15);
    clock::time_point last{};
    for (;;) {
        Packet p{};
        sockaddr_in from{};
        socklen_t fl = sizeof from;
        const ssize_t r = recv(s, &p, sizeof p, 0, &from, &fl);
        if (r >= (ssize_t)kHead && std::memcmp(p.magic, "SFT1", 4) == 0) {
            uint32_t h;
            std::memcpy(&h, p.hash, 4);
            if (p.type == 2 && h == myhash) acked[from.sin_addr.s_addr] = clock::now();
            if (p.type == 1 && p.idx < kChunks && r == (ssize_t)sizeof p) {
                const std::string who(p.name, ::strnlen(p.name, 15));
                uint32_t ip = from.sin_addr.s_addr;
                if (ip == htonl(INADDR_LOOPBACK)) ip ^= (h & 0x00FFFFFFu);  // BT/loopback: separa pelo hash da foto
                bool done;
                {
                    std::lock_guard<std::mutex> lk(mu);
                    if (photos.size() >= 16 && !photos.count(ip)) continue;
                    Photo& ph = photos[ip];
                    if (ph.rgb.empty()) peer_order.push_back(ip);
                    if (ph.hash != h || ph.rgb.empty()) ph.hash = h, ph.got = 0, ph.rgb.assign(kSide * kSide * 3, 0);
                    ph.name = who;
                    ph.ip = ip;
                    std::memcpy(&ph.rgb[(size_t)p.idx * kChunk], p.data, kChunk);
                    ph.got |= 1ull << p.idx;
                    done = ph.done();
                }
                if (done) {
                    Packet a = p;
                    a.type = 2;
                    send(s, &a, kHead, 0, from);
                }
            }
        }
        if (!have || clock::now() - last < std::chrono::seconds(1)) continue;
        last = clock::now();
        std::vector<uint32_t> to;
        {
            std::lock_guard<std::mutex> lk(mu);
            to.assign(peers.begin(), peers.end());
        }
        for (uint32_t ip : to) {
            auto it = acked.find(ip);  // reenvia a cada 30 s: o amigo pode ter reaberto o jogo
            if (it != acked.end() && last - it->second < std::chrono::seconds(30)) continue;
            sockaddr_in t = me;
            t.sin_addr.s_addr = ip;
            Packet o{};
            std::memcpy(o.magic, "SFT1", 4);
            o.type = 1;
            std::memcpy(o.hash, &myhash, 4);
            std::memcpy(o.name, myname.data(), myname.size());
            for (int i = 0; i < kChunks; i++) {
                o.idx = (uint8_t)i;
                std::memcpy(o.data, &mine[(size_t)i * kChunk], kChunk);
                send(s, &o, sizeof o, 0, t);
                ::usleep(3000);
            }
        }
    }
}

void note_peer(uint32_t ip) {
    if (ip == htonl(INADDR_LOOPBACK)) return;
    static std::set<uint32_t> own;
    static std::chrono::steady_clock::time_point listed{};
    std::lock_guard<std::mutex> lk(mu);
    if (std::chrono::steady_clock::now() - listed > std::chrono::seconds(5)) {
        listed = std::chrono::steady_clock::now();
        own.clear();
        for (const Iface& i : ifaces()) own.insert(i.ip);
    }
    if (own.count(ip) || (bt() && ip == bt_ip(bt())) || peers.size() >= 16) return;
    static bool started = false;
    peers.insert(ip);
    if (!started) started = true, std::thread(photo_thread).detach();
}
}  // namespace lan

extern "C" const uint8_t* saart_photo_override = nullptr;  // usada pelo jni.cpp no lugar do avatar.rgba

// Foto do amigo em 256x256 RGBA, chaveada pelo IP do peer.
// remote_index: posicao desta vaga entre as vagas remotas (0 = primeiro amigo a entrar).
// Ordem de resolucao: 1) nome declarado no pacote bate com o nome da vaga;
// 2) peer_order[remote_index] (cobre nome truncado/diferente); 3) sole: uma foto so.
extern "C" int saart_peer_photo_at(const char* name, int remote_index, int sole, uint8_t* rgba, uint32_t* hash) {
    std::lock_guard<std::mutex> lk(lan::mu);
    const std::string want(name ? name : "");
    const lan::Photo* found = nullptr;
    if (!want.empty())
        for (const auto& kv : lan::photos)
            if (kv.second.done() && kv.second.name == want) { found = &kv.second; break; }
    if (!found && remote_index >= 0) {
        int idx = 0;
        for (uint32_t ip : lan::peer_order) {
            auto it = lan::photos.find(ip);
            if (it == lan::photos.end()) continue;
            if (idx == remote_index) {
                if (it->second.done()) {
                    found = &it->second;
                    std::fprintf(stderr, "[foto] vaga remota %d resolvida por posicao (ip %08x, nome pacote '%s', nome vaga '%s')\n",
                                 remote_index, ip, it->second.name.c_str(), want.c_str());
                }
                break;
            }
            idx++;
        }
    }
    if (!found && sole && lan::photos.size() == 1) {
        const auto& kv = *lan::photos.begin();
        if (kv.second.done()) found = &kv.second;
    }
    if (!found) return 0;
    *hash = found->hash;
    if (rgba)
        for (int y = 0; y < 256; y++)
            for (int x = 0; x < 256; x++) {
                const uint8_t* s = &found->rgb[(size_t)((y / 2) * lan::kSide + x / 2) * 3];
                uint8_t* d = rgba + (size_t)(y * 256 + x) * 4;
                d[0] = s[0], d[1] = s[1], d[2] = s[2], d[3] = 255;
            }
    return 1;
}
extern "C" int saart_peer_photo(const char* name, int sole, uint8_t* rgba, uint32_t* hash) {
    return saart_peer_photo_at(name, -1, sole, rgba, hash);
}
namespace lan {
}  // namespace lan
''')
edit(_IO, '#include <cerrno>\n', '#include <cerrno>\n#include <thread>\n')
# anota de quem chegam os pacotes do jogo (so no socket do jogo, nao no canal da foto)
edit(_IO, "const ssize_t r = lan::recv(s, g_guest_mem + c->r[1], c->r[2], (int)c->r[3], &a, &al);",
     "const ssize_t r = lan::recv(s, g_guest_mem + c->r[1], c->r[2], (int)c->r[3], &a, &al);\n            if (r > 0) lan::note_peer(a.sin_addr.s_addr);")

# o Java simulado entrega a foto do amigo quando pedido
edit(_JNI, '        const bool ok = f && std::fread(raw.data(), 1, raw.size(), f) == raw.size();\n        if (f) std::fclose(f);\n',
     '        bool ok = f && std::fread(raw.data(), 1, raw.size(), f) == raw.size();\n        if (f) std::fclose(f);\n'
     '        if (saart_photo_override) std::memcpy(raw.data(), saart_photo_override, raw.size()), ok = true;\n')
edit(_JNI, '// ---- the Java side: answers by method name ----\n',
     'extern "C" const uint8_t* saart_photo_override;\n// ---- the Java side: answers by method name ----\n')

# vaga remota: cria a textura com a foto recebida, usando uma copia do objeto do usuario local
_MT = "runtime/mobile_tour.cpp"
edit(_MT, 'uint32_t g_my_picture = 0;  // SlTexture* criado a partir da mesma foto usada na licenca\n',
     r'''uint32_t g_my_picture = 0;  // SlTexture* criado a partir da mesma foto usada na licenca
uint32_t g_user = 0;        // SumoUser_Platform local
uint32_t friend_picture(CPUState* c, uint32_t slot) {
    if (!g_user) return 0;
    const uint32_t p = guest_invoke(c, 0x00562cfc, {slot});  // Network_LobbyGetPlayerName
    if (!p) return 0;
    const std::string name(reinterpret_cast<const char*>(g_guest_mem + p), ::strnlen(reinterpret_cast<const char*>(g_guest_mem + p), 15));
    int players = 0, remote_index = -1;
    for (uint32_t i = 0; i < 4; ++i) {
        const uint32_t q = guest_invoke(c, 0x00562cfc, {i});
        const bool filled = q && g_guest_mem[q] != 0;
        const bool mine = filled && guest_invoke(c, 0x00562e9c, {i}) != 0;  // Network_LobbyIsLocal
        players += filled;
        if (filled && !mine) {
            remote_index++;
            if (i == slot) break;
        }
    }
    uint32_t hash = 0;
    if (!saart_peer_photo_at(name.c_str(), remote_index, players == 2, nullptr, &hash)) return 0;
    static std::map<uint32_t, uint32_t> made;  // hash da foto -> SlTexture*
    auto it = made.find(hash);
    if (it != made.end()) return it->second;
    const uint32_t fake = guest_malloc(0x200);  // objeto temporario; o jogo conserva a textura
    if (!fake) return 0;
    std::memcpy(g_guest_mem + fake, g_guest_mem + g_user, 0x200);
    g_guest_mem[fake + 0x9c] = 0;  // nao liberar a textura do jogador local
    std::memset(g_guest_mem + fake + 0x98, 0, 4);
    std::vector<uint8_t> rgba(256 * 256 * 4);
    saart_peer_photo_at(name.c_str(), remote_index, players == 2, rgba.data(), &hash);
    const uint32_t mine = g_user;
    saart_photo_override = rgba.data();
    guest_invoke(c, 0x003fa59c, {fake});
    saart_photo_override = nullptr;
    g_user = mine;
    const uint32_t tex = ld32(fake + 0x98);
    host_log("[foto] textura do amigo " + name + " " + std::to_string(tex) + "\n");
    if (tex) made[hash] = tex;
    return tex;
}
''')
edit(_MT, '    fn_003fa59c_orig(c);\n    g_my_picture = ld32(self + 0x88);\n',
     '    fn_003fa59c_orig(c);\n    if (!saart_photo_override) g_user = self, g_my_picture = ld32(self + 0x98);\n')
edit(_MT, '    c->r[0] = slot;\n    c->r[14] = lr;\n    fn_00562dd0_orig(c);\n',
     '    if (!local) {\n        const CPUState saved = *c;\n        const uint32_t tex = friend_picture(c, slot);\n        *c = saved;\n'
     '        if (tex) {\n            c->r[0] = tex;\n            c->r[15] = lr;\n            return;\n        }\n    }\n'
     '    c->r[0] = slot;\n    c->r[14] = lr;\n    fn_00562dd0_orig(c);\n')
_p = root / _MT
_s = _p.read_text()
if "saart_peer_photo(const char*" not in _s:
    # declaracoes globais, antes do primeiro namespace do arquivo
    _i = _s.index("namespace")
    _p.write_text(_s[:_i] + '#include <map>\nextern "C" const uint8_t* saart_photo_override;\n'
                  'extern "C" int saart_peer_photo(const char* name, int sole, uint8_t* rgba, uint32_t* hash);\n'
                  'extern "C" int saart_peer_photo_at(const char* name, int remote_index, int sole, uint8_t* rgba, uint32_t* hash);\n\n' + _s[_i:])
print("patch.py: foto dos amigos na sala ok")

# ---- v3: a SUA vaga na sala (host sozinho): nome e foto ----
# Sintoma (relato do dono): criando a sala e sozinho nela, a vaga 1
# continua "Player 1" e sem foto. Duas causas no caminho local:
# 1) NOME: a sala desenha o nome via Network_LobbyGetPlayerName(vaga)
#    (0x00562cfc). O hook atual (net_local_name, NetLocals::GetName)
#    so troca o texto guardado no registro interno
#    (self + i*0x70 + 0x10) quando ele comeca com "Player" -- mas a
#    vaga local guarda "Player 1", e a copia que a sala le nao e esse
#    registro. Resultado: "Player 1" intacto na sala (a corrida usa
#    race_player_name e funciona). Correcao: hook tambem em
#    LobbyGetPlayerName; se a vaga e local (LobbyIsLocal) e o texto
#    comeca com "Player", substitui por SAART_NAME (ate 15 letras,
#    igual ao license_name). Nome de amigo nunca e tocado.
# 2) FOTO: lobby_picture so devolve g_my_picture quando
#    CreateProfilePicture (0x003fa59c) ja rodou uma vez e guardou a
#    textura em self+0x98. Sozinho na sala, esse caminho pode nunca
#    disparar antes da tela desenhar (o jogo so cria a foto no cartao
#    de licenca). Correcao: se a vaga e local, nao ha textura ainda,
#    mas ja conhecemos o SumoUser_Platform local (g_user, guardado em
#    picture_created), forca CreateProfilePicture(g_user) na hora --
#    ela chama GetProfilePicture no jni.cpp, que le o avatar.rgba --
#    e devolve a textura recem-criada. Sem avatar.rgba, a chamada
#    devolve 0 e o comportamento antigo (vazio) e mantido.
#    So roda uma vez: depois disso g_my_picture != 0.
_ov.write_text(_ov.read_text().rstrip("\n") + "\n0x00562cfc        _Z26Network_LobbyGetPlayerNamej        nome da sua vaga na sala\n")
edit(_MT, "void fn_004c34d0_orig(CPUState* c);\n",
     "void fn_00562cfc_orig(CPUState* c);\nextern void (*override_fn_00562cfc)(CPUState* c);\n"
     "void fn_004c34d0_orig(CPUState* c);\n")
edit(_MT, "    if (local && g_my_picture) {\n        c->r[0] = g_my_picture;\n        c->r[15] = lr;\n        return;\n    }\n",
     '''    if (local && !g_my_picture && g_user) {
        // sozinho na sala: CreateProfilePicture ainda nao rodou (ela so
        // roda no cartao de licenca); forca agora a partir do usuario local
        guest_invoke(c, 0x003fa59c, {g_user});
        host_log("[foto] vaga local: textura forcada " + std::to_string(g_my_picture) + "\\n");
    }
    if (local && g_my_picture) {
        c->r[0] = g_my_picture;
        c->r[15] = lr;
        return;
    }
''')
edit(_MT, "void lobby_picture(CPUState* c) {",
     r'''void lobby_name(CPUState* c) {  // Network_LobbyGetPlayerName(vaga) -> const char*
    const uint32_t slot = c->r[0], lr = c->r[14];
    fn_00562cfc_orig(c);
    if (guest_invoke(c, 0x00562e9c, {slot}))  // Network_LobbyIsLocal: so a sua vaga
        license_name(c->r[0], "Player");
    c->r[15] = lr;
}
void lobby_picture(CPUState* c) {''')
edit(_MT, "    override_fn_00562dd0 = lobby_picture;\n",
     "    override_fn_00562dd0 = lobby_picture;\n    override_fn_00562cfc = lobby_name;\n")
edit(_MT, "    if (!saart_photo_override) g_user = self, g_my_picture = ld32(self + 0x98);\n",
     '''    if (!saart_photo_override) {
        g_user = self;
        g_my_picture = ld32(self + 0x98);
        if (!g_my_picture) g_my_picture = ld32(self + 0x88);  // offset do patch original
    }
''')
edit(_MT, '        guest_invoke(c, 0x003fa59c, {g_user});\n',
     '''        guest_invoke(c, 0x003fa59c, {g_user});
        if (!g_my_picture) g_my_picture = ld32(g_user + 0x98);
        if (!g_my_picture) g_my_picture = ld32(g_user + 0x88);
''')
print("patch.py: v3 nome/foto da vaga local (host sozinho) ok")

# ---- foto na sala some ao trocar de tela: nao reaproveitar a textura entre visitas ----
# O jogo descarta a textura quando a sala fecha; o ponteiro guardado ficava velho.
# Cada nova visita a sala (> 500 ms sem desenhar) cria uma textura nossa, numa copia
# do objeto do usuario, que o usuario nunca libera.
edit(_MT, "void lobby_picture(CPUState* c) {", r"""uint32_t fresh_local_picture(CPUState* c) {
    const uint32_t fake = guest_malloc(0x200);
    if (!fake) return 0;
    std::memcpy(g_guest_mem + fake, g_guest_mem + g_user, 0x200);
    g_guest_mem[fake + 0x9c] = 0;
    std::memset(g_guest_mem + fake + 0x98, 0, 4);
    const CPUState saved = *c;
    const uint32_t user = g_user, mine = g_my_picture;
    guest_invoke(c, 0x003fa59c, {fake});  // o hook picture_created roda aqui
    *c = saved;
    g_user = user, g_my_picture = mine;
    uint32_t tex = ld32(fake + 0x98);
    if (!tex) tex = ld32(fake + 0x88);
    return tex;
}
bool new_lobby_visit() {
    static std::chrono::steady_clock::time_point last{};
    const auto now = std::chrono::steady_clock::now();
    const bool fresh = now - last > std::chrono::milliseconds(500);
    last = now;
    return fresh;
}
void lobby_picture(CPUState* c) {""")
edit(_MT, "    if (local && !g_my_picture && g_user) {\n", """    static bool stale = false;
    if (new_lobby_visit()) stale = true, g_friend_pictures.clear();
    if (local && stale && g_user) {
        stale = false;
        g_my_picture = fresh_local_picture(c);
        host_log("[foto] sala reaberta, textura nova " + std::to_string(g_my_picture) + "\\n");
    }
    if (local && !g_my_picture && g_user) {
""")
edit(_MT, "    static std::map<uint32_t, uint32_t> made;  // hash da foto -> SlTexture*\n", "")
_p = root / _MT
_s = _p.read_text()
_s = _s.replace("made.find(hash)", "g_friend_pictures.find(hash)").replace("it != made.end()", "it != g_friend_pictures.end()").replace("made[hash] = tex", "g_friend_pictures[hash] = tex")
_s = _s.replace("uint32_t friend_picture(CPUState* c, uint32_t slot) {", "std::map<uint32_t, uint32_t> g_friend_pictures;  // hash da foto -> SlTexture*\nuint32_t friend_picture(CPUState* c, uint32_t slot) {", 1)
if "#include <chrono>" not in _s: _s = "#include <chrono>\n" + _s
_p.write_text(_s)
print("patch.py: foto persiste entre telas ok")

# a textura fica em +0x88: sem zerar, a copia herda o ponteiro velho e o jogo fecha ao voltar para a sala
_p = root / _MT
_s = _p.read_text()
_zero = "std::memset(g_guest_mem + fake + 0x98, 0, 4);\n"
assert _s.count(_zero) == 2, "patch.py: copia do usuario nao encontrada"
_s = _s.replace(_zero, _zero + "    std::memset(g_guest_mem + fake + 0x88, 0, 4);\n")
_friend = "const uint32_t tex = ld32(fake + 0x98);\n"
assert _s.count(_friend) == 1, "patch.py: textura do amigo nao encontrada"
_p.write_text(_s.replace(_friend, "const uint32_t tex = ld32(fake + 0x98) ? ld32(fake + 0x98) : ld32(fake + 0x88);\n"))
print("patch.py: copia da foto sem ponteiro velho ok")

# ---- foto na sala v4: corrige o crash (textura liberada duas vezes) ----
# A copia do usuario herdava +0x84 (a textura dona): o jogo liberava a textura do jogador
# original e o heap corrompia. +0x98 e um semaforo, nao a textura; a textura pronta fica
# em +0x88 e so aparece depois que a thread de render roda. Agora cada jogador tem UM
# objeto proprio, guardado, que o jogo reaproveita (ele mesmo libera a textura anterior).
_p = root / _MT
_s = _p.read_text()
_a = _s.index("uint32_t g_my_picture = 0;")
_n = _s.index("void lobby_name(CPUState* c) {", _a)
_m = _s.index("uint32_t fresh_local_picture(CPUState* c) {", _n)
_e = _s.index("void mobile_tour_install() {", _m)
_friend_fn = _s[_s.index("uint32_t friend_picture(CPUState* c, uint32_t slot) {", _a):_s.index("    uint32_t hash = 0;\n", _a)]
_name_fn = _s[_n:_m]
_new = r"""uint32_t g_user = 0;          // SumoUser_Platform local (o do jogo; nunca mexemos nele)
bool g_making_photo = false;  // o hook picture_created ignora os nossos objetos
unsigned g_lobby_visit = 1;
struct Photo {
    uint32_t obj = 0;     // SumoUser_Platform proprio, nunca liberado
    unsigned visit = 0;   // visita a sala em que a textura foi pedida
    bool queued = false;  // tarefa de render pedida
};
Photo g_local_photo;
std::map<uint32_t, Photo> g_friend_photos;  // hash da foto -> objeto
// devolve a SlTexture* pronta, ou 0 enquanto a thread de render nao terminou
uint32_t photo_texture(CPUState* c, Photo& p, const uint8_t* rgba) {
    const bool pending = p.obj && p.queued && !ld32(p.obj + 0x88);
    if (!pending && p.visit != g_lobby_visit) {
        if (!p.obj) {
            p.obj = guest_malloc(0x200);
            if (!p.obj) return 0;
            std::memcpy(g_guest_mem + p.obj, g_guest_mem + g_user, 0x148);  // sizeof(SumoUser)
            std::memset(g_guest_mem + p.obj + 0x84, 0, 0x1c);  // textura, tamanho, buffer, semaforo
        }
        p.visit = g_lobby_visit;
        st32(p.obj + 0x88, 0);
        st32(p.obj + 0x94, 0);
        const CPUState saved = *c;
        saart_photo_override = rgba;
        g_making_photo = true;
        guest_invoke(c, 0x003fa59c, {p.obj});  // CreateProfilePicture
        g_making_photo = false;
        saart_photo_override = nullptr;
        *c = saved;
        p.queued = ld32(p.obj + 0x94) || ld32(p.obj + 0x88);
        host_log("[foto] textura pedida, objeto " + std::to_string(p.obj) + "\n");
    }
    return ld32(p.obj + 0x88);
}
""" + _friend_fn + r"""    uint32_t hash = 0;
    if (!saart_peer_photo_at(name.c_str(), remote_index, players == 2, nullptr, &hash)) return 0;
    static std::vector<uint8_t> rgba(256 * 256 * 4);
    saart_peer_photo_at(name.c_str(), remote_index, players == 2, rgba.data(), &hash);
    return photo_texture(c, g_friend_photos[hash], rgba.data());
}
void picture_created(CPUState* c) {  // SumoUser_Platform::CreateProfilePicture
    const uint32_t self = c->r[0], lr = c->r[14];
    fn_003fa59c_orig(c);
    if (!g_making_photo) g_user = self;
    c->r[15] = lr;
}
""" + _name_fn + r"""bool new_lobby_visit() {
    static std::chrono::steady_clock::time_point last{};
    const auto now = std::chrono::steady_clock::now();
    const bool fresh = now - last > std::chrono::milliseconds(500);
    last = now;
    return fresh;
}
void lobby_picture(CPUState* c) {  // Network_LobbyGetPlayerPicture(vaga) -> SlTexture*
    const uint32_t slot = c->r[0], lr = c->r[14];
    if (new_lobby_visit()) ++g_lobby_visit;
    const CPUState saved = *c;
    uint32_t tex = 0;
    if (g_user) {
        if (guest_invoke(c, 0x00562e9c, {slot}))  // Network_LobbyIsLocal
            tex = photo_texture(c, g_local_photo, nullptr);
        else
            tex = friend_picture(c, slot);
    }
    *c = saved;
    if (tex) {
        c->r[0] = tex;
    } else {
        c->r[0] = slot;
        c->r[14] = lr;
        fn_00562dd0_orig(c);
    }
    c->r[15] = lr;
}

"""
_p.write_text(_s[:_a] + _new + _s[_e:])
print("patch.py: foto da sala v4 ok")

fix_large_zips()

# ---- Bluetooth: cada vaga tem o seu IP virtual ----
# quadro jogo -> ponte: [porta origem][porta destino][de][para][dados]; ponte -> jogo: [porta origem][de][para][dados]
edit(_IO, "d == bt_ip(3 - bt()) || d == bt_ip(255)", "(ntohl(d) >> 8) == 0x0A4D00u")
edit(_IO, "std::vector<uint8_t> f(n + 4);", "std::vector<uint8_t> f(n + 6);")
edit(_IO, "std::memcpy(f.data() + 4, data, n);",
     "f[4] = (uint8_t)bt();\n        f[5] = d == INADDR_BROADCAST ? 255 : (uint8_t)(ntohl(d) & 255u);\n        std::memcpy(f.data() + 6, data, n);")
edit(_IO, "std::vector<uint8_t> f(n + 2);", "std::vector<uint8_t> f(n + 4);")
edit(_IO, "if (r >= 2 && from->sin_port", "if (r >= 4 && from->sin_port")
edit(_IO, "from->sin_addr.s_addr = bt_ip(3 - bt());\n        std::memcpy(out, f.data() + 2, r - 2);\n        return r - 2;",
     "if (f[3] != 255 && f[3] != bt()) { errno = EAGAIN; return -1; }  // e para outro jogador\n"
     "        from->sin_addr.s_addr = bt_ip(f[2]);\n        std::memcpy(out, f.data() + 4, r - 4);\n        return r - 4;")
edit(_M, 'strcmp(mode, "host") == 0 ? "1" : "2"', "mode[0] == 'h' ? \"1\" : mode[4] ? mode + 4 : \"2\"")


# ---- nomes dos 4 jogadores: corrige na origem, para o proprio jogo transmitir a todos ----
# SumoNet::NetLocals::SetupName grava o nome em +4 (LAN) ou +0xc (demais) do registro que vai para a rede;
# o gancho antigo (GetName) so alcancava o segundo caso, entao em LAN os amigos recebiam "Player".
_ov.write_text(_ov.read_text().rstrip("\n") + "\n0x0076b078        _ZNK7SumoNet9NetLocals9SetupNameEiRNS0_5LocalE        nome da licenca enviado aos outros\n"
               "0x004915c4        _ZN19ciOSMultiPlayerMenu22TouchMenu_AreaReleasedEj        botao Online = Local pelo Cloudflare\n")
_MT = "runtime/mobile_tour.cpp"
edit(_MT, "void fn_004c34d0_orig(CPUState* c);\n",
     "void fn_0076b078_orig(CPUState* c);\nextern void (*override_fn_0076b078)(CPUState* c);\n"
     "void fn_004915c4_orig(CPUState* c);\nextern void (*override_fn_004915c4)(CPUState* c);\n"
     "void fn_004c34d0_orig(CPUState* c);\n")
edit(_MT, "void lobby_name(CPUState* c) {", r'''void net_setup_name(CPUState* c) {  // SumoNet::NetLocals::SetupName(int, Local&)
    const uint32_t rec = c->r[2], lr = c->r[14];
    fn_0076b078_orig(c);
    const uint32_t at = rec + ((g_guest_mem[rec + 1] & 1) ? 4u : 0xcu);
    const char* name = std::getenv("SAART_NAME");
    if (name && *name && !g_guest_mem[at]) std::memcpy(g_guest_mem + at, "Player", 7);
    license_name(at, "Player");
    c->r[15] = lr;
}
void lobby_name(CPUState* c) {''')
edit(_MT, "    override_fn_00562cfc = lobby_name;\n",
     "    override_fn_00562cfc = lobby_name;\n    override_fn_0076b078 = net_setup_name;\n")

# ---- online: o botao Online do jogo abre o mesmo fluxo do Local, com o Cloudflare como rede ----
# fica antes de license_name para o win_lan.py nao levar ao Windows (la nao ha ponte)
edit(_MT, "void license_name(uint32_t p, const char* prefix) {", r'''extern "C" void saart_set_online(int on);
void multiplayer_menu_release(CPUState* c) {  // ciOSMultiPlayerMenu: 0 = Local, 1 = Online
    if (std::getenv("SAART_LAN") && c->r[1] <= 1) {
        saart_set_online((int)c->r[1]);
        c->r[1] = 0;  // os dois seguem o fluxo do Local
    }
    fn_004915c4_orig(c);
}
void license_name(uint32_t p, const char* prefix) {''')
edit(_MT, "    override_fn_0076b078 = net_setup_name;\n",
     "    override_fn_0076b078 = net_setup_name;\n    override_fn_004915c4 = multiplayer_menu_release;\n")

# quadro jogo -> ponte: [porta origem][porta destino][de 2][para 2][dados]; ponte -> jogo: sem a porta destino
edit(_IO, "int host_fd(int guest) {", r'''constexpr uint16_t kOnlinePort = 47801;
std::atomic<bool> g_online{false};
bool online() { return g_online.load(); }
uint16_t online_node() {  // numero sorteado por aparelho a cada abertura do jogo
    static const uint16_t n = (uint16_t)(1 + std::random_device{}() % 65534u);
    return n;
}
uint32_t online_ip() { return htonl(0x0A4E0000u | online_node()); }  // 10.78.x.y
sockaddr_in online_bridge() {
    sockaddr_in a{};
    a.sin_family = AF_INET;
    a.sin_port = htons(kOnlinePort);
    a.sin_addr.s_addr = htonl(INADDR_LOOPBACK);
    return a;
}
int host_fd(int guest) {''')
edit(_IO, "    if (bt() && (d == INADDR_BROADCAST", r'''    const bool virt = (ntohl(d) >> 16) == 0x0A4Eu;
    if (!online() && virt) return (ssize_t)n;  // sobra de uma partida online: descarta
    if (online() && (virt || d == INADDR_BROADCAST)) {
        sockaddr_in me{};
        socklen_t ml = sizeof me;
        ::getsockname(s, (sockaddr*)&me, &ml);
        if (!me.sin_port) {
            sockaddr_in any{};
            any.sin_family = AF_INET;
            ::bind(s, (const sockaddr*)&any, sizeof any);
            ml = sizeof me;
            ::getsockname(s, (sockaddr*)&me, &ml);
        }
        std::vector<uint8_t> f(n + 8);
        const uint16_t from = htons(online_node());
        const uint16_t dest = d == INADDR_BROADCAST ? 0xFFFFu : htons((uint16_t)ntohl(d));
        std::memcpy(&f[0], &me.sin_port, 2);
        std::memcpy(&f[2], &to.sin_port, 2);
        std::memcpy(&f[4], &from, 2);
        std::memcpy(&f[6], &dest, 2);
        std::memcpy(f.data() + 8, data, n);
        const sockaddr_in br = online_bridge();
        return ::sendto(s, f.data(), f.size(), flags, (const sockaddr*)&br, sizeof br) < 0 ? -1 : (ssize_t)n;
    }
    if (bt() && (d == INADDR_BROADCAST''')
edit(_IO, "ssize_t recv(int s, void* out, size_t n, int flags, sockaddr_in* from, socklen_t* fl) {",
     "ssize_t recv_lan(int s, void* out, size_t n, int flags, sockaddr_in* from, socklen_t* fl) {")
edit(_IO, "    std::memcpy(out, f.data(), k);\n    return (ssize_t)k;\n}\n", r'''    std::memcpy(out, f.data(), k);
    return (ssize_t)k;
}
ssize_t recv(int s, void* out, size_t n, int flags, sockaddr_in* from, socklen_t* fl) {
    const uint16_t port = htons(kOnlinePort);
    const uint32_t lo = htonl(INADDR_LOOPBACK);
    if (!online()) {
        const ssize_t r = recv_lan(s, out, n, flags, from, fl);
        if (r >= 0 && from->sin_port == port && from->sin_addr.s_addr == lo) { errno = EAGAIN; return -1; }
        return r;
    }
    std::vector<uint8_t> f(n + 6);
    const ssize_t r = ::recvfrom(s, f.data(), f.size(), flags, (sockaddr*)from, fl);
    if (r < 0) return r;
    uint16_t who = 0, dest = 0;
    if (r >= 6) std::memcpy(&who, &f[2], 2), std::memcpy(&dest, &f[4], 2);
    // online so vale o que veio da ponte, de outro aparelho, para este (ou para todos)
    if (r < 6 || from->sin_port != port || from->sin_addr.s_addr != lo || ntohs(who) == online_node() ||
        (dest != 0xFFFFu && ntohs(dest) != online_node())) { errno = EAGAIN; return -1; }
    std::memcpy(&from->sin_port, f.data(), 2);
    from->sin_addr.s_addr = htonl(0x0A4E0000u | ntohs(who));
    std::memcpy(out, f.data() + 6, r - 6);
    return r - 6;
}
''')
edit(_IO, "    if (lan::bt()) return lan::bt_ip(lan::bt());\n",
     "    if (lan::online()) return lan::online_ip();\n    if (lan::bt()) return lan::bt_ip(lan::bt());\n")
edit(_IO, "            if (lan::bt()) a.sin_addr.s_addr = INADDR_ANY;",
     "            if (lan::online() || (ntohl(a.sin_addr.s_addr) >> 16) == 0x0A4Eu) a.sin_addr.s_addr = INADDR_ANY;\n"
     "            if (lan::bt()) a.sin_addr.s_addr = INADDR_ANY;")
edit(_IO, "(bt() && ip == bt_ip(bt()))", "(bt() && ip == bt_ip(bt())) || ip == online_ip()")
edit(_IO, 'extern "C" uint32_t saart_lan_ip() {', r'''extern "C" void saart_set_online(int on) {  // avisa a ponte Java: 1 = conectar, 0 = desconectar
    lan::g_online = on != 0;
    const int s = ::socket(AF_INET, SOCK_DGRAM, 0);
    if (s >= 0) {
        const uint8_t msg = on ? 1 : 0;
        const sockaddr_in br = lan::online_bridge();
        ::sendto(s, &msg, 1, 0, (const sockaddr*)&br, sizeof br);
        ::close(s);
    }
    std::fprintf(stderr, "[multiplayer] %s\n", on ? "online (Cloudflare)" : "local");
}

extern "C" uint32_t saart_lan_ip() {''')
edit(_IO, '#include <cerrno>\n', '#include <atomic>\n#include <random>\n#include <cerrno>\n')

_ONLINE_URL = "https://sasrtmp-multiplayer.siribarra02.workers.dev"
edit(_J, '    public static class Game extends android.app.NativeActivity {\n', r'''    // ponte online: so repassa os datagramas do jogo para uma sala unica no Cloudflare
    static final class OnlineBridge {
        static final String DEFAULT = "__URL__";
        static final String ROOM = "SASRT";
        static final int GROUPS = 10;  // SASRT, SASRT2, ... SASRT10
        private static volatile int group;
        private static boolean started;
        private static volatile boolean wanted;
        private static volatile java.net.Socket socket;

        static synchronized void start(final Activity a) {
            if (started || !new File(a.getExternalFilesDir(null), "lan").exists()) return;
            started = true;
            new Thread(() -> run(a)).start();
        }

        static String server(Activity a) {
            try (java.io.BufferedReader r = new java.io.BufferedReader(new java.io.FileReader(
                    new File(a.getExternalFilesDir(null), "online_server.txt")))) {
                String s = r.readLine().trim();
                if (!s.isEmpty()) return s.contains("://") ? s : "https://" + s;
            } catch (Exception e) { /* usa o padrao */ }
            return DEFAULT;
        }

        static void toast(final Activity a, final String s) {
            a.runOnUiThread(() -> android.widget.Toast.makeText(a, s, android.widget.Toast.LENGTH_LONG).show());
        }

        static void close() {
            final java.net.Socket s = socket;
            if (s != null) try { s.close(); } catch (IOException e) { /* ja fechado */ }
        }

        static synchronized void send(java.io.OutputStream o, int op, byte[] d) throws IOException {
            java.io.ByteArrayOutputStream b = new java.io.ByteArrayOutputStream();
            b.write(0x80 | op);
            if (d.length < 126) b.write(0x80 | d.length);
            else if (d.length < 65536) { b.write(0x80 | 126); b.write(d.length >> 8); b.write(d.length); }
            else return;
            byte[] k = new byte[4];
            new java.security.SecureRandom().nextBytes(k);
            b.write(k);
            for (int i = 0; i < d.length; i++) b.write(d[i] ^ k[i & 3]);
            o.write(b.toByteArray());
            o.flush();
        }

        static String line(java.io.InputStream in) throws IOException {
            StringBuilder s = new StringBuilder();
            for (int c; (c = in.read()) != '\n'; ) {
                if (c < 0) throw new IOException("servidor fechou");
                if (c != '\r') s.append((char) c);
            }
            return s.toString();
        }

        static void run(final Activity a) {
            final java.util.concurrent.ArrayBlockingQueue<byte[]> out = new java.util.concurrent.ArrayBlockingQueue<>(256);
            try {
                final java.net.InetAddress lo = java.net.InetAddress.getByName("127.0.0.1");
                final java.net.DatagramSocket udp = new java.net.DatagramSocket(47801, lo);
                new Thread(() -> {  // jogo -> fila; 1 byte e o liga/desliga
                    byte[] buf = new byte[65535];
                    try {
                        while (true) {
                            java.net.DatagramPacket p = new java.net.DatagramPacket(buf, buf.length);
                            udp.receive(p);
                            if (p.getLength() == 1) {
                                synchronized (OnlineBridge.class) { if (!wanted) group = 0; wanted = buf[0] == 1; OnlineBridge.class.notifyAll(); }
                                if (!wanted) close();
                            } else if (wanted) {
                                out.offer(java.util.Arrays.copyOf(buf, p.getLength()));
                            }
                        }
                    } catch (IOException e) { android.util.Log.w("saart-online", e); }
                }).start();
                while (true) {
                    synchronized (OnlineBridge.class) { while (!wanted) OnlineBridge.class.wait(); }
                    session(a, out, udp, lo);
                    if (wanted) Thread.sleep(1000);  // tenta de novo
                }
            } catch (Exception e) {
                android.util.Log.e("saart-online", "ponte parou", e);
                toast(a, "Online: " + e.getMessage());
            }
        }

        static java.net.Socket open(String host, int port) throws IOException {
            javax.net.ssl.SSLSocket s = (javax.net.ssl.SSLSocket) javax.net.ssl.SSLSocketFactory.getDefault().createSocket();
            try {
                s.connect(new java.net.InetSocketAddress(host, port), 15000);
                s.setSoTimeout(15000);
                s.startHandshake();
                if (!javax.net.ssl.HttpsURLConnection.getDefaultHostnameVerifier().verify(host, s.getSession()))
                    throw new IOException("certificado invalido");
            } catch (IOException e) { s.close(); throw e; }
            return s;
        }

        static void session(Activity a, java.util.concurrent.BlockingQueue<byte[]> queue,
                java.net.DatagramSocket udp, java.net.InetAddress lo) throws InterruptedException {
            Thread writer = null;
            try {
                java.net.URL u = new java.net.URL(server(a));
                try (java.net.Socket s = open(u.getHost(), u.getPort() < 0 ? 443 : u.getPort())) {
                    socket = s;
                    if (!wanted) return;
                    final java.io.OutputStream o = s.getOutputStream();
                    o.write(("GET /sala/" + ROOM + (group == 0 ? "" : String.valueOf(group + 1)) + " HTTP/1.1\r\nHost: " + u.getHost()
                            + "\r\nUpgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Version: 13\r\n"
                            + "Sec-WebSocket-Key: " + android.util.Base64.encodeToString(
                                    java.util.UUID.randomUUID().toString().substring(0, 16).getBytes(), android.util.Base64.NO_WRAP)
                            + "\r\n\r\n").getBytes("US-ASCII"));
                    java.io.DataInputStream in = new java.io.DataInputStream(new java.io.BufferedInputStream(s.getInputStream()));
                    String status = line(in);
                    if (status.contains(" 409")) {  // grupo cheio: tenta o proximo
                        group = (group + 1) % GROUPS;
                        if (group != 0) return;
                        throw new IOException("servidor cheio");
                    }
                    if (!status.contains(" 101")) throw new IOException(status);
                    while (!line(in).isEmpty()) { }
                    s.setSoTimeout(60000);
                    toast(a, "Online: conectado (grupo " + (group + 1) + ")");
                    queue.clear();
                    writer = new Thread(() -> {
                        try {
                            long ping = System.currentTimeMillis();
                            while (true) {
                                byte[] f = queue.poll(20, java.util.concurrent.TimeUnit.SECONDS);
                                if (f != null) {
                                    byte[] m = new byte[f.length + 1];
                                    m[0] = (byte) 255;  // todos; cada aparelho filtra o que e seu
                                    System.arraycopy(f, 0, m, 1, f.length);
                                    send(o, 2, m);
                                }
                                if (System.currentTimeMillis() - ping >= 20000) {
                                    ping = System.currentTimeMillis();
                                    send(o, 9, new byte[0]);
                                }
                            }
                        } catch (Exception e) { /* conexao encerrada */ }
                    });
                    writer.start();
                    while (true) {
                        int op = in.readUnsignedByte() & 15;
                        int n = in.readUnsignedByte() & 127;
                        if (n == 126) n = in.readUnsignedShort();
                        else if (n == 127) throw new IOException("pacote grande demais");
                        byte[] f = new byte[n];
                        in.readFully(f);
                        if (op == 8) throw new IOException("servidor fechou");
                        if (op == 9) send(o, 10, f);
                        if (op != 2 || n < 9) continue;  // [origem][porta origem][porta destino][de][para][dados]
                        int port = (f[3] & 255) << 8 | (f[4] & 255);
                        f[3] = f[1];
                        f[4] = f[2];
                        udp.send(new java.net.DatagramPacket(f, 3, n - 3, lo, port));
                    }
                }
            } catch (IOException e) {
                android.util.Log.w("saart-online", e);
                if (wanted) toast(a, "Online: " + e.getMessage());
            } finally {
                socket = null;
                if (writer != null) writer.interrupt();
            }
        }
    }

    public static class Game extends android.app.NativeActivity {
'''.replace("__URL__", _ONLINE_URL))
edit(_J, '            BtBridge.start(this);\n', '            BtBridge.start(this);\n            OnlineBridge.start(this);\n')

# launcher: so o endereco do servidor (o online e escolhido dentro do jogo)
edit(_J, 't("Multiplayer LAN/VPN/Bluetooth (teste)", "LAN/VPN/Bluetooth multiplayer (test)")',
     't("Multiplayer (Local e Online)", "Multiplayer (Local and Online)")')
edit(_J, '        box.addView(btButton);\n', r'''        box.addView(btButton);
        // restos da versao anterior: sala online salva no lugar do Bluetooth
        new File(getExternalFilesDir(null), "onlinetest").delete();
        try (java.io.BufferedReader r = new java.io.BufferedReader(new java.io.FileReader(btFile))) {
            if (r.readLine().contains(" ws ") && btFile.delete()) btButton.setText(t("Bluetooth: desligado", "Bluetooth: off"));
        } catch (Exception e) { /* sem Bluetooth salvo */ }
        final TextView serverTitle = new TextView(this);
        serverTitle.setText(t("Servidor online", "Online server"));
        box.addView(serverTitle);
        final android.widget.EditText server = new android.widget.EditText(this);
        server.setSingleLine(true);
        server.setHint(OnlineBridge.DEFAULT);
        final File serverFile = new File(getExternalFilesDir(null), "online_server.txt");
        server.setText(OnlineBridge.server(this));
        server.addTextChangedListener(new android.text.TextWatcher() {
            public void beforeTextChanged(CharSequence s, int a, int b, int c) { }
            public void onTextChanged(CharSequence s, int a, int b, int c) { }
            public void afterTextChanged(android.text.Editable s) {
                try (java.io.FileWriter w = new java.io.FileWriter(serverFile)) {
                    w.write(s.toString().trim());
                } catch (IOException e) { /* sem armazenamento */ }
            }
        });
        box.addView(server);
''')
print("patch.py: online pelo botao do jogo e nomes dos 4 jogadores ok")

# ---- online: animacao no botao Online e "Local" escrito como "Online" ----
_ov.write_text(_ov.read_text().rstrip("\n") + "\n0x004a11ac        _ZN19ciOSMultiPlayerMenuC1Ev        menu de multiplayer aberto: volta ao modo local\n")
edit(_MT, "void fn_004915c4_orig(CPUState* c);\n",
     "void fn_004a11ac_orig(CPUState* c);\nextern void (*override_fn_004a11ac)(CPUState* c);\nvoid fn_004915c4_orig(CPUState* c);\n")
edit(_MT, '''    if (std::getenv("SAART_LAN") && c->r[1] <= 1) {
        saart_set_online((int)c->r[1]);
        c->r[1] = 0;  // os dois seguem o fluxo do Local
    }
    fn_004915c4_orig(c);
}''', '''    if (!std::getenv("SAART_LAN") || c->r[1] > 1) return fn_004915c4_orig(c);
    const bool online = c->r[1] == 1;
    saart_set_online(online);
    c->r[1] = 0;  // os dois seguem o fluxo do Local
    if (!online) return fn_004915c4_orig(c);
    // O fluxo do Local anima o objeto do botao Local: durante a chamada, ele aponta para o botao Online
    uint32_t local_obj, online_obj, saved, other;
    std::memcpy(&local_obj, g_guest_mem + 0x00945c04, 4);   // entradas da GOT usadas por esta funcao
    std::memcpy(&online_obj, g_guest_mem + 0x00946ab4, 4);
    std::memcpy(&saved, g_guest_mem + local_obj, 4);
    std::memcpy(&other, g_guest_mem + online_obj, 4);
    std::memcpy(g_guest_mem + local_obj, &other, 4);
    fn_004915c4_orig(c);
    std::memcpy(g_guest_mem + local_obj, &saved, 4);
}
void multiplayer_menu_open(CPUState* c) {  // os dois botoes voltam a mostrar os textos originais
    if (std::getenv("SAART_LAN")) saart_set_online(0);
    fn_004a11ac_orig(c);
}''')
edit(_MT, "    override_fn_004915c4 = multiplayer_menu_release;\n",
     "    override_fn_004915c4 = multiplayer_menu_release;\n    override_fn_004a11ac = multiplayer_menu_open;\n")

edit(_IO, 'extern "C" uint32_t saart_lan_ip() {', r'''// no modo online, troca a palavra "Local" (en, pt, es, fr, it, de) por "Online" nos textos do jogo
extern "C" uint32_t saart_online_text(uint32_t p) {
    if (!p || !lan::online()) return p;
    const char* in = (const char*)(g_guest_mem + p);
    auto letter = [](char ch) { return std::isalpha((unsigned char)ch) || (unsigned char)ch >= 0x80; };
    static const char* const words[] = {"local", "locale", "locales", "locais", "lokal", "lokale", "lokaler", "lokales", "lokalen"};
    std::string out;
    bool changed = false;
    for (size_t i = 0; in[i];) {
        if (!letter(in[i])) { out += in[i++]; continue; }
        size_t j = i;
        std::string low;
        while (in[j] && letter(in[j])) low += (char)std::tolower((unsigned char)in[j++]);
        bool hit = false;
        for (const char* w : words) hit |= low == w;
        if (hit) {
            const bool caps = std::isupper((unsigned char)in[i]) && std::isupper((unsigned char)in[i + 1]);
            out += caps ? "ONLINE" : std::isupper((unsigned char)in[i]) ? "Online" : "online";
            changed = true;
        } else {
            out.append(in + i, j - i);
        }
        i = j;
    }
    if (!changed) return p;
    static std::mutex mu;
    static std::map<std::string, uint32_t> done;
    std::lock_guard<std::mutex> lk(mu);
    uint32_t& q = done[out];
    if (!q) {
        q = guest::runtime_alloc((uint32_t)out.size() + 1);
        if (q) std::memcpy(g_guest_mem + q, out.c_str(), out.size() + 1);
    }
    return q ? q : p;
}

extern "C" uint32_t saart_lan_ip() {''')
edit(_IO, '#include <atomic>\n', '#include <atomic>\n#include <cctype>\n#include <mutex>\n#include <string>\n')
_SS = "runtime/settings_screen.cpp"
edit(_SS, "void fn_0075e038_orig(CPUState* c);\n", 'extern "C" uint32_t saart_online_text(uint32_t p);\nvoid fn_0075e038_orig(CPUState* c);\n')
edit(_SS, "    if (it == g_text.end()) return fn_0075e038_orig(c);\n", '''    if (it == g_text.end()) {
        fn_0075e038_orig(c);
        c->r[0] = saart_online_text(c->r[0]);
        return;
    }
''')
print("patch.py: animacao e textos do modo online ok")

# ---- online: codigo de sala opcional (so se ve quem usa o mesmo codigo) ----
edit(_J, '        static String server(Activity a) {\n', r'''        static String code(Activity a) {  // vazio = salas publicas
            try (java.io.BufferedReader r = new java.io.BufferedReader(new java.io.FileReader(
                    new File(a.getExternalFilesDir(null), "online_code.txt")))) {
                String s = r.readLine().toUpperCase(Locale.ROOT).replaceAll("[^A-Z0-9]", "");
                return s.length() > 10 ? s.substring(0, 10) : s;
            } catch (Exception e) { return ""; }
        }

        static String server(Activity a) {
''')
edit(_J, '                    o.write(("GET /sala/" + ROOM + (group == 0 ? "" : String.valueOf(group + 1)) + " HTTP/1.1',
     '                    final String code = code(a);\n'
     '                    // "PV" separa as privadas das publicas (SASRT...)\n'
     '                    final String room = !code.isEmpty() ? "PV" + code : ROOM + (group == 0 ? "" : String.valueOf(group + 1));\n'
     '                    o.write(("GET /sala/" + room + " HTTP/1.1')
edit(_J, '                    if (status.contains(" 409")) {  // grupo cheio: tenta o proximo\n',
     '                    if (status.contains(" 409")) {  // grupo cheio: tenta o proximo\n'
     '                        if (!code.isEmpty()) throw new IOException("sala " + code + " cheia");\n')
edit(_J, 'toast(a, "Online: conectado (grupo " + (group + 1) + ")");',
     'toast(a, code.isEmpty() ? "Online: conectado (grupo " + (group + 1) + ")" : "Online: conectado (sala " + code + ")");')
edit(_J, '        box.addView(server);\n', r'''        box.addView(server);
        final TextView codeTitle = new TextView(this);
        codeTitle.setText(t("Código da sala (vazio = pública)", "Room code (empty = public)"));
        box.addView(codeTitle);
        final android.widget.EditText codeBox = new android.widget.EditText(this);
        codeBox.setSingleLine(true);
        codeBox.setFilters(new android.text.InputFilter[] {new android.text.InputFilter.LengthFilter(10)});
        codeBox.setInputType(android.text.InputType.TYPE_CLASS_TEXT
                | android.text.InputType.TYPE_TEXT_FLAG_CAP_CHARACTERS
                | android.text.InputType.TYPE_TEXT_FLAG_NO_SUGGESTIONS);
        final File codeFile = new File(getExternalFilesDir(null), "online_code.txt");
        codeBox.setText(OnlineBridge.code(this));
        codeBox.addTextChangedListener(new android.text.TextWatcher() {
            public void beforeTextChanged(CharSequence s, int a, int b, int c) { }
            public void onTextChanged(CharSequence s, int a, int b, int c) { }
            public void afterTextChanged(android.text.Editable s) {
                try (java.io.FileWriter w = new java.io.FileWriter(codeFile)) {
                    w.write(s.toString().trim());
                } catch (IOException e) { /* sem armazenamento */ }
            }
        });
        box.addView(codeBox);
''')
print("patch.py: codigo de sala ok")

# ---- diagnostico do online: pacotes trocados e escolha de personagem no log.txt ----
_ov.write_text(_ov.read_text().rstrip("\n") +
    "\n0x00561c54        _Z29Network_RequestLocalCharacterjj        log: pedido de personagem\n"
    "0x00561cd4        _Z32Network_IsLocalCharacterApprovedj        log: aprovacao do personagem\n"
    "0x00561fe0        _Z28Network_IsCharacterAvailablej        log: personagem livre\n")
edit(_MT, "void fn_004a11ac_orig(CPUState* c);\n",
     "".join(f"void fn_{a}_orig(CPUState* c);\nextern void (*override_fn_{a})(CPUState* c);\n"
             for a in ("00561c54", "00561cd4", "00561fe0")) + "void fn_004a11ac_orig(CPUState* c);\n")
edit(_MT, "void multiplayer_menu_open(CPUState* c) {", r'''// registra so quando a resposta muda, para nao encher o log
void net_char_request(CPUState* c) {
    const uint32_t a = c->r[0], b = c->r[1], lr = c->r[14];
    std::fprintf(stderr, "[personagem] pedido (%u, %08x)\n", a, b);
    fn_00561c54_orig(c);
    c->r[15] = lr;
}
void net_char_approved(CPUState* c) {
    const uint32_t lr = c->r[14];
    fn_00561cd4_orig(c);
    static int last = -1;
    if (last != (int)(c->r[0] & 0xff)) std::fprintf(stderr, "[personagem] aprovado=%d\n", last = (int)(c->r[0] & 0xff));
    c->r[15] = lr;
}
void net_char_available(CPUState* c) {
    const uint32_t who = c->r[0], lr = c->r[14];
    fn_00561fe0_orig(c);
    static int last = -1;
    static uint32_t last_who = 0;
    if (last != (int)(c->r[0] & 0xff) || last_who != who)
        std::fprintf(stderr, "[personagem] %08x livre=%d\n", last_who = who, last = (int)(c->r[0] & 0xff));
    c->r[15] = lr;
}
void multiplayer_menu_open(CPUState* c) {''')
edit(_MT, "    override_fn_004a11ac = multiplayer_menu_open;\n",
     "    override_fn_004a11ac = multiplayer_menu_open;\n    override_fn_00561c54 = net_char_request;\n"
     "    override_fn_00561cd4 = net_char_approved;\n    override_fn_00561fe0 = net_char_available;\n")

edit(_IO, "int host_fd(int guest) {", r'''// a cada 5 s de trafego: quantos pacotes foram e vieram, por aparelho ("todos" = destino ffff)
void online_stat(bool out, uint16_t peer) {
    static std::mutex mu;
    static std::map<std::pair<bool, uint16_t>, unsigned> count;
    static auto last = std::chrono::steady_clock::now();
    std::lock_guard<std::mutex> lk(mu);
    ++count[{out, peer}];
    const auto now = std::chrono::steady_clock::now();
    if (now - last < std::chrono::seconds(5)) return;
    last = now;
    std::string s;
    for (const auto& e : count) {
        char b[48];
        std::snprintf(b, sizeof b, " %s%04x=%u", e.first.first ? "->" : "<-", e.first.second, e.second);
        s += b;
    }
    count.clear();
    std::fprintf(stderr, "[multiplayer] eu=%04x%s\n", online_node(), s.c_str());
}
int host_fd(int guest) {''')
edit(_IO, "        std::memcpy(&f[6], &dest, 2);\n", "        std::memcpy(&f[6], &dest, 2);\n        online_stat(true, ntohs(dest));\n")
edit(_IO, "{ errno = EAGAIN; return -1; }\n    std::memcpy(&from->sin_port, f.data(), 2);\n",
     "{ errno = EAGAIN; return -1; }\n    online_stat(false, ntohs(who));\n    std::memcpy(&from->sin_port, f.data(), 2);\n")
print("patch.py: diagnostico do online ok")

# ---- sem SASRT+: All-Star original do jogo (comprado com estrela; as caixas de item nao o dao) ----
edit("runtime/overrides.cpp", "    settings_screen_install();\n", '''    if (host_config().addon_file.empty()) {  // sem SASRT+ nao instala as mudancas do port no All-Star
        override_fn_00424024 = nullptr;
        override_fn_00424110 = nullptr;
        override_fn_00543894 = nullptr;
        override_fn_0057b724 = nullptr;
        override_fn_0057b668 = nullptr;
        override_fn_0057b7c0 = nullptr;
        override_fn_0057d10c = nullptr;
        override_fn_0053bcac = nullptr;
        override_fn_00584c70 = nullptr;
    }
    settings_screen_install();
''')
print("patch.py: All-Star original sem SASRT+ ok")

# ---- nome na tela de resultados: GetPlayerGametagString nao passa pelos outros ganchos ----
_ov.write_text(_ov.read_text().rstrip("\n") + "\n0x00611cb4        _Z22GetPlayerGametagStringi        nome da licenca nos resultados\n")
edit(_MT, "void fn_004a11ac_orig(CPUState* c);\n",
     "void fn_00611cb4_orig(CPUState* c);\nextern void (*override_fn_00611cb4)(CPUState* c);\nvoid fn_004a11ac_orig(CPUState* c);\n")
edit(_MT, "void multiplayer_menu_open(CPUState* c) {", r'''void results_name(CPUState* c) {  // GetPlayerGametagString(corredor) -> const char*
    const uint32_t i = c->r[0], lr = c->r[14];
    fn_00611cb4_orig(c);
    const uint32_t got = c->r[0];
    const char* name = std::getenv("SAART_NAME");
    if (name && *name && got) {
        const uint32_t racer = guest_invoke(c, 0x00401048, {i});  // RaceHandler::GetRacer
        const bool mine = racer && (guest_invoke(c, 0x0042843c, {racer}) & 0xff);  // Racer::IsLocalHumanPlayer
        static uint32_t buf = 0;
        if (mine && !buf) buf = runtime_alloc(16);  // buffer nosso: o texto do jogo pode ser menor que o nome
        c->r[0] = got;
        if (mine && buf) {
            const size_t n = std::min<size_t>(std::strlen(name), 15);
            std::memcpy(g_guest_mem + buf, name, n);
            g_guest_mem[buf + n] = 0;
            c->r[0] = buf;
        }
    }
    c->r[15] = lr;
}
void multiplayer_menu_open(CPUState* c) {''')
edit(_MT, "    override_fn_004a11ac = multiplayer_menu_open;\n",
     "    override_fn_004a11ac = multiplayer_menu_open;\n    override_fn_00611cb4 = results_name;\n")
print("patch.py: nome nos resultados ok")

# ---- diagnostico: por onde passam os textos com "local" ----
edit(_IO, "    const char* in = (const char*)(g_guest_mem + p);\n",
     "    const char* in = (const char*)(g_guest_mem + p);\n"
     r'    if (std::strstr(in, "oca") || std::strstr(in, "OCA")) std::fprintf(stderr, "[text] %s\n", in);' "\n")

# ---- chat do multiplayer: frases prontas no online, texto livre no local (Wi-Fi) ----
edit(_IO, 'extern "C" uint32_t saart_lan_ip() {', r'''extern "C" void saart_set_chat(int mode) {  // 0 = escondido, 1 = local, 2 = online
    const int s = ::socket(AF_INET, SOCK_DGRAM, 0);
    if (s < 0) return;
    const uint8_t msg = (uint8_t)(10 + mode);
    const sockaddr_in br = lan::online_bridge();
    ::sendto(s, &msg, 1, 0, (const sockaddr*)&br, sizeof br);
    ::close(s);
}

extern "C" uint32_t saart_lan_ip() {''')
edit(_MT, 'extern "C" void saart_set_online(int on);\n',
     'extern "C" void saart_set_online(int on);\nextern "C" void saart_set_chat(int mode);\n')
edit(_MT, "    saart_set_online(online);\n    c->r[1] = 0;",
     "    saart_set_online(online);\n    saart_set_chat(online ? 2 : 1);\n    c->r[1] = 0;")
edit(_MT, '    if (std::getenv("SAART_LAN")) saart_set_online(0);\n    fn_004a11ac_orig(c);',
     '    if (std::getenv("SAART_LAN")) { saart_set_online(0); saart_set_chat(0); }\n    fn_004a11ac_orig(c);')

edit(_J, "    public static class Game extends android.app.NativeActivity {\n", r'''    // chat: online so manda o numero da frase (pelo relay); local manda texto por broadcast no Wi-Fi
    static final class Chat {
        static final int PORT = 47802;
        static final String[][] PHRASES = {
            {"Oi!", "Hi!"}, {"Boa sorte!", "Good luck!"}, {"Bora!", "Let's go!"},
            {"Boa corrida!", "Good race!"}, {"Parabéns!", "Well done!"},
            {"Revanche?", "Rematch?"}, {"Espera aí!", "Wait!"}, {"Tchau!", "Bye!"}};
        static volatile java.util.concurrent.BlockingQueue<byte[]> net;  // fila do relay
        private static final int ID = 100 + new java.util.Random().nextInt(900);
        private static volatile int mode;
        private static java.net.DatagramSocket wifi;
        private static android.widget.PopupWindow button, panel, feed;
        private static TextView feedText;
        private static final java.util.ArrayDeque<String> lines = new java.util.ArrayDeque<>();
        private static Runnable hide;

        static String tr(String pt, String en) {
            return Locale.getDefault().getLanguage().equals("pt") ? pt : en;
        }

        static void mode(final Activity a, final int m) {
            mode = m;
            if (m == 1) listen(a);
            a.runOnUiThread(() -> {
                close(panel);
                if (m == 0) { close(button); close(feed); button = feed = null; lines.clear(); }
                else if (button == null) a.getWindow().getDecorView().postDelayed(() -> showButton(a), 500);
            });
        }

        static void close(android.widget.PopupWindow p) {
            if (p != null && p.isShowing()) try { p.dismiss(); } catch (Exception e) { /* janela ja saiu */ }
        }

        static int dp(Activity a, int v) { return Math.round(v * a.getResources().getDisplayMetrics().density); }

        static android.graphics.drawable.GradientDrawable blue(Activity a) {
            android.graphics.drawable.GradientDrawable d = new android.graphics.drawable.GradientDrawable(
                    android.graphics.drawable.GradientDrawable.Orientation.TOP_BOTTOM,
                    new int[] {0xF22A9FD6, 0xF21B2D66, 0xF214204A});
            d.setCornerRadius(dp(a, 4));
            d.setStroke(dp(a, 1), 0xFF6FD0F5);
            return d;
        }

        static TextView label(Activity a, String s, int size) {
            TextView t = new TextView(a);
            t.setText(s);
            t.setTextSize(size);
            t.setTextColor(0xFFFFFFFF);
            t.setTypeface(android.graphics.Typeface.DEFAULT_BOLD);
            t.setGravity(android.view.Gravity.CENTER);
            t.setPadding(dp(a, 14), dp(a, 8), dp(a, 14), dp(a, 8));
            return t;
        }

        static void showButton(Activity a) {
            if (mode == 0 || button != null || a.isFinishing()) return;
            TextView b = label(a, "CHAT", 14);
            b.setBackground(blue(a));
            b.setOnClickListener(v -> open(a));
            button = new android.widget.PopupWindow(b, -2, -2, false);
            button.showAtLocation(a.getWindow().getDecorView(),
                    android.view.Gravity.LEFT | android.view.Gravity.BOTTOM, dp(a, 12), dp(a, 12));
        }

        static void open(final Activity a) {
            if (panel != null && panel.isShowing()) { close(panel); return; }
            android.widget.LinearLayout box = new android.widget.LinearLayout(a);
            box.setOrientation(android.widget.LinearLayout.VERTICAL);
            box.setBackground(blue(a));
            box.setPadding(dp(a, 8), dp(a, 8), dp(a, 8), dp(a, 8));
            box.addView(label(a, "CHAT", 16));
            android.widget.LinearLayout row = null;
            for (int i = 0; i < PHRASES.length; i++) {
                if (i % 2 == 0) { row = new android.widget.LinearLayout(a); box.addView(row); }
                final int n = i;
                TextView p = label(a, tr(PHRASES[i][0], PHRASES[i][1]), 14);
                p.setBackground(blue(a));
                p.setOnClickListener(v -> { send(a, 1, new byte[] {(byte) n}); close(panel); });
                row.addView(p, new android.widget.LinearLayout.LayoutParams(0, -2, 1));
            }
            if (mode == 1) {
                final android.widget.EditText e = new android.widget.EditText(a);
                e.setSingleLine(true);
                e.setTextColor(0xFFFFFFFF);
                e.setHintTextColor(0xFF9FC4E0);
                e.setHint(tr("Escreva e envie", "Type and send"));
                e.setFilters(new android.text.InputFilter[] {new android.text.InputFilter.LengthFilter(60)});
                e.setImeOptions(android.view.inputmethod.EditorInfo.IME_ACTION_SEND
                        | android.view.inputmethod.EditorInfo.IME_FLAG_NO_EXTRACT_UI);
                final Runnable go = () -> {
                    String s = e.getText().toString().trim();
                    if (!s.isEmpty()) send(a, 2, s.getBytes(java.nio.charset.StandardCharsets.UTF_8));
                    close(panel);
                };
                e.setOnEditorActionListener((v, id, ev) -> {
                    if (ev != null && ev.getAction() != android.view.KeyEvent.ACTION_DOWN) return true;
                    go.run();
                    return true;
                });
                e.setOnKeyListener((v, code, ev) -> {
                    if (code != android.view.KeyEvent.KEYCODE_ESCAPE) return false;
                    close(panel);
                    return true;
                });
                box.addView(e, new android.widget.LinearLayout.LayoutParams(-1, -2));
            }
            panel = new android.widget.PopupWindow(box, dp(a, 340), -2, true);
            panel.setBackgroundDrawable(new android.graphics.drawable.ColorDrawable(0));
            panel.setOutsideTouchable(true);
            panel.setInputMethodMode(android.widget.PopupWindow.INPUT_METHOD_NEEDED);
            panel.showAtLocation(a.getWindow().getDecorView(),
                    android.view.Gravity.LEFT | android.view.Gravity.TOP, dp(a, 12), dp(a, 40));
        }

        static void send(final Activity a, int type, byte[] data) {
            // [porta 0][porta 0][de][para todos][tipo][dados]
            final byte[] f = new byte[9 + data.length];
            f[4] = (byte) (ID >> 8);
            f[5] = (byte) ID;
            f[6] = f[7] = (byte) 255;
            f[8] = (byte) type;
            System.arraycopy(data, 0, f, 9, data.length);
            if (mode == 2) {
                if (net != null) net.offer(f);
            } else if (mode == 1) {
                new Thread(() -> broadcast(f)).start();
            }
            show(a, tr("Você", "You"), type, f, 9, data.length);
        }

        static void broadcast(byte[] f) {
            try {
                java.util.Set<java.net.InetAddress> to = new java.util.HashSet<>();
                to.add(java.net.InetAddress.getByName("255.255.255.255"));
                for (java.net.NetworkInterface n : java.util.Collections.list(java.net.NetworkInterface.getNetworkInterfaces()))
                    for (java.net.InterfaceAddress i : n.getInterfaceAddresses())
                        if (i.getBroadcast() != null) to.add(i.getBroadcast());
                for (java.net.InetAddress d : to)
                    try { wifi.send(new java.net.DatagramPacket(f, f.length, d, PORT)); }
                    catch (IOException e) { /* interface sem broadcast */ }
            } catch (Exception e) { android.util.Log.w("saart-chat", e); }
        }

        static synchronized void listen(final Activity a) {
            if (wifi != null) return;
            try {
                wifi = new java.net.DatagramSocket(PORT);
                wifi.setBroadcast(true);
            } catch (IOException e) { android.util.Log.w("saart-chat", e); wifi = null; return; }
            new Thread(() -> {
                byte[] buf = new byte[512];
                String last = "";
                long when = 0;
                try {
                    while (true) {
                        java.net.DatagramPacket p = new java.net.DatagramPacket(buf, buf.length);
                        wifi.receive(p);
                        int n = p.getLength();
                        if (mode != 1 || n < 10) continue;
                        // o mesmo aviso chega por mais de um endereco de broadcast
                        String key = new String(buf, 0, n, "ISO-8859-1");
                        if (key.equals(last) && System.currentTimeMillis() - when < 500) continue;
                        last = key;
                        when = System.currentTimeMillis();
                        receive(a, buf[4], buf[5], buf[8], buf, 9, n - 9);
                    }
                } catch (IOException e) { android.util.Log.w("saart-chat", e); }
            }).start();
        }

        static void receive(Activity a, byte hi, byte lo, int type, byte[] d, int at, int len) {
            int who = (hi & 255) << 8 | (lo & 255);
            if (who == ID || (mode == 2 && type != 1)) return;  // online: so frases prontas
            show(a, tr("Jogador ", "Player ") + who, type, d, at, len);
        }

        static void show(final Activity a, String who, int type, byte[] d, int at, int len) {
            final String text;
            if (type == 1 && len == 1 && d[at] >= 0 && d[at] < PHRASES.length)
                text = tr(PHRASES[d[at]][0], PHRASES[d[at]][1]);
            else if (type == 2 && len > 0 && len <= 240)
                text = new String(d, at, len, java.nio.charset.StandardCharsets.UTF_8).replace('\n', ' ');
            else return;
            final String line = who + ": " + text;
            a.runOnUiThread(() -> {
                if (mode == 0 || a.isFinishing()) return;
                lines.add(line);
                while (lines.size() > 4) lines.poll();
                if (feed == null) {
                    feedText = label(a, "", 13);
                    feedText.setGravity(android.view.Gravity.LEFT);
                    feedText.setBackground(blue(a));
                    feed = new android.widget.PopupWindow(feedText, -2, -2, false);
                    feed.setTouchable(false);
                }
                feedText.setText(android.text.TextUtils.join("\n", lines));
                close(feed);
                android.view.View root = a.getWindow().getDecorView();
                feed.showAtLocation(root, android.view.Gravity.LEFT | android.view.Gravity.BOTTOM, dp(a, 12), dp(a, 60));
                if (hide != null) root.removeCallbacks(hide);
                hide = () -> close(feed);
                root.postDelayed(hide, 6000);
            });
        }
    }

    public static class Game extends android.app.NativeActivity {
''')
# a ponte entrega ao chat os comandos de modo e os quadros com porta 0
edit(_J, "new java.util.concurrent.ArrayBlockingQueue<>(256);\n",
     "new java.util.concurrent.ArrayBlockingQueue<>(256);\n            Chat.net = out;\n")
edit(_J, "                            if (p.getLength() == 1) {\n",
     "                            if (p.getLength() == 1 && buf[0] >= 10) {\n"
     "                                Chat.mode(a, buf[0] - 10);\n"
     "                            } else if (p.getLength() == 1) {\n")
_jt = "                        int port = (f[3] & 255) << 8 | (f[4] & 255);\n                        f[3] = f[1];\n"
_a = "static final class OnlineBridge {"
_p = pathlib.Path(sys.argv[1]) / _J
_head, _tail = _p.read_text("utf-8").split(_a, 1)  # so a ponte online (a Bluetooth tem linhas iguais)
assert _jt in _tail
_p.write_text(_head + _a + _tail.replace(_jt, _jt.replace("                        f[3] = f[1];\n",
    "                        if (port == 0) { if (n > 10) Chat.receive(a, f[5], f[6], f[9], f, 10, n - 10); continue; }\n"
    "                        f[3] = f[1];\n"), 1), "utf-8")
print("patch.py: chat do multiplayer ok")

# ---- online original (Google Play): modo de rastreio, ligado pelo arquivo "gplay" ao lado do "lan" ----
edit(_M, '    A::set_text_rasterizer(rasterize);\n',
     '    A::set_text_rasterizer(rasterize);\n'
     '    if (access((base + "/gplay").c_str(), F_OK) == 0) setenv("SAART_GPLAY", "1", 1);\n')
edit(_MT, '    const bool online = c->r[1] == 1;\n',
     '    if (c->r[1] == 1 && std::getenv("SAART_GPLAY")) {  // segue o caminho original do jogo\n'
     '        std::fprintf(stderr, "[gplay] botao Online original\\n");\n'
     '        saart_set_online(0);\n'
     '        saart_set_chat(0);\n'
     '        return fn_004915c4_orig(c);\n'
     '    }\n'
     '    const bool online = c->r[1] == 1;\n')
_gp = [("_Z15getAndroidPeersv", "c->r[0] = 0;"), ("_Z16useGoogleSocketsv", "c->r[0] = 0;"),
       ("_Z18havePassedPeerListv", "c->r[0] = 0;"), ("_Z18resetGoogleSocketsv", "(void)c;"),
       ("_Z19IsPeerWithoutAvatarPKc", "c->r[0] = 0;"), ("_Z19setUseGoogleSocketsb", "(void)c;"),
       ("_Z22androidNetPlayResetAllv", "(void)c;"), ("_Z25haveAcceptedNetPlayInvitev", "c->r[0] = 0;")]
for _n, _b in _gp:  # registra so a primeira chamada de cada uma
    edit(_JNI, '    {"%s", [](CPUState* c) { %s }},\n' % (_n, _b),
         '    {"%s", [](CPUState* c) { static bool seen; if (!seen) { seen = true; '
         'std::fprintf(stderr, "[gplay] %s\\n"); } %s }},\n' % (_n, _n, _b))
print("patch.py: rastreio do online original ok")

# ---- mods: otimizador de texturas das pistas (.cpu.sao + .gpu.sao) ----
edit(_J, '    File original() {', r'''    /** Reduz as texturas das pistas: corta os mipmaps grandes e passa as opacas para ETC1. */
    static final class SaoOpt {
        interface Progress { void update(String text); }

        private static final int TEX = 0x0C82D1D6, RGBA = 1, DXT1 = 4, DXT5 = 6, HDR = 13, ETC1 = 25;
        private static final int[][] TABLES = {{2, 8}, {5, 17}, {9, 29}, {13, 42}, {18, 60}, {24, 80}, {33, 106}, {47, 183}};
        private static final int[][][] HALVES = {
                {{0, 1, 4, 5, 8, 9, 12, 13}, {2, 3, 6, 7, 10, 11, 14, 15}},
                {{0, 1, 2, 3, 4, 5, 6, 7}, {8, 9, 10, 11, 12, 13, 14, 15}}};

        int diff = 512, norm = 256, spec = 256, lightmap = 2048;
        int level = java.util.zip.Deflater.BEST_SPEED;  // compressao do zip novo
        long before, after;
        int tracks, failed;
        String firstError;

        /** Todos os pares .cpu.sao / .gpu.sao dentro da pasta. */
        static void find(File folder, java.util.List<File[]> into) {
            File[] all = folder.listFiles();
            if (all == null) return;
            for (File f : all) {
                if (f.isDirectory()) {
                    find(f, into);
                } else if (f.getName().toLowerCase(Locale.ROOT).endsWith(".cpu.sao")) {
                    String want = f.getName().substring(0, f.getName().length() - 8) + ".gpu.sao";
                    for (File g : all)
                        if (g.getName().equalsIgnoreCase(want)) into.add(new File[] {f, g});
                }
            }
        }

        void run(java.util.List<File[]> pairs, Progress progress) {
            java.util.concurrent.ExecutorService pool = java.util.concurrent.Executors.newFixedThreadPool(
                    Math.max(1, Runtime.getRuntime().availableProcessors() - 1));
            try {
                for (int i = 0; i < pairs.size(); i++) {
                    String label = (i + 1) + "/" + pairs.size() + "  " + pairs.get(i)[1].getName();
                    progress.update(label);
                    try {
                        track(pairs.get(i)[0], pairs.get(i)[1], pool, progress, label);
                        tracks++;
                    } catch (Exception e) {
                        failed++;
                        if (firstError == null) firstError = pairs.get(i)[1].getName() + ": " + e;
                    }
                }
            } finally {
                pool.shutdown();
            }
        }

        interface Source { InputStream open() throws IOException; }

        private static void copy(InputStream in, OutputStream out) throws IOException {
            byte[] buf = new byte[1 << 16];
            for (int n; (n = in.read(buf)) > 0; ) out.write(buf, 0, n);
        }

        private static void put(java.util.zip.ZipOutputStream out, String name, File file) throws IOException {
            out.putNextEntry(new ZipEntry(name));
            try (InputStream in = new java.io.FileInputStream(file)) {
                copy(in, out);
            }
            out.closeEntry();
        }

        /** Le o zip em duas passadas e grava outro; no disco fica so uma pista por vez. */
        void zip(Source source, OutputStream target, File tmp, Progress progress) throws IOException {
            java.util.Map<String, File> cpus = new java.util.LinkedHashMap<>();  // caminho em minusculas -> copia
            java.util.Map<String, String> names = new java.util.HashMap<>();
            progress.update("1/2");
            try (java.util.zip.ZipInputStream in = new java.util.zip.ZipInputStream(source.open())) {
                for (ZipEntry e; (e = in.getNextEntry()) != null; ) {
                    String low = e.getName().toLowerCase(Locale.ROOT);
                    if (e.isDirectory() || !low.endsWith(".cpu.sao")) continue;
                    File file = new File(tmp, cpus.size() + ".cpu");
                    try (OutputStream o = new FileOutputStream(file)) {
                        copy(in, o);
                    }
                    cpus.put(low, file);
                    names.put(low, e.getName());
                }
            }
            java.util.concurrent.ExecutorService pool = java.util.concurrent.Executors.newFixedThreadPool(
                    Math.max(1, Runtime.getRuntime().availableProcessors() - 1));
            try (java.util.zip.ZipInputStream in = new java.util.zip.ZipInputStream(source.open());
                 java.util.zip.ZipOutputStream out = new java.util.zip.ZipOutputStream(
                         new java.io.BufferedOutputStream(target, 1 << 16))) {
                out.setLevel(level);
                int done = 0;
                for (ZipEntry e; (e = in.getNextEntry()) != null; ) {
                    String name = e.getName(), low = name.toLowerCase(Locale.ROOT);
                    if (e.isDirectory() || cpus.containsKey(low)) continue;  // os .cpu.sao vao no fim
                    File cpu = low.endsWith(".gpu.sao") ? cpus.get(low.substring(0, low.length() - 8) + ".cpu.sao") : null;
                    if (cpu == null) {
                        out.putNextEntry(new ZipEntry(name));
                        copy(in, out);
                        out.closeEntry();
                        continue;
                    }
                    String label = "2/2  " + (++done) + "/" + cpus.size() + "  " + name.substring(name.lastIndexOf('/') + 1);
                    progress.update(label);
                    File gpu = new File(tmp, "track.gpu");
                    try (OutputStream o = new FileOutputStream(gpu)) {
                        copy(in, o);
                    }
                    try {
                        track(cpu, gpu, pool, progress, label);
                        tracks++;
                    } catch (Exception x) {  // track() so troca os arquivos quando da certo
                        failed++;
                        if (firstError == null) firstError = name + ": " + x;
                    }
                    put(out, name, gpu);
                    gpu.delete();
                }
                for (java.util.Map.Entry<String, File> c : cpus.entrySet()) put(out, names.get(c.getKey()), c.getValue());
            } finally {
                pool.shutdown();
            }
        }

        private static int u32(byte[] b, int o) {
            return (b[o] & 255) | (b[o + 1] & 255) << 8 | (b[o + 2] & 255) << 16 | b[o + 3] << 24;
        }

        private static void put32(byte[] b, int o, int v) {
            for (int i = 0; i < 4; i++) b[o + i] = (byte) (v >>> (8 * i));
        }

        private void track(File cpuFile, File gpuFile, java.util.concurrent.ExecutorService pool,
                           Progress progress, String label) throws Exception {
            if (cpuFile.length() > 128L << 20) throw new IOException("cpu.sao > 128 MB");
            byte[] cpu = new byte[(int) cpuFile.length()];
            try (java.io.DataInputStream in = new java.io.DataInputStream(new java.io.FileInputStream(cpuFile))) {
                in.readFully(cpu);
            }
            long total = 0;
            for (int o = 0; o + 32 <= cpu.length; ) {
                int size = u32(cpu, o + 8), gpu = u32(cpu, o + 16);
                if (size == 0) break;
                if (size < 32 || size > cpu.length - o || gpu < 0) throw new IOException("cpu.sao invalid");
                total += gpu;
                o += size;
            }
            if (total != gpuFile.length()) throw new IOException("gpu.sao does not match cpu.sao");

            File gpuTmp = new File(gpuFile.getPath() + ".tmp"), cpuTmp = new File(cpuFile.getPath() + ".tmp");
            boolean changed = false;
            long written = 0, done = 0, last = 0;
            try {
                try (java.io.DataInputStream in = new java.io.DataInputStream(
                             new java.io.BufferedInputStream(new java.io.FileInputStream(gpuFile), 1 << 16));
                     OutputStream out = new java.io.BufferedOutputStream(new FileOutputStream(gpuTmp), 1 << 16)) {
                    for (int o = 0; o + 32 <= cpu.length; ) {
                        int size = u32(cpu, o + 8), gpu = u32(cpu, o + 16);
                        if (size == 0) break;
                        byte[] blob = new byte[gpu];
                        in.readFully(blob);
                        done += gpu;
                        if (u32(cpu, o) == TEX && gpu > 0 && size > 0x60) {
                            byte[] smaller = texture(cpu, o, size, blob, pool);
                            if (smaller != null) {
                                blob = smaller;
                                changed = true;
                            }
                        }
                        out.write(blob);
                        written += blob.length;
                        o += size;
                        if (System.currentTimeMillis() - last > 1000) {
                            last = System.currentTimeMillis();
                            progress.update(label + "  " + (total == 0 ? 0 : done * 100 / total) + "%");
                        }
                    }
                }
                if (changed) {
                    try (OutputStream out = new FileOutputStream(cpuTmp)) {
                        out.write(cpu);
                    }
                    if (!gpuTmp.renameTo(gpuFile) || !cpuTmp.renameTo(cpuFile)) throw new IOException("rename");
                }
                before += total;
                after += changed ? written : total;
            } finally {
                gpuTmp.delete();
                cpuTmp.delete();
            }
        }

        private static int levelSize(int fmt, int w, int h) {
            if (fmt == RGBA) return w * h * 4;
            if (fmt == HDR) return w * h * 8;
            return ((w + 3) / 4) * ((h + 3) / 4) * (fmt == DXT5 ? 16 : 8);
        }

        private static int levelEnd(int off, int n) {
            return (off + n + 8 + 31) & ~31;
        }

        private static void writeLevel(java.io.ByteArrayOutputStream out, byte[] data, int off, int n) {
            int start = out.size(), length = levelEnd(start, n) - start;
            out.write(data, off, n);
            for (int i = 0; i < 4; i++) out.write('>');
            for (int i = 0; i < length - n - 8; i++) out.write(0);
            for (int i = 0; i < 4; i++) out.write('<');
        }

        /** Nova textura (e o cabecalho ajustado), ou null se fica como esta. */
        private byte[] texture(byte[] cpu, int o, int size, byte[] blob,
                               java.util.concurrent.ExecutorService pool) throws Exception {
            int w = u32(cpu, o + 0x2C), h = u32(cpu, o + 0x30), fmt = u32(cpu, o + 0x38);
            int faces = u32(cpu, o + 0x40) != 0 ? 6 : 1, mips = u32(cpu, o + 0x3C);
            if (fmt != RGBA && fmt != DXT1 && fmt != DXT5 && fmt != HDR && fmt != ETC1) return null;
            if (w < 1 || h < 1 || w > 8192 || h > 8192 || mips < 1 || mips > 16) return null;

            int[][] at = new int[faces][mips];
            int off = 0;
            for (int f = 0; f < faces; f++)
                for (int i = 0; i < mips; i++) {
                    int n = levelSize(fmt, Math.max(1, w >> i), Math.max(1, h >> i));
                    if (off + (long) n + 4 > blob.length) return null;
                    for (int k = 0; k < 4; k++) if (blob[off + n + k] != '>') return null;
                    at[f][i] = off;
                    off = levelEnd(off, n);
                }
            if (off != blob.length) return null;

            int end = o + 0x60;
            while (end < o + size && cpu[end] != 0) end++;
            String name = new String(cpu, o + 0x60, end - o - 0x60, "ISO-8859-1");
            name = name.substring(name.lastIndexOf('/') + 1).toLowerCase(Locale.ROOT);
            String base = name.replace(".texture", "");
            if (base.lastIndexOf('.') > 0) base = base.substring(0, base.lastIndexOf('.'));
            int limit = diff;
            boolean convertible = !name.contains("mask");
            if (name.contains("lightmap")) {
                limit = lightmap;
            } else if (base.endsWith("_norm") || base.contains("normal")) {
                limit = norm;
                convertible = false;  // o DXT5 guarda o X no alpha
            } else if (base.endsWith("_spec")) {
                limit = spec;
            }

            int skip = 0;
            while ((Math.max(w, h) >> skip) > limit && skip < mips - 1) skip++;
            int nw = Math.max(1, w >> skip), nh = Math.max(1, h >> skip), nm = mips - skip, nfmt = fmt;

            java.io.ByteArrayOutputStream out = new java.io.ByteArrayOutputStream(blob.length);
            if (convertible && faces == 1 && (fmt == RGBA || fmt == DXT1 || fmt == DXT5) && Math.min(nw, nh) >= 4
                    && !(fmt == DXT1 && transparent(blob, at[0][skip], levelSize(fmt, nw, nh)))) {
                int[] top = decode(blob, at[0][skip], fmt, nw, nh);
                boolean opaque = true;
                for (int p : top)
                    if ((p >>> 24) < 250) {
                        opaque = false;
                        break;
                    }
                if (opaque) {
                    nfmt = ETC1;
                    for (int i = 0; i < nm; i++) {
                        int mw = Math.max(1, nw >> i), mh = Math.max(1, nh >> i);
                        byte[] data = encode(i == 0 ? top : decode(blob, at[0][skip + i], fmt, mw, mh), mw, mh, pool);
                        writeLevel(out, data, 0, data.length);
                    }
                }
            }
            if (nfmt == fmt) {
                if (skip == 0) return null;
                for (int f = 0; f < faces; f++)
                    for (int i = skip; i < mips; i++)
                        writeLevel(out, blob, at[f][i], levelSize(fmt, Math.max(1, w >> i), Math.max(1, h >> i)));
            }
            byte[] result = out.toByteArray();
            put32(cpu, o + 0x10, result.length);
            put32(cpu, o + 0x14, result.length);
            put32(cpu, o + 0x58, result.length);
            put32(cpu, o + 0x2C, nw);
            put32(cpu, o + 0x30, nh);
            put32(cpu, o + 0x38, nfmt);
            put32(cpu, o + 0x3C, nm);
            return result;
        }

        private static boolean transparent(byte[] d, int off, int n) {
            for (int p = off; p < off + n; p += 8) {
                int c0 = (d[p] & 255) | (d[p + 1] & 255) << 8, c1 = (d[p + 2] & 255) | (d[p + 3] & 255) << 8;
                int bits = u32(d, p + 4);
                if (c0 <= c1 && (bits & (bits >>> 1) & 0x55555555) != 0) return true;
            }
            return false;
        }

        /** Pixels 0xAARRGGBB. */
        private static int[] decode(byte[] d, int off, int fmt, int w, int h) {
            int[] out = new int[w * h];
            if (fmt == RGBA) {  // o arquivo guarda BGRA
                for (int i = 0; i < out.length; i++) out[i] = u32(d, off + i * 4);
                return out;
            }
            int step = fmt == DXT5 ? 16 : 8, pos = off;
            int[] color = new int[4], alpha = new int[8];
            for (int by = 0; by < h; by += 4)
                for (int bx = 0; bx < w; bx += 4, pos += step) {
                    int c = pos + step - 8;
                    int c0 = (d[c] & 255) | (d[c + 1] & 255) << 8, c1 = (d[c + 2] & 255) | (d[c + 3] & 255) << 8;
                    int bits = u32(d, c + 4);
                    int r0 = c0 >> 11, g0 = (c0 >> 5) & 63, b0 = c0 & 31, r1 = c1 >> 11, g1 = (c1 >> 5) & 63, b1 = c1 & 31;
                    r0 = r0 << 3 | r0 >> 2; g0 = g0 << 2 | g0 >> 4; b0 = b0 << 3 | b0 >> 2;
                    r1 = r1 << 3 | r1 >> 2; g1 = g1 << 2 | g1 >> 4; b1 = b1 << 3 | b1 >> 2;
                    color[0] = argb(r0, g0, b0);
                    color[1] = argb(r1, g1, b1);
                    if (c0 > c1 || fmt == DXT5) {
                        color[2] = argb((2 * r0 + r1) / 3, (2 * g0 + g1) / 3, (2 * b0 + b1) / 3);
                        color[3] = argb((r0 + 2 * r1) / 3, (g0 + 2 * g1) / 3, (b0 + 2 * b1) / 3);
                    } else {
                        color[2] = argb((r0 + r1) / 2, (g0 + g1) / 2, (b0 + b1) / 2);
                        color[3] = 0;
                    }
                    long abits = 0;
                    if (fmt == DXT5) {
                        int a0 = d[pos] & 255, a1 = d[pos + 1] & 255;
                        alpha[0] = a0;
                        alpha[1] = a1;
                        if (a0 > a1) {
                            for (int i = 1; i < 7; i++) alpha[i + 1] = ((7 - i) * a0 + i * a1) / 7;
                        } else {
                            for (int i = 1; i < 5; i++) alpha[i + 1] = ((5 - i) * a0 + i * a1) / 5;
                            alpha[6] = 0;
                            alpha[7] = 255;
                        }
                        for (int i = 0; i < 6; i++) abits |= (long) (d[pos + 2 + i] & 255) << (8 * i);
                    }
                    for (int i = 0; i < 16; i++) {
                        int x = bx + (i & 3), y = by + (i >> 2);
                        if (x >= w || y >= h) continue;
                        int p = color[(bits >>> (2 * i)) & 3];
                        if (fmt == DXT5) p = (p & 0xFFFFFF) | alpha[(int) (abits >>> (3 * i)) & 7] << 24;
                        out[y * w + x] = p;
                    }
                }
            return out;
        }

        private static int argb(int r, int g, int b) {
            return 0xFF000000 | r << 16 | g << 8 | b;
        }

        private static byte[] encode(final int[] img, final int w, final int h,
                                     java.util.concurrent.ExecutorService pool) throws Exception {
            final int bw = (w + 3) / 4, bh = (h + 3) / 4;
            final byte[] out = new byte[bw * bh * 8];
            java.util.List<java.util.concurrent.Callable<Void>> jobs = new java.util.ArrayList<>();
            final int rows = Math.max(1, bh / 16);
            for (int first = 0; first < bh; first += rows) {
                final int from = first, to = Math.min(bh, first + rows);
                jobs.add(() -> {
                    Block block = new Block();
                    for (int by = from; by < to; by++)
                        for (int bx = 0; bx < bw; bx++) {
                            for (int i = 0; i < 16; i++) {  // repete a borda
                                int p = img[Math.min(h - 1, by * 4 + (i >> 2)) * w + Math.min(w - 1, bx * 4 + (i & 3))];
                                block.px[i][0] = (p >> 16) & 255;
                                block.px[i][1] = (p >> 8) & 255;
                                block.px[i][2] = p & 255;
                            }
                            block.write(out, (by * bw + bx) * 8);
                        }
                    return null;
                });
            }
            for (java.util.concurrent.Future<Void> f : pool.invokeAll(jobs)) f.get();
            return out;
        }

        /** Um bloco 4x4: pixels e areas de trabalho, uma por thread. */
        private static final class Block {
            final int[][] px = new int[16][3];
            private final int[][] q = new int[2][3], bases = new int[2][3];
            private final double[][] avg = new double[2][3];
            private final double[] lum = new double[8], fixed = new double[8];

            /** Melhor tabela para uma metade; os indices (2 bits) ficam em index[]. */
            private double fit(int[] half, int[] base, int[] table, int[] index, int side) {
                for (int i = 0; i < 8; i++) {
                    int[] c = px[half[i]];
                    int r = c[0] - base[0], g = c[1] - base[1], b = c[2] - base[2];
                    double d = (r + g + b) / 3.0;
                    lum[i] = d;
                    fixed[i] = r * r + g * g + b * b - 3 * d * d;
                }
                double best = Double.MAX_VALUE;
                for (int t = 0; t < 8; t++) {
                    int small = TABLES[t][0], large = TABLES[t][1];
                    double middle = (small + large) / 2.0, error = 0;
                    for (int i = 0; i < 8; i++) {
                        double a = Math.abs(lum[i]), m = a - (a > middle ? large : small);
                        error += fixed[i] + 3 * m * m;
                    }
                    if (error < best) {
                        best = error;
                        table[side] = t;
                    }
                }
                double middle = (TABLES[table[side]][0] + TABLES[table[side]][1]) / 2.0;
                for (int i = 0; i < 8; i++)
                    index[half[i]] = (lum[i] >= 0 ? 0 : 2) + (Math.abs(lum[i]) > middle ? 1 : 0);
                return best;
            }

            void write(byte[] out, int at) {
                double best = Double.MAX_VALUE;
                int[] table = new int[2], index = new int[16];
                for (int flip = 0; flip < 2; flip++) {
                    for (int s = 0; s < 2; s++)
                        for (int k = 0; k < 3; k++) {
                            int sum = 0;
                            for (int i : HALVES[flip][s]) sum += px[i][k];
                            avg[s][k] = sum / 8.0;
                            q[s][k] = (int) (avg[s][k] * 31 / 255 + 0.5);
                        }
                    boolean differential = true;
                    for (int k = 0; k < 3; k++) {
                        int delta = q[1][k] - q[0][k];
                        if (delta < -4 || delta > 3) differential = false;
                    }
                    int[] color = new int[3];
                    for (int k = 0; k < 3; k++) {
                        if (differential) {
                            color[k] = q[0][k] << 3 | ((q[1][k] - q[0][k]) & 7);
                            for (int s = 0; s < 2; s++) bases[s][k] = q[s][k] << 3 | q[s][k] >> 2;
                        } else {
                            int a = (int) (avg[0][k] / 17 + 0.5), b = (int) (avg[1][k] / 17 + 0.5);
                            color[k] = a << 4 | b;
                            bases[0][k] = a * 17;
                            bases[1][k] = b * 17;
                        }
                    }
                    double error = fit(HALVES[flip][0], bases[0], table, index, 0)
                            + fit(HALVES[flip][1], bases[1], table, index, 1);
                    if (error < best) {
                        best = error;
                        int bits = 0;
                        for (int i = 0; i < 16; i++) {
                            int bit = (i & 3) * 4 + (i >> 2);  // ETC1 numera por coluna
                            bits |= (index[i] >> 1) << (16 + bit);
                            bits |= (index[i] & 1) << bit;
                        }
                        for (int k = 0; k < 3; k++) out[at + k] = (byte) color[k];
                        out[at + 3] = (byte) (table[0] << 5 | table[1] << 2 | (differential ? 2 : 0) | flip);
                        for (int k = 0; k < 4; k++) out[at + 4 + k] = (byte) (bits >>> (24 - 8 * k));
                    }
                }
            }
        }
    }

    File original() {''')

# botao "Otimizar pistas" na tela de mods
edit(_J, '        private boolean busy;\n', '        private boolean busy;\n        private android.app.AlertDialog waiting;\n')
edit(_J, '            getWindow().addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);\n            new Thread(() -> {\n',
     '            waiting = wait;\n            getWindow().addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);\n            new Thread(() -> {\n')
edit(_J, '            for (int i = 0; i < order.size(); i++) {\n                final int at = i;\n',
     '            page.addView(button(t("Otimizar pistas", "Optimize tracks"), this::askOptimize));\n'
     '            page.addView(button(t("Otimizar um .zip (sem extrair)", "Optimize a .zip (no extraction)"), this::askZip));\n'
     '            for (int i = 0; i < order.size(); i++) {\n                final int at = i;\n')
edit(_J, '        private void move(int at, int by) {', r'''        private static final int OPT_IN = 3, OPT_OUT = 4;
        private int[] zipLimit;
        private int zipLevel = 1;
        private Uri zipIn;

        private void askZip() {
            final int[][] limits = {{512, 256}, {1024, 512}, {256, 128}};
            new android.app.AlertDialog.Builder(this)
                    .setTitle(t("Escolha a qualidade", "Choose the quality"))
                    .setItems(new String[] {t("Equilibrado (512)", "Balanced (512)"),
                            t("Mais nitidez (1024)", "Sharper (1024)"), t("Mais leve (256)", "Lighter (256)")},
                            (d, which) -> {
                                zipLimit = limits[which];
                                askLevel();
                            })
                    .setNegativeButton(t("Cancelar", "Cancel"), null).show();
        }

        private void askLevel() {
            final int[] levels = {0, 1, 6, 9};
            new android.app.AlertDialog.Builder(this)
                    .setTitle(t("Compressão do zip novo", "Compression of the new zip"))
                    .setItems(new String[] {t("Armazenar (sem compressão)", "Store (no compression)"),
                            t("Rápida", "Fast"), t("Normal", "Normal"), t("Máxima (lenta)", "Maximum (slow)")},
                            (d, which) -> {
                                zipLevel = levels[which];
                                startActivityForResult(new Intent(Intent.ACTION_OPEN_DOCUMENT)
                                        .addCategory(Intent.CATEGORY_OPENABLE).setType("*/*"), OPT_IN);
                            })
                    .setNegativeButton(t("Cancelar", "Cancel"), null).show();
        }

        private void zipResult(int what, Uri uri) {
            if (what == OPT_IN) {
                zipIn = uri;
                startActivityForResult(new Intent(Intent.ACTION_CREATE_DOCUMENT).addCategory(Intent.CATEGORY_OPENABLE)
                        .setType("application/zip").putExtra(Intent.EXTRA_TITLE, nameOf(uri) + "_otimizado.zip"), OPT_OUT);
                return;
            }
            final Uri from = zipIn;
            final int[] limit = zipLimit;
            if (from == null || limit == null || from.equals(uri)) return;
            run(() -> optimizeZip(from, uri, limit));
        }

        private String optimizeZip(Uri from, Uri to, int[] limit) throws Exception {
            File tmp = new File(root, "opt.tmp");
            delete(tmp);
            tmp.mkdirs();
            SaoOpt opt = new SaoOpt();
            opt.diff = limit[0];
            opt.norm = opt.spec = limit[1];
            opt.level = zipLevel;
            final android.app.AlertDialog dialog = waiting;
            boolean ok = false;
            try (OutputStream out = getContentResolver().openOutputStream(to)) {
                opt.zip(() -> getContentResolver().openInputStream(from), out, tmp, text -> runOnUiThread(() -> {
                    if (dialog.isShowing())
                        dialog.setMessage(t("Otimizando... não feche.\n", "Optimizing... do not close.\n") + text);
                }));
                ok = true;
            } finally {
                delete(tmp);
                if (!ok) {  // nao deixar um zip pela metade
                    try {
                        android.provider.DocumentsContract.deleteDocument(getContentResolver(), to);
                    } catch (Exception ignored) { }
                }
            }
            String result = t("Pistas: ", "Tracks: ") + opt.tracks
                    + String.format(Locale.ROOT, "\nGPU: %.1f MB -> %.1f MB", opt.before / 1e6, opt.after / 1e6);
            if (opt.failed > 0)
                result += t("\nCom erro (copiadas sem alterar): ", "\nFailed (copied unchanged): ") + opt.failed + "\n" + opt.firstError;
            return result + t("\nZip salvo.", "\nZip saved.");
        }

        private void askOptimize() {
            final int[][] limits = {{512, 256}, {1024, 512}, {256, 128}};  // diffuse, normal/specular
            new android.app.AlertDialog.Builder(this)
                    .setTitle(t("Otimizar pistas dos mods ativos", "Optimize tracks of enabled mods"))
                    .setItems(new String[] {t("Equilibrado (512)", "Balanced (512)"),
                            t("Mais nitidez (1024)", "Sharper (1024)"), t("Mais leve (256)", "Lighter (256)")},
                            (d, which) -> confirmOptimize(limits[which]))
                    .setNegativeButton(t("Cancelar", "Cancel"), null).show();
        }

        private void confirmOptimize(final int[] limit) {
            new android.app.AlertDialog.Builder(this)
                    .setMessage(t("As pistas copiadas para o jogo serão alteradas. Para desfazer, apague o mod e importe de novo.",
                            "The track files copied into the game will be changed. To undo, delete the mod and import it again."))
                    .setPositiveButton(t("Otimizar", "Optimize"), (d, w) -> run(() -> optimize(limit)))
                    .setNegativeButton(t("Cancelar", "Cancel"), null).show();
        }

        private String optimize(int[] limit) {
            java.util.List<File[]> pairs = new java.util.ArrayList<>();
            for (String line : order)
                if (line.startsWith("+")) SaoOpt.find(new File(mods, line.substring(1)), pairs);
            if (pairs.isEmpty())
                return t("Nenhum par .cpu.sao + .gpu.sao nos mods ativos.", "No .cpu.sao + .gpu.sao pair in the enabled mods.");
            SaoOpt opt = new SaoOpt();
            opt.diff = limit[0];
            opt.norm = opt.spec = limit[1];
            final android.app.AlertDialog dialog = waiting;
            opt.run(pairs, text -> runOnUiThread(() -> {
                if (dialog.isShowing())
                    dialog.setMessage(t("Otimizando... não feche.\n", "Optimizing... do not close.\n") + text);
            }));
            String result = t("Pistas: ", "Tracks: ") + opt.tracks
                    + String.format(Locale.ROOT, "\nGPU: %.1f MB -> %.1f MB", opt.before / 1e6, opt.after / 1e6);
            if (opt.failed > 0)
                result += t("\nCom erro (não alteradas): ", "\nFailed (unchanged): ") + opt.failed + "\n" + opt.firstError;
            return result + t("\nToque em Aplicar.", "\nTap Apply.");
        }

        private void move(int at, int by) {''')
edit(_J, '            if (result != RESULT_OK || data == null || data.getData() == null) return;\n            final Uri uri = data.getData();\n',
     '            if (result != RESULT_OK || data == null || data.getData() == null) return;\n            final Uri uri = data.getData();\n'
     '            if (what == OPT_IN || what == OPT_OUT) {\n                zipResult(what, uri);\n                return;\n            }\n')
print("patch.py: otimizador de pistas ok")
