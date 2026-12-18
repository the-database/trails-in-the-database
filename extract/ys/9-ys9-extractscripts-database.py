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

Choice branches: a row that only some of a menu's answers lead to gets
branch_key ('<Choice row>:<answer indexes>') and those answers' labels in
eng_branch_text / jpn_branch_text (each language's scripts walked on their own and a tag kept only where they agree; see branches()).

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
# A yes/no prompt's result: 1 for yes, 0 for no, in the order YES_NO lists them.
YES_NO_NUMBERS = [1, 0]
# The work variable a cutscene menu's answer is in (MayaImposeEnd sets it).
IMPOSE_VAR = 19
# Control flow (see branches()): Celceta's, but a switch is 0x8083 (value,
# count, then count distances, each from its own argument: the default's,
# else the switch's end, then each case's), its cases 0x8088 (value), 0x8089
# the default, and a break's distance is in 0x8086's six bytes (an int
# argument, or zeros where the compiler left none). An if is 0x8080
# (condition, length of its body), an else-if 0x8081 (the same), an else
# 0x8082 (length); 0x8087 closes each but the last ones of a function, and a
# false condition jumps past it. 0x8085 (distance) is a jump, back for a
# loop. 0x804e (thread, length) starts a thread running the commands that
# follow, up to the 0x8000 (return) ending them, and goes on past them.
# 0x802c (variable, value) sets a work variable. Distances count from the
# command's end. A menu's result is in the work variable its first argument
# names.
FLOW_OPS = {'IF': 0x8080, 'ELIF': 0x8081, 'ELSE': 0x8082, 'SWITCH': 0x8083, 'JUMP': 0x8085,
            'BREAK': 0x8086, 'END': 0x8087, 'CASE': 0x8088, 'DEFAULT': 0x8089, 'RETURN': 0x8000,
            'SET': 0x802c, 'THREAD': 0x804e, 'TABLE': True, 'CALLS': {0x804f, 0x8054, 0x814f, 0x8156}}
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


def flow(data, off, size):
    """The commands() of a function as Code commands: (offset, end, opcode,
    args, extra), offsets from the function's start, expressions as
    ('expr', tokens); extra is, for a switch, each argument's offset (None
    for those not ints), and for a break its distance, or None."""
    p, end = off, off + size
    out = []
    while p < end:
        tag, = struct.unpack_from('<H', data, p)
        p += 2
        if tag == ARG_INT:
            out[-1][3].append(struct.unpack_from('<i', data, p)[0])
            out[-1][4].append(p - 2 - off)
            p += 4
        elif tag == ARG_FLOAT:
            out[-1][3].append(struct.unpack_from('<f', data, p)[0])
            out[-1][4].append(None)
            p += 4
        elif tag in (ARG_STR, ARG_EXPR):
            n, = struct.unpack_from('<I', data, p)
            raw = data[p + 4:p + 4 + n]
            out[-1][3].append(raw.decode(ENC, 'replace') if tag == ARG_STR else ('expr', expr_tokens(raw)))
            out[-1][4].append(None)
            p += 4 + n
        elif tag == ARG_LINES:
            count, total = struct.unpack_from('<II', data, p)
            blob = data[p + 8 + 4 * count:p + 8 + 4 * count + total]
            out[-1][3].append([x.decode(ENC, 'replace') for x in blob.split(b'\x01')[:count]])
            out[-1][4].append(None)
            p += 8 + 4 * count + total
        elif tag == 0:
            continue
        elif tag == OP_FIXED6:
            t, n = struct.unpack_from('<Hi', data, p)
            out.append([p - 2 - off, 0, tag, [], n if t == ARG_INT else None])
            p += 6
        elif tag & 0x8000:
            out.append([p - 2 - off, 0, tag, [], []])
        else:
            raise ValueError(f'unknown tag {tag:#x} at {p - 2:#x}')
        out[-1][1] = p - off
    return [tuple(c[:4]) + (c[4] if c[2] in (FLOW_OPS['SWITCH'], OP_FIXED6) else None,) for c in out]


def parse_flow(path):
    """[(function, its flow(), size)] of a script, as parse_script()."""
    data = path.read_bytes()
    return [(name, flow(data, off, size), size) for name, off, size in functions(data)]


# --- Choice branches ---------------------------------------------------------

class Unresolved(Exception):
    """Control flow the walk can't follow: a jump into no command, or a test
    of a menu's result after a call or a set may have changed it."""


# Expression bytecode: postfix tokens. Values the walk can't know are None.
EXPR_INT, EXPR_FLOAT, EXPR_STR, EXPR_END = 0x1a, 0x1b, 0x2c, 0x1d
EXPR_VAR = 0x1f                 # work variable: index -> value
EXPR_NOT, EXPR_SUB, EXPR_EQ, EXPR_AND, EXPR_OR = 0x02, 0x07, 0x0e, 0x10, 0x12
EXPR_UNKNOWN_ARITY = {0x29: 0, 0x20: 1, 0x22: 1, 0x23: 1, 0x2d: 1, 0x34: 1, 0x35: 1, 0x48: 1,
                      0x01: 2, 0x05: 2, 0x06: 2, 0x09: 2, 0x0a: 2, 0x0c: 2, 0x0d: 2, 0x21: 2}


def expr_tokens(raw):
    """Postfix tokens of an expression argument, or None if it doesn't parse."""
    out, p = [], 0
    try:
        while p < len(raw):
            t, = struct.unpack_from('<H', raw, p)
            p += 2
            if t in (EXPR_INT, EXPR_FLOAT):
                out.append(('n', struct.unpack_from('<i' if t == EXPR_INT else '<f', raw, p)[0]))
                p += 4
            elif t == EXPR_STR:
                n, = struct.unpack_from('<I', raw, p)
                out.append(('n', None))
                p += 4 + n
            else:
                out.append(t)
    except struct.error:
        return None
    return out


def evaluate(tokens, var=None, value=None):
    """An expression's value when work variable `var` holds `value` (None:
    unknown) and everything else is unknown; None if it can't be known."""
    if tokens is None:
        return None
    st = []
    try:
        for t in tokens:
            if isinstance(t, tuple):
                st.append(t[1])
            elif t == EXPR_END:
                break
            elif t == EXPR_VAR:
                i = st.pop()
                st.append(value if var is not None and i == var and value is not OTHER else None)
            elif t == EXPR_NOT:
                a = st.pop()
                st.append(None if a is None else int(not a))
            elif t in (EXPR_SUB, EXPR_EQ):
                b, a = st.pop(), st.pop()
                st.append(None if a is None or b is None else (a - b if t == EXPR_SUB else int(a == b)))
            elif t in (EXPR_AND, EXPR_OR):
                b, a = st.pop(), st.pop()
                if t == EXPR_AND:
                    st.append(0 if a == 0 or b == 0 else None if a is None or b is None else 1)
                else:
                    st.append(1 if (a not in (None, 0)) or (b not in (None, 0))
                              else None if a is None or b is None else 0)
            elif t in EXPR_UNKNOWN_ARITY:
                for _ in range(EXPR_UNKNOWN_ARITY[t]):
                    st.pop()
                st.append(None)
            else:
                return None
    except IndexError:
        return None
    return st[-1] if len(st) == 1 else None


ANY = object()      # switch value for a case reached by falling into it
OTHER = object()    # a menu result variable's value after another menu set it


class Code:
    """One function's commands, [(offset, end, opcode, args)] with offsets
    from the function's start and expression arguments as ('expr', tokens),
    for walking its control flow. `ops` names the flow opcodes (FLOW_OPS)."""

    def __init__(self, cmds, size, ops, menus):
        self.cmds, self.size, self.ops = cmds, size, ops
        self.menus = menus      # {menu command: its result variable}
        self.at = {c[0]: i for i, c in enumerate(cmds)}
        self.strict = False

    def index(self, off):
        if off == self.size:
            return None             # the function's end
        if off not in self.at:
            raise Unresolved(off)
        return self.at[off]

    def chain_end(self, i):
        """Where an if's true branch continues: past its else-ifs and else."""
        while True:
            off, end, op, args, _ = self.cmds[i]
            t = end + args[-1]
            if op == self.ops['ELSE']:
                return t
            j = self.index(t)
            if j is None or self.cmds[j][2] not in (self.ops['ELIF'], self.ops['ELSE']):
                return t
            i = j

    def fall(self, i, value):
        """Successors of falling off command i."""
        off = self.cmds[i][1]
        j = self.index(off)
        if j is None:
            return []
        op = self.cmds[j][2]
        if op in (self.ops['ELIF'], self.ops['ELSE']):
            return self.jump(self.chain_end(j), value)
        if op == self.ops['CASE']:
            return [(j, value, ANY)]
        return [(j, value, None)]

    def jump(self, off, value, sw=None):
        j = self.index(off)
        return [] if j is None else [(j, value, sw)]

    def test(self, args, var, value):
        tokens = expr_of(args, 0)
        if value is None and self.strict and reads(tokens, var):
            raise Unresolved('result tested after it was lost')
        return evaluate(tokens, var, value)

    def succ(self, i, var, value, sw):
        """[(command, value, switch value)] after command i, with work
        variable `var` holding `value` (None: unknown)."""
        off, end, op, args, extra = self.cmds[i]
        o = self.ops
        if i in self.menus:
            if self.menus[i] == var:
                value = OTHER
            return self.fall(i, value)
        if op == o['RETURN']:
            return []
        if op in (o['IF'], o['ELIF']):
            c = self.test(args, var, value)
            out = []
            if c is None or c:
                out += self.fall(i, value)
            if c is None or not c:
                out += self.jump(end + args[-1], value)
            return out
        if op == o['ELSE'] or op == o['DEFAULT']:
            return self.fall(i, value)
        if op == o['JUMP']:
            return self.jump(end + args[-1], value)
        if op == o['THREAD']:
            # A thread's body, which runs alongside and ends with a return.
            return self.fall(i, value) + self.jump(end + args[-1], value)
        if op == o['SWITCH']:
            x = self.test(args, var, value)
            if not o['TABLE']:
                return [(i + 1, value, x)] if i + 1 < len(self.cmds) else []
            # [expression, count, default, case...]: offsets from the
            # number's own position (the command's extra field).
            pos = extra
            targets = [p + v for p, v in zip(pos[2:], args[2:])]
            default = targets[0]
            out, matched = [], False
            for t in targets[1:]:
                j = self.index(t)
                if j is None or self.cmds[j][2] != o['CASE']:
                    raise Unresolved(t)
                v = evaluate(expr_of(self.cmds[j][3], 0))
                if x is None or v is None or v == x:
                    out += self.fall(j, value)
                    matched = matched or (x is not None and v == x)
            if not matched:
                out += self.jump(default, value)
            return out
        if op == o['CASE']:
            if o['TABLE']:
                return self.fall(i, value)
            v = args[0]
            out = []
            if sw is None or sw is ANY or sw == v:
                out += self.fall(i, value)
            if sw is None or sw is ANY or sw != v:
                out += self.jump(end + args[-1], value, sw if sw is not ANY else None)
            return out
        if op == o['BREAK']:
            if o['TABLE']:
                if extra is None:
                    raise Unresolved(off)
                return self.jump(end + extra, value)
            return self.jump(end + args[-1], value)
        if op == o['SET'] and len(args) >= 2 and evaluate(expr_of(args, 0)) == var:
            value = evaluate(expr_of(args, 1), var, value)
        elif op in o['CALLS'] and value is not None:
            value = None
        return self.fall(i, value)


def expr_of(args, k):
    a = args[k] if k < len(args) else None
    if isinstance(a, tuple) and a and a[0] == 'expr':
        return a[1]
    if isinstance(a, int):
        return [('n', a), EXPR_END]
    return None


def reads(tokens, var):
    return tokens is not None and any(a == ('n', var) and b == EXPR_VAR for a, b in zip(tokens, tokens[1:]))


def walk(code, start, var, value, marks, stop=None):
    """The commands in `marks` reached after menu command `start` with its
    result variable `var` holding `value`, up to a return, the function's end
    or a jump back to the menu or above it; with start None, from the
    function's start with `var` unknown, up to command `stop`."""
    found, seen = set(), set()
    code.strict = start is not None
    stack = code.fall(start, value) if start is not None else [(0, None, None)]
    while stack:
        st = stack.pop()
        i = st[0]
        if st in seen or i == stop or (start is not None and i <= start):
            continue
        seen.add(st)
        if i in marks:
            found.add(i)
        stack += code.succ(i, var, st[1], st[2])
    return found


def branches(scenes, stats):
    """{talk box: (Choice box, frozenset of answer numbers)} of one script.

    Each menu is walked once per answer number with its result variable
    holding it: a test of the variable takes only the edges that number
    takes, any other test both (as does one after another menu set the
    variable). A walk ends at a return, the function's end and a jump back
    to the menu or above it (a loop asking again). A box reached by some of
    the answers but not all is tagged with them, unless the function also
    reaches it from its start without passing the menu. A box several menus
    tag keeps the innermost one's tag (a menu inside another's answer), and
    none if they aren't nested. Calls aren't followed, and a menu whose walk
    meets flow it can't follow gets no tags."""
    tags = collections.defaultdict(dict)        # box -> {menu: numbers}
    nested = collections.defaultdict(set)       # menu -> menus it is inside
    for scene, (code, talks, menus) in enumerate(scenes):
        marks = set(talks) | set(menus)
        for show, (box, var, numbers) in menus.items():
            if box is None:
                continue
            stats['menus'] += 1
            every = frozenset(numbers)
            if len(every) < 2:
                stats['menus with one answer number (untagged)'] += 1
                continue
            try:
                bypassed = walk(code, None, var, None, marks, stop=show)
                reach = collections.defaultdict(set)
                for n in every:
                    for t in walk(code, show, var, n, marks):
                        reach[t].add(n)
            except Unresolved:
                stats['menus with flow not followed (untagged)'] += 1
                continue
            for t, ns in reach.items():
                if ns < every:
                    if t in bypassed:
                        stats['boxes also reached without the menu (untagged)'] += 1
                    elif t in talks:
                        tags[talks[t]][box] = frozenset(ns)
                    elif menus[t][0] is not None:
                        nested[menus[t][0]].add(box)
    out = {}
    for t, ts in tags.items():
        inner = [m for m in ts if all(o == m or o in outer(m, nested) for o in ts)]
        if not inner:
            stats['boxes reached from two menus (untagged)'] += 1
            continue
        out[t] = (inner[0], ts[inner[0]])
    return out


def outer(menu, nested):
    """The menus `menu` is inside, directly or not."""
    out, todo = set(), [menu]
    while todo:
        for m in nested[todo.pop()]:
            if m not in out:
                out.add(m)
                todo.append(m)
    return out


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
    if s is None:
        return 'null'
    return "'" + str(s).replace("'", "''") + "'"


# --- Main -------------------------------------------------------------------

def main():
    err = sys.stderr
    stems = sorted(p.stem for p in (ROOT / 'script').glob('*.bin') if not SKIP_FILE_RE.match(p.stem))
    scripts = {lang: {s: parse_script(ROOT / f'script{DIRS[lang]}' / f'{s}.bin') for s in stems}
               for lang in LANGS}
    flows = {lang: {s: parse_flow(ROOT / f'script{DIRS[lang]}' / f'{s}.bin') for s in stems}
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

    def boxes(cmds, lang, stem, func, fl=None):
        """([(character id, speaker or None, lines, index)], talks, menus) of
        one function, given its flow() `fl` for the menus' numbers: talks is
        {talk command: box}, menus {menu command: (its box or None, result
        variable, its answers' numbers)}, for branches()."""
        out, set_name, renames, menu, numbers = [], None, {}, [], []
        talks, menu_at = {}, {}
        menus = not DEBUG_MENU_FUNC_RE.match(func)
        for at, (op, args) in enumerate(cmds):
            call = args[0] if op == OP_CALL and args else None
            if op == OP_MENU or call == IMPOSE_BEGIN:
                menu, numbers = [], []
            elif op == OP_CHOICE:
                answers = [a for a in args[1:] if isinstance(a, str)]
                menu += answers
                numbers += [evaluate(expr_of(fl[at][3], 0)) if fl else None] * len(answers)
            elif op == OP_SHOW_MENU or call == IMPOSE_END:
                var = IMPOSE_VAR if call == IMPOSE_END else evaluate(expr_of(fl[at][3], 0)) if fl else None
                menu_at[at] = (None, var, [])
                if menu:
                    if menus:
                        menu_at[at] = (len(out), var, numbers)
                        out.append((CHOICE, CHOICE_NAMES[lang == 'ja'], ('', menu), len(out)))
                    menu, numbers = [], []
            elif op in OP_YES_NO:
                var = args[0] if args and isinstance(args[0], int) else None
                menu_at[at] = (None, var, [])
                if menus and len(args) >= 2 and isinstance(args[1], str):
                    menu_at[at] = (len(out), var, YES_NO_NUMBERS)
                    out.append((CHOICE, CHOICE_NAMES[lang == 'ja'], (args[1], YES_NO[lang]), len(out)))
            elif op == OP_SET_NAME and args and isinstance(args[0], str):
                set_name = None if args[0] == '' else args[0].strip(' \u3000')
            elif op == OP_RENAME and len(args) >= 2 and isinstance(args[1], str):
                renames[args[0]] = args[1]
            elif op == OP_TALK and args and isinstance(args[0], str) and isinstance(args[-1], list):
                lines = args[-1]
                talks[at] = len(out)
                out.append((args[0], speaker(args[0], lang, stem, func, set_name, renames,
                                             voice_of(lines)), lines, len(out)))
            elif op == OP_REMARK and len(args) >= 2 and isinstance(args[1], str):
                cid = args[0]
                talks[at] = len(out)
                out.append((cid, speaker(cid, lang, stem, func, set_name, renames, None) or '',
                            [args[1]], len(out)))
        return out, talks, menu_at

    stats = collections.Counter()
    bstats = collections.Counter()      # choice branches
    unknown = collections.Counter()
    rows = []
    branch_of = {}      # row index -> (branch_key, eng_branch_text, jpn_branch_text)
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
            code = {}
            en_flows = {name: (fl, size) for name, fl, size in flows['en'][stem]}
            for lang, cmds, (fl, size) in (('ja', jcmds, flows['ja'][stem][scene][1:]),
                                           ('en', en_funcs.get(func, []), en_flows.get(func, ([], 0)))):
                assert [c[2] for c in fl] == [op for op, _ in cmds]
                code[lang] = Code(fl, size, FLOW_OPS, {}) if fl else None
            jb, jtalks, jmenus = boxes(jcmds, 'ja', stem, func, code['ja'] and code['ja'].cmds)
            eb, etalks, emenus = boxes(en_funcs.get(func, []), 'en', stem, func, code['en'] and code['en'].cmds)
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
            row_of = {'ja': {}, 'en': {}}       # box -> its row's index in rows
            for j, e in pairs:
                cid = (j or e)[0]
                before = row
                row = add(stem, scene, row, cid, (j[1] if j else '', e[1] if e else ''),
                          e[2] if e else [], j[2] if j else [])
                if row != before:
                    for lang, b in (('ja', j), ('en', e)):
                        if b:
                            row_of[lang][b[3]] = len(rows) - 1

            # Choice branches: each language's script is walked on its own,
            # and a row keeps a tag only if both agree on it.
            tags = {}           # lang -> {row index: (Choice row index, numbers shown)}
            for lang, bx, talks, menus in (('ja', jb, jtalks, jmenus), ('en', eb, etalks, emenus)):
                tags[lang] = {}
                if code[lang] is None:
                    continue
                code[lang].menus = {at: m[1] for at, m in menus.items()}
                numbers = {m[0]: m[2] for m in menus.values() if m[0] is not None}
                for k, (box, ns) in branches([(code[lang], talks, menus)],
                                             bstats if lang == 'ja' else collections.Counter()).items():
                    if k in row_of[lang] and box in row_of[lang]:
                        shown = [n for n, x in zip(numbers[box], bx[box][2][1]) if render([x], lang)[1]]
                        tags[lang][row_of[lang][k]] = (row_of[lang][box], shown, ns)
            for r in set(tags['ja']) | set(tags['en']):
                tj, te = tags['ja'].get(r), tags['en'].get(r)
                if tj is None or te is None or tj[0] != te[0] or tj[2] != te[2]:
                    bstats['rows the languages tag differently (untagged)'] += 1
                    continue
                if tj[1] != te[1]:
                    bstats['menus whose answers differ between the languages (untagged)'] += 1
                    continue
                picks = [i for i, n in enumerate(tj[1]) if n in tj[2]]
                crow = rows[tj[0]]
                labels = {}
                for lang, col in (('en', 6), ('ja', 9)):
                    answers = re.findall(r'<div>(.*?)</div>',
                                         re.sub(r'<div class="choices-title">.*?</div>', '', crow[col]))
                    labels[lang] = ' / '.join(answers[i] for i in picks) if answers else None
                branch_of[r] = (f'{crow[3]}:{",".join(map(str, picks))}', labels['en'], labels['ja'])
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
            'jpn_chr_name, jpn_search_text, jpn_html_text, op_name, pc_icon_html, '
            'branch_key, eng_branch_text, jpn_branch_text')
    rows = [r + branch_of.get(i, (None, None, None)) for i, r in enumerate(rows)]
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
    tagged = [r for r in rows if r[12]]
    bstats['rows tagged'] = len(tagged)
    bstats['menus with tagged rows'] = len({(r[1], r[12].split(':')[0]) for r in tagged})
    bstats['answers with tagged rows'] = len({(r[1], r[12].split(':')[0], a) for r in tagged
                                              for a in r[12].split(':')[1].split(',')})
    print('choice branches: ' + '; '.join(f'{k}: {v}' for k, v in sorted(bstats.items())), file=err)


if __name__ == '__main__':
    sys.stdout.reconfigure(encoding='utf-8')
    sys.stderr.reconfigure(encoding='utf-8')
    main()
