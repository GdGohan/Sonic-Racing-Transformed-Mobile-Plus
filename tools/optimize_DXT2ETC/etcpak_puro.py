"""Compressor ETC1 em Python puro. Mesma interface do etcpak (entrada RGBA)."""
TABELAS = ((2, 8), (5, 17), (9, 29), (13, 42), (18, 60), (24, 80), (33, 106), (47, 183))
# posições (x + 4*y) de cada metade: flip 0 = esquerda/direita, flip 1 = cima/baixo
METADES = (((0, 1, 4, 5, 8, 9, 12, 13), (2, 3, 6, 7, 10, 11, 14, 15)),
           ((0, 1, 2, 3, 4, 5, 6, 7), (8, 9, 10, 11, 12, 13, 14, 15)))

def _ajustar(px, base):
    """Melhor tabela e índices para uma metade com a cor base dada."""
    br, bg, bb = base
    unicos = {}
    for c in px:
        if c in unicos: unicos[c][1] += 1
        else:
            r, g, b = c[0] - br, c[1] - bg, c[2] - bb
            d = (r + g + b) / 3.0
            unicos[c] = [d, 1, r * r + g * g + b * b - 3 * d * d]
    melhor = None
    for t, (p, g) in enumerate(TABELAS):
        meio = (p + g) / 2.0
        erro = 0.0
        for d, n, fixo in unicos.values():
            a = d if d >= 0 else -d
            m = a - (g if a > meio else p)
            erro += n * (fixo + 3 * m * m)
        if melhor is None or erro < melhor[0]:
            melhor = (erro, t)
    erro, t = melhor
    p, g = TABELAS[t]
    meio = (p + g) / 2.0
    idx = {c: (0 if v[0] >= 0 else 2) + (1 if abs(v[0]) > meio else 0) for c, v in unicos.items()}
    return erro, t, [idx[c] for c in px]

def _bloco(px):
    melhor = None
    for flip in (0, 1):
        partes = [[px[i] for i in m] for m in METADES[flip]]
        medias = [[sum(c[k] for c in s) / 8.0 for k in range(3)] for s in partes]
        q5 = [[int(v * 31 / 255 + 0.5) for v in m] for m in medias]
        delta = [b - a for a, b in zip(*q5)]
        if all(-4 <= d <= 3 for d in delta):
            diff = 1
            cores = [q5[0][k] << 3 | (delta[k] & 7) for k in range(3)]
            bases = [[v << 3 | v >> 2 for v in q] for q in q5]
        else:
            diff = 0
            q4 = [[int(v / 17 + 0.5) for v in m] for m in medias]
            cores = [q4[0][k] << 4 | q4[1][k] for k in range(3)]
            bases = [[v * 17 for v in q] for q in q4]
        a, b = _ajustar(partes[0], bases[0]), _ajustar(partes[1], bases[1])
        erro = a[0] + b[0]
        if melhor is None or erro < melhor[0]:
            melhor = (erro, flip, diff, cores, a, b)
    _, flip, diff, cores, a, b = melhor
    alto = baixo = 0
    for metade, res in zip(METADES[flip], (a, b)):
        for pos, v in zip(metade, res[2]):
            bit = (pos & 3) * 4 + (pos >> 2)      # ETC1 numera por coluna
            alto |= (v >> 1) << bit
            baixo |= (v & 1) << bit
    return bytes(cores + [a[1] << 5 | b[1] << 2 | diff << 1 | flip]) + (alto << 16 | baixo).to_bytes(4, 'big')

_cache = {}

def compress_etc1_rgb(rgba, w, h):
    """w e h precisam ser múltiplos de 4."""
    out = []
    linha = w * 4
    for y in range(0, h, 4):
        for x in range(0, linha, 16):
            o = y * linha + x
            chave = b''.join([rgba[o + i * linha:o + i * linha + 16] for i in range(4)])
            r = _cache.get(chave)
            if r is None:
                r = _bloco([chave[i:i + 3] for i in range(0, 64, 4)])
                if len(_cache) > 60000: _cache.clear()   # limita a memória no celular
                _cache[chave] = r
            out.append(r)
    return b''.join(out)
