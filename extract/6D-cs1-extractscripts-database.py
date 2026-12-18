"""Extract Trails of Cold Steel (game 6) dialogue into sen1.sql.

Decompiled-source variant of the original 6-cs1 extractor. CS1 uses
the same XLSX + SQLite decompile format as CS2, so this lifts most of
7D-cs2-extractscripts-database.py wholesale.

Differences from CS2:
- CS1 NameTableData has 8 columns (CS2 had 10). model lives in
  unknown_string_1, faceTexture in unknown_string_4, and there is no
  name2 field. Talk-file fallback lowercases the EN-side display name.
- CS1 portraits have no costume variants — simple
  avf{chrId * 10:04d}.webp lookup, no _1 / _c10 logic.
- CS1 portraits use `itp-face` / `itp-note` CSS classes (no `3` suffix).

Each choice menu the game shows (answers, shops, talk menus) is one
row, speaker Choice / 選択肢, at its place in the scene; see
CHOICE_NAMES. Developer menus are left out.

Active voice (the party banter that plays on the field) comes from
t_active.tbl and goes in as one more file, `active_voice`; see
load_active_voice.
"""

import ast
import html
import os
import re
import sqlite3
import struct
import sys
from collections import Counter
import xml.etree.ElementTree as ET
import zipfile

FALCOM_ROOT = os.path.join(os.path.expanduser('~'), 'Documents', 'programming', 'Falcom')
DATA_ROOT = os.path.join(FALCOM_ROOT, 'data', 'cs1')
SCRIPTS_ROOT = os.path.join(DATA_ROOT, 'scripts')
JP_SQLITE = os.path.join(DATA_ROOT, 'cs1_jp.sqlite')
EN_SQLITE = os.path.join(DATA_ROOT, 'cs1_en.sqlite')
GAME_ID = 6
OUTPUT = 'sen1.sql'

# t_active.tbl from the Steam release, staged with the books (see
# ed8-extractbooks-database.py) and converted with tocs' sqlite_conv
# (`--game CS1` for dat_us, `--game CS1Jp` for dat).
ACTIVE_VOICE_ROOT = os.path.join(os.path.expanduser('~'), 'Documents', 'programming', 'books_raw', 'cs1', 'text')
EN_ACTIVE = os.path.join(ACTIVE_VOICE_ROOT, 'dat_us', 't_active.sqlite')
JP_ACTIVE = os.path.join(ACTIVE_VOICE_ROOT, 'dat', 't_active.sqlite')
ACTIVE_VOICE_FNAME = 'active_voice'
# Active voice speakers t_name has no entry for. 100 / 101 are group
# lines ('...', 'Right!') and stay unnamed.
ACTIVE_VOICE_SPEAKERS = {99: ('Celine', 'セリーヌ')}

SKIP_STEMS = set()

# Choice menus. Ops 31 (field/event menus) and 106 (the talk menu NPCs
# open with, e.g. Talk / Shop / Leave) share one sub-command layout:
#   0 = create menu <id>, 1 = add item (text, value), 9 = append text
#   to the item just added, 4 = show, 2 = position, 3 = close.
# Items under an If/else that share a value are alternatives of one
# answer (a starred and a plain name, say); the last one added stands.
# Each shown menu is one row, speaker CHOICE_NAMES, answers listed.
MENU_OPS = (31, 106)
CHOICE_NAMES = ('Choice', '選択肢')
# Developer menus left out: every menu in the test maps (a*) and the
# debug file, and any menu in a function named *debug* or *_test*
# (TK_test00, TK_CELINE_TEST; not EV_Contest).
DEBUG_MENU_STEM_RE = re.compile(r'^(a\d|debug$)')
DEBUG_MENU_FUNC_RE = re.compile(r'debug|(^|_)test', re.I)

# Portrait sprites shipped at itp/6/{file}. Snapshot of
# Ingert/data/cs1/. avf{chrId * 10:04d}.webp — no costume variants in CS1.
AVAILABLE_PORTRAITS = {
    'avf0000.webp', 'avf0010.webp', 'avf0020.webp', 'avf0030.webp',
    'avf0040.webp', 'avf0050.webp', 'avf0060.webp', 'avf0070.webp',
    'avf0080.webp', 'avf0090.webp', 'avf0095.webp',
    'avf0100.webp', 'avf0110.webp', 'avf0119.webp', 'avf0120.webp',
    'avf0530.webp', 'avf0990.webp', 'avf1000.webp', 'avf1010.webp',
}

AVAILABLE_NOTES = {
    'note_chr000.webp', 'note_chr001.webp', 'note_chr002.webp',
    'note_chr003.webp', 'note_chr004.webp', 'note_chr005.webp',
    'note_chr006.webp', 'note_chr007.webp', 'note_chr008.webp',
    'note_chr009.webp', 'note_chr010.webp', 'note_chr011.webp',
    'note_chr012.webp',
    'note_chr052.webp', 'note_chr053.webp', 'note_chr056.webp',
    'note_chr057.webp', 'note_chr058.webp', 'note_chr059.webp',
    'note_chr060.webp', 'note_chr061.webp', 'note_chr062.webp',
    'note_chr063.webp', 'note_chr064.webp', 'note_chr065.webp',
    'note_chr066.webp', 'note_chr067.webp', 'note_chr068.webp',
    'note_chr069.webp', 'note_chr070.webp', 'note_chr071.webp',
    'note_chr072.webp', 'note_chr073.webp', 'note_chr074.webp',
    'note_chr075.webp', 'note_chr076.webp', 'note_chr077.webp',
    'note_chr078.webp', 'note_chr079.webp', 'note_chr080.webp',
    'note_chr081.webp', 'note_chr082.webp', 'note_chr083.webp',
    'note_chr084.webp', 'note_chr085.webp', 'note_chr086.webp',
    'note_chr087.webp', 'note_chr088.webp', 'note_chr089.webp',
    'note_chr090.webp', 'note_chr091.webp', 'note_chr092.webp',
    'note_chr093.webp', 'note_chr094.webp', 'note_chr095.webp',
    'note_chr096.webp', 'note_chr097.webp', 'note_chr098.webp',
    'note_chr102.webp', 'note_chr127.webp',
}

# Three-letter codes (#MA, #EI, etc.) must come before the single-letter
# alternative or the regex strips just `#M`/`#E` and orphans the trailing
# uppercase letter into the rendered text.
CONTROL_CODE_RE = re.compile(
    r'#(?:MA|MB|EE|EF|EH|EI|EJ)'
    r'|#[A-Za-z](?:_[0-9A-Fa-f]|\[[A-Za-z0-9]+\]|[0-9])?'
)
LEFTOVER_CODE_RE = re.compile(r'#\d+[A-Za-z]?')
# Bracket-only control tokens that survive CONTROL_CODE_RE because they
# lack the `#` prefix. Preserves quest/skill names like `[Wandering Sheep]`,
# `[Slash]`, `[CRITICAL]`, full-width labels like `[ＮＯＴＥ]`.
JUNK_BRACKET_SUBS = [
    re.compile(r'\[auto[A-Z][A-Z0-9]{0,3}\]'),     # [autoM0] [autoMA] [autoE8] [autoB0]
    re.compile(r'\[CHR_[A-Z_]+\]'),                # [CHR_FLAG_NOATARI]
    re.compile(r'\[\d+(?:_\d+)+\]'),               # [04_32_05]
    re.compile(r'\[[\d,]+\]'),                     # [1] [28] [1,111,2,222,3,333]
    re.compile(r'\[[A-Z]\d{1,5}\]'),               # [J232] [E4] [A3]
    re.compile(r'\[\d+[A-Za-z][A-Za-z0-9]*\]'),    # [9K] [3F] [1LK] [76E] [100s]
    re.compile(r'\[[A-Z]{1,3}\]'),                 # [J] [K] [BK] [KL] [PM] [ST]
    re.compile(r'\[[A-Z]+,\]'),                    # [N,]
    re.compile(r'\[\?+\]'),                        # [???]
    re.compile(r'\[([A-Z0-9])\1{3,}[A-Z0-9]*\]'),  # [HHHH] [88888888] [KKKKK5] [111111118]
    re.compile(r'\[\]'),                           # empty brackets
]
LEADING_DIGITS_RE = re.compile(r'^\d+')
WHITESPACE_RE = re.compile(r'[ \t]+')
# Ruby (furigana) markup: `蒼の歌姫#4Rディーヴァ#` — the digit before R says
# how many of the preceding characters get the reading; bare `#` closes.
RUBY_RE = re.compile(r'#(\d*)R([^#]*)#')

NS = {'a': 'http://schemas.openxmlformats.org/spreadsheetml/2006/main'}
NS_URI = NS['a']
TAG_SI = f'{{{NS_URI}}}si'
TAG_T = f'{{{NS_URI}}}t'
TAG_SHEETDATA = f'{{{NS_URI}}}sheetData'
TAG_ROW = f'{{{NS_URI}}}row'
TAG_C = f'{{{NS_URI}}}c'
TAG_V = f'{{{NS_URI}}}v'


def is_animation_trigger(parts):
    """Same heuristic as 9D-sen4 — text consisting of literal animation
    engine tokens isn't real dialogue."""
    text = ''.join(parts)
    if not text:
        return True
    if '\\n' in text:
        return True
    if 'WK_TEMP' in text or 'AniEv' in text or 'ChrSet' in text:
        return True
    return False


def _cell_val(c, strs):
    t = c.get('t')
    v = None
    for child in c:
        if child.tag == TAG_V:
            v = child
            break
    if v is None or v.text is None:
        return ''
    if t == 's':
        return strs[int(v.text)]
    return v.text


def _xlsx_rows(path):
    """Yield rows from sheet1 as lists of strings. Read both XML payloads
    fully into memory and iterate directly over the parsed tree (no
    ET.findall path expressions — those exhibit a 'generator already
    executing' bug under Python 3.13 when nested across two trees)."""
    with zipfile.ZipFile(path) as z:
        try:
            ss_xml = z.read('xl/sharedStrings.xml')
        except KeyError:
            ss_xml = b''
        sheet_xml = z.read('xl/worksheets/sheet1.xml')

    strs = []
    if ss_xml:
        ss_root = ET.fromstring(ss_xml)
        for si in ss_root:
            if si.tag != TAG_SI:
                continue
            buf = []
            for el in si.iter(TAG_T):
                if el.text:
                    buf.append(el.text)
            strs.append(''.join(buf))

    root = ET.fromstring(sheet_xml)
    sheet_data = None
    for child in root:
        if child.tag == TAG_SHEETDATA:
            sheet_data = child
            break
    if sheet_data is None:
        return
    rows_out = []
    for r in sheet_data:
        if r.tag != TAG_ROW:
            continue
        rows_out.append([_cell_val(c, strs) for c in r if c.tag == TAG_C])
    for row in rows_out:
        yield row


def _strip_trailing_garbage(s):
    """The XLSX export sometimes truncates strings with a trailing 0xFFFD
    (Unicode replacement char) where the original had a non-UTF-8 byte.
    Drop those for cleaner names."""
    return s.rstrip('�').rstrip('\x00').strip()


def _xlsx_segments(cells, header, want_chrid):
    """Walk an op-26/op-24 row's cells in order, segmenting by paragraph.

    CS1 op 26 schema (per paragraph):
      [byte=17, int=voice_id,] dialog [, byte=2 (Enter), byte=2|3 (continue|Clear)]

    A `byte` cell with value 17 (0x11) flags the next `int` cell as a
    voice id. A `byte` cell with value 3 (TxtCtl.Clear) flushes the
    current paragraph; subsequent dialog starts a new paragraph (with
    no voice unless another byte=17/int pair appears).

    Returns {'chrid': int|None (first 'short' cell when want_chrid),
             'segments': [(voice_id_or_None, [text_parts]), ...]}
    """
    chrid = None
    segments = []
    cur_voice = None
    cur_parts = []
    expect_voice_int = False

    def flush():
        if cur_parts or cur_voice is not None:
            segments.append((cur_voice, list(cur_parts)))

    for i in range(2, len(cells)):
        if i >= len(header):
            break
        htype = header[i]
        val = cells[i]
        if htype == 'short' and want_chrid and chrid is None:
            try:
                chrid = int(val)
            except ValueError:
                pass
            continue
        if htype == 'byte':
            if val == '17':
                # Next 'int' is a voice id — start a new paragraph.
                flush()
                cur_voice = None
                cur_parts = []
                expect_voice_int = True
            elif val == '3':
                # End of paragraph.
                flush()
                cur_voice = None
                cur_parts = []
                expect_voice_int = False
            # byte=2 (Enter), byte=0 (end) ignored.
            continue
        if htype == 'int':
            if expect_voice_int:
                try:
                    v = int(val)
                    if v:
                        cur_voice = v
                except ValueError:
                    pass
                expect_voice_int = False
            continue
        if htype == 'dialog':
            if val:
                cur_parts.append(val)
            continue
    flush()
    segments = [(v, p) for v, p in segments if p or v is not None]
    return {'chrid': chrid, 'segments': segments}


# --- Choice branches ----------------------------------------------------------
# Dialogue that follows one answer of a choice menu gets branch_key
# ('<row of the Choice row>:<answer indexes>') and the answer labels.
# Each function is a flat list of steps: labels, Jump, If (jumps when its
# condition is false), Switch, Return, variable writes, calls, menu shows and
# talk lines. For each answer value the function is walked from the menu's
# show with the result variable holding that value; a test that can't be
# decided goes both ways. A line reached by only some answers, before the
# paths rejoin (at a step every answer reaches), is tagged with them. A jump
# back above the menu ends a path. A call into a function of this file is
# followed when nothing else names that function (one call site). A line in
# two menus' branches takes the innermost menu, else no tag. Anything the walk
# can't read (an answer value that isn't a number, a test on the result it
# can't work out) leaves the menu untagged.

BR_TRUTHY = 'truthy'  # nonzero, value unknown
BR_MAX_STATES = 200000


class BrLost(Exception):
    """A test on known values the walk can't compute."""


def _br_cmp(f):
    return lambda a, b: int(f(a, b))


BR_BINARY = {
    'Equ': _br_cmp(lambda a, b: a == b), 'Neq': _br_cmp(lambda a, b: a != b),
    'Lss': _br_cmp(lambda a, b: a < b), 'Gtr': _br_cmp(lambda a, b: a > b),
    'Leq': _br_cmp(lambda a, b: a <= b), 'Geq': _br_cmp(lambda a, b: a >= b),
    'And': lambda a, b: a & b, 'Or': lambda a, b: a | b, 'Xor': lambda a, b: a ^ b,
    'Add': lambda a, b: a + b, 'Sub': lambda a, b: a - b, 'Mul': lambda a, b: a * b,
    'Nez64': lambda a, b: int(a != 0 and b != 0),
}
BR_UNARY = {'Ez': lambda a: int(a == 0), 'Neg': lambda a: -a, 'Not': lambda a: ~a}
BR_ASSIGN = {'Nop': None, 'Add2': 'Add', 'Sub2': 'Sub', 'Mul2': 'Mul', 'And2': 'And',
             'Or2': 'Or', 'Xor2': 'Xor'}


def br_eval(tokens, env):
    """Run an expression: tokens are ('n', int) push, ('v', var) push var,
    ('?',) push unknown, ('op', name). Returns an int, BR_TRUTHY or None
    (unknown); raises BrLost when known values meet an op it can't do."""
    st = []
    for t in tokens:
        if t[0] == 'n':
            st.append(t[1])
        elif t[0] == 'v':
            st.append(env.get(t[1]))
        elif t[0] == '?':
            st.append(None)
        elif t[0] == '!':
            raise BrLost('unreadable expression')
        else:
            op = t[1]
            if op == 'Return':
                break
            if op in BR_UNARY:
                if not st:
                    raise BrLost(op)
                a = st.pop()
                if a is None:
                    st.append(None)
                elif a is BR_TRUTHY:
                    st.append(0 if op == 'Ez' else None)
                else:
                    st.append(BR_UNARY[op](a))
            elif op in BR_BINARY:
                if len(st) < 2:
                    raise BrLost(op)
                b, a = st.pop(), st.pop()
                if a is not None and a is not BR_TRUTHY and b is not None and b is not BR_TRUTHY:
                    st.append(BR_BINARY[op](a, b))
                elif op == 'Nez64' and (a == 0 or b == 0):
                    st.append(0)
                elif op == 'Nez64' and a is BR_TRUTHY and b is BR_TRUTHY:
                    st.append(1)
                elif op == 'Or' and (a is BR_TRUTHY or b is BR_TRUTHY
                                     or (a not in (None, 0)) or (b not in (None, 0))):
                    st.append(BR_TRUTHY)
                elif op == 'And' and (a == 0 or b == 0):
                    st.append(0)
                else:
                    st.append(None)
            elif op in BR_ASSIGN:
                # Assignment forms only make sense in br_assign; as a test
                # they leave the stack as is.
                pass
            else:
                if any(x is not None for x in st):
                    raise BrLost(op)
                return None
    return st[-1] if st else None


def br_assign(tokens, env, var):
    """ExecExpressionWithVar: the last op before Return says how (Nop is =).
    var None: a write to a variable it can't tell, which forgets them all."""
    if var is None:
        env.clear()
        return
    ops = [t[1] for t in tokens if t[0] == 'op' and t[1] != 'Return']
    how = ops[-1] if ops else None
    if how not in BR_ASSIGN:
        env.pop(var, None)
        return
    try:
        val = br_eval(tokens, env)
    except BrLost:
        val = None
    if BR_ASSIGN[how] is not None:
        old = env.get(var)
        if val is None or old is None or val is BR_TRUTHY or old is BR_TRUTHY:
            val = None
        else:
            val = BR_BINARY[BR_ASSIGN[how]](old, val)
    if val is None:
        env.pop(var, None)
    else:
        env[var] = val


class BrFunc:
    """One function's steps. Steps:
      ('label', key) ('jump', key) ('if', tokens, key) ('return',)
      ('switch', tokens, [(value, key), ...], default_key or None)
      ('set', var, tokens) ('show', var, menu_or_None) ('call', name)
      ('talk', dialogue)
    """
    def __init__(self, name):
        self.name = name
        self.steps = []
        self.labels = {}

    def add(self, step):
        if step[0] == 'label':
            self.labels.setdefault(step[1], len(self.steps))
        self.steps.append(step)


def br_walk(funcs, follow, fname, start, var, value, stop):
    """Nodes (fname, index) reached from step `start` of fname with var ==
    value, not entering nodes in `stop` nor jumping back to <= start in the
    menu's own function. Returns the set of nodes."""
    reached = set()
    seen = set()
    todo = [(fname, start + 1, ((var, value),), ())]
    while todo:
        fn, i, env_t, calls = todo.pop()
        key = (fn, i, env_t, calls)
        if key in seen:
            continue
        seen.add(key)
        if len(seen) > BR_MAX_STATES:
            raise BrLost('too many states')
        f = funcs[fn]
        if i >= len(f.steps):
            if calls:
                (rf, ri), calls = calls[-1], calls[:-1]
                todo.append((rf, ri, env_t, calls))
            continue
        node = (fn, i)
        if node in stop:
            continue
        reached.add(node)
        step = f.steps[i]
        kind = step[0]
        env = dict(env_t)

        def goto(k, env=env):
            j = f.labels.get(k)
            if j is None:
                raise BrLost('jump target not found')
            if not calls and fn == fname and j <= start:
                return  # loops back above the menu
            todo.append((fn, j, tuple(sorted(env.items())), calls))

        def nxt(env=env, fn=fn, calls=calls):
            todo.append((fn, i + 1, tuple(sorted(env.items())), calls))

        if kind == 'jump':
            goto(step[1])
        elif kind == 'if':
            c = br_eval(step[1], env)
            if c is None:
                nxt()
                goto(step[2])
            elif c is BR_TRUTHY or c != 0:
                nxt()
            else:
                goto(step[2])
        elif kind == 'switch':
            c = br_eval(step[1], env)
            if c is None or c is BR_TRUTHY:
                for _v, k in step[2]:
                    goto(k)
                if step[3] is not None:
                    goto(step[3])
            else:
                hit = [k for v, k in step[2] if v == c]
                if hit:
                    goto(hit[0])
                elif step[3] is not None:
                    goto(step[3])
        elif kind == 'return':
            if calls:
                (rf, ri), rest = calls[-1], calls[:-1]
                todo.append((rf, ri, tuple(sorted(env.items())), rest))
        elif kind == 'set':
            br_assign(step[2], env, step[1])
            nxt()
        elif kind == 'show':
            if step[1] is not None:
                env.pop(step[1], None)
            nxt()
        elif kind == 'call':
            callee = step[1]
            if (callee in follow and callee in funcs and callee != fn
                    and all(c[0] != callee for c in calls) and len(calls) < 8):
                todo.append((callee, 0, tuple(sorted(env.items())), calls + ((fn, i + 1),)))
            else:
                nxt()
        else:
            nxt()
    return reached


def br_head(funcs, fname, start, var, values):
    """The steps after a menu's show that every answer runs before the first
    test that sends answers different ways: these are not a rejoin."""
    f = funcs[fname]
    envs = {a: {var: a} for a in values}
    head = set()
    i = start + 1
    while i < len(f.steps) and (fname, i) not in head:
        head.add((fname, i))
        step = f.steps[i]
        kind = step[0]
        if kind == 'jump':
            j = f.labels.get(step[1])
            if j is None or j <= start:
                break
            i = j
            continue
        if kind in ('if', 'switch'):
            outs = set()
            for env in envs.values():
                c = br_eval(step[1], env)
                if kind == 'if':
                    if c is None:
                        outs.add(None)
                    elif c is BR_TRUTHY or c != 0:
                        outs.add(i + 1)
                    else:
                        outs.add(f.labels.get(step[2]))
                else:
                    hit = [k for v, k in step[2] if v == c] if c not in (None, BR_TRUTHY) else None
                    if hit is None:
                        outs.add(None)
                    else:
                        outs.add(f.labels.get(hit[0] if hit else step[3]))
            if len(outs) != 1 or None in outs:
                break
            j = outs.pop()
            if j <= start:
                break
            i = j
            continue
        if kind in ('return', 'call'):
            break
        if kind == 'set':
            for env in envs.values():
                br_assign(step[2], env, step[1])
        elif kind == 'show' and step[1] is not None:
            for env in envs.values():
                env.pop(step[1], None)
        i += 1
    return head


def br_tag_file(funcs, follow, menus):
    """funcs: name -> BrFunc; follow: names of functions with one call site;
    menus: list of (fname, show_index, var, values, menu_dialogue).
    Returns {id(dialogue): (dialogue, menu_dialogue, frozenset(values))} for
    talk lines tagged with a proper subset of their menu's answers, and the
    number of menus skipped as unreadable."""
    cands = {}   # id(d) -> (d, [(menu_d, S)])
    reach = {}   # id(menu_d) -> nodes in its branches
    shows = {}   # id(menu_d) -> its show node
    skipped = 0
    for fname, si, var, values, menu_d in menus:
        if (var is None or len(values) < 2 or len(set(values)) != len(values)
                or not all(isinstance(v, int) for v in values)):
            skipped += 1
            continue
        try:
            first = {a: br_walk(funcs, follow, fname, si, var, a, frozenset()) for a in values}
            join = frozenset(set.intersection(*first.values())
                             - br_head(funcs, fname, si, var, values))
            got = {a: br_walk(funcs, follow, fname, si, var, a, join) for a in values}
        except BrLost:
            skipped += 1
            continue
        allv = frozenset(values)
        union = set().union(*got.values())
        reach[id(menu_d)] = union
        shows[id(menu_d)] = (fname, si)
        for node in union:
            step = funcs[node[0]].steps[node[1]]
            if step[0] != 'talk':
                continue
            s = frozenset(a for a in values if node in got[a])
            if s == allv:
                continue
            d = step[1]
            cands.setdefault(id(d), (d, []))[1].append((menu_d, s))
    out = {}
    for key, (d, cs) in cands.items():
        if len(cs) > 1:
            inner = [c for c in cs
                     if all(shows[id(c[0])] in reach[id(o[0])] for o in cs if o[0] is not c[0])]
            if len(inner) != 1:
                continue
            cs = inner
        out[key] = (d, cs[0][0], cs[0][1])
    return out, skipped


def br_merge_dups(tags, groups, menu_values):
    """The voiced-duplicate dedup keeps one line of a run of branch copies:
    it gets the union of the copies' answers, and no tag unless every copy
    has one from the same menu and the union is not every answer."""
    out = {}
    for kept, copies in groups:
        ts = [tags.get(id(c)) for c in copies]
        if any(t is None for t in ts) or len({id(t[1]) for t in ts}) != 1:
            continue
        menu_d = ts[0][1]
        s = frozenset().union(*(t[2] for t in ts))
        if s == frozenset(menu_values[id(menu_d)][1]):
            continue
        out[id(kept)] = (kept, menu_d, s)
    return out


def br_labels(menu_values, menu_d, s, newline_clean):
    """Display indexes and label of answer values s in one language's
    Choice row: None if a value has no shown answer, [] if no answers."""
    if menu_d is None:
        return None
    _m, values, texts = menu_values[id(menu_d)]
    idx_of, shown = {}, []
    for v, t in zip(values, texts):
        c = newline_clean(t)
        if c:
            idx_of[v] = len(shown)
            shown.append(c)
    if not shown:
        return []
    if any(v not in idx_of for v in s):
        return None
    idx = sorted(idx_of[v] for v in s)
    if len(idx) == len(shown):
        return None
    return idx, ' / '.join(shown[i] for i in idx)


# Walk steps from the XLSX bytecode. Pointers are formulas (=A<row>) naming
# the target instruction's row; its Location cell is the step key.
# Expressions (If, Switch, the variable write) are byte codes in cells:
# 0x00 n = push n, 0x23 v = push var v, 0x1c Start..End = an embedded
# instruction, 0x1e/0x1f/0x20/0x21/0x24/0x25 = other pushes, 0x01 = end.
BR_EXPR_OPS = {
    0x02: 'Equ', 0x03: 'Neq', 0x04: 'Lss', 0x05: 'Gtr', 0x06: 'Leq', 0x07: 'Geq',
    0x08: 'Ez', 0x09: 'Nez64', 0x0A: 'And', 0x0B: 'Or', 0x0C: 'Add', 0x0D: 'Sub',
    0x0E: 'Neg', 0x0F: 'Xor', 0x10: 'Mul', 0x11: 'Div', 0x12: 'Mod', 0x13: 'Nop',
    0x14: 'Mul2', 0x15: 'Div2', 0x16: 'Mod2', 0x17: 'Add2', 0x18: 'Sub2',
    0x19: 'And2', 0x1A: 'Xor2', 0x1B: 'Or2', 0x1D: 'Not',
}
BR_PUSH_WIDTH = {0x1e: 1, 0x1f: 1, 0x20: 1, 0x21: 2, 0x22: 0, 0x24: 1, 0x25: 1}
BR_OP_RETURN, BR_OP_CALL, BR_OP_JUMP, BR_OP_IF, BR_OP_SWITCH, BR_OP_SETVAR = 1, 2, 3, 5, 6, 18
BR_SCRIPT_CURRENT = 11
TAG_F = f'{{{NS_URI}}}f'


def _br_col(ref):
    n = 0
    for ch in ref:
        if not ch.isalpha():
            break
        n = n * 26 + ord(ch.upper()) - 64
    return n - 1


def _br_grid(path):
    """sheet1 as [(row number, {column: (value, formula or None)})]."""
    with zipfile.ZipFile(path) as z:
        try:
            ss_xml = z.read('xl/sharedStrings.xml')
        except KeyError:
            ss_xml = b''
        sheet_xml = z.read('xl/worksheets/sheet1.xml')
    strs = []
    if ss_xml:
        for si in ET.fromstring(ss_xml):
            if si.tag == TAG_SI:
                strs.append(''.join(el.text or '' for el in si.iter(TAG_T)))
    out = []
    for r in ET.fromstring(sheet_xml).iter(TAG_ROW):
        cells = {}
        for c in r:
            if c.tag != TAG_C:
                continue
            v = f = None
            for child in c:
                if child.tag == TAG_V:
                    v = child.text
                elif child.tag == TAG_F:
                    f = child.text
            if v is not None and c.get('t') == 's':
                v = strs[int(v)]
            cells[_br_col(c.get('r'))] = (v if v is not None else '', f)
        out.append((int(r.get('r')), cells))
    return out


def _br_int(cells, k):
    try:
        return int(cells[k][0])
    except (KeyError, ValueError):
        return None


def br_xlsx_expr(cells, header, k):
    """The expression from column k: (tokens, next column). Tokens are
    [('!',)] (unreadable) with column None if it can't be read."""
    toks = []
    while True:
        c = _br_int(cells, k)
        k += 1
        if c is None:
            return [('!',)], None
        if c == 1:
            toks.append(('op', 'Return'))
            return toks, k
        if c == 0x00:
            v = _br_int(cells, k)
            k += 1
            toks.append(('n', v) if v is not None else ('?',))
        elif c == 0x23:
            v = _br_int(cells, k)
            k += 1
            toks.append(('v', v) if v is not None else ('!',))
        elif c == 0x1c:
            if header.get(k) != 'Start':
                return [('!',)], None
            depth = 0
            while k in header:
                depth += {'Start': 1, 'End': -1}.get(header[k], 0)
                k += 1
                if depth == 0:
                    break
            else:
                return [('!',)], None
            toks.append(('?',))
        elif c in BR_PUSH_WIDTH:
            k += BR_PUSH_WIDTH[c]
            toks.append(('?',))
        elif c in BR_EXPR_OPS:
            toks.append(('op', BR_EXPR_OPS[c]))
        else:
            return [('!',)], None


BR_NAME_COUNTS = {}


def br_name_files(path):
    """Strings of all scripts of path's language (scena and talk) by how many
    files carry them: a function named in one file only, by its definition
    and one call, has a single call site."""
    lang = os.path.basename(os.path.dirname(path))
    root = os.path.dirname(os.path.dirname(os.path.dirname(path)))
    if (root, lang) not in BR_NAME_COUNTS:
        counts = Counter()
        for kind in ('scena', 'talk'):
            d = os.path.join(root, kind, lang)
            if not os.path.isdir(d):
                continue
            for entry in os.listdir(d):
                if not entry.endswith('.xlsx'):
                    continue
                with zipfile.ZipFile(os.path.join(d, entry)) as z:
                    try:
                        ss_xml = z.read('xl/sharedStrings.xml')
                    except KeyError:
                        continue
                counts.update({''.join(el.text or '' for el in si.iter(TAG_T))
                               for si in ET.fromstring(ss_xml) if si.tag == TAG_SI})
        BR_NAME_COUNTS[(root, lang)] = counts
    return BR_NAME_COUNTS[(root, lang)]


BR_TAGS = {}    # id(dialogue) -> (dialogue, menu dialogue, answer values)
BR_MENUS = {}   # id(menu dialogue) -> (menu dialogue, values, texts)
BR_STATS = Counter()


def br_finish(path, talk_at, show_at, groups):
    """Tag one parsed file's lines (into BR_TAGS). talk_at: Location ->
    its dialogue lines; show_at: Location -> (variable, menu dialogue)."""
    grid = _br_grid(path)
    loc_of = {r: _br_int(cells, 0) for r, cells in grid}

    def ptr(cells, k):
        f = cells.get(k, ('', None))[1]
        m = re.fullmatch(r'\$?A\$?(\d+)', f or '')
        return loc_of.get(int(m.group(1))) if m else None

    funcs, calls, menus, refs = {}, Counter(), [], Counter()
    f, header = None, {}
    for _r, cells in grid:
        first = cells.get(0, ('', None))[0]
        for v, _f in cells.values():
            refs[v] += 1
        if first == 'FUNCTION':
            name = cells.get(1, ('', None))[0]
            f = funcs[name] = BrFunc(name)
            header = {}
            continue
        if first == 'Location':
            header = {k: v for k, (v, _f) in cells.items()}
            continue
        loc = _br_int(cells, 0)
        op = _br_int(cells, 1)
        if f is None or loc is None or op is None:
            continue
        f.add(('label', loc))
        if op == BR_OP_RETURN:
            f.add(('return',))
        elif op == BR_OP_JUMP:
            f.add(('jump', ptr(cells, 2)))
        elif op == BR_OP_IF:
            toks, k = br_xlsx_expr(cells, header, 2)
            f.add(('if', toks, ptr(cells, k) if k is not None else None))
        elif op == BR_OP_SWITCH:
            toks, k = br_xlsx_expr(cells, header, 2)
            n = _br_int(cells, k) if k is not None else None
            if n is None:
                f.add(('jump', None))
                continue
            cases = [(_br_int(cells, k + 1 + 2 * i), ptr(cells, k + 2 + 2 * i)) for i in range(n)]
            f.add(('switch', toks, cases, ptr(cells, k + 1 + 2 * n)))
        elif op == BR_OP_SETVAR:
            toks, _k = br_xlsx_expr(cells, header, 3)
            f.add(('set', _br_int(cells, 2), toks))
        elif op == BR_OP_CALL and _br_int(cells, 2) == BR_SCRIPT_CURRENT:
            name = cells.get(3, ('', None))[0]
            f.add(('call', name))
            calls[name] += 1
        if loc in show_at:
            var, menu_d = show_at[loc]
            if menu_d is not None:
                menus.append((f.name, len(f.steps), var, BR_MENUS[id(menu_d)][1], menu_d))
            f.add(('show', var, menu_d))
        for d in talk_at.get(loc, ()):
            f.add(('talk', d))
    files = br_name_files(path)
    follow = {n for n, k in calls.items()
              if k == 1 and n in funcs and refs[n] == 2 and files[n] == 1}
    tags, skipped = br_tag_file(funcs, follow, menus)
    BR_STATS['menus unreadable'] += skipped
    BR_TAGS.update(br_merge_dups(tags, groups, BR_MENUS))


def br_side(t):
    info = BR_TAGS.get(id(t)) if t is not None else None
    return info if info is not None and info[0] is t else None


def br_resolve(en_t, jp_t, menu_row, choice_at):
    """branch_key, eng_branch_text, jpn_branch_text for one output row."""
    none = [None, None, None]
    e, j = br_side(en_t), br_side(jp_t)
    if e is None and j is None:
        return none
    if en_t is not None and jp_t is not None:
        if e is None or j is None or e[2] != j[2] \
                or menu_row.get(id(e[1])) != menu_row.get(id(j[1])):
            BR_STATS['EN/JP disagree'] += 1
            return none
    tag = e or j
    row = menu_row.get(id(tag[1]))
    if row is None:
        BR_STATS['menu without row'] += 1
        return none
    clean = lambda t: clean_text([t], '<br/>')
    sides = [br_labels(BR_MENUS, m, tag[2], clean) if m is not None else []
             for m in choice_at[row]]
    if any(s is None for s in sides) or not any(sides):
        BR_STATS['answers not shown'] += 1
        return none
    idx = [s[0] for s in sides if s]
    if any(i != idx[0] for i in idx):
        BR_STATS['EN/JP answer order differs'] += 1
        return none
    return [f'{row}:' + ','.join(map(str, idx[0]))] + [s[1] if s else None for s in sides]


def parse_xlsx(path, name2_to_chrid):
    """Walk one CS1 XLSX file. Returns (dialogues, local_npcs) where
    dialogues is the list of dialogue tuples (same shape as 9D-sen4
    parse_script: (scene_idx, char, parts, kind, override, voice))
    and local_npcs is dict[chr_id -> {'name', 'model'}] populated from
    op-19 NPC declarations in this scena.

    CS1 t_name only carries main-cast chr_ids; named NPCs (Arseid,
    Towa, George, etc.) are bound per-scena via op 19 (the same
    `\\x13` structure the binary parser used to regex-scan).

    name2_to_chrid is the global name2 -> chr_id dict, used for the
    TK_<name> function-name fallback when ChrTalk uses the special
    char_id 0xFFFE / 0xFFFF.

    Voice extraction is not yet wired; voice will be None.

    A shown choice menu is a dialogue tuple of kind 'menu' whose parts
    are its answers (see MENU_OPS).
    """
    dialogues = []
    talk_at, show_at = {}, {}  # Location -> its lines / its menu show
    menus = {}  # (op, menu id) -> {item value: text}
    stem = os.path.splitext(os.path.basename(path))[0]
    local_npcs = {}
    scene_idx = -1
    header = None
    pending_anon = ''
    latched = {}
    current_func = ''

    for cells in _xlsx_rows(path):
        if not cells:
            continue
        first = cells[0]
        if first == 'FUNCTION':
            scene_idx += 1
            latched = {}
            pending_anon = ''
            header = None
            menus = {}
            current_func = cells[1] if len(cells) > 1 else ''
            continue
        if first == 'Location':
            header = cells
            continue
        if header is None or len(cells) < 2 or not first.isdigit() or not cells[1].isdigit():
            continue
        op = int(cells[1])

        if op == 19:  # CreateChr — declares a scena-local NPC
            chr_id = None
            model = ''
            name = ''
            cell_strings = []
            for i in range(2, len(cells)):
                if i >= len(header):
                    break
                htype = header[i]
                if htype == 'short' and chr_id is None:
                    try:
                        chr_id = int(cells[i])
                    except ValueError:
                        pass
                elif htype == 'string':
                    cell_strings.append(_strip_trailing_garbage(cells[i]))
            # cell_strings[0] = model (e.g. 'C_NPC027'),
            # cell_strings[1] = display name (e.g. 'Arseid'),
            # later strings include TK_<func> references.
            if cell_strings:
                model = cell_strings[0]
            if len(cell_strings) >= 2:
                name = cell_strings[1]
            if chr_id is not None and chr_id < 0xF000 and (name or model):
                # Only take the first declaration per chr_id within a file.
                local_npcs.setdefault(chr_id, {'name': name, 'model': model})
            continue

        if op == 26:  # ChrTalk
            char_id = None
            segments = _xlsx_segments(cells, header, want_chrid=True)
            char_id = segments['chrid']
            seg_list = segments['segments']
            parts = [s for _, ps in seg_list for s in ps]
            if not parts:
                continue
            if is_animation_trigger(parts):
                pending_anon = ''
                continue
            voice = next((v for v, _ in seg_list if v is not None), None)
            override = pending_anon
            if not override and char_id is not None:
                override = latched.get(char_id, '')
            pending_anon = ''
            char = ('id', char_id) if char_id is not None else None
            d = (scene_idx, char, parts, 'chr', override, voice, current_func, seg_list)
            dialogues.append(d)
            talk_at.setdefault(int(first), []).append(d)

        elif op == 24:  # AnonymousTalk
            segments = _xlsx_segments(cells, header, want_chrid=False)
            seg_list = segments['segments']
            parts = [s for _, ps in seg_list for s in ps]
            voice = next((v for v, _ in seg_list if v is not None), None)
            if not parts:
                continue
            if is_animation_trigger(parts):
                pending_anon = ''
                continue
            override = pending_anon
            pending_anon = ''
            d = (scene_idx, None, parts, 'anon', override, voice, current_func, seg_list)
            dialogues.append(d)
            talk_at.setdefault(int(first), []).append(d)

        elif op == 29:  # SetChrName
            name = ''
            target_id = None
            for i in range(2, len(cells)):
                if i >= len(header):
                    break
                htype = header[i]
                if htype == 'string' and not name:
                    name = _strip_trailing_garbage(cells[i])
                elif htype == 'short' and target_id is None:
                    try:
                        target_id = int(cells[i])
                    except ValueError:
                        pass
            if not name:
                continue
            if target_id in (0xFFFF, 0xFFFE, 0xFFFD):
                pending_anon = name
            elif target_id is not None:
                latched[target_id] = name

        elif op in MENU_OPS and len(cells) > 3:
            sub, key = cells[2], (op, cells[3])
            if sub == '0':
                menus[key] = {}
            elif sub in ('1', '9') and len(cells) > 5:
                items = menus.setdefault(key, {})
                text = cells[4].rstrip('\ufffd\x00')
                if sub == '1':
                    items.pop(cells[5], None)
                    items[cells[5]] = text
                elif items:
                    last = next(reversed(items))
                    items[last] += text
            elif sub == '4':
                items = menus.pop(key, None)
                menu_d = None
                if items and is_game_menu(stem, current_func):
                    menu_d = (scene_idx, None, list(items.values()), 'menu',
                              '', None, current_func, [])
                    dialogues.append(menu_d)
                    BR_MENUS[id(menu_d)] = (menu_d, [int(v) if v.lstrip('-').isdigit() else None
                                                     for v in items], list(items.values()))
                var = cells[4] if len(cells) > 4 else ''
                show_at[int(first)] = (int(var) if var.isdigit() else None, menu_d)

    # Drop adjacent voiced duplicates (same logic as 9D-sen4). Voice is
    # currently None for everything so this no-ops, but keep the block
    # so it activates once voice extraction is added.
    deduped = []
    groups = []        # (kept line, [it and the copies dropped for it])
    prev_sig = None
    prev_voiced = False
    for d in dialogues:
        scene, char, parts, dkind, override, voice, _func, _segs = d
        if dkind == 'menu':
            deduped.append(d)
            continue
        is_voiced = voice is not None
        if char is not None and parts and is_voiced:
            sig = (scene, char, tuple(parts), dkind)
            if sig == prev_sig and prev_voiced:
                prev_group[1].append(d)
                continue
            prev_sig = sig
            prev_voiced = True
        else:
            prev_sig = None
            prev_voiced = False
        deduped.append(d)
        groups.append((d, [d]))
        if prev_voiced:
            prev_group = groups[-1]
    br_finish(path, talk_at, show_at, groups)
    return deduped, local_npcs


def normalize_name(raw):
    if not raw:
        return ''
    return LEADING_DIGITS_RE.sub('', raw).strip()


SYNTHETIC_CHRID_START = 100000


def load_tname_from_sqlite(db_path):
    """Returns dict chr_id -> {'name', 'model', 'faceTexture', 'name2'}.
    Source: NameTableData rows from t_name.tbl. CS1 schema:
      - unknown_string_1 = model (e.g. 'C_PLY000')
      - unknown_string_4 = faceTexture (e.g. 'FC_PLY000')
      - no name2 column

    CS1 reserves chr_id 0xFFFF for named NPCs that have no fixed slot
    (Claire, Rufus, Arseid, etc. — 272 such entries). Each gets a
    synthetic chr_id starting at SYNTHETIC_CHRID_START so name lookups
    can succeed via the OP_27 / TK_<name> function-name fallback. EN
    and JP DBs are extracted in parallel so positional ordering aligns.
    """
    c = sqlite3.connect(db_path)
    cur = c.execute(
        "SELECT character, name, unknown_string_1, unknown_string_4 "
        "FROM NameTableData WHERE file = 't_name.tbl'"
    )
    out = {}
    synth = SYNTHETIC_CHRID_START
    for chr_id, name, model, face_tex in cur:
        if chr_id == 0xFFFF or chr_id is None:
            key = synth
            synth += 1
        elif chr_id in out:
            continue
        else:
            key = chr_id
        out[key] = {
            'name': name or '',
            'model': model or '',
            'faceTexture': face_tex or '',
            'name2': '',
        }
    c.close()
    return out


def load_tvoice_from_sqlite(db_path):
    """Returns dict voice_id -> clip filename stem (no extension).

    Skips `pc8v...` clips (CS1 voice IDs 60000-64609): these are
    PC-port placeholder references in the bytecode that don't have
    matching shipped audio files. Lines tagged with these IDs (e.g.
    parenthesised inner-thought balloons) aren't actually voiced in
    the released game, so omitting them here makes the segment
    renderer correctly emit no audio link for those rows."""
    c = sqlite3.connect(db_path)
    cur = c.execute("SELECT id, clip FROM voice")
    out = {}
    for vid, clip in cur:
        if vid is None or not clip:
            continue
        if clip.startswith('pc'):
            continue
        out.setdefault(vid, clip)
    c.close()
    return out


def voice_wrap(html_text, voice_file):
    return (
        f'<a href="javascript:void(0)" class="dialogue-line" '
        f'data-audio="talk/{GAME_ID}/{voice_file}.ogg">'
        f'{html_text}</a>'
    )


def render_html_segments(segments, tvoice=None):
    """Render (voice_id, [parts]) segments into HTML. Each paragraph
    is independently voice-wrapped (when `tvoice` is given and the
    segment has a voice id), then joined with `<br/><br/>` to mirror
    the original paragraph breaks. Pass `tvoice=None` for sides without
    voice (EN)."""
    pieces = []
    for vid, parts in segments:
        text = clean_text(parts, '<br/>')
        if not text:
            continue
        if tvoice is not None and vid is not None:
            vfile = tvoice.get(vid)
            if vfile:
                text = voice_wrap(text, vfile)
        pieces.append(text)
    return '<br/><br/>'.join(pieces)


def render_search_segments(segments):
    """Plain-text version: paragraphs joined with a single space so
    'Sentence one.' and 'Sentence two.' don't get glued into
    'Sentence one.Sentence two.' in the search-text column."""
    pieces = []
    for _vid, parts in segments:
        text = clean_text(parts, ' ')
        if text:
            pieces.append(text)
    return ' '.join(pieces)


def portrait_from_chrid(chrid):
    """CS1 has no costume variants — straight chr_id*10 scheme.
    Rean (0) -> avf0000, Alisa (1) -> avf0010, Sara (11) -> avf0110.
    Synthetic chr_ids assigned to 0xFFFF NPC entries skip the avf
    lookup (their note_chr fallback handles them via model field)."""
    if chrid is None or chrid >= SYNTHETIC_CHRID_START:
        return None
    pf = f'avf{chrid * 10:04d}.webp'
    return pf if pf in AVAILABLE_PORTRAITS else None


def note_from_chrid(chrid):
    """CS1 note icons are keyed by chr_id (Vivi chrId 85 -> note_chr085,
    Towa chrId 52 -> note_chr052) — NOT by the trailing number in the
    model name (Vivi's model is C_NPC188 but her note is note_chr085).
    Synthetic chr_ids assigned to 0xFFFF entries are above
    SYNTHETIC_CHRID_START and skip the lookup."""
    if chrid is None or chrid >= SYNTHETIC_CHRID_START or chrid >= 1000:
        return None
    pf = f'note_chr{chrid:03d}.webp'
    return pf if pf in AVAILABLE_NOTES else None


def _ruby_base_start(text, end_pos, byte_count):
    """Walk backward from `end_pos` consuming Shift-JIS bytes until we
    hit `byte_count`. Returns the character index where the base text
    starts. CS1 ruby `#NR...#` encodes N as the byte length of the
    preceding text in Shift-JIS, where each Japanese char is 2 bytes."""
    consumed = 0
    i = end_pos
    while i > 0 and consumed < byte_count:
        ch = text[i - 1]
        try:
            consumed += len(ch.encode('cp932'))
        except UnicodeEncodeError:
            consumed += 2  # assume Japanese width when unencodable
        i -= 1
    return i


def _apply_ruby(text, html):
    """Resolve `<base>#NR<reading>#` ruby markup. For HTML output, wrap
    base+reading in `<ruby>` tags so the reading shows above the kanji.
    For plain text, drop the marker — the base remains because it's
    written before the marker. Iterates because a string may contain
    multiple ruby spans."""
    while True:
        m = RUBY_RE.search(text)
        if not m:
            return text
        # Empty digit count (`#R<reading>#`) appears rarely and isn't true
        # ruby — treat as count=0 so both markers + reading are dropped.
        count = int(m.group(1)) if m.group(1) else 0
        reading = m.group(2)
        if count == 0:
            text = text[:m.start()] + text[m.end():]
            continue
        base_start = _ruby_base_start(text, m.start(), count)
        if html and reading:
            base = text[base_start:m.start()]
            repl = f'<ruby>{base}<rt>{reading}</rt></ruby>'
            text = text[:base_start] + repl + text[m.end():]
        else:
            text = text[:m.start()] + text[m.end():]


def strip_junk_brackets(text):
    """Iteratively strip bracket-only control tokens (loop handles nested
    forms like `[HHHH[autoM0]]` and `[8[autoE8]]` — first pass removes the
    inner `[autoXX]`, leaving `[HHHH]`/`[8]` for the next pass)."""
    prev = None
    while prev != text:
        prev = text
        for pat in JUNK_BRACKET_SUBS:
            text = pat.sub('', text)
    return text


def clean_text(parts, newline):
    text = ''.join(parts)
    # Ruby markup needs to be resolved before LEFTOVER_CODE_RE strips
    # the `#NR` opener and orphans the reading + closing `#`.
    text = _apply_ruby(text, html=(newline == '<br/>'))
    text = CONTROL_CODE_RE.sub('', text)
    text = LEFTOVER_CODE_RE.sub('', text)
    text = strip_junk_brackets(text)
    # Stray `#` chars (separators between codes, ruby closers without a
    # paired opener) survive both regexes — drop them.
    text = text.replace('#', '')
    text = text.replace('\n', newline)
    if newline == ' ':
        text = WHITESPACE_RE.sub(' ', text)
    # Decompiler mismaps Shift-JIS NEC `♥` (0x87 0x9D) onto `㈱`
    # (0x87 0x9F) — both bytes are CP932 NEC special chars and the
    # lookup is off by one. Patch back here before emit.
    text = text.replace('㈱', '♥')
    return text.strip()


def collect_files(*parts):
    """List .xlsx files under SCRIPTS_ROOT/<parts...>, returning
    {stem: full_path}."""
    d = os.path.join(SCRIPTS_ROOT, *parts)
    if not os.path.isdir(d):
        return {}
    return {
        entry[:-5]: os.path.join(d, entry)
        for entry in os.listdir(d)
        if entry.endswith('.xlsx')
        and ' ' not in entry
        and entry[:-5] not in SKIP_STEMS
    }


def is_game_menu(stem, func):
    """False for the developer menus left out (DEBUG_MENU_*_RE)."""
    return not (DEBUG_MENU_STEM_RE.match(stem) or DEBUG_MENU_FUNC_RE.search(func))


def choice_answers(items, newline):
    return [t for t in (clean_text([x], newline) for x in items) if t]


def choice_search(items):
    return ' / '.join(choice_answers(items, ' '))


def choice_html(items):
    answers = choice_answers(items, '<br/>')
    if not answers:
        return ''
    return '<div class="choices">' + ''.join(f'<div>{x}</div>' for x in answers) + '</div>'


def sql_escape(s):
    return s.replace('\\', '\\\\').replace("'", "''").replace('\x1a', '\\Z')


def _voice_prefix(filename):
    """Extract the speaker-identifying prefix from a voice clip name.

    CS1 clips look like `8v00xxx` / `c8v0xxx` (no underscores) where the
    `##` after the leading prefix encodes the speaker's chr_id. The
    first 4 characters serve as a reliable speaker bucket: '8v00' = Rean,
    '8v01' = Alisa, etc.
    """
    if not filename:
        return ''
    us = filename.find('_')
    if us > 0:
        return filename[:us]
    return filename[:4] if len(filename) >= 4 else filename


def build_chr_alias(parsed_files, jp_tname, tvoice):
    """Same shape as 9D-sen4 — learns voice_prefix -> chr_id from voiced
    dialogues whose chr_id is in t_name. CS2 voice extraction isn't wired
    yet so this map will be empty until that's added; harmless."""
    from collections import Counter
    prefix_known = {}
    for parsed in parsed_files:
        for d in parsed:
            scene, char, parts, dkind, override, voice, _func, _segs = d
            if voice is None or char is None:
                continue
            if char[0] != 'id':
                continue
            cid = char[1]
            if cid not in jp_tname:
                continue
            fn = tvoice.get(voice) or ''
            prefix = _voice_prefix(fn)
            if not prefix:
                continue
            prefix_known.setdefault(prefix, Counter())[cid] += 1
    return {p: cnt.most_common(1)[0][0] for p, cnt in prefix_known.items()}


def _lcs_pairs(a, b):
    def sig(d):
        return (d[0], d[3], d[1])
    n, m = len(a), len(b)
    dp = [[0] * (m + 1) for _ in range(n + 1)]
    for i in range(n):
        ai = sig(a[i])
        for j in range(m):
            if ai == sig(b[j]):
                dp[i + 1][j + 1] = dp[i][j] + 1
            else:
                dp[i + 1][j + 1] = max(dp[i + 1][j], dp[i][j + 1])
    out = []
    i, j = n, m
    while i > 0 and j > 0:
        if sig(a[i - 1]) == sig(b[j - 1]):
            out.append((a[i - 1], b[j - 1]))
            i -= 1
            j -= 1
        elif dp[i - 1][j] >= dp[i][j - 1]:
            out.append((a[i - 1], None))
            i -= 1
        else:
            out.append((None, b[j - 1]))
            j -= 1
    while i > 0:
        out.append((a[i - 1], None))
        i -= 1
    while j > 0:
        out.append((None, b[j - 1]))
        j -= 1
    out.reverse()
    return out


def align_scenes(en_d, jp_d):
    en_by = {}
    jp_by = {}
    for d in en_d:
        en_by.setdefault(d[0], []).append(d)
    for d in jp_d:
        jp_by.setdefault(d[0], []).append(d)
    aligned = []
    for scene in sorted(set(en_by) | set(jp_by)):
        aligned.extend(_lcs_pairs(en_by.get(scene, []), jp_by.get(scene, [])))
    return aligned


def align_with_menus(en_d, jp_d):
    """align_scenes, with choice menus kept out of the dialogue LCS so
    they can't change how the talk rows pair up. Menus are paired among
    themselves, then each goes back in after the row it followed (its
    EN position, else its JP one)."""
    menu = lambda d: d[3] == 'menu'
    pairs = align_scenes([d for d in en_d if not menu(d)], [d for d in jp_d if not menu(d)])
    menu_pairs = align_scenes([d for d in en_d if menu(d)], [d for d in jp_d if menu(d)])
    anchor = {}
    for ds in (en_d, jp_d):
        prev, scene = None, None
        for d in ds:
            if d[0] != scene:
                prev, scene = ('start', d[0]), d[0]
            if menu(d):
                anchor[id(d)] = prev
            else:
                prev = id(d)
    after = {}
    for mp in menu_pairs:
        after.setdefault(anchor[id(mp[0] or mp[1])], []).append(mp)
    out = []
    for p in pairs:
        scene = (p[0] or p[1])[0]
        out.extend(after.pop(('start', scene), []))
        out.append(p)
        for d in p:
            if d is not None:
                out.extend(after.pop(id(d), []))
    for rest in after.values():
        out.extend(rest)
    out.sort(key=lambda p: (p[0] or p[1])[0])  # stable: only places menu-only scenes
    return out


def load_active_voice(db_path):
    """ActiveVoiceTableData rows in table order, as
    (row, portrait, voice_id, chr_id, text, sets_flag, needs_flag).

    CS1's schema is mostly unnamed: unknown_data_1 packs the voice id
    and speaker chr_id (two u16s), and unknown_data carries the flag
    the line sets when it plays (u16 at 4) and the flag it waits for
    (u16 at 6, 0 = opens an exchange). That flag chain is the only
    thing grouping lines into exchanges -- CS2+ have explicit group
    numbers instead."""
    c = sqlite3.connect(db_path)
    cur = c.execute(
        "SELECT unknown_short_1, unknown_string_1, unknown_data_1, unknown_string_2, unknown_data "
        "FROM ActiveVoiceTableData ORDER BY rowid"
    )
    out = []
    for row, portrait, ids, text, data in cur:
        voice_id, chr_id = struct.unpack('<HH', ids)
        sets_flag, needs_flag = struct.unpack('<HH', data[4:8])
        out.append((row, portrait, voice_id, chr_id, text, sets_flag, needs_flag))
    c.close()
    return out


def active_voice_exchanges():
    """Pair EN/JP active voice rows and group them into exchanges.

    A line joins the exchange of the line that sets the flag it waits
    for. A few lines are listed twice with the same voice and text,
    once after each of two alternative openers (rows 15 / 431, 18 /
    432); those are emitted once, in the first exchange that plays
    them."""
    en = load_active_voice(EN_ACTIVE)
    jp = load_active_voice(JP_ACTIVE)
    assert [r[:4] for r in en] == [r[:4] for r in jp], 'EN/JP active voice tables differ'
    exchange_of_flag = {}
    exchanges = []
    seen = set()
    for e, j in zip(en, jp):
        _, _, voice_id, chr_id, text, sets_flag, needs_flag = e
        if needs_flag and needs_flag in exchange_of_flag:
            exchange = exchange_of_flag[needs_flag]
        else:
            exchange = []
            exchanges.append(exchange)
        exchange_of_flag[sets_flag] = exchange
        if (voice_id, chr_id, text) in seen:
            continue
        seen.add((voice_id, chr_id, text))
        exchange.append((e, j))
    return [x for x in exchanges if x]


def main():
    en_scena = collect_files('scena', 'dat_us')
    jp_scena = collect_files('scena', 'dat')
    en_talk = collect_files('talk', 'dat_us')
    jp_talk = collect_files('talk', 'dat')
    print(f'files  EN scena={len(en_scena)}  JP scena={len(jp_scena)}  '
          f'EN talk={len(en_talk)}  JP talk={len(jp_talk)}')

    en_tname = load_tname_from_sqlite(EN_SQLITE)
    jp_tname = load_tname_from_sqlite(JP_SQLITE)
    tvoice = load_tvoice_from_sqlite(JP_SQLITE)
    print(f't_voice  entries={len(tvoice)}')
    # CS1's NameTableData has no name2 column. Derive name2 keys from
    # the EN display names (lowercased, spaces stripped) so tk_<name>.xlsx
    # speaker fallback can match e.g. tk_alisa.xlsx -> 'Alisa' -> chr_id 1.
    # Multi-word names like 'Princess Alfin' also get a last-word key
    # ('alfin') so tk_alfin.xlsx resolves.
    name2_to_chrid = {}
    for cid, e in en_tname.items():
        n = (e.get('name') or '').strip()
        if not n:
            continue
        keys = {n.lower().replace(' ', '')}
        last = n.split()[-1].lower() if ' ' in n else None
        if last:
            keys.add(last)
        for k in keys:
            name2_to_chrid.setdefault(k, cid)
    # Reverse map display-name -> chr_id for both languages. Used to
    # recover an icon when the speaker came from an OP_27 override (the
    # original chr_id may be a placeholder like 0xFFFD that doesn't
    # resolve, but the override name does match a t_name entry).
    name_to_chrid = {}
    for tname in (jp_tname, en_tname):
        for cid, e in tname.items():
            n = e.get('name', '')
            if n:
                name_to_chrid.setdefault(n, cid)
    print(f'en t_name={len(en_tname)}  jp t_name={len(jp_tname)}  '
          f'name2={len(name2_to_chrid)}  name_idx={len(name_to_chrid)}')

    cache = {}

    def get(path):
        if path is None:
            return [], {}
        hit = cache.get(path)
        if hit is None:
            try:
                hit = parse_xlsx(path, name2_to_chrid)
            except Exception as e:
                print(f'WARN: failed to parse {path}: {e}', file=sys.stderr)
                hit = ([], {})
            cache[path] = hit
        return hit

    # Voice-prefix bridge — placeholder until voice extraction is added.
    all_jp_dialogues = []
    for path in list(jp_scena.values()) + list(jp_talk.values()):
        d, _ = get(path)
        all_jp_dialogues.append(d)
    voice_prefix_to_known = build_chr_alias(all_jp_dialogues, jp_tname, tvoice)
    print(f'voice prefix -> chr_id map: {len(voice_prefix_to_known)} entries')

    def resolve_via_voice(voice_id, side_tname):
        if voice_id is None:
            return ''
        cid = chrid_from_voice(voice_id)
        if cid is None:
            return ''
        if cid in side_tname:
            return side_tname[cid].get('name', '')
        return ''

    def chrid_from_voice(voice_id):
        """Map a CS1 voice id back to a chr_id via the learned
        voice-prefix bridge (builds prefix -> chr_id from voiced rows
        whose chr_id is already in t_name)."""
        if voice_id is None:
            return None
        clip = tvoice.get(voice_id, '')
        if not clip:
            return None
        return voice_prefix_to_known.get(_voice_prefix(clip))

    def resolve_chrid(char, talk_fallback_chrid=None, local_npcs=None):
        if char is None:
            return None
        if char[0] == 'id':
            cid = char[1]
            if cid in jp_tname or cid in en_tname:
                return cid
            if local_npcs and cid in local_npcs:
                return cid
            return talk_fallback_chrid
        return None

    def talk_fallback(stem):
        if not stem.startswith('tk_'):
            return None
        return name2_to_chrid.get(stem[3:])

    def local_name2_lookup(key, en_npcs, jp_npcs, global_name2):
        """Map TK_<key> function name to a chr_id. Search per-file op-19
        NPC declarations on the EN side first (their names are the
        canonical English forms that match the TK_ function names like
        TK_Gyler -> 'gyler'), then fall back to the global t_name-derived
        name2 map."""
        for npcs in (en_npcs, jp_npcs):
            if not npcs:
                continue
            for cid, e in npcs.items():
                n = (e.get('name') or '').strip()
                if not n:
                    continue
                if n.lower().replace(' ', '') == key:
                    return cid
                if ' ' in n and n.split()[-1].lower() == key:
                    return cid
        return global_name2.get(key)

    def speaker_name(char, override, side_tname, talk_fb,
                     local_npcs_jp=None, local_npcs_en=None,
                     side='jp', voice_id=None):
        if override:
            return override
        chrid = resolve_chrid(char, talk_fb, local_npcs_jp or local_npcs_en)
        if chrid is not None and chrid in side_tname:
            return side_tname[chrid]['name']
        if chrid is not None:
            local = local_npcs_en if side == 'en' else local_npcs_jp
            if local and chrid in local:
                return local[chrid].get('name', '')
        return resolve_via_voice(voice_id, side_tname)

    def candidate_chrids(char, override, side_speaker, talk_fb,
                         local_npcs=None, voice_id=None):
        """Yield chr_ids worth trying for portrait/note lookup.

        Name-based lookup goes FIRST: the original CS1 binary script
        keyed icons off the resolved speaker name (`reverse_names_eng
        [eng_chr_name]`), which is the same approach. This matters when
        OP_27 overrides change the displayed speaker — e.g.
        `ChrTalk(0=Rean, ...)` with override `'Sara'` should show Sara's
        icon, not Rean's. Falling back to the row's raw chr_id only when
        the name doesn't resolve.

        Voice-prefix bridge is intentionally NOT consulted here: CS1
        voice clips use only ~10 distinct 4-char prefixes ('e8v0',
        'e8v1', ...) so the bridge collapses thousands of speakers to a
        handful of representative chr_ids and produces wrong icons for
        op-19 scena-local NPCs (Vulcan/Scarlet/Terrorist whose voice
        prefix happens to match Patrick or Beatrix). The original binary
        script never used voice for icon lookup either."""
        seen = set()
        for nm in (override, side_speaker):
            if nm:
                cid = name_to_chrid.get(nm)
                if cid is not None and cid not in seen:
                    seen.add(cid); yield cid
        chrid = resolve_chrid(char, talk_fb, local_npcs)
        if chrid is not None and chrid not in seen:
            seen.add(chrid); yield chrid

    def row_portrait(char, override, side_speaker, talk_fb,
                     local_npcs=None, voice_id=None):
        for cid in candidate_chrids(char, override, side_speaker, talk_fb,
                                     local_npcs, voice_id):
            pf = portrait_from_chrid(cid)
            if pf:
                return pf
        return None

    def row_note(char, override, side_speaker, talk_fb,
                 local_npcs_jp=None, local_npcs_en=None, voice_id=None):
        local = local_npcs_jp or local_npcs_en
        for cid in candidate_chrids(char, override, side_speaker, talk_fb,
                                     local, voice_id):
            nf = note_from_chrid(cid)
            if nf:
                return nf
        return None

    rows = []
    for kind, en_map, jp_map in (('scena', en_scena, jp_scena),
                                  ('talk', en_talk, jp_talk)):
        stems = sorted(set(en_map) | set(jp_map))
        for stem in stems:
            rownum = 1
            en_d, en_npcs = get(en_map.get(stem))
            jp_d, jp_npcs = get(jp_map.get(stem))
            talk_fb = talk_fallback(stem) if kind == 'talk' else None

            pairs = align_with_menus(en_d, jp_d)
            menu_row, choice_at, pending = {}, {}, []
            unpaired = sum(1 for e, j in pairs if e is None or j is None)
            if unpaired:
                print(f'WARN {kind}/{stem}: {unpaired} unpaired rows '
                      f'(EN={len(en_d)} JP={len(jp_d)})', file=sys.stderr)

            for en_t, jp_t in pairs:
                if (en_t or jp_t)[3] == 'menu':
                    scene = (jp_t or en_t)[0]
                    rows.append([
                        str(GAME_ID), stem, str(scene), str(rownum),
                        CHOICE_NAMES[0],
                        choice_search(en_t[2] if en_t else []),
                        choice_html(en_t[2] if en_t else []),
                        CHOICE_NAMES[1],
                        choice_search(jp_t[2] if jp_t else []),
                        choice_html(jp_t[2] if jp_t else []),
                        '', '', None, None, None,
                    ])
                    for t in (en_t, jp_t):
                        if t is not None:
                            menu_row[id(t)] = rownum
                    choice_at[rownum] = (en_t, jp_t)
                    rownum += 1
                    continue
                if en_t:
                    en_scene, en_char, en_parts, _, en_override, en_voice, en_func, en_segs = en_t
                else:
                    en_scene, en_char, en_parts, en_override, en_voice, en_func, en_segs = None, None, [], '', None, '', []
                if jp_t:
                    jp_scene, jp_char, jp_parts, _, jp_override, jp_voice, jp_func, jp_segs = jp_t
                else:
                    jp_scene, jp_char, jp_parts, jp_override, jp_voice, jp_func, jp_segs = None, None, [], '', None, '', []
                scene = jp_scene if jp_scene is not None else (en_scene if en_scene is not None else 0)

                # Resolve TK_<name> function-name fallback now that we
                # have both EN and JP local_npcs in scope. Use the EN
                # function name (canonical English form like TK_Gyler).
                func = en_func or jp_func
                if func.startswith('TK_'):
                    n2 = func[3:].lower()
                    fb = local_name2_lookup(n2, en_npcs, jp_npcs, name2_to_chrid)
                    if fb is not None:
                        if en_char and en_char[0] == 'id' and en_char[1] in (0xFFFD, 0xFFFE, 0xFFFF):
                            en_char = ('id', fb)
                        if jp_char and jp_char[0] == 'id' and jp_char[1] in (0xFFFD, 0xFFFE, 0xFFFF):
                            jp_char = ('id', fb)
                # Party-leader placeholders (0xF000 / 0xF010) almost
                # always mean Rean during main-story scenes — default
                # to chr_id 0 when no override / latched name applies.
                for ch_var in ('en_char', 'jp_char'):
                    ch = locals()[ch_var]
                    if ch and ch[0] == 'id' and ch[1] in (0xF000, 0xF010):
                        if ch_var == 'en_char':
                            en_char = ('id', 0)
                        else:
                            jp_char = ('id', 0)

                vid = jp_voice or en_voice
                en_raw = speaker_name(en_char, en_override, en_tname, talk_fb,
                                      jp_npcs, en_npcs, side='en', voice_id=vid)
                jp_raw = speaker_name(jp_char, jp_override, jp_tname, talk_fb,
                                      jp_npcs, en_npcs, side='jp', voice_id=vid)
                if en_t and jp_t:
                    if not en_raw and jp_char:
                        en_raw = speaker_name(jp_char, '', en_tname, talk_fb,
                                              jp_npcs, en_npcs, side='en', voice_id=vid)
                    if not jp_raw and en_char:
                        jp_raw = speaker_name(en_char, '', jp_tname, talk_fb,
                                              jp_npcs, en_npcs, side='jp', voice_id=vid)
                eng_chr = normalize_name(en_raw)
                jpn_chr = normalize_name(jp_raw)

                en_search = render_search_segments(en_segs) if en_segs else clean_text(en_parts, ' ')
                en_html = render_html_segments(en_segs) if en_segs else clean_text(en_parts, '<br/>')
                jp_search = render_search_segments(jp_segs) if jp_segs else clean_text(jp_parts, ' ')
                jp_html = render_html_segments(jp_segs, tvoice) if jp_segs else clean_text(jp_parts, '<br/>')

                # Pass override + resolved speaker name (JP first, then
                # EN) so the portrait can recover from speaker-name match
                # when the chr_id either is a placeholder (0xFFFD etc.)
                # or maps to a t_name entry without a shipped portrait.
                ovr = jp_override or en_override
                pfile = (row_portrait(jp_char, ovr, jp_raw, talk_fb,
                                       local_npcs=jp_npcs, voice_id=vid)
                         or row_portrait(en_char, ovr, en_raw, talk_fb,
                                          local_npcs=en_npcs, voice_id=vid))
                if pfile:
                    pc_icon = f'<img class="itp-face" src="itp/{GAME_ID}/{pfile}"/>'
                else:
                    nfile = (row_note(jp_char, ovr, jp_raw, talk_fb,
                                       local_npcs_jp=jp_npcs, local_npcs_en=en_npcs, voice_id=vid)
                             or row_note(en_char, ovr, en_raw, talk_fb,
                                          local_npcs_jp=jp_npcs, local_npcs_en=en_npcs, voice_id=vid))
                    pc_icon = f'<img class="itp-note" src="itp/{GAME_ID}/{nfile}"/>' if nfile else ''

                rows.append([
                    str(GAME_ID), stem, str(scene), str(rownum),
                    eng_chr,
                    en_search,
                    en_html,
                    jpn_chr,
                    jp_search,
                    jp_html,
                    '', pc_icon,
                ])
                pending.append((rows[-1], en_t, jp_t))
                rownum += 1
            for row, en_t, jp_t in pending:
                tag = br_resolve(en_t, jp_t, menu_row, choice_at)
                # A marker above the menu it names would read as if the
                # answer were picked before it was asked: leave those rows
                # untagged (e.g. CS2 e7050's win lines, in a scene before
                # the opponent menu).
                if tag[0] is not None and int(tag[0].split(':')[0]) > int(row[3]):
                    BR_STATS['before its menu'] += 1
                    tag = [None, None, None]
                row.extend(tag)
        print(f'done {kind}  rows={len(rows)}')

    # Active voice: one exchange per scene. The row's own portrait
    # (I_AVF0020 -> avf0020.webp) is what the game shows beside the line.
    rownum = 1
    for scene, exchange in enumerate(active_voice_exchanges(), start=1):
        for en_av, jp_av in exchange:
            _, portrait, vid, cid, en_text, _, _ = en_av
            jp_text = jp_av[4]
            char = ('id', cid)
            eng_chr, jpn_chr = ACTIVE_VOICE_SPEAKERS.get(cid) or (
                normalize_name(en_tname.get(cid, {}).get('name', '')),
                normalize_name(jp_tname.get(cid, {}).get('name', '')))
            jp_html = clean_text([jp_text], '<br/>')
            vfile = tvoice.get(vid)
            if vfile:
                jp_html = voice_wrap(jp_html, vfile)
            pfile = portrait[len('I_'):].lower() + '.webp'
            if pfile not in AVAILABLE_PORTRAITS:
                pfile = row_portrait(char, '', '', None)
            if pfile:
                pc_icon = f'<img class="itp-face" src="itp/{GAME_ID}/{pfile}"/>'
            else:
                nfile = row_note(char, '', '', None)
                pc_icon = f'<img class="itp-note" src="itp/{GAME_ID}/{nfile}"/>' if nfile else ''
            rows.append([
                str(GAME_ID), ACTIVE_VOICE_FNAME, str(scene), str(rownum),
                eng_chr,
                clean_text([en_text], ' '),
                clean_text([en_text], '<br/>'),
                jpn_chr,
                clean_text([jp_text], ' '),
                jp_html,
                '', pc_icon, None, None, None,
            ])
            rownum += 1
    print(f'done active voice  rows={rownum - 1}')

    with open(OUTPUT, 'w', encoding='utf-8') as f:
        f.write(f'delete from script where game_id = {GAME_ID};\n')
        for row in rows:
            f.write('insert into script (game_id, fname, scene, row, eng_chr_name, eng_search_text, '
                    'eng_html_text, jpn_chr_name, jpn_search_text, jpn_html_text, op_name, pc_icon_html, '
                    'branch_key, eng_branch_text, jpn_branch_text) values\n')
            f.write('(%s);\n' % ','.join('null' if c is None else "'%s'" % sql_escape(c) for c in row))

    print(f'TOTAL = {len(rows)}')
    tagged = [r for r in rows if r[12] is not None]
    print(f'branches: tagged rows {len(tagged)}, menus with tags '
          f'{len({(r[1], r[12].split(":")[0]) for r in tagged})}; ' + ', '.join(
              f'{k} {v}' for k, v in sorted(BR_STATS.items())))


if __name__ == '__main__':
    main()
