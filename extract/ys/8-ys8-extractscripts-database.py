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
    """Yield (scene, jpn_chr, eng_chr, jp_lines, en_lines, is a choice) per
    speech or choice."""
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
    while i < n:
        t = toks[i]
        if t == 'function' and i + 1 < n and toks[i + 1].startswith('"'):
            scene += 1
            func = unquote(toks[i + 1])
            set_name = None
            chr_override = {}
            menu = []
            i += 2
            continue
        if i + 1 < n and toks[i + 1] == '(' and t in ('MenuReset', 'MenuAdd', 'MenuOpen', 'YesNoMenu'):
            args, j = split_args(toks, i + 1)
            if t == 'YesNoMenu':
                s = string_args(args)
                if s:
                    jp = unquote(toks[s[0]])
                    yield (scene, CHOICE_NAMES[1], CHOICE_NAMES[0], list(YES_NO['ja']),
                           list(YES_NO['en']), (jp, tl.en(s[0], jp)))
            elif t == 'MenuReset':
                menu = []
            elif t == 'MenuAdd':
                menu += string_args(args)
            elif menu:
                yield (scene, CHOICE_NAMES[1], CHOICE_NAMES[0],
                       [unquote(toks[k]) for k in menu],
                       [tl.en(k, unquote(toks[k])) for k in menu], ('', ''))
                menu = []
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
                yield scene, jp_chr, en_chr, jp_lines, en_lines, False
            i = j
            continue
        i += 1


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

    cols = ('game_id, fname, scene, row, eng_chr_name, eng_search_text, '
            'eng_html_text, jpn_chr_name, jpn_search_text, jpn_html_text, '
            'op_name, pc_icon_html')
    out = [f'delete from script where game_id = {GAME_ID};\n']
    total_rows, total_misses, no_en, no_jp = 0, 0, 0, 0
    per_file = {}
    for stem in stems:
        toks = tokens(read_cp932(script_dir / f'{stem}.scp'))
        tl = Translator(toks, read_pairs(script_dir / 'en' / f'{stem}.scp'), global_tl)
        row = 0
        for scene, jp_chr, en_chr, jp_lines, en_lines, choice in parse_file(stem, toks, tl, ctx):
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
            vals = (GAME_ID, stem, max(scene, 0), row, en_chr, en_search, en_html,
                    jp_chr, jp_search, jp_html, '', icon)
            out.append(f'insert into script ({cols}) values\n'
                       f'({",".join(sql(v) for v in vals)});\n')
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
