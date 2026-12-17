"""Convert a Ys game's dialogue portraits to WebP for the site's portrait
column (`script.pc_icon_html`).

    python ys-portraits.py celceta    # -> itp/4/f_<face>.webp

Only Celceta so far. Its dialogue boxes open with a face code, `#<face>F`
(`#00100F` is Duren's usual face, `#00109F` one of his expressions), and the
portrait is `visual/f_<face>.itp` in the Steam install (`YSC_DIR`): a
12-byte header (u32 0x40108810, u32 width, u32 height) and then raw 32-bit
BGRA pixels, top row first. The faces are 512x512, except Asad's (512x1024,
the face at the bottom). Each is cropped to its bottom 512x512 square, the
frame the game shows, and scaled down to SIZE, keeping transparency. All
faces share that frame, so they all have the same scale, as in the game.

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

GAMES = {
    'celceta': {
        'id': 4,
        'dir': Path(os.environ.get(
            'YSC_DIR', r'C:\Program Files (x86)\Steam\steamapps\common\Ys Memories of Celceta')),
    },
}

ITP_RAW_MAGIC = 0x40108810
FRAME = 512             # the square the game shows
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


def bottom_square(w, h, rgba, edge):
    """The bottom `edge` x `edge` square, centred across."""
    x0 = (w - edge) // 2
    rows = (rgba[(y * w + x0) * 4:(y * w + x0 + edge) * 4] for y in range(h - edge, h))
    return edge, edge, b''.join(rows)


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
    game = GAMES[sys.argv[1]]
    out_dir = Path('itp') / str(game['id'])
    out_dir.mkdir(parents=True, exist_ok=True)
    sources = sorted((game['dir'] / 'visual').glob('f_*.itp'))
    total = 0
    with tempfile.TemporaryDirectory() as tmp:
        for src in sources:
            w, h, rgba = bottom_square(*decode_raw_itp(src.read_bytes()), FRAME)
            tmp_png = Path(tmp) / f'{src.stem}.png'
            tmp_png.write_bytes(png(w, h, rgba))
            out = out_dir / f'{src.stem}.webp'
            to_webp(tmp_png, out)
            total += out.stat().st_size
    print(f'{len(sources)} portraits -> {out_dir} ({total / 1e6:.1f} MB)', file=sys.stderr)


if __name__ == '__main__':
    main()
