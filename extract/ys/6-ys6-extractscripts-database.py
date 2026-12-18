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

Branches: a line that follows only some of a menu's answers gets branch_key
(the Choice row and the answers' places in it, "3:0,2") and those answers'
labels (eng/jpn_branch_text). An answer runs the script its label names
(`<label>.xso` in the same folder; 0x69, Wait_Script, waits for it). Often
that only sets a flag, which the menu's script then tests, and branch_claims
follows each answer through those tests. Mostly, though, the answer's script
holds its dialogue itself; then all its rows are the answer's when nothing
else could run that script: no other menu, no other instruction or script,
nothing in the map data or the program names it (answer_files). Their key
names the menu's file too ("s_0110_menuadonis/1:0"), and so do the rows of a
script only such a script runs. A menu shown in several places of its script
(one per story state) counts as one, its first Choice row, when every copy
has the same question and the same answers run the script. The map data and
the program are read from the install (GAME_DIR, as ys-portraits.py does);
without it those rows stay untagged. Which arguments name scripts is a guess
(script_arguments), as they have no types here. English and Japanese are
followed apart, and a line is tagged only when both agree.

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
import zlib
from pathlib import Path

GAME_ID = 6
GAME_ROW = ('Ys VI: The Ark of Napishtim', 'Ys VI: Napishtim no Hako', 'イースVI -ナピシュテムの匣-')

ROOT = Path(os.environ.get('YS6_DATA', Path.home() / 'Documents' / 'programming' / 'Falcom' / 'data' / 'ys6'))
EN_ROOT, JP_ROOT = ROOT / 'data_us', ROOT / 'data'
GAME_DIR = Path(os.environ.get('YS6_DIR', Path(r'C:\Program Files (x86)\Steam\steamapps\common') / 'Ys VI'))
ARCHIVES, PROGRAM = ('data.ni', 'data_us.ni', 'data_1201.ni', 'data_a00.ni'), 'ys6_win.exe'
ENC = 'cp932'

CLASS_CALL = 2
CLASS_RETURN, CLASS_JUMP, CLASS_JUMP_FALSE, CLASS_JUMP_OTHER = 1, 3, 6, 9   # 9: on some other test
JUMP_CLASSES = (CLASS_JUMP, CLASS_JUMP_FALSE, CLASS_JUMP_OTHER)
CODE_START = 0x24
WINDOW_MSG = 0x51
MENU_INIT, MENU_ADD, MENU_SELECT = 0x54, 0x55, 0x56
MENU_CANCEL, WAIT_SCRIPT = 0xe0, 0x69        # Origin's Menu_AssignCancel, Wait_Script
FLAG_IS_EQUAL, FLAG_SET = 0x96, 0x9b         # Flag_IsEqualInt(flag, value), Flag_SetInt
# Calls that only show or wait: Window_Close, Wait_Prompt, Wait_Time, Fix,
# Unfix, Chr_DirChr, Chr_LookAtChr, Menu_MoveCursorLastScript (as Origin names them).
SAFE_FUNCS = {0x50, 0x62, 0x61, 0x39, 0x3a, 0x71, 0x72, 0xda}
# flow()'s ops: calls that leave the flags alone, and those that can't be part
# of a condition.
KEEP_OPS = ('msg', 'safe', 'test', 'cond')
PLAIN_OPS = ('msg', 'safe', 'set', 'init', 'add', 'hidden add', 'cancel', 'select', 'wait')
HIDDEN = object()                   # an answer with no text
WORD_RE = re.compile(rb'[A-Za-z_][A-Za-z0-9_]*')
MAP_FOLDER_RE = re.compile(r'^map/(s_[^/]+/)?s_[^/]+$')   # one map's folder
CODE_RE = re.compile(r'\\x[0-9a-f]', re.I)       # a code in a name, as \x1
# Arguments that always name a script, whatever else names one most of the time.
SCRIPT_ARGS = {(MENU_ADD, 1), (MENU_CANCEL, 0), (WAIT_SCRIPT, 0)}
PLAIN_RE = re.compile(r'^[!-~]*$')     # plain ASCII, no spaces
NARRATION_SLOT = 0
MENU_SLOT = 'MENU'                  # the speaker slot of a choice's row
DEV_MENU_RE = re.compile(r'^s_0551_')
CHOICE_NAME = ('Choice', '選択肢')    # a choice row's speaker, English and Japanese
CHOICE_HTML = '<div class="choices">{}</div>'
CHOICE_TITLE_HTML = '<div class="choices-title">{}</div>'
CHOICE_TITLE_RE = re.compile('<div class="choices-title">(.*?)</div>')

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
    """([(offset, function index or None, args, class)], strings) of an .xso
    file. Only calls have a function index."""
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
        out.append((start, (hi << 4) | (lo >> 4) if cls == CLASS_CALL else None, args, cls))
    if p != code_end:
        raise ValueError(f'{path}: code does not end on an instruction')
    return out, strings


def blocks(path, menus=True):
    """The script split at its jumps and other non-calls, as
    [(signature, messages)]: the block's other calls and how it ends, and its
    dialogue as (slot, name or None, text, face, offset); a choice is
    (MENU_SLOT, title or None, (answers), -1, offset)."""
    code, strings = disassemble(path)

    def string(i):
        return strings[i] if 0 <= i < len(strings) else None

    out, calls, msgs, answers = [], [], [], []
    for offset, func, args, _ in code:
        if func == WINDOW_MSG and len(args) == 4 and string(args[3]) is not None:
            msgs.append((args[0], string(args[2]) if args[2] != -1 else None, string(args[3]),
                         args[1], offset))
        elif func is not None:
            if func == MENU_INIT:
                answers = []
            elif func == MENU_ADD and args and string(args[0]) is not None:
                answers.append(string(args[0]))
            elif func == MENU_SELECT:
                if menus and answers:
                    msgs.append((MENU_SLOT, string(args[0]) if args else None, tuple(answers),
                                 -1, offset))
                answers = []
            calls.append((func, tuple(args)))
        else:
            out.append(((tuple(calls), len(args)), msgs))
            calls, msgs = [], []
    out.append(((tuple(calls), None), msgs))
    return out


def flow(path):
    """The script as (offset, class, op, args) for branch_claims. op names
    what a call does: 'msg' (a line blocks() keeps), 'test' (FLAG_IS_EQUAL;
    args (flag, value)), 'set' (FLAG_SET; (flag, value)), 'init', 'add' (an
    answer; args its label, the script it runs), 'hidden add' (one with no
    text), 'select', 'cancel' (MENU_CANCEL; the label), 'wait' (WAIT_SCRIPT;
    the label), 'safe' (SAFE_FUNCS) or 'other'; op is None for the other
    classes. Tests other than FLAG_IS_EQUAL aren't known, so are 'other'."""
    code, strings = disassemble(path)

    def string(i):
        return strings[i] if 0 <= i < len(strings) else None

    out = []
    for offset, func, args, cls in code:
        label = string(args[0]) if args else None
        if cls != CLASS_CALL:
            op = None
        elif func == WINDOW_MSG and len(args) == 4 and string(args[3]) is not None:
            op, args = 'msg', None
        elif func == FLAG_IS_EQUAL and len(args) == 2:
            op, args = 'test', tuple(args)
        elif func == FLAG_SET and len(args) == 2:
            op, args = 'set', tuple(args)
        elif func == MENU_INIT:
            op = 'init'
        elif func == MENU_ADD:
            op = 'add' if label is not None else 'hidden add'
            args = string(args[1]) if len(args) > 1 else None
        elif func == MENU_SELECT:
            op = 'select'
        elif func in (MENU_CANCEL, WAIT_SCRIPT):
            op, args = 'cancel' if func == MENU_CANCEL else 'wait', label
        else:
            op = 'safe' if func in SAFE_FUNCS or func == WINDOW_MSG else 'other'
        out.append((offset, cls, op, args))
    return out


def script_arguments(roots):
    """(function, argument place)s that name a script: SCRIPT_ARGS, and those
    that name one of the folder's scripts at least twice and otherwise hold
    only -1 or the index of a string of plain ASCII (other strings, and
    numbers that index no string, make it a number or text). Arguments have
    no types here, so this is a guess; a name in a script's strings counts
    anyway (see answer_files)."""
    named, other = collections.Counter(), set()
    for root in roots:
        for path in sorted((root / 'map').rglob('*.xso')):
            stems = {p.stem.lower() for p in path.parent.glob('*.xso')}
            try:
                code, strings = disassemble(path)
            except (ValueError, struct.error):
                continue
            for _, func, args, cls in code:
                for k, a in enumerate(args if cls == CLASS_CALL else ()):
                    s = strings[a] if 0 <= a < len(strings) else None
                    if s is not None and s.lower() in stems:
                        named[func, k] += 1
                    elif a != -1 and (s is None or not PLAIN_RE.match(s)):
                        other.add((func, k))
    return SCRIPT_ARGS | {k for k, n in named.items() if n >= 2 and k not in other}


def script_uses(path, script_args):
    """(flow, uses, strings) of a script for all_scripts: uses are
    (instruction index, a script name it names, lower case)."""
    code, strings = disassemble(path)
    uses = [(i, strings[a].lower()) for i, (_, func, args, cls) in enumerate(code)
            if cls == CLASS_CALL for k, a in enumerate(args)
            if (func, k) in script_args and 0 <= a < len(strings)]
    return flow(path), uses, {s.lower() for s in strings}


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


def shown_places(answers, lang):
    """Each answer's place among those a Choice row shows, or None."""
    out, n = [], 0
    for answer in answers:
        lines = render(clean_lines(answer, lang), True)
        out.append(n if lines else None)
        n += out[-1] is not None
    return out


def file_claims(en_path, jp_path):
    """branch_claims of a script in each language. An answer's script is in
    the same folder, in that language's archive or else the other's."""
    folder = {'en': en_path.parent, 'ja': jp_path.parent}
    return {lang: branch_claims(flow(path), answer_effect(
                lambda label, lang=lang: [folder[x] / f'{label.lower()}.xso'
                                          for x in (lang, 'ja' if lang == 'en' else 'en')]))
            for lang, path in (('en', en_path), ('ja', jp_path))}


def tag_rows(rows, start, lines_at, claims, choice_at, stats):
    """Add the branch columns to rows[start:]; lines_at is (index in rows,
    English offset, Japanese offset) of each line."""
    tags = {}
    for k, en_at, jp_at in lines_at:
        sides = []
        for lang, at in (('en', en_at), ('ja', jp_at)):
            claim = claims[lang].get(at) if at is not None else None
            sides.append((claim, claim and choice_at.get((lang, claim[0]))))
        if (en_at is None) != (jp_at is None):
            if sides[0][0] or sides[1][0]:
                stats['branch lines in one language'] += 1
            continue
        tags[k] = branch_columns(rows[k][3], *sides, stats)
    rows[start:] = [r + tags.get(start + k, NO_BRANCH) for k, r in enumerate(rows[start:])]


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
    rows, places, choice_rows = [], {}, {}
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
        claims = file_claims(en_path, jp_path)
        choice_at = choice_rows[fname] = {}
        lines_at = []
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
                for lang, m, shown in (('en', e, en_lines), ('ja', j, jp_lines)):
                    if m:
                        choice_at[lang, m[4]] = (row, shown_places(m[2], lang), shown)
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
            lines_at.append((len(file_rows), e and e[4], j and j[4]))
            file_rows.append((GAME_ID, fname, 1, row, eng, render(en_lines, False),
                              render(en_lines, True), jpn, render(jp_lines, False),
                              render(jp_lines, True), '', icon))
        # Unused copies of scripts (map s_4611, the hidden map) were never translated.
        if untranslated * 2 > row - choices:
            stats['untranslated scripts skipped'] += 1
            continue
        stats['untranslated English'] += untranslated
        stats['choices'] += choices
        tag_rows(file_rows, 0, lines_at, claims, choice_at, stats)
        rows += file_rows
        if row:
            stats['files'] += 1
            if scenes['en'].get(folder) and scenes['ja'].get(folder):
                places[fname] = (scenes['en'][folder], scenes['ja'][folder])

    outside = outside_names(GAME_DIR, ARCHIVES, PROGRAM)
    if outside is None:
        print(f'no {GAME_DIR}: answers\' own scripts are left untagged', file=err)
    else:
        roots = {'en': EN_ROOT, 'ja': JP_ROOT}
        script_args = script_arguments(roots.values())
        scripts, tables = all_scripts(roots, lambda path: script_uses(path, script_args))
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
        stats['leftover markup'] += bool(re.search(r'[<>]|\\[nx]', r[5] + r[8]))
        out.append(f'insert into script ({cols}) values\n({",".join(value(v) for v in r)});\n')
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
    print(f'branches: {stats["branch rows"]} rows tagged; {stats["branch disagreements"]} English/'
          f'Japanese disagreements; left untagged: {stats["branch lines in one language"]} lines in one '
          f'language, {stats["branch lines whose menu has no Choice row"]} of menus with no Choice row, '
          f'{stats["branch lines of hidden answers"]} of answers not shown', file=err)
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
