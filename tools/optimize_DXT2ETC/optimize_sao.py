#!/usr/bin/env python3
"""Optimizes track textures (.etc.cpu.sao + .etc.gpu.sao) from SASRT mobile.
Usage: python optimize_sao.py TRACKS.zip [OUTPUT.zip] (or INPUT_FOLDER OUTPUT_FOLDER)
     options: [--diff 512] [--norm 256] [--spec 256] [--lightmap 2048] [--sem-etc1]
Optional (much faster): pip install etcpak texture2ddecoder
Without them, use etcpak_puro.py and texture2ddecoder_puro.py (same folder).
"""
import argparse, bisect, collections, glob, io, os, shutil, struct, sys, tempfile, time, zipfile
try:   # as bibliotecas em C, se existirem, são muito mais rápidas
    import etcpak, texture2ddecoder
except ImportError:
    import etcpak_puro as etcpak
    import texture2ddecoder_puro as texture2ddecoder

TEX = 0x0C82D1D6
RGBA, DXT1, DXT5, HDR, ETC1 = 0x01, 0x04, 0x06, 0x0D, 0x19
NOMES = {RGBA: 'RGBA32', DXT1: 'DXT1', DXT5: 'DXT5', HDR: 'RGBA16F', ETC1: 'ETC1'}

def tam(fmt, w, h):
    if fmt in (RGBA, HDR):
        return w * h * (4 if fmt == RGBA else 8)
    return max(1, (w + 3) // 4) * max(1, (h + 3) // 4) * (16 if fmt == DXT5 else 8)

def fim(off, n):               # cada mip: dados, ">>>>", zeros, "<<<<", alinhado em 32
    return (off + n + 8 + 31) & ~31

def guardar(niveis):
    out = bytearray()
    for d in niveis:
        a = len(out); b = fim(a, len(d))
        out += d + b'>>>>' + bytes(b - a - len(d) - 8) + b'<<<<'
    return bytes(out)

def separar(blob, fmt, w, h, mips, faces):
    off, res = 0, []
    for _ in range(faces):
        face = []
        for i in range(mips):
            n = tam(fmt, max(1, w >> i), max(1, h >> i))
            if blob[off + n:off + n + 4] != b'>>>>':
                return None
            face.append(blob[off:off + n]); off = fim(off, n)
        res.append(face)
    return res if off == len(blob) else None

def trocar_rb(d):
    out = bytearray(d)
    out[0::4], out[2::4] = d[2::4], d[0::4]
    return bytes(out)

def dxt1_transparente(d):
    """DXT1 usa transparência quando c0 <= c1 e algum pixel aponta o índice 3."""
    for c0, c1, bits in struct.iter_unpack('<HHI', d):
        if c0 <= c1 and bits & (bits >> 1) & 0x55555555:
            return True
    return False

def rgba_de(d, fmt, w, h):
    """Devolve os bytes RGBA da imagem."""
    if fmt == RGBA:            # o arquivo guarda BGRA
        return trocar_rb(d)
    pw, ph = (w + 3) & ~3, (h + 3) & ~3
    dec = texture2ddecoder.decode_bc1 if fmt == DXT1 else texture2ddecoder.decode_bc3
    a = dec(d, pw, ph)
    if (pw, ph) != (w, h):
        a = b''.join(a[y * pw * 4:(y * pw + w) * 4] for y in range(h))
    return trocar_rb(a)

def para_etc1(img, w, h):
    pw, ph = (w + 3) & ~3, (h + 3) & ~3
    if (pw, ph) != (w, h):     # repete a borda
        linhas = [img[y * w * 4:(y + 1) * w * 4] for y in range(h)]
        linhas = [l + l[-4:] * (pw - w) for l in linhas]
        img = b''.join(linhas + [linhas[-1]] * (ph - h))
    return etcpak.compress_etc1_rgb(img, pw, ph)

def categoria(nome):
    n = nome.lower()
    if 'lightmap' in n: return 'lightmap'
    base = n.replace('.texture', '').rsplit('.', 1)[0]
    if base.endswith(('_norm', '_normal')) or 'normal' in base: return 'norm'
    if base.endswith('_spec'): return 'spec'
    return 'diff'

def otimizar(cpu_in, gpu_in, cpu_out, gpu_out, cfg):
    cpu = bytearray(open(cpu_in, 'rb').read())
    gpu = open(gpu_in, 'rb').read()
    u = lambda o: struct.unpack_from('<I', cpu, o)[0]
    saida, o, off, st = [], 0, 0, collections.Counter()
    while o + 32 <= len(cpu):
        tipo, _, ctam, _, gtam, _ = struct.unpack_from('<6I', cpu, o)
        if not ctam: break
        blob = gpu[off:off + gtam]; off += gtam
        if tipo == TEX and gtam:
            nome = bytes(cpu[o + 0x60:o + ctam]).split(b'\0')[0].decode('latin1').split('/')[-1]
            w, h, mips, fmt, cubo = u(o + 0x2C), u(o + 0x30), u(o + 0x3C), u(o + 0x38), u(o + 0x40)
            faces = 6 if cubo else 1
            partes = separar(blob, fmt, w, h, mips, faces) if fmt in NOMES else None
            if partes is None:
                st['não reconhecidas (copiadas)'] += 1
            else:
                cat = categoria(nome)
                limite = getattr(cfg, cat)
                corte = 0
                while max(w, h) >> corte > limite and corte < mips - 1:
                    corte += 1
                if corte:
                    partes = [f[corte:] for f in partes]
                    w, h, mips = max(1, w >> corte), max(1, h >> corte), mips - corte
                    st['reduzidas'] += 1
                novo = fmt
                # ETC1 não tem alpha: só converte se o alpha for 100% opaco.
                # Normal maps ficam como estão (DXT5 guarda o X no alpha).
                if (not cfg.sem_etc1 and not cubo and cat in ('diff', 'spec', 'lightmap') and 'mask' not in nome.lower()
                        and fmt in (RGBA, DXT1, DXT5) and min(w, h) >= 4):
                    imgs = [rgba_de(d, fmt, max(1, w >> i), max(1, h >> i)) for i, d in enumerate(partes[0])]
                    transparente = fmt == DXT1 and dxt1_transparente(partes[0][0])
                    if not transparente and min(imgs[0][3::4]) >= 250:
                        partes = [[para_etc1(im, max(1, w >> i), max(1, h >> i)) for i, im in enumerate(imgs)]]
                        novo = ETC1
                        st[f'{NOMES[fmt]} -> ETC1'] += 1
                    else:
                        st['mantidas por terem alpha'] += 1
                blob = guardar([d for f in partes for d in f])
                for pos, v in ((0x10, len(blob)), (0x14, len(blob)), (0x58, len(blob)),
                               (0x2C, w), (0x30, h), (0x38, novo), (0x3C, mips)):
                    struct.pack_into('<I', cpu, o + pos, v)
        saida.append(blob); o += ctam
        if tipo == TEX and gtam:
            if time.time() - otimizar.ultimo > 10:
                otimizar.ultimo = time.time()
                print(f'    ... {off / max(1, len(gpu)):.0%}', flush=True)
    assert off == len(gpu), 'o .gpu não bate com o .cpu'
    dados = b''.join(saida)
    open(cpu_out, 'wb').write(cpu); open(gpu_out, 'wb').write(dados)
    return len(gpu), len(dados), st

class Partes(io.RawIOBase):
    """Lê .zip.001, .zip.002... como um arquivo só, sem juntar no disco."""
    def __init__(self, primeiro):
        base = primeiro[:-3]; self.arqs, self.ini, self.total, self.pos = [], [], 0, 0
        i = 1
        while os.path.exists(f'{base}{i:03d}'):
            f = open(f'{base}{i:03d}', 'rb'); self.arqs.append(f); self.ini.append(self.total)
            self.total += os.path.getsize(f.name); i += 1
    def readable(self): return True
    def seekable(self): return True
    def tell(self): return self.pos
    def seek(self, d, de=0):
        self.pos = (0, self.pos, self.total)[de] + d
        return self.pos
    def readinto(self, b):
        if self.pos >= self.total: return 0
        i = bisect.bisect_right(self.ini, self.pos) - 1
        self.arqs[i].seek(self.pos - self.ini[i])
        d = self.arqs[i].read(len(b))
        b[:len(d)] = d; self.pos += len(d)
        return len(d)

def otimizar_zip(entrada, saida, cfg):
    fonte = io.BufferedReader(Partes(entrada)) if entrada.endswith('.001') else entrada
    falhas, antes, depois = [], 0, 0
    pasta_tmp = os.path.dirname(os.path.abspath(saida))
    with zipfile.ZipFile(fonte) as zin, zipfile.ZipFile(saida, 'w', zipfile.ZIP_DEFLATED) as zout:
        nomes = {i.filename: i for i in zin.infolist() if not i.is_dir()}
        pares = {}
        for n in nomes:
            if n.lower().endswith('.gpu.sao'):
                chave = (n[:-8] + '.cpu.sao').lower()
                c = next((x for x in nomes if x.lower() == chave), None)
                if c: pares[n] = c
                else: falhas.append(f'{n}: sem o .cpu.sao correspondente (copiado sem alterar)')
        usados = set(pares) | set(pares.values())
        def copiar(n):
            info = zipfile.ZipInfo(n, nomes[n].date_time); info.compress_type = zipfile.ZIP_DEFLATED
            with zin.open(n) as a, zout.open(info, 'w', force_zip64=True) as b:
                shutil.copyfileobj(a, b, 1 << 20)
        for n in nomes:
            if n not in usados: copiar(n)
        for k, (g, c) in enumerate(sorted(pares.items()), 1):
            print(f'[{k}/{len(pares)}] {g}', flush=True)
            with tempfile.TemporaryDirectory(dir=pasta_tmp) as t:
                ent = [os.path.join(t, x) for x in ('c', 'g', 'c2', 'g2')]
                for origem, destino in ((c, ent[0]), (g, ent[1])):
                    with zin.open(origem) as a, open(destino, 'wb') as b:
                        shutil.copyfileobj(a, b, 1 << 20)
                try:
                    x, y, st = otimizar(*ent, cfg)
                except Exception as e:
                    falhas.append(f'{g}: {type(e).__name__}: {e} (copiado sem alterar)')
                    copiar(c); copiar(g); continue
                antes += x; depois += y
                print(f'    GPU {x/1e6:.1f} MB -> {y/1e6:.1f} MB', flush=True)
                zout.write(ent[2], c); zout.write(ent[3], g)
    print(f'\nTotal GPU: {antes/1e6:.1f} MB -> {depois/1e6:.1f} MB')
    for f in falhas: print('AVISO', f)
    print('Salvo em', saida)

otimizar.ultimo = 0

def main():
    p = argparse.ArgumentParser()
    p.add_argument('entrada', help='pasta, .zip ou .zip.001'); p.add_argument('saida', nargs='?')
    p.add_argument('--diff', type=int, default=512)
    p.add_argument('--norm', type=int, default=256)
    p.add_argument('--spec', type=int, default=256)
    p.add_argument('--lightmap', type=int, default=2048)
    p.add_argument('--sem-etc1', action='store_true')
    args = sys.argv[1:]
    if not args:   # QPython: tocar em "run" e digitar o caminho
        args = [input('Caminho do .zip (ex.: /sdcard/pistas.zip): ').strip().strip('"')]
    cfg = p.parse_args(args)
    if not cfg.sem_etc1 and etcpak.__name__ == 'etcpak_puro':
        print('Usando o ETC1 em Python puro (lento). Para pular a conversão: --sem-etc1')
    if os.path.isfile(cfg.entrada):
        base = cfg.entrada[:-4] if cfg.entrada.endswith('.001') else cfg.entrada
        saida = cfg.saida or os.path.splitext(base)[0] + '_otimizado.zip'
        if os.path.abspath(saida) in (os.path.abspath(cfg.entrada), os.path.abspath(base)):
            sys.exit('O zip de saída precisa ter outro nome.')
        return otimizar_zip(cfg.entrada, saida, cfg)
    if not cfg.saida: sys.exit('Informe a pasta de saída.')
    if os.path.abspath(cfg.entrada) == os.path.abspath(cfg.saida):
        sys.exit('Use uma pasta de saída diferente da entrada.')
    os.makedirs(cfg.saida, exist_ok=True)
    for f in os.listdir(cfg.entrada):
        if os.path.isfile(os.path.join(cfg.entrada, f)):
            shutil.copy(os.path.join(cfg.entrada, f), os.path.join(cfg.saida, f))
    cpus = glob.glob(os.path.join(glob.escape(cfg.entrada), '*.cpu.sao'))
    if not cpus: sys.exit('Nenhum .cpu.sao na pasta.')
    for c in cpus:
        nome = os.path.basename(c); g = nome.replace('.cpu.sao', '.gpu.sao')
        a, b, st = otimizar(c, os.path.join(cfg.entrada, g), os.path.join(cfg.saida, nome),
                            os.path.join(cfg.saida, g), cfg)
        print(f'{nome}: GPU {a/1e6:.1f} MB -> {b/1e6:.1f} MB')
        for k, v in st.items(): print(f'  {k}: {v}')

if __name__ == '__main__':
    main()
