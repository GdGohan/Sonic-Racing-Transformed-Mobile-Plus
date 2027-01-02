#!/usr/bin/env python3
"""Optimizes SASRT mobile track textures (.etc.cpu.sao + .etc.gpu.sao).
Usage: python optimize_sao.py TRACKS.zip [OUTPUT.zip]   (or INPUT_FOLDER OUTPUT_FOLDER)
       options: [--diff 512] [--norm 256] [--spec 256] [--lightmap 2048] [--no-etc1]
Optional (much faster): pip install etcpak texture2ddecoder
Without them, etcpak_puro.py and texture2ddecoder_puro.py are used (same folder).
"""
import argparse, bisect, collections, glob, io, os, shutil, struct, sys, tempfile, time, zipfile
try:   # the C libraries, when available, are much faster
    import etcpak, texture2ddecoder
except ImportError:
    import etcpak_puro as etcpak
    import texture2ddecoder_puro as texture2ddecoder

TEX = 0x0C82D1D6
RGBA, DXT1, DXT5, HDR, ETC1 = 0x01, 0x04, 0x06, 0x0D, 0x19
NAMES = {RGBA: 'RGBA32', DXT1: 'DXT1', DXT5: 'DXT5', HDR: 'RGBA16F', ETC1: 'ETC1'}

def level_size(fmt, w, h):
    if fmt in (RGBA, HDR):
        return w * h * (4 if fmt == RGBA else 8)
    return max(1, (w + 3) // 4) * max(1, (h + 3) // 4) * (16 if fmt == DXT5 else 8)

def level_end(off, n):         # each mip: data, ">>>>", zeros, "<<<<", aligned to 32
    return (off + n + 8 + 31) & ~31

def join_levels(levels):
    out = bytearray()
    for d in levels:
        a = len(out); b = level_end(a, len(d))
        out += d + b'>>>>' + bytes(b - a - len(d) - 8) + b'<<<<'
    return bytes(out)

def split_levels(blob, fmt, w, h, mips, faces):
    off, result = 0, []
    for _ in range(faces):
        face = []
        for i in range(mips):
            n = level_size(fmt, max(1, w >> i), max(1, h >> i))
            if blob[off + n:off + n + 4] != b'>>>>':
                return None
            face.append(blob[off:off + n]); off = level_end(off, n)
        result.append(face)
    return result if off == len(blob) else None

def swap_rb(d):
    out = bytearray(d)
    out[0::4], out[2::4] = d[2::4], d[0::4]
    return bytes(out)

def dxt1_has_transparency(d):
    """DXT1 is transparent when c0 <= c1 and some pixel uses index 3."""
    for c0, c1, bits in struct.iter_unpack('<HHI', d):
        if c0 <= c1 and bits & (bits >> 1) & 0x55555555:
            return True
    return False

def to_rgba(d, fmt, w, h):
    """Returns the image as RGBA bytes."""
    if fmt == RGBA:            # the file stores BGRA
        return swap_rb(d)
    pw, ph = (w + 3) & ~3, (h + 3) & ~3
    dec = texture2ddecoder.decode_bc1 if fmt == DXT1 else texture2ddecoder.decode_bc3
    a = dec(d, pw, ph)
    if (pw, ph) != (w, h):
        a = b''.join(a[y * pw * 4:(y * pw + w) * 4] for y in range(h))
    return swap_rb(a)

def to_etc1(img, w, h):
    pw, ph = (w + 3) & ~3, (h + 3) & ~3
    if (pw, ph) != (w, h):     # repeat the edge pixels
        rows = [img[y * w * 4:(y + 1) * w * 4] for y in range(h)]
        rows = [r + r[-4:] * (pw - w) for r in rows]
        img = b''.join(rows + [rows[-1]] * (ph - h))
    return etcpak.compress_etc1_rgb(img, pw, ph)

def category(name):
    n = name.lower()
    if 'lightmap' in n: return 'lightmap'
    base = n.replace('.texture', '').rsplit('.', 1)[0]
    if base.endswith(('_norm', '_normal')) or 'normal' in base: return 'norm'
    if base.endswith('_spec'): return 'spec'
    return 'diff'

def optimize(cpu_in, gpu_in, cpu_out, gpu_out, cfg):
    cpu = bytearray(open(cpu_in, 'rb').read())
    gpu = open(gpu_in, 'rb').read()
    u = lambda o: struct.unpack_from('<I', cpu, o)[0]
    output, o, off, stats = [], 0, 0, collections.Counter()
    while o + 32 <= len(cpu):
        kind, _, csize, _, gsize, _ = struct.unpack_from('<6I', cpu, o)
        if not csize: break
        blob = gpu[off:off + gsize]; off += gsize
        if kind == TEX and gsize:
            name = bytes(cpu[o + 0x60:o + csize]).split(b'\0')[0].decode('latin1').split('/')[-1]
            w, h, mips, fmt, cube = u(o + 0x2C), u(o + 0x30), u(o + 0x3C), u(o + 0x38), u(o + 0x40)
            faces = 6 if cube else 1
            parts = split_levels(blob, fmt, w, h, mips, faces) if fmt in NAMES else None
            if parts is None:
                stats['unrecognized (copied)'] += 1
            else:
                cat = category(name)
                limit = getattr(cfg, cat)
                skip = 0
                while max(w, h) >> skip > limit and skip < mips - 1:
                    skip += 1
                if skip:
                    parts = [f[skip:] for f in parts]
                    w, h, mips = max(1, w >> skip), max(1, h >> skip), mips - skip
                    stats['downscaled'] += 1
                new_fmt = fmt
                # ETC1 has no alpha: convert only if the texture is fully opaque.
                # Normal maps stay as they are (DXT5 keeps X in the alpha channel).
                if (not cfg.no_etc1 and not cube and cat in ('diff', 'spec', 'lightmap') and 'mask' not in name.lower()
                        and fmt in (RGBA, DXT1, DXT5) and min(w, h) >= 4):
                    imgs = [to_rgba(d, fmt, max(1, w >> i), max(1, h >> i)) for i, d in enumerate(parts[0])]
                    transparent = fmt == DXT1 and dxt1_has_transparency(parts[0][0])
                    if not transparent and min(imgs[0][3::4]) >= 250:
                        parts = [[to_etc1(im, max(1, w >> i), max(1, h >> i)) for i, im in enumerate(imgs)]]
                        new_fmt = ETC1
                        stats[f'{NAMES[fmt]} -> ETC1'] += 1
                    else:
                        stats['kept because of alpha'] += 1
                blob = join_levels([d for f in parts for d in f])
                for pos, v in ((0x10, len(blob)), (0x14, len(blob)), (0x58, len(blob)),
                               (0x2C, w), (0x30, h), (0x38, new_fmt), (0x3C, mips)):
                    struct.pack_into('<I', cpu, o + pos, v)
        output.append(blob); o += csize
        if kind == TEX and gsize:
            if time.time() - optimize.last_report > 10:
                optimize.last_report = time.time()
                print(f'    ... {off / max(1, len(gpu)):.0%}', flush=True)
    assert off == len(gpu), 'the .gpu file does not match the .cpu file'
    data = b''.join(output)
    open(cpu_out, 'wb').write(cpu); open(gpu_out, 'wb').write(data)
    return len(gpu), len(data), stats

class SplitFile(io.RawIOBase):
    """Reads .zip.001, .zip.002... as a single file, without joining them on disk."""
    def __init__(self, first):
        base = first[:-3]; self.files, self.starts, self.total, self.pos = [], [], 0, 0
        i = 1
        while os.path.exists(f'{base}{i:03d}'):
            f = open(f'{base}{i:03d}', 'rb'); self.files.append(f); self.starts.append(self.total)
            self.total += os.path.getsize(f.name); i += 1
    def readable(self): return True
    def seekable(self): return True
    def tell(self): return self.pos
    def seek(self, d, whence=0):
        self.pos = (0, self.pos, self.total)[whence] + d
        return self.pos
    def readinto(self, b):
        if self.pos >= self.total: return 0
        i = bisect.bisect_right(self.starts, self.pos) - 1
        self.files[i].seek(self.pos - self.starts[i])
        d = self.files[i].read(len(b))
        b[:len(d)] = d; self.pos += len(d)
        return len(d)

def optimize_zip(src, dst, cfg):
    source = io.BufferedReader(SplitFile(src)) if src.endswith('.001') else src
    warnings, before, after = [], 0, 0
    tmp_dir = os.path.dirname(os.path.abspath(dst))
    with zipfile.ZipFile(source) as zin, zipfile.ZipFile(dst, 'w', zipfile.ZIP_DEFLATED) as zout:
        names = {i.filename: i for i in zin.infolist() if not i.is_dir()}
        pairs = {}
        for n in names:
            if n.lower().endswith('.gpu.sao'):
                key = (n[:-8] + '.cpu.sao').lower()
                c = next((x for x in names if x.lower() == key), None)
                if c: pairs[n] = c
                else: warnings.append(f'{n}: no matching .cpu.sao (copied unchanged)')
        used = set(pairs) | set(pairs.values())
        def copy(n):
            info = zipfile.ZipInfo(n, names[n].date_time); info.compress_type = zipfile.ZIP_DEFLATED
            with zin.open(n) as a, zout.open(info, 'w', force_zip64=True) as b:
                shutil.copyfileobj(a, b, 1 << 20)
        for n in names:
            if n not in used: copy(n)
        for k, (g, c) in enumerate(sorted(pairs.items()), 1):
            print(f'[{k}/{len(pairs)}] {g}', flush=True)
            with tempfile.TemporaryDirectory(dir=tmp_dir) as t:
                tmp = [os.path.join(t, x) for x in ('c', 'g', 'c2', 'g2')]
                for origin, target in ((c, tmp[0]), (g, tmp[1])):
                    with zin.open(origin) as a, open(target, 'wb') as b:
                        shutil.copyfileobj(a, b, 1 << 20)
                try:
                    x, y, _ = optimize(*tmp, cfg)
                except Exception as e:
                    warnings.append(f'{g}: {type(e).__name__}: {e} (copied unchanged)')
                    copy(c); copy(g); continue
                before += x; after += y
                print(f'    GPU {x/1e6:.1f} MB -> {y/1e6:.1f} MB', flush=True)
                zout.write(tmp[2], c); zout.write(tmp[3], g)
    print(f'\nTotal GPU: {before/1e6:.1f} MB -> {after/1e6:.1f} MB')
    for w in warnings: print('WARNING', w)
    print('Saved to', dst)

optimize.last_report = 0

def main():
    p = argparse.ArgumentParser()
    p.add_argument('input', help='folder, .zip or .zip.001'); p.add_argument('output', nargs='?')
    p.add_argument('--diff', type=int, default=512)
    p.add_argument('--norm', type=int, default=256)
    p.add_argument('--spec', type=int, default=256)
    p.add_argument('--lightmap', type=int, default=2048)
    p.add_argument('--no-etc1', action='store_true')
    args = sys.argv[1:]
    if not args:   # QPython: tap "run" and type the path
        args = [input('Path to the .zip (e.g. /sdcard/tracks.zip): ').strip().strip('"')]
    cfg = p.parse_args(args)
    if not cfg.no_etc1 and etcpak.__name__ == 'etcpak_puro':
        print('Using the pure Python ETC1 encoder (slow). To skip conversion: --no-etc1')
    if os.path.isfile(cfg.input):
        base = cfg.input[:-4] if cfg.input.endswith('.001') else cfg.input
        dst = cfg.output or os.path.splitext(base)[0] + '_optimized.zip'
        if os.path.abspath(dst) in (os.path.abspath(cfg.input), os.path.abspath(base)):
            sys.exit('The output zip needs a different name.')
        return optimize_zip(cfg.input, dst, cfg)
    if not cfg.output: sys.exit('Please give an output folder.')
    if os.path.abspath(cfg.input) == os.path.abspath(cfg.output):
        sys.exit('The output folder must be different from the input folder.')
    os.makedirs(cfg.output, exist_ok=True)
    for f in os.listdir(cfg.input):
        if os.path.isfile(os.path.join(cfg.input, f)):
            shutil.copy(os.path.join(cfg.input, f), os.path.join(cfg.output, f))
    cpus = glob.glob(os.path.join(glob.escape(cfg.input), '*.cpu.sao'))
    if not cpus: sys.exit('No .cpu.sao in the folder.')
    for c in cpus:
        name = os.path.basename(c); g = name.replace('.cpu.sao', '.gpu.sao')
        a, b, stats = optimize(c, os.path.join(cfg.input, g), os.path.join(cfg.output, name),
                               os.path.join(cfg.output, g), cfg)
        print(f'{name}: GPU {a/1e6:.1f} MB -> {b/1e6:.1f} MB')
        for k, v in stats.items(): print(f'  {k}: {v}')

if __name__ == '__main__':
    main()
