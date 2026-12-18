"""Extract Ys: Memories of Celceta (game 4) dialogue into celceta.sql.

Celceta is Falcom's retelling of Ys IV, so it takes id 4. It reads the Steam
install directly (`YSC_DIR`, default the Steam folder); nothing needs
unpacking. Under `lang/ja/` and `lang/en/`:

  - `script/*.bin`: compiled scripts, magic `YS7_SCP`. A u32 function count
    at 0x14, then 40-byte headers (name[32], size, offset). A function body
    is a stream of u16 opcodes (all 0x8xxx) followed by their arguments, each
    tagged: 0x82dd int32, 0x82de float, 0x82df string (u32 length, bytes),
    0x82e0 expression (u32 length, bytes). Strings are Shift-JIS in both
    languages: the English text borrows a few symbols (♪, ♥) from it. The
    two languages' scripts have the same functions and commands in the same
    order, so lines pair one to one.
  - `map/<map>/<map>.arb`: one per map. Its strings (0xff7f, u32 length,
    bytes with a NUL) list the map's characters as handle, display name,
    kind (`NPC`, ...); the script's speaker codes are those handles. A u32
    behind tag 0x4002, 14 bytes after the `--------` marker, is the map's
    place, an index into the MN_ list in `inc/flag.h`.
  - `text/mapname.tbb`: each MN_ id followed by its place name.

Dialogue is opcode 0x8040 (speaker handle, three lines) and 0x8041 (floating
text: voices in Adol's head, inscriptions; three ints, then ten lines).
0x803f sets the name shown for the lines that follow ('' restores the
speaker's own name, ' ' shows none). A choice is 0x8035 (a new menu), 0x8036
(number, text) per answer, some inside if/else blocks, and 0x8037, which
shows it; it is one row there, its speaker Choice / 選択肢 (so all of them
can be listed) and its answers listed (CHOICE_HTML). A 0x8035 while a menu
is still unshown (an if block clearing it) keeps that menu's answers.
Celceta has no yes/no prompt opcode: a menu's question is the box before
it. The party's handles aren't in any
map file, so their names are in PARTY. `UNDEF` is narration.

A box with a portrait opens with a face code, `#<face>F` (the same in both
languages), and the portrait is `visual/f_<face>.itp`. `ys-portraits.py
celceta` converts those to `itp/4/f_<face>.webp`, which pc_icon_html names;
boxes without a code (minor characters, narration) have none, as in the game.

Choice branches: a row that only some of a menu's answers lead to gets
branch_key ('<Choice row>:<answer indexes>') and those answers' labels in
eng_branch_text / jpn_branch_text (each language's scripts walked on their own and a tag kept only where they agree; see branches()).

Writes celceta.sql, celceta-places.sql and celceta-game.sql to the current
directory.
"""

import collections
import os
import re
import struct
import sys
from pathlib import Path

GAME_ID = 4
GAME_ROW = ('Ys: Memories of Celceta', 'Ys: Celceta no Jukai', 'イース セルセタの樹海')

ROOT = Path(os.environ.get(
    'YSC_DIR', r'C:\Program Files (x86)\Steam\steamapps\common\Ys Memories of Celceta'))
LANGS = ('ja', 'en')
ENC = 'cp932'
# The developers' test menu.
SKIP_FILES = {'test'}

OP_TALK, OP_FLOAT, OP_SET_NAME, OP_CHOICE = 0x8040, 0x8041, 0x803f, 0x8036
OP_MENU, OP_SHOW_MENU = 0x8035, 0x8037
ARG_INT, ARG_FLOAT, ARG_STR, ARG_EXPR = 0x82dd, 0x82de, 0x82df, 0x82e0
# Control flow (see branches()). An if is 0x8080 (condition, length of its
# body), an else-if 0x8081 (the same), an else 0x8082 (length); 0x8087 closes
# each, and a false condition jumps past it. A switch is 0x8083 (value), its
# cases 0x8088 (value, distance to the next case), 0x8089 the default, 0x8086
# (distance) a break; 0x8085 (distance) a jump, back for a loop. 0x804e
# (thread, length) starts a thread running the commands that follow, up to
# the 0x8000 (return) ending them, and goes on past them. 0x802c (variable,
# value) sets a work variable. Distances count from the command's end.
FLOW_OPS = {'IF': 0x8080, 'ELIF': 0x8081, 'ELSE': 0x8082, 'SWITCH': 0x8083, 'JUMP': 0x8085,
            'BREAK': 0x8086, 'END': 0x8087, 'CASE': 0x8088, 'DEFAULT': 0x8089, 'RETURN': 0x8000,
            'SET': 0x802c, 'THREAD': 0x804e, 'TABLE': False, 'CALLS': {0x804f, 0x8053, 0x8054, 0x8113, 0x8114}}

CHOICE = 'CHOICE'               # the speaker code of a choice's row
CHOICE_NAMES = ('Choice', '選択肢')
NARRATION = {'UNDEF', 'PLAYER1'}
CHOICE_HTML = '<div class="choices">{}</div>'
PARTY = {
    'ADOL': ('Adol', 'アドル'),
    'DUREN': ('Duren', 'デュレン'),
    'CARNA': ('Karna', 'カーナ'),
    'OZMA': ('Ozma', 'オズマ'),
    'CANLILICA': ('Calilica', 'カンリリカ'),
    'FRIDA': ('Frieda', 'フリーダ'),
    'REMNOS': ('Remnos', 'レムノス'),
    'RIESA': ('Leeza', 'リーザ'),
}

# Text codes: #<n>F face, #<n>C colour, #<n>V voice, #<n>S size, ... A
# reading is `base#<n>Rreading#R`, base being the kanji just before it.
FACE_RE = re.compile(r'#(\d{5})F')
PORTRAIT_HTML = '<img class="itp-ys" width="160" height="160" src="itp/{game}/f_{face}.webp?v=2"/>'
RUBY_RE = re.compile(r'([\u3400-\u9fff々〆ヶ]+)#\d+R([^#]*)#R')
CODE_RE = re.compile(r'#-?\d*[A-Za-z]')
RUBY_OPEN, RUBY_SEP, RUBY_CLOSE = '\x01', '\x02', '\x03'
RUBY_MARK_RE = re.compile(r'\x01([^\x01-\x03]*)\x02([^\x01-\x03]*)\x03')
# Animal speech, which the party reads only with the Sacred Beast Collar: `#2r`
# switches to the rune font until `#0r`, across the box's lines (the Roos'
# Nest, mp6210 and mp6210m, and the frogs of sd3110, the Frogs' Inn). The site
# shows it in Celceta's runes (ys-roo-font.py) until clicked, as for Origin.
FONT_RE = re.compile(r'#(\d+)r')
ROO_OPEN, ROO_CLOSE = '\x04', '\x05'
EMPTY_ROO_RE = re.compile(r'\x04(\s*)\x05')
ROO_HTML = ('<span class="roo roo-runes roo-ysc" role="button" tabindex="0" '
            'title="Runes: click to read">')
WHITESPACE_RE = re.compile(r'\s+')
# An English word split across lines: `enthu-` / `siasm`.
SPLIT_WORD_RE = re.compile(r'([A-Za-z]+)-$')
WORD_RE = re.compile(r"[A-Za-z]+")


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


def flow(data, off, size):
    """The commands() of a function as Code commands: (offset, end, opcode,
    args, None), offsets from the function's start, expressions as
    ('expr', tokens)."""
    p, end = off, off + size
    out = []
    while p < end:
        tag, = struct.unpack_from('<H', data, p)
        p += 2
        if tag == ARG_INT:
            out[-1][3].append(struct.unpack_from('<i', data, p)[0])
            p += 4
        elif tag == ARG_FLOAT:
            out[-1][3].append(struct.unpack_from('<f', data, p)[0])
            p += 4
        elif tag in (ARG_STR, ARG_EXPR):
            n, = struct.unpack_from('<I', data, p)
            raw = data[p + 4:p + 4 + n]
            out[-1][3].append(raw.decode(ENC, 'replace') if tag == ARG_STR else ('expr', expr_tokens(raw)))
            p += 4 + n
        else:
            out.append([p - 2 - off, 0, tag, [], None])
        out[-1][1] = p - off
    return [tuple(c) for c in out]


def clean_line(s):
    def park(m):
        base, reading = m.group(1), m.group(2).strip(' \u3000')
        # A reading of only dots marks emphasis, not a reading.
        if not reading.strip('・'):
            return base
        return RUBY_OPEN + base + RUBY_SEP + reading + RUBY_CLOSE
    s = CODE_RE.sub('', RUBY_RE.sub(park, s))
    s = EMPTY_ROO_RE.sub(r'\1', s.strip(' \u3000'))
    # The decoder maps Shift-JIS NEC `♥` onto `㈱` (see the Trails extractors).
    return s.replace('㈱', '♥').strip(' \u3000')


def mark_roo(raw):
    """A box's lines with their rune-font stretches between ROO_OPEN and
    ROO_CLOSE, each line closing its own."""
    out, on = [], False
    for s in raw:
        parts = FONT_RE.split(s)
        line = (ROO_OPEN if on else '') + parts[0]
        for font, text in zip(parts[1::2], parts[2::2]):
            if (font == '2') != on:
                on = not on
                line += ROO_OPEN if on else ROO_CLOSE
            line += text
        out.append(line + (ROO_CLOSE if on else ''))
    return out


def parse_script(path):
    """Dialogue of one script as (boxes, scenes). A box is (scene, speaker
    code, lines, name override, face, values): scene is the function's
    index; override is None, or the name 0x803f set ('' for none shown); face
    is the box's face code, or None; values, for a choice, its answers'
    numbers (one per line), else None. A scene is (Code, {talk command: box},
    {menu command: (its box or None, result variable, numbers)}), for
    branches()."""
    data = path.read_bytes()
    out, scenes = [], []
    for scene, (_name, off, size) in enumerate(functions(data)):
        override = None
        answers = None          # the open menu's answers (number, text), until it shows
        cmds, plain = flow(data, off, size), commands(data, off, size)
        assert [c[2] for c in cmds] == [op for op, _ in plain]
        talks, menus = {}, {}
        for at, (op, args) in enumerate(plain):
            if op == OP_MENU:
                if answers is None:
                    answers = []
            elif op == OP_CHOICE:
                number = args[0] if args and isinstance(args[0], int) else None
                answers = (answers or []) + [
                    (number, ' '.join(clean_line(x) for x in mark_roo([a])))
                    for a in args if isinstance(a, str)]
            elif op == OP_SHOW_MENU:
                shown = [(n, x) for n, x in answers or [] if x]
                box = None
                if shown:
                    box = len(out)
                    out.append((scene, CHOICE, [x for _, x in shown], None, None, [n for n, _ in shown]))
                var = args[0] if args and isinstance(args[0], int) else None
                menus[at] = (box, var, [n for n, _ in shown])
                answers = None
            elif op == OP_SET_NAME and args and isinstance(args[0], str):
                name = args[0]
                override = None if name == '' else name.strip(' \u3000')
            elif op == OP_TALK and args:
                raw = [a for a in args[1:] if isinstance(a, str)]
                face = FACE_RE.search(''.join(raw))
                lines = [clean_line(a) for a in mark_roo(raw)]
                talks[at] = len(out)
                out.append((scene, args[0], [x for x in lines if x], override,
                            face and face.group(1), None))
            elif op == OP_FLOAT:
                lines = [clean_line(a) for a in mark_roo([a for a in args if isinstance(a, str)])]
                talks[at] = len(out)
                out.append((scene, 'UNDEF', [x for x in lines if x], None, None, None))
        scenes.append((Code(cmds, size, FLOW_OPS, {at: m[1] for at, m in menus.items()}), talks, menus))
    return out, scenes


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


# --- Maps -------------------------------------------------------------------

def arb_strings(data):
    out, p = [], 0
    while True:
        p = data.find(b'\xff\x7f', p)
        if p < 0:
            return out
        n, = struct.unpack_from('<I', data, p + 2) if p + 6 <= len(data) else (0,)
        if 0 < n < 400 and p + 6 + n <= len(data) and data[p + 5 + n] == 0:
            out.append(data[p + 6:p + 5 + n].decode(ENC, 'replace'))
            p += 6 + n
        else:
            p += 2


HANDLE_RE = re.compile(r'[A-Za-z][A-Za-z0-9_]*')
KIND_PREFIXES = ('NPC', 'PC', 'MONS', 'OBJ', 'ENEMY', 'BOSS')


def map_characters(data):
    """handle -> display name, from a map's .arb."""
    s = arb_strings(data)
    out = {}
    for i in range(len(s) - 2):
        if HANDLE_RE.fullmatch(s[i]) and s[i + 2].startswith(KIND_PREFIXES):
            out.setdefault(s[i], s[i + 1].strip(' \u3000'))
    return out


def map_place(data):
    """The map's MN_ index, or None."""
    m = data.find(b'--------\0')
    if m < 0:
        return None
    o = m + 9 + 12
    if o + 6 > len(data) or data[o:o + 2] != b'\x02\x40':
        return None
    return struct.unpack_from('<I', data, o + 2)[0]


def load_maps(lang):
    """({map: {handle: name}}, {map: MN index})."""
    chars, places = {}, {}
    for p in sorted((ROOT / 'lang' / lang / 'map').glob('*/*.arb')):
        data = p.read_bytes()
        chars[p.stem] = map_characters(data)
        places[p.stem] = map_place(data)
    return chars, places


def load_place_names(lang):
    """MN index -> place name."""
    flag = (ROOT / 'inc' / 'flag.h').read_bytes().decode(ENC, 'replace')
    body = flag[flag.index('MN_NONE'):flag.index('MN_MAX')]
    index = {n: i for i, n in enumerate(re.findall(r'(?m)^\s*(MN_\w+)', body))}
    strings = (ROOT / 'lang' / lang / 'text' / 'mapname.tbb').read_bytes()[12:].split(b'\0')
    strings = [s.decode(ENC, 'replace').strip(' \u3000') for s in strings]
    out = {}
    for i, s in enumerate(strings):
        if s in index:
            name = next((x for x in strings[i + 1:] if x), '')
            out[index[s]] = name
    return out


# --- Output -----------------------------------------------------------------

def join_search(lines, words):
    """One line of search text: rejoin a word split across lines when the
    whole word occurs elsewhere in the script (`enthu-` `siasm`), keeping
    real compounds (`suspicious-` `looking`)."""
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


def render(lines, html, words=None, choice=False):
    if choice:
        answers = [render([x], html) for x in lines]
        return (CHOICE_HTML.format(''.join(f'<div>{x}</div>' for x in answers)) if html
                else ' / '.join(answers))
    if html:
        text = '<br/>'.join(lines)
        text = RUBY_MARK_RE.sub(r'<ruby>\1<rt>\2</rt></ruby>', text)
        text = text.replace(ROO_OPEN, ROO_HTML).replace(ROO_CLOSE, '</span>')
    else:
        lines = [x.replace(ROO_OPEN, '').replace(ROO_CLOSE, '') for x in lines]
        text = join_search(lines, words) if words is not None else ' '.join(lines)
        text = WHITESPACE_RE.sub(' ', RUBY_MARK_RE.sub(r'\1', text))
    for ch in (RUBY_OPEN, RUBY_SEP, RUBY_CLOSE):
        text = text.replace(ch, '')
    return text.strip()


def sql(s):
    if s is None:
        return 'null'
    return "'" + str(s).replace("'", "''") + "'"


def main():
    err = sys.stderr
    stems = sorted(p.stem for p in (ROOT / 'lang' / 'ja' / 'script').glob('*.bin')
                   if p.stem not in SKIP_FILES)
    scripts = {lang: {s: parse_script(ROOT / 'lang' / lang / 'script' / f'{s}.bin')
                      for s in stems} for lang in LANGS}
    maps = {lang: load_maps(lang) for lang in LANGS}

    # Each language's names for a handle: the file's own map first, then the
    # name most maps give it.
    common = {}
    for lang in LANGS:
        counts = collections.defaultdict(collections.Counter)
        for chars in maps[lang][0].values():
            for handle, name in chars.items():
                counts[handle][name] += 1
        common[lang] = {h: c.most_common(1)[0][0] for h, c in counts.items()}

    def speaker(code, override, lang, stem):
        if override is not None:
            return override
        if code == CHOICE:
            return CHOICE_NAMES[0 if lang == 'en' else 1]
        if code in NARRATION:
            return ''
        if code in PARTY:
            return PARTY[code][0 if lang == 'en' else 1]
        chars = maps[lang][0]
        for m in (stem, stem.rstrip('m')):
            if code in chars.get(m, {}):
                return chars[m][code]
        return common[lang].get(code, '')

    # English words, to tell split words from compounds.
    words = set()
    for d, _ in scripts['en'].values():
        for _, _, lines, _, _, _ in d:
            for line in lines:
                words.update(w.lower() for w in WORD_RE.findall(line))

    stats = collections.Counter()
    bstats = collections.Counter()      # choice branches
    unknown = collections.Counter()
    faces = set()
    rows = []
    for stem in stems:
        (jp_d, jp_scenes), (en_d, en_scenes) = scripts['ja'][stem], scripts['en'][stem]
        if [d[:2] for d in jp_d] != [d[:2] for d in en_d]:
            print(f'WARN {stem}: English and Japanese differ (JP={len(jp_d)} EN={len(en_d)}); skipped',
                  file=err)
            stats['skipped files'] += 1
            continue
        row = 0
        rows_of = {}            # box -> its row, in rows
        for k, (j, e) in enumerate(zip(jp_d, en_d)):
            if not j[2] and not e[2]:
                continue
            scene, code = j[0], j[1]
            jpn = speaker(code, j[3], 'ja', stem)
            eng = speaker(code, e[3], 'en', stem)
            if not (jpn and eng) and code not in NARRATION and j[3] is None:
                unknown[code] += 1
            icon = ''
            face = j[4] or e[4]
            if face and (ROOT / 'visual' / f'f_{face}.itp').exists():
                icon = PORTRAIT_HTML.format(game=GAME_ID, face=face)
                faces.add(face)
            elif face:
                stats['faces with no image'] += 1
            row += 1
            choice = code == CHOICE
            rows_of[k] = len(rows)
            rows.append((GAME_ID, stem, scene, row, eng, render(e[2], False, words, choice),
                         render(e[2], True, choice=choice), jpn, render(j[2], False, choice=choice),
                         render(j[2], True, choice=choice),
                         '', icon, None, None, None))
        stats['files'] += bool(row)

        # Choice branches: each language's script is walked on its own, and
        # a box keeps a tag only if both agree on it.
        tags = [branches(sc, bstats if lang == 'ja' else collections.Counter())
                for lang, sc in (('ja', jp_scenes), ('en', en_scenes))]
        for k in sorted(set(tags[0]) | set(tags[1])):
            if tags[0].get(k) != tags[1].get(k):
                bstats['boxes the languages tag differently (untagged)'] += 1
                continue
            if k not in rows_of:
                continue
            box, numbers = tags[0][k]
            j, e = jp_d[box], en_d[box]
            if j[5] != e[5] or box not in rows_of:
                bstats['menus whose answers differ between the languages (untagged)'] += 1
                continue
            picks = [i for i, n in enumerate(j[5]) if n in numbers]
            r = rows[rows_of[k]]
            rows[rows_of[k]] = r[:12] + (
                f'{rows[rows_of[box]][3]}:{",".join(map(str, picks))}',
                ' / '.join(render([e[2][i]], True) for i in picks) if e[2] else None,
                ' / '.join(render([j[2][i]], True) for i in picks) if j[2] else None)

    cols = ('game_id, fname, scene, row, eng_chr_name, eng_search_text, eng_html_text, '
            'jpn_chr_name, jpn_search_text, jpn_html_text, op_name, pc_icon_html, '
            'branch_key, eng_branch_text, jpn_branch_text')
    out = [f'delete from script where game_id = {GAME_ID};\n']
    for r in rows:
        stats['no English'] += not r[5]
        stats['no Japanese'] += not r[8]
        stats['leftover codes'] += bool(CODE_RE.search(r[5] + r[8]))
        out.append(f'insert into script ({cols}) values\n({",".join(sql(v) for v in r)});\n')
    Path('celceta.sql').write_text(''.join(out), encoding='utf-8')

    # Places, for each file with dialogue.
    names = {lang: load_place_names(lang) for lang in LANGS}
    places = [f'delete from file where game_id = {GAME_ID};\n']
    for stem in sorted({r[1] for r in rows}):
        mn = maps['ja'][1].get(stem)
        en, jp = names['en'].get(mn, ''), names['ja'].get(mn, '')
        if mn and en and jp:
            places.append('insert into file (game_id, fname, place_name_eng, place_name_jpn) values\n'
                          f'({sql(GAME_ID)},{sql(stem)},{sql(en)},{sql(jp)});\n')
    Path('celceta-places.sql').write_text(''.join(places), encoding='utf-8')

    Path('celceta-game.sql').write_text(
        'insert into game (id, title_eng, title_jpn_roman, title_jpn) values\n'
        f'({sql(GAME_ID)},{",".join(sql(v) for v in GAME_ROW)})\n'
        'on conflict (id) do update set\n'
        '  title_eng = excluded.title_eng,\n'
        '  title_jpn_roman = excluded.title_jpn_roman,\n'
        '  title_jpn = excluded.title_jpn;\n', encoding='utf-8')

    print(f'{len(rows)} rows in {stats["files"]} script files ({stats["skipped files"]} skipped); '
          f'{len(places) - 1} place rows', file=err)
    print(f'rows with no English: {stats["no English"]}; with no Japanese: '
          f'{stats["no Japanese"]}; with leftover codes: {stats["leftover codes"]}', file=err)
    print(f'rows with a portrait: {sum(bool(r[11]) for r in rows)} ({len(faces)} faces); '
          f'face codes with no image: {stats["faces with no image"]}', file=err)
    print(f'unnamed speakers: {sum(unknown.values())} rows; top: {unknown.most_common(15)}',
          file=err)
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
