"""Extract Ys V: Lost Kefin, Kingdom of Sand (game 5) dialogue into ys5.sql.

Japanese is the Super Famicom original, English the Aeon Genesis fan
translation (v1.00), applied in memory:

  YS5_ROM    the Japanese cartridge dump, headerless (.sfc, CRC32 5E08C48C)
  YS5_PATCH  Aeon Genesis's ys5.ips, or the ys5.zip it comes in

Nothing else is read and nothing is written but the output.

The ROM is 3 MB LoROM. Banks $03-$0F each start with a table of 16-bit
pointers into the bank (the first pointer also marks the table's end), one
per block. A block is a u16 (its compressed length minus one) and LZ
commands, ended by 0x00:

  01-1F        that many literal bytes
  20-3F nn     a long literal of ((cmd & 0x1F) << 8 | nn) bytes
  4x vv        (x + 4) copies of vv
  5x nn vv     ((x << 8 | nn) + 4) copies of vv
  60-7F        (cmd & 0x1F) more bytes from where the last copy ended
  80-FF nn     a copy of 4, 5, 6 or 7 bytes (bits 5-6 of cmd) from
               ((cmd & 0x1F) << 8 | nn) bytes back

The blocks of these banks are the map and event modules; the game unpacks
one to $7E:7000, so its code points at its messages with words 0x7000 +
offset.

Japanese text is little-endian 16-bit codes. A word whose low byte is 0x20 is
a control code (the high byte); otherwise it is a glyph: codes 0x000-0x2FB of
a 16x16 font (kana, punctuation, then kanji, in the order of BIG_FONT). After
control 0x11 the glyphs are the 8x16 font instead, high byte 0 for kana and
ASCII, 1 for Latin letters (SMALL_FONT); 0x12 switches back. Controls take
the argument bytes in CONTROL_ARGS (the game's own table at $80:D7B5) but for
06, 09, 0A and 0B. Those that matter here:

  00          end of message          01  line break
  05, 0E      close the window        0F  wait for a button, new page
  06 n f      a choice of n answers (the lines that follow); two more bytes
              if f has bit 7 set. 1C/1D jumps then test the answer. The
              question is a row as any other text; the answers are one
              row after it, with the speaker CHOICE_NAMES and the answers
              listed (CHOICE_HTML). An answer ends at a line break, the
              last at the next control (a jump, window, speaker or page)
  09 n ...    open a window: n bytes of size and place
  0A ... 20   speaker name, glyphs up to a single 0x20 byte (shown 【 】)
  0B ... 20   location caption, likewise (shown 《 》)
  15/16/1E    call/return/jump; 18/19/1C/1D conditional jumps; 1A/1B flags
  0C          a pause (shown as a space)

Glyph 0x2CA is an icon before questions and choices, dropped.

A message's branches are stored one after another, so they are all read, in
order. Messages run in chains: one ends where the next begins.

The English rewrote the text in place, one byte a character in the small
font's Latin layout: 00 space, 01-1A A-Z, 21-3A a-z, 3B-44 0-9 and the
punctuation in EN_CHARS; bytes 0x50 and up are pairs of those (dual-tile
encoding, a 176-entry table at file offset 0x2E7E00 of the patched ROM). Its
control codes are the Japanese ones. The modules unpack to the same sizes,
but the English messages moved, so they are paired through what points at
them:

  1. a word 0x7000 + offset in the module's code (outside the text) points
     at a Japanese message; the word at the same place in the English module
     points at its English;
  2. a paired message's jumps (15/18/19/1C/1D/1E), matched by the test they
     make, pair their targets;
  3. the message after a paired one in a chain follows it in both
     languages, if both have as many speakers;
  4. a chain's first message may still be where it was.

The English splits a few long messages in two; the second follows the first,
nothing points at it, and it is joined back. Where the English came out
shorter than the space it had, the rest is filler: 0x00 bytes (spaces), then
the message's last bytes and end code again; "the message after" one skips
it. The opening's text is in the
Japanese ROM in both languages (the English in a Latin font, codes 0x101-
0x13A, just before the Japanese), and the translation left it alone, so the
two are paired with each other.

A paired message is cut into windows (at a speaker name, 05, 09 or 0E) and
pages; where both languages have the same windows and pages, a page is a row,
else a window, else the whole message (later speakers inline). Fewer than 1%
of messages have no English; they are kept as Japanese-only rows if they read
as Japanese (the rest are stray bytes that parse as text).

Branches: after a choice's answers come its tests, `1C fc0f kk addr` (if
the answer is kk, go to addr); the answer no test names goes on after them.
From where each answer goes, its path is read as the game would: jumps are
followed (conditional ones both ways, 1E as a goto; past a choice whose
tests name all its answers, nothing goes on), calls (15) are not, and a
return (16), the message's end or a jump back to the question ends it. A
row after the Choice row whose glyphs only some of the answers reach, the
same ones for all of them, is tagged with the Choice row and those answers'
places ("3:0,2", branch_key) and labels (eng/jpn_branch_text). Where a row
is reached from two menus, the inner one (that the other's paths reach)
counts; a row another menu's paths reach otherwise, or that the code can
show without the menu (from a message it points at, up to a choice), is
left untagged. Menus whose tests aren't all answer
tests, with more than one untested answer, or whose English tests other
answers than the Japanese, get no tags; nor do rows that are a whole window
or message (the two languages' pages differ) spanning answers.

Banks 1 and 2 (menus, saving, the alchemy help) are not read; the modules'
own shop, sign, book and item-found text is.

A file is a module, `m0305` for bank 3 block 5; its scene is the chain. Its
place name is the location caption (0B) it shows most; captions also title
shops and questions, which are not places, and most modules show none.

Writes ys5.sql, ys5-places.sql and ys5-game.sql to the current directory.
"""

import bisect
import collections
import html
import io
import os
import re
import sys
import time
import zipfile
import zlib
from pathlib import Path

GAME_ID = 5
GAME_ROW = ('Ys V: Lost Kefin, Kingdom of Sand', 'Ys V: Ushinawareta Suna no Miyako Kefin',
            'イースV 失われた砂の都ケフィン')

JP_CRC = 0x5E08C48C
EN_CRC = 0xBEBE867E          # the Japanese ROM with Aeon Genesis v1.00 applied
COPIER_HEADER = 512
BANK_SIZE = 0x8000
MODULE_BANKS = range(0x03, 0x10)
MODULE_BASE = 0x7000         # where a module is unpacked ($7E:7000)
DTE_TABLE = 0x2E7E00
DTE_FIRST = 0x50

CONTROL_ARGS = [0, 0, 3, 3, 3, 0, 3, 1, 1, 0, 0, 0, 1, 1, 0, 0, 0, 0, 0, 1,
                2, 2, 0, 2, 4, 4, 2, 2, 5, 5, 2, 3, 3, 3, 3, 3, 2, 0, 0]
END, NEWLINE, WINDOW, WINDOW2, PAGE = 0x00, 0x01, 0x05, 0x0E, 0x0F
OPEN, SPEAKER, CAPTION = 0x09, 0x0A, 0x0B
CHOICE = 0x06
CALL, RETURN, GOTO, ANSWER_TEST = 0x15, 0x16, 0x1E, 0x1C
ANSWER = bytes.fromhex('fc0f')   # the variable a choice leaves its answer in
CHOICE_SPEAKER = '\x00choice'   # a window of a choice's answers
CHOICE_NAMES = ('Choice', '選択肢')
CHOICE_HTML = '<div class="choices">{}</div>'
SPACE = 0x0C                 # a pause between words (shown as a space)
SMALL_MODE, BIG_MODE = 0x11, 0x12
# Controls that name another message: where in their arguments.
JUMPS = {0x15: 0, 0x1E: 0, 0x18: 2, 0x19: 2, 0x1C: 3, 0x1D: 3}
MESSAGE_STARTS = rb'\x20[\x05\x07\x09\x0a\x0b\x10\x11\x12\x13]'
# English space the translation left unused: 0x00s, then a copy of the
# message's last bytes (at most FILLER_TAIL) and its end code.
FILLER_RE = re.compile(rb'\x00{4,}')
FILLER_TAIL = 16

UNUSED = '□'
# The 16x16 font, 16 glyphs a row. 0x7A is the ellipsis; 0x120 and 0x220 are
# a crossed box, UNUSED glyphs are blank boxes.
BIG_FONT = [
    '　あいうえおかきくけこさしすせそ',  # 0x000
    'たちつてとなにぬねのはひふへほま',  # 0x010
    '□みむめもやゆよらりるれろわをん',  # 0x020
    'ざじずぜぞぱぴぷだぢづでどぺぽば',  # 0x030
    'びぶべぼがぎぐげごぁぃぅぇぉゃゅ',  # 0x040
    'ょっ”ー！？（）ビブベボガギグゲ',  # 0x050
    'ゴァィゥェォャュ０１２３４５６７',  # 0x060
    '８９，．。、　・□□…‥□□□□',  # 0x070
    '～アイウエオカキクケコサシスセソ',  # 0x080
    'タチツテトナニヌネノハヒフヘホ□',  # 0x090
    'マミムメモヤユヨラリルレロワヲン',  # 0x0a0
    'ザジズゼゾパピプダヂヅデドペポバ',  # 0x0b0
    'ョッ織収押別再郭荒野締相耗緒塔施',  # 0x0c0
    '制幕計画連操以脱示崩壊破応働整過',  # 0x0d0
    '戻速我共理放機帝善追包讃悔努未特',  # 0x0e0
    '怖奇志成読令夜塵噂域俺月□□□□',  # 0x0f0
    '密社広美勝書間買沼仕森林終部協調',  # 0x100
    '念敷遺跡幹休歩央倉庫老図化泊建研',  # 0x110
    '□究印顔宝仲橋元忘後務室現告形必',  # 0x120
    '要足解丸太木借払労苦食精霊限期求',  # 0x130
    '真守味集空教影災山川日組母朝負盗',  # 0x140
    '賊楽界流弟妹車乗異準材荷□□□□',  # 0x150
    '兵士治安奴隊存在富受体深願主武器',  # 0x160
    '防風害炎責任銅想敵代曲救恩熱色音',  # 0x170
    '輝軽鏡議黒賢灼枢渡廃灰減修業蒸珠',  # 0x180
    '燃眼査滝貴重薬花服踊郎回復換毒飲',  # 0x190
    '死合瞬移動段需円有利角届性癒皮製',  # 0x1a0
    '低頼十打非常抜群攻撃遅窟賞付加御',  # 0x1b0
    '邪素増効果確等団一今両他進良神様',  # 0x1c0
    '弱病訪刻門耳郷路満祝得種族民末儀',  # 0x1d0
    '私辺式箱彫掘峡谷順鍾乳迷片匠予彼',  # 0x1e0
    '質丈島ヴ置験独義警承正面区城翼□',  # 0x1f0
    '々悪案意引運遠奥王屋何家会開外各',  # 0x200
    '覚活完感関館危帰気起客急去強金具',  # 0x210
    '□係兄契恵穴結剣見険原幻言古好港',  # 0x220
    '行高国砂作残使始姿子市思止紙事字',  # 0x230
    '持自執実若手酒呪住獣宿出術所助女',  # 0x240
    '商小少晶場情信心親身人水世生声昔',  # 0x250
    '石赤切説戦船前全祖早草像束続村対',  # 0x260
    '待大題□誰探男知地着中注町長直通',  # 0x270
    '的店伝都度倒凍当同洞道内入年配売',  # 0x280
    '漠発反番悲扉碑秘氷品不夫父封物分',  # 0x290
    '聞閉変返暮報方法豊望冒本魔眠無娘',  # 0x2a0
    '名命明滅毛目問役約勇用来嵐陸立旅',  # 0x2b0
    '輪礼錬話腕向時者忠青州黄緑右左上',  # 0x2c0
    '下東西南北闇光憶火土希考夢歴史先',  # 0x2d0
    '鎧盾指状態能力値設定記録装備取消',  # 0x2e0
    '決更師亡失凶暴最近君『』審判表多',  # 0x2f0
]
BIG = {i * 16 + k: ch for i, row in enumerate(BIG_FONT) for k, ch in enumerate(row) if ch != UNUSED}
BIG[0x2CA] = ''              # an icon before questions and choices

# The 8x16 font: (high byte, low byte) -> character.
SMALL_FONT = {
    0: {**{lo: chr(0x20 + lo) for lo in range(0x00, 0x1F)},
        **{0x21 + k: ch for k, ch in enumerate('アイウエオカキクケコサシスセソ')},
        **{0x30 + k: ch for k, ch in enumerate('タチツテトナニヌネノハヒフヘホマ'
                                               'ミムメモヤユヨラリルレロワヲンー'
                                               'あいうえおかきくけこさしすせそた'
                                               'ちつてとなにぬねのはひふへほまみ'
                                               'むめもやゆよらりるれろわをんがぎ'
                                               'ぐげござじずぜぞだぢづでどばびぶ'
                                               'べぼぱぴぷぺぽ')},
        **{0xB1 + k: ch for k, ch in enumerate('ガギグゲゴザジズゼゾダヂヅデド'
                                               'バビブベボパピプペポぁぃぅぇぉゃ'
                                               'ゅょっァィゥェォャュョッ。、・')},
        0xE0: '↑', 0xE1: '↓', 0xE2: '→', 0xE3: '←', 0xF0: 'ヴ'},
    1: {**{k: chr(0x40 + k) for k in range(0x01, 0x1B)},
        **{k: chr(0x40 + k) for k in range(0x21, 0x3B)},
        0x1B: '.', 0x1C: ',', 0x1D: '!', 0x1E: '?'},
}

# The opening's English text, in the Japanese ROM: Latin letters in a font
# that has them at codes 0x101-0x13A.
LATIN_FONT = {0: ' ', **{0x100 | lo: ch for lo, ch in SMALL_FONT[1].items()}}

EN_CHARS = {0x00: ' ', **{k: chr(0x40 + k) for k in range(0x01, 0x1B)},
            **{k: chr(0x40 + k) for k in range(0x21, 0x3B)},
            **{0x3B + k: str(k) for k in range(10)},
            0x1B: '.', 0x1C: ',', 0x1D: '!', 0x1E: '?', 0x45: ':', 0x46: '"', 0x47: '#',
            0x48: '&', 0x49: '%',
            0x4A: "'", 0x4B: '(', 0x4C: ')', 0x4D: '*', 0x4E: '/', 0x4F: '-'}

KANA_RE = re.compile(r'[ぁ-んァ-ヶー]')
KANJI_RE = re.compile(r'[一-龯々]')
WORD_RE = re.compile(r"[A-Za-z']+")
GOOD_WORD_RE = re.compile(r"(?=.*[AEIOUYaeiouy])(?:[A-Z]?[a-z']+|[A-Z']+)")
WHITESPACE_RE = re.compile(r'\s+')
NOT_PLACE_RE = re.compile(r'[？?]$|店|行商人')


# --- ROM --------------------------------------------------------------------

def load_rom():
    paths = {}
    for var in ('YS5_ROM', 'YS5_PATCH'):
        if not os.environ.get(var):
            sys.exit(f'{var} is not set: YS5_ROM is the Japanese Ys V .sfc, YS5_PATCH the '
                     'Aeon Genesis ys5.ips or ys5.zip')
        paths[var] = Path(os.environ[var])
    jp = paths['YS5_ROM'].read_bytes()
    if len(jp) % BANK_SIZE == COPIER_HEADER:
        jp = jp[COPIER_HEADER:]
    if zlib.crc32(jp) != JP_CRC:
        sys.exit(f'{paths["YS5_ROM"]}: CRC32 {zlib.crc32(jp):08X}, not the Japanese Ys V ({JP_CRC:08X})')
    patch = paths['YS5_PATCH'].read_bytes()
    if patch[:2] == b'PK':
        with zipfile.ZipFile(io.BytesIO(patch)) as z:
            names = [n for n in z.namelist() if n.lower().endswith('.ips')]
            if len(names) != 1:
                sys.exit(f'{paths["YS5_PATCH"]}: expected one .ips in the zip, found {names}')
            patch = z.read(names[0])
    en = apply_ips(jp, patch)
    if zlib.crc32(en) != EN_CRC:
        sys.exit(f'patched ROM CRC32 {zlib.crc32(en):08X}, not Aeon Genesis v1.00 ({EN_CRC:08X})')
    return jp, en


def apply_ips(rom, patch):
    if patch[:5] != b'PATCH':
        sys.exit('YS5_PATCH is not an IPS patch')
    out = bytearray(rom)
    p = 5
    while patch[p:p + 3] != b'EOF':
        off = int.from_bytes(patch[p:p + 3], 'big')
        size = int.from_bytes(patch[p + 3:p + 5], 'big')
        p += 5
        if size:
            data = patch[p:p + size]
            p += size
        else:
            data = patch[p + 2:p + 3] * int.from_bytes(patch[p:p + 2], 'big')
            p += 3
        if off + len(data) > len(out):
            out.extend(bytes(off + len(data) - len(out)))
        out[off:off + len(data)] = data
    if len(patch) >= p + 6:
        del out[int.from_bytes(patch[p + 3:p + 6], 'big'):]
    return bytes(out)


def decompress(rom, src):
    """A block's bytes, or None if it isn't LZ data."""
    p, out, ref, last = src + 2, bytearray(), 0, 0
    try:
        while True:
            c = rom[p]
            p += 1
            if c == 0:
                break
            kind = c >> 4
            if kind <= 1:
                out += rom[p:p + c]
                p += c
                last = c
            elif kind <= 3:
                n = (c & 0x1F) << 8 | rom[p]
                out += rom[p + 1:p + 1 + n]
                p += 1 + n
                last = n & 1 or last     # as the game leaves its copy length
            elif kind == 4:
                last = (c & 0x0F) + 4
                out += rom[p:p + 1] * last
                p += 1
            elif kind == 5:
                n = ((c & 0x0F) << 8 | rom[p]) + 4
                out += rom[p + 1:p + 2] * n
                p += 2
                last = n & 0xFF
            else:
                if kind <= 7:
                    ref += last
                    last = c & 0x1F
                else:
                    ref = len(out) - ((c & 0x1F) << 8 | rom[p])
                    last = 4 + ((kind - 8) >> 1)
                    p += 1
                if ref < 0:
                    return None
                for i in range(last):
                    out.append(out[ref + i])
    except IndexError:
        return None
    if p - src != int.from_bytes(rom[src:src + 2], 'little') + 1:
        return None
    return bytes(out)


def modules(jp, en):
    """(fname, Japanese module, English module) for each map/event module."""
    for bank in MODULE_BANKS:
        base = bank * BANK_SIZE
        count = (int.from_bytes(jp[base:base + 2], 'little') - 0x8000) // 2
        for block in range(count):
            ptr = base + 2 * block
            j = decompress(jp, base + int.from_bytes(jp[ptr:ptr + 2], 'little') - 0x8000)
            e = decompress(en, base + int.from_bytes(en[ptr:ptr + 2], 'little') - 0x8000)
            if j and e and len(j) == len(e):
                yield f'm{bank:02x}{block:02x}', j, e


# --- Text -------------------------------------------------------------------

def parse_jp(d, s, latin=False, offsets=None):
    """(end, tokens, glyphs) of the Japanese message at s, or None; `latin`
    reads its glyphs as LATIN_FONT. A list `offsets` gets each token's offset."""
    i, tokens, glyphs, small = s, [], 0, False
    while i + 1 < len(d):
        if offsets is not None:
            offsets += [at] * (len(tokens) - len(offsets)) if tokens else []
            at = i
        lo, hi = d[i], d[i + 1]
        i += 2
        if lo == 0x20:
            if hi == END:
                if offsets is not None:
                    offsets += [at] * (len(tokens) - len(offsets))
                return i, tokens, glyphs
            if hi in (SPEAKER, CAPTION):
                name = []
                while i + 1 < len(d) and d[i] != 0x20:
                    name.append(BIG.get(d[i] | d[i + 1] << 8))
                    i += 2
                if None in name or i >= len(d):
                    return None
                i += 1
                glyphs += len(name)
                tokens.append(('spk' if hi == SPEAKER else 'cap', ''.join(name)))
                continue
            if hi >= len(CONTROL_ARGS):
                return None
            i, small = control(d, i, hi, tokens, small)
            continue
        if latin:
            ch = LATIN_FONT.get(hi << 8 | lo)
        else:
            ch = SMALL_FONT.get(hi, {}).get(lo) if small else BIG.get(hi << 8 | lo)
        if ch is None:
            return None
        tokens.append(('ch', ch))
        glyphs += 1
    return None


def en_char(b, dte):
    if b >= DTE_FIRST:
        k = (b - DTE_FIRST) * 2
        pair = (EN_CHARS.get(dte[k]), EN_CHARS.get(dte[k + 1]))
        return None if None in pair else pair[0] + pair[1]
    return EN_CHARS.get(b)


def parse_en(d, s, dte):
    """(end, tokens) of the English message at s, or None."""
    i, tokens = s, []
    while i + 1 < len(d):
        b = d[i]
        i += 1
        if b == 0x20:
            hi = d[i]
            i += 1
            if hi == END:
                return i, tokens
            if hi in (SPEAKER, CAPTION):
                name = []
                while i < len(d) and d[i] != 0x20:
                    name.append(en_char(d[i], dte))
                    i += 1
                if None in name or i >= len(d):
                    return None
                i += 1
                tokens.append(('spk' if hi == SPEAKER else 'cap', ''.join(name)))
                continue
            if hi >= len(CONTROL_ARGS):
                return None
            i, _ = control(d, i, hi, tokens, True)
            continue
        ch = en_char(b, dte)
        if ch is None:
            return None
        tokens.append(('ch', ch))
    return None


def control(d, i, code, tokens, small):
    """Skip control `code`'s arguments at i, adding its token."""
    if code == NEWLINE:
        tokens.append(('nl',))
    elif code == PAGE:
        tokens.append(('page',))
    elif code in (WINDOW, WINDOW2, OPEN):
        tokens.append(('win',))
    elif code == SPACE:
        tokens.append(('ch', ' '))
    elif code == CHOICE:
        tokens.append(('choice', d[i]))
    elif code == RETURN:
        tokens.append(('ret',))
    elif code == SMALL_MODE:
        small = True
    elif code == BIG_MODE:
        small = False
    elif code in JUMPS:
        # The target, and the test it makes, which identifies it.
        k = i + JUMPS[code]
        tokens.append(('jump', int.from_bytes(d[k:k + 2], 'little') - MODULE_BASE,
                       (code, d[i:k] + d[k + 2:i + CONTROL_ARGS[code]])))
    if code == OPEN:
        return i + 1 + d[i], small
    if code == CHOICE:
        return i + (4 if d[i + 1] & 0x80 else 2), small
    return i + CONTROL_ARGS[code], small


def chains(j):
    """Runs of Japanese messages, each [(start, end, tokens, glyphs)]."""
    out, last = [], -1
    for m in re.finditer(MESSAGE_STARTS, j):
        s = m.start()
        if s < last:
            continue
        chain = []
        while (r := parse_jp(j, s)) and r[2]:
            chain.append((s, *r))
            s = r[0]
        if chain:
            out.append(chain)
            last = s
    return out


def windows(tokens, offsets=None):
    """Captions and windows: [speaker, [[line, ...] page, ...]]; given the
    tokens' offsets, also each window's [set of its glyphs' offsets, ...] by page."""
    caps, wins, cur = [], [], None
    left = 0                    # answers still to come in a choice
    for k, tok in enumerate(tokens):
        kind = tok[0]
        at = offsets[k] if offsets else None
        if left:
            answers = cur[1][0]
            if kind == 'ch':
                answers[-1] += tok[1]
                cur[2][0].add(at)
                continue
            if kind == 'nl':
                if answers[-1].strip() and left > 1:
                    left -= 1
                    answers.append('')
                elif answers[-1].strip():
                    left, cur = 0, None
                continue
            left, cur = 0, None
        if kind == 'choice':
            cur = [CHOICE_SPEAKER, [['']], [set()]]
            wins.append(cur)
            left = tok[1]
            continue
        if kind == 'cap':
            caps.append(tok[1].strip())
        elif kind == 'spk':
            cur = [tok[1].strip(), [['']], [set()]]
            wins.append(cur)
        elif kind == 'win':
            if cur is None or any(line.strip() for page in cur[1] for line in page):
                cur = None
        elif kind == 'page' and cur:
            cur[1].append([''])
            cur[2].append(set())
        elif kind == 'nl' and cur:
            cur[1][-1].append('')
        elif kind == 'ch':
            if cur is None:
                cur = ['', [['']], [set()]]
                wins.append(cur)
            cur[1][-1][-1] += tok[1]
            cur[2][-1].add(at)
    out, where = [], []
    for spk, pages, places in wins:
        kept = [(p, w) for p, w in zip(([WHITESPACE_RE.sub(' ', line).strip(' 　') for line in page]
                                        for page in pages), places) if any(p)]
        if kept:
            out.append((spk, [[line for line in p if line] for p, _ in kept]))
            where.append([w for _, w in kept])
    return (caps, out, where) if offsets else (caps, out)


def render(pages, as_html):
    if as_html:
        return '<br/><br/>'.join('<br/>'.join(html.escape(line, quote=False) for line in page)
                                 for page in pages)
    text = ''
    for line in (line for page in pages for line in page):
        # A hyphen ending an English line joins it to the next.
        text += line if not text or text.endswith('-') else ' ' + line
    return WHITESPACE_RE.sub(' ', text).strip()


def choice(pages, as_html):
    """A choice's answers, listed."""
    answers = [line for page in pages for line in page]
    if not as_html:
        return ' / '.join(answers)
    return CHOICE_HTML.format(''.join(f'<div>{html.escape(a, quote=False)}</div>' for a in answers)) \
        if answers else ''


def real_dialogue(wins, glyphs):
    """Whether an unpaired Japanese message is dialogue, not stray bytes."""
    text = ''.join(line for _, pages in wins for page in pages for line in page)
    kana = len(KANA_RE.findall(text))
    return glyphs >= 4 and kana >= max(2, len(text) // 4) and \
        kana + len(KANJI_RE.findall(text)) >= len(text) // 2


def english_like(tokens):
    """Whether English tokens read as English, not stray bytes."""
    words = WORD_RE.findall(''.join(tok[1] if tok[0] == 'ch' else f' {tok[1]} ' if tok[0] in ('spk', 'cap')
                                    else ' ' for tok in tokens))
    good = sum(len(w) for w in words if GOOD_WORD_RE.fullmatch(w))
    return good >= 0.8 * sum(len(w) for w in words)


def flatten(wins):
    """A message's windows as one: later speakers inline."""
    first = wins[0][0]
    pages = []
    for spk, ps in wins:
        if spk == CHOICE_SPEAKER:
            ps = [[' / '.join(line for page in ps for line in page)]]
        if spk == CHOICE_SPEAKER and first != CHOICE_SPEAKER:
            ps = [[f'{CHOICE_NAMES[0]}: {ps[0][0]}']]
        elif spk != first and spk:
            ps = [[f'{spk}: {ps[0][0]}'] + ps[0][1:]] + ps[1:]
        pages += ps
    return first, pages


def message_rows(jw, ew, stats, where):
    """(jp speaker, jp pages, en speaker, en pages, offsets of its Japanese
    glyphs) rows of a message; `where` is windows()'s offsets of jw."""
    def union(sets):
        return set().union(*sets)
    if not ew or not jw:
        stats['one-language messages'] += bool(jw or ew)
        return [(spk, pages, '', [], union(w)) for (spk, pages), w in zip(jw, where)] + \
            [('', [], spk, pages, set()) for spk, pages in ew]
    if len(jw) == len(ew) and all(bool(a[0]) == bool(b[0]) for a, b in zip(jw, ew)):
        rows = []
        for (js, jp), (es, ep), w in zip(jw, ew, where):
            if len(jp) == len(ep):
                rows += [(js, [a], es, [b], c) for a, b, c in zip(jp, ep, w)]
            else:
                stats['windows whose pages differ'] += 1
                rows.append((js, jp, es, ep, union(w)))
        return rows
    # Where the windows differ, the stretches between choices are paired on
    # their own, if both languages have as many choices.
    jc = [i for i, (spk, _) in enumerate(jw) if spk == CHOICE_SPEAKER]
    ec = [i for i, (spk, _) in enumerate(ew) if spk == CHOICE_SPEAKER]
    if jc and len(jc) == len(ec):
        rows = []
        for (j0, j1), (e0, e1) in zip(zip([-1] + jc, jc + [len(jw)]), zip([-1] + ec, ec + [len(ew)])):
            if jw[j0 + 1:j1] or ew[e0 + 1:e1]:
                rows += message_rows(jw[j0 + 1:j1], ew[e0 + 1:e1], stats, where[j0 + 1:j1])
            if j1 < len(jw):
                rows.append((CHOICE_SPEAKER, jw[j1][1], CHOICE_SPEAKER, ew[e1][1], union(where[j1])))
        return rows
    stats['messages whose windows differ'] += 1
    return [(*flatten(jw), *flatten(ew), union(union(w) for w in where))]


def jumps(tokens):
    """A message's jump targets by test."""
    out = collections.defaultdict(list)
    for tok in tokens:
        if tok[0] == 'jump':
            out[tok[2]].append(tok[1])
    return out


def pair_module(j, e, dte, stats):
    """Rows and captions of a module, in Japanese order."""
    chs = chains(j)
    spans = sorted((c[0][0], c[-1][1]) for c in chs)
    starts = [a for a, _ in spans]
    jp = {s: (end, tokens, glyphs) for chain in chs for s, end, tokens, glyphs in chain}
    en, how, cache, skip = {}, {}, {}, set()

    def in_text(p):
        k = bisect.bisect_right(starts, p) - 1
        return k >= 0 and p < spans[k][1]

    def english(t):
        """The English message at t, if it is one."""
        if t not in cache:
            r = parse_en(e, t, dte) if 0 <= t < len(e) else None
            cache[t] = r if r and english_like(r[1]) and any(
                tok[0] in ('spk', 'cap') or tok[0] == 'ch' and tok[1].strip() for tok in r[1]) else None
        return cache[t]

    def speakers(tokens):
        return sum(tok[0] == 'spk' for tok in tokens)

    def after(t):
        """Where the English message after the one at t starts, past any filler."""
        end = english(t)[0]
        if filler := FILLER_RE.match(e, end):
            stop = e.find(b'\x20\x00', filler.end())
            tail = e[filler.end():stop]
            if 0 <= stop and len(tail) <= FILLER_TAIL and e[end - 2 - len(tail):end - 2] == tail:
                return stop + 2
        return end

    def pair(s, t, method, check=False):
        r = english(t)
        if s in en or t in en.values() or not r:
            return False
        if check and speakers(jp[s][1]) != speakers(r[1]):
            return False
        en[s], how[s] = t, method
        return True

    # The code's pointers to a message point to its English at the same place.
    pointed = set()
    for s in jp:
        word = (MODULE_BASE + s).to_bytes(2, 'little')
        for m in re.finditer(re.escape(word), j):
            p = m.start()
            if not (in_text(p) or in_text(p + 1)):
                pointed.add(s)
                if pair(s, int.from_bytes(e[p:p + 2], 'little') - MODULE_BASE, 'pointer'):
                    break
    # Then the messages' own jumps, and the next message in a chain; last, a
    # chain's first message at its own place.
    while True:
        found = False
        for s in sorted(en):
            jt, et = jumps(jp[s][1]), jumps(english(en[s])[1])
            for key, targets in jt.items():
                if len(targets) == len(et.get(key, ())):
                    for a, b in zip(targets, et[key]):
                        if a in jp:
                            found |= pair(a, b, 'jump')
        for chain in chs:
            for (a, *_), (b, *_) in zip(chain, chain[1:]):
                if a in en and b not in en:
                    found |= pair(b, after(en[a]), 'order', check=True)
        if not found:
            for chain in chs:
                s = chain[0][0]
                if s not in en and e[s] == 0x20:
                    found |= pair(s, s, 'place', check=True)
        if not found:
            break

    # The English splits a few long messages in two: the second follows the
    # first and nothing else points at it.
    etokens = {s: english(t)[1] for s, t in en.items()}
    taken = set(en.values())
    for s, t in sorted(en.items()):
        want = [bool(spk) for spk, _ in windows(jp[s][1])[1]]
        end, more, ends = after(t), etokens[s], []
        while len(windows(more)[1]) < len(want) and end not in taken and (r := english(end)):
            more = more + [('win',)] + r[1]
            ends.append(end)
            end = after(end)
        if ends and [bool(spk) for spk, _ in windows(more)[1]] == want:
            etokens[s] = more
            taken.update(ends)
    # The opening's text is in the Japanese ROM in English too, just before
    # the Japanese; the translation left both alone.
    for chain in chs:
        for (a, *_), (b, *_) in zip(chain, chain[1:]):
            if a not in en and b not in en and (r := parse_jp(j, a, latin=True)) and english_like(r[1]):
                etokens[b] = r[1]
                how[b] = 'opening'
                skip.add(a)

    rows, caps = [], []
    for scene, chain in enumerate(chs):
        for s, end, tokens, glyphs in chain:
            if s in skip:
                continue
            offsets = []
            parse_jp(j, s, offsets=offsets)
            jcaps, jw, where = windows(tokens, offsets)
            ecaps, ew = windows(etokens[s]) if s in etokens else ([], [])
            if s in etokens:
                stats[f'paired by {how[s]}'] += 1
            elif not jw:
                continue
            elif not real_dialogue(jw, glyphs):
                stats['dropped (not dialogue)'] += 1
                continue
            stats['messages'] += 1
            if len(jcaps) == len(ecaps):
                caps += zip(jcaps, ecaps)
            else:
                caps += [(c, '') for c in jcaps]
            for r in message_rows(jw, ew, stats, where):
                rows.append((scene, *r, s))
    english_tests = {s: answer_tests(tokens) for s, tokens in etokens.items()}
    return rows, caps, branch_tags(j, rows, english_tests, pointed, stats)


def answer_tests(tokens):
    """The answers a message's 1C jumps test, for each of its choices: [set]."""
    out = []
    for tok in tokens:
        if tok[0] == 'choice':
            out.append(set())
        elif tok[0] == 'jump' and out and tok[2][0] == ANSWER_TEST and tok[2][1][:2] == ANSWER:
            out[-1].add(tok[2][1][2])
    return out


def branch_tags(j, rows, english_tests, pointed, stats):
    """{row index: (Choice row index, [answer indexes])} of a module's rows
    that follow some of a menu's answers; `pointed` are the messages the code
    points at."""
    cache = {}

    def parsed(s):
        """(tokens, offsets) of the message (or its rest) at s, or None."""
        if s not in cache:
            offsets = []
            r = parse_jp(j, s, offsets=offsets) if 0 <= s < len(j) else None
            cache[s] = (r[1], offsets) if r else None
        return cache[s]

    def reach(starts, lo=-1, hi=-1, to_choice=False):
        """Offsets of the glyphs paths from starts show, until they end, go
        back into lo..hi (the menu's message up to the choice) or, with
        `to_choice`, reach a choice."""
        seen, out, todo = set(), set(), list(starts)
        while todo:
            s = todo.pop()
            if s in seen or not (p := parsed(s)):
                continue
            seen.add(s)
            choice = None       # [answers, those tested so far, past the answers] of a choice
            for tok, at in zip(*p):
                if lo <= at <= hi or tok[0] == 'ret' or to_choice and tok[0] == 'choice':
                    break
                if choice and tok[0] not in ('ch', 'nl'):
                    choice[2] = True
                if tok[0] == 'ch':
                    out.add(at)
                    if choice and choice[2]:
                        choice = None
                elif tok[0] == 'choice':
                    choice = [tok[1], set(), False]
                elif tok[0] == 'jump' and tok[2][0] != CALL:
                    todo.append(tok[1])
                    if tok[2][0] == GOTO:
                        break
                    if choice and tok[2][0] == ANSWER_TEST and tok[2][1][:2] == ANSWER:
                        choice[1].add(tok[2][1][2])
                        if choice[1] >= set(range(choice[0])):
                            break       # every answer has gone
        return out

    menus = {}     # Choice row index -> {answer: offsets reached}
    for ci, row in enumerate(rows):
        if row[1] != CHOICE_SPEAKER or not row[5]:
            continue
        stats['branch menus'] += 1
        s = row[6]
        tokens, offsets = parsed(s)
        first, last = min(row[5]), max(row[5])
        k = max(i for i, (tok, at) in enumerate(zip(tokens, offsets)) if tok[0] == 'choice' and at < first)
        n, choice_at = tokens[k][1], offsets[k]
        answers = [line for page in row[2] for line in page]
        i = offsets.index(last) + 1
        tests, other = {}, False
        while i < len(tokens) and tokens[i][0] in ('jump', 'nl', 'spk', 'win', 'page'):
            tok = tokens[i]
            if tok[0] == 'jump':
                if tok[2][0] == ANSWER_TEST and tok[2][1][:2] == ANSWER:
                    tests.setdefault(tok[2][1][2], tok[1])
                else:
                    other = True
            i += 1
        untested = [a for a in range(n) if a not in tests]
        english = english_tests.get(s)
        nth = sum(tok[0] == 'choice' for tok in tokens[:k])
        if not tests or other or len(untested) > 1 or len(answers) != n or set(tests) - set(range(n)):
            stats['branch menus left untagged (tests)'] += 1
            continue
        if english is not None and (nth >= len(english) or english[nth] != set(tests)):
            stats['branch disagreements'] += 1
            continue
        starts = dict(tests)
        if untested:
            if i >= len(tokens):
                stats['branch menus left untagged (tests)'] += 1
                continue
            starts[untested[0]] = offsets[i]
        menus[ci] = {a: reach([t], s, choice_at) for a, t in starts.items()}

    claims = collections.defaultdict(list)
    for ci, paths in menus.items():
        n = len(paths)
        for ri in range(ci + 1, len(rows)):
            glyphs = rows[ri][5]
            if not glyphs or rows[ri][1] == CHOICE_SPEAKER:
                continue
            by = {frozenset(a for a, got in paths.items() if at in got) for at in glyphs}
            if len(by) == 1 and 0 < len(answers := next(iter(by))) < n:
                claims[ri].append((ci, sorted(answers)))
            elif len(by) > 1 and any(len(a) < n for a in by) and any(by):
                stats['branch rows spanning answers'] += 1

    def inside(ci, outer):
        """Whether menu ci's answers are on one of menu outer's paths."""
        return rows[ci][5] <= set().union(*menus[outer].values())

    shown = reach(pointed, to_choice=True)
    out = {}
    for ri, found in claims.items():
        inner = [c for c in found if all(c[0] == o[0] or inside(c[0], o[0]) for o in found)]
        glyphs = rows[ri][5]
        if len(inner) != 1 or any(c != inner[0][0] and not inside(inner[0][0], c) and
                                  glyphs & set().union(*paths.values()) for c, paths in menus.items()):
            stats['branch rows several menus lead to'] += 1
        elif glyphs & shown:
            stats['branch rows the code shows without the menu'] += 1
        else:
            out[ri] = inner[0]
    return out


def sql(s):
    return "'" + str(s).replace("'", "''") + "'"


# --- Main -------------------------------------------------------------------

def main():
    err = sys.stderr
    started = time.time()
    jp, en = load_rom()
    dte = en[DTE_TABLE:DTE_TABLE + 2 * (0x100 - DTE_FIRST)]
    stats = collections.Counter()
    rows, places, speakers = [], {}, collections.Counter()
    for fname, j, e in modules(jp, en):
        stats['modules'] += 1
        mod_rows, caps, tags = pair_module(j, e, dte, stats)
        row = 0
        for k, (scene, js, jpages, es, epages, _glyphs, _s) in enumerate(mod_rows):
            row += 1
            branch = (None, None, None)
            if k in tags:
                ci, idx = tags[k]
                labels = [[html.escape(a, quote=False) for page in mod_rows[ci][p] for a in page] for p in (4, 2)]
                branch = (f'{ci + 1}:{",".join(map(str, idx))}',
                          *(' / '.join(ans[i] for i in idx) if ans else None for ans in labels))
                stats['branch rows'] += 1
            if CHOICE_SPEAKER in (js, es):
                stats['choices'] += 1
                stats['answers'] += max(sum(map(len, jpages)), sum(map(len, epages)))
                es, js = CHOICE_NAMES
                rows.append((GAME_ID, fname, scene, row, es, choice(epages, False), choice(epages, True),
                             js, choice(jpages, False), choice(jpages, True), '', '', *branch))
            else:
                rows.append((GAME_ID, fname, scene, row, es, render(epages, False), render(epages, True),
                             js, render(jpages, False), render(jpages, True), '', '', *branch))
            speakers[(es, js)] += 1
        if row:
            stats['files'] += 1
        # Captions also title shops and questions; a place is the rest.
        named = [c for c in caps if c[0] and c[1] and not NOT_PLACE_RE.search(c[0])]
        if named:
            counts = collections.Counter(named)
            places[fname] = max(named, key=lambda c: (counts[c], -named.index(c)))

    cols = ('game_id, fname, scene, row, eng_chr_name, eng_search_text, eng_html_text, '
            'jpn_chr_name, jpn_search_text, jpn_html_text, op_name, pc_icon_html, '
            'branch_key, eng_branch_text, jpn_branch_text')

    def value(v):
        return 'null' if v is None else sql(v)

    out = [f'delete from script where game_id = {GAME_ID};\n']
    for r in rows:
        stats['no English'] += not r[5]
        stats['no Japanese'] += not r[8]
        stats['no speaker'] += not (r[4] or r[7])
        stats['leftover markup'] += bool(re.search(r'[\x00-\x1f□]|\[[0-9a-f]+\]', r[5] + r[8]))
        out.append(f'insert into script ({cols}) values\n({",".join(value(v) for v in r)});\n')
    Path('ys5.sql').write_text(''.join(out), encoding='utf-8')
    place_sql = [f'delete from file where game_id = {GAME_ID};\n']
    for fname, (jpn, eng) in sorted(places.items()):
        place_sql.append('insert into file (game_id, fname, place_name_eng, place_name_jpn) values\n'
                         f'({sql(GAME_ID)},{sql(fname)},{sql(eng)},{sql(jpn)});\n')
    Path('ys5-places.sql').write_text(''.join(place_sql), encoding='utf-8')
    Path('ys5-game.sql').write_text(
        'insert into game (id, title_eng, title_jpn_roman, title_jpn) values\n'
        f'({sql(GAME_ID)},{",".join(sql(v) for v in GAME_ROW)})\n'
        'on conflict (id) do update set\n'
        '  title_eng = excluded.title_eng,\n'
        '  title_jpn_roman = excluded.title_jpn_roman,\n'
        '  title_jpn = excluded.title_jpn;\n', encoding='utf-8')

    print(f'{stats["modules"]} modules, {stats["messages"]} messages ({stats["paired by pointer"]} '
          f'paired by pointer, {stats["paired by jump"]} by jump, {stats["paired by order"]} by order, '
          f'{stats["paired by place"]} by place, '
          f'{stats["one-language messages"]} '
          f'Japanese only, {stats["dropped (not dialogue)"]} false hits dropped); {len(rows)} rows in '
          f'{stats["files"]} files; {len(places)} place rows', file=err)
    print(f'rows with no English: {stats["no English"]}; no Japanese: {stats["no Japanese"]}; '
          f'no speaker: {stats["no speaker"]}; one row per window (pages differ): '
          f'{stats["windows whose pages differ"]}; per message (windows differ): '
          f'{stats["messages whose windows differ"]}; leftover markup: {stats["leftover markup"]}',
          file=err)
    print(f'choices: {stats["choices"]} rows, {stats["answers"]} answers', file=err)
    print(f'branches: {stats["branch rows"]} rows tagged; of {stats["branch menus"]} menus, '
          f'{stats["branch menus left untagged (tests)"]} left untagged (other tests, several untested '
          f'answers), {stats["branch disagreements"]} English/Japanese disagreements; left untagged: '
          f'{stats["branch rows spanning answers"]} rows spanning answers, '
          f'{stats["branch rows several menus lead to"]} rows several menus lead to, '
          f'{stats["branch rows the code shows without the menu"]} the code shows without the menu', file=err)
    print('top speakers: ' + ', '.join(f'{e or "-"}/{j or "-"} {n}' for (e, j), n in speakers.most_common(12)),
          file=err)
    print(f'{time.time() - started:.1f}s', file=err)


if __name__ == '__main__':
    sys.stdout.reconfigure(encoding='utf-8')
    sys.stderr.reconfigure(encoding='utf-8')
    main()
