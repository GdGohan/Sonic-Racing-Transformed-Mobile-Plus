"""Leva o multiplayer em rede local do Android para o Windows.
Uso (depois do port_launcher.py): python win_lan.py <arvore com patch android> <arvore com patch windows>"""
import pathlib, re, sys

android, win = map(pathlib.Path, sys.argv[1:3])

def read(p): return p.read_text("utf-8-sig")

def sub(s, old, new, count=1):
    n = s.count(old)
    assert n == count, f"win_lan.py: esperava {count}x, achei {n}x: {old!r}"
    return s.replace(old, new)

# ---- sockets: o mesmo codigo do Android, sobre Winsock ----
io = read(android / "runtime/guest_io.cpp")
io, n = re.subn(r"#include <arpa/inet\.h>\n", '#include "win_sock.h"\n', io)
assert n == 1
for h in ("linux/sockios.h", "net/if.h", "netinet/in.h", "sys/ioctl.h", "sys/socket.h"):
    io = sub(io, f"#include <{h}>\n", "")
io, n = re.subn(r"std::vector<Iface> ifaces\(\) \{.*?\n\}\n", r'''std::vector<Iface> ifaces() {
    std::vector<Iface> out;
    for (const win_sock::Adapter& a : win_sock::adapters()) out.push_back({a.name, a.ip, a.bcast});
    return out;
}
''', io, flags=re.S)
assert n == 1
io = sub(io, "::close(s)", "::closesocket(s)", io.count("::close(s)"))
io = sub(io, "::fcntl(s, F_SETFL, (c->r[2] & 0x800) ? O_NONBLOCK : 0)", "win_sock::nonblock(s, (c->r[2] & 0x800) != 0)")
io = sub(io, "set_guest_errno(errno)", "set_guest_errno(win_sock::guest_errno())", 5)
io = sub(io, "const timeval tv{0, 200000};", "const DWORD tv = 200;")
io = sub(io, "::setsockopt(s, SOL_SOCKET, SO_RCVTIMEO, &tv, sizeof tv);",
         "::setsockopt(s, SOL_SOCKET, SO_RCVTIMEO, (const char*)&tv, sizeof tv);")
io = sub(io, "::setsockopt(s, (int)c->r[1], (int)c->r[2], g_guest_mem + c->r[3], len)",
         "win_sock::guest_setsockopt(s, (int)c->r[1], (int)c->r[2], g_guest_mem + c->r[3], len)")
io = sub(io, "const int s = ::socket(AF_INET, SOCK_DGRAM, 0);\n            if (s < 0)",
         "const int s = win_sock::udp();\n            if (s < 0)")
io = sub(io, "const int s = ::socket(AF_INET, SOCK_DGRAM, 0);\n    sockaddr_in me{};",
         "const int s = win_sock::udp();\n    sockaddr_in me{};")
(win / "runtime/guest_io.cpp").write_text(io, "utf-8")

(win / "runtime/win_sock.h").write_text(r'''#pragma once
// Winsock com a cara dos sockets do Linux/bionic que o jogo usa.
#ifndef NOMINMAX
#define NOMINMAX
#endif
#ifndef WIN32_LEAN_AND_MEAN
#define WIN32_LEAN_AND_MEAN
#endif
#include <winsock2.h>
#include <ws2tcpip.h>
#include <iphlpapi.h>
#include <mstcpip.h>
#include <unistd.h>
#include <string>
#include <vector>
#ifndef SIO_UDP_CONNRESET
#define SIO_UDP_CONNRESET _WSAIOW(IOC_VENDOR, 12)
#endif
#ifndef F_SETFL
#define F_SETFL 4
#endif

namespace win_sock {
inline void start() {
    static const bool ok = [] { WSADATA d; return WSAStartup(MAKEWORD(2, 2), &d) == 0; }();
    (void)ok;
}
inline int udp() {
    start();
    const SOCKET s = ::socket(AF_INET, SOCK_DGRAM, 0);
    if (s == INVALID_SOCKET) return -1;
    BOOL off = FALSE;  // sem isto um "porta fechada" do outro lado derruba o recvfrom
    DWORD got = 0;
    WSAIoctl(s, SIO_UDP_CONNRESET, &off, sizeof off, nullptr, 0, &got, nullptr, nullptr);
    return (int)s;
}
inline int nonblock(int s, bool on) {
    u_long v = on ? 1 : 0;
    return ioctlsocket(s, FIONBIO, &v);
}
inline int guest_errno() {  // numeros do Linux
    switch (WSAGetLastError()) {
        case WSAEWOULDBLOCK: case WSAETIMEDOUT: return 11;
        case WSAEADDRINUSE: return 98;
        case WSAEADDRNOTAVAIL: return 99;
        case WSAENETUNREACH: return 101;
        case WSAEACCES: return 13;
        case WSAEMSGSIZE: return 90;
        default: return 22;
    }
}
inline int guest_setsockopt(int s, int level, int opt, const void* val, unsigned len) {
    if (level != 1 || len < 4) return 0;  // 1 = SOL_SOCKET do Linux; o resto e ignorado
    int o = 0;
    if (opt == 2) o = SO_REUSEADDR;
    else if (opt == 6) o = SO_BROADCAST;
    else if (opt == 7) o = SO_SNDBUF;
    else if (opt == 8) o = SO_RCVBUF;
    else return 0;
    return ::setsockopt(s, SOL_SOCKET, o, (const char*)val, (int)len);
}
struct Adapter { std::string name; uint32_t ip, bcast; };
inline std::vector<Adapter> adapters() {
    start();
    std::vector<Adapter> out;
    ULONG size = 32 * 1024;
    std::vector<unsigned char> buf(size);
    const ULONG flags = GAA_FLAG_SKIP_ANYCAST | GAA_FLAG_SKIP_MULTICAST | GAA_FLAG_SKIP_DNS_SERVER;
    auto* list = reinterpret_cast<IP_ADAPTER_ADDRESSES*>(buf.data());
    ULONG r = GetAdaptersAddresses(AF_INET, flags, nullptr, list, &size);
    if (r == ERROR_BUFFER_OVERFLOW) {
        buf.resize(size);
        list = reinterpret_cast<IP_ADAPTER_ADDRESSES*>(buf.data());
        r = GetAdaptersAddresses(AF_INET, flags, nullptr, list, &size);
    }
    if (r != NO_ERROR) return out;
    for (auto* a = list; a; a = a->Next) {
        if (a->OperStatus != IfOperStatusUp || a->IfType == IF_TYPE_SOFTWARE_LOOPBACK) continue;
        std::wstring w = std::wstring(a->FriendlyName) + L" " + a->Description;
        std::string d(w.begin(), w.end());
        const bool vpn = d.find("ZeroTier") != std::string::npos || d.find("Radmin") != std::string::npos ||
                         d.find("Hamachi") != std::string::npos || d.find("Tailscale") != std::string::npos ||
                         d.find("TAP-") != std::string::npos;
        for (auto* u = a->FirstUnicastAddress; u; u = u->Next) {
            const uint32_t ip = reinterpret_cast<sockaddr_in*>(u->Address.lpSockaddr)->sin_addr.s_addr;
            const int bits = u->OnLinkPrefixLength;
            const uint32_t mask = bits ? htonl(0xFFFFFFFFu << (32 - bits)) : 0;
            out.push_back({vpn ? "tun" : "eth", ip, bits >= 32 ? 0u : (ip | ~mask)});
        }
    }
    return out;
}
}  // namespace win_sock

// o codigo passa void*; o Winsock pede char*
inline int setsockopt(SOCKET s, int level, int opt, const void* v, int len) {
    return ::setsockopt(s, level, opt, static_cast<const char*>(v), len);
}
inline int sendto(SOCKET s, const void* p, size_t n, int, const sockaddr* to, int tl) {
    return ::sendto(s, static_cast<const char*>(p), (int)n, 0, to, tl);
}
inline int recvfrom(SOCKET s, void* p, size_t n, int flags, sockaddr* from, int* fl) {
    if (flags & 0x40) {  // MSG_DONTWAIT do Linux
        fd_set set;
        FD_ZERO(&set);
        FD_SET(s, &set);
        timeval zero{0, 0};
        if (::select(0, &set, nullptr, nullptr, &zero) <= 0) { WSASetLastError(WSAEWOULDBLOCK); return -1; }
    }
    return ::recvfrom(s, static_cast<char*>(p), (int)n, 0, from, fl);
}
''', "utf-8")

# ---- SASRT+: mesma juncao do Android (textos em ingles do SASRT+ valem em qualquer idioma) ----
(win / "runtime/obb_overlay.cpp").write_text(read(android / "runtime/obb_overlay.cpp"), "utf-8")

# ---- lado Java (nome, IP, foto) e sala ----
(win / "runtime/android/jni.cpp").write_text(read(android / "runtime/android/jni.cpp"), "utf-8")

# so o trecho de nome/foto do mobile_tour (o resto do arquivo do Android traz trapacas e afins)
src = read(android / "runtime/mobile_tour.cpp")
dst = read(win / "runtime/mobile_tour.cpp")
ADDR = ("005c350c", "0076b288", "007809e4", "00771d8c", "0049d8c8", "003fa59c", "00562dd0", "00562cfc", "0076b078")
block = src[src.index("void license_name("):src.index("void mobile_tour_install() {")]
decl = "".join("void fn_%s_orig(CPUState* c);\nextern void (*override_fn_%s)(CPUState* c);\n" % (a, a) for a in ADDR)
hooks = "".join(l + "\n" for l in src.splitlines() if any(l.strip().startswith("override_fn_%s =" % a) for a in ADDR))
dst = sub(dst, "void mobile_tour_install() {\n", block + "void mobile_tour_install() {\n" + hooks)
dst = sub(dst, "void fn_004c34d0_orig(CPUState* c);\n", decl + "void fn_004c34d0_orig(CPUState* c);\n")
i = dst.index("namespace")
head = ('#include <chrono>\n#include <map>\nextern "C" const uint8_t* saart_photo_override;\n'
        'extern "C" int saart_peer_photo_at(const char* name, int remote_index, int sole, uint8_t* rgba, uint32_t* hash);\n\n')
(win / "runtime/mobile_tour.cpp").write_text(dst[:i] + head + dst[i:], "utf-8")

have = read(win / "tools/lift_overrides.txt")
names = ("GetPlayerNameEiPc", "NetLocals7GetName", "FetchProfilePicture", "NetMatchPlayer6Update",
         "UpdateFetchingPicture", "LobbyGetPlayerPicture", "CreateProfilePicture", "LobbyGetPlayerName", "NetLocals9SetupName")
extra = [l for l in read(android / "tools/lift_overrides.txt").splitlines()
         if any(k in l for k in names) and l not in have]
(win / "tools/lift_overrides.txt").write_text(have.rstrip("\n") + "\n" + "\n".join(extra) + "\n", "utf-8")

p = win / "CMakeLists.txt"
p.write_text(read(p).rstrip("\n") + "\n\nif(WIN32)\n  target_link_libraries(runtime PUBLIC ws2_32 iphlpapi)\nendif()\n", "utf-8")

# ---- config.ini -> variaveis que o multiplayer le ----
p = win / "platform/desktop/game_main.cpp"
s = read(p)
s = sub(s, '" %31[^= ] = %31s"', '" %31[^= ] = %31[^\\r\\n]"')
s = sub(s, 'else if (key == "language") language = val;\n',
        'else if (key == "language") language = val;\n'
        '                else if (key == "multiplayer" && val == "1") _putenv_s("SAART_LAN", "1");\n'
        '                else if (key == "name") _putenv_s("SAART_NAME", val.substr(0, 15).c_str());\n'
        '                else if (key == "peer") _putenv_s("SAART_PEER", val.c_str());\n')
s = sub(s, 'if (fullscreen) _putenv_s("SASRT_FULLSCREEN", "1");',
        'if (fs::exists("avatar.rgba")) _putenv_s("SAART_AVATAR", "avatar.rgba");\n'
        '        if (fullscreen) _putenv_s("SASRT_FULLSCREEN", "1");')
p.write_text(s, "utf-8")

# ---- launcher ----
p = win / "platform/desktop/launcher/Launcher.ps1"
s = read(p)
s = sub(s, "ClientSize = '320,245'", "ClientSize = '320,430'")
s = sub(s, "sasrtplus = '1' }", "sasrtplus = '1'; multiplayer = '0'; name = 'Player'; peer = '' }")
s = sub(s, "$form.Controls.AddRange(", r'''$mp = New-Object Windows.Forms.CheckBox -Property @{ Text = 'Multiplayer (rede local)'; Location = '110,245'; Width = 200; Checked = ($cfg.multiplayer -eq '1') }
Label 'Seu nome' 275
$nick = New-Object Windows.Forms.TextBox -Property @{ Location = '110,275'; Width = 190; MaxLength = 15; Text = $cfg.name }
Label 'IP do amigo' 305
$peer = New-Object Windows.Forms.TextBox -Property @{ Location = '110,305'; Width = 190; Text = $cfg.peer }
$form.Controls.AddRange(@($mp, $nick, $peer))

# foto de perfil: mesmos arquivos do Android (avatar.png e avatar.rgba, 256x256)
$avatarPng = Join-Path $dir 'avatar.png'
$avatarRaw = Join-Path $dir 'avatar.rgba'
Label 'Foto' 340
$face = New-Object Windows.Forms.PictureBox -Property @{ Location = '110,340'; Size = '72,72'; SizeMode = 'Zoom'; BorderStyle = 'FixedSingle' }
$pick = New-Object Windows.Forms.Button -Property @{ Text = 'Escolher foto...'; Location = '190,340'; Size = '110,32' }
$clear = New-Object Windows.Forms.Button -Property @{ Text = 'Remover foto'; Location = '190,380'; Size = '110,32' }
function Show-Photo {
    $face.Image = $null
    if (Test-Path $avatarPng) {
        $ms = New-Object IO.MemoryStream(,[IO.File]::ReadAllBytes($avatarPng))
        $face.Image = [Drawing.Image]::FromStream($ms)
    }
}
function Save-Photo($path) {
    $ms = New-Object IO.MemoryStream(,[IO.File]::ReadAllBytes($path))
    $src = [Drawing.Image]::FromStream($ms)
    if ($src.PropertyIdList -contains 274) {  # orientacao da camera
        switch ($src.GetPropertyItem(274).Value[0]) {
            3 { $src.RotateFlip('Rotate180FlipNone') }
            6 { $src.RotateFlip('Rotate90FlipNone') }
            8 { $src.RotateFlip('Rotate270FlipNone') }
        }
    }
    $side = [Math]::Min($src.Width, $src.Height)  # recorte quadrado no centro
    $bmp = New-Object Drawing.Bitmap(256, 256, [Drawing.Imaging.PixelFormat]::Format32bppArgb)
    $g = [Drawing.Graphics]::FromImage($bmp)
    $g.InterpolationMode = 'HighQualityBicubic'
    $g.Clear([Drawing.Color]::Black)
    $to = New-Object Drawing.Rectangle(0, 0, 256, 256)
    $g.DrawImage($src, $to, [int](($src.Width - $side) / 2), [int](($src.Height - $side) / 2), $side, $side, [Drawing.GraphicsUnit]::Pixel)
    $g.Dispose()
    $bmp.Save($avatarPng, [Drawing.Imaging.ImageFormat]::Png)
    $data = $bmp.LockBits($to, 'ReadOnly', $bmp.PixelFormat)
    $raw = New-Object byte[] (256 * 256 * 4)
    [Runtime.InteropServices.Marshal]::Copy($data.Scan0, $raw, 0, $raw.Length)
    $bmp.UnlockBits($data)
    for ($i = 0; $i -lt $raw.Length; $i += 4) { $b = $raw[$i]; $raw[$i] = $raw[$i + 2]; $raw[$i + 2] = $b }  # BGRA -> RGBA
    [IO.File]::WriteAllBytes($avatarRaw, $raw)
    $bmp.Dispose(); $src.Dispose()
}
$pick.Add_Click({
    $d = New-Object Windows.Forms.OpenFileDialog -Property @{ Title = 'Escolha a foto'; Filter = 'Imagens|*.png;*.jpg;*.jpeg;*.bmp;*.gif' }
    if ($d.ShowDialog() -ne 'OK') { return }
    try { Save-Photo $d.FileName; Show-Photo }
    catch { [void][Windows.Forms.MessageBox]::Show("Não foi possível usar essa imagem: $_", 'SASRT') }
})
$clear.Add_Click({ Remove-Item $avatarPng, $avatarRaw -ErrorAction SilentlyContinue; Show-Photo })
$form.Controls.AddRange(@($face, $pick, $clear))
Show-Photo
$form.Controls.AddRange(''')
s = sub(s, '"sasrtplus=$([int]$plus.Checked)")',
        '"sasrtplus=$([int]$plus.Checked)", "multiplayer=$([int]$mp.Checked)", "name=$($nick.Text)", "peer=$($peer.Text)")')
s = sub(s, "Get-Content $ini |", "Get-Content $ini -Encoding UTF8 |")
s, n = re.subn(r"Set-Content \$ini (@\(.*\))\n", r"[IO.File]::WriteAllLines($ini, [string[]]\1)\n", s)
assert n == 1
p.write_text(s, "utf-8-sig")
print("win_lan.py: multiplayer no Windows ok")
