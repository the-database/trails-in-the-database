"""Extract Ys IX: Monstrum Nox (game 9) dialogue into ys9.sql.

It reads the Steam install directly (`YS9_DIR`, default the Steam folder);
nothing needs unpacking. Japanese is in the plain folders, English in the
`_en` ones (`script/` and `script_en/`, `text/` and `text_en/`, ...).

Scripts are `script/*.bin`, compiled, in Celceta's YS7_SCP format (see that
extractor) with three changes: strings are UTF-8; tag 0x2020 is a list of
lines (u32 count, u32 total length, count u32 offsets, then the lines, each
ended by 0x01); opcode 0x8086 is always followed by six bytes, which in a few
places are left over from the compiler (zeros, or source text in English);
and a bare 0x0000 tag follows the switch opcode 0x8083. Both languages have
the same functions, and the same dialogue commands in the same order.

Dialogue is opcode 0x8126 (character id, five numbers, lines) and 0x81ca
(a passer-by's remark: character id, line). 0x803f sets the name shown for
the boxes that follow ('' restores the speakers' own names, ' ' shows none)
and 0x8191 renames a character for the rest of the scene (the Monstrum: 白猫 /
White Cat). A choice is 0x8035 (a new menu), 0x8036 (condition, answer) per
answer and 0x8037, which shows it, or in cutscenes the answers between calls
(0x814f) of system:MayaImposeBegin and MayaImposeEnd, which shows them: one
row there, spoken by "Choice" (選択肢), every answer listed (CHOICE_HTML).
Yes/no prompts, 0x8039 and 0x80d2 (an int, the question, ...), are rows
too, the question as the title: their answers are the game's own (YES_NO),
not in the script. The menus of developer test functions that nothing calls
(DEBUG_MENU_FUNC_RE) are left out, as are notices and item messages (other
opcodes).

A character's name is, in order: the name 0x803f set; its 0x8191 name; none
for `UNDEF` (narration); the party's (`text/pc.tbl`); the name 0x81ce gives
it when the scripts create it; its name in `text/npcargtable*.csv`. `this` is
the character whose talk script is running, from the npcarg tables' script
references, else from the function name (`Talk_Parks2`,
`reaction_shoptalk_Rodrio`); the townsfolk's shared remarks
(`talk_town:act_message_talk`) have no one speaker. A character still
unknown (`LEADER`, whom the player controls) is taken from the line's voice
clip: `text/voice.csv` maps `#1234V` to `VOCHR_..`.

Text codes are Ys VIII's (see that extractor): `#nnnnV` voice, `#nR..#R`
readings over the n Shift-JIS bytes before, `\\p` page and `\\n` line breaks,
and `#<n><letter>` formatting, dropped.

Active Voice, the party's remarks in the field, is `actev/act*.tbb` (and
`actev_en/`): a "CCSVFILE" header (u16, u16, u32 columns, u32 rows, u32
size) and a FALCOM3 block of compressed data, which is a table of NUL-ended
cells: flag, character, face, voice, message, two timings. It is one more
file, `active_voice`.

Portraits: a box with a face opens with `#<face>F` (Japanese text; the
English has a few wrong), the image `visual/talkface/f_<face>.itp`. Most
boxes have none, so a speaker who has a face in some boxes keeps it in the
rest: the face most of their boxes with one use, by Japanese name. Everyone
else takes their notebook picture: `text{,_en}/name.csv` gives each name
(《白猫》, キリシャ) a label, and the picture is the character notebook's
`visual/topic/person/ps_<label>.itp`, else the quest notebook's
`visual/topic/quest/qs_<label>.itp`; a name with more than one is left out.
The party's Monstrum and everyday names share a label whose drawing is the
Monstrum, so it serves only the Monstrum name. A face of one form (the
Monstrum's, or the person's) is never put on a line whose Japanese or English
speaker is the other: the scripts pair such lines for both forms after the
reveal, and the pair would give away who is who in search results. Aliases
("赤の王", "白猫？", "???") get none. `ys-portraits.py ys9` converts the
images to `itp/9/<file>.webp` (and leaves out some quest pictures); run it
first, in the same directory, as pc_icon_html names only the images it wrote.

A file is a script (`mp1000`), its scenes the script's functions, its place
the map's minimap name in `text/mapname.csv` (`MN_T_MP1000` -> Balduq).
Developers' test scripts (`tes*`) are left out.

Writes ys9.sql, ys9-places.sql and ys9-game.sql to the current directory.
"""

import collections
import csv
import difflib
import html
import io
import os
import re
import struct
import sys
from pathlib import Path

GAME_ID = 9
GAME_ROW = ('Ys IX: Monstrum Nox', 'Ys IX -Monstrum Nox-', 'イースIX -Monstrum NOX-')

ROOT = Path(os.environ.get('YS9_DIR', r'C:\Program Files (x86)\Steam\steamapps\common\Ys IX Monstrum Nox'))
LANGS = ('ja', 'en')
DIRS = {'ja': '', 'en': '_en'}
ENC = 'utf-8'
RUBY_ENC = 'cp932'

OP_TALK, OP_REMARK, OP_SET_NAME, OP_RENAME, OP_CREATE = 0x8126, 0x81ca, 0x803f, 0x8191, 0x81ce
OP_FIXED6 = 0x8086
OP_MENU, OP_CHOICE, OP_SHOW_MENU = 0x8035, 0x8036, 0x8037
OP_CALL = 0x814f
IMPOSE_BEGIN, IMPOSE_END = 'system:MayaImposeBegin', 'system:MayaImposeEnd'
CHOICE = '\0choice'     # the character id of a choice's row
CHOICE_NAMES = ('Choice', '選択肢')
CHOICE_HTML = '<div class="choices">{}</div>'
CHOICE_TITLE_HTML = '<div class="choices-title">{}</div>'
OP_YES_NO = (0x8039, 0x80d2)
YES_NO = {'en': ('Yes', 'No'), 'ja': ('はい', 'いいえ')}
# talk_sub's Shop_Talk_test_<name>: copies of the shop menu no script calls.
DEBUG_MENU_FUNC_RE = re.compile(r'Shop_Talk_test_')
ARG_INT, ARG_FLOAT, ARG_STR, ARG_EXPR, ARG_LINES = 0x82dd, 0x82de, 0x82df, 0x82e0, 0x2020
SKIP_FILE_RE = re.compile(r'^(tes|test|inccc)')
NARRATION = 'UNDEF'
THIS = 'this'
ACTIVE_VOICE = 'active_voice'
TALK_FUNC_RE = re.compile(r'^Talk_([A-Za-z]+?)(?:\d+|_.*)?$')
SCRIPT_REF_RE = re.compile(r'(\w+):(\w+)')
MAP_STEM_RE = re.compile(r'^(mp\d+)')

VOICE_RE = re.compile(r'#(\d+)V')
FACE_CODE_RE = re.compile(r'#(\d{5})F')
PORTRAIT_DIR = Path('itp') / str(GAME_ID)
PORTRAIT_HTML = '<img class="itp-ys" width="160" height="160" src="itp/{game}/{name}.webp?v=2"/>'
RUBY_RE = re.compile(r'#(\d+)R(.*?)#R')
CODE_RE = re.compile(r'#-?\d+[A-QS-Za-z]|#-?\d+(?=#|$)|#%d[A-Za-z]|#[a-z](?![a-z])')
BREAK_RE = re.compile(r'(\\p|\\n)')
# Dummy Japanese lines ("撤去2行目") that let the English run a line longer.
PLACEHOLDER_RE = re.compile(r'\S{0,12}[0-9０-９]行目\S{0,4}')
WS_RE = re.compile(r'\s+')
PAGE, BR = object(), object()


# --- Scripts ----------------------------------------------------------------

def functions(data):
    """[(name, offset, size)] of a YS7_SCP file."""
    if data[:8] != b'YS7_SCP\0':
        raise ValueError('not a YS7_SCP file')
    n, = struct.unpack_from('<I', data, 0x14)
    out = []
    for i in range(n):
        h = 0x18 + i * 40
        name = data[h:h + 32].split(b'\0')[0].decode(ENC)
        size, off = struct.unpack_from('<II', data, h + 32)
        out.append((name, off, size))
    return out


def commands(data, off, size):
    """[(opcode, [args])] of one function body; a line list is a list."""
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
        elif tag == ARG_LINES:
            count, total = struct.unpack_from('<II', data, p)
            blob = data[p + 8 + 4 * count:p + 8 + 4 * count + total]
            out[-1][1].append([x.decode(ENC, 'replace') for x in blob.split(b'\x01')[:count]])
            p += 8 + 4 * count + total
        elif tag == 0:
            continue
        elif tag == OP_FIXED6:
            out.append((tag, []))
            p += 6
        elif tag & 0x8000:
            out.append((tag, []))
        else:
            raise ValueError(f'unknown tag {tag:#x} at {p - 2:#x}')
    return out


def parse_script(path):
    """[(function, [(opcode, args)])] of a script."""
    data = path.read_bytes()
    return [(name, commands(data, off, size)) for name, off, size in functions(data)]


# --- Names ------------------------------------------------------------------

def read_text(path):
    return path.read_bytes().decode(ENC, 'replace')


def load_party(lang):
    """Party id -> name, from pc.tbl."""
    out, cur = {}, None
    for line in read_text(ROOT / f'text{DIRS[lang]}' / 'pc.tbl').splitlines():
        m = re.match(r'\s*ID\s*=\s*(\w+)', line)
        if m:
            cur = m.group(1)
        m = re.match(r'\s*NAME\s*=\s*"([^"]*)"', line)
        if m and cur:
            out[cur] = m.group(1)
    return out


def load_npcargs(lang):
    """({id: name}, {'file:function': id}) from the npcarg tables."""
    names = collections.defaultdict(collections.Counter)
    owners = collections.defaultdict(collections.Counter)
    for p in sorted((ROOT / f'text{DIRS[lang]}').glob('npcargtable*.csv')):
        for r in csv.reader(io.StringIO(read_text(p))):
            if len(r) > 9 and r[0] and not r[0].startswith('//') and r[7] in ('NPC', 'MONS', 'OBJ'):
                names[r[8]][r[9].strip()] += 1
                for cell in r:
                    for f, fn in SCRIPT_REF_RE.findall(cell):
                        owners[f'{f}:{fn}'][r[8]] += 1
    return ({k: c.most_common(1)[0][0] for k, c in names.items()},
            {k: c.most_common(1)[0][0] for k, c in owners.items()})


def load_voices():
    """Voice number -> VOCHR_ character (without the prefix)."""
    out = {}
    for r in csv.reader(io.StringIO(read_text(ROOT / 'text' / 'voice.csv'))):
        if len(r) > 6 and r[0].startswith('Y9V_') and r[6].startswith('VOCHR_'):
            out[int(r[0][4:])] = r[6][6:]
    return out


def load_places(lang):
    """Map (mp1000) -> place name."""
    out = {}
    for r in csv.reader(io.StringIO(read_text(ROOT / f'text{DIRS[lang]}' / 'mapname.csv'))):
        if len(r) > 4 and re.fullmatch(r'MN_[A-Z]_MP\d+', r[0]):
            out.setdefault(r[0].split('_')[2].lower(), (r[4] or r[2]).strip())
    return out


# --- Active Voice -----------------------------------------------------------

def falcom3(data, p):
    """Decompress a FALCOM3 stream (blocks stored, or type 8 LZ)."""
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


def ccsv_rows(path):
    data = path.read_bytes()
    if data[:8] != b'CCSVFILE':
        raise ValueError(f'{path}: not a CCSVFILE')
    _, _, ncols, nrows, _ = struct.unpack_from('<HHIII', data, 8)
    cells = falcom3(data, 0x18).split(b'\0')
    rows = [[c.decode(ENC, 'replace') for c in cells[r * ncols:(r + 1) * ncols]] for r in range(nrows)]
    return [r for r in rows if r and not r[0].startswith('//') and any(r)]


# --- Text -------------------------------------------------------------------

def ruby_base(text, nbytes):
    used, i = 0, len(text)
    while i > 0 and used < nbytes:
        i -= 1
        used += len(text[i].encode(RUBY_ENC, errors='replace'))
    return text[:i], text[i:]


def clean_piece(s):
    """A stretch of text with no breaks -> (html, search)."""
    s = CODE_RE.sub('', s)
    out_html, out_search, pos = [], [], 0
    for m in RUBY_RE.finditer(s):
        head, base = ruby_base(s[pos:m.start()], int(m.group(1)))
        reading = m.group(2)
        out_html.append(html.escape(head, quote=False))
        out_search.append(head)
        if base and reading:
            out_html.append(f'<ruby>{html.escape(base, quote=False)}'
                            f'<rt>{html.escape(reading, quote=False)}</rt></ruby>')
        else:
            out_html.append(html.escape(base, quote=False))
        out_search.append(base)
        pos = m.end()
    out_html.append(html.escape(s[pos:], quote=False))
    out_search.append(s[pos:])
    return ''.join(out_html).strip(), ''.join(out_search).strip()


def render(lines, lang):
    """Lines -> (html, search)."""
    units = []
    for line in lines:
        for piece in BREAK_RE.split(line):
            if piece == '\\p':
                units.append(PAGE)
            elif piece == '\\n':
                units.append(BR)
            elif piece:
                h, t = clean_piece(piece)
                if t and not (lang == 'ja' and PLACEHOLDER_RE.fullmatch(t)):
                    units.append((h, t))
        units.append(BR)
    parts, pending = [], None
    for u in units:
        if u is PAGE or u is BR:
            if pending is not PAGE:
                pending = u
            continue
        if parts and pending is not None:
            parts.append('<br/><br/>' if pending is PAGE else '<br/>')
        parts.append(u[0])
        pending = None
    search = WS_RE.sub(' ', ' '.join(u[1] for u in units if isinstance(u, tuple))).strip()
    return ''.join(parts), search


def voice_of(lines):
    m = VOICE_RE.search(' '.join(lines))
    return int(m.group(1)) if m else None


def load_notebook():
    """({lang: {name: picture}}, {lang: Monstrum names}) from name.csv, for
    pictures ys-portraits.py wrote: the character notebook's, else the
    quest notebook's. The Japanese marks the Monstrum names: 《白猫》."""
    tables = {lang: [r for r in csv.reader(io.StringIO(read_text(ROOT / f'text{DIRS[lang]}' / 'name.csv')))
                     if len(r) > 2 and r[0].startswith('CHRNAME_') and r[1].strip() and r[2]]
              for lang in LANGS}
    mons_ids = {r[0] for r in tables['ja'] if r[1].strip().startswith('《')}
    mons_labels = {r[2] for r in tables['ja'] if r[0] in mons_ids}
    faces, monstrum = {}, {}
    for lang in LANGS:
        labels = collections.defaultdict(set)
        mons_names = set()
        for r in tables[lang]:
            name = r[1].strip().strip('《》')
            if r[0] in mons_ids:
                mons_names.add(name)
            labels[name].add(r[2])
        faces[lang] = {}
        for name, ls in labels.items():
            if name not in mons_names:
                ls = ls - mons_labels
            pics = ({f'ps_{l}' for l in ls if (PORTRAIT_DIR / f'ps_{l}.webp').exists()}
                    or {f'qs_{l}' for l in ls if (PORTRAIT_DIR / f'qs_{l}.webp').exists()})
            if len(pics) == 1:
                faces[lang][name] = pics.pop()
        monstrum[lang] = mons_names
    return faces, monstrum


def sql(s):
    return "'" + str(s).replace("'", "''") + "'"


# --- Main -------------------------------------------------------------------

def main():
    err = sys.stderr
    stems = sorted(p.stem for p in (ROOT / 'script').glob('*.bin') if not SKIP_FILE_RE.match(p.stem))
    scripts = {lang: {s: parse_script(ROOT / f'script{DIRS[lang]}' / f'{s}.bin') for s in stems}
               for lang in LANGS}
    voices = load_voices()

    tables = {}
    for lang in LANGS:
        created = collections.defaultdict(collections.Counter)
        for funcs in scripts[lang].values():
            for _, cmds in funcs:
                for op, args in cmds:
                    if op == OP_CREATE and len(args) >= 2 and isinstance(args[0], str) and isinstance(args[1], str):
                        created[args[0]][args[1]] += 1
        npc, owners = load_npcargs(lang)
        tables[lang] = {
            'lookups': (load_party(lang), {k: c.most_common(1)[0][0] for k, c in created.items()}, npc),
            'owners': owners,
        }
    known = {k.upper(): k for lk in tables['ja']['lookups'] for k in lk}
    for lang in LANGS:
        tables[lang]['upper'] = [{k.upper(): v for k, v in t.items() if v} for t in tables[lang]['lookups']]

    def lookup(cid, lang):
        """A character id's name, ignoring case; also tried without an
        `EV_`/`fc_` prefix (Active Voice faces) or a `_..` suffix."""
        for c in (cid, cid.split('_')[0], cid.removeprefix('EV_'), cid.removeprefix('fc_')):
            for table in tables[lang]['upper']:
                if c.upper() in table:
                    return table[c.upper()]
        return None

    def speaker(cid, lang, stem, func, set_name, renames, voice):
        if set_name is not None:
            return set_name
        if cid in renames:
            return renames[cid]
        if cid == NARRATION:
            return ''
        if cid == THIS:
            cid = tables[lang]['owners'].get(f'{stem}:{func}')
            if not cid:
                m = TALK_FUNC_RE.match(func)
                cid = m.group(1) if m else func.rsplit('_', 1)[-1]
        name = lookup(cid, lang) if cid else None
        if name is None and voice is not None and voice in voices:
            vid = known.get(voices[voice].upper())
            name = lookup(vid, lang) if vid else None
        return name

    def boxes(cmds, lang, stem, func):
        """[(character id, speaker or None, lines)] of one function."""
        out, set_name, renames, menu = [], None, {}, []
        menus = not DEBUG_MENU_FUNC_RE.match(func)
        for op, args in cmds:
            call = args[0] if op == OP_CALL and args else None
            if op == OP_MENU or call == IMPOSE_BEGIN:
                menu = []
            elif op == OP_CHOICE:
                menu += [a for a in args[1:] if isinstance(a, str)]
            elif (op == OP_SHOW_MENU or call == IMPOSE_END) and menu:
                if menus:
                    out.append((CHOICE, CHOICE_NAMES[lang == 'ja'], ('', menu)))
                menu = []
            elif op in OP_YES_NO and menus and len(args) >= 2 and isinstance(args[1], str):
                out.append((CHOICE, CHOICE_NAMES[lang == 'ja'], (args[1], YES_NO[lang])))
            elif op == OP_SET_NAME and args and isinstance(args[0], str):
                set_name = None if args[0] == '' else args[0].strip(' \u3000')
            elif op == OP_RENAME and len(args) >= 2 and isinstance(args[1], str):
                renames[args[0]] = args[1]
            elif op == OP_TALK and args and isinstance(args[0], str) and isinstance(args[-1], list):
                lines = args[-1]
                out.append((args[0], speaker(args[0], lang, stem, func, set_name, renames,
                                             voice_of(lines)), lines))
            elif op == OP_REMARK and len(args) >= 2 and isinstance(args[1], str):
                cid = args[0]
                out.append((cid, speaker(cid, lang, stem, func, set_name, renames, None) or '',
                            [args[1]]))
        return out

    stats = collections.Counter()
    unknown = collections.Counter()
    rows = []
    faces = []      # per row: (face code or None, Japanese name, English name)

    def render_choice(choice, lang):
        """A (title or '', [answers]) -> (html, search)."""
        title, answers = choice or ('', [])
        title_html, title = render([title], lang) if title else ('', '')
        answers = [a for a in (render([x], lang) for x in answers) if a[1]]
        if not answers:
            return '', ''
        return (CHOICE_HTML.format((CHOICE_TITLE_HTML.format(title_html) if title else '')
                                   + ''.join(f'<div>{h}</div>' for h, _ in answers)),
                (title + ' ' if title else '') + ' / '.join(t for _, t in answers))

    def add(fname, scene, row, cid, je, en_lines, ja_lines):
        (jname, eng) = je
        if cid == CHOICE:
            en_html, en_search = render_choice(en_lines, 'en')
            ja_html, ja_search = render_choice(ja_lines, 'ja')
        else:
            en_html, en_search = render(en_lines, 'en')
            ja_html, ja_search = render(ja_lines, 'ja')
        if not en_search and not ja_search:
            return row
        if cid != NARRATION and not (jname and eng):
            unknown[cid] += 1
        row += 1
        m = FACE_CODE_RE.search(' '.join(ja_lines)) if cid != CHOICE else None
        faces.append((m.group(1) if m else None, jname or '', eng or '', cid == CHOICE))
        rows.append((GAME_ID, fname, scene, row, eng or '', en_search, en_html,
                     jname or '', ja_search, ja_html, '', ''))
        return row

    for stem in stems:
        row = 0
        en_funcs = dict(scripts['en'][stem])
        for scene, (func, jcmds) in enumerate(scripts['ja'][stem]):
            jb = boxes(jcmds, 'ja', stem, func)
            eb = boxes(en_funcs.get(func, []), 'en', stem, func)
            if [b[0] for b in jb] == [b[0] for b in eb]:
                pairs = list(zip(jb, eb))
            else:
                stats['realigned functions'] += 1
                pairs = []
                sm = difflib.SequenceMatcher(None, [b[0] for b in jb], [b[0] for b in eb], autojunk=False)
                for tag, i1, i2, j1, j2 in sm.get_opcodes():
                    if tag == 'equal' or i2 - i1 == j2 - j1:
                        pairs += zip(jb[i1:i2], eb[j1:j2])
                    else:
                        pairs += [(b, None) for b in jb[i1:i2]] + [(None, b) for b in eb[j1:j2]]
            for j, e in pairs:
                cid = (j or e)[0]
                row = add(stem, scene, row, cid, (j[1] if j else '', e[1] if e else ''),
                          e[2] if e else [], j[2] if j else [])
        stats['files'] += bool(row)

    # Active Voice.
    row = 0
    for jp in sorted((ROOT / 'actev').glob('act*.tbb')):
        en = ROOT / 'actev_en' / jp.name
        jr, er = ccsv_rows(jp), ccsv_rows(en) if en.exists() else []
        if [r[:4] for r in jr] != [r[:4] for r in er]:
            print(f'WARN {jp.name}: English and Japanese rows differ; skipped', file=err)
            continue
        for j, e in zip(jr, er):
            if len(j) < 5:
                continue
            cid = j[1]
            names = (lookup(cid, 'ja') or '', lookup(cid, 'en') or '') if cid else ('', '')
            row = add(ACTIVE_VOICE, 0, row, cid or NARRATION, names, [e[4]], [j[4]])
    stats['files'] += bool(row)
    stats['active voice rows'] = row

    # Portraits.
    if not PORTRAIT_DIR.is_dir():
        print(f'no {PORTRAIT_DIR}: run ys-portraits.py ys9 here first for portraits', file=err)
    notebook, monstrum = load_notebook()
    have = {p.stem for p in PORTRAIT_DIR.glob('*.webp')}

    def is_monstrum(jname, eng):
        return jname in monstrum['ja'] or eng in monstrum['en']

    by_name = collections.defaultdict(collections.Counter)
    face_names = collections.defaultdict(collections.Counter)
    for code, jname, eng, _choice in faces:
        if code and f'f_{code}' in have:
            by_name[jname][code] += 1
            face_names[code][is_monstrum(jname, eng)] += 1
    default_face = {n: c.most_common(1)[0][0] for n, c in by_name.items() if n}
    # A face is a Monstrum's if most of its lines are spoken under a Monstrum name.
    monstrum_face = {code: c[True] > c[False] for code, c in face_names.items()}

    def portrait(code, jname, eng, choice):
        if choice:
            return None, None
        if code and f'f_{code}' in have:
            source = 'the box\'s face'
        elif jname in default_face:
            code, source = default_face[jname], 'the speaker\'s face'
        else:
            pic = notebook['ja'].get(jname) if jname else notebook['en'].get(eng)
            return (pic, 'a notebook picture') if pic else (None, None)
        if monstrum_face[code] != is_monstrum(jname, eng):
            return None, 'none: the other form\'s face'
        return f'f_{code}', source

    icons = []
    sources = collections.Counter()
    for r, meta in zip(rows, faces):
        pic, source = portrait(*meta)
        sources[source] += 1
        icons.append(PORTRAIT_HTML.format(game=GAME_ID, name=pic) if pic else '')
    rows = [r[:-1] + (icon,) for r, icon in zip(rows, icons)]

    cols = ('game_id, fname, scene, row, eng_chr_name, eng_search_text, eng_html_text, '
            'jpn_chr_name, jpn_search_text, jpn_html_text, op_name, pc_icon_html')
    out = [f'delete from script where game_id = {GAME_ID};\n']
    for r in rows:
        stats['no English'] += not r[5]
        stats['no Japanese'] += not r[8]
        stats['no speaker'] += not r[4]
        stats['leftover codes'] += bool(re.search(r'#-?\d+[A-Za-z]|\\[pn]', r[5] + r[8]))
        out.append(f'insert into script ({cols}) values\n({",".join(sql(v) for v in r)});\n')
    Path('ys9.sql').write_text(''.join(out), encoding='utf-8')

    places = {lang: load_places(lang) for lang in LANGS}
    place_sql = [f'delete from file where game_id = {GAME_ID};\n']
    for stem in sorted({r[1] for r in rows}):
        m = MAP_STEM_RE.match(stem)
        en, jp = (places[lang].get(m.group(1), '') if m else '' for lang in ('en', 'ja'))
        if en and jp:
            place_sql.append('insert into file (game_id, fname, place_name_eng, place_name_jpn) values\n'
                             f'({sql(GAME_ID)},{sql(stem)},{sql(en)},{sql(jp)});\n')
    Path('ys9-places.sql').write_text(''.join(place_sql), encoding='utf-8')

    Path('ys9-game.sql').write_text(
        'insert into game (id, title_eng, title_jpn_roman, title_jpn) values\n'
        f'({sql(GAME_ID)},{",".join(sql(v) for v in GAME_ROW)})\n'
        'on conflict (id) do update set\n'
        '  title_eng = excluded.title_eng,\n'
        '  title_jpn_roman = excluded.title_jpn_roman,\n'
        '  title_jpn = excluded.title_jpn;\n', encoding='utf-8')

    print(f'{len(rows)} rows in {stats["files"]} files ({stats["active voice rows"]} active voice); '
          f'{len(place_sql) - 1} place rows; {stats["realigned functions"]} functions realigned', file=err)
    print(f'rows with no English: {stats["no English"]}; with no Japanese: {stats["no Japanese"]}; '
          f'with no speaker: {stats["no speaker"]}; with leftover codes: {stats["leftover codes"]}',
          file=err)
    print(f'rows with a portrait: {sum(bool(i) for i in icons)} '
          f'({", ".join(f"{s} {n}" for s, n in sources.most_common() if s)})', file=err)
    print(f'unnamed speakers: {sum(unknown.values())} rows; top: {unknown.most_common(20)}', file=err)


if __name__ == '__main__':
    sys.stdout.reconfigure(encoding='utf-8')
    sys.stderr.reconfigure(encoding='utf-8')
    main()
