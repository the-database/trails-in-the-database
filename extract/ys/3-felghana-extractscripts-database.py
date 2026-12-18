"""Extract Ys: The Oath in Felghana (game 3) dialogue into felghana.sql.

Felghana retells Ys III, so it is game 3. Its data is in the NNI archives of
the Steam install, unpacked with Kyuuhachi's nani.py (see README.md) into
`YSF_DATA` (default ~/Documents/programming/Falcom/data/ysf). Unlike Origin,
`data/` (from data.ni) is English and `data_us/` (from data_us.ni) is
Japanese.

Scripts are `map/<area>/<map>/*.xso` in the XSR format the Origin extractor
describes, an older version of it: a call's argument types are there only
when the low four bits of its second byte are set, which they never are, so
no argument is marked as a string. There is no function list either.
Dialogue is function 0x51 (Origin's Window_Msg): character slot, face, name
(a string index, or -1 for the character's own name) and text (a string
index). A slot is an entry of `misc/castinfo.dat` (512-byte entries from
0x10, the name at +16, in each language); 0 is narration. Each Japanese
script has the English one's path. In ten, the English rewrites some
branches; there the scripts are paired block by block (split at jumps), and
a block with a different number of lines in each language gives rows in one
language each rather than mismatched pairs.

Text: `\\n` breaks lines; `<voice:..>`, `<narration:..>` (voice clips),
`<color:..>` and `<scale:..>` are dropped. English writes the player's name,
a setting that defaults to "Adol Christin", as `\\x1` (first name), `\\x2`
(surname) and `\\x3` (both), filled in with the default. Japanese ruby is
`base<ruby:x,n>reading<endruby>`; n is 0 or 2 whatever the base, so the base
is taken to be the kanji before the tag. A choice is 0x54 (Origin's
Menu_Init), a 0x55 (Menu_Add: text, label) per answer, then 0x56
(Menu_Select: title), which shows it; it is one row, spoken by CHOICE_NAME,
its title (when it has one) then its answers (CHOICE_HTML), where 0x56 is; the developers' menus
(DEV_MENU_RE: s_1112's chapter and event select, a boss skip, a test of
Berhardt's scene) are left out. Item messages are other
functions and are left out, and so are the "Bug. Report map/chara
name." lines that stand in for dialogue a scene shouldn't reach and the test
maps' notices (`s_test*`: cheat keys, a bonus battle). Scripts only in
Japanese (test maps, a few cut scenes) have nothing to pair with.

Places are the map names in `map/scenelist.sl` (a u32 count at 4, then
232-byte entries: the map folder at +4, its name at +84). They are the
developers' names ("Town Road", "Quarry 1-2"), translated.

The face argument (-1 for none) picks the portrait: an animation of the
speaker's `ani/f_<digits of the cast code>.aia` in data_us.ni (f_200 for
CAST_C200, Elena). `ys-portraits.py felghana` converts those to
`itp/3/f_<digits>_<face>.webp`; run it first, in the same directory, and
pc_icon_html names the ones it wrote.

Writes felghana.sql, felghana-places.sql and felghana-game.sql to the
current directory.
"""

import collections
import difflib
import os
import re
import struct
import sys
from pathlib import Path

GAME_ID = 3
GAME_ROW = ('Ys: The Oath in Felghana', 'Ys: Felghana no Chikai', 'イース -フェルガナの誓い-')

ROOT = Path(os.environ.get('YSF_DATA', Path.home() / 'Documents' / 'programming' / 'Falcom' / 'data' / 'ysf'))
EN_ROOT, JP_ROOT = ROOT / 'data', ROOT / 'data_us'
ENC = 'cp932'

CLASS_CALL = 2
CODE_START = 0x24
WINDOW_MSG = 0x51
MENU_INIT, MENU_ADD, MENU_SELECT = 0x54, 0x55, 0x56
NARRATION_SLOT = 0
MENU_SLOT = 'MENU'                  # the speaker slot of a choice's row
DEV_MENU_RE = re.compile(r'^s_1112_|_bossdebug$|_belhart_test$')
CHOICE_NAME = ('Choice', '選択肢')    # a choice row's speaker, English and Japanese
CHOICE_HTML = '<div class="choices">{}</div>'
CHOICE_TITLE_HTML = '<div class="choices-title">{}</div>'

# The player's name in English text (the setting's default).
NAME_CODES = {'\\x1': 'Adol', '\\x2': 'Christin', '\\x3': 'Adol Christin'}
# The Japanese cast table leaves Dogi's name in English.
JP_NAME_FIXES = {'Dogi': 'ドギ'}

# Test maps: a cheat-key notice and a bonus battle's messages.
SKIP_FOLDER_RE = re.compile(r'^s_test')

# Fallback lines for states a scene shouldn't be in.
BUG_LINE_RE = re.compile(r'^\*?Bug\. ')

# Private-use marks for ruby until a line is rendered.
RUBY_OPEN, RUBY_SEP, RUBY_CLOSE = '', '', ''
RUBY_TAG_RE = re.compile(r'([\u3400-\u9fff々〆ヶ]+)<ruby:-?\d+,\d+>(.*?)<endruby>')
RUBY_MARK_RE = re.compile(f'{RUBY_OPEN}(.*?){RUBY_SEP}(.*?){RUBY_CLOSE}')
TAG_RE = re.compile(r'<[^>]*>')
CAST_CODE_RE = re.compile(r'^CAST_([A-Z])(\d{3})$')
PORTRAIT_DIR = Path('itp') / str(GAME_ID)
PORTRAIT_HTML = '<img class="itp-ys" width="160" height="160" src="itp/{game}/{name}.webp?v=2"/>'
# Cast codes whose face file isn't named after their digits (none here).
FACE_FILES = {}
WHITESPACE_RE = re.compile(r'\s+')

SCENE_ENTRY, SCENE_DIR, SCENE_NAME = 232, 4, 84


# --- Scripts ----------------------------------------------------------------

def disassemble(path):
    """([(offset, function index or None, args)], strings) of an .xso file.
    Only calls have a function index."""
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
        if cls == CLASS_CALL and nargs and lo & 0xf:
            p += 4                      # argument types
        args = list(struct.unpack_from(f'<{nargs}i', data, p))
        p += 4 * nargs
        out.append((start, (hi << 4) | (lo >> 4) if cls == CLASS_CALL else None, args))
    if p != code_end:
        raise ValueError(f'{path}: code does not end on an instruction')
    return out, strings


def blocks(path, menus=True):
    """The script split at its jumps and other non-calls, as
    [(signature, messages)]: the block's other calls and how it ends, and its
    dialogue as (slot, name or None, text, face); a choice is (MENU_SLOT,
    title or None, (answers), -1)."""
    code, strings = disassemble(path)

    def string(i):
        return strings[i] if 0 <= i < len(strings) else None

    out, calls, msgs, answers = [], [], [], []
    for _, func, args in code:
        if func == WINDOW_MSG and len(args) == 4 and string(args[3]) is not None:
            msgs.append((args[0], string(args[2]) if args[2] != -1 else None, string(args[3]),
                         args[1]))
        elif func is not None:
            if func == MENU_INIT:
                answers = []
            elif func == MENU_ADD and args and string(args[0]) is not None:
                answers.append(string(args[0]))
            elif func == MENU_SELECT:
                if menus and answers:
                    msgs.append((MENU_SLOT, string(args[0]) if args else None, tuple(answers),
                                 -1))
                answers = []
            calls.append((func, tuple(args)))
        else:
            out.append(((tuple(calls), len(args)), msgs))
            calls, msgs = [], []
    out.append(((tuple(calls), None), msgs))
    return out


def pair_messages(en_path, jp_path, menus=True):
    """[(English message or None, Japanese message or None)]."""
    en, jp = blocks(en_path, menus), blocks(jp_path, menus)
    if [len(m) for _, m in en] == [len(m) for _, m in jp]:
        return [p for (_, e), (_, j) in zip(en, jp) for p in zip(e, j)]
    out = []
    matcher = difflib.SequenceMatcher(None, [s for s, _ in en], [s for s, _ in jp], autojunk=False)
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        e = [m for _, ms in en[i1:i2] for m in ms]
        j = [m for _, ms in jp[j1:j2] for m in ms]
        if tag == 'equal':
            for (_, em), (_, jm) in zip(en[i1:i2], jp[j1:j2]):
                if len(em) == len(jm):
                    out += zip(em, jm)
                else:
                    out += [(m, None) for m in em] + [(None, m) for m in jm]
        elif len(e) == len(j):
            out += zip(e, j)
        else:
            out += [(m, None) for m in e] + [(None, m) for m in j]
    return out


def ruby_marks(text):
    """Ruby tags to marks around the kanji before each."""
    return RUBY_TAG_RE.sub(lambda m: RUBY_OPEN + m.group(1) + RUBY_SEP
                           + m.group(2).replace(' ', '') + RUBY_CLOSE, text)


def clean_lines(text):
    for code, name in NAME_CODES.items():
        text = text.replace(code, name)
    text = TAG_RE.sub('', ruby_marks(text))
    lines = [line.strip(' 　') for line in text.split('\\n')]
    return [line for line in lines if line]


def render(lines, html):
    if html:
        return RUBY_MARK_RE.sub(r'<ruby>\1<rt>\2</rt></ruby>', '<br/>'.join(lines))
    return WHITESPACE_RE.sub(' ', RUBY_MARK_RE.sub(r'\1', ' '.join(lines))).strip()


def choice_html(answers, title=''):
    """A choice's HTML: its title (when it has one), then its answers."""
    if not answers:
        return ''
    head = CHOICE_TITLE_HTML.format(title) if title else ''
    return CHOICE_HTML.format(head + ''.join(f'<div>{x}</div>' for x in answers))


def choice_search(answers, title=''):
    """A choice's search text: its title, then its answers, ' / ' between them."""
    def plain(x):
        return WHITESPACE_RE.sub(' ', re.sub(r'<rt>.*?</rt>|<[^>]*>', ' ', x)).strip()
    text = ' / '.join(plain(a) for a in answers)
    return f'{plain(title)} {text}' if title and answers else text


# --- Cast and places --------------------------------------------------------

def cast_names(root):
    """Names of castinfo.dat's entries ('' for unnamed ones)."""
    data = (root / 'misc' / 'castinfo.dat').read_bytes()
    n, = struct.unpack_from('<I', data, 12)
    names = []
    for i in range(n):
        entry = data[16 + i * 512:16 + (i + 1) * 512]
        names.append(entry[16:80].split(b'\0')[0].decode(ENC, 'replace').strip())
    return names


def cast_codes(root):
    """Codes of castinfo.dat's entries (CAST_C200)."""
    data = (root / 'misc' / 'castinfo.dat').read_bytes()
    n, = struct.unpack_from('<I', data, 12)
    size = 512
    return [data[16 + i * size:16 + i * size + 16].split(b'\0')[0].decode(ENC, 'replace')
            for i in range(n)]


def scene_names(root):
    """Map folder name (s_0100) -> its name in scenelist.sl."""
    data = (root / 'map' / 'scenelist.sl').read_bytes()
    n, = struct.unpack_from('<I', data, 4)
    out = {}
    for i in range(n):
        entry = data[8 + i * SCENE_ENTRY:8 + (i + 1) * SCENE_ENTRY]
        folder = entry[SCENE_DIR:SCENE_NAME].split(b'\0')[0].decode(ENC, 'replace')
        name = entry[SCENE_NAME:].split(b'\0')[0].decode(ENC, 'replace').strip()
        out[folder.rstrip('\\').split('\\')[-1]] = name
    return out


# --- Output -----------------------------------------------------------------

def sql(s):
    return "'" + str(s).replace("'", "''") + "'"


def main():
    err = sys.stderr
    names = {'en': cast_names(EN_ROOT),
             'ja': [JP_NAME_FIXES.get(n, n) for n in cast_names(JP_ROOT)]}
    scenes = {'en': scene_names(EN_ROOT), 'ja': scene_names(JP_ROOT)}

    def cast_name(slot, lang):
        return names[lang][slot] if 0 <= slot < len(names[lang]) else ''

    codes = cast_codes(JP_ROOT)
    if not PORTRAIT_DIR.is_dir():
        print(f'no {PORTRAIT_DIR}: run ys-portraits.py felghana here first for portraits', file=err)

    def portrait(slot, face):
        m = CAST_CODE_RE.match(codes[slot]) if 0 <= slot < len(codes) else None
        if not m or face < 0:
            return ''
        name = f'f_{FACE_FILES.get(m.group(1) + m.group(2), m.group(2))}_{face:02d}'
        if not (PORTRAIT_DIR / f'{name}.webp').exists():
            no_image[name] += 1
            return ''
        return PORTRAIT_HTML.format(game=GAME_ID, name=name)

    stats = collections.Counter()
    unknown = collections.Counter()
    no_image = collections.Counter()
    seen_content = set()
    rows, places = [], {}
    for en_path in sorted((EN_ROOT / 'map').rglob('*.xso')):
        rel = en_path.relative_to(EN_ROOT)
        if SKIP_FOLDER_RE.match(en_path.parent.name):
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
        folder = en_path.parent.name
        fname = f'{folder}_{en_path.stem}'
        row = 0
        for e, j in pair_messages(en_path, jp_path, not DEV_MENU_RE.search(fname)):
            if (e or j)[0] == MENU_SLOT:
                en_lines = [render(clean_lines(a), True) for a in e[2]] if e else []
                jp_lines = [render(clean_lines(a), True) for a in j[2]] if j else []
                en_lines, jp_lines = [x for x in en_lines if x], [x for x in jp_lines if x]
                en_title = render(clean_lines(e[1]), True) if e and e[1] else ''
                jp_title = render(clean_lines(j[1]), True) if j and j[1] else ''
                stats['titles'] += bool(en_title or jp_title)
                if not en_lines and not jp_lines:
                    continue
                if not e or not j:
                    stats['one-language rows'] += 1
                row += 1
                stats['choices'] += 1
                stats['answers'] += len(en_lines or jp_lines)
                rows.append((GAME_ID, fname, 1, row, CHOICE_NAME[0],
                             choice_search(en_lines, en_title), choice_html(en_lines, en_title),
                             CHOICE_NAME[1], choice_search(jp_lines, jp_title),
                             choice_html(jp_lines, jp_title), '', ''))
                continue
            en_lines = clean_lines(e[2]) if e else []
            jp_lines = clean_lines(j[2]) if j else []
            if not en_lines and not jp_lines:
                continue
            if BUG_LINE_RE.match(en_lines[0] if en_lines else ''):
                stats['bug lines'] += 1
                continue
            if not e or not j:
                stats['one-language rows'] += 1
            slot, en_name, jp_name = (e or j)[0], e and e[1], j and j[1]
            icon = ''
            if slot == NARRATION_SLOT and not (en_name or jp_name):
                eng = jpn = ''
            else:
                icon = portrait(slot, (j or e)[3])
                eng = en_name.strip() if en_name else cast_name(slot, 'en')
                jpn = jp_name.strip() if jp_name else cast_name(slot, 'ja')
                if not eng or not jpn:
                    unknown[slot] += 1
            row += 1
            rows.append((GAME_ID, fname, 1, row, eng, render(en_lines, False),
                         render(en_lines, True), jpn, render(jp_lines, False),
                         render(jp_lines, True), '', icon))
        if row:
            stats['files'] += 1
            if scenes['en'].get(folder) and scenes['ja'].get(folder):
                places[fname] = (scenes['en'][folder], scenes['ja'][folder])

    cols = ('game_id, fname, scene, row, eng_chr_name, eng_search_text, eng_html_text, '
            'jpn_chr_name, jpn_search_text, jpn_html_text, op_name, pc_icon_html')
    out = [f'delete from script where game_id = {GAME_ID};\n']
    for r in rows:
        stats['no English'] += not r[5]
        stats['no Japanese'] += not r[8]
        stats['portraits'] += bool(r[11])
        stats['leftover markup'] += bool(re.search(r'[<>]|\\[nx]', r[5] + r[8]))
        out.append(f'insert into script ({cols}) values\n({",".join(sql(v) for v in r)});\n')
    Path('felghana.sql').write_text(''.join(out), encoding='utf-8')
    place_sql = [f'delete from file where game_id = {GAME_ID};\n']
    for fname, (eng, jpn) in sorted(places.items()):
        place_sql.append('insert into file (game_id, fname, place_name_eng, place_name_jpn) values\n'
                         f'({sql(GAME_ID)},{sql(fname)},{sql(eng)},{sql(jpn)});\n')
    Path('felghana-places.sql').write_text(''.join(place_sql), encoding='utf-8')
    Path('felghana-game.sql').write_text(
        'insert into game (id, title_eng, title_jpn_roman, title_jpn) values\n'
        f'({sql(GAME_ID)},{",".join(sql(v) for v in GAME_ROW)})\n'
        'on conflict (id) do update set\n'
        '  title_eng = excluded.title_eng,\n'
        '  title_jpn_roman = excluded.title_jpn_roman,\n'
        '  title_jpn = excluded.title_jpn;\n', encoding='utf-8')

    print(f'{len(rows)} rows in {stats["files"]} script files ({stats["duplicate files"]} '
          f'duplicate files skipped); '
          f'{len(places)} place rows', file=err)
    print(f'rows with no English: {stats["no English"]}; with no Japanese: '
          f'{stats["no Japanese"]} (one-language rows: {stats["one-language rows"]}); with leftover markup: '
          f'{stats["leftover markup"]}; bug lines dropped: {stats["bug lines"]}', file=err)
    print(f'choices: {stats["choices"]} ({stats["answers"]} answers, {stats["titles"]} with '
          f'a title)', file=err)
    print(f'rows with a portrait: {stats["portraits"]}; faces with no image: '
          f'{sum(no_image.values())} rows {no_image.most_common(10)}', file=err)
    print(f'unnamed speakers: {sum(unknown.values())} rows; top: {unknown.most_common(15)}',
          file=err)


if __name__ == '__main__':
    sys.stdout.reconfigure(encoding='utf-8')
    sys.stderr.reconfigure(encoding='utf-8')
    main()
