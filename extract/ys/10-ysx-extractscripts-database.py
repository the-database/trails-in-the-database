"""Extract Ys X: Proud Nordics (game 10) dialogue into ysx.sql.

Ys X runs on Falcom's Kuro engine, the same as Trails through Daybreak and
beyond the Horizon, so this follows 13-horizon-extractscripts-database.py.
Inputs, staged by the steps in README.md:

  - Scripts decompiled by Ingert (`YSX_ING`, default
    ~/Documents/programming/Ingert/data/ysx.ing), with `script/` (Japanese)
    and `script_eng/` (English), each holding `scena/` and `ani/`.
  - The game's tables unpacked from script.p3a (`YSX_TBL`, default
    ~/Documents/programming/KuroTools/ysx_extract), `table/` and
    `table_eng/`. They are read directly: KuroTools has no Ys X layout for
    the ones used here.
  - Pre-built cutscenes unpacked from misc.p3a into the same folder,
    `maya_scene/` and `maya_scene_eng/`: JSON with subtitle tracks. A script
    plays one with `event_pre_edited_maya_scene_load("ev_..")`, and its
    lines go in at that point. Their speakers are code names
    (MAYA_SPEAKERS).

Dialogue is `system[5,11](chrId, args...)`: strings are lines or pure
markup (`<#E_0#M_0#B_0>`), int 10 separates lines, and 11 is followed by a
voice id. chrId 65535 is narration. `chr_set_display_name(chrId, "name")`
renames a character, often in a setup function rather than the scene that
talks, so a scene without its own name for an id falls back to the name the
file gives it. 268435454 is a free slot that only ever speaks under such a
name. 1048577 means whoever the player is talking to (mostly shopkeepers);
it has no fixed name.

A choice is one row, spoken by "Choice" (選択肢), every answer listed
(CHOICE_HTML), where the menu opens. Scripts build menus two ways: with the
prelude's helpers (MENU_HELPERS: `M_SELECTION_CHR(x, y, "answer", ...)`,
`M_MENU_YESNO_OPEN("question", "Yes", "No")`, the shop menu `M_SHOP`, ...),
or directly: `menu_create(menu, ..)`, `system[15,2](menu, n, "", "answer")`
per answer (some inside if blocks), `menu_open(menu, ..)`, and for a yes/no
prompt `system[15,37](menu, "question")`. A question is the row's title.
Menus with an answer or question made at run time (fish names, the item
being used) are left out, as are developer menus: those of test functions
(DEBUG_MENU_FUNC_RE: chapter select, section jumps, a test shop) and debug
answers (DEBUG_ANSWER_RE).
`system[5,4]` message boxes (rewards, unlock notices, debug text) are not
dialogue and are left out, as in the Trails extractors. So is the in-script
copy of field banter (`system[5,22]`); the active voice table has all of it
and goes in as one more file, `active_voice`.

Places come from t_map_info: its area and sea sections name each map script.

Portraits: t_name gives a character's face (`avfc1200`, Grenn), which the
game shows by its field banter; t_dialogue, the banter's voiced lines, gives
the face of a few ids t_name has none for (Yule's); else a character whose 3D
face is a named character's (`c2200_face`, Canute) has that face, if there
is an image for it. `ys-portraits.py ysx` converts the images to
`itp/10/f_<face>.webp`; run it first, in the same directory, and
pc_icon_html names the ones it wrote. A line takes its speaker id's face,
but chr_set_display_name also lends ids to other speakers (Karja's id
speaks as Rosalind, or as "Shrieking Woman"), so a renamed line takes the
face of the character with that name, or its id's face if the name is that
character's voice (カージャの声); other names (aliases, "???", "All",
"Man's Voice") get none. Field banter takes its speaker id's face.
Writes ysx.sql, ysx-places.sql and ysx-game.sql to the current directory.
"""

import ast
import collections
import json
import os
import re
import struct
import sys
from pathlib import Path

GAME_ID = 10
GAME_ROW = ('Ys X: Proud Nordics', 'Ys X -Proud Nordics-', 'イースX -プラウド・ノルディクス-')

HOME = Path.home() / 'Documents' / 'programming'
ING_ROOT = Path(os.environ.get('YSX_ING', HOME / 'Ingert' / 'data' / 'ysx.ing'))
TBL_ROOT = Path(os.environ.get('YSX_TBL', HOME / 'KuroTools' / 'ysx_extract'))
JP_ROOT, EN_ROOT = ING_ROOT / 'script', ING_ROOT / 'script_eng'
JP_TBL, EN_TBL = TBL_ROOT / 'table', TBL_ROOT / 'table_eng'
JP_MAYA, EN_MAYA = TBL_ROOT / 'maya_scene', TBL_ROOT / 'maya_scene_eng'

DIALOGUE_SUBDIRS = ('scena', 'ani')
# Developer scripts: test maps, the Maya scene editor samples, debug menus.
SKIP_FILE_RE = re.compile(r'^(test|sample|debug)')
ACTIVE_VOICE_FNAME = 'active_voice'

NARRATION_ID = 65535
NAME_SLOT_ID = 268435454
INTERLOCUTOR_ID = 1048577

# Cutscene speaker code names -> t_name ids. ELDER is the old man the
# surrounding script calls 150; ROLLO_2 is young Rollo; RILA is Lila.
MAYA_SPEAKERS = {
    'ADOL': 1, 'KARGIA': 2, 'ROLLO': 152, 'ROLLO_2': 152, 'RILA': 151,
    'RILA_2': 151, 'ELDER': 150, 'GRENN': 201, 'ROSALIND': 202, 'CRUZ': 203,
    'MIRABEL': 205, 'GRIMSON': 250, 'PHYLLEIA': 251, 'GUNNAR': 252,
}

PORTRAIT_DIR = Path('itp') / str(GAME_ID)
PORTRAIT_HTML = '<img class="itp-ys" width="160" height="160" src="itp/{game}/f_{face}.webp?v=2"/>'
FACE_MODEL_RE = re.compile(r'^c(\d{4})_face$')
# The Raid Captainess is Karja under a helmet: the game's helmeted face.
FACE_OVERRIDES = {62010: '0011', 62011: '0011'}
# Names not to match: ロロ is the young Rollo of t_name, but the old man and
# Karja's id also speak under it.
NO_FACE_NAMES = {'ロロ', 'Rollo'}
# Characters left without a face: Yule's banter face is the Snowfrost Witch,
# which would give away who she is in scenes before the reveal.
NO_FACE_CHARACTERS = {'ユール'}

ANGLE_TAG_RE = re.compile(r'<[^>]*>')
WHITESPACE_RE = re.compile(r'[ \t]+')
# Furigana `<R>base</Rreading>`, confined to one string argument: `<R>` is
# also a plain formatting code, sometimes left unclosed (see the Horizon
# extractor).
RUBY_RE = re.compile(r'<R>([^"<>]*)</R([^"<>]*)>')
RUBY_OPEN, RUBY_SEP, RUBY_CLOSE = '\x01', '\x02', '\x03'
RUBY_MARK_RE = re.compile(r'\x01([^\x01-\x03]*)\x02([^\x01-\x03]*)\x03')
LABEL_RE = re.compile(r'\d+@')
FN_HEADER_RE = re.compile(r'(?m)^fn\s+(\w+)\s*\(')
DIALOGUE_CALL_RE = re.compile(r'\bsystem\s*\[\s*5\s*,\s*11\s*\]\s*\(')
DISPLAY_NAME_CALL_RE = re.compile(r'\bchr_set_display_name\s*\(')
MAYA_LOAD_RE = re.compile(r'\bevent_pre_edited_maya_scene_load\s*\(\s*"(\w+)"')
MENU_CREATE_RE = re.compile(r'\bmenu_create\s*\(')
MENU_ADD_RE = re.compile(r'\bsystem\s*\[\s*15\s*,\s*2\s*\]\s*\(')
MENU_TITLE_RE = re.compile(r'\bsystem\s*\[\s*15\s*,\s*37\s*\]\s*\(')
MENU_OPEN_RE = re.compile(r'\bmenu_open\s*\(')
# The prelude's menu helpers: (argument index of the question or None,
# argument indices of the answers, answers the helper itself adds).
MENU_HELPERS = {
    'M_SELECTION': (None, (1, 2, 3, 4), ()),
    'M_SELECTION_CHR': (None, (2, 3, 4, 5), ()),
    'M_SELECTION_CHR_ENABLE_CANCEL': (None, (2, 3, 4, 5), ()),
    'M_SELECTION_CHR_NO_CURSOR': (None, (2, 3, 4, 5), ()),
    'M_SELECTION_SYS': (None, (2, 3, 4, 5), ()),
    'M_SELECTION_CHR_VOICE': (None, (2, 4, 6, 8), ()),
    'M_MENU_YESNO_OPEN': (0, (1, 2), ()),
    'M_MENU_3CHOICES_OPEN': (0, (1, 2, 3), ()),
    # Its last answer is the prelude's own string, per language.
    'M_SHOP': (None, (1, 6, 11, 16, 21), ('QUIT',)),
}
SHOP_QUIT = {'ja': 'やめる', 'en': 'Quit'}
MENU_HELPER_RE = re.compile(r'(?<!fn )\b(' + '|'.join(sorted(MENU_HELPERS, key=len, reverse=True))
                            + r')\s*\(')
DEBUG_MENU_FUNC_RE = re.compile(r'test', re.I)
DEBUG_ANSWER_RE = re.compile(r'デバッグ|debug', re.I)
CHOICE = 'choice'       # the chrId of a choice
CHOICE_NAMES = ('Choice', '選択肢')
CHOICE_HTML = '<div class="choices">{}</div>'
CHOICE_TITLE_HTML = '<div class="choices-title">{}</div>'
# `var var1 = 2;` or `var1 = 2;`: cutscenes keep the speaker in a variable.
VAR_ASSIGN_RE = re.compile(r'(?<![\w.])(?:var\s+)?(var\d+)\s*=\s*(\d+)\s*;')


# --- Tables -----------------------------------------------------------------

def tbl_sections(data):
    """{section name: (start, row length, row count)} of a #TBL file."""
    if data[:4] != b'#TBL':
        raise ValueError('not a #TBL file')
    n, = struct.unpack_from('<I', data, 4)
    out = {}
    for i in range(n):
        h = 8 + i * 80
        name = data[h:h + 64].split(b'\0')[0].decode()
        _crc, start, length, count = struct.unpack_from('<4I', data, h + 64)
        out[name] = (start, length, count)
    return out


def tbl_rows(path, section):
    data = path.read_bytes()
    start, length, count = tbl_sections(data)[section]
    return data, [data[start + i * length:start + (i + 1) * length] for i in range(count)]


def tbl_str(data, row, offset):
    o, = struct.unpack_from('<Q', row, offset)
    return data[o:data.index(b'\0', o)].decode('utf-8') if o else ''


def load_names(tbl_dir):
    """chrId -> name from t_name. The first row per id is the character;
    later rows are outfit variants."""
    data, rows = tbl_rows(tbl_dir / 't_name.tbl', 'SNameTable')
    out = {}
    for r in rows:
        cid, = struct.unpack_from('<I', r)
        out.setdefault(cid, tbl_str(data, r, 8))
    return out


def load_faces(jp_tbl, en_tbl, have):
    """(chrId -> face, name -> face): a face is the number of an avfc/tkfc
    image (`1200`, `0000_1`); `have(face)` says if there is an image. The
    names are the characters' own, in either language, where they name one
    face."""
    data, rows = tbl_rows(jp_tbl / 't_name.tbl', 'SNameTable')
    first = {}
    for r in rows:
        cid, = struct.unpack_from('<I', r)
        first.setdefault(cid, (tbl_str(data, r, 48), tbl_str(data, r, 56)))
    ddata, drows = tbl_rows(jp_tbl / 't_dialogue.tbl', 'DialogueTable')
    voiced = collections.defaultdict(set)
    for r in drows:
        o, = struct.unpack_from('<Q', r, 96)
        if ddata[o:o + 4] == b'avfc':
            voiced[struct.unpack_from('<I', r, 40)[0]].add(tbl_str(ddata, r, 96)[4:])
    faces = {}
    for cid, (model, banter) in first.items():
        m = FACE_MODEL_RE.match(model)
        if cid in FACE_OVERRIDES:
            faces[cid] = FACE_OVERRIDES[cid]
        elif banter:
            faces[cid] = banter[4:]
        elif len(voiced.get(cid, ())) == 1:
            faces[cid] = next(iter(voiced[cid]))
        elif m and have(m.group(1)):
            faces[cid] = m.group(1)
    jp_names = load_names(jp_tbl)
    for cid in [c for c in faces if jp_names.get(c, '').strip() in NO_FACE_CHARACTERS]:
        del faces[cid]
    by_name = collections.defaultdict(set)
    for names in (jp_names, load_names(en_tbl)):
        for cid, face in faces.items():
            if names.get(cid, '').strip() and names[cid].strip() not in NO_FACE_NAMES:
                by_name[names[cid].strip()].add(face)
    return faces, {n: f.pop() for n, f in by_name.items() if len(f) == 1}


def load_map_names(tbl_dir):
    """map script -> [place names], from the area and sea sections."""
    path = tbl_dir / 't_map_info.tbl'
    out = collections.defaultdict(list)
    for section in ('MapAreaTable', 'MapSeaTable'):
        data, rows = tbl_rows(path, section)
        for r in rows:
            stem, name = tbl_str(data, r, 8), tbl_str(data, r, 24)
            if stem and name and name not in out[stem]:
                out[stem].append(name)
    return out


def load_active_voice(tbl_dir):
    """Active voice rows in table order: (group, chrId, voice id, text).
    A 72-byte row: u32 group, chrId, voice id, unknown; two (offset, count)
    arrays of trigger conditions at 16 and 32; the text's offset at 64.
    chrId 0x100000 is an unnamed townsperson."""
    data, rows = tbl_rows(tbl_dir / 't_active_voice.tbl', 'ActiveVoiceTable')
    out = []
    for r in rows:
        group, cid, voice = struct.unpack_from('<3I', r)
        out.append((group, cid, voice or None, tbl_str(data, r, 64)))
    return out


def load_maya(maya_dir, stem, unknown):
    """Subtitle lines of a pre-built cutscene, as (chrId, lines, voice)."""
    path = maya_dir / f'{stem}.maya_scene'
    if not path.exists():
        return []
    out = []

    def walk(o):
        if isinstance(o, dict):
            if o.get('SUBTITLE'):
                lines = [clean_line(v) for sub in o['SUBTITLE'] for v in sub.values()]
                lines = [line for line in lines if line]
                code = o.get('CHR_NAME') or ''
                if code and code not in MAYA_SPEAKERS:
                    unknown[code] += 1
                if lines:
                    out.append((MAYA_SPEAKERS.get(code), lines, o.get('DIALOGUE_ID')))
            for v in o.values():
                walk(v)
        elif isinstance(o, list):
            for v in o:
                walk(v)
    walk(json.loads(path.read_text(encoding='utf-8')))
    return out


# --- Scripts ----------------------------------------------------------------

def _find_balanced(s, open_paren_idx):
    """Index after the ')' matching the '(' at open_paren_idx, skipping
    string literals; -1 if unmatched."""
    depth = 0
    in_str = None
    escape = False
    for i in range(open_paren_idx, len(s)):
        c = s[i]
        if in_str:
            if escape:
                escape = False
            elif c == '\\':
                escape = True
            elif c == in_str:
                in_str = None
        elif c in '"\'':
            in_str = c
        elif c == '(':
            depth += 1
        elif c == ')':
            depth -= 1
            if depth == 0:
                return i + 1
    return -1


def _const(node):
    if isinstance(node, ast.Constant):
        return node.value
    if (isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.USub)
            and isinstance(node.operand, ast.Constant)
            and isinstance(node.operand.value, (int, float))):
        return -node.operand.value
    return None


def _call_args(text):
    try:
        tree = ast.parse(text, mode='eval')
    except SyntaxError:
        return None
    return tree.body.args if isinstance(tree.body, ast.Call) else None


def _mark_ruby(text):
    def park(m):
        base, reading = m.group(1).strip(), m.group(2).strip()
        if not reading or not base:
            return m.group(1)
        return RUBY_OPEN + base + RUBY_SEP + reading + RUBY_CLOSE
    return RUBY_RE.sub(park, text)


def clean_line(s):
    return ANGLE_TAG_RE.sub('', _mark_ruby(s)).strip()


def _decode_dialogue(args):
    """(chrId or None, [lines], voice id or None) of a system[5,11] call."""
    if not args:
        return None
    chr_id = _const(args[0])
    if not isinstance(chr_id, int):
        # A variable: its name, for parse_script to look up.
        chr_id = args[0].id if isinstance(args[0], ast.Name) else None
    lines, voice = [], None
    i = 1
    while i < len(args):
        v = _const(args[i])
        if isinstance(v, str):
            line = clean_line(v)
            if line:
                lines.append(line)
        elif v == 11 and i + 1 < len(args) and isinstance(_const(args[i + 1]), int):
            voice = _const(args[i + 1])
            i += 1
        i += 1
    return (chr_id, lines, voice) if lines else None


def _menu_text(args):
    """The text of literal string arguments (int 10 is a line break), or
    None if any is computed."""
    out = []
    for a in args:
        v = _const(a)
        if v == 10:
            out.append('\n')
        elif isinstance(v, str):
            out.append(v)
        else:
            return None
    return ''.join(out)


def _helper_menu(name, args, lang):
    """(title or None, [answers]) of a menu helper call, or None if an
    answer or the question is computed."""
    title_at, answer_at, extra = MENU_HELPERS[name]
    title = None
    if title_at is not None:
        title = _menu_text(args[title_at:title_at + 1]) if len(args) > title_at else None
        if title is None:
            return None
    answers = []
    for i in answer_at:
        if i < len(args):
            v = _const(args[i])
            if not isinstance(v, str):
                return None
            answers.append(v)
    answers += [SHOP_QUIT[lang] for x in extra if x == 'QUIT']
    return title, [a for a in answers if not DEBUG_ANSWER_RE.search(a)]


def parse_script(path, maya_dir, unknown_maya, lang):
    """Dialogue of one .ing file as (scene, chrId, lines, voice, name):
    scene is the top-level function's index, name the display name in force
    ('' for none). Names latch per scene; ids the scene doesn't name take the
    file's own name for them, if the file gives exactly one. A speaker held
    in a variable takes the number last assigned to it in the scene. A
    pre-built cutscene contributes its subtitles where the script loads it.
    A menu is (scene, CHOICE, (title or None, [answers]), None, '')."""
    src = LABEL_RE.sub('', path.read_text(encoding='utf-8'))
    events: list = [(m.start(), 'fn', m.group(1)) for m in FN_HEADER_RE.finditer(src)]
    events += [(m.start(), 'assign', (m.group(1), int(m.group(2))))
               for m in VAR_ASSIGN_RE.finditer(src)]
    events += [(m.start(), 'maya', m.group(1)) for m in MAYA_LOAD_RE.finditer(src)]
    for kind, regex in (('dialogue', DIALOGUE_CALL_RE), ('set_name', DISPLAY_NAME_CALL_RE),
                        ('menu_create', MENU_CREATE_RE), ('menu_add', MENU_ADD_RE),
                        ('menu_title', MENU_TITLE_RE), ('menu_open', MENU_OPEN_RE),
                        ('menu_helper', MENU_HELPER_RE)):
        for m in regex.finditer(src):
            end = _find_balanced(src, m.end() - 1)
            if end != -1:
                events.append((m.start(), kind, src[m.start():end]))
    events.sort(key=lambda e: e[0])

    file_names = collections.defaultdict(set)
    out = []
    scene, latched, variables = -1, {}, {}
    menus, debug = {}, False   # menu id -> [title, answers, computed, its row]

    def menu(args):
        mid = _const(args[0]) if args else None
        return menus.setdefault(mid, [None, [], False, None])

    for _pos, kind, payload in events:
        if kind == 'fn':
            scene += 1
            latched, variables = {}, {}
            menus, debug = {}, bool(DEBUG_MENU_FUNC_RE.search(payload))
            continue
        if kind == 'assign':
            variables[payload[0]] = payload[1]
            continue
        if kind == 'maya':
            if scene >= 0:
                for cid, lines, voice in load_maya(maya_dir, payload, unknown_maya):
                    out.append([scene, cid, lines, voice, ''])
            continue
        args = _call_args(payload) if scene >= 0 else None
        if args is None:
            continue
        if kind.startswith('menu_'):
            if debug:
                continue
            if kind == 'menu_helper':
                m = _helper_menu(MENU_HELPER_RE.match(payload).group(1), args, lang)
                if m:
                    out.append([scene, CHOICE, m, None, ''])
            elif kind == 'menu_create':
                menus.pop(_const(args[0]) if args else None, None)
            elif kind == 'menu_add':
                m = menu(args)
                text = _menu_text(args[3:4]) if len(args) >= 4 else None
                if text is None:
                    m[2] = True
                elif text and not DEBUG_ANSWER_RE.search(text):
                    m[1].append(text)
            elif kind == 'menu_title':
                m = menu(args)
                m[0] = _menu_text(args[1:])
                if m[0] is None:
                    m[2] = True
                if m[3] is not None:
                    m[3][2] = (m[0], m[1]) if not m[2] else None
            elif kind == 'menu_open':
                m = menu(args)
                if m[1] and m[3] is None:
                    m[3] = [scene, CHOICE, (m[0], m[1]) if not m[2] else None, None, '']
                    out.append(m[3])
            continue
        if kind == 'set_name':
            if len(args) >= 2:
                cid, name = _const(args[0]), _const(args[1])
                if isinstance(cid, int) and isinstance(name, str):
                    if name:
                        latched[cid] = name
                        file_names[cid].add(name)
                    else:
                        # '' restores the real name.
                        latched[cid] = ''
            continue
        decoded = _decode_dialogue(args)
        if decoded:
            cid, lines, voice = decoded
            if isinstance(cid, str):
                cid = variables.get(cid)
            out.append([scene, cid, lines, voice, latched.get(cid)])
    out = [d for d in out if d[1] != CHOICE or d[2] is not None]
    for d in out:
        if d[4] is None:
            names = file_names.get(d[1], ())
            d[4] = next(iter(names)) if len(names) == 1 else ''
    return [tuple(d) for d in out]


def collect_files(root):
    out = {}
    for sub in DIALOGUE_SUBDIRS:
        for p in sorted((root / sub).glob('*.ing')):
            if not SKIP_FILE_RE.match(p.stem):
                out.setdefault(p.stem, p)
    return out


def _lcs_pairs(a, b):
    """Align two dialogue lists on (scene, chrId)."""
    n, m = len(a), len(b)
    dp = [[0] * (m + 1) for _ in range(n + 1)]
    for i in range(n):
        for j in range(m):
            if a[i][:2] == b[j][:2]:
                dp[i + 1][j + 1] = dp[i][j] + 1
            else:
                dp[i + 1][j + 1] = max(dp[i + 1][j], dp[i][j + 1])
    out = []
    i, j = n, m
    while i > 0 and j > 0:
        if a[i - 1][:2] == b[j - 1][:2]:
            out.append((a[i - 1], b[j - 1]))
            i -= 1
            j -= 1
        elif dp[i - 1][j] >= dp[i][j - 1]:
            out.append((a[i - 1], None))
            i -= 1
        else:
            out.append((None, b[j - 1]))
            j -= 1
    out.extend((a[k], None) for k in range(i - 1, -1, -1))
    out.extend((None, b[k]) for k in range(j - 1, -1, -1))
    out.reverse()
    return out


def align(en_d, jp_d):
    en_by, jp_by = collections.defaultdict(list), collections.defaultdict(list)
    for d in en_d:
        en_by[d[0]].append(d)
    for d in jp_d:
        jp_by[d[0]].append(d)
    out = []
    for scene in sorted(set(en_by) | set(jp_by)):
        out.extend(_lcs_pairs(en_by[scene], jp_by[scene]))
    return out


# --- Output -----------------------------------------------------------------

def render(lines, html):
    text = ('<br/>' if html else ' ').join(lines)
    if not html:
        text = WHITESPACE_RE.sub(' ', text)
    if html:
        text = RUBY_MARK_RE.sub(r'<ruby>\1<rt>\2</rt></ruby>', text)
    else:
        text = RUBY_MARK_RE.sub(r'\1', text)
    for ch in (RUBY_OPEN, RUBY_SEP, RUBY_CLOSE):
        text = text.replace(ch, '')
    return text.strip()


def render_choice(choice, html):
    """A menu's (title or None, [answers]) -> html (CHOICE_HTML) or search
    text; '' if it has no answer."""
    title, answers = choice or (None, [])
    answers = [a for a in (render([clean_line(x)], html) for x in answers) if a]
    if not answers:
        return ''
    title = render([x for x in map(clean_line, (title or '').split('\n')) if x], html)
    if html:
        return CHOICE_HTML.format((CHOICE_TITLE_HTML.format(title) if title else '')
                                  + ''.join(f'<div>{a}</div>' for a in answers))
    return (title + ' ' if title else '') + ' / '.join(answers)


def sql(s):
    return "'" + str(s).replace("'", "''") + "'"


def main():
    en_files, jp_files = collect_files(EN_ROOT), collect_files(JP_ROOT)
    en_names, jp_names = load_names(EN_TBL), load_names(JP_TBL)
    stats = collections.Counter()
    unknown = collections.Counter()
    unknown_maya = collections.Counter()
    if not PORTRAIT_DIR.is_dir():
        print(f'no {PORTRAIT_DIR}: run ys-portraits.py ysx here first for portraits', file=sys.stderr)
    faces, name_faces = load_faces(JP_TBL, EN_TBL, lambda f: (PORTRAIT_DIR / f'f_{f}.webp').exists())
    no_image = collections.Counter()

    def portrait(cid, en_override, jp_override):
        """pc_icon_html of a line by cid, shown under these names ('' for
        its own)."""
        face = faces.get(cid)
        if en_override or jp_override:
            own = jp_names.get(cid, '').strip()
            if not (own and jp_override in (f'{own}の声', f'{own}の声？')):
                face = name_faces.get(jp_override.strip()) or name_faces.get(en_override.strip())
        if not face:
            return ''
        if not (PORTRAIT_DIR / f'f_{face}.webp').exists():
            no_image[face] += 1
            return ''
        return PORTRAIT_HTML.format(game=GAME_ID, face=face)

    def speaker(cid, override, names):
        if override:
            return override.strip()
        if cid in (NARRATION_ID, NAME_SLOT_ID, INTERLOCUTOR_ID) or cid is None:
            return ''
        return names.get(cid, '').strip()

    rows = []
    for stem in sorted(set(en_files) | set(jp_files)):
        en_d = parse_script(en_files[stem], EN_MAYA, unknown_maya, 'en') if stem in en_files else []
        jp_d = parse_script(jp_files[stem], JP_MAYA, collections.Counter(), 'ja') if stem in jp_files else []
        pairs = align(en_d, jp_d)
        unpaired = sum(1 for e, j in pairs if e is None or j is None)
        if unpaired:
            print(f'WARN {stem}: {unpaired} unpaired rows (EN={len(en_d)} JP={len(jp_d)})',
                  file=sys.stderr)
            stats['unpaired'] += unpaired
        row = 0
        for e, j in pairs:
            scene = (j or e)[0]
            cid = (j or e)[1]
            if cid == CHOICE:
                # A menu in one language only (title_new, a Japanese-only
                # title screen) is not one the game shows.
                en_c, jp_c = e[2] if e else None, j[2] if j else None
                if e and j and (render_choice(en_c, False) or render_choice(jp_c, False)):
                    row += 1
                    stats['choices'] += 1
                    rows.append((GAME_ID, stem, scene, row, CHOICE_NAMES[0],
                                 render_choice(en_c, False), render_choice(en_c, True),
                                 CHOICE_NAMES[1], render_choice(jp_c, False),
                                 render_choice(jp_c, True), '', ''))
                continue
            en_lines = e[2] if e else []
            jp_lines = j[2] if j else []
            eng = speaker(cid, e[4] if e else '', en_names)
            jpn = speaker(cid, j[4] if j else '', jp_names)
            if not eng and not jpn and cid != NARRATION_ID:
                unknown[cid] += 1
            # Cutscene lines carry a voice name (VO_..) instead of a number.
            stats['maya'] += isinstance((j or e)[3], str)
            icon = portrait(cid, e[4] if e else '', j[4] if j else '')
            row += 1
            rows.append((GAME_ID, stem, scene, row, eng, render(en_lines, False),
                         render(en_lines, True), jpn, render(jp_lines, False),
                         render(jp_lines, True), '', icon))
        stats['files'] += bool(row)

    # Field banter. Exchanges repeat lines for different triggers; each line
    # (speaker, voice, text) goes in once, under the first exchange that plays
    # it. Each exchange is a scene.
    en_av, jp_av = load_active_voice(EN_TBL), load_active_voice(JP_TBL)
    assert [r[:3] for r in en_av] == [r[:3] for r in jp_av], 'EN/JP active voice tables differ'
    groups, seen = {}, set()
    for e, j in zip(en_av, jp_av):
        group, cid, voice, text = e
        key = (cid, voice, text)
        if key in seen or not (text.strip() or j[3].strip()):
            continue
        seen.add(key)
        groups.setdefault(group, []).append((e, j))
    row = 0
    for scene, exchange in enumerate(groups.values(), start=1):
        for (_, cid, _, en_text), (_, _, _, jp_text) in exchange:
            en_lines = [clean_line(s) for s in en_text.split('\n')]
            jp_lines = [clean_line(s) for s in jp_text.split('\n')]
            eng, jpn = speaker(cid, '', en_names), speaker(cid, '', jp_names)
            if not eng and not jpn:
                unknown[('active voice', cid)] += 1
            row += 1
            rows.append((GAME_ID, ACTIVE_VOICE_FNAME, scene, row, eng,
                         render(en_lines, False), render(en_lines, True), jpn,
                         render(jp_lines, False), render(jp_lines, True), '', portrait(cid, '', '')))
    stats['active voice rows'] = row

    cols = ('game_id, fname, scene, row, eng_chr_name, eng_search_text, eng_html_text, '
            'jpn_chr_name, jpn_search_text, jpn_html_text, op_name, pc_icon_html')
    out = [f'delete from script where game_id = {GAME_ID};\n']
    for r in rows:
        stats['no English'] += not r[5]
        stats['no Japanese'] += not r[8]
        stats['portraits'] += bool(r[11])
        out.append(f'insert into script ({cols}) values\n({",".join(sql(v) for v in r)});\n')
    Path('ysx.sql').write_text(''.join(out), encoding='utf-8')

    # Places, for each file with dialogue.
    en_maps, jp_maps = load_map_names(EN_TBL), load_map_names(JP_TBL)
    places = [f'delete from file where game_id = {GAME_ID};\n']
    for stem in sorted({r[1] for r in rows}):
        for en, jp in zip(en_maps.get(stem, []), jp_maps.get(stem, [])):
            places.append('insert into file (game_id, fname, place_name_eng, place_name_jpn) values\n'
                          f'({sql(GAME_ID)},{sql(stem)},{sql(en)},{sql(jp)});\n')
    Path('ysx-places.sql').write_text(''.join(places), encoding='utf-8')

    Path('ysx-game.sql').write_text(
        'insert into game (id, title_eng, title_jpn_roman, title_jpn) values\n'
        f'({sql(GAME_ID)},{",".join(sql(v) for v in GAME_ROW)})\n'
        'on conflict (id) do update set\n'
        '  title_eng = excluded.title_eng,\n'
        '  title_jpn_roman = excluded.title_jpn_roman,\n'
        '  title_jpn = excluded.title_jpn;\n', encoding='utf-8')

    err = sys.stderr
    print(f'{len(rows)} rows in {stats["files"]} script files + active voice '
          f'({stats["active voice rows"]} rows); {len(places) - 1} place rows', file=err)
    print(f'rows with no English: {stats["no English"]}; with no Japanese: '
          f'{stats["no Japanese"]}; unpaired: {stats["unpaired"]}', file=err)
    print(f'unnamed speakers: {sum(unknown.values())} rows; top: {unknown.most_common(15)}',
          file=err)
    print(f'rows with a portrait: {stats["portraits"]}; faces with no image: '
          f'{sum(no_image.values())} rows {no_image.most_common(10)}', file=err)
    print(f'cutscene lines: {stats["maya"]}; unmapped cutscene speakers: {dict(unknown_maya)}',
          file=err)
    print(f'choices: {stats["choices"]}', file=err)


if __name__ == '__main__':
    sys.stdout.reconfigure(encoding='utf-8')
    sys.stderr.reconfigure(encoding='utf-8')
    main()
