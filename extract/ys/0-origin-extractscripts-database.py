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
Branches: a line that follows only some of a menu's answers gets branch_key
(the Choice row and the answers' places in it, "3:0,2") and those answers'
labels (eng/jpn_branch_text). An answer runs the script its label names
(`<label>.xso` in the same folder). Often that only sets a flag, which the
menu's script then tests, and branch_claims follows each answer through
those tests. Mostly, though, the answer's script holds its dialogue itself;
then all its rows are the answer's when nothing else could run that script:
no other menu, no other instruction or script, nothing in the map data or
the program names it (answer_files). Their key names the menu's file too
("s_0110_menuadonis/1:0"), and so do the rows of a script only such a script
runs. A menu shown in several places of its script (one per story state)
counts as one, its first Choice row, when every copy has the same question
and the same answers run the script. The map data and the program are read
from the install (GAME_DIR, as ys-portraits.py does); without it those rows
stay untagged. English and Japanese are followed apart, and a line is tagged
only when both agree.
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
import zlib
from pathlib import Path

GAME_ID = 0
GAME_ROW = ('Ys Origin', 'Ys Origin', 'イース・オリジン')

ROOT = Path(os.environ.get('YSO_DATA', Path.home() / 'Documents' / 'programming' / 'Falcom' / 'data' / 'yso'))
JP_ROOT, EN_ROOT = ROOT / 'data', ROOT / 'data_us'
GAME_DIR = Path(os.environ.get('YSO_DIR', Path(r'C:\Program Files (x86)\Steam\steamapps\common') / 'Ys Origin'))
ARCHIVES, PROGRAM = ('data.ni', 'data_us.ni'), 'yso_win.exe'
ENC = 'cp932'

CLASS_CALL, CLASS_JUMP_FALSE = 2, 6
CLASS_RETURN, CLASS_JUMP, CLASS_JUMP_OTHER = 1, 3, 9   # 9: a jump on some other test
JUMP_CLASSES = (CLASS_JUMP, CLASS_JUMP_FALSE, CLASS_JUMP_OTHER)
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
CHOICE_TITLE_RE = re.compile('<div class="choices-title">(.*?)</div>')
# flow()'s ops: calls that leave the flags alone, and those that can't be part
# of a condition; functions that only show or wait, and tests.
KEEP_OPS = ('msg', 'safe', 'test', 'cond')
PLAIN_OPS = ('msg', 'safe', 'set', 'init', 'add', 'hidden add', 'cancel', 'select', 'wait')
SAFE_FUNCS = {'Window_Msg', 'Window_Close', 'Wait_Prompt', 'Wait_Time', 'Fix', 'Unfix', 'Chr_DirChr',
              'Chr_LookAtChr', 'Menu_MoveCursorLastScript'}
COND_FUNC_RE = re.compile(r'^(Flag_Is|Flag_Cmp|Chr_Is|Is|Rand$|Reg_)')
HIDDEN = object()                   # an answer with no text
WORD_RE = re.compile(rb'[A-Za-z_][A-Za-z0-9_]*')
MAP_FOLDER_RE = re.compile(r'^map/(s_[^/]+/)?s_[^/]+$')   # one map's folder
CODE_RE = re.compile(r'\\x[0-9a-f]', re.I)       # a code in a name, as \x1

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


def flow(path):
    """The script as (offset, class, op, args) for branch_claims. op names
    what a call does: 'msg' (a line messages() keeps), 'test'
    (Flag_IsEqualInt; args (flag, value)), 'set' (Flag_SetInt; (flag,
    value)), 'init', 'add' (an answer; args its label, the script it runs),
    'hidden add' (one with no text), 'select', 'cancel' (Menu_AssignCancel;
    the label), 'wait' (Wait_Script; the label), 'safe' (SAFE_FUNCS), 'cond'
    (other tests) or 'other'; op is None for the other classes."""
    out = []
    for offset, name, args in disassemble(path):
        if not isinstance(name, str):
            out.append((offset, name, None, args))
            continue
        ints = len(args) == 2 and all(isinstance(a, int) for a in args)
        label = args[0] if args and isinstance(args[0], str) else None
        if name == 'Window_Msg' and len(args) == 4 and isinstance(args[3], str):
            op, args = 'msg', None
        elif name == 'Flag_IsEqualInt' and ints:
            op, args = 'test', tuple(args)
        elif name == 'Flag_SetInt' and ints:
            op, args = 'set', tuple(args)
        elif name == 'Menu_Init':
            op = 'init'
        elif name in ('Menu_Add', 'Menu_AddSpShop'):
            op = 'add' if label else 'hidden add'
            args = args[1] if len(args) > 1 and isinstance(args[1], str) else None
        elif name == 'Menu_Select':
            op = 'select'
        elif name in ('Menu_AssignCancel', 'Wait_Script'):
            op, args = 'cancel' if name == 'Menu_AssignCancel' else 'wait', label
        elif name in SAFE_FUNCS:
            op = 'safe'
        else:
            op = 'cond' if COND_FUNC_RE.match(name) else 'other'
        out.append((offset, CLASS_CALL, op, args))
    return out


def script_uses(path):
    """(flow, uses, strings) of a script for all_scripts: uses are
    (instruction index, a string argument, lower case)."""
    code = disassemble(path)
    data = path.read_bytes()
    nwords, nstr = struct.unpack_from('<II', data, 0x1c)
    end = CODE_START + nwords * 4
    base = end + nstr * 4
    strings = {data[base + o:data.index(b'\0', base + o)].decode(ENC, 'replace').lower()
               for o in struct.unpack_from(f'<{nstr}I', data, end)}
    uses = [(i, a.lower()) for i, (_, name, args) in enumerate(code) if isinstance(name, str)
            for a in args if isinstance(a, str)]
    return flow(path), uses, strings


def choice_lines(answers):
    return [' '.join(lines) for lines in map(clean_lines, answers) if lines]


def shown_places(answers):
    """Each answer's place among those choice_lines keeps, or None."""
    out, n = [], 0
    for answer in answers:
        out.append(n if clean_lines(answer) else None)
        n += out[-1] is not None
    return out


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


# --- Choice branches --------------------------------------------------------

def menu_spans(code):
    """{index of each Menu_Select in code (flow()): (index of its Menu_Init
    or first answer, [answers' labels], cancel label)}, for menus whose
    answers all have text."""
    menus, first, labels, cancel = {}, None, [], None
    for i, (_, cls, op, args) in enumerate(code):
        if op == 'init':
            first, labels, cancel = i, [], None
        elif op in ('add', 'hidden add'):
            first = i if first is None else first
            labels.append(args if op == 'add' else HIDDEN)
        elif op == 'cancel':
            cancel = args
        elif op == 'select':
            if labels and HIDDEN not in labels:
                menus[i] = (first, labels, cancel)
            first, labels, cancel = None, [], None
    return menus


def branch_claims(code, effect):
    """{dialogue offset: (offset of the menu's Menu_Select, frozenset of
    answer places)} for the lines only some answers of one menu lead to.

    code is a script as flow() gives it; effect(label) is what an answer's
    script does to the flags (see answer_effect), or None if that isn't
    known.
    Each answer is followed from Menu_Select with the flags it set: a jump
    when false after Flag_IsEqualInt(flag, value) on a known flag takes one
    way, any other test both. Calls that might change flags (other than the
    menu's own answer scripts) forget them all. A path ends at a return, at
    a jump back to the menu or above it, and gets nowhere new at another
    menu (its lines are that menu's; it is followed on with no flags known).
    A line some answers reach and others (or the cancel script, when it is
    none of the answers) don't is theirs, unless the script reaches it from
    its start without the menu. A line two menus claim belongs to the inner
    one (the one the other reaches), or to neither."""
    index = {c[0]: i for i, c in enumerate(code)}
    sources = collections.defaultdict(set)
    for i, (_, cls, _, args) in enumerate(code):
        if cls in JUMP_CLASSES and args:
            sources[CODE_START + args[0] * 4].add(i)

    def target(i):
        args = code[i][3]
        return index.get(CODE_START + args[0] * 4) if args else None

    def tested(i):
        """(flag, value) the jump when false at i tests, or None."""
        k = i - 1
        if k < 0 or code[k][2] != 'test':
            return None
        t = code[k][3]
        while k and code[k - 1][2] == 'test' and code[k - 1][3] == t:
            k -= 1                      # the same test twice
        if k and code[k - 1][1] == CLASS_CALL and code[k - 1][2] not in PLAIN_OPS:
            return None                 # part of a longer condition
        if k and code[k - 1][1] not in (CLASS_CALL, CLASS_RETURN) + JUMP_CLASSES:
            return None
        return t

    def walk(start, flags, stop, floor, own):
        """Indices reached from start. flags is a tuple of (flag, value) or
        None to take every way; stop is not entered, nor jumps to offsets at
        or above floor; own is the labels of the menu being followed."""
        seen, todo, reached = set(), [(start, flags)], set()
        while todo:
            i, flags = todo.pop()
            if i is None or i >= len(code) or i == stop or (i, flags) in seen:
                continue
            seen.add((i, flags))
            reached.add(i)
            _, cls, op, args = code[i]
            nxt = []
            if cls == CLASS_CALL:
                if flags is not None:
                    if op == 'set':
                        flags = tuple(sorted({**dict(flags), args[0]: args[1]}.items()))
                    elif op == 'wait' and args in own:
                        pass
                    elif op not in KEEP_OPS:
                        flags = ()
                nxt = [i + 1]
            elif cls == CLASS_RETURN:
                nxt = []
            elif cls in JUMP_CLASSES:
                t = target(i)
                if t is not None and code[t][0] <= floor:
                    t = None                # back to the menu or above it
                test = tested(i) if cls == CLASS_JUMP_FALSE and flags is not None else None
                known = dict(flags or ())
                if cls == CLASS_JUMP:
                    nxt = [t]
                elif test and test[0] in known:
                    nxt = [i + 1] if known[test[0]] == test[1] else [t]
                else:
                    nxt = [i + 1, t]
            else:
                nxt = [i + 1]
            todo += [(j, flags) for j in nxt]
        return reached

    claims, reach = collections.defaultdict(list), {}
    for sel, (first, labels, cancel) in menu_spans(code).items():
        # Flags set just before the menu, on every way into it.
        pre, k = {}, first - 1
        while k >= 0 and code[k][1] == CLASS_CALL and not sources[code[k + 1][0]]:
            if code[k][2] == 'set':
                pre.setdefault(*code[k][3])
            elif code[k][2] not in KEEP_OPS:
                break
            k -= 1
        lo, hi = k + 1, sel
        if any(not lo <= s <= hi for i in range(lo + 1, hi + 1) for s in sources[code[i][0]]) \
                or any(code[i][1] == CLASS_CALL and code[i][2] not in KEEP_OPS + ('add', 'cancel', 'init')
                       for i in range(first, sel)):
            pre = {}
        own = set(labels) | {cancel}

        def answer_walk(label):
            eff = effect(label)
            if eff is None:
                return walk(sel + 1, (), None, code[sel][0], own)
            known = {f: v for f, v in pre.items() if f not in eff[1]}
            return walk(sel + 1, tuple(sorted({**known, **eff[0]}.items())), None, code[sel][0], own)

        reached = [answer_walk(label) for label in labels]
        blocked = walk(0, None, sel, -1, set())
        if cancel is not None and cancel not in labels:
            blocked |= answer_walk(cancel)
        reach[sel] = set().union(*reached)
        for i in reach[sel] - blocked:
            if code[i][2] == 'msg':
                places = frozenset(p for p, r in enumerate(reached) if i in r)
                if len(places) < len(labels):
                    claims[i].append((sel, places))

    out = {}
    for i, menu_claims in claims.items():
        inner = [c for c in menu_claims
                 if all(d is c or c[0] in reach[d[0]] for d in menu_claims)]
        if len(inner) == 1:
            out[code[i][0]] = (code[inner[0][0]][0], inner[0][1])
    return out


def answer_effect(paths):
    """effect(label) for branch_claims: what an answer's script (the first
    of paths(label) that exists) does to the flags, as ({flag: value} it
    sets, flags it may set), or None if it may set any (it calls something
    other than KEEP_OPS and Flag_SetInt). With jumps in it, every flag it
    sets only may be set."""
    cache = {}

    def effect(label):
        if label not in cache:
            path = next((p for p in paths(label) if p.exists()), None) if label else None
            sets, jumps, eff = [], False, None
            for _, cls, op, args in flow(path) if path else ():
                if cls == CLASS_CALL and op == 'set':
                    sets.append(args)
                elif cls in JUMP_CLASSES:
                    jumps = True
                elif cls != CLASS_RETURN and not (cls == CLASS_CALL and op in KEEP_OPS):
                    break
            else:
                if path:
                    eff = ({}, {f for f, _ in sets}) if jumps else (dict(sets), set())
            cache[label] = eff
        return cache[label]
    return effect

NO_BRANCH = (None, None, None)


def branch_columns(row, en, ja, stats, prefix=''):
    """(branch_key, eng_branch_text, jpn_branch_text) of a line at row. en
    and ja are, in each language, the line's claim (offset of the menu's
    Menu_Select, answer places) and the Choice row of the claimed menu as
    (row, the place each answer has among those shown or None, the answers
    shown); None where there is none. Both languages must agree. prefix is
    the menu's fname and '/' when it is in another file (row is then None)."""
    (ce, me), (cj, mj) = en, ja
    if not ce and not cj:
        return NO_BRANCH
    if not ce or not cj or ce[1] != cj[1]:
        stats['branch disagreements'] += 1
        return NO_BRANCH
    if not me or not mj or me[0] != mj[0]:
        stats['branch lines whose menu has no Choice row'] += 1
        return NO_BRANCH
    shown = []
    for m in (me, mj):
        if m[2]:
            places = {m[1][p] for p in ce[1]}
            if None in places or len(places) >= len(m[2]):
                stats['branch lines of hidden answers'] += 1
                return NO_BRANCH
            shown.append(sorted(places))
    if not shown or shown[0] != shown[-1] or row is not None and me[0] >= row:
        stats['branch disagreements'] += 1
        return NO_BRANCH
    stats['branch rows'] += not prefix
    return (f'{prefix}{me[0]}:{",".join(map(str, shown[0]))}',
            *(' / '.join(m[2][p] for p in shown[0]) if m[2] else None for m in (me, mj)))



# --- Answers' own scripts ---------------------------------------------------

def nni_names(ni_path):
    """{folder: names} of the ASCII words (4+ characters) in the map and misc
    data files (all but scripts and textures) of an NNI archive: the index
    (`.ni`) is a 16-byte header ("NNI\\0", u32 entry count, u32 name block
    size, u32 flags), 16-byte entries (u32 name hash, size, offset in the
    `.na`, name offset) and the names, each obscured (byte i less (k >> 16)
    & 0xff, k = 0x7C53F961 * 0x3D09^(i + 1) mod 2^32); a name ending in .z is
    zlib data behind u32 CRC and size."""
    def unobscure(data):
        out, k = bytearray(), 0x7C53F961
        for b in data:
            k = (k * 0x3D09) & 0xFFFFFFFF
            out.append((b - (k >> 16)) & 0xFF)
        return out

    ni = ni_path.read_bytes()
    _, n, names_size, _ = struct.unpack_from('<4sIII', ni, 0)
    toc = unobscure(ni[16:16 + n * 16])
    names = unobscure(ni[16 + n * 16:16 + n * 16 + names_size])
    out = collections.defaultdict(set)
    with open(ni_path.with_suffix('.na'), 'rb') as na:
        for _, size, pos, name_pos in struct.iter_unpack('<IIII', toc):
            name = names[name_pos:names.index(b'\0', name_pos)].decode(ENC, 'replace')
            name = name.lower().replace('\\', '/')
            plain = name[:-2] if name.endswith('.z') else name
            if not size or not plain.startswith(('map/', 'misc/')) or plain.endswith(('.xso', '.dds')):
                continue
            na.seek(pos)
            data = na.read(size)
            if name.endswith('.z'):
                try:
                    data = zlib.decompress(data[8:])
                except zlib.error:
                    pass                # not zlib after all: its words as stored
            out[plain.rsplit('/', 1)[0]] |= {w.decode().lower() for w in WORD_RE.findall(data)}
    return out


def outside_names(game_dir, archives, program):
    """Names that something other than a script may run a script by: words in
    the game's map data (objects, events; MAP_FOLDER_RE's folders count for
    that map only, others for every map) and in its program. None if the
    install isn't there."""
    paths = [game_dir / 'release' / a for a in archives]
    if not all(p.exists() and p.with_suffix('.na').exists() for p in paths) \
            or not (game_dir / program).exists():
        return None
    out = collections.defaultdict(set)
    for path in paths:
        for folder, words in nni_names(path).items():
            out[folder if MAP_FOLDER_RE.match(folder) else None] |= words
    out[None] |= {w.decode().lower() for w in WORD_RE.findall((game_dir / program).read_bytes())}
    return out


def answer_files(scripts, tables, outside, stats):
    """{(folder, script) of an answer's own script: (folder, script) of the
    menu's, then {language: [(offset of its Menu_Select, answer places)]}}
    for scripts only one menu runs, and only through its answers, or only a
    script so tagged runs (then the value is that script's). The menu may be
    shown in several places of its script (copies, a list of them here);
    tag_answer_files checks that they are copies.

    scripts is {language: {(folder, script): (flow, uses)}}, uses being
    (instruction index, lower-case script name it names); tables is
    {(folder, script): the lower-case strings of the script in either
    language}. A script is named by: a menu's Menu_Add or cancel, or a
    Wait_Script just after it; other instructions that name it; another
    script that has its name among its strings (scripts of a folder named
    *common* count for every folder); outside names (map data, the program).
    Names are a folder's scripts' (lower-case) file names; a name with a
    code the game fills in (CODE_RE) names every script it could be."""
    stems = collections.defaultdict(set)
    for folder, stem in tables:
        stems[folder].add(stem)

    def template(name):
        """A name with a code the game fills in (\\x1) as a pattern, or None."""
        parts = CODE_RE.split(name)
        if len(parts) < 2 or not re.match(r'^[\w\\]+$', name) or len(''.join(parts)) < 3:
            return None                 # no code, or text rather than a name
        return re.compile('.+'.join(map(re.escape, parts)) + '$')
    templates = {k: [t for t in map(template, strings) if t] for k, strings in tables.items()}

    def names(k, stem):
        return stem in tables[k] or any(t.match(stem) for t in templates[k])
    common = [k for k in tables if 'common' in k[0].rsplit('/', 1)[-1]]
    menu_uses = collections.defaultdict(dict)   # (folder, name) -> {lang: {(script, sel): places}}
    other_uses = collections.defaultdict(set)   # (folder, name) -> scripts naming it otherwise
    for lang, files in scripts.items():
        for (folder, stem), (code, uses) in files.items():
            spans = []
            for sel, (first, labels, _cancel) in menu_spans(code).items():
                end = sel + 1
                while end < len(code) and code[end][2] in ('safe', 'wait'):
                    end += 1
                spans.append((first, sel, end, labels))
            for i, name in uses:
                pattern = template(name)
                if pattern:
                    for other in stems[folder]:
                        if other != stem and pattern.match(other):
                            other_uses[folder, other].add(stem)
                    continue
                if name not in stems[folder] or name == stem:
                    continue
                span = next((s for s in spans if s[0] <= i < s[2]), None)
                op = code[i][2]
                if span and (op in ('add', 'cancel') and i < span[1] or op == 'wait' and i > span[1]):
                    places = frozenset(p for p, label in enumerate(span[3])
                                       if label and label.lower() == name)
                    uses_of = menu_uses[folder, name].setdefault(lang, {})
                    uses_of[stem, code[span[1]][0]] = uses_of.get((stem, code[span[1]][0]), frozenset()) | places
                else:
                    other_uses[folder, name].add(stem)
    out = {}
    for key in tables:
        folder, stem = key
        namers = {k for k in tables if k != key and (k[0] == folder or k in common) and names(k, stem)}
        if not namers:
            continue
        if stem in outside.get(folder, ()) or stem in outside[None]:
            stats['answer scripts named by map data or the program'] += bool(menu_uses.get(key))
            continue
        by_menu = menu_uses.get(key, {})
        menus = {lang: list(m.items()) for lang, m in by_menu.items()}
        if by_menu and len(namers) == 1 and not other_uses[key] and set(menus) == set(scripts):
            menu_scripts = {s for m in menus.values() for (s, _), _ in m}
            menu_script = next(iter(menu_scripts))
            if len(menu_scripts) == 1 and namers == {(folder, menu_script)} \
                    and all(places for m in menus.values() for _, places in m):
                out[key] = ((folder, menu_script),
                            {lang: sorted((sel, places) for (_, sel), places in m)
                             for lang, m in menus.items()})
                continue
        if by_menu:
            stats['answer scripts named by more than one menu or otherwise'] += 1
        elif len(namers) == 1 and {(folder, s) for s in other_uses[key]} == namers:
            out[key] = next(iter(namers))               # run only by that script
    tags = {}

    def resolve(key, seen=()):
        value = out.get(key)
        if value is None or key in seen:
            return None
        if isinstance(value[1], dict):
            return value
        return resolve(value, seen + (key,))
    for key in out:
        tag = resolve(key)
        if tag:
            tags[key] = tag
            stats['answer scripts tagged' if isinstance(out[key][1], dict)
                  else 'scripts run only by a tagged script'] += 1
    return tags


def tag_answer_files(rows, tags, fname_of, choice_at, stats):
    """Tag the rows of each answer's own script (answer_files) that have no
    tag of their own: the key names the menu's script and Choice row. A menu
    shown in several places of its script counts as one, the first Choice
    row, when in each language every copy has the same title and the same
    answers (places and labels) run the script; otherwise none is tagged."""
    at = collections.defaultdict(list)
    for k, r in enumerate(rows):
        at[r[1]].append(k)
    html = {(r[1], r[3]): (r[6], r[9]) for r in rows if r[4] == CHOICE_NAME[0]}
    for key, (menu, sides) in tags.items():
        fname, menu_fname = fname_of(*key), fname_of(*menu)
        if fname not in at or menu_fname not in choice_at:
            continue
        ends = []
        for n, lang in enumerate(('en', 'ja')):
            copies = [(choice_at[menu_fname].get((lang, sel)), (sel, places))
                      for sel, places in sides[lang]]
            if any(c is None for c, _ in copies):
                stats['answer scripts of menus with no Choice row'] += n == 0
                ends = [None]
                break

            def looks(choice, places, n=n):
                title = CHOICE_TITLE_RE.search(html[menu_fname, choice[0]][n])
                shown = [choice[1][p] for p in sorted(places)]
                return (title and title.group(1), tuple(places), tuple(shown),
                        tuple(choice[2][p] if p is not None and choice[2] else None for p in shown))
            if len({looks(c, places) for c, (_, places) in copies}) > 1:
                break
            choice, claim = min(copies, key=lambda c: c[0][0])
            ends.append((claim, choice))
        if len(ends) < 2:
            stats['answer scripts whose menus are not copies'] += ends != [None]
            continue
        stats['answer scripts of a menu shown in several places'] += len(sides['en']) > 1
        tagged = 0
        for k in at[fname]:
            r = rows[k]
            if r[4] == CHOICE_NAME[0] or r[12] is not None:
                continue
            columns = branch_columns(None, *ends, stats, prefix=f'{menu_fname}/')
            if columns[0]:
                rows[k] = r[:12] + columns
                tagged += 1
        stats['answer script rows'] += tagged
        stats['answer scripts with rows tagged'] += bool(tagged)


def all_scripts(roots, uses_of):
    """scripts and tables for answer_files from every script under roots
    ({language: root}); a script missing in one language is the other's.
    uses_of(path) is (flow, uses, lower-case strings); a script that doesn't
    parse counts as naming every word in it."""
    scripts, tables = {lang: {} for lang in roots}, collections.defaultdict(set)
    for lang, root in roots.items():
        for top in [root] + [r for x, r in roots.items() if x != lang]:
            for path in sorted((top / 'map').rglob('*.xso')):
                key = (path.parent.relative_to(top).as_posix().lower(), path.stem.lower())
                if key in scripts[lang]:
                    continue
                try:
                    code, uses, strings = uses_of(path)
                except (ValueError, struct.error):
                    tables[key] |= {w.decode().lower() for w in WORD_RE.findall(path.read_bytes())}
                    continue
                tables[key] |= strings
                scripts[lang][key] = (code, uses)
    return scripts, dict(tables)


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
    rows, choice_rows = [], {}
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
        folder = {'en': en_path.parent, 'ja': jp_path.parent}
        claims = {lang: branch_claims(flow(path), answer_effect(
                      lambda label, lang=lang: [folder[x] / f'{label.lower()}.xso'
                                                for x in (lang, 'ja')]))
                  for lang, path in (('en', en_path), ('ja', jp_path))}
        choice_at = choice_rows[fname] = {}
        lines_at = []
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
                choice_at['en', e[0]] = (row, shown_places(e[3]), en_lines)
                choice_at['ja', j[0]] = (row, shown_places(j[3]), jp_lines)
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
            lines_at.append((len(rows), e[0], j[0]))
            stats['roo lines'] += is_roo(e[3])
            rows.append((GAME_ID, fname, scene, row, eng, ' '.join(en_lines),
                         roo_html(en_lines, is_roo(e[3])), jpn, ' '.join(jp_lines),
                         roo_html(jp_lines, is_roo(j[3])), '', icon))
        stats['files'] += bool(row)
        tags = {}
        for k, en_at, jp_at in lines_at:
            sides = []
            for lang, at in (('en', en_at), ('ja', jp_at)):
                claim = claims[lang].get(at)
                sides.append((claim, claim and choice_at.get((lang, claim[0]))))
            tags[k] = branch_columns(rows[k][3], *sides, stats)
        n = len(rows) - row
        rows[n:] = [r + tags.get(n + k, NO_BRANCH) for k, r in enumerate(rows[n:])]

    outside = outside_names(GAME_DIR, ARCHIVES, PROGRAM)
    if outside is None:
        print(f'no {GAME_DIR}: answers\' own scripts are left untagged', file=err)
    else:
        scripts, tables = all_scripts({'en': EN_ROOT, 'ja': JP_ROOT}, script_uses)
        tag_answer_files(rows, answer_files(scripts, tables, outside, stats),
                         lambda folder, stem: f'{folder.rsplit("/", 1)[-1]}_{stem}', choice_rows, stats)

    cols = ('game_id, fname, scene, row, eng_chr_name, eng_search_text, eng_html_text, '
            'jpn_chr_name, jpn_search_text, jpn_html_text, op_name, pc_icon_html, '
            'branch_key, eng_branch_text, jpn_branch_text')

    def value(v):
        return 'null' if v is None else sql(v)

    out = [f'delete from script where game_id = {GAME_ID};\n']
    for r in rows:
        stats['no English'] += not r[5]
        stats['no Japanese'] += not r[8]
        stats['portraits'] += bool(r[11])
        stats['leftover markup'] += bool(re.search(r'[<>]|\\n', r[5] + r[8]))
        out.append(f'insert into script ({cols}) values\n({",".join(value(v) for v in r)});\n')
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
    print(f'branches: {stats["branch rows"]} rows tagged; {stats["branch disagreements"]} English/'
          f'Japanese disagreements; left untagged: {stats["branch lines whose menu has no Choice row"]} '
          f'lines of menus with no Choice row, {stats["branch lines of hidden answers"]} of answers '
          f'not shown', file=err)
    print(f'answers\' own scripts: {stats["answer script rows"]} rows tagged in '
          f'{stats["answer scripts with rows tagged"]} scripts; left untagged: '
          f'{stats["answer scripts named by more than one menu or otherwise"]} named by more than one '
          f'menu or otherwise, {stats["answer scripts named by map data or the program"]} by map data '
          f'or the program, {stats["answer scripts whose menus are not copies"]} by a menu shown in '
          f'several places that differ; {stats["answer scripts of a menu shown in several places"]} '
          f'tagged with the first of its copies', file=err)


if __name__ == '__main__':
    sys.stdout.reconfigure(encoding='utf-8')
    sys.stderr.reconfigure(encoding='utf-8')
    main()
