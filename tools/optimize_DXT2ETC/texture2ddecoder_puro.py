"""DXT1/DXT5 em Python puro. Mesma interface do texture2ddecoder: devolve BGRA."""
import struct

def _cores(c0, c1, sempre4):
    def rgb(c):
        r, g, b = c >> 11, (c >> 5) & 63, c & 31
        return (r << 3 | r >> 2, g << 2 | g >> 4, b << 3 | b >> 2)
    a, b = rgb(c0), rgb(c1)
    if c0 > c1 or sempre4:
        p = [a, b, tuple((2 * x + y) // 3 for x, y in zip(a, b)),
             tuple((x + 2 * y) // 3 for x, y in zip(a, b))]
        return [bytes((q[2], q[1], q[0], 255)) for q in p]
    m = tuple((x + y) // 2 for x, y in zip(a, b))
    return [bytes((q[2], q[1], q[0], 255)) for q in (a, b, m)] + [bytes(4)]

def _decodificar(dados, w, h, dxt5):
    bw, bh, passo = (w + 3) // 4, (h + 3) // 4, 16 if dxt5 else 8
    linha = bw * 16
    out = bytearray(linha * bh * 4)
    cache = {}
    pos = 0
    for by in range(bh):
        for bx in range(bw):
            bloco = bytes(dados[pos:pos + passo]); pos += passo
            linhas = cache.get(bloco)
            if linhas is None:
                c0, c1, bits = struct.unpack_from('<HHI', bloco, passo - 8)
                p = _cores(c0, c1, dxt5)
                px = [p[(bits >> (2 * i)) & 3] for i in range(16)]
                if dxt5:
                    a0, a1 = bloco[0], bloco[1]
                    if a0 > a1:
                        al = [a0, a1] + [((7 - i) * a0 + i * a1) // 7 for i in range(1, 7)]
                    else:
                        al = [a0, a1] + [((5 - i) * a0 + i * a1) // 5 for i in range(1, 5)] + [0, 255]
                    ab = int.from_bytes(bloco[2:8], 'little')
                    px = [c[:3] + bytes((al[(ab >> (3 * i)) & 7],)) for i, c in enumerate(px)]
                linhas = [b''.join(px[i:i + 4]) for i in (0, 4, 8, 12)]
                cache[bloco] = linhas
            o = by * 4 * linha + bx * 16
            for l in linhas:
                out[o:o + 16] = l
                o += linha
    return bytes(out)

def decode_bc1(dados, w, h):
    return _decodificar(dados, w, h, False)

def decode_bc3(dados, w, h):
    return _decodificar(dados, w, h, True)
