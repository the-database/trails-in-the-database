"""Build the site's Roo fonts from the games' own Roo glyphs.

Ys Origin draws Roo speech in runes. The glyphs are `image/extfont<px>.bmp`
in the game's NNI archive (read as `ys-portraits.py` reads it; `YSO_DIR`,
default the Steam "Ys Origin" folder): a column of square cells, white
strokes with a soft dark outline on a green (0,127,0) key, 40 px in
extfont40.bmp. Cells 0-7 are emoticons, 8-11 "EX" placeholders, 12-37 the
runes for a-z and 38-51 more runes, which Origin's text doesn't use.

Japanese text picks a cell with `<ext:N>`; English text is in `<roo>`
messages, where the program (yso_win.exe, the text layout around 0x5eff3a)
draws a letter of either case as its rune (A/a -> 12 ... Z/z -> 37) and
these symbols as emoticons: * -> 1, @ -> 2, $ -> 3, ^ -> 4, { -> 5,
} -> 6, # -> 7. Anything else (spaces, ! ? .) is in the normal font.

Ys II Chronicles has the same runes, 14 px at most (`init/font_16.ski`, as
Shift-JIS 84C0-84ED), so its font is made from Origin's sharper cells. In
its `#R#` text (ys2plus.exe, the layout at 0x471b90 and the table at
0x4fb0a0) a-z are the runes (cells 12-37), 1-5 blanks (the extractor makes 1
a space and 2 an apostrophe), and the capitals A D E F I J K N O P S T U V
are Origin's cells 38-51 in that order (letter pairs: "maSer" is master,
"Te" the); Y is y's rune.

Ys: Memories of Celceta has its own drawing of the same runes,
`system/runefont.itp` in the Steam install (`YSC_DIR`): u32 0x50111001,
width 512, height 256, 256 colours, then two compressed blocks as in an ITP
1004 (`ys-portraits.py`'s freadp), the palette (white, alpha 0-255) and the
pixels, 32x32 tiles one after another, tile n being character n. It has
! ' , - . 0-9 ?, the runes for a-z and Ys II's fourteen capitals. The
script's `#2r` switches to it and `#0r` back; the program (Ysc_dx11.exe,
whose code is SteamStub-encrypted: the loop at 0x475ae0 once decrypted)
masks each byte to 7 bits, turns A-Z into a-z in that mode and draws tile
c, so a letter of either case is its rune and the capitals are unused.

Each font maps its game's characters, so the site can set Roo text in it. Each
cell's brightness (Origin, whose outline is left out) or alpha (Celceta) is
the glyph, scaled up 8x with ImageMagick (`magick` on PATH) to smooth the
edges, thresholded, traced and simplified. The results are WOFF 1.0 files
(zlib), written as `yso-roo.woff` (Origin), `ys2-roo.woff` (Ys II) and
`ysc-roo.woff` (Celceta) in the current directory; copy them to the
frontend's `src/sites/ys/fonts/`.

    python ys-roo-font.py   # -> yso-roo.woff, ys2-roo.woff, ysc-roo.woff
"""

import importlib.util
import struct
import subprocess
import sys
import tempfile
import zlib
from pathlib import Path

UP = 8                      # upscale before tracing
UPM = 1000                  # font units per em; a cell is one em
TOLERANCE = 1.0             # simplification, in upscaled pixels
SIDE = 2 * UP               # side bearing, in upscaled pixels (2 px)

ALPHABET = 'abcdefghijklmnopqrstuvwxyz'
LETTER_FIRST = 12
LETTERS = {ch: LETTER_FIRST + i for i, ch in enumerate(ALPHABET)}
SYMBOLS = {'*': 1, '@': 2, '$': 3, '^': 4, '{': 5, '}': 6, '#': 7}
YS2_CAPITALS = dict(zip('ADEFIJKNOPSTUV', range(38, 52)), Y=LETTERS['y'])
RUNEFONT_ITP = 0x50111001
YSC_TILE = 32
YSC_PUNCTUATION = "!',-.0123456789?"
# Glyph sources: cell size in px, and the cells of the a-z runes.
SOURCES = {
    'origin': (40, [LETTERS[ch] for ch in ALPHABET]),
    'celceta': (YSC_TILE, [ord(ch) for ch in ALPHABET]),
}
# File -> (family, source, {character: cell}).
FONTS = {
    'yso-roo.woff': ('Ys Origin Roo', 'origin',
                     {**LETTERS, **{ch.upper(): c for ch, c in LETTERS.items()}, **SYMBOLS}),
    'ys2-roo.woff': ('Ys II Roo', 'origin', {**LETTERS, **YS2_CAPITALS}),
    'ysc-roo.woff': ('Ys Celceta Roo', 'celceta',
                     {**{ch: ord(ch) for ch in ALPHABET + YSC_PUNCTUATION},
                      **{ch.upper(): ord(ch) for ch in ALPHABET}}),
}


def load_portraits_module():
    spec = importlib.util.spec_from_file_location(
        'ys_portraits', Path(__file__).with_name('ys-portraits.py'))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


SMOOTH = ['-filter', 'Triangle', '-resize', f'{UP * 100}%', '-threshold', '50%',
          '-compress', 'none']


def read_cells(source, wanted):
    """{cell: (w, h, [0/1 rows])} of the upscaled, thresholded cells."""
    yp = load_portraits_module()
    out = {}
    with tempfile.TemporaryDirectory() as tmp:
        if source == 'origin':
            files = yp.nni_files(yp.GAMES['origin']['dir'] / 'release' / 'data.ni', 'image/extfont')
            src = Path(tmp) / 'extfont40.bmp'
            src.write_bytes(files['image/extfont40.bmp'])
            cell_px = SOURCES[source][0]
            for cell in wanted:
                dst = Path(tmp) / f'{cell}.pgm'
                subprocess.run(
                    ['magick', str(src), '-crop', f'{cell_px}x{cell_px}+0+{cell * cell_px}',
                     '+repage', '-fill', 'black', '-opaque', '#007F00', '-colorspace', 'gray',
                     *SMOOTH, f'pgm:{dst}'],
                    check=True)
                out[cell] = parse_pgm(dst.read_text())
        else:
            tiles = celceta_tiles(yp)
            for cell in wanted:
                src, dst = Path(tmp) / f'{cell}.gray', Path(tmp) / f'{cell}.pgm'
                src.write_bytes(tiles[cell])
                subprocess.run(
                    ['magick', '-size', f'{YSC_TILE}x{YSC_TILE}', '-depth', '8', f'gray:{src}',
                     *SMOOTH, f'pgm:{dst}'],
                    check=True)
                out[cell] = parse_pgm(dst.read_text())
    return out


def celceta_tiles(yp):
    """Celceta's runefont.itp: [alpha of tile n, YSC_TILE^2 bytes] by character."""
    data = (yp.GAMES['celceta']['dir'] / 'system' / 'runefont.itp').read_bytes()
    magic, w, h, colors = struct.unpack_from('<IIII', data, 0)
    if magic != RUNEFONT_ITP:
        raise ValueError('runefont.itp: unknown format')
    palette, p = yp.freadp(data, 16)
    pixels, _p = yp.freadp(data, p)
    if len(palette) != colors * 4 or len(pixels) != w * h:
        raise ValueError('runefont.itp: size mismatch')
    alpha = bytes(palette[v * 4 + 3] for v in pixels)
    size = YSC_TILE * YSC_TILE
    return [alpha[i:i + size] for i in range(0, len(alpha), size)]


def parse_pgm(text):
    words = [w for line in text.splitlines() if not line.startswith('#') for w in line.split()]
    if words[0] != 'P2':
        raise ValueError('not a plain PGM')
    w, h, maxval = int(words[1]), int(words[2]), int(words[3])
    px = [int(v) * 2 > maxval for v in words[4:4 + w * h]]
    return w, h, [px[y * w:(y + 1) * w] for y in range(h)]


# --- Tracing ------------------------------------------------------------------

def trace(w, h, rows):
    """Closed contours (lists of (x, y), y up) around the filled pixels,
    clockwise around ink and anticlockwise around holes (TrueType's way)."""
    def filled(x, y):            # y up
        return 0 <= x < w and 0 <= y < h and rows[h - 1 - y][x]
    edges = {}
    for y in range(h):
        for x in range(w):
            if not filled(x, y):
                continue
            if not filled(x - 1, y):
                edges.setdefault((x, y), []).append((x, y + 1))
            if not filled(x, y + 1):
                edges.setdefault((x, y + 1), []).append((x + 1, y + 1))
            if not filled(x + 1, y):
                edges.setdefault((x + 1, y + 1), []).append((x + 1, y))
            if not filled(x, y - 1):
                edges.setdefault((x + 1, y), []).append((x, y))
    contours = []
    while edges:
        start = next(iter(edges))
        loop, point, heading = [start], start, None
        while True:
            options = edges[point]
            if len(options) == 1 or heading is None:
                nxt = options[0]
            else:
                # Where two pixels touch at a corner, turn right (into the ink).
                right = (heading[1], -heading[0])
                nxt = next((o for o in options
                            if (o[0] - point[0], o[1] - point[1]) == right), options[0])
            options.remove(nxt)
            if not options:
                del edges[point]
            heading = (nxt[0] - point[0], nxt[1] - point[1])
            point = nxt
            if point == start:
                break
            loop.append(point)
        contours.append(loop)
    return contours


def simplify(loop):
    """Douglas-Peucker on a closed loop, split at its two farthest points."""
    if len(loop) < 8:
        return loop
    a = 0
    b = max(range(len(loop)), key=lambda i: (loop[i][0] - loop[a][0]) ** 2 + (loop[i][1] - loop[a][1]) ** 2)
    first = dp(loop[a:b + 1])
    second = dp(loop[b:] + loop[:1])
    return first[:-1] + second[:-1]


def dp(points):
    keep = [False] * len(points)
    keep[0] = keep[-1] = True
    stack = [(0, len(points) - 1)]
    while stack:
        i, j = stack.pop()
        (x1, y1), (x2, y2) = points[i], points[j]
        dx, dy = x2 - x1, y2 - y1
        norm = (dx * dx + dy * dy) ** 0.5 or 1
        best, far = -1, None
        for k in range(i + 1, j):
            d = abs(dy * (points[k][0] - x1) - dx * (points[k][1] - y1)) / norm
            if d > best:
                best, far = d, k
        if far is not None and best > TOLERANCE:
            keep[far] = True
            stack += [(i, far), (far, j)]
    return [p for p, k in zip(points, keep) if k]


# --- Font ---------------------------------------------------------------------

def build_glyphs(cells, source):
    """[(advance, lsb, contours in font units)] by glyph id; 0 is .notdef."""
    cell_px, letter_cells = SOURCES[source]
    unit = UPM / cell_px / UP       # font units per upscaled pixel
    letters = [cells[c] for c in letter_cells]
    # The runes' lowest ink is the baseline.
    base = min(min(h - 1 - y for y, row in enumerate(rows) if any(row)) for _w, h, rows in letters)
    glyphs = [(UPM // 2, 0, [])]
    for cell in sorted(cells):
        w, h, rows = cells[cell]
        contours = [simplify(c) for c in trace(w, h, rows)]
        contours = [c for c in contours if len(c) >= 3]
        xs = [x for c in contours for x, _ in c]
        shift = SIDE - min(xs)
        units = [[(round((x + shift) * unit), round((y - base) * unit)) for x, y in c] for c in contours]
        advance = round((max(xs) - min(xs) + 2 * SIDE) * unit)
        glyphs.append((advance, round(SIDE * unit), units))
    return glyphs, {cell: i + 1 for i, cell in enumerate(sorted(cells))}


def glyf_entry(contours):
    if not contours:
        return b''
    xs = [x for c in contours for x, _ in c]
    ys = [y for c in contours for _, y in c]
    out = struct.pack('>hhhhh', len(contours), min(xs), min(ys), max(xs), max(ys))
    ends, n = [], 0
    for c in contours:
        n += len(c)
        ends.append(n - 1)
    out += struct.pack(f'>{len(ends)}H', *ends) + struct.pack('>H', 0)
    points = [p for c in contours for p in c]
    out += bytes([1]) * len(points)                     # all on-curve, 16-bit deltas
    px = py = 0
    dxs, dys = [], []
    for x, y in points:
        dxs.append(x - px)
        dys.append(y - py)
        px, py = x, y
    out += struct.pack(f'>{len(dxs)}h', *dxs) + struct.pack(f'>{len(dys)}h', *dys)
    return out + b'\0' * (-len(out) % 4)


def cmap_table(char_to_glyph):
    codes = sorted(char_to_glyph)
    segs = [(c, c, char_to_glyph[c] - c) for c in codes] + [(0xFFFF, 0xFFFF, 1)]
    n = len(segs)
    search = 2 ** (n.bit_length() - 1)
    sub = struct.pack('>HHHHHHH', 4, 0, 0, 2 * n, 2 * search, search.bit_length() - 1, 2 * n - 2 * search)
    sub += b''.join(struct.pack('>H', e) for _s, e, _d in segs) + b'\0\0'
    sub += b''.join(struct.pack('>H', s) for s, _e, _d in segs)
    sub += b''.join(struct.pack('>h', ((d + 0x8000) & 0xFFFF) - 0x8000) for _s, _e, d in segs)
    sub += b'\0\0' * n
    sub = sub[:2] + struct.pack('>H', len(sub)) + sub[4:]
    return struct.pack('>HHHHI', 0, 1, 3, 1, 12) + sub


def name_table(family):
    names = {1: family, 2: 'Regular', 3: family.replace(' ', '') + '-Regular', 4: family,
             5: 'Version 1.0', 6: family.replace(' ', '') + '-Regular'}
    records, data = b'', b''
    for nid, text in names.items():
        raw = text.encode('utf-16-be')
        records += struct.pack('>HHHHHH', 3, 1, 0x409, nid, len(raw), len(data))
        data += raw
    return struct.pack('>HHH', 0, len(names), 6 + 12 * len(names)) + records + data


def font_tables(glyphs, char_to_glyph, family):
    glyf, loca = b'', [0]
    for _adv, _lsb, contours in glyphs:
        glyf += glyf_entry(contours)
        loca.append(len(glyf))
    allx = [x for _a, _l, cs in glyphs for c in cs for x, _ in c]
    ally = [y for _a, _l, cs in glyphs for c in cs for _, y in c]
    max_points = max((sum(len(c) for c in cs) for _a, _l, cs in glyphs), default=0)
    max_contours = max((len(cs) for _a, _l, cs in glyphs), default=0)
    ascent, descent = 900, -250
    head = struct.pack('>HHiIIHHqqhhhhHHhhh', 1, 0, 0x10000, 0, 0x5F0F3CF5, 0x000B, UPM, 0, 0,
                       min(allx), min(ally), max(allx), max(ally), 0, 8, 2, 1, 0)
    hhea = struct.pack('>HHhhhHhhhhhhhhhhhH', 1, 0, ascent, descent, 0,
                       max(a for a, _l, _c in glyphs), 0, 0, max(allx), 1, 0, 0, 0, 0, 0, 0, 0,
                       len(glyphs))
    hmtx = b''.join(struct.pack('>Hh', a, l) for a, l, _c in glyphs)
    maxp = struct.pack('>IHHHHHHHHHHHHHH', 0x10000, len(glyphs), max_points, max_contours,
                       0, 0, 2, 0, 0, 0, 0, 0, 0, 0, 0)
    codes = sorted(char_to_glyph)
    os2 = struct.pack('>HhHHHhhhhhhhhhhh10s4I4sHHHhhhHHII', 3, 500, 400, 5, 0,
                      650, 700, 0, 140, 650, 700, 0, 480, 50, 250, 0,
                      bytes(10), 1, 0, 0, 0, b'NONE', 0x40, codes[0], codes[-1],
                      ascent, descent, 0, ascent, -descent, 1, 0)
    os2 += struct.pack('>hhHHH', 500, 700, 0, 0x20, 0)
    post = struct.pack('>IIhhIIIII', 0x30000, 0, -100, 50, 0, 0, 0, 0, 0)
    return {'OS/2': os2, 'cmap': cmap_table(char_to_glyph), 'glyf': glyf, 'head': head,
            'hhea': hhea, 'hmtx': hmtx, 'loca': struct.pack(f'>{len(loca)}I', *loca),
            'maxp': maxp, 'name': name_table(family), 'post': post}


def checksum(data):
    data += b'\0' * (-len(data) % 4)
    return sum(struct.unpack(f'>{len(data) // 4}I', data)) & 0xFFFFFFFF


def sfnt(tables):
    tags = sorted(tables)
    n = len(tags)
    search = 2 ** (n.bit_length() - 1)
    header = struct.pack('>IHHHH', 0x10000, n, 16 * search, search.bit_length() - 1, 16 * n - 16 * search)
    offset = 12 + 16 * n
    directory, body = b'', b''
    for tag in tags:
        data = tables[tag]
        directory += struct.pack('>4sIII', tag.encode(), checksum(data), offset + len(body), len(data))
        body += data + b'\0' * (-len(data) % 4)
    font = bytearray(header + directory + body)
    head_at = offset + sum(len(tables[t]) + (-len(tables[t]) % 4) for t in tags[:tags.index('head')])
    struct.pack_into('>I', font, head_at + 8, (0xB1B0AFBA - checksum(bytes(font))) & 0xFFFFFFFF)
    return bytes(font)


def woff(font):
    num, = struct.unpack_from('>H', font, 4)
    entries, data = [], b''
    offset = 44 + 20 * num
    for i in range(num):
        tag, check, at, length = struct.unpack_from('>4sIII', font, 12 + 16 * i)
        raw = font[at:at + length]
        packed = zlib.compress(raw, 9)
        if len(packed) >= len(raw):
            packed = raw
        entries.append(struct.pack('>4sIIII', tag, offset + len(data), len(packed), length, check))
        data += packed + b'\0' * (-len(packed) % 4)
    total = 44 + 20 * num + len(data)
    header = struct.pack('>4sIIHHIHHIIIII', b'wOFF', 0x10000, total, num, 0, len(font), 1, 0,
                         0, 0, 0, 0, 0)
    return header + b''.join(entries) + data


def main():
    all_cells = {source: read_cells(source, sorted({c for _f, s, chars in FONTS.values()
                                                    if s == source for c in chars.values()}))
                 for source in SOURCES}
    for name, (family, source, chars) in FONTS.items():
        # Every font has the a-z runes, whose lowest ink is the baseline.
        glyphs, glyph_of = build_glyphs({c: all_cells[source][c] for c in set(chars.values())},
                                        source)
        char_to_glyph = {ord(ch): glyph_of[cell] for ch, cell in chars.items()}
        font = sfnt(font_tables(glyphs, char_to_glyph, family))
        Path(name).write_bytes(woff(font))
        points = sum(len(c) for _a, _l, cs in glyphs for c in cs)
        print(f'{name}: {len(glyphs) - 1} glyphs, {points} points, '
              f'{len(font)} bytes as TTF, {Path(name).stat().st_size} as WOFF', file=sys.stderr)


if __name__ == '__main__':
    main()
