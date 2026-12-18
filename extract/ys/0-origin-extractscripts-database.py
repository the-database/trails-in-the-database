"""Extract Ys Origin (game 0, as it is set before Ys I) dialogue into
origin.sql.

Its data is in the NNI archives of the Steam install, unpacked with
Kyuuhachi's nani.py (see README.md) into `YSO_DATA` (default
~/Documents/programming/Falcom/data/yso): `data/` from data.ni (Japanese)
and `data_us/` from data_us.ni (English).

Scripts are `map/<area>/<map>/*.xso`, magic `XSR`: a u32 code length in
words at 0x1c and a string count at 0x20, the code from 0x24, then the
strings' offsets and the strings (Shift-JIS). An instruction is a byte with
its argument count, two bytes whose middle 12 bits are a function index
(into `misc/funclist.def`), and a class byte. Class 2 calls a function; when
it has arguments a type mask comes first, a nibble per argument (2 is a
string index, 1 a float). Class 6 jumps when false and class 3 always, to a
word offset from 0x24. The English archive holds only the scripts with text,
and each has a Japanese twin at the same path with the same instructions.

Dialogue is Window_Msg(character, face, name, text). The name is a string
index or -1, for the character's own name. Characters are slots: below 186 a
slot is that entry of `misc/castinfo.dat` (512-byte entries from 0x10, the
name at +16, in each language); higher slots get their cast member from
Chr_Locate(slot, cast, ...), which is always the same one. Slot 13 is the
protagonist being played: flag 150 is 1 for Yunica, 2 for Hugo and 3 for
Toal, and a script branches on it for each one's version of a scene; other
scripts are each protagonist's own (`_yunica`, `_hugo`, `_thor`). Slot 998
is whoever the talk script is for (`talkc220` -> CAST_C220). 0 is narration.

Text: `\\n` breaks lines, `<color:..>`, `<scale:..>` and `<roo>` (the Roo's
font) are dropped. Japanese Roo speech is a letter cipher, `<ext:12>` = a
.. `<ext:37>` = z, rendered as the letters. Roo speech (a `<roo>` message in
English, one with `<ext:..>` letters in Japanese) is drawn in the Roo font,
which the player can't read, so the site sets it in that font (made by
ys-roo-font.py) and shows the letters when it is clicked (ROO_HTML). A choice
is Menu_Init, a Menu_Add(text, label) per answer (Menu_AddSpShop in the
enhancement shop), then Menu_Select(title), which shows it; it is one row,
spoken by CHOICE_NAME, its title (when it has one) then its answers
(CHOICE_HTML), where Menu_Select is. The developers' menus (DEV_MENU_RE: the chapter select, the enemy
spawner, the talk debug) are left out, as are item messages and the system
notices of SKIP_FILE_RE's scripts.
Place names exist only in the English program, so there are none.

Window_Msg's face argument (-1 for none) picks the portrait: an animation
of the speaker's `ani/f_<digits of the cast code>.aia` (f_800 for
CAST_M800). `ys-portraits.py origin` converts those to
`itp/0/f_<digits>_<face>.webp`; run it first, in the same directory, and
pc_icon_html names the ones it wrote.

Writes origin.sql, origin-places.sql (no rows) and origin-game.sql to the
current directory.
"""

import collections
import os
import re
import struct
import sys
from pathlib import Path

GAME_ID = 0
GAME_ROW = ('Ys Origin', 'Ys Origin', 'イース・オリジン')

ROOT = Path(os.environ.get('YSO_DATA', Path.home() / 'Documents' / 'programming' / 'Falcom' / 'data' / 'yso'))
JP_ROOT, EN_ROOT = ROOT / 'data', ROOT / 'data_us'
ENC = 'cp932'

CLASS_CALL, CLASS_JUMP_FALSE = 2, 6
CODE_START = 0x24
PLAYER_SLOT, TALK_SLOT, NARRATION_SLOT = 13, 998, 0
PLAYER_FLAG = 150
PROTAGONISTS = {1: 166, 2: 167, 3: 168}            # flag 150 value -> cast
PROTAGONIST_FILES = {'yunica': 166, 'hugo': 167, 'thor': 168}
# Cast entries that are items, not people (they can't speak).
ITEM_CAST = range(157, 166)

# System notices, not dialogue: the enhancement shop, clear data and unlocks,
# save prompts, ability tutorials.
SKIP_FILE_RE = re.compile(r'^(grow|clear_event|save|get_dash|get_2stepjump)')

# Developers' menus: the test map's chapter and battle select (s_0100), the
# enemy spawner (s_9010), a boss test (s_9113), the talk debug, an unused
# early enhancement shop (s_hidden0) and an SP bonus switch (s_0000).
DEV_MENU_RE = re.compile(r'^(s_0000|s_0100|s_9010|s_9113|s_hidden0)_|_talkdebug')
MENU_SLOT = 'MENU'                  # the speaker slot of a choice's row
CHOICE_NAME = ('Choice', '選択肢')    # a choice row's speaker, English and Japanese
CHOICE_HTML = '<div class="choices">{}</div>'
CHOICE_TITLE_HTML = '<div class="choices-title">{}</div>'

TAG_RE = re.compile(r'<[^>]*>')
EXT_RE = re.compile(r'<ext:(\d+)>')
WHITESPACE_RE = re.compile(r'\s+')
ROO_HTML = '<span class="roo roo-runes" role="button" tabindex="0" title="Roo speech: click to read">{}</span>'
TALK_FILE_RE = re.compile(r'^talk([cm]\d{3})')
CAST_CODE_RE = re.compile(r'^CAST_[A-Z](\d{3})$')
PORTRAIT_DIR = Path('itp') / str(GAME_ID)
PORTRAIT_HTML = '<img class="itp-ys" width="160" height="160" src="itp/{game}/{name}.webp?v=2"/>'


# --- Scripts ----------------------------------------------------------------

def functions_list():
    lines = (JP_ROOT / 'misc' / 'funclist.def').read_bytes().decode(ENC, 'replace').splitlines()
    return [line.split('=')[0] for line in lines]


FUNCS = []


def disassemble(path):
    """[(offset, name or class, args)] of an .xso file; string arguments
    are decoded."""
    data = path.read_bytes()
    if data[:4] != b'XSR\0':
        raise ValueError(f'{path}: not an XSR file')
    nwords, nstr = struct.unpack_from('<II', data, 0x1c)
    code_end = CODE_START + nwords * 4
    offsets = struct.unpack_from(f'<{nstr}I', data, code_end)
    base = code_end + nstr * 4
    strings = [data[base + o:data.index(b'\0', base + o)].decode(ENC, 'replace') for o in offsets]
    out, p = [], CODE_START
    while p < code_end:
        start = p
        nargs, lo, hi, cls = data[p], data[p + 1], data[p + 2], data[p + 3]
        p += 4
        mask = 0
        if cls == CLASS_CALL and nargs:
            mask, = struct.unpack_from('<I', data, p)
            p += 4
        args = list(struct.unpack_from(f'<{nargs}i', data, p))
        p += 4 * nargs
        if cls == CLASS_CALL:
            index = (hi << 4) | (lo >> 4)
            args = [strings[v] if (mask >> (4 * k)) & 0xf == 2 and 0 <= v < len(strings) else v
                    for k, v in enumerate(args)]
            out.append((start, FUNCS[index] if index < len(FUNCS) else index, args))
        else:
            out.append((start, cls, args))
    if p != code_end:
        raise ValueError(f'{path}: code does not end on an instruction')
    return out


def protagonist_regions(code):
    """[(start, end, cast)]: code run only for one protagonist."""
    out = []
    for (_, name, args), nxt in zip(code, code[1:]):
        if (name == 'Flag_IsEqualInt' and args[:1] == [PLAYER_FLAG]
                and nxt[1] == CLASS_JUMP_FALSE and args[1] in PROTAGONISTS):
            out.append((nxt[0], CODE_START + nxt[2][0] * 4, PROTAGONISTS[args[1]]))
    return out


def messages(path, menus=True):
    """Window_Msg calls as (offset, slot, name or None, text, face), and
    (with menus) each Menu_Select as (offset, MENU_SLOT, title or None, [answers], -1)."""
    out, answers = [], []
    for offset, name, args in disassemble(path):
        if name == 'Window_Msg' and len(args) == 4 and isinstance(args[3], str):
            out.append((offset, args[0], args[2] if isinstance(args[2], str) else None, args[3],
                        args[1]))
        elif name == 'Menu_Init':
            answers = []
        elif name in ('Menu_Add', 'Menu_AddSpShop') and args and isinstance(args[0], str):
            answers.append(args[0])
        elif name == 'Menu_Select':
            if menus and answers:
                title = args[0] if args and isinstance(args[0], str) else None
                out.append((offset, MENU_SLOT, title, list(answers), -1))
            answers = []
    return out


def choice_lines(answers):
    return [' '.join(lines) for lines in map(clean_lines, answers) if lines]


def choice_html(answers, title=''):
    """A choice's HTML: its title (when it has one), then its answers."""
    head = CHOICE_TITLE_HTML.format(title) if title else ''
    return CHOICE_HTML.format(head + ''.join(f'<div>{x}</div>' for x in answers))


def choice_search(answers, title=''):
    """A choice's search text: its title, then its answers, ' / ' between them."""
    text = ' / '.join(answers)
    return f'{title} {text}' if title else text


def is_roo(text):
    return '<roo>' in text or bool(EXT_RE.search(text))


def roo_html(lines, roo):
    return '<br/>'.join(ROO_HTML.format(line) if roo else line for line in lines)


def clean_lines(text):
    text = EXT_RE.sub(lambda m: chr(ord('a') + int(m.group(1)) - 12)
                      if 12 <= int(m.group(1)) <= 37 else '', text)
    text = TAG_RE.sub('', text)
    lines = [line.strip(' 　') for line in text.split('\\n')]
    return [line for line in lines if line]


def align(en, jp):
    """Pair two message lists on their speaker slots (LCS)."""
    n, m = len(en), len(jp)
    dp = [[0] * (m + 1) for _ in range(n + 1)]
    for i in range(n):
        for j in range(m):
            dp[i + 1][j + 1] = (dp[i][j] + 1 if en[i][1] == jp[j][1]
                                else max(dp[i + 1][j], dp[i][j + 1]))
    out, i, j = [], n, m
    while i and j:
        if en[i - 1][1] == jp[j - 1][1]:
            out.append((en[i - 1], jp[j - 1]))
            i, j = i - 1, j - 1
        elif dp[i - 1][j] >= dp[i][j - 1]:
            out.append((en[i - 1], None))
            i -= 1
        else:
            out.append((None, jp[j - 1]))
            j -= 1
    out += [(en[k], None) for k in range(i - 1, -1, -1)]
    out += [(None, jp[k]) for k in range(j - 1, -1, -1)]
    return out[::-1]


# --- Cast -------------------------------------------------------------------

def cast_table(root):
    """[(code, name)] of castinfo.dat."""
    data = (root / 'misc' / 'castinfo.dat').read_bytes()
    n, = struct.unpack_from('<I', data, 12)
    out = []
    for i in range(n):
        entry = data[16 + i * 512:16 + (i + 1) * 512]
        code = entry[:16].split(b'\0')[0].decode(ENC, 'replace')
        name = entry[16:48].split(b'\0')[0].decode(ENC, 'replace').strip()
        out.append((code, name))
    return out


def slot_casts(script_paths):
    """slot -> cast member, from every Chr_Locate."""
    seen = collections.defaultdict(collections.Counter)
    for path in script_paths:
        try:
            code = disassemble(path)
        except (ValueError, struct.error):
            # Two scripts with no text don't parse; they place no one.
            continue
        for _, name, args in code:
            if name == 'Chr_Locate' and len(args) >= 2:
                seen[args[0]][args[1]] += 1
    return {slot: c.most_common(1)[0][0] for slot, c in seen.items()}


# --- Output -----------------------------------------------------------------

def sql(s):
    return "'" + str(s).replace("'", "''") + "'"


def main():
    global FUNCS
    FUNCS = functions_list()
    err = sys.stderr
    casts = {'en': cast_table(EN_ROOT), 'ja': cast_table(JP_ROOT)}
    codes = {code: i for i, (code, _) in enumerate(casts['en'])}
    slots = slot_casts(sorted((JP_ROOT / 'map').rglob('*.xso')))

    def cast_name(cast, lang):
        if cast is None or cast in ITEM_CAST or not 0 <= cast < len(casts[lang]):
            return ''
        code, name = casts[lang][cast]
        return '' if name.startswith('CAST_') else name

    def slot_cast(slot, stem, region_cast):
        if slot == PLAYER_SLOT:
            if region_cast is not None:
                return region_cast
            return next((c for k, c in PROTAGONIST_FILES.items() if k in stem), None)
        if slot == TALK_SLOT:
            m = TALK_FILE_RE.match(stem)
            return codes.get('CAST_' + m.group(1).upper()) if m else None
        if slot in slots:
            return slots[slot]
        return slot if slot < len(casts['en']) else None

    if not PORTRAIT_DIR.is_dir():
        print(f'no {PORTRAIT_DIR}: run ys-portraits.py origin here first for portraits', file=err)

    def portrait(cast, face):
        if cast is None or not isinstance(face, int) or face < 0:
            return ''
        m = CAST_CODE_RE.match(casts['ja'][cast][0]) if 0 <= cast < len(casts['ja']) else None
        if not m:
            return ''
        name = f'f_{m.group(1)}_{face:02d}'
        if not (PORTRAIT_DIR / f'{name}.webp').exists():
            no_image[name] += 1
            return ''
        return PORTRAIT_HTML.format(game=GAME_ID, name=name)

    stats = collections.Counter()
    unknown = collections.Counter()
    no_image = collections.Counter()
    seen_content = set()
    rows = []
    for en_path in sorted((EN_ROOT / 'map').rglob('*.xso')):
        rel = en_path.relative_to(EN_ROOT)
        if SKIP_FILE_RE.match(en_path.stem):
            continue
        jp_path = JP_ROOT / rel
        if not jp_path.exists():
            print(f'WARN {rel}: no Japanese script', file=err)
            continue
        content = en_path.read_bytes() + jp_path.read_bytes()
        if content in seen_content:
            stats['duplicate files'] += 1
            continue
        seen_content.add(content)
        stem = en_path.stem
        fname = f'{en_path.parent.name}_{stem}'
        menus = not DEV_MENU_RE.search(fname)
        en_m, jp_m = messages(en_path, menus), messages(jp_path, menus)
        regions = protagonist_regions(disassemble(jp_path))
        if [m[1] for m in en_m] == [m[1] for m in jp_m]:
            pairs = list(zip(en_m, jp_m))
        else:
            pairs = align(en_m, jp_m)
            stats['realigned files'] += 1
        row, scene, last_key = 0, 0, object()
        for e, j in pairs:
            if e is None or j is None:
                stats['unpaired'] += 1
                continue
            choice = j[1] == MENU_SLOT
            if choice:
                en_lines, jp_lines = choice_lines(e[3]), choice_lines(j[3])
                en_title = ' '.join(clean_lines(e[2])) if e[2] else ''
                jp_title = ' '.join(clean_lines(j[2])) if j[2] else ''
            else:
                en_lines, jp_lines = clean_lines(e[3]), clean_lines(j[3])
            if not en_lines and not jp_lines:
                continue
            offset, slot = j[0], j[1]
            inside = [r for r in regions if r[0] <= offset < r[1]]
            region_cast = min(inside, key=lambda r: r[1] - r[0])[2] if inside else None
            if region_cast != last_key:
                scene += 1
                last_key = region_cast
            icon = ''
            if choice:
                row += 1
                stats['choices'] += 1
                stats['answers'] += len(en_lines)
                stats['choice titles'] += bool(en_title or jp_title)
                rows.append((GAME_ID, fname, scene, row, CHOICE_NAME[0],
                             choice_search(en_lines, en_title), choice_html(en_lines, en_title),
                             CHOICE_NAME[1], choice_search(jp_lines, jp_title),
                             choice_html(jp_lines, jp_title), '', ''))
                continue
            if slot == NARRATION_SLOT and e[2] is None:
                eng = jpn = ''
            else:
                cast = slot_cast(slot, stem, region_cast)
                icon = portrait(cast, j[4])
                eng = e[2].strip() if e[2] else cast_name(cast, 'en')
                jpn = j[2].strip() if j[2] else cast_name(cast, 'ja')
                if not eng or not jpn:
                    unknown[(slot, stem) if slot == PLAYER_SLOT else slot] += 1
            row += 1
            stats['roo lines'] += is_roo(e[3])
            rows.append((GAME_ID, fname, scene, row, eng, ' '.join(en_lines),
                         roo_html(en_lines, is_roo(e[3])), jpn, ' '.join(jp_lines),
                         roo_html(jp_lines, is_roo(j[3])), '', icon))
        stats['files'] += bool(row)

    cols = ('game_id, fname, scene, row, eng_chr_name, eng_search_text, eng_html_text, '
            'jpn_chr_name, jpn_search_text, jpn_html_text, op_name, pc_icon_html')
    out = [f'delete from script where game_id = {GAME_ID};\n']
    for r in rows:
        stats['no English'] += not r[5]
        stats['no Japanese'] += not r[8]
        stats['portraits'] += bool(r[11])
        stats['leftover markup'] += bool(re.search(r'[<>]|\\n', r[5] + r[8]))
        out.append(f'insert into script ({cols}) values\n({",".join(sql(v) for v in r)});\n')
    Path('origin.sql').write_text(''.join(out), encoding='utf-8')
    Path('origin-places.sql').write_text(f'delete from file where game_id = {GAME_ID};\n',
                                         encoding='utf-8')
    Path('origin-game.sql').write_text(
        'insert into game (id, title_eng, title_jpn_roman, title_jpn) values\n'
        f'({sql(GAME_ID)},{",".join(sql(v) for v in GAME_ROW)})\n'
        'on conflict (id) do update set\n'
        '  title_eng = excluded.title_eng,\n'
        '  title_jpn_roman = excluded.title_jpn_roman,\n'
        '  title_jpn = excluded.title_jpn;\n', encoding='utf-8')

    print(f'{len(rows)} rows in {stats["files"]} script files ({stats["duplicate files"]} '
          f'duplicate files skipped, {stats["realigned files"]} realigned)', file=err)
    print(f'rows with no English: {stats["no English"]}; with no Japanese: '
          f'{stats["no Japanese"]}; unpaired: {stats["unpaired"]}; with leftover markup: '
          f'{stats["leftover markup"]}', file=err)
    print(f'choices: {stats["choices"]} ({stats["answers"]} answers, {stats["choice titles"]} '
          f'with a title)', file=err)
    print(f'rows with a portrait: {stats["portraits"]}; faces with no image: '
          f'{sum(no_image.values())} rows {no_image.most_common(10)}', file=err)
    print(f'unnamed speakers: {sum(unknown.values())} rows; top: {unknown.most_common(15)}',
          file=err)


if __name__ == '__main__':
    sys.stdout.reconfigure(encoding='utf-8')
    sys.stderr.reconfigure(encoding='utf-8')
    main()
