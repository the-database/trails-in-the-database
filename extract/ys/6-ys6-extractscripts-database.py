"""Extract Ys VI: The Ark of Napishtim (game 6) dialogue into ys6.sql.

Ys VI runs on the engine of Felghana and Origin, and this is the Felghana
extractor with Ys VI's differences. Its data is in the NNI archives of the
Steam install (release/), unpacked with Kyuuhachi's nani.py (see README.md)
into `YS6_DATA` (default ~/Documents/programming/Falcom/data/ys6). As for
Origin, `data/` (from data.ni) is Japanese and `data_us/` (from data_us.ni)
English. Only `map/` and `misc/` are needed.

Scripts are `map/<area>/<map>/*.xso` in Felghana's XSR format (see the
Felghana extractor). Dialogue is function 0x51: character slot, face, name
(a string index, or -1 for the character's own name) and text (a string
index). A slot is an entry of `misc/castinfo.dat` (from 0x10, of the entry
size at 8 and the count at 12: 128 bytes here, the name at +16); 0 is
narration. Japanese writes Adol as アド and the half-width ﾉﾚ, read as アドル.
Each Japanese script has the English one's path; the English alone has
`warpin` scripts, which have no dialogue. Scripts are paired block by block
(split at jumps); where a block has a different number of lines in each
language, its lines are paired by speaker, and the rest get rows in one
language each. Unused copies of scripts (map s_4611, the hidden map's talk
scripts) were left in Japanese in the English archive and are skipped.

Text: `\\n` breaks lines; tags (`<color:..>` and the like) are dropped. Both
languages write the player's name, a setting that defaults to "Adol
Christin", as `\\x1` (first name), `\\x2` (surname) and `\\x3` (both),
filled in with the default; Japanese writes `\\x4` for the ・ in names
(トレス・マリス). Japanese ruby is handled as in Felghana. A choice is, as in
Felghana, 0x54, a 0x55 (text, label) per answer, then 0x56 (title), which
shows it; it is one row, spoken by CHOICE_NAME, its title (when it has one)
then its answers (CHOICE_HTML), where 0x56 is. The menus of map s_0551 (DEV_MENU_RE), the
developers' chapter select, enemy and boss tests and story-flag setups, are
left out (its prologue dialogue is kept). Item messages are other functions
and are left out.

Places are the map names in `map/scenelist.sl` (a u32 count at 4, then
232-byte entries: the map folder at +4, its name at +84).

The face argument (-1 for none) picks the portrait: an animation of the
speaker's `ani/f<digits of the cast code>.aia` in data.ni (f220 for
CAST_C220, Olha), except that the three speaking casts of the M (model)
series use their character's older C cast's face (FACE_FILES).
`ys-portraits.py ys6` converts those to `itp/6/f_<digits>_<face>.webp`; run
it first, in the same directory, and pc_icon_html names the ones it wrote.

Writes ys6.sql, ys6-places.sql and ys6-game.sql to the current directory.
"""

import collections
import difflib
import os
import re
import struct
import sys
from pathlib import Path

GAME_ID = 6
GAME_ROW = ('Ys VI: The Ark of Napishtim', 'Ys VI: Napishtim no Hako', 'イースVI -ナピシュテムの匣-')

ROOT = Path(os.environ.get('YS6_DATA', Path.home() / 'Documents' / 'programming' / 'Falcom' / 'data' / 'ys6'))
EN_ROOT, JP_ROOT = ROOT / 'data_us', ROOT / 'data'
ENC = 'cp932'

CLASS_CALL = 2
CODE_START = 0x24
WINDOW_MSG = 0x51
MENU_INIT, MENU_ADD, MENU_SELECT = 0x54, 0x55, 0x56
NARRATION_SLOT = 0
MENU_SLOT = 'MENU'                  # the speaker slot of a choice's row
DEV_MENU_RE = re.compile(r'^s_0551_')
CHOICE_NAME = ('Choice', '選択肢')    # a choice row's speaker, English and Japanese
CHOICE_HTML = '<div class="choices">{}</div>'
CHOICE_TITLE_HTML = '<div class="choices-title">{}</div>'

# The player's name (the setting's default), and the Japanese name separator.
NAME_CODES = {
    'en': {'\\x1': 'Adol', '\\x2': 'Christin', '\\x3': 'Adol Christin'},
    'ja': {'\\x1': 'アドル', '\\x2': 'クリスティン', '\\x3': 'アドル＝クリスティン', '\\x4': '・'},
}
# The Japanese cast table writes Adol's ル as half-width ﾉﾚ.
JP_NAME_FIXES = {'アドﾉﾚ': 'アドル'}
JAPANESE_RE = re.compile(r'[\u3040-\u30ff\u4e00-\u9fff]')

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
# Casts whose face file isn't named after their digits: Ernst, Gash and the
# Romun soldiers speak as M (model) casts but have the faces of their older C
# casts, 旧エルンスト (C230), 旧ガッシュ (C320) and 旧ロムン軍兵士 (C790).
FACE_FILES = {'M680': '230', 'M690': '320', 'M700': '790'}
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
    if len(en) == len(jp):
        return [p for (_, e), (_, j) in zip(en, jp)
                for p in (zip(e, j) if len(e) == len(j) else by_speaker(e, j))]
    out = []
    matcher = difflib.SequenceMatcher(None, [s for s, _ in en], [s for s, _ in jp], autojunk=False)
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        e = [m for _, ms in en[i1:i2] for m in ms]
        j = [m for _, ms in jp[j1:j2] for m in ms]
        if tag == 'equal':
            for (_, em), (_, jm) in zip(en[i1:i2], jp[j1:j2]):
                out += zip(em, jm) if len(em) == len(jm) else by_speaker(em, jm)
        elif len(e) == len(j):
            out += zip(e, j)
        else:
            out += by_speaker(e, j)
    return out


def by_speaker(en, jp):
    """Pair two message lists on their speaker slots; the rest go alone.
    The English sometimes repeats a line the Japanese has once; repeats go
    first if that evens the counts."""
    for side in (en, jp):
        unique = list({m[2]: m for m in side}.values())
        if len(unique) < len(side) and len(unique) == len(jp if side is en else en):
            seen, kept = set(), []
            for m in side:
                if m[2] not in seen:
                    seen.add(m[2])
                    kept.append(m)
            return list(zip(kept, jp)) if side is en else list(zip(en, kept))
    if len({m[0] for m in en + jp}) == 1:
        # One speaker: the extra lines are a branch the other language cut,
        # and in the scripts seen it comes first.
        n = min(len(en), len(jp))
        return ([(m, None) for m in en[:len(en) - n]] + [(None, m) for m in jp[:len(jp) - n]]
                + list(zip(en[len(en) - n:], jp[len(jp) - n:])))
    out = []
    matcher = difflib.SequenceMatcher(None, [m[0] for m in en], [m[0] for m in jp], autojunk=False)
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag == 'equal' or (tag == 'replace' and i2 - i1 == j2 - j1):
            out += zip(en[i1:i2], jp[j1:j2])
        else:
            out += [(m, None) for m in en[i1:i2]] + [(None, m) for m in jp[j1:j2]]
    return out


def ruby_marks(text):
    """Ruby tags to marks around the kanji before each."""
    return RUBY_TAG_RE.sub(lambda m: RUBY_OPEN + m.group(1) + RUBY_SEP
                           + m.group(2).replace(' ', '') + RUBY_CLOSE, text)


def clean_lines(text, lang):
    for code, name in NAME_CODES[lang].items():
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
    size, n = struct.unpack_from('<II', data, 8)
    names = []
    for i in range(n):
        entry = data[16 + i * size:16 + (i + 1) * size]
        names.append(entry[16:48].split(b'\0')[0].decode(ENC, 'replace').strip())
    return names


def cast_codes(root):
    """Codes of castinfo.dat's entries (CAST_C200)."""
    data = (root / 'misc' / 'castinfo.dat').read_bytes()
    size, n = struct.unpack_from('<II', data, 8)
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
        print(f'no {PORTRAIT_DIR}: run ys-portraits.py ys6 here first for portraits', file=err)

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
        row, file_rows, untranslated, choices = 0, [], 0, 0
        for e, j in pair_messages(en_path, jp_path, not DEV_MENU_RE.search(fname)):
            if (e or j)[0] == MENU_SLOT:
                en_lines = [render(clean_lines(a, 'en'), True) for a in e[2]] if e else []
                jp_lines = [render(clean_lines(a, 'ja'), True) for a in j[2]] if j else []
                en_lines, jp_lines = [x for x in en_lines if x], [x for x in jp_lines if x]
                en_title = render(clean_lines(e[1], 'en'), True) if e and e[1] else ''
                jp_title = render(clean_lines(j[1], 'ja'), True) if j and j[1] else ''
                if en_lines and JAPANESE_RE.search(' '.join(en_lines) + en_title):
                    stats['untranslated choices'] += 1
                    en_lines, en_title = [], ''
                stats['choice titles'] += bool(en_title or jp_title)
                if not en_lines and not jp_lines:
                    continue
                if not e or not j or not en_lines:
                    stats['one-language rows'] += 1
                row += 1
                choices += 1
                file_rows.append((GAME_ID, fname, 1, row, CHOICE_NAME[0],
                                  choice_search(en_lines, en_title), choice_html(en_lines, en_title),
                                  CHOICE_NAME[1], choice_search(jp_lines, jp_title),
                                  choice_html(jp_lines, jp_title), '', ''))
                continue
            en_lines = clean_lines(e[2], 'en') if e else []
            jp_lines = clean_lines(j[2], 'ja') if j else []
            if en_lines and JAPANESE_RE.search(' '.join(en_lines)):
                untranslated += 1
                en_lines = []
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
            file_rows.append((GAME_ID, fname, 1, row, eng, render(en_lines, False),
                              render(en_lines, True), jpn, render(jp_lines, False),
                              render(jp_lines, True), '', icon))
        # Unused copies of scripts (map s_4611, the hidden map) were never translated.
        if untranslated * 2 > row - choices:
            stats['untranslated scripts skipped'] += 1
            continue
        stats['untranslated English'] += untranslated
        stats['choices'] += choices
        rows += file_rows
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
    Path('ys6.sql').write_text(''.join(out), encoding='utf-8')
    place_sql = [f'delete from file where game_id = {GAME_ID};\n']
    for fname, (eng, jpn) in sorted(places.items()):
        place_sql.append('insert into file (game_id, fname, place_name_eng, place_name_jpn) values\n'
                         f'({sql(GAME_ID)},{sql(fname)},{sql(eng)},{sql(jpn)});\n')
    Path('ys6-places.sql').write_text(''.join(place_sql), encoding='utf-8')
    Path('ys6-game.sql').write_text(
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
          f'{stats["leftover markup"]}; bug lines dropped: {stats["bug lines"]}; '
          f'untranslated English rows: {stats["untranslated English"]}; untranslated scripts '
          f'skipped: {stats["untranslated scripts skipped"]}', file=err)
    print(f'choices: {stats["choices"]}, {stats["choice titles"]} with a title (untranslated, '
          f'English left out: {stats["untranslated choices"]})', file=err)
    print(f'rows with a portrait: {stats["portraits"]}; faces with no image: '
          f'{sum(no_image.values())} rows {no_image.most_common(10)}', file=err)
    print(f'unnamed speakers: {sum(unknown.values())} rows; top: {unknown.most_common(15)}',
          file=err)


if __name__ == '__main__':
    sys.stdout.reconfigure(encoding='utf-8')
    sys.stderr.reconfigure(encoding='utf-8')
    main()
