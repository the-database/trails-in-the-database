"""Extract Ys SEVEN (game 7) dialogue into ys7.sql.

It reads the Steam install directly (`YS7_DIR`, default the Steam folder);
nothing needs unpacking. Both languages are there:

  - `lang/<en|ja>/text/*.dbin`: tables, "BINL". A 0x30-byte trailer at the
    last "BINL" holds, from +0x14, u32 row count, row size, column table
    offset, column count and string pool offset. A column is 16 bytes (type,
    offset in the row, -1, 0); type 0x400 is an int, 0x405 a string (an
    offset into the pool, UTF-8, NUL-terminated). `script.dbin` is all the
    text: an id, then ten line columns. `mapdata.dbin` is map and NPC names,
    `pc.dbin` the party's names (0 Adol .. 9 Mustafa). Both languages have
    the same ids.
  - `script/*.bin`: compiled scripts, magic `YS7_SCP`, shared by the two
    languages; the format is Celceta's (see that extractor). Text is a
    string argument "@<id>": the row is the id less its last two digits, the
    column the last two. A text box is the columns it names, in which `\\n`
    also breaks lines (the languages break lines differently).
  - `map/<map>/<map>.arg`: the map's source. Its `NPC "handle" "@<id>"`
    lines name its characters (mapdata ids), and `[MAP_SET]` its place.

Dialogue is opcode 0x8040 (the character the box points at, then three
lines) and 0x8041 (floating text: inscriptions, voices; three ints, then
lines), which has no speaker. 0x803f sets the name shown for the boxes that
follow ('' restores the speakers' own names, ' ' shows none). A choice is
0x8035 (a new menu), 0x8036 (number, "@<id>" answer) per answer, some
inside if/else blocks, and 0x8037, which shows it; it is one row there,
spoken by "Choice" (選択肢), every answer listed (CHOICE_HTML). Yes/no
prompts, 0x8039 and 0x80d6 (an int, the "@<id>" question, ...), are rows
too, the question as the title: their answers are the game's own (YES_NO),
not in the script. Item and system messages (0x8007) are left out, as in
the other extractors.

The speaker is, in order: the name 0x803f set; the face a box opens with,
`#<character><expression>F`, for the party (characters 1-9 are pc.dbin's)
and, when the box points at no one known, for the main characters (100 and
up, named after the character their boxes point at most); the character the
box points at, named by the script's map, else by the map in the function's
name (mp1206_talk_..), else for named characters (Tear) by any map. Boxes
pointing at Adol or no one without a face are narration.

The face code's five digits also name the box's portrait,
`visual/f_<digits>.itp`; `ys-portraits.py ys7` converts those to
`itp/7/f_<digits>.webp`, which pc_icon_html names. Boxes without a code
have none, as in the game.

A file is a script (`mp_1206`), its scenes the script's functions; its place
is the map's. The ending's narration is in rows 700000000 and up that no
script names; it is one more file, `ending`.

Writes ys7.sql, ys7-places.sql and ys7-game.sql to the current directory.
"""

import collections
import os
import re
import struct
import sys
from pathlib import Path

GAME_ID = 7
GAME_ROW = ('Ys SEVEN', 'Ys SEVEN', 'イース・セブン')

ROOT = Path(os.environ.get('YS7_DIR', r'C:\Program Files (x86)\Steam\steamapps\common\Ys SEVEN'))
LANGS = ('ja', 'en')
ENC = 'cp932'

OP_TALK, OP_FLOAT, OP_SET_NAME = 0x8040, 0x8041, 0x803f
OP_MENU, OP_CHOICE, OP_SHOW_MENU = 0x8035, 0x8036, 0x8037
CHOICE = 0              # the handle of a choice's row
CHOICE_HTML = '<div class="choices">{}</div>'
CHOICE_TITLE_HTML = '<div class="choices-title">{}</div>'
CHOICE_NAMES = ('Choice', '選択肢')
OP_YES_NO = (0x8039, 0x80d6)
YES_NO = {'en': ('Yes', 'No'), 'ja': ('はい', 'いいえ')}
ARG_INT, ARG_FLOAT, ARG_STR, ARG_EXPR = 0x82dd, 0x82de, 0x82df, 0x82e0
COL_INT, COL_STR = 0x400, 0x405

NARRATION = {'UNDEF', 'ADOL', 'PLAYER1'}
# Party handles -> pc.dbin ids (the face codes 1-9 are the same ids).
PARTY = {'ADOL': 0, 'DOGI': 1, 'AISHA': 2, 'GEIS': 3, 'KRSHE': 4, 'MISHERA': 5,
         'ERK': 6, 'SIGROON': 7, 'MUSTAFA': 9}
PARTY_FACES = range(1, 10)
ENDING_FIRST = 700000000
ENDING = 'ending'
GENERIC_HANDLE_RE = re.compile(r'^(ev)?c\d+[a-z]?$')
REF_RE = re.compile(r'^@(\d+)$')
FACE_RE = re.compile(r'#(\d{3})\d{2}F')
FACE_CODE_RE = re.compile(r'#(\d{5})F')
PORTRAIT_HTML = '<img class="itp-ys" width="160" height="160" src="itp/{game}/f_{face}.webp?v=2"/>'
FUNC_MAP_RE = re.compile(r'^mp(\d{4})_')
ARG_NPC_RE = re.compile(r'^\s*NPC\s+"([^"]+)"\s+"@(\d+)"')
ARG_PLACE_RE = re.compile(r'\[MAP_SET\][^\[]*?^\s*"@(\d+)"', re.M | re.S)

# Text codes: #<n>F face, #<n>C colour, #<n>W wait, #<n>S size, ... A
# reading is `base#<n>Rreading#R`, base being the kanji just before it.
RUBY_RE = re.compile(r'([\u3400-\u9fff々〆ヶ]+)#\d+R([^#]*)#R')
CODE_RE = re.compile(r'#-?\d*[A-Za-z]')
RUBY_OPEN, RUBY_SEP, RUBY_CLOSE = '\x01', '\x02', '\x03'
RUBY_MARK_RE = re.compile(r'\x01([^\x01-\x03]*)\x02([^\x01-\x03]*)\x03')
WHITESPACE_RE = re.compile(r'\s+')
SPLIT_WORD_RE = re.compile(r'([A-Za-z]+)-$')
WORD_RE = re.compile(r"[A-Za-z]+")


# --- Tables -----------------------------------------------------------------

def read_dbin(path):
    """[[id, value, ...]] of a BINL table."""
    data = path.read_bytes()
    t = data.rfind(b'BINL')
    nrows, rowsize, coltab, ncols, pool = struct.unpack_from('<5I', data, t + 0x14)
    cols = [struct.unpack_from('<II', data, coltab + 16 * i) for i in range(ncols)]
    rows = []
    for r in range(nrows):
        row = []
        for kind, off in cols:
            v, = struct.unpack_from('<I', data, r * rowsize + off)
            if kind == COL_STR:
                v = data[pool + v:data.index(b'\0', pool + v)].decode('utf-8', 'replace')
            row.append(v)
        rows.append(row)
    return rows


def load_texts(lang):
    base = ROOT / 'lang' / lang / 'text'
    script = {r[0]: r[1:] for r in read_dbin(base / 'script.dbin')}
    mapdata = {r[0]: r[1] for r in read_dbin(base / 'mapdata.dbin')}
    pc = {r[0]: r[1] for r in read_dbin(base / 'pc.dbin')}
    return script, mapdata, pc


def text_of(script, ref):
    row = script.get(ref - ref % 100)
    return row[ref % 100] if row and ref % 100 < len(row) else ''


# --- Scripts ----------------------------------------------------------------

def functions(data):
    """[(name, offset, size)] of a YS7_SCP file."""
    n, = struct.unpack_from('<I', data, 0x14)
    out = []
    for i in range(n):
        h = 0x18 + i * 40
        name = data[h:h + 32].split(b'\0')[0].decode(ENC)
        size, off = struct.unpack_from('<II', data, h + 32)
        out.append((name, off, size))
    return out


def commands(data, off, size):
    """[(opcode, [args])] of one function body."""
    p, end = off, off + size
    out = []
    while p < end:
        tag, = struct.unpack_from('<H', data, p)
        p += 2
        if tag == ARG_INT:
            out[-1][1].append(struct.unpack_from('<i', data, p)[0])
            p += 4
        elif tag == ARG_FLOAT:
            out[-1][1].append(struct.unpack_from('<f', data, p)[0])
            p += 4
        elif tag in (ARG_STR, ARG_EXPR):
            n, = struct.unpack_from('<I', data, p)
            raw = data[p + 4:p + 4 + n]
            out[-1][1].append(raw.decode(ENC, 'replace') if tag == ARG_STR else None)
            p += 4 + n
        else:
            out.append((tag, []))
    return out


def refs(args):
    return [int(m.group(1)) for a in args if isinstance(a, str) for m in [REF_RE.match(a)] if m]


def parse_script(path):
    """Boxes of one script as (scene, function, handle or None, [refs],
    name ref or None, or '' for none shown). A choice's handle is CHOICE, its
    refs the answers (None for a yes/no prompt) and its name the title's."""
    data = path.read_bytes()
    out = []
    for scene, (name, off, size) in enumerate(functions(data)):
        override = None
        answers = None
        for op, args in commands(data, off, size):
            if op == OP_MENU:
                answers = []
            elif op == OP_CHOICE:
                answers = (answers or []) + refs(args)
            elif op == OP_SHOW_MENU and answers:
                out.append((scene, name, CHOICE, answers, None))
                answers = None
            elif op in OP_YES_NO and refs(args):
                out.append((scene, name, CHOICE, None, refs(args)))
            elif op == OP_SET_NAME:
                r = refs(args)
                override = r[0] if r else None
            elif op == OP_TALK and args and isinstance(args[0], str):
                out.append((scene, name, args[0], refs(args[1:]), override))
            elif op == OP_FLOAT:
                out.append((scene, name, None, refs(args), None))
    return out


def map_args():
    """({map: {handle: mapdata id}}, {map: place mapdata id})."""
    chars, places = {}, {}
    for p in sorted((ROOT / 'map').glob('*/*.arg')):
        text = p.read_bytes().decode(ENC, 'replace')
        chars[p.stem] = {}
        for line in text.splitlines():
            m = ARG_NPC_RE.match(line)
            if m:
                chars[p.stem].setdefault(m.group(1), int(m.group(2)))
        m = ARG_PLACE_RE.search(text)
        if m:
            places[p.stem] = int(m.group(1))
    return chars, places


# --- Text -------------------------------------------------------------------

def clean_line(s):
    def park(m):
        base, reading = m.group(1), m.group(2).strip(' \u3000')
        if not reading.strip('・'):
            return base
        return RUBY_OPEN + base + RUBY_SEP + reading + RUBY_CLOSE
    return CODE_RE.sub('', RUBY_RE.sub(park, s)).strip(' \u3000')


def box_lines(script, box_refs):
    raw = '\n'.join(text_of(script, r) for r in box_refs)
    return [x for x in (clean_line(line) for line in raw.split('\n')) if x]


def face(script, box_refs):
    m = FACE_RE.search(''.join(text_of(script, r) for r in box_refs))
    return int(m.group(1)) if m else None


def portrait(script, box_refs):
    """The box's pc_icon_html: its face's portrait, if there is one."""
    m = FACE_CODE_RE.search(''.join(text_of(script, r) for r in box_refs))
    if m and (ROOT / 'visual' / f'f_{m.group(1)}.itp').exists():
        return PORTRAIT_HTML.format(game=GAME_ID, face=m.group(1))
    return ''


def join_search(lines, words):
    """One line of search text, rejoining a word split across lines when the
    whole word occurs elsewhere (`enthu-` `siasm`)."""
    out = ''
    for line in lines:
        m = SPLIT_WORD_RE.search(out)
        first = WORD_RE.match(line)
        if m and first:
            whole = (m.group(1) + first.group(0)).lower()
            out = out[:-1] + line if whole in words else out + line
        else:
            out = (out + ' ' + line) if out else line
    return out


def render_choice(title, answers, html):
    """A choice's html (CHOICE_HTML) or search text: the title, if any, then
    the answers."""
    title = render(title, html) if title else ''
    answers = [render([a], html) for a in answers]
    if html:
        return CHOICE_HTML.format((CHOICE_TITLE_HTML.format(title) if title else '')
                                  + ''.join(f'<div>{a}</div>' for a in answers))
    return (title + ' ' if title else '') + ' / '.join(answers)


def render(lines, html, words=None):
    if html:
        text = RUBY_MARK_RE.sub(r'<ruby>\1<rt>\2</rt></ruby>', '<br/>'.join(lines))
    else:
        text = join_search(lines, words) if words is not None else ' '.join(lines)
        text = WHITESPACE_RE.sub(' ', RUBY_MARK_RE.sub(r'\1', text))
    for ch in (RUBY_OPEN, RUBY_SEP, RUBY_CLOSE):
        text = text.replace(ch, '')
    return text.strip()


def sql(s):
    return "'" + str(s).replace("'", "''") + "'"


# --- Main -------------------------------------------------------------------

def main():
    err = sys.stderr
    texts = {lang: load_texts(lang) for lang in LANGS}
    chars, places = map_args()
    stems = sorted(p.stem for p in (ROOT / 'script').glob('*.bin')
                   if p.read_bytes()[:8] == b'YS7_SCP\0')
    scripts = {s: parse_script(ROOT / 'script' / f'{s}.bin') for s in stems}

    # A named character's mapdata id in any map.
    anywhere = collections.defaultdict(collections.Counter)
    for m in chars.values():
        for handle, ref in m.items():
            anywhere[handle][ref] += 1

    def handle_ref(handle, stem, func):
        for m in (stem, 'mp_' + FUNC_MAP_RE.match(func).group(1) if FUNC_MAP_RE.match(func) else None):
            if m and handle in chars.get(m, {}):
                return chars[m][handle]
        if not GENERIC_HANDLE_RE.match(handle) and handle in anywhere:
            return anywhere[handle].most_common(1)[0][0]
        return None

    # Main characters' faces: the character their boxes point at most.
    face_votes = collections.defaultdict(collections.Counter)
    for stem, boxes in scripts.items():
        for _, func, handle, box_refs, _ in boxes:
            if handle == CHOICE:
                continue
            f = face(texts['ja'][0], box_refs)
            if f is not None and f not in PARTY_FACES and handle:
                ref = handle_ref(handle, stem, func)
                if ref is not None:
                    face_votes[f][ref] += 1
    face_ref = {f: c.most_common(1)[0][0] for f, c in face_votes.items()}

    def speaker(stem, func, handle, box_refs, override, lang):
        script, mapdata, pc = texts[lang]
        if handle is None:
            return ''
        if override is not None:
            name = text_of(script, override)
            if name != '':
                return clean_line(name)
        f = face(texts['ja'][0], box_refs)
        if f in PARTY_FACES:
            return pc.get(f, '')
        upper = handle.upper()
        if upper in PARTY and upper not in NARRATION:
            return pc[PARTY[upper]]
        ref = handle_ref(handle, stem, func)
        if ref is not None and mapdata.get(ref):
            return mapdata[ref].strip(' \u3000')
        if f is not None and f in face_ref:
            return mapdata.get(face_ref[f], '').strip(' \u3000')
        return ''

    # English words, to tell split words from compounds.
    words = set()
    for row in texts['en'][0].values():
        for col in row:
            if isinstance(col, str):
                words.update(w.lower() for w in WORD_RE.findall(col))

    stats = collections.Counter()
    unknown = collections.Counter()
    used = set()
    rows = []
    for stem in stems:
        row = 0
        for scene, func, handle, box_refs, override in scripts[stem]:
            if handle == CHOICE:
                used.update(r - r % 100 for r in (box_refs or []) + (override or []))
                choice = {}
                for lang in ('en', 'ja'):
                    script = texts[lang][0]
                    title = box_lines(script, override) if override else []
                    answers = (YES_NO[lang] if box_refs is None else
                               [x for x in (' '.join(box_lines(script, [r])) for r in box_refs) if x])
                    choice[lang] = (title, answers) if title or box_refs is not None else ([], [])
                if any(a for _, a in choice.values()):
                    row += 1
                    rows.append((GAME_ID, stem, scene, row, CHOICE_NAMES[0],
                                 render_choice(*choice['en'], False),
                                 render_choice(*choice['en'], True), CHOICE_NAMES[1],
                                 render_choice(*choice['ja'], False),
                                 render_choice(*choice['ja'], True), '', ''))
                continue
            used.update(r - r % 100 for r in box_refs)
            en_lines = box_lines(texts['en'][0], box_refs)
            jp_lines = box_lines(texts['ja'][0], box_refs)
            if not en_lines and not jp_lines:
                continue
            eng = speaker(stem, func, handle, box_refs, override, 'en')
            jpn = speaker(stem, func, handle, box_refs, override, 'ja')
            named = override is not None and text_of(texts['ja'][0], override) != ''
            if handle is not None and handle.upper() not in NARRATION and not named and not (eng and jpn):
                unknown[handle] += 1
            icon = portrait(texts['ja'][0], box_refs) if handle is not None else ''
            row += 1
            rows.append((GAME_ID, stem, scene, row, eng, render(en_lines, False, words),
                         render(en_lines, True), jpn, render(jp_lines, False),
                         render(jp_lines, True), '', icon))
        stats['files'] += bool(row)

    # The ending's narration, which no script names.
    row = 0
    for rid in sorted(texts['ja'][0]):
        if rid < ENDING_FIRST or rid in used:
            continue
        box = [rid + c for c in range(len(texts['ja'][0][rid]))]
        en_lines, jp_lines = box_lines(texts['en'][0], box), box_lines(texts['ja'][0], box)
        if en_lines or jp_lines:
            row += 1
            rows.append((GAME_ID, ENDING, 0, row, '', render(en_lines, False, words),
                         render(en_lines, True), '', render(jp_lines, False),
                         render(jp_lines, True), '', ''))
    stats['files'] += bool(row)

    cols = ('game_id, fname, scene, row, eng_chr_name, eng_search_text, eng_html_text, '
            'jpn_chr_name, jpn_search_text, jpn_html_text, op_name, pc_icon_html')
    out = [f'delete from script where game_id = {GAME_ID};\n']
    for r in rows:
        stats['no English'] += not r[5]
        stats['no Japanese'] += not r[8]
        stats['no speaker'] += not r[4]
        stats['portraits'] += bool(r[11])
        stats['leftover codes'] += bool(re.search(r'#-?\d*[A-Za-z]|\\n', r[5] + r[8]))
        out.append(f'insert into script ({cols}) values\n({",".join(sql(v) for v in r)});\n')
    Path('ys7.sql').write_text(''.join(out), encoding='utf-8')

    place_sql = [f'delete from file where game_id = {GAME_ID};\n']
    for stem in sorted({r[1] for r in rows}):
        ref = places.get(stem)
        en, jp = (texts[lang][1].get(ref, '').strip(' \u3000') for lang in ('en', 'ja'))
        if ref and en and jp:
            place_sql.append('insert into file (game_id, fname, place_name_eng, place_name_jpn) values\n'
                             f'({sql(GAME_ID)},{sql(stem)},{sql(en)},{sql(jp)});\n')
    Path('ys7-places.sql').write_text(''.join(place_sql), encoding='utf-8')

    Path('ys7-game.sql').write_text(
        'insert into game (id, title_eng, title_jpn_roman, title_jpn) values\n'
        f'({sql(GAME_ID)},{",".join(sql(v) for v in GAME_ROW)})\n'
        'on conflict (id) do update set\n'
        '  title_eng = excluded.title_eng,\n'
        '  title_jpn_roman = excluded.title_jpn_roman,\n'
        '  title_jpn = excluded.title_jpn;\n', encoding='utf-8')

    print(f'{len(rows)} rows in {stats["files"]} files; {len(place_sql) - 1} place rows', file=err)
    print(f'rows with no English: {stats["no English"]}; with no Japanese: {stats["no Japanese"]}; '
          f'with no speaker: {stats["no speaker"]}; with leftover codes: {stats["leftover codes"]}',
          file=err)
    print(f'rows with a portrait: {stats["portraits"]}', file=err)
    print(f'unnamed speakers: {sum(unknown.values())} rows; top: {unknown.most_common(15)}', file=err)


if __name__ == '__main__':
    sys.stdout.reconfigure(encoding='utf-8')
    sys.stderr.reconfigure(encoding='utf-8')
    main()
