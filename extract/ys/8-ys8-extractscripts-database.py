"""Ys VIII: Lacrimosa of Dana -> SQL for the Ys database (game 8).

Reads the Steam install directly; no unpacking or decompiling. Ys VIII ships
its scripts as source: the game runs `script/*.scp` (cp932) itself, and
English comes from per-file translation tables.

Inputs, all under the install folder (GAME_DIR):

- `script/<file>.scp`: script source. Dialogue is in two call shapes:
      TalkMes("Dogi", "#3607V#000e#000mよう、アドル。", "お前さんも休憩中か？", "")
      TalkPopup("LAXIA", 0, 3, x, y, 0) { "line" "line" }
  plus narration boxes, `Message("...")` and `Message2("...")`.
  `function "name"` blocks are scenes. `SetName("...")` overrides the shown
  speaker name until `SetName("")`; `SetChrName(id, "...")` renames an id.
- `script/en/<file>.scp`: the English table for that file: NUL-separated
  pairs, Japanese then English, one pair per string in the script. It mostly
  follows the script's string order, but some files skip or reorder entries,
  so strings are matched by aligning the two sequences (difflib), with a
  plain lookup for whatever the alignment leaves out.
- `map/<map>/<map>.arg` (cp932): each map's characters, as
      NPC "Dogi" "ドギ" ... "talk:Talk_Dogi"
  i.e. internal id, Japanese name, and the scripts the character runs. The
  same id can be named differently on different maps (`Nia` is "シスター"
  until you learn her name). `map/<map>/en/<map>.arg` translates the names,
  in the same pair format as the script tables.
- `text/pc.tbl` / `text/en/pc.tbl`: the party (ADOL, LAXIA, ...).
- `text/ja/mapname.csv` / `text/en/mapname.csv`: place names per map
  (`MN_F_MP0011` -> ロンバルディア号 / Lombardia).

Speakers are resolved in this order: an active SetName, a SetChrName for the
id, the party table, the current map's .arg, then the name most maps use for
that id. `"this"` is the character whose script is running, found through the
.arg script references (`talk:Talk_Kashu` -> Kashu), or for helper functions
no map names (`Talk_Laxia2`, called from Laxia's own talk), from the function
name. `UNDEF` is narration. A speaker still unknown after that (`LEADER`, the
character the player controls) is taken from the voice clip when the line is
voiced: `text/voice.csv` maps `#3607V` to `VOCHR_DOGI`.

Text codes: `#nnnnV` voice id, `#nnnR<reading>#R` furigana over the
preceding n Shift-JIS bytes, `\\p` page break, `\\n` line break, and
`#<n><letter>` formatting (expression, color, wait, icon...), which is
dropped. Rows follow the Trails convention: one row per speech, lines joined
with <br/> in the HTML columns, pages separated by a blank line, and the
search columns hold the plain text on one line.

A choice is `MenuReset()`, a `MenuAdd(n, "answer")` per answer (some inside
if blocks) and `MenuOpen(...)`, which shows it: one row there, spoken by
"Choice" (選択肢), every answer listed (CHOICE_HTML). Menus with no text (the
timed `MenuAdd(1, "")` that lets a scene be skipped) give none.
`YesNoMenu(menu, "question", n)` prompts are rows too, the question as the
title: their answers are the game's own (YES_NO), not in the script. Dev test
scripts (tes*, test*) are skipped.

Choice branches: a row reached only through some answers of a menu gets
branch_key ('<Choice row>:<answer indexes>') and those answers' labels
(eng_branch_text, jpn_branch_text); see "choice branches" below.

Portraits: the game shows none in dialogue, but its character notebook has a
drawing of each main character. `text/{ja,en}/drchara.csv` gives each entry's
name (tab name, and the title name without the age) and its drawing,
`visual/chara/dr_<name>.itp`, which `ys-portraits.py ys8` crops to a face as
`itp/8/dr_<name>.webp`. A line whose speaker's Japanese name, or else English
name, is a notebook name (and names one drawing) gets its face. Other names
get none, even where they are the same person by another name ("Goddess
Dana", "Guard Rastell"). Run ys-portraits.py first, in the same directory;
pc_icon_html names only the images it wrote, and it leaves out the drawing of
Ura unmasked.

Run from anywhere:  python 8-ys8-extractscripts-database.py
Writes ys8.sql (scripts), ys8-places.sql and ys8-game.sql to the current
directory, and prints coverage stats to stderr.
"""

import collections
import difflib
import html
import os
import re
import sys
from pathlib import Path

GAME_ID = 8
GAME_DIR = Path(os.environ.get(
    'YS8_DIR',
    r'C:\Program Files (x86)\Steam\steamapps\common\Ys VIII Lacrimosa of Dana'))
GAME_ROW = ('Ys VIII: Lacrimosa of Dana', 'Ys VIII -Lacrimosa of DANA-',
            'イースVIII -Lacrimosa of DANA-')

SKIP_FILE_RE = re.compile(r'^(tes|test)')
PORTRAIT_DIR = Path('itp') / str(GAME_ID)
PORTRAIT_HTML = '<img class="itp-ys" width="160" height="160" src="itp/{game}/{name}.webp?v=2"/>'
# A notebook title's age, "Laxia von Roswell (19)" / "（１９歳）".
AGE_RE = re.compile(r'\s*[（(][^（()）]*[)）]\s*$')

TOKEN_RE = re.compile(
    r'//[^\n]*|/\*.*?\*/|"(?:[^"\\\n]|\\.)*"|[A-Za-z_][A-Za-z0-9_:]*'
    r'|-?\d+(?:\.\d+)?f?|\S', re.S)
NON_ASCII_RE = re.compile(r'[^\x00-\x7f]')
ONLY_CODES_RE = re.compile(r'(?:#-?\d+[A-Za-z])+\s*')
VOICE_RE = re.compile(r'#(\d+)V')
RUBY_RE = re.compile(r'#(\d+)R(.*?)#R')
# Everything else that starts with '#': `#000e`, `#-1W`, `#4C`, `#325I`, and
# the rare letter-only codes seen in a few lines (`#f`, `#%dP`), and a code
# missing its letter (`#000#5C`, `...増えた。#10`: typos in a few lines).
CODE_RE = re.compile(r'#-?\d+[A-QS-Za-z]|#-?\d+(?=#|$)|#%d[A-Za-z]|#[a-z](?![a-z])')
BREAK_RE = re.compile(r'(\\p|\\n)')
# Dummy Japanese lines like "撤去2行目" ("removal, line 2"): slots the
# developers added so the English could run a line longer than the Japanese.
# Dropped from the Japanese text; the English line they stand for is kept.
PLACEHOLDER_RE = re.compile(r'\S{0,12}[0-9０-９]行目\S{0,4}')
WS_RE = re.compile(r'\s+')

PAGE, BR = object(), object()
CHOICE_NAMES = ('Choice', '選択肢')
CHOICE_HTML = '<div class="choices">{}</div>'
CHOICE_TITLE_HTML = '<div class="choices-title">{}</div>'
YES_NO = {'ja': ('はい', 'いいえ'), 'en': ('Yes', 'No')}


def read_cp932(path):
    return path.read_bytes().decode('cp932')


def read_pairs(path):
    """A JP\\0EN\\0... table as a list of (jp, en)."""
    if not path.exists():
        return []
    # Whatever follows the last NUL is filler (a tab, or 0xFF), not an entry.
    parts = path.read_bytes().split(b'\0')[:-1]
    parts = [p.decode('utf-8') for p in parts]
    return list(zip(parts[0::2], parts[1::2]))


def tokens(text):
    """Code tokens of a script, comments dropped."""
    return [t for t in TOKEN_RE.findall(text) if not t.startswith(('//', '/*'))]


def unquote(tok):
    return tok[1:-1]


def is_text_literal(s):
    return bool(NON_ASCII_RE.search(s) or ONLY_CODES_RE.fullmatch(s))


# --- names -----------------------------------------------------------------

def load_party():
    """Party id -> JP name, and the party's JP -> EN names."""
    jp = {}
    cur = None
    for line in read_cp932(GAME_DIR / 'text/pc.tbl').splitlines():
        m = re.match(r'\s*ID\s*=\s*(\w+)', line)
        if m:
            cur = m.group(1)
        m = re.match(r'\s*NAME\s*=\s*"([^"]*)"', line)
        if m and cur:
            jp[cur] = m.group(1)
    en = dict(read_pairs(GAME_DIR / 'text/en/pc.tbl'))
    return jp, en


ARG_LINE_RE = re.compile(r'^\s*[A-Z_]+\s+"([^"]+)"\s+"([^"]*)"')
SCRIPT_REF_RE = re.compile(r'"(\w+):(\w+)"')


def load_maps():
    """Per-map character names and the scripts each character runs.

    Returns (map_names, map_en, global_jp, global_en, script_owner):
      map_names[map][id] = JP name on that map
      map_en[map][jp] = EN name on that map
      global_jp[id] = the JP name most maps use
      global_en[jp] = an EN name for that JP name (most common)
      script_owner['file:func'] = id of the character that runs it
    """
    map_names, map_en = {}, {}
    id_names = collections.defaultdict(collections.Counter)
    en_names = collections.defaultdict(collections.Counter)
    owners = collections.defaultdict(collections.Counter)
    for d in sorted((GAME_DIR / 'map').iterdir()):
        arg = d / f'{d.name}.arg'
        if not arg.exists() or SKIP_FILE_RE.match(d.name):
            continue
        names = {}
        for line in read_cp932(arg).splitlines():
            line = line.split('//', 1)[0]
            m = ARG_LINE_RE.match(line)
            if not m:
                continue
            cid, name = m.groups()
            if name:
                names.setdefault(cid, name)
                id_names[cid][name] += 1
            for f, fn in SCRIPT_REF_RE.findall(line):
                owners[f'{f}:{fn}'][cid] += 1
        map_names[d.name] = names
        pairs = read_pairs(d / 'en' / f'{d.name}.arg')
        map_en[d.name] = dict(pairs)
        for jp, en in pairs:
            if en:
                en_names[jp][en] += 1
    global_jp = {k: c.most_common(1)[0][0] for k, c in id_names.items()}
    global_en = {k: c.most_common(1)[0][0] for k, c in en_names.items()}
    script_owner = {k: c.most_common(1)[0][0] for k, c in owners.items()}
    return map_names, map_en, global_jp, global_en, script_owner


def load_voice_speakers(known_ids):
    """Voice id -> character id, from text/voice.csv (`Y8V_3607` ...
    `VOCHR_DOGI`). The VOCHR_ names are matched to script ids ignoring case;
    generic ones (VOCHR_EVENT) match nothing and are dropped."""
    by_upper = {}
    for cid in known_ids:
        by_upper.setdefault(cid.upper(), cid)
    out = {}
    for line in read_cp932(GAME_DIR / 'text/voice.csv').splitlines():
        f = [x.strip('"') for x in line.split(',')]
        if len(f) < 7 or not f[0].startswith('Y8V_'):
            continue
        who = f[6]
        if who.startswith('VOCHR_'):
            who = who[len('VOCHR_'):]
        cid = by_upper.get(who.upper())
        if cid:
            out[int(f[0][len('Y8V_'):])] = cid
    return out


# --- translation -----------------------------------------------------------

class Translator:
    """Maps a script's string literals to their English entries."""

    def __init__(self, toks, pairs, global_tl):
        self.global_tl = global_tl
        self.pairs = pairs
        lits = [(i, unquote(t)) for i, t in enumerate(toks) if t.startswith('"')]
        lits = [(i, s) for i, s in lits if s and is_text_literal(s)]
        src = [s for _, s in lits]
        tab = [jp for jp, _ in pairs]
        self.by_tok = {}
        sm = difflib.SequenceMatcher(None, src, tab, autojunk=False)
        for a, b, n in sm.get_matching_blocks():
            for k in range(n):
                self.by_tok[lits[a + k][0]] = pairs[b + k][1]
        self.lookup = {}
        for jp, en in pairs:
            self.lookup.setdefault(jp, en)
        self.misses = 0

    def en(self, tok_idx, jp):
        if tok_idx in self.by_tok:
            return self.by_tok[tok_idx]
        if jp in self.lookup:
            return self.lookup[jp]
        if jp in self.global_tl:
            return self.global_tl[jp]
        if is_text_literal(jp):
            self.misses += 1
        return None


# --- text ------------------------------------------------------------------

def _ruby_base(text, nbytes, enc):
    """Split `text` into (head, base) where base is the trailing run of
    characters taking `nbytes` bytes in `enc`."""
    used, i = 0, len(text)
    while i > 0 and used < nbytes:
        i -= 1
        used += len(text[i].encode(enc, errors='replace'))
    return text[:i], text[i:]


def clean_piece(s, enc):
    """One stretch of text with no breaks in it -> (html, search)."""
    s = CODE_RE.sub('', s)
    out_html, out_search = [], []
    pos = 0
    for m in RUBY_RE.finditer(s):
        head, base = _ruby_base(s[pos:m.start()], int(m.group(1)), enc)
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
    tail = s[pos:]
    out_html.append(html.escape(tail, quote=False))
    out_search.append(tail)
    return ''.join(out_html).strip(), ''.join(out_search).strip()


def render(lines, enc):
    """A speech's text lines -> (html, search, first voice id or None)."""
    voice = None
    units = []
    for line in lines:
        if line is None:
            continue
        if voice is None:
            m = VOICE_RE.search(line)
            if m:
                voice = int(m.group(1))
        for piece in BREAK_RE.split(line):
            if piece == '\\p':
                units.append(PAGE)
            elif piece == '\\n':
                units.append(BR)
            elif piece:
                h, t = clean_piece(piece, enc)
                if t and not (enc == 'cp932' and PLACEHOLDER_RE.fullmatch(t)):
                    units.append((h, t))
        units.append(BR)
    # Collapse runs of breaks: a run with a page break in it is a page break.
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
    html_text = ''.join(parts)
    search = WS_RE.sub(' ', ' '.join(u[1] for u in units if isinstance(u, tuple))).strip()
    return html_text, search, voice


def render_choice(jp_answers, en_answers, titles):
    """A menu's (jp, en) titles ('' for none) and answers -> (jp html, jp
    search, en html, en search); answers with no text in either language are
    left out."""
    pairs = [(render([jp], 'cp932')[:2], render([en], 'ascii')[:2])
             for jp, en in zip(jp_answers, en_answers)]
    pairs = [(j, e) for j, e in pairs if j[1] or e[1]]
    out = []
    for side, enc in ((0, 'cp932'), (1, 'ascii')):
        answers = [p[side] for p in pairs if p[side][1]]
        title_html, title = render([titles[side]], enc)[:2] if titles[side] else ('', '')
        out += [CHOICE_HTML.format((CHOICE_TITLE_HTML.format(title_html) if title else '')
                                   + ''.join(f'<div>{h}</div>' for h, _ in answers)) if answers else '',
                (title + ' ' if title and answers else '') + ' / '.join(t for _, t in answers)]
    return tuple(out)


# --- scripts ---------------------------------------------------------------

TEXT_CALLS = {'TalkMes', 'TalkPopup', 'Message', 'Message2'}


def split_args(toks, start):
    """toks[start] is '('. Returns (args, index after ')'), where args is a
    list of token-index lists, one per comma-separated argument."""
    depth, args, cur = 0, [], []
    i = start
    while i < len(toks):
        t = toks[i]
        if t == '(':
            depth += 1
            if depth > 1:
                cur.append(i)
        elif t == ')':
            depth -= 1
            if depth == 0:
                args.append(cur)
                return args, i + 1
            cur.append(i)
        elif t == ',' and depth == 1:
            args.append(cur)
            cur = []
        else:
            cur.append(i)
        i += 1
    args.append(cur)
    return args, i


def parse_file(stem, toks, tl, ctx):
    """Yield (scene, jpn_chr, eng_chr, jp_lines, en_lines, is a choice, token
    index, answer values) per speech or choice: answer values are the
    MenuAdd numbers (None if not a literal), for a choice only."""
    map_names = ctx['map_names'].get(stem, {})
    map_en = ctx['map_en'].get(stem, {})
    scene, func = -1, None
    set_name = None          # (jp, en) from SetName
    chr_override = {}        # id -> (jp, en) from SetChrName

    def en_name(jp):
        if not jp:
            return ''
        for table in (map_en, ctx['party_en'], ctx['global_en'], tl.lookup, ctx['global_tl']):
            v = table.get(jp)
            if v:
                return v
        ctx['unnamed_en'][jp] += 1
        return ''

    def names_for(cid):
        if cid in chr_override:
            return chr_override[cid]
        # Event copies of a character carry a suffix (`Nia_ev`).
        for c in (cid, cid.split('_')[0]):
            jp = (ctx['party_jp'].get(c) or map_names.get(c)
                  or ctx['global_jp'].get(c))
            if jp:
                return jp, en_name(jp)
        return None

    def this_id():
        cid = ctx['script_owner'].get(f'{stem}:{func}')
        if cid:
            return cid
        m = re.fullmatch(r'Talk_([A-Za-z]+?)(?:\d+|_[A-Za-z]+\d*)?', func or '')
        if m and (m.group(1) in ctx['global_jp'] or m.group(1) in ctx['party_jp']):
            return m.group(1)
        return None

    def speaker(arg, voice):
        """(jp, en) names; ('', '') for narration or an unknown speaker."""
        if set_name is not None:
            return set_name
        cid = None
        if len(arg) == 1:
            # Ids are usually quoted, but the engine takes bare ones too.
            t = toks[arg[0]]
            cid = unquote(t) if t.startswith('"') else t
            if cid == 'UNDEF':
                return '', ''
            if cid == 'this':
                cid = this_id()
                if cid is None:
                    ctx['unresolved_this'][f'{stem}:{func}'] += 1
        names = names_for(cid) if cid else None
        if names is None and voice is not None and voice in ctx['voice_chr']:
            names = names_for(ctx['voice_chr'][voice])
            if names:
                ctx['by_voice'] += 1
        if names is None:
            ctx['unknown_ids'][cid or '?'] += 1
            return '', ''
        return names

    def string_args(args):
        out = []
        for a in args:
            for i in a:
                if toks[i].startswith('"'):
                    out.append(i)
        return out

    i = 0
    n = len(toks)
    menu = []                # string token indices of the answers so far
    values = []              # their MenuAdd numbers
    while i < n:
        t = toks[i]
        if t == 'function' and i + 1 < n and toks[i + 1].startswith('"'):
            scene += 1
            func = unquote(toks[i + 1])
            set_name = None
            chr_override = {}
            menu, values = [], []
            i += 2
            continue
        if i + 1 < n and toks[i + 1] == '(' and t in ('MenuReset', 'MenuAdd', 'MenuOpen', 'YesNoMenu'):
            args, j = split_args(toks, i + 1)
            if t == 'YesNoMenu':
                s = string_args(args)
                if s:
                    jp = unquote(toks[s[0]])
                    yield (scene, CHOICE_NAMES[1], CHOICE_NAMES[0], list(YES_NO['ja']),
                           list(YES_NO['en']), (jp, tl.en(s[0], jp)), i, [1, 0])
            elif t == 'MenuReset':
                menu, values = [], []
            elif t == 'MenuAdd':
                s = string_args(args)
                v = br_number(toks[args[0][0]]) if args and len(args[0]) == 1 else None
                menu += s
                values += [v if isinstance(v, int) else None] * len(s)
            elif menu:
                yield (scene, CHOICE_NAMES[1], CHOICE_NAMES[0],
                       [unquote(toks[k]) for k in menu],
                       [tl.en(k, unquote(toks[k])) for k in menu], ('', ''), i, values)
                menu, values = [], []
            i = j
            continue
        if i + 1 < n and toks[i + 1] == '(' and t in (
                'SetName', 'SetChrName', *TEXT_CALLS):
            args, j = split_args(toks, i + 1)
            if t == 'SetName':
                s = string_args(args)
                if s:
                    jp = unquote(toks[s[0]])
                    set_name = (jp, tl.en(s[0], jp) or en_name(jp)) if jp else None
            elif t == 'SetChrName':
                s = string_args(args)
                if len(s) >= 2:
                    jp = unquote(toks[s[1]])
                    chr_override[unquote(toks[s[0]])] = (jp, tl.en(s[1], jp) or en_name(jp))
            else:
                if t == 'TalkMes':
                    line_toks = string_args(args[1:])
                elif t == 'TalkPopup':
                    line_toks = []
                else:
                    line_toks = string_args(args)
                if t == 'TalkPopup' and j < n and toks[j] == '{':
                    depth, k = 0, j
                    while k < n:
                        if toks[k] == '{':
                            depth += 1
                        elif toks[k] == '}':
                            depth -= 1
                            if depth == 0:
                                break
                        elif toks[k].startswith('"'):
                            line_toks.append(k)
                        k += 1
                    j = k + 1
                jp_lines = [unquote(toks[k]) for k in line_toks]
                en_lines = [tl.en(k, unquote(toks[k])) for k in line_toks]
                if t in ('TalkMes', 'TalkPopup'):
                    m = VOICE_RE.search(''.join(jp_lines))
                    jp_chr, en_chr = speaker(args[0] if args else [],
                                             int(m.group(1)) if m else None)
                else:
                    jp_chr, en_chr = '', ''
                yield scene, jp_chr, en_chr, jp_lines, en_lines, False, i, None
            i = j
            continue
        i += 1


# --- choice branches -------------------------------------------------------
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
                if name in self.stack or name not in self.funcs:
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


# Ys VIII: `function "name" { ... }` in C-like source. A menu's result is the
# flag its MenuOpen / YesNoMenu names (FLAG[TF_MENU_SELECT]); YesNoMenu gives
# 1 for Yes and 0 for No. CallFunc("file:name") calls; ExecuteFunc starts a
# thread. Either may write a flag its function (or what it calls) names.
YS8_IDENT_RE = re.compile(r'[A-Za-z_]\w*')
YS8_CALL_TARGET_RE = re.compile(r'^(?:(\w+):)?(\w+)$')


def ys8_functions(toks):
    """[(name, index of its '{')] of a script's functions."""
    out = []
    for i in range(len(toks) - 2):
        if toks[i] == 'function' and toks[i + 1].startswith('"') and toks[i + 2] == '{':
            out.append((unquote(toks[i + 1]), i + 2))
    return out


def ys8_function_refs(toks):
    """{function: (identifiers it uses, [(file or None, function) it calls or
    starts])} for one script."""
    out = {}
    for name, start in ys8_functions(toks):
        end = br_skip(toks, start)
        idents, calls = set(), []
        for k in range(start, end):
            t = toks[k]
            if t in ('CallFunc', 'ExecuteFunc') and k + 1 < end and toks[k + 1] == '(':
                for s in toks[k + 2:br_skip(toks, k + 1)]:
                    m = YS8_CALL_TARGET_RE.match(unquote(s)) if s.startswith('"') else None
                    if m:
                        calls.append(m.groups())
            elif YS8_IDENT_RE.fullmatch(t):
                idents.add(t)
        out.setdefault(name, (idents, calls))
    return out


def ys8_touched(index, stem, target, memo, active=()):
    """Identifiers the function target = (file or None, name) and what it
    calls may use; None if unknown."""
    f, name = target
    key = (f or stem, name)
    if key in memo:
        return memo[key]
    if key in active:
        return set()
    info = index.get(key[0], {}).get(name)
    if info is None:
        memo[key] = None
        return None
    out = set(info[0])
    for t in info[1]:
        sub = ys8_touched(index, key[0], t, memo, active + (key,))
        if sub is None:
            out = None
            break
        out |= sub
    memo[key] = out
    return out


def ys8_atom(ts, k):
    t = ts[k]
    num = br_number(t)
    if num is not None:
        return ('n', num), k + 1
    if t == 'FLAG' and k + 3 < len(ts) + 1 and ts[k + 1:k + 2] == ['['] and ts[k + 3:k + 4] == [']']:
        return ('v', f'FLAG[{ts[k + 2]}]'), k + 4
    if t.startswith('"'):
        return BR_UNKNOWN, k + 1
    if not YS8_IDENT_RE.fullmatch(t):
        raise ValueError(t)
    k += 1
    while k < len(ts) and ts[k] in ('(', '[', '.'):
        k = k + 2 if ts[k] == '.' else br_skip(ts, k)
    return BR_UNKNOWN, k


def ys8_cond(toks, a, b):
    return br_expr(BR_TOKEN_RE.findall(''.join(toks[a:b])), ys8_atom)


def ys8_branch_tree(stem, toks, menus, refs, index, memo):
    """({function: tree}, functions not called from one place here and
    inlined there, [functions that can't be read]) for BrWalk. menus: {token
    index of a MenuOpen / YesNoMenu: BrMenu or None}; refs: how often each
    function name is referenced anywhere."""
    fns = ys8_functions(toks)
    names = collections.Counter(name for name, _ in fns)
    calls = collections.Counter()
    for k in range(len(toks) - 2):
        if toks[k] == 'CallFunc' and toks[k + 1] == '(':
            m = YS8_CALL_TARGET_RE.match(unquote(toks[k + 2])) if toks[k + 2].startswith('"') else None
            if m and m.group(1) in (None, stem):
                calls[m.group(2)] += 1
    inline = {name for name, c in calls.items()
              if c == 1 and names[name] == 1 and refs[name] == 1}

    def flag_key(arg):
        if len(arg) == 1 and YS8_IDENT_RE.fullmatch(toks[arg[0]]):
            return f'FLAG[{toks[arg[0]]}]'
        return None

    def call_ops(i, name, args):
        if name in ('MenuOpen', 'YesNoMenu'):
            key = flag_key(args[0]) if args else None
            return [('open', menus.get(i), [(key, None)])] if key else []
        if name == 'SetFlag' and len(args) == 2:
            key = flag_key(args[0])
            v = br_number(toks[args[1][0]]) if len(args[1]) == 1 else None
            return [('set', key, v if isinstance(v, int) else None)] if key else []
        ops = []
        if name in ('CallFunc', 'ExecuteFunc'):
            for arg in args:
                for k in arg:
                    m = YS8_CALL_TARGET_RE.match(unquote(toks[k])) if toks[k].startswith('"') else None
                    if not m:
                        continue
                    if name == 'CallFunc' and m.group(1) in (None, stem) and m.group(2) in inline:
                        ops.append(('call', m.group(2), None))
                    else:
                        used = ys8_touched(index, stem, m.groups(), memo)
                        ops.append(('kill', lambda key, u=used: key.startswith('FLAG[') and (
                            u is None or key[5:-1] in u)))
        bare = {toks[k] for arg in args for k in arg
                if YS8_IDENT_RE.fullmatch(toks[k]) and toks[k - 1] != '['}
        if bare:
            ops.append(('kill', lambda key, b=bare: key.startswith('FLAG[') and key[5:-1] in b))
        return ops

    def block(i):
        """toks[i] is '{': (nodes, index after its '}')."""
        i += 1
        nodes = []
        while toks[i] != '}':
            got, i = stmt(i)
            nodes += got
        return nodes, i + 1

    def paren(i):
        if toks[i] != '(':
            raise ValueError(f'expected ( at {i}')
        j = br_skip(toks, i)
        return ys8_cond(toks, i + 1, j - 1), j

    def stmt(i):
        t = toks[i]
        if t == '{':
            return block(i)
        if t == ';':
            return [], i + 1
        if t == 'if':
            cond, j = paren(i + 1)
            body, j = stmt(j)
            other = None
            if toks[j] == 'else':
                other, j = stmt(j + 1)
            return [('if', [(i, [], cond, body)], other)], j
        if t == 'while':
            cond, j = paren(i + 1)
            body, j = stmt(j)
            return [('while', i, cond, body)], j
        if t == 'switch':
            j = br_skip(toks, i + 1)
            key = ys8_cond(toks, i + 2, j - 1)
            key = key[1] if key[0] == 'v' else None
            if toks[j] != '{':
                raise ValueError(f'switch without a block at {i}')
            j += 1
            cases = []
            while toks[j] != '}':
                if toks[j] == 'case':
                    label = toks[j + 1]
                    if label.endswith(':'):
                        j += 2
                    elif toks[j + 2] == ':':
                        j += 3
                    else:
                        raise ValueError(f'odd case at {j}')
                    v = br_number(label.rstrip(':'))
                    label = v if isinstance(v, int) else label
                    if cases and not cases[-1][1]:
                        cases[-1][0].append(label)
                    else:
                        cases.append(([label], []))
                elif toks[j] in ('default:', 'default'):
                    j += 1 if toks[j] == 'default:' else 2
                    if cases and not cases[-1][1]:
                        cases[-1][0].append('default')
                    else:
                        cases.append((['default'], []))
                else:
                    if not cases:
                        raise ValueError(f'code before a case at {j}')
                    got, j = stmt(j)
                    cases[-1][1].extend(got)
            return [('switch', i, key, cases)], j + 1
        if t in ('break', 'continue', 'return'):
            j = i + 1
            if t == 'return':
                while toks[j] not in (';', '}'):
                    j += 1
            if toks[j] == ';':
                j += 1
            return [('ret', i, []) if t == 'return' else (t,)], j
        if YS8_IDENT_RE.fullmatch(t) and toks[i + 1] == '(':
            args, j = split_args(toks, i + 1)
            if args == [[]]:
                args = []
            if toks[j] == '{':
                end = br_skip(toks, j)
                if all(x.startswith('"') or x in (',', ';') for x in toks[j + 1:end - 1]):
                    j = end
            if toks[j] == ';':
                j += 1
            return [('s', i, call_ops(i, t, args))], j
        raise ValueError(f'unexpected {t!r} at token {i}')

    funcs, roots, failed = {}, [], []
    for name, start in fns:
        key = name if names[name] == 1 else f'{name}#{start}'
        try:
            funcs[key] = block(start)[0]
        except (ValueError, IndexError) as e:
            # Unbalanced braces in a few scripts: leave the function untagged.
            failed.append(f'{key}: {e}')
            continue
        if key not in inline:
            roots.append(key)
    return funcs, roots, failed


def load_faces():
    """(Japanese name -> drawing, English name -> drawing) from the character
    notebook, for drawings ys-portraits.py wrote; a name of more than one
    drawing is left out."""
    out = []
    for lang in ('ja', 'en'):
        by_name = collections.defaultdict(set)
        for line in (GAME_DIR / 'text' / lang / 'drchara.csv').read_text(encoding='utf-8').splitlines():
            f = line.split('\t')
            if len(f) < 9 or not f[0].startswith('DRCHA_'):
                continue
            if not (PORTRAIT_DIR / f'{f[8]}.webp').exists():
                continue
            for name in (f[6].strip(), AGE_RE.sub('', f[7]).strip()):
                if name:
                    by_name[name].add(f[8])
        out.append({n: d.pop() for n, d in by_name.items() if len(d) == 1})
    return out


def sql(s):
    if s is None:
        return 'null'
    return "'" + str(s).replace("'", "''") + "'"


def main():
    party_jp, party_en = load_party()
    map_names, map_en, global_jp, global_en, script_owner = load_maps()

    script_dir = GAME_DIR / 'script'
    stems = sorted(p.stem for p in script_dir.glob('*.scp')
                   if not SKIP_FILE_RE.match(p.stem))
    # Every table's entries, as a last-resort lookup across files.
    global_tl = {}
    for p in sorted((script_dir / 'en').glob('*.scp')):
        for jp, en in read_pairs(p):
            global_tl.setdefault(jp, en)

    known_ids = set(party_jp) | set(global_jp)
    ctx = dict(voice_chr=load_voice_speakers(known_ids), by_voice=0,
               map_names=map_names, map_en=map_en, global_jp=global_jp,
               global_en=global_en, script_owner=script_owner,
               party_jp=party_jp, party_en=party_en, global_tl=global_tl,
               unknown_ids=collections.Counter(),
               unresolved_this=collections.Counter(),
               unnamed_en=collections.Counter())

    if not PORTRAIT_DIR.is_dir():
        print(f'no {PORTRAIT_DIR}: run ys-portraits.py ys8 here first for portraits', file=sys.stderr)
    jp_faces, en_faces = load_faces()
    portraits = 0

    # For choice branches: how often each function is named anywhere (a
    # call, a thread, a character's script), and what each one uses.
    refs, index = collections.Counter(), {}
    for p in sorted(script_dir.glob('*.scp')):
        toks = tokens(read_cp932(p))
        for k, t in enumerate(toks):
            m = YS8_CALL_TARGET_RE.match(unquote(t)) if t.startswith('"') else None
            if m and toks[k - 1] != 'function':
                refs[m.group(2)] += 1
        index[p.stem] = ys8_function_refs(toks)
    for p in sorted((GAME_DIR / 'map').glob('*/*.arg')):
        for _f, fn in SCRIPT_REF_RE.findall(read_cp932(p)):
            refs[fn] += 1
    memo = {}
    branch = collections.Counter()

    cols = ('game_id, fname, scene, row, eng_chr_name, eng_search_text, '
            'eng_html_text, jpn_chr_name, jpn_search_text, jpn_html_text, '
            'op_name, pc_icon_html, branch_key, eng_branch_text, jpn_branch_text')
    out = [f'delete from script where game_id = {GAME_ID};\n']
    total_rows, total_misses, no_en, no_jp = 0, 0, 0, 0
    per_file = {}
    for stem in stems:
        toks = tokens(read_cp932(script_dir / f'{stem}.scp'))
        tl = Translator(toks, read_pairs(script_dir / 'en' / f'{stem}.scp'), global_tl)
        row = 0
        rows = []            # [values, token index, menu or None]
        menus = {}           # token index of a menu -> BrMenu (None: not followed)
        shown = {}           # id(BrMenu) -> (its row, [(value, html)] shown per EN, JP)
        for (scene, jp_chr, en_chr, jp_lines, en_lines, choice,
             pos, answer_values) in parse_file(stem, toks, tl, ctx):
            if choice:
                jp_html, jp_search, en_html, en_search = render_choice(jp_lines, en_lines, choice)
            else:
                jp_html, jp_search, _voice = render(jp_lines, 'cp932')
                en_html, en_search, _ = render(en_lines, 'ascii')
            if not jp_search and not en_search:
                continue
            no_en += not en_search
            no_jp += not jp_search
            row += 1
            face = jp_faces.get(jp_chr) or en_faces.get(en_chr)
            icon = PORTRAIT_HTML.format(game=GAME_ID, name=face) if face else ''
            portraits += bool(face)
            vals = [GAME_ID, stem, max(scene, 0), row, en_chr, en_search, en_html,
                    jp_chr, jp_search, jp_html, '', icon, None, None, None]
            menu = None
            if choice:
                branch['menus'] += 1
                if None not in answer_values:
                    # What render_choice shows, per language.
                    pairs = [(render([j], 'cp932')[:2], render([e], 'ascii')[:2], v)
                             for j, e, v in zip(jp_lines, en_lines, answer_values)]
                    pairs = [p for p in pairs if p[0][1] or p[1][1]]
                    menu = menus[pos] = BrMenu(answer_values)
                    shown[id(menu)] = (row, [[(v, e[0]) for _j, e, v in pairs if e[1]],
                                             [(v, j[0]) for j, _e, v in pairs if j[1]]])
            rows.append((vals, pos, menu))
        try:
            funcs, roots, failed = ys8_branch_tree(stem, toks, menus, refs, index, memo)
            for f in failed:
                print(f'WARN {stem}: no choice branches in {f}', file=sys.stderr)
            branch['functions unread'] += len(failed)
            walker = BrWalk(funcs, lambda k: False)
            walker.run(roots)
        except (ValueError, IndexError, RecursionError) as e:
            print(f'WARN {stem}: no choice branches: {e}', file=sys.stderr)
            branch['files failed'] += 1
            walker = None
        tagged_menus = collections.defaultdict(set)
        for vals, pos, menu in rows:
            tag = br_tag(walker.rec.get(pos)) if walker and vals[4] != CHOICE_NAMES[0] else None
            if tag and id(tag[0]) in shown:
                choice_row, displayed = shown[id(tag[0])]
                got = br_columns(tag, choice_row, displayed)
                if got:
                    vals[12:15] = got
                    branch['rows'] += 1
                    tagged_menus[choice_row].update(got[0].split(':')[1].split(','))
                else:
                    branch['not shown alike'] += 1
            out.append(f'insert into script ({cols}) values\n'
                       f'({",".join(sql(v) for v in vals)});\n')
        branch['tagged menus'] += len(tagged_menus)
        branch['tagged answers'] += sum(len(v) for v in tagged_menus.values())
        if row:
            per_file[stem] = row
        total_rows += row
        total_misses += tl.misses

    Path('ys8.sql').write_text(''.join(out), encoding='utf-8')

    # Places: every distinct name mapname.csv gives a map.
    def mapnames(path):
        rows = {}
        for line in path.read_text(encoding='utf-8').splitlines():
            if not line.strip() or line.startswith('//'):
                continue
            f = line.split('\t')
            if len(f) > 1:
                rows[f[0]] = f[1]
        return rows
    jp_names = mapnames(GAME_DIR / 'text/ja/mapname.csv')
    en_names = mapnames(GAME_DIR / 'text/en/mapname.csv')
    by_map = collections.defaultdict(list)
    for key, jp in jp_names.items():
        m = re.search(r'_MP(\d{4}[A-Z0-9]*?)(?:_\d+)?$', key)
        if m and jp:
            pair = (en_names.get(key, ''), jp)
            if pair not in by_map[f'mp{m.group(1).lower()}']:
                by_map[f'mp{m.group(1).lower()}'].append(pair)
    places = [f'delete from file where game_id = {GAME_ID};\n']
    for stem in sorted(per_file):
        # Variants of a map (mp0011b, mp1201v1, mp6201m1) use the base map's
        # names when they have none of their own.
        m = re.match(r'mp\d{4}', stem)
        for pair in by_map.get(stem) or (by_map.get(m.group(0), []) if m else []):
            places.append('insert into file (game_id, fname, place_name_eng, place_name_jpn) values\n'
                          f'({sql(GAME_ID)},{sql(stem)},{sql(pair[0])},{sql(pair[1])});\n')
    Path('ys8-places.sql').write_text(''.join(places), encoding='utf-8')

    Path('ys8-game.sql').write_text(
        'insert into game (id, title_eng, title_jpn_roman, title_jpn) values\n'
        f'({sql(GAME_ID)},{",".join(sql(v) for v in GAME_ROW)})\n'
        'on conflict (id) do update set\n'
        '  title_eng = excluded.title_eng,\n'
        '  title_jpn_roman = excluded.title_jpn_roman,\n'
        '  title_jpn = excluded.title_jpn;\n', encoding='utf-8')

    err = sys.stderr
    print(f'{total_rows} rows in {len(per_file)} files; '
          f'{len(places) - 1} place rows', file=err)
    print(f'rows with no English: {no_en}; with no Japanese: {no_jp}; '
          f'strings with no translation: {total_misses}', file=err)
    print(f'rows with a portrait: {portraits}', file=err)
    print(f'choice branches: {branch["tagged menus"]} of {branch["menus"]} menus have tagged '
          f'rows, {branch["tagged answers"]} answers; {branch["rows"]} rows tagged; '
          f'{branch["not shown alike"]} rows left untagged (answers not a proper subset '
          f'shown alike in both languages); {branch["functions unread"]} functions and '
          f'{branch["files failed"]} files unread', file=err)
    print(f'speakers found from the voice clip: {ctx["by_voice"]}; '
          f'voice ids mapped to a character: {len(ctx["voice_chr"])}', file=err)
    for label, c in (('unknown speaker ids', ctx['unknown_ids']),
                     ('unresolved "this"', ctx['unresolved_this']),
                     ('names with no English', ctx['unnamed_en'])):
        print(f'{label}: {sum(c.values())} uses, {len(c)} distinct; top: '
              f'{c.most_common(12)}', file=err)


if __name__ == '__main__':
    sys.stdout.reconfigure(encoding='utf-8')
    sys.stderr.reconfigure(encoding='utf-8')
    main()
