"""Convert a Ys game's dialogue portraits to WebP for the site's portrait
column (`script.pc_icon_html`).

    python ys-portraits.py ys1        # -> itp/1/{cp,ch}_{ev_<n>,shop_<n>}.webp
    python ys-portraits.py ys2        # -> itp/2/{cp,ch}_{shop,event}_<n>.webp
    python ys-portraits.py celceta    # -> itp/4/f_<face>.webp
    python ys-portraits.py ys7        # -> itp/7/f_<face>.webp
    python ys-portraits.py origin     # -> itp/0/f_<cast>_<face>.webp
    python ys-portraits.py felghana   # -> itp/3/f_<cast>_<face>.webp
    python ys-portraits.py ys6        # -> itp/6/f_<cast>_<face>.webp
    python ys-portraits.py ys8        # -> itp/8/dr_<name>.webp
    python ys-portraits.py ys9        # -> itp/9/{f_<face>,ps_<label>,qs_<label>}.webp
    python ys-portraits.py ysx        # -> itp/10/f_<face>.webp

In Celceta and Ys SEVEN a dialogue box with a portrait opens with a face code,
`#<face>F`: three digits for the character, two for the expression
(`#00100F` is Celceta's Duren, `#00109F` one of his expressions), and the
portrait is `visual/f_<face>.itp` in the Steam install. Each is cropped to a
square, keeping transparency (then saved at SIZE, below). Every face of a game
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

Ys Origin (`YSO_DIR`): read from the install's NNI archive,
`release/data.ni` (the index) and `data.na` (the data). The index is a
16-byte header ("NNI\\0", u32 entry count, u32 name block size, u32 flags),
then 16-byte entries (u32 name hash, size, offset in data.na, name offset)
and the names (cp932), each obscured: its byte i has (k >> 16) & 0xff
subtracted, k being 0x7C53F961 * 0x3D09^(i + 1) mod 2^32 (as Kyuuhachi's
nani.py reads it). A name ending in `.z` is zlib data behind u32 CRC and u32
size. The faces are `ani/f_<cast>.aia`, one per character, named after the
digits of its cast code (CAST_M800 is Yunica, f_800.aia); Window_Msg's face
argument is an animation of that file. An AIA file: "AIA\\0", u32 at 0x08
frame count, 0x0c animation count, 0x24 image data size (the data is the
file's end); animations of 16 bytes from 0x28 (id, first frame, two 1s);
then 32-byte frames (u32 data offset, u32 palette index, four floats, u16 x0
y0 x1 y1 of the image on a 256x256 canvas); then a 256-colour palette (BGRA,
alpha unused) per frame. Animation k shows frame 2k; frame 2k+1 is empty. An
image is its rows, each a run of u16 big-endian codes, the top two bits an
op and the rest a count: 0 that many clear pixels, 1 that many (alpha,
index) pairs, 2 that many opaque indexes. The faces fill the canvas a little
less than Celceta's, so the crop is the 232x232 square centred across and 24
down. Unused animations show one yellow
silhouette, drawn at (15,52)-(242,256); those are skipped.

Felghana (`YSF_DIR`) and Ys VI (`YS6_DIR`) have the same archives and an
older AIA header (u32 at 4 is 0x140, not Origin's 0x150): the data size at
0x1c and the animations from 0x20; the canvas size is the u16s at 0x14. Each
animation is one frame (k), with no empty ones. Felghana's faces are
`ani/f_<cast>.aia` in `release/data_us.ni` on a 256x256 canvas, all within
(56,56)-(200,200): that 144x144 square is the crop. Ys VI's are
`ani/f<cast>.aia` (no underscore) in `release/data.ni` on a 256x128 canvas,
each at (56,0)-(200,128); the crop is the 128x128 square centred across.
These frame the faces as Origin's are.

Ys VIII (`YS8_DIR`) has no dialogue portraits; the faces are cropped from
the character notebook's drawings, `visual/chara/dr_<name>.itp`, 512x1024
(the figure in the left 380 pixels). They are ITP version 5: "ITP\xff",
then chunks (4-byte tag, u32 size): IHDR (u32 header size, width, height,
data size, u16 base format 3, u16 pixel format 10 = BC7, ...), IMIP (no
mipmaps), IALP, IDAT and IEND. IDAT is a u32 8 and a u32 0, then a FALCOM3
stream (see `falcom3`) of the BC7 blocks, 16 bytes each for 4x4 pixels,
stored in tiles of 8x8 blocks, the tiles left to right, top to bottom, and
the blocks in a tile in Morton (Z) order. They are put back in rows behind a
DDS header (DX10, BC7) for ImageMagick. One crop fits the people (YS8_CROP);
Little Paro, the parrot, has his own. dr_adol is the castaway village's
notice board, not a face, and dr_urra2 is Ura unmasked, which would give
away who Ura is; both are left out.

Ys IX (`YS9_DIR`) is ITP version 5 too, in three sets: the dialogue faces
`visual/talkface/f_<face>.itp`, 256x256 and kept whole; the character
notebook's drawings, `visual/topic/person/ps_<label>.itp` (512x1024, the
figure on a grey card at the top left), cropped by YS9_PS_CROP; and the quest
notebook's pictures of the people who give quests, `visual/topic/quest/
qs_<label>.itp` (256x256, a 247x178 picture), cropped by YS9_QS_CROP. Left
out (YS9_SKIP): the quest pictures of a group, of a role rather than a person,
of the masked maid without her mask (it would give away who she is), and the
pictures that serve under more than one name (a disguise).

Ys I Chronicles (`YS1_DIR`, the Steam "Ys I" folder) shows no faces in
dialogue; its people are drawn only in the event pictures and the shops, BMPs
in `release/data_ys1.ni` (see `nni_files`). The player picks one of two sets
of art, and both are made: Complete (2001), `cp_<face>`, from
`bmp/ev_<n>.bmp` (on blue, 0,0,255) and `bmp/shopf_<n>.bmp` (344x320; the
same pictures as `shop_<n>.bmp`, larger); and Chronicles (2009), `ch_<face>`,
from `bmp/evf_<n>n.bmp` (592x320, on green, 0,255,0) and `bmp/shopf_<n>n.bmp`.
The backgrounds of the event pictures are made transparent. They are 8-bit:
a 40-byte BITMAPINFOHEADER, a palette of BGRx entries, and rows of indices,
bottom row first, each padded to 4 bytes. YS1_COMPLETE and YS1_CHRONICLES
pick, for each set, the pictures of the people who speak and the square of
each face; the extractor names who is who.

Ys II Chronicles (`YS2_DIR`, the Steam "Ys II" folder) likewise: the faces
are cropped from the shop scenes in `release/data_ys2.ni`, Complete (2001)
`sf_<n>.256` and Chronicles (2009) `sf_<n>n.256` (344x320; the same pictures
as `s_<n>`, larger). A .256 file is a u32 width, a u32 height and 8-bit
pixels, top row first, with no palette of its own. The palettes are in
`init/colorf.pal` (`init/color.pal` for the smaller set): "PAL ", u32 1, u32
block count, u32 colour count, then blocks, each a u32 count and that many
RGBx colours. Block 0 is the 50 colours every picture shares (indexes 0-49);
the shop scenes' own 206 colours (50-255) are blocks 132-139 for Complete and
163-170 for Chronicles, one per scene in file order (YS2_SHOPS).
YS2_COMPLETE and YS2_CHRONICLES give each face's square. The rest are from
the event pictures, Complete `i_<n>.ski` (320 high) and Chronicles
`if_<n>n.ski` (592x320), run-length frames (ski_frame) in `init/color.pal`'s
colours: the shared blocks around the picture's own 40 colours (208-247),
whose block the game program picks (YS2_EVENTS); YS2_EVENT_SQUARES gives each
face's square.

Ys X (`YSX_TBL`, as for its extractor): the field-banter and talk faces,
`avfc<face>.dds` and `tkfc<face>.dds`, staged from asset_image.p3a by
p3a-extract.py into `asset/dx11/image/` (see README.md); they are BC7 DDS,
which ImageMagick reads. `<face>` is a character's model number, with a
suffix for outfits (0000_1). The tkfc image is a square 256x256 face, the
avfc one the same art closer up, in a band (8,40)-(256,212). Each face is
the tkfc image, whole, or where a character has none, the 172x172 square of
the avfc band centred across. avfc1200_1 is two faces side by side (Grenn
and Cruz) and is left out.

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
import re
import struct
import subprocess
import sys
import tempfile
import zlib
from pathlib import Path

STEAM = Path(r'C:\Program Files (x86)\Steam\steamapps\common')
GAMES = {
    'ys1': {
        'id': 1,
        'dir': Path(os.environ.get('YS1_DIR', STEAM / 'Ys I')),
    },
    'ys2': {
        'id': 2,
        'dir': Path(os.environ.get('YS2_DIR', STEAM / 'Ys II')),
    },
    'celceta': {
        'id': 4,
        'dir': Path(os.environ.get('YSC_DIR', STEAM / 'Ys Memories of Celceta')),
    },
    'ys7': {
        'id': 7,
        'dir': Path(os.environ.get('YS7_DIR', STEAM / 'Ys SEVEN')),
    },
    'origin': {
        'id': 0,
        'dir': Path(os.environ.get('YSO_DIR', STEAM / 'Ys Origin')),
    },
    'felghana': {
        'id': 3,
        'dir': Path(os.environ.get('YSF_DIR', STEAM / 'Ys The Oath in Felghana')),
    },
    'ys6': {
        'id': 6,
        'dir': Path(os.environ.get('YS6_DIR', STEAM / 'Ys VI')),
    },
    'ys8': {
        'id': 8,
        'dir': Path(os.environ.get('YS8_DIR', STEAM / 'Ys VIII Lacrimosa of DANA')),
    },
    'ys9': {
        'id': 9,
        'dir': Path(os.environ.get('YS9_DIR', STEAM / 'Ys IX Monstrum Nox')),
    },
    'ysx': {
        'id': 10,
        'dir': Path(os.environ.get('YSX_TBL', Path.home() / 'Documents' / 'programming' / 'KuroTools'
                                   / 'ysx_extract')) / 'asset' / 'dx11' / 'image',
    },
}

# Ys I: set -> (background colour, face -> (picture in bmp/, square: left,
# top, edge)). shop_130 has two people, the nurse (a) and the doctor (b).
YS1_COMPLETE = {
    'ev_000': ('ev_000', (35, 0, 190)),
    'ev_010': ('ev_010', (45, 0, 190)),
    'ev_030': ('ev_030', (50, 0, 190)),
    'ev_041': ('ev_041', (45, 0, 190)),
    'ev_051': ('ev_051', (55, 0, 190)),
    'ev_060': ('ev_060', (55, 15, 190)),
    'ev_090': ('ev_090', (38, 5, 190)),
    'shop_000': ('shopf_000', (115, 0, 180)),
    'shop_010': ('shopf_010', (82, 0, 180)),
    'shop_040': ('shopf_040', (84, 0, 180)),
    'shop_060': ('shopf_060', (86, 0, 180)),
    'shop_070': ('shopf_070', (58, 0, 180)),
    'shop_080': ('shopf_080', (100, 0, 180)),
    'shop_100': ('shopf_100', (92, 10, 180)),
    'shop_110': ('shopf_110', (49, 0, 180)),
    'shop_130a': ('shopf_130', (0, 10, 160)),
    'shop_130b': ('shopf_130', (171, 40, 170)),
}
YS1_CHRONICLES = {
    'ev_000': ('evf_000n', (70, 0, 170)),
    'ev_010': ('evf_010n', (348, 0, 170)),
    'ev_030': ('evf_030n', (370, 0, 170)),
    'ev_041': ('evf_041n', (382, 0, 170)),
    'ev_051': ('evf_051n', (395, 0, 170)),
    'ev_060': ('evf_060n', (370, 0, 170)),
    'ev_090': ('evf_090n', (105, 0, 170)),
    'shop_000': ('shopf_00n', (50, 0, 180)),
    'shop_010': ('shopf_01n', (125, 0, 180)),
    'shop_040': ('shopf_04n', (134, 0, 180)),
    'shop_060': ('shopf_06n', (70, 0, 180)),
    'shop_070': ('shopf_07n', (70, 0, 180)),
    'shop_080': ('shopf_08n', (82, 0, 180)),
    'shop_100': ('shopf_10n', (90, 0, 180)),
    'shop_110': ('shopf_11n', (75, 0, 180)),
    'shop_130a': ('shopf_13n', (20, 0, 170)),
    'shop_130b': ('shopf_13n', (174, 35, 170)),
}
YS1_SETS = {'cp': ((0, 0, 255), YS1_COMPLETE), 'ch': ((0, 255, 0), YS1_CHRONICLES)}

# Ys II: the shop scenes in the order of their palette blocks; set -> (suffix
# of its pictures, its first block, face -> square: left, top, edge). Each
# face is one person: shop_000 is Lilia (with her mother), shop_001 her mother
# alone, shop_035 the doctor (with the nurse).
YS2_SHOPS = ('000', '001', '010', '020', '030', '035', '040', '050')
YS2_COMPLETE = {
    'shop_000': (5, 0, 165),
    'shop_001': (140, 20, 170),
    'shop_010': (80, 0, 170),
    'shop_020': (65, 0, 175),
    'shop_030': (130, 0, 170),
    'shop_035': (10, 10, 150),
    'shop_040': (85, 0, 175),
    'shop_050': (105, 0, 170),
}
YS2_CHRONICLES = {
    'shop_000': (15, 0, 165),
    'shop_001': (160, 5, 170),
    'shop_010': (95, 0, 170),
    'shop_020': (95, 0, 175),
    'shop_030': (70, 0, 170),
    'shop_035': (200, 25, 144),
    'shop_040': (60, 0, 175),
    'shop_050': (105, 0, 170),
}
YS2_SETS = {'cp': ('', 132, YS2_COMPLETE), 'ch': ('n', 163, YS2_CHRONICLES)}

# Ys II event pictures: face -> (picture, frame, Complete block, Chronicles
# block). The blocks are the game program's: ys2plus.exe picks an event
# frame's palette block from a table of (picture, frame, block) entries, one
# for Complete and one for Chronicles (at 0x507308 and 0x507668 in the Steam
# release), indexed by the number script opcode 0x6A shows. Feena and Reah
# are their frames from the Goddesses' scene, where both are lit blue (Reah's
# hair is silver in the ending, whose colours are toned for its light).
YS2_EVENTS = {
    'event_tarf': ('040', 0, 116, 147),
    'event_gorto': ('050', 0, 118, 149),
    'event_keith': ('070', 0, 123, 154),
    'event_maria': ('060', 0, 120, 151),
    'event_goban': ('080', 0, 125, 156),
    'event_luta': ('090', 0, 127, 158),
    'event_dalles': ('100', 0, 129, 160),
    'event_feena': ('130', 3, 113, 144),
    'event_reah': ('130', 6, 114, 145),
}
# set -> face -> square: left, top, edge.
YS2_EVENT_SQUARES = {
    'cp': {
        'event_tarf': (0, 10, 152),
        'event_gorto': (20, 0, 165),
        'event_keith': (5, 0, 170),
        'event_maria': (25, 5, 170),
        'event_goban': (105, 0, 175),
        'event_luta': (25, 0, 175),
        'event_dalles': (85, 0, 175),
        'event_feena': (15, 0, 170),
        'event_reah': (55, 0, 175),
    },
    'ch': {
        'event_tarf': (400, 20, 160),
        'event_gorto': (370, 0, 160),
        'event_keith': (355, 0, 165),
        'event_maria': (20, 0, 165),
        'event_goban': (60, 0, 165),
        'event_luta': (390, 20, 165),
        'event_dalles': (340, 0, 170),
        'event_feena': (390, 0, 165),
        'event_reah': (60, 0, 165),
    },
}

ITP_RAW_MAGIC = 0x40108810
ITP_1004 = 1004
CELCETA_FRAME = 512     # the square the game shows
# Ys SEVEN's crop, in 384ths of the image's edge: left, top, edge.
YS7_CROP = (34, 48, 336)
# The AIA games: archive, face file name, crop (left, top, edge) of the
# canvas, and the rectangle of a placeholder image to skip.
AIA_GAMES = {
    'origin': ('data.ni', re.compile(r'^ani/f_(\d+)\.aia$'), (12, 24, 232), (15, 52, 242, 256)),
    'felghana': ('data_us.ni', re.compile(r'^ani/f_(\d+)\.aia$'), (56, 56, 144), None),
    'ys6': ('data.ni', re.compile(r'^ani/f(\d+)\.aia$'), (64, 0, 128), None),
}
# Ys VIII: the square of a notebook drawing (left, top, edge), the drawings
# that need another, and those left out.
YS8_CROP = (28, 24, 352)
YS8_CROPS = {'dr_paro': (40, 110, 300)}
YS8_SKIP = {'dr_adol', 'dr_urra2'}
# Ys IX: the squares of a notebook drawing and of a quest picture (left,
# top, edge), the drawings that need another, and the pictures left out.
YS9_PS_CROP = (60, 20, 300)
YS9_PS_CROPS = {'ps_xavier': (60, 100, 300)}
YS9_QS_CROP = (39, 6, 178)
YS9_SKIP = {
    'qs_family', 'qs_gunberk',                  # a group
    'qs_c3200_man',                             # "Coliseum Staff"
    'qs_silhouette_2',                          # the maid unmasked
    'qs_c2560_dizarre', 'qs_c2560_egil', 'qs_c2560_roscoff',   # one man, three names
    'qs_c2530_muchier', 'qs_c2530_tetra',       # one picture, two names
}
ITP5_BC7 = 10
ITP5_TILE = 8           # blocks per tile edge
# Ys X: the square taken from an avfc band (left, top, edge), and the faces
# left out.
YSX_AVFC_CROP = (42, 40, 172)
YSX_SKIP = {'1200_1'}
# Every portrait is saved at SIZE square: sharp at 128 CSS px (the site's
# 8rem cell) up to 4x density. A crop smaller than that goes through a 4x
# upscaling model first (MANGAJANAI_DIR: a mangajanai CLI folder, its model
# UPSCALE_MODEL in models/); then each is scaled to SIZE with Mitchell, in
# sRGB so line art keeps its weight, without the ringing a sharper filter adds.
SIZE = 512
UPSCALE_MODEL = '4x_IllustrationJaNai_V3.5detail_HAT_L_aligned_28k_bf16_1x3xHxW_dyn-HW_strong_bf16_op22.onnx'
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


def itp_faces(game, key):
    """(name, (w, h, rgba)) of each `visual/f_*.itp`."""
    decode = DECODERS[key]
    for src in sorted((game['dir'] / 'visual').glob('f_*.itp')):
        yield src.stem, decode(src.read_bytes())


def nni_unobscure(data):
    out, k = bytearray(), 0x7C53F961
    for b in data:
        k = (k * 0x3D09) & 0xFFFFFFFF
        out.append((b - (k >> 16)) & 0xFF)
    return out


def nni_files(ni_path, prefix):
    """{name: bytes} of the files under `prefix` in an NNI archive."""
    ni = ni_path.read_bytes()
    magic, n, names_size, _flags = struct.unpack_from('<4sIII', ni, 0)
    if magic != b'NNI\0':
        raise ValueError(f'{ni_path}: not an NNI index')
    toc = nni_unobscure(ni[16:16 + n * 16])
    names = nni_unobscure(ni[16 + n * 16:16 + n * 16 + names_size])
    out = {}
    with open(ni_path.with_suffix('.na'), 'rb') as na:
        for _hash, size, pos, name_pos in struct.iter_unpack('<IIII', toc):
            name = names[name_pos:names.index(b'\0', name_pos)].decode('cp932')
            name = name.lower().replace('\\', '/')
            if not name.startswith(prefix) or not size:
                continue
            na.seek(pos)
            data = na.read(size)
            if name.endswith('.z'):
                name = name[:-2]
                _crc, usize = struct.unpack_from('<II', data, 0)
                data = zlib.decompress(data[8:])
                if len(data) != usize:
                    raise ValueError(f'{name}: bad size')
            out[name] = data
    return out


# AIA header kind (u32 at 4) -> (animation table offset, data size offset).
AIA_LAYOUT = {0x150: (0x28, 0x24), 0x140: (0x20, 0x1c)}


def aia_frame(d, frame):
    """((x0, y0, x1, y1), RGBA bytes of that rectangle) of an AIA frame."""
    nframes, nanims = struct.unpack_from('<II', d, 8)
    anims, size_at = AIA_LAYOUT[struct.unpack_from('<I', d, 4)[0]]
    data_size, = struct.unpack_from('<I', d, size_at)
    frames = anims + 16 * nanims
    offset, pal_index = struct.unpack_from('<II', d, frames + 32 * frame)
    rect = struct.unpack_from('<4H', d, frames + 32 * frame + 24)
    pal_at = frames + 32 * nframes + 1024 * (pal_index & 0xFFFF)
    pal = d[pal_at:pal_at + 1024]
    colors = [bytes((pal[4 * i + 2], pal[4 * i + 1], pal[4 * i])) for i in range(256)]
    w, h = rect[2] - rect[0], rect[3] - rect[1]
    p = len(d) - data_size + offset
    out = bytearray()
    for _ in range(h):
        x = 0
        while x < w:
            code = d[p] << 8 | d[p + 1]
            p += 2
            op, n = code >> 14, code & 0x3FFF
            if op == 0:
                out += bytes(4 * n)
            elif op == 1:
                for _ in range(n):
                    out += colors[d[p + 1]] + d[p:p + 1]
                    p += 2
            elif op == 2:
                for c in d[p:p + n]:
                    out += colors[c] + b'\xff'
                p += n
            else:
                raise ValueError(f'unknown AIA op {code:04x}')
            x += n
        if x != w:
            raise ValueError('AIA row overruns its width')
    return rect, bytes(out)


def aia_faces(game, key):
    """(f_<cast>_<face>, (w, h, rgba)) of each face of each character: each
    animation's first frame, placed on the file's canvas and cropped."""
    archive, name_re, crop_box, placeholder = AIA_GAMES[key]
    files = nni_files(game['dir'] / 'release' / archive, 'ani/f')
    for name, d in sorted(files.items()):
        m = name_re.match(name)
        if not m:
            continue
        _nframes, nanims = struct.unpack_from('<II', d, 8)
        anims, _ = AIA_LAYOUT[struct.unpack_from('<I', d, 4)[0]]
        cw, ch = struct.unpack_from('<HH', d, 0x14)
        for face in range(nanims):
            first, = struct.unpack_from('<I', d, anims + 16 * face + 4)
            (x0, y0, x1, y1), rgba = aia_frame(d, first)
            if (x0, y0, x1, y1) == placeholder:
                continue
            canvas = bytearray(cw * ch * 4)
            w = x1 - x0
            for y in range(y1 - y0):
                at = ((y0 + y) * cw + x0) * 4
                canvas[at:at + w * 4] = rgba[y * w * 4:(y + 1) * w * 4]
            yield f'f_{m.group(1)}_{face:02d}', crop(cw, canvas, *crop_box)


def decode_bmp8(data, key=None):
    """(w, h, RGBA) of an 8-bit BMP; the palette colour `key` is transparent."""
    off, = struct.unpack_from('<I', data, 10)
    header, w, h, _planes, bpp, comp = struct.unpack_from('<IiiHHI', data, 14)
    if bpp != 8 or comp != 0:
        raise ValueError(f'BMP: {bpp} bits, compression {comp}')
    palette = []
    for i in range(14 + header, off, 4):
        b, g, r = data[i:i + 3]
        palette.append(bytes((r, g, b, 0 if (r, g, b) == key else 255)))
    stride = (w + 3) & ~3
    rows = []
    for y in range(abs(h)):
        src = (abs(h) - 1 - y) if h > 0 else y
        rows.append(b''.join(palette[i] for i in data[off + src * stride:off + src * stride + w]))
    return w, abs(h), b''.join(rows)


def ys1_faces(game, _key):
    """(cp_<face> | ch_<face>, (w, h, rgba)) of each face of both sets."""
    files = nni_files(game['dir'] / 'release' / 'data_ys1.ni', 'bmp/')
    for prefix, (key, faces) in YS1_SETS.items():
        for name, (picture, square) in faces.items():
            w, _h, rgba = decode_bmp8(files[f'bmp/{picture}.bmp'], key)
            yield f'{prefix}_{name}', crop(w, rgba, *square)


def pal_blocks(data):
    """The colour blocks of a Ys II .pal file, each a list of RGBA bytes."""
    magic, _version, n, _colours = struct.unpack_from('<4sIII', data, 0)
    if magic != b'PAL ':
        raise ValueError('not a PAL file')
    blocks, p = [], 16
    for _ in range(n):
        count, = struct.unpack_from('<I', data, p)
        blocks.append([data[p + 4 + 4 * i:p + 7 + 4 * i] + b'\xff' for i in range(count)])
        p += 4 + 4 * count
    return blocks


def ys2_faces(game, _key):
    """(cp_<face> | ch_<face>, (w, h, rgba)) of each face of both sets."""
    ni = game['dir'] / 'release' / 'data_ys2.ni'
    files = nni_files(ni, 'sf_')
    blocks = pal_blocks(nni_files(ni, 'init/colorf.pal')['init/colorf.pal'])
    for prefix, (suffix, first, faces) in YS2_SETS.items():
        for name, square in faces.items():
            shop = name.split('_')[1]
            palette = blocks[0] + blocks[first + YS2_SHOPS.index(shop)]
            data = files[f'sf_{shop}{suffix}.256']
            w, h = struct.unpack_from('<II', data, 0)
            rgba = b''.join(palette[i] for i in data[8:8 + w * h])
            yield f'{prefix}_{name}', crop(w, rgba, *square)
    events = nni_files(ni, ('i_', 'if_'))
    blocks = pal_blocks(nni_files(ni, 'init/color.pal')['init/color.pal'])
    for prefix, squares in YS2_EVENT_SQUARES.items():
        for name, square in squares.items():
            picture, frame, cp_block, ch_block = YS2_EVENTS[name]
            if prefix == 'cp':
                file, block = f'i_{picture}.ski', cp_block
            else:
                file, block = f'if_{picture}n.ski', ch_block
            w, _h, pixels = ski_frame(events[file], frame)
            palette = ys2_event_palette(blocks, block)
            rgba = b''.join(b'\0\0\0\0' if i is None else palette[i] for i in pixels)
            yield f'{prefix}_{name}', crop(w, rgba, *square)


def ski_frame(data, frame):
    """(w, h, indexes) of a frame of a Ys II .ski file; None is transparent.
    A u16 frame count and u32 frame offsets (from the end of the offsets);
    a frame is a 16-byte header with u16 width and height at +4, then per row
    a u32 offset into the row data and a u32 count of runs. A row's runs
    alternate: a byte of transparent pixels, then a byte n and n pixels."""
    count, = struct.unpack_from('<H', data, 0)
    base = 2 + 4 * count
    p = base + struct.unpack_from('<I', data, 2 + 4 * frame)[0]
    w, h = struct.unpack_from('<HH', data, p + 4)
    rows = p + 16 + 8 * h
    pixels = []
    for y in range(h):
        q, runs = struct.unpack_from('<II', data, p + 16 + 8 * y)
        q += rows
        for k in range(runs):
            n = data[q]
            q += 1
            if k % 2:
                pixels.extend(data[q:q + n])
                q += n
            else:
                pixels.extend([None] * n)
    return w, h, pixels


def ys2_event_palette(blocks, block):
    """The 256 colours the game sets for an event picture: block 0 (0-49),
    blocks 2 (50-55), 1 (56-151), the picture's own (208-247), 3 (248-255)
    and 4 (254-255). 152-207 are the map's; the faces here do not use them."""
    palette = [b'\0\0\0\xff'] * 256
    for index, at in ((0, 0), (2, 50), (1, 56), (block, 208), (3, 248), (4, 254)):
        palette[at:at + len(blocks[index])] = blocks[index]
    return palette


def falcom3(data, p):
    """Decompress a FALCOM3 stream at p: u32 flags, block count, compressed
    size, segment size, output size; then blocks of u32 size (counting the
    next two fields), output size and type, 0 stored or 8 LZ: pairs of
    (length, n) bytes, length 0 for n literal bytes, else that many bytes
    copied from n + 1 back, then one literal byte."""
    _flags, nblocks, _csize, _seg, usize = struct.unpack_from('<5I', data, p)
    p += 20
    out = bytearray()
    for _ in range(nblocks):
        bsize, ubsize, btype = struct.unpack_from('<3I', data, p)
        src = data[p + 12:p + 8 + bsize]
        p += 8 + bsize
        if btype == 0:
            out += src[:ubsize]
            continue
        if btype != 8:
            raise ValueError(f'FALCOM3 block type {btype}')
        i = 0
        while i < len(src):
            length, num = src[i], src[i + 1]
            i += 2
            if length == 0:
                out += src[i:i + num]
                i += num
            else:
                for _ in range(length):
                    out.append(out[-num - 1])
                out.append(src[i])
                i += 1
    if len(out) != usize:
        raise ValueError('FALCOM3 size mismatch')
    return bytes(out)


def morton(x, y):
    out = 0
    for bit in range(8):
        out |= ((x >> bit) & 1) << (2 * bit) | ((y >> bit) & 1) << (2 * bit + 1)
    return out


def itp5_dds(data):
    """A BC7 ITP version 5 image as a DDS file."""
    if data[:4] != b'ITP\xff':
        raise ValueError('not an ITP version 5 image')
    chunks, p = {}, 4
    while p + 8 <= len(data):
        tag, size = data[p:p + 4], struct.unpack_from('<I', data, p + 4)[0]
        chunks[tag] = data[p + 8:p + 8 + size]
        p += 8 + size
    _hsize, w, h, _dsize, _base, fmt = struct.unpack_from('<4I2H', chunks[b'IHDR'])
    if fmt != ITP5_BC7:
        raise ValueError(f'ITP pixel format {fmt}')
    raw = falcom3(chunks[b'IDAT'], 8)
    bw, bh, t = w // 4, h // 4, ITP5_TILE
    rows = bytearray()
    for y in range(bh):
        for x in range(bw):
            i = ((y // t) * (bw // t) + x // t) * t * t + morton(x % t, y % t)
            rows += raw[i * 16:i * 16 + 16]
    # DDS header: caps, height, width, linear size, 1 mip; a DX10 pixel
    # format; then DXGI_FORMAT_BC7_UNORM (98), a 2D texture, one of it.
    header = struct.pack('<4s7I44x8I5I', b'DDS ', 124, 0x81007, h, w, len(rows), 0, 1,
                         32, 0x4, struct.unpack('<I', b'DX10')[0], 0, 0, 0, 0, 0, 0x1000, 0, 0, 0, 0)
    return header + struct.pack('<5I', 98, 3, 0, 1, 0) + bytes(rows)


def ys8_faces(game, _key):
    """(dr_<name>, (DDS bytes, crop)) of each notebook drawing."""
    for src in sorted((game['dir'] / 'visual' / 'chara').glob('dr_*.itp')):
        if src.stem not in YS8_SKIP:
            yield src.stem, (itp5_dds(src.read_bytes()), YS8_CROPS.get(src.stem, YS8_CROP))


def ys9_faces(game, _key):
    """(f_<face> | ps_<label> | qs_<label>, (DDS bytes, crop)) of each talk
    face, notebook drawing and quest picture."""
    visual = game['dir'] / 'visual'
    for folder, pattern, crop, crops in (('talkface', 'f_*.itp', None, {}),
                                         ('topic/person', 'ps_*.itp', YS9_PS_CROP, YS9_PS_CROPS),
                                         ('topic/quest', 'qs_*.itp', YS9_QS_CROP, {})):
        for src in sorted((visual / folder).glob(pattern)):
            if src.stem not in YS9_SKIP:
                yield src.stem, (itp5_dds(src.read_bytes()), crops.get(src.stem, crop))


def ysx_faces(game, _key):
    """(f_<face>, (image path, crop or None)) of each Ys X face: its tkfc
    image, else a square of its avfc one."""
    for src in sorted(game['dir'].glob('avfc*.dds')):
        face = src.stem[len('avfc'):]
        if face in YSX_SKIP:
            continue
        tk = src.with_name(f'tkfc{face}.dds')
        yield f'f_{face}', (tk, None) if tk.exists() else (src, YSX_AVFC_CROP)


DECODERS = {'celceta': celceta_face, 'ys7': ys7_face}
SOURCES = {'ys1': ys1_faces, 'ys2': ys2_faces, 'celceta': itp_faces, 'ys7': itp_faces,
           'origin': aia_faces, 'felghana': aia_faces, 'ys6': aia_faces, 'ys8': ys8_faces,
           'ys9': ys9_faces, 'ysx': ysx_faces}


def png(w, h, rgba):
    def chunk(kind, body):
        return struct.pack('>I', len(body)) + kind + body + struct.pack('>I', zlib.crc32(kind + body))
    raw = b''.join(b'\0' + rgba[y * w * 4:(y + 1) * w * 4] for y in range(h))
    return (b'\x89PNG\r\n\x1a\n'
            + chunk(b'IHDR', struct.pack('>IIBBBBB', w, h, 8, 6, 0, 0, 0))
            + chunk(b'IDAT', zlib.compress(raw, 6))
            + chunk(b'IEND', b''))


def crop_png(src, out_path, crop=None):
    """The image (or its square crop) as a PNG, at its own size."""
    args = []
    if crop:
        x, y, edge = crop
        args = ['-crop', f'{edge}x{edge}+{x}+{y}', '+repage']
    subprocess.run([MAGICK, str(src), *args, str(out_path)], check=True)


def png_edge(path):
    return struct.unpack('>I', path.read_bytes()[16:20])[0]


def upscale(pngs, out_dir):
    """Run the crops through the 4x model, into out_dir (same names)."""
    folder = os.environ.get('MANGAJANAI_DIR')
    if not folder:
        print(f'MANGAJANAI_DIR not set: {len(pngs)} portraits under {SIZE}px are '
              'scaled up without the model', file=sys.stderr)
        return
    folder = Path(folder)
    exe = folder / ('mangajanai.exe' if os.name == 'nt' else 'mangajanai')
    subprocess.run([str(exe), *map(str, pngs), '-o', str(out_dir), '--model',
                    str(folder / 'models' / UPSCALE_MODEL), '--format', 'png', '--no-config',
                    # Colour as it is: a muted face is not a gray manga page.
                    '--gray-threshold', '0'],
                   check=True)


def to_webp(png_path, out_path):
    subprocess.run([MAGICK, str(png_path), '-filter', 'Mitchell', '-resize', f'{SIZE}x{SIZE}',
                    '-quality', str(QUALITY), '-define', 'webp:alpha-quality=100',
                    '-define', 'webp:method=6', str(out_path)], check=True)


def main():
    if len(sys.argv) != 2 or sys.argv[1] not in GAMES:
        sys.exit(f'usage: python ys-portraits.py <{"|".join(GAMES)}>')
    key = sys.argv[1]
    game = GAMES[key]
    out_dir = Path('itp') / str(game['id'])
    out_dir.mkdir(parents=True, exist_ok=True)
    total = 0
    with tempfile.TemporaryDirectory() as tmp:
        native, up = Path(tmp) / 'native', Path(tmp) / 'up'
        native.mkdir()
        names = []
        for name, image in SOURCES[key](game, key):
            out = native / f'{name}.png'
            if isinstance(image[0], (Path, bytes)):
                # An image ImageMagick reads itself (a DDS file's bytes or a
                # path), and the square to take.
                src = image[0]
                if isinstance(src, bytes):
                    src = Path(tmp) / f'{name}.dds'
                    src.write_bytes(image[0])
                crop_png(src, out, image[1])
            else:
                w, h, rgba = image
                tmp_png = Path(tmp) / f'{name}.png'
                tmp_png.write_bytes(png(w, h, rgba))
                crop_png(tmp_png, out)
            names.append(name)
        small = [native / f'{n}.png' for n in names if png_edge(native / f'{n}.png') < SIZE]
        if small:
            upscale(small, up)
        for name in names:
            src = up / f'{name}.png'
            out = out_dir / f'{name}.webp'
            to_webp(src if src.exists() else native / f'{name}.png', out)
            total += out.stat().st_size
        count = len(names)
    print(f'{count} portraits -> {out_dir} ({total / 1e6:.1f} MB)', file=sys.stderr)


if __name__ == '__main__':
    main()
