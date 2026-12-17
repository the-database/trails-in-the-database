"""Convert a Ys game's dialogue portraits to WebP for the site's portrait
column (`script.pc_icon_html`).

    python ys-portraits.py celceta    # -> itp/4/f_<face>.webp
    python ys-portraits.py ys7        # -> itp/7/f_<face>.webp

In both games a dialogue box with a portrait opens with a face code,
`#<face>F`: three digits for the character, two for the expression
(`#00100F` is Celceta's Duren, `#00109F` one of his expressions), and the
portrait is `visual/f_<face>.itp` in the Steam install. Each is cropped to a
square and scaled down to SIZE, keeping transparency. Every face of a game
gets the same crop, so they keep the same scale, as in the game.

Celceta (`YSC_DIR`): a 12-byte header (u32 0x40108810, u32 width, u32
height), then raw 32-bit BGRA pixels, top row first. The faces are 512x512
(Asad's 512x1024, the face at the bottom), drawn to fill the frame: the
crop is the bottom 512x512 square.

Ys SEVEN (`YS7_DIR`): ITP version 1004, as Kyuuhachi's Cradle reads it: a
header of u32 version, width, height and palette size, then the palette
(RGBA) and the 8-bit pixels, each compressed (`freadp`, below). The pixels
are stored in 16x8 tiles, left to right, then top to bottom. The faces are
384x384 (one is 128x128) with more space around them than Celceta's, so the
crop is a square of 7/8 the edge touching the bottom, which makes them fill
the frame as Celceta's do. 22 files are one silhouette, which no script
uses.

`freadp`: u32 compressed size (counted after this field), u32 output size,
u32 chunk count, then chunks, each a u16 length (counting itself), Falcom's
BZip mode 2 data (see `bzip_chunk`) and a byte, nonzero if more chunks
follow. Falcom's tools end with a one-byte chunk past the output size, which
is dropped.

Writes a PNG (zlib, no other libraries) and has ImageMagick (`magick`, or
`MAGICK`) convert it. Output goes under the current directory, named after
the face code, so the extractor can name a row's image from the code alone.
"""

import os
import struct
import subprocess
import sys
import tempfile
import zlib
from pathlib import Path

STEAM = Path(r'C:\Program Files (x86)\Steam\steamapps\common')
GAMES = {
    'celceta': {
        'id': 4,
        'dir': Path(os.environ.get('YSC_DIR', STEAM / 'Ys Memories of Celceta')),
    },
    'ys7': {
        'id': 7,
        'dir': Path(os.environ.get('YS7_DIR', STEAM / 'Ys SEVEN')),
    },
}

ITP_RAW_MAGIC = 0x40108810
ITP_1004 = 1004
CELCETA_FRAME = 512     # the square the game shows
# Ys SEVEN's crop, in 384ths of the image's edge: left, top, edge.
YS7_CROP = (34, 48, 336)
SIZE = 320              # output edge, px
QUALITY = 85
MAGICK = os.environ.get('MAGICK', 'magick')


def decode_raw_itp(data):
    """(width, height, RGBA bytes) of a raw 32-bit BGRA .itp."""
    magic, w, h = struct.unpack_from('<III', data, 0)
    if magic != ITP_RAW_MAGIC or len(data) < 12 + w * h * 4:
        raise ValueError('not a raw 32-bit .itp')
    px = bytearray(data[12:12 + w * h * 4])
    px[0::4], px[2::4] = px[2::4], px[0::4]
    return w, h, bytes(px)


def bzip_chunk(d, p, end, out):
    """Decompress one chunk of Falcom's BZip mode 2, d[p:end], onto out.
    Flags are bits of u16 words, lowest first (the first word's low byte is
    the mode, 0). A 0 flag is a literal byte; 1 0 a back-reference with an
    8-bit offset; 1 1 a 13-bit offset: 0 ends the chunk, 1 is a run of one
    byte, others a back-reference. Back-references stay inside the chunk."""
    if d[p] != 0:
        raise ValueError('not BZip mode 2')
    start = len(out)
    word, mask = d[p] | d[p + 1] << 8, 0x100
    p += 2

    def bit():
        nonlocal word, mask, p
        if mask == 0x10000:
            word, mask = d[p] | d[p + 1] << 8, 1
            p += 2
        v = word & mask
        mask <<= 1
        return 1 if v else 0

    def bits(n):
        nonlocal p
        x = 0
        for _ in range(n % 8):
            x = x << 1 | bit()
        for _ in range(n // 8):
            x = x << 8 | d[p]
            p += 1
        return x

    def count():
        for n in (2, 3, 4, 5):
            if bit():
                return n
        return 6 + bits(3) if bit() else 14 + bits(8)

    def repeat(n, offset):
        if not 1 <= offset <= len(out) - start:
            raise ValueError(f'bad back-reference {offset}')
        for _ in range(n):
            out.append(out[-offset])

    while True:
        if not bit():
            out.append(d[p])
            p += 1
        elif not bit():
            offset = bits(8)
            repeat(count(), offset)
        else:
            offset = bits(13)
            if offset == 0:
                break
            if offset == 1:
                n = bits(12) if bit() else bits(4)
                out.extend(bytes([d[p]]) * (14 + n))
                p += 1
            else:
                repeat(count(), offset)
    if p != end:
        raise ValueError('BZip chunk length mismatch')


def freadp(d, p):
    """(data, position after it) of a compressed block at d[p:]."""
    in_size, out_size, n = struct.unpack_from('<III', d, p)
    end = p + 4 + in_size
    p += 12
    out = bytearray()
    for _ in range(n):
        length, = struct.unpack_from('<H', d, p)
        before = len(out)
        bzip_chunk(d, p + 2, p + length, out)
        p += length + 1
        if len(out) > out_size and len(out) - before == 1:
            out.pop()
    if p != end or len(out) != out_size:
        raise ValueError('compressed block size mismatch')
    return bytes(out), p


def decode_itp_1004(data):
    """(width, height, RGBA bytes) of an ITP 1004 (8-bit, tiled, compressed)."""
    version, w, h, colors = struct.unpack_from('<IIII', data, 0)
    if version != ITP_1004:
        raise ValueError('not an ITP 1004')
    palette, p = freadp(data, 16)
    tiled, p = freadp(data, p)
    if len(palette) != colors * 4 or len(tiled) != w * h:
        raise ValueError('ITP 1004 size mismatch')
    pixels = bytearray(w * h)
    i = 0
    for ty in range(0, h, 8):
        for tx in range(0, w, 16):
            for y in range(ty, ty + 8):
                pixels[y * w + tx:y * w + tx + 16] = tiled[i:i + 16]
                i += 16
    rgba = [palette[c * 4:c * 4 + 4] for c in range(colors)]
    return w, h, b''.join(rgba[v] for v in pixels)


def crop(w, rgba, x0, y0, edge):
    """The `edge` x `edge` square at (x0, y0)."""
    rows = (rgba[(y * w + x0) * 4:(y * w + x0 + edge) * 4] for y in range(y0, y0 + edge))
    return edge, edge, b''.join(rows)


def celceta_face(data):
    w, h, rgba = decode_raw_itp(data)
    return crop(w, rgba, (w - CELCETA_FRAME) // 2, h - CELCETA_FRAME, CELCETA_FRAME)


def ys7_face(data):
    w, h, rgba = decode_itp_1004(data)
    x0, y0, edge = (round(v * w / 384) for v in YS7_CROP)
    return crop(w, rgba, x0, y0, edge)


DECODERS = {'celceta': celceta_face, 'ys7': ys7_face}


def png(w, h, rgba):
    def chunk(kind, body):
        return struct.pack('>I', len(body)) + kind + body + struct.pack('>I', zlib.crc32(kind + body))
    raw = b''.join(b'\0' + rgba[y * w * 4:(y + 1) * w * 4] for y in range(h))
    return (b'\x89PNG\r\n\x1a\n'
            + chunk(b'IHDR', struct.pack('>IIBBBBB', w, h, 8, 6, 0, 0, 0))
            + chunk(b'IDAT', zlib.compress(raw, 6))
            + chunk(b'IEND', b''))


def to_webp(png_path, out_path):
    subprocess.run([MAGICK, str(png_path), '-resize', f'{SIZE}x{SIZE}', '-quality', str(QUALITY),
                    '-define', 'webp:alpha-quality=100', '-define', 'webp:method=6', str(out_path)],
                   check=True)


def main():
    if len(sys.argv) != 2 or sys.argv[1] not in GAMES:
        sys.exit(f'usage: python ys-portraits.py <{"|".join(GAMES)}>')
    game, decode = GAMES[sys.argv[1]], DECODERS[sys.argv[1]]
    out_dir = Path('itp') / str(game['id'])
    out_dir.mkdir(parents=True, exist_ok=True)
    sources = sorted((game['dir'] / 'visual').glob('f_*.itp'))
    total = 0
    with tempfile.TemporaryDirectory() as tmp:
        for src in sources:
            w, h, rgba = decode(src.read_bytes())
            tmp_png = Path(tmp) / f'{src.stem}.png'
            tmp_png.write_bytes(png(w, h, rgba))
            out = out_dir / f'{src.stem}.webp'
            to_webp(tmp_png, out)
            total += out.stat().st_size
    print(f'{len(sources)} portraits -> {out_dir} ({total / 1e6:.1f} MB)', file=sys.stderr)


if __name__ == '__main__':
    main()
