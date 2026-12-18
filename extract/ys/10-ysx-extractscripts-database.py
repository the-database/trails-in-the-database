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
Choice branches: a row reached only through some answers of a menu gets
branch_key ('<Choice row>:<answer indexes>') and those answers' labels
(eng_branch_text, jpn_branch_text). The English and Japanese scripts are read
separately and must agree; see "Choice branches" below. A selector function
(one that only opens a menu for its caller, `EV_.._SELECT_00`) has its rows
moved to its first call, in the caller's scene, so a Choice row sits where
the event shows it; branches at a selector's later calls stay untagged.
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
import bisect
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
SELECTOR_RESULT_RE = re.compile(r'set_global_work\(\s*\d+\s*,\s*var\d+\s*\)|\breturn var\d+;')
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


def parse_script(path, maya_dir, unknown_maya, lang, inline_ok=lambda name: False):
    """Dialogue of one .ing file as (scene, chrId, lines, voice, name,
    position in the source, BrMenu of a menu or None, branch tag or None):
    scene is the top-level function's index, name the display name in force
    ('' for none). Names latch per scene; ids the scene doesn't name take the
    file's own name for them, if the file gives exactly one. A speaker held
    in a variable takes the number last assigned to it in the scene. A
    pre-built cutscene contributes its subtitles where the script loads it.
    A menu is (scene, CHOICE, (title or None, [answers]), None, '', ...).
    inline_ok(name): the function is referenced nowhere but its one call in
    this file (for choice branches)."""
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

    # Selector functions: open a menu, hand the pick to the caller (no
    # dialogue of their own, or the pick stored with set_global_work /
    # returned), and are called from another function in this file. Their
    # rows move, in order, to the first such call, in the caller's scene; a
    # selector one calls is expanded in place.
    fns = [(m.start(), m.group(1)) for m in FN_HEADER_RE.finditer(src)]
    fn_ends = [fns[i + 1][0] if i + 1 < len(fns) else len(src) for i in range(len(fns))]
    selectors = {}      # name -> position of its first call
    for (start, name), end in zip(fns, fn_ends):
        body = src[start:end]
        if 'menu_open' not in body and not MENU_HELPER_RE.search(body):
            continue
        if (DIALOGUE_CALL_RE.search(body) or MAYA_LOAD_RE.search(body)) and not SELECTOR_RESULT_RE.search(body):
            continue
        for m in re.finditer(r'\b%s\s*\(' % re.escape(name), src):
            if not start <= m.start() < end and fns and m.start() >= fns[0][0]:
                selectors[name] = m.start()
                break

    file_names = collections.defaultdict(set)
    out = []
    scene, latched, variables = -1, {}, {}
    # menu id -> [title, answers, computed, its row, the answers' values]
    menus, debug = {}, False
    helper_values = {}         # id(a menu's row) -> its answers' values
    opens = {}                 # menu_open position -> its menus record

    def menu(args):
        mid = _const(args[0]) if args else None
        return menus.setdefault(mid, [None, [], False, None, []])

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
                    out.append([scene, cid, lines, voice, '', _pos])
            continue
        args = _call_args(payload) if scene >= 0 else None
        if args is None:
            continue
        if kind.startswith('menu_'):
            if debug:
                continue
            if kind == 'menu_helper':
                name = MENU_HELPER_RE.match(payload).group(1)
                m = _helper_menu(name, args, lang)
                if m:
                    out.append([scene, CHOICE, m, None, '', _pos])
                    helper_values[id(out[-1])] = ysx_helper_values(name, args)
            elif kind == 'menu_create':
                menus.pop(_const(args[0]) if args else None, None)
            elif kind == 'menu_add':
                m = menu(args)
                text = _menu_text(args[3:4]) if len(args) >= 4 else None
                if text is None:
                    m[2] = True
                elif text and not DEBUG_ANSWER_RE.search(text):
                    m[1].append(text)
                    v = _const(args[1]) if len(args) > 1 else None
                    m[4].append(v if isinstance(v, int) else None)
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
                    m[3] = [scene, CHOICE, (m[0], m[1]) if not m[2] else None, None, '', _pos]
                    out.append(m[3])
                    helper_values[id(m[3])] = m[4]
                opens[_pos] = m[3]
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
            out.append([scene, cid, lines, voice, latched.get(cid), _pos])
    out = [d for d in out if d[1] != CHOICE or d[2] is not None]
    # Choice branches.
    brmenus = {}
    for d in out:
        vals = helper_values.get(id(d))
        bm = None
        if d[1] == CHOICE and vals and None not in vals:
            bm = BrMenu(vals)
            bm.order = list(vals)
        d.append(bm)
        brmenus[id(d)] = d[6]
    helper_menus = {d[5]: d[6] for d in out if d[1] == CHOICE}
    try:
        funcs, roots, failed = ysx_branch_tree(
            src, helper_menus, {p: brmenus.get(id(r)) if r is not None else None
                                for p, r in opens.items()}, inline_ok, set(selectors))
        walker = BrWalk(funcs, lambda k: not ysx_shared(k))
        walker.run(roots)
    except (ValueError, IndexError, RecursionError) as e:
        failed, walker = [f'(file) {e}'], None
    for f in failed:
        print(f'WARN {path.stem} ({lang}): no choice branches in {f}', file=sys.stderr)
    starts = [a for a, _ in _br_lines(src)]
    for d in out:
        tag = None
        if walker is not None and d[1] != CHOICE:
            tag = br_tag(walker.rec.get(starts[bisect.bisect_right(starts, d[5]) - 1]))
        d.append(tag)
    for d in out:
        if d[4] is None:
            names = file_names.get(d[1], ())
            d[4] = next(iter(names)) if len(names) == 1 else ''
    return [tuple(d) for d in place_selectors(out, fns, fn_ends, selectors)]


def place_selectors(out, fns, fn_ends, selectors):
    """out with each selector's rows moved to its first call (see
    parse_script)."""
    if not selectors:
        return out
    starts = [start for start, _ in fns]

    def fn_at(pos):
        """(name, scene) of the function at pos."""
        k = bisect.bisect_right(starts, pos) - 1
        return (fns[k][1], k) if k >= 0 and pos < fn_ends[k] else (None, None)

    moved = collections.defaultdict(list)    # selector -> its rows and calls
    top = []
    items = [(d[5], 1, d) for d in out] + [
        (pos, 0, ('CALL', name, fn_at(pos)[1])) for name, pos in selectors.items()]
    for pos, _k, d in sorted(items, key=lambda x: (x[0], x[1])):
        fn = fn_at(pos)[0]
        (moved[fn] if fn in selectors else top).append(d)

    def expand(name, scene, seen):
        for d in moved.get(name, []):
            if d[0] == 'CALL':
                if d[1] not in seen:
                    yield from expand(d[1], scene, seen | {d[1]})
            else:
                d[0] = scene
                yield d

    placed = []
    for d in top:
        if d[0] == 'CALL':
            placed.extend(expand(d[1], d[2], frozenset([d[1]])))
        else:
            placed.append(d)
    return placed


# --- Choice branches ------------------------------------------------------
# Dialogue that follows some answers of a menu gets branch_key ('<row of the
# Choice row>:<answer indexes>') and those answers' labels. Each function is
# parsed into a tree (statements, if/else, while, switch, break, continue,
# return) and walked with a small abstract state:
#   - which answers of each menu passed on the way here can have led here
#     (`reach`, most recently opened last);
#   - which variables hold a menu's result, as {value: answers giving it}
#     (`env`): the result itself, flags a helper sets per answer, constants
#     assigned afterwards (`SetFlag(TF_MENU_SELECT, 1)` on one answer's path);
#     any other assignment, or a call that may write it, drops it.
# A condition narrows the state on each side by evaluating it for each value
# a tracked variable can hold (three-valued: other operands are unknown), so
# ==, !=, <, truth tests, || and && all work, and an else gets what no earlier
# branch took. Paths join at the end of an if/switch, after a loop and at a
# loop's head (walked to a fixed point), keeping a menu only if every path
# passed it: code reachable without passing a menu, or after a loop back
# above it, gets nothing from it. break/continue/return end a path, so the
# code after an early exit gets the remaining answers. A row takes the most
# recently opened menu whose reaching answers are a proper subset of its
# answers. Calls are followed only into same-file functions referenced
# nowhere else. Anything this can't read leaves rows untagged.

BR_TOKEN_RE = re.compile(r'"(?:[^"\\]|\\.)*"|\d+(?:\.\d*)?f?|[A-Za-z_$][\w$]*|==|!=|<=|>=|&&|\|\||\S')
BR_PREC = {'||': 1, '&&': 2, '|': 3, '^': 4, '&': 5, '==': 6, '!=': 6, '<': 7, '<=': 7,
           '>': 7, '>=': 7, '+': 9, '-': 9, '*': 10, '/': 10, '%': 10}
BR_UNKNOWN = ('u',)


class BrMenu:
    """A menu the walk can follow: the values its answers give."""
    def __init__(self, values):
        self.values = frozenset(values)


def br_skip(toks, k):
    """toks[k] opens a bracket: index after its match."""
    pairs = {'(': ')', '[': ']', '{': '}'}
    stack = []
    while k < len(toks):
        t = toks[k]
        if t in pairs:
            stack.append(pairs[t])
        elif stack and t == stack[-1]:
            stack.pop()
            if not stack:
                return k + 1
        k += 1
    raise ValueError('unbalanced')


def br_expr(toks, atom):
    """Expression tree of a token list; atom(toks, k) -> (node, next k)
    reads an operand. Unreadable -> BR_UNKNOWN."""
    k = 0

    def unary():
        nonlocal k
        t = toks[k] if k < len(toks) else None
        if t in ('!', '-', '~'):
            k += 1
            return ({'!': '!', '-': 'neg', '~': 'u'}[t], unary())
        if t == '(':
            k += 1
            e = binary(1)
            if k >= len(toks) or toks[k] != ')':
                raise ValueError('no )')
            k += 1
            return e
        if t is None:
            raise ValueError('end')
        e, k = atom(toks, k)
        return e

    def binary(minp):
        nonlocal k
        left = unary()
        while k < len(toks) and BR_PREC.get(toks[k], 0) >= minp:
            op = toks[k]
            k += 1
            left = (op, left, binary(BR_PREC[op] + 1))
        return left

    try:
        e = binary(1)
        return e if k == len(toks) else BR_UNKNOWN
    except (ValueError, IndexError):
        return BR_UNKNOWN


def br_number(t):
    try:
        return float(t.rstrip('f')) if '.' in t else int(t)
    except ValueError:
        return None


def br_keys(e, out=None):
    out = set() if out is None else out
    if e[0] == 'v':
        out.add(e[1])
    elif e[0] not in ('n', 'u'):
        for x in e[1:]:
            br_keys(x, out)
    return out


def _br_truth(x):
    return None if x is None else bool(x)


def _br_val(e, key, v):
    t = e[0]
    if t == 'n':
        return e[1]
    if t == 'v':
        return v if e[1] == key else None
    if t == 'u' or len(e) < 2:
        return None
    if t == '!':
        x = _br_val(e[1], key, v)
        return None if x is None else int(not x)
    if t == 'neg':
        x = _br_val(e[1], key, v)
        return None if x is None else -x
    if t in ('&&', '||'):
        a, b = _br_truth(_br_val(e[1], key, v)), _br_truth(_br_val(e[2], key, v))
        if t == '&&':
            return 0 if a is False or b is False else (1 if a and b else None)
        return 1 if a or b else (0 if a is False and b is False else None)
    a, b = _br_val(e[1], key, v), _br_val(e[2], key, v)
    if a is None or b is None:
        return None
    try:
        return {'==': lambda: int(a == b), '!=': lambda: int(a != b), '<': lambda: int(a < b),
                '<=': lambda: int(a <= b), '>': lambda: int(a > b), '>=': lambda: int(a >= b),
                '+': lambda: a + b, '-': lambda: a - b, '*': lambda: a * b,
                '/': lambda: a / b, '%': lambda: a % b, '&': lambda: int(a) & int(b),
                '|': lambda: int(a) | int(b), '^': lambda: int(a) ^ int(b)}[t]()
    except (ZeroDivisionError, KeyError, TypeError, ValueError):
        return None


# A state: (env {key: (menu, {value: answers})}, reach ((menu, answers), ...),
# cur {menu id: menu}); None is unreachable.
BR_START = ({}, (), {})


def br_join(*states):
    out = None
    for b in states:
        if b is None:
            continue
        if out is None:
            out = b
            continue
        a = out
        env = {}
        for k, (m, mp) in a[0].items():
            o = b[0].get(k)
            if o is not None and o[0] is m:
                mp2 = dict(mp)
                for v, ans in o[1].items():
                    mp2[v] = mp2.get(v, frozenset()) | ans
                env[k] = (m, mp2)
        bpos = {id(m): (i, ans) for i, (m, ans) in enumerate(b[1])}
        reach, last = [], -1
        for m, ans in a[1]:
            hit = bpos.get(id(m))
            if hit is not None and hit[0] > last:
                reach.append((m, ans | hit[1]))
                last = hit[0]
        cur = {k: m for k, m in a[2].items() if k in b[2] and b[2][k] is m}
        out = (env, tuple(reach), cur)
    return out


def br_canon(s):
    if s is None:
        return None
    return (frozenset((k, id(m), frozenset(mp.items())) for k, (m, mp) in s[0].items()),
            tuple((id(m), a) for m, a in s[1]), frozenset((k, id(m)) for k, m in s[2].items()))


def br_restrict(s, menu, allowed):
    """s on the paths where menu's answer was in allowed."""
    env = {}
    for k, (m, mp) in s[0].items():
        if m is menu:
            mp = {v: a & allowed for v, a in mp.items() if a & allowed}
            if not mp:
                return None
        env[k] = (m, mp)
    reach = []
    for m, a in s[1]:
        if m is menu:
            a = a & allowed
            if not a:
                return None
        reach.append((m, a))
    return env, tuple(reach), s[2]


def br_refine(s, cond, truth):
    """s narrowed to the paths where cond is truth."""
    for key in br_keys(cond):
        if s is None:
            return None
        if key not in s[0]:
            continue
        m, mp = s[0][key]
        keep = frozenset().union(*[a for v, a in mp.items()
                                   if _br_truth(_br_val(cond, key, v)) in (truth, None)])
        s = br_restrict(s, m, keep)
    return s


def br_refine_pred(s, key, pred):
    if s is None or key not in s[0]:
        return s
    m, mp = s[0][key]
    return br_restrict(s, m, frozenset().union(*[a for v, a in mp.items() if pred(v)]))


class BrWalk:
    """Walks function trees and records the joined state at each statement.

    Nodes: ('s', pos, ops), ('if', [(pos, pre ops, cond, body)], else body or
    None), ('while', pos, cond, body), ('switch', pos, key or None,
    [(labels, body)]) (labels: ints and 'default'), ('break',),
    ('continue',), ('ret', pos, ops). Ops: ('open', menu or None,
    [(key, {answer value: key value} or None for the same)]), ('set', key,
    constant or None), ('copy', key, from key), ('kill', predicate on keys),
    ('cur', menu id, menu or None), ('wait', key, menu id), ('call', function
    name, key for its return value or None)."""
    def __init__(self, funcs, is_local):
        self.funcs = funcs
        self.is_local = is_local
        self.rec = {}
        self.stack = []

    def ops(self, ops, s):
        for op in ops:
            if s is None:
                return None
            env, reach, cur = s
            t = op[0]
            if t in ('open', 'wait'):
                if t == 'wait':
                    menu = cur.get(op[2])
                    binds = [(op[1], None)]
                else:
                    menu, binds = op[1], op[2]
                env = dict(env)
                reach = tuple(x for x in reach if x[0] is not menu)
                for key, f in binds:
                    env.pop(key, None)
                    if menu is not None:
                        mp = {}
                        for a in menu.values:
                            v = a if f is None else f[a]
                            mp[v] = mp.get(v, frozenset()) | {a}
                        env[key] = (menu, mp)
                if menu is not None:
                    reach += ((menu, menu.values),)
                s = env, reach, cur
            elif t == 'set':
                env = dict(env)
                old = env.pop(op[1], None)
                if op[2] is not None and old is not None:
                    env[op[1]] = (old[0], {op[2]: frozenset().union(*old[1].values())})
                s = env, reach, cur
            elif t == 'copy':
                env = dict(env)
                env.pop(op[1], None)
                if op[2] in s[0]:
                    env[op[1]] = s[0][op[2]]
                s = env, reach, cur
            elif t == 'kill':
                s = {k: v for k, v in env.items() if not op[1](k)}, reach, cur
            elif t == 'cur':
                cur = dict(cur)
                cur[op[1]] = op[2]
                s = env, reach, cur
            elif t == 'call':
                name = op[1]
                if name in self.stack:
                    s = {k: v for k, v in env.items() if self.is_local(k)}, reach, cur
                else:
                    self.stack.append(name)
                    inner = ({k: v for k, v in env.items() if not self.is_local(k)}, reach, cur)
                    fr = {'ret': []}
                    out = br_join(self.walk(self.funcs[name], inner, fr), *fr['ret'])
                    self.stack.pop()
                    if out is None:
                        return None
                    env2 = {k: v for k, v in out[0].items() if not self.is_local(k)}
                    env2.update((k, v) for k, v in env.items() if self.is_local(k))
                    env2.pop('$ret', None)
                    if op[2] is not None:
                        env2.pop(op[2], None)
                        if '$ret' in out[0]:
                            env2[op[2]] = out[0]['$ret']
                    s = env2, out[1], out[2]
        return s

    def walk(self, nodes, s, fr):
        for nd in nodes:
            if s is None:
                return None
            k = nd[0]
            if k == 's':
                self.rec[nd[1]] = br_join(self.rec.get(nd[1]), s)
                s = self.ops(nd[2], s)
            elif k == 'if':
                rem, outs = s, []
                for pos, pre, cond, body in nd[1]:
                    if rem is not None:
                        self.rec[pos] = br_join(self.rec.get(pos), rem)
                    rem = self.ops(pre, rem)
                    outs.append(self.walk(body, br_refine(rem, cond, True), fr))
                    rem = br_refine(rem, cond, False)
                outs.append(self.walk(nd[2], rem, fr) if nd[2] is not None else rem)
                s = br_join(*outs)
            elif k == 'while':
                head = s
                for _ in range(100):
                    lf = {'brk': [], 'cont': [], 'ret': fr['ret']}
                    out = self.walk(nd[3], br_refine(head, nd[2], True), lf)
                    new = br_join(s, out, *lf['cont'])
                    if br_canon(new) == br_canon(head):
                        break
                    head = new
                else:
                    raise ValueError('loop did not settle')
                s = br_join(br_refine(head, nd[2], False), *lf['brk'])
            elif k == 'switch':
                key, cases = nd[2], nd[3]
                labels = [x for c in cases for x in c[0]]
                if any(x != 'default' and not isinstance(x, int) for x in labels):
                    key = None
                explicit = {x for x in labels if x != 'default'}
                sf = {'brk': [], 'cont': fr.get('cont'), 'ret': fr['ret']}
                carry = None
                for case, body in cases:
                    ent = s
                    if key is not None:
                        ent = br_refine_pred(s, key, lambda v, c=case: v in c or (
                            'default' in c and v not in explicit))
                    carry = self.walk(body, br_join(carry, ent), sf)
                outs = [carry] + sf['brk']
                if 'default' not in labels:
                    outs.append(br_refine_pred(s, key, lambda v: v not in explicit)
                                if key is not None else s)
                s = br_join(*outs)
            elif k == 'break':
                if 'brk' in fr:
                    fr['brk'].append(s)
                return None
            elif k == 'continue':
                if fr.get('cont') is not None:
                    fr['cont'].append(s)
                return None
            elif k == 'ret':
                s = self.ops(nd[2], s)
                if s is not None:
                    fr['ret'].append(s)
                return None
        return s

    def run(self, roots):
        for name in roots:
            self.walk(self.funcs[name], BR_START, {'ret': []})


def br_tag(s):
    """(menu, answers) the state's row follows, or None."""
    if s is None:
        return None
    for m, ans in reversed(s[1]):
        if ans != m.values:
            return m, ans
    return None


def br_columns(tag, choice_row, displayed):
    """branch_key and (EN, JP) labels for a row following tag = (menu,
    answer values); displayed[side] = [(answer value, label html)] of the
    Choice row (choice_row) as shown, [] for a side with no answers.
    None if the answers don't pick a proper subset of what's shown the same
    way in both languages."""
    _menu, ans = tag
    picks = []
    for shown in displayed:
        if not shown:
            picks.append(None)
            continue
        inside = {i for i, (v, _h) in enumerate(shown) if v in ans}
        if not inside or len(inside) == len(shown):
            return None
        picks.append(inside)
    known = [p for p in picks if p is not None]
    if not known or any(p != known[0] for p in known):
        return None
    idx = sorted(known[0])
    labels = [' / '.join(displayed[side][i][1] for i in idx) if picks[side] is not None else None
              for side in (0, 1)]
    return '%d:%s' % (choice_row, ','.join(map(str, idx))), labels[0], labels[1]

# Ys X: the .ing decompile has one statement per line, and if / else if /
# else, while and switch blocks. A menu's result is what menu_wait returns
# (`var var0 = menu_wait(4);`), or for a helper its return value and, for
# the M_SELECTION ones, flags 20-23 (set for answers 1-4). Locals (varN,
# argN) belong to their function; flags and global_work are shared, and a
# call into a function that may write them (one of this file's, or a
# prelude one that sets flags) drops them.
YSX_IF_RE = re.compile(r'^if (.*) \{$')
YSX_ELSEIF_RE = re.compile(r'^\} else if (.*) \{$')
YSX_WHILE_RE = re.compile(r'^while (.*) \{$')
YSX_SWITCH_RE = re.compile(r'^switch (.*) \{$')
YSX_CASE_RE = re.compile(r'^case (-?\w+):$')
YSX_FN_RE = re.compile(r'^fn (\w+)\s*\(')
YSX_PRELUDE_FN_RE = re.compile(r'(?m)^prelude fn (\w+)\s*\(')
YSX_ASSIGN_RE = re.compile(r'^(?:var )?(\w+) = (.*);$')
YSX_RETURN_RE = re.compile(r'^return(?: (.*))?;$')
YSX_CALL_RE = re.compile(r'^(\w+)\((.*)\);$')
YSX_KEY_RE = re.compile(r'^(?:(?:flag|global_work)\(\d+\)|[A-Za-z_$][\w$]*)$')
YSX_DIRTY_RE = re.compile(r'\b(?:set_flag|reset_flag|reset_flag_range|set_global_work|menu_wait)\s*\(')
YSX_SELECTION_HELPERS = ('M_SELECTION', 'M_SELECTION_CHR', 'M_SELECTION_CHR_ENABLE_CANCEL',
                         'M_SELECTION_CHR_NO_CURSOR', 'M_SELECTION_SYS', 'M_SELECTION_CHR_VOICE')
# The values a helper's answers give, by answer slot (MENU_HELPERS).
YSX_HELPER_VALUES = {'M_MENU_YESNO_OPEN': (1, 0), 'M_MENU_3CHOICES_OPEN': (1, 2, 0)}


def ysx_shared(key):
    return key.startswith(('flag(', 'global_work('))


def ysx_helper_values(name, args):
    """Values of the answers _helper_menu lists for this call, or None."""
    _title_at, answer_at, extra = MENU_HELPERS[name]
    if extra:
        return None
    values = YSX_HELPER_VALUES.get(name, tuple(range(1, len(answer_at) + 1)))
    return [values[k] for k, i in enumerate(answer_at)
            if i < len(args) and not DEBUG_ANSWER_RE.search(_const(args[i]) or '')]


def ysx_atom(ts, k):
    t = ts[k]
    num = br_number(t)
    if num is not None:
        return ('n', num), k + 1
    if t.startswith('"'):
        return BR_UNKNOWN, k + 1
    if not re.fullmatch(r'[A-Za-z_$][\w$]*', t):
        raise ValueError(t)
    if k + 1 < len(ts) and ts[k + 1] in ('(', '['):
        end = br_skip(ts, k + 1)
        while end < len(ts) and ts[end] == '(':
            end = br_skip(ts, end)
        if t in ('flag', 'global_work') and end == k + 4 and isinstance(br_number(ts[k + 2]), int):
            return ('v', f'{t}({ts[k + 2]})'), end
        return BR_UNKNOWN, end
    return ('v', t), k + 1


def _br_lines(src):
    """[(position, line)] of a source."""
    lines, p = [], 0
    for ln in src.split('\n'):
        lines.append((p, ln))
        p += len(ln) + 1
    return lines


def ysx_branch_tree(src, menus, opens, inline_ok, selectors=frozenset()):
    """({function: tree}, root functions, [functions that can't be read]) of a
    label-stripped .ing source. menus: {position of a helper call: BrMenu or
    None}; opens: {position of a menu_open: BrMenu or None}; inline_ok(name):
    the function is referenced nowhere but its one call here."""
    lines = _br_lines(src)
    fn_names = collections.Counter(m.group(1) for m in FN_HEADER_RE.finditer(src))
    dirty = set(fn_names)
    for m in YSX_PRELUDE_FN_RE.finditer(src):
        end = src.find('\n}\n', m.start())
        body = src[m.start():end if end != -1 else len(src)]
        if '{' in body.split('\n', 1)[0] and YSX_DIRTY_RE.search(body):
            dirty.add(m.group(1))
    calls = collections.Counter()
    for _a, ln in lines:
        for m in re.finditer(r'(?<![\w.])(\w+)\(', ln):
            if m.group(1) in fn_names and not ln.lstrip().startswith(('fn ', 'prelude ')):
                calls[m.group(1)] += 1
    single = {n for n, c in calls.items() if c == 1 and fn_names[n] == 1 and inline_ok(n)}
    # A selector (see parse_script) is followed into from every call, so
    # each caller reads its pick; one called from more than one place is
    # also walked on its own, which leaves its own rows untagged.
    inline = single | {n for n in selectors if fn_names[n] == 1}

    def subst(a, raw):
        """(ops opening the helper menus in a line, the line with each helper
        call replaced by its result's key)."""
        ops, out, last = [], [], 0
        for m in MENU_HELPER_RE.finditer(raw):
            pos = a + m.start()
            end = _find_balanced(raw, m.end() - 1)
            if end == -1 or m.start() < last:
                continue
            name = m.group(1)
            menu = menus.get(pos)
            key = f'$h{pos}'
            binds = [] if name == 'M_SHOP' else [(key, None)]
            if name in YSX_SELECTION_HELPERS:
                binds += [(f'flag({20 + i})', None if menu is None else
                           {v: int(v == i + 1) for v in menu.values}) for i in range(4)]
            ops.append(('open', menu, binds))
            out.append(raw[last:m.start()] + key)
            last = end
        out.append(raw[last:])
        return ops, ''.join(out).strip()

    def cond_tree(text):
        return br_expr(BR_TOKEN_RE.findall(text), ysx_atom)

    def stmt_ops(a, raw):
        ops, t = subst(a, raw)
        for m in MENU_CREATE_RE.finditer(raw):
            args = _call_args(raw[m.start():_find_balanced(raw, m.end() - 1)])
            if args:
                ops.append(('cur', _const(args[0]), None))
        for m in MENU_OPEN_RE.finditer(raw):
            args = _call_args(raw[m.start():_find_balanced(raw, m.end() - 1)])
            if args:
                ops.append(('cur', _const(args[0]), opens.get(a + m.start())))
        r = YSX_RETURN_RE.match(t)
        if r:
            v = (r.group(1) or '').strip()
            ops.append(('copy', '$ret', v) if YSX_KEY_RE.match(v) else ('set', '$ret', None))
            return ops, True
        m = YSX_ASSIGN_RE.match(t)
        if m and not m.group(2).startswith('='):
            dst, rhs = m.group(1), m.group(2).strip()
            w = re.fullmatch(r'menu_wait\((\d+)\)', rhs)
            c = YSX_CALL_RE.match(rhs + ';')
            num = br_number(rhs)
            if w:
                ops.append(('wait', dst, int(w.group(1))))
            elif isinstance(num, int):
                ops.append(('set', dst, num))
            elif YSX_KEY_RE.match(rhs):
                ops.append(('copy', dst, rhs))
            elif c and c.group(1) in inline:
                ops.append(('call', c.group(1), dst))
            else:
                if c and c.group(1) in dirty:
                    ops.append(('kill', ysx_shared))
                ops.append(('set', dst, None))
            return ops, False
        c = YSX_CALL_RE.match(t)
        if c:
            name, args = c.group(1), _call_args(t[:-1])
            consts = [_const(x) for x in args or ()]
            if name in ('set_flag', 'reset_flag') and len(consts) == 1 and isinstance(consts[0], int):
                ops.append(('set', f'flag({consts[0]})', int(name == 'set_flag')))
            elif name == 'reset_flag_range' and len(consts) == 2 and all(isinstance(x, int) for x in consts):
                ops += [('set', f'flag({f})', 0) for f in range(consts[0], consts[1] + 1)]
            elif name == 'set_global_work' and len(consts) == 2 and isinstance(consts[0], int):
                key, v = f'global_work({consts[0]})', c.group(2).split(',', 1)[1].strip()
                if isinstance(consts[1], int):
                    ops.append(('set', key, consts[1]))
                elif YSX_KEY_RE.match(v):
                    ops.append(('copy', key, v))
                else:
                    ops.append(('set', key, None))
            elif name in inline:
                ops.append(('call', name, None))
            elif name in dirty:
                ops.append(('kill', ysx_shared))
        elif re.search(r'(?<![\w.])(\w+)\(', t) and any(
                n in dirty for n in re.findall(r'(?<![\w.])(\w+)\(', t)):
            ops.append(('kill', ysx_shared))
        return ops, False

    class Blocks:
        def __init__(self):
            self.i = 0

        def block(self, stop_case=False):
            items = []
            while self.i < len(lines):
                a, raw = lines[self.i]
                t = raw.strip()
                if not t:
                    self.i += 1
                    continue
                if t.startswith('}'):
                    return items
                if stop_case and (YSX_CASE_RE.match(t) or t == 'default:'):
                    return items
                m = YSX_IF_RE.match(t)
                if m:
                    arms = []
                    off = raw.index('if ') + 3
                    pre, ct = subst(a + off, raw[off:].rstrip()[:-2])
                    while True:
                        self.i += 1
                        arms.append((a, pre, cond_tree(ct), self.block()))
                        a, raw = lines[self.i]
                        end = raw.strip()
                        e = YSX_ELSEIF_RE.match(end)
                        if e:
                            off = raw.index('if ') + 3
                            pre, ct = subst(a + off, raw[off:].rstrip()[:-2])
                            continue
                        other = None
                        if end == '} else {':
                            self.i += 1
                            other = self.block()
                        elif end != '}':
                            raise ValueError(f'odd line {end!r}')
                        self.i += 1
                        break
                    items.append(('if', arms, other))
                    continue
                m = YSX_WHILE_RE.match(t)
                if m:
                    off = raw.index('while ') + 6
                    pre, ct = subst(a + off, raw[off:].rstrip()[:-2])
                    if pre:
                        raise ValueError('menu in a while condition')
                    self.i += 1
                    body = self.block()
                    self.i += 1
                    items.append(('while', a, cond_tree(ct), body))
                    continue
                m = YSX_SWITCH_RE.match(t)
                if m:
                    off = raw.index('switch ') + 7
                    pre, key = subst(a + off, raw[off:].rstrip()[:-2])
                    items.extend(('s', a, [op]) for op in pre)
                    key = key if YSX_KEY_RE.match(key) else None
                    self.i += 1
                    cases = []
                    while not lines[self.i][1].strip().startswith('}'):
                        lt = lines[self.i][1].strip()
                        if not lt:
                            self.i += 1
                            continue
                        c = YSX_CASE_RE.match(lt)
                        if c:
                            v = br_number(c.group(1))
                            label = v if isinstance(v, int) else c.group(1)
                        elif lt == 'default:':
                            label = 'default'
                        else:
                            raise ValueError(f'odd line in a switch {lt!r}')
                        self.i += 1
                        body = self.block(stop_case=True)
                        if cases and not cases[-1][1]:
                            cases[-1][0].append(label)
                            cases[-1][1].extend(body)
                        else:
                            cases.append(([label], body))
                    self.i += 1
                    items.append(('switch', a, key, cases))
                    continue
                if t == '{':
                    self.i += 1
                    items.extend(self.block())
                    self.i += 1
                    continue
                if t in ('break;', 'continue;'):
                    items.append((t[:-1],))
                    self.i += 1
                    continue
                ops, ret = stmt_ops(a, raw)
                items.append(('ret', a, ops) if ret else ('s', a, ops))
                self.i += 1
            return items

    funcs, roots, failed = {}, [], []
    k = 0
    while k < len(lines):
        m = YSX_FN_RE.match(lines[k][1])
        if not m:
            k += 1
            continue
        name = m.group(1)
        key = name if fn_names[name] == 1 else f'{name}#{lines[k][0]}'
        bp = Blocks()
        bp.i = k + 1
        try:
            funcs[key] = bp.block()
            if key not in single:
                roots.append(key)
        except (ValueError, IndexError) as e:
            failed.append(f'{key}: {e}')
        # The function ends at the next line that closes it at column 0.
        k += 1
        while k < len(lines) and lines[k][1] != '}':
            k += 1
        k += 1
    return funcs, roots, failed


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
    if s is None:
        return 'null'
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

    # For choice branches: a function is followed into from its one call
    # only if its name appears nowhere else (scripts of that language, tables).
    words = {}
    for lang, root in (('en', EN_ROOT), ('ja', JP_ROOT)):
        c = collections.Counter()
        for sub in DIALOGUE_SUBDIRS:
            for p in (root / sub).glob('*.ing'):
                c.update(re.findall(r'\w+', p.read_text(encoding='utf-8')))
        words[lang] = c
    tables = b''.join(p.read_bytes() for d in (JP_TBL, EN_TBL) for p in sorted(d.glob('*')) if p.is_file())

    def inline_ok(lang):
        return lambda name: words[lang][name] == 2 and name.encode() not in tables

    branch = collections.Counter()
    rows = []
    for stem in sorted(set(en_files) | set(jp_files)):
        en_d = parse_script(en_files[stem], EN_MAYA, unknown_maya, 'en',
                            inline_ok('en')) if stem in en_files else []
        jp_d = parse_script(jp_files[stem], JP_MAYA, collections.Counter(), 'ja',
                            inline_ok('ja')) if stem in jp_files else []
        pairs = align(en_d, jp_d)
        unpaired = sum(1 for e, j in pairs if e is None or j is None)
        if unpaired:
            print(f'WARN {stem}: {unpaired} unpaired rows (EN={len(en_d)} JP={len(jp_d)})',
                  file=sys.stderr)
            stats['unpaired'] += unpaired
        row = 0
        shown = {}           # id(BrMenu) -> (its row, [(value, html)] shown)
        tagged = []          # (row values, EN tag, JP tag)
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
                    rows.append([GAME_ID, stem, scene, row, CHOICE_NAMES[0],
                                 render_choice(en_c, False), render_choice(en_c, True),
                                 CHOICE_NAMES[1], render_choice(jp_c, False),
                                 render_choice(jp_c, True), '', '', None, None, None])
                    for d, c in ((e, en_c), (j, jp_c)):
                        if d[6] is not None:
                            # What render_choice shows.
                            shown[id(d[6])] = (row, [(v, h) for v, h in zip(
                                d[6].order, (render([clean_line(x)], True) for x in c[1])) if h], scene)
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
            rows.append([GAME_ID, stem, scene, row, eng, render(en_lines, False),
                         render(en_lines, True), jpn, render(jp_lines, False),
                         render(jp_lines, True), '', icon, None, None, None])
            tagged.append((rows[-1], e, j))
        stats['files'] += bool(row)
        menus_here = collections.defaultdict(set)
        for r, e, j in tagged:
            # Each language's script is read on its own; both must agree.
            got = []
            for side, d in ((0, e), (1, j)):
                tag = d[7] if d else None
                if tag is None or id(tag[0]) not in shown:
                    got.append(None)
                    continue
                choice_row, displayed, choice_scene = shown[id(tag[0])]
                if r[2] != choice_scene:
                    # A menu shown from more than one place (a selector
                    # called twice) has its Choice row at the first call
                    # only; branches at the others would point at a menu
                    # that isn't there.
                    branch['other scene'] += 1 if side == 0 or not e else 0
                    got.append(None)
                    continue
                got.append(br_columns(tag, choice_row, [displayed, []] if side == 0 else [[], displayed]))
            if e and j and (got[0] and got[0][0]) != (got[1] and got[1][0]):
                branch['EN/JP disagree'] += 1
                continue
            if got[0] or got[1]:
                key = (got[0] or got[1])[0]
                r[12:15] = [key, got[0][1] if got[0] else None, got[1][2] if got[1] else None]
                branch['rows'] += 1
                menus_here[key.split(':')[0]].update(key.split(':')[1].split(','))
        branch['tagged menus'] += len(menus_here)
        branch['tagged answers'] += sum(len(v) for v in menus_here.values())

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
                         render(jp_lines, False), render(jp_lines, True), '', portrait(cid, '', ''),
                         None, None, None))
    stats['active voice rows'] = row

    cols = ('game_id, fname, scene, row, eng_chr_name, eng_search_text, eng_html_text, '
            'jpn_chr_name, jpn_search_text, jpn_html_text, op_name, pc_icon_html, '
            'branch_key, eng_branch_text, jpn_branch_text')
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
    print(f'choice branches: {branch["tagged menus"]} of {stats["choices"]} menus have tagged rows, '
          f'{branch["tagged answers"]} answers; {branch["rows"]} rows tagged; EN/JP '
          f'disagreements (left untagged): {branch["EN/JP disagree"]}; left untagged in '
          f'another scene than their menu: {branch["other scene"]}', file=err)


if __name__ == '__main__':
    sys.stdout.reconfigure(encoding='utf-8')
    sys.stderr.reconfigure(encoding='utf-8')
    main()
