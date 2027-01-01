"""Traduz o menu de graficos do launcher Android para o Windows.
Uso: python port_launcher.py <arvore ja com patch android> <arvore ja com patch windows>"""
import pathlib, re, sys

android, win = map(pathlib.Path, sys.argv[1:3])
java = (android / "platform/android/java/gg/gdgohan/saart/LauncherActivity.java").read_text("utf-8")
cpp = (android / "platform/android/android_main.cpp").read_text("utf-8")
fields = (win / "runtime/host_config.h").read_text("utf-8")

def array(name):
    body = re.search(r"\b%s\s*=\s*\{(.*?)\n\s*\};" % name, java, re.S).group(1)
    return [re.findall(r'"((?:[^"\\]|\\.)*)"', row) for row in re.findall(r'\{("(?:.*?)")\}', body)]

gfx, presets = array("GFX"), array("PRESETS")[:5]   # os perfis por GPU de celular ficam de fora

# ---- C++: o mesmo bloco do Android, sem os campos que o Windows nao tem ----
start = cpp.index('if (std::ifstream gf{base + "/graphics.txt"}')
depth, i = 0, cpp.index("{", cpp.index("gf &&", start))
while True:
    depth += {"{": 1, "}": -1}.get(cpp[i], 0)
    if depth == 0: break
    i += 1
block = cpp[start:i + 1].replace(" && g_live_file.empty()", "")
block = re.sub(r"const int luz = .*?, sombra", 'const int luz = (int)g("luz", 0), sombra', block)
missing = {f for f in re.findall(r"cfg\.(\w+)", block) if not re.search(r"\b%s\b" % f, fields)}
for f in missing:   # tira "cfg.x = valor" inclusive em atribuicoes encadeadas
    block = re.sub(r"\n[ \t]*cfg\.%s = [^;\n]*;" % f, "", block)
    block = re.sub(r"cfg\.%s = " % f, "", block)
    block = re.sub(r"cfg\.%s\b" % f, "false", block)   # leituras do campo
left = [l for l in block.splitlines() if any("cfg." + f in l for f in missing)]
assert not left, left

main = win / "platform/desktop/game_main.cpp"
s = main.read_text("utf-8")
mark = "    app::BootOptions boot;\n"
assert s.count(mark) == 1
code = ('    {  // graphics.txt (launcher)\n        const std::string base = ".";\n        const int g_es = 3;\n    '
        + block + "\n    }\n")
s = s.replace(mark, code + mark)
main.write_text("#include <fstream>\n#include <map>\n#include <string>\n" + s, "utf-8")

# ---- opcoes do menu: so as que o C++ acima ainda le ----
used = set(re.findall(r'\bg\("(\w+)"', block))
def q(t): return "'" + t.replace("'", "''") + "'"
rows, keep = [], []
for n, (key, pt, _en, opts) in enumerate(gfx):
    if key not in used: continue
    if key == "luz": opts = "0:Original do jogo|2:PC"
    keep.append(n)
    pairs = [o.split(":", 1) for o in opts.split("|")]
    rows.append("@{k=%s; n=%s; v=@(%s); t=@(%s)}" % (q(key), q(pt),
                ",".join(q(a) for a, _ in pairs), ",".join(q(b) for _, b in pairs)))
def value(p, n):   # "luz leve" nao existe no Windows: vira a luz original
    v = p[-1].split()[n]
    return "0" if gfx[n][0] == "luz" and v == "1" else v
levels = ["@{n=%s; v=@(%s)}" % (q(p[0]), ",".join(q(value(p, n)) for n in keep)) for p in presets]

ps = "$gfx = @(\n" + ",\n".join(rows) + "\n)\n$levels = @(\n" + ",\n".join(levels) + "\n)\n" + r'''
function Show-Graphics($dir) {
    $file = Join-Path $dir 'graphics.txt'
    $saved = @{}
    if (Test-Path $file) { Get-Content $file | ForEach-Object { $k, $v = $_ -split ' ', 2; $saved[$k] = $v } }
    $f = New-Object Windows.Forms.Form -Property @{ Text = 'Gráficos'; ClientSize = '440,560'; AutoScroll = $true; StartPosition = 'CenterParent' }
    $boxes = @()
    function Btn($text, $x, $y, $w) { $b = New-Object Windows.Forms.Button -Property @{ Text = $text; Location = "$x,$y"; Width = $w }; $f.Controls.Add($b); $b }
    $x = 10
    foreach ($l in $levels) {
        $b = Btn $l.n $x 10 80; $x += 83; $b.Tag = $l.v
        $b.Add_Click({ for ($i = 0; $i -lt $boxes.Count; $i++) { $j = [array]::IndexOf($gfx[$i].v, $this.Tag[$i]); if ($j -ge 0) { $boxes[$i].SelectedIndex = $j } } })
    }
    $y = 45
    foreach ($o in $gfx) {
        $f.Controls.Add((New-Object Windows.Forms.Label -Property @{ Text = $o.n; Location = "10,$($y + 3)"; Width = 230 }))
        $c = New-Object Windows.Forms.ComboBox -Property @{ Location = "245,$y"; Width = 160; DropDownStyle = 'DropDownList' }
        [void]$c.Items.AddRange($o.t)
        $c.SelectedIndex = [Math]::Max(0, [array]::IndexOf($o.v, $saved[$o.k]))
        $f.Controls.Add($c); $boxes += $c; $y += 28
    }
    if ($saved.Count -eq 0) { $d = $levels[3].v; for ($i = 0; $i -lt $boxes.Count; $i++) { $boxes[$i].SelectedIndex = [Math]::Max(0, [array]::IndexOf($gfx[$i].v, $d[$i])) } }
    (Btn 'Salvar' 10 ($y + 10) 190).Add_Click({
        Set-Content $file @(for ($i = 0; $i -lt $boxes.Count; $i++) { "$($gfx[$i].k) $($gfx[$i].v[$boxes[$i].SelectedIndex])" })
        $f.Close()
    })
    (Btn 'Automático' 215 ($y + 10) 190).Add_Click({ Remove-Item $file -ErrorAction SilentlyContinue; $f.Close() })
    [void]$f.ShowDialog()
}
'''
d = win / "platform/desktop/launcher"
(d / "Graphics.ps1").write_text(ps, "utf-8-sig")
L = d / "Launcher.ps1"
s = L.read_text("utf-8-sig")
assert "$form.Controls.AddRange(" in s and "ClientSize = '320,210'" in s
s = s.replace("ClientSize = '320,210'", "ClientSize = '320,245'").replace("$form.Controls.AddRange(", r'''. (Join-Path $dir 'Graphics.ps1')
$gb = New-Object Windows.Forms.Button -Property @{ Text = 'Gráficos...'; Location = '110,200'; Size = '190,30' }
$gb.Add_Click({ Show-Graphics $dir })
$form.Controls.Add($gb)
$form.Controls.AddRange(''')
L.write_text(s, "utf-8-sig")
print("launcher: opcoes =", sorted(used), "| sem suporte =", sorted(missing))
