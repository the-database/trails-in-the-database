"""Tag dialogue that follows one answer of a choice menu in Trails in the Sky
FC / SC / the 3rd (games 1-3): fills script.branch_key, eng_branch_text and
jpn_branch_text (see the trails-in-the-database-go migration
20261218_script_branches.sql for the meaning).

The Choice rows come from sky-evo-add-choices.py, which spliced them into the
live rows from the PS Vita Evolution scenario .bin files. This script needs the
same .bin files (Japanese and English-patched) to find which .bin menus made
each Choice row, plus the Japanese scenarios decompiled to Python for the
control flow. sky-evo-unpack.py makes all of these from the Vita dumps and
the English patch zips. By hand: copy the Japanese scenario .bin files into a
folder and run EDDecompiler (github.com/AGraber/EDDecompiler) on it with its
Decompiler/ folder and the PyLibs repo on PYTHONPATH:

  python Decompiler/ED6FCEvoScenarioScript.py --gp=GAME_DIR FOLDER
  (FC; ED6SCEvoScenarioScript.py for SC, ED63RDEvoScenarioScript.py for the 3rd)

where GAME_DIR holds the game's map.txt and chr/*_pt.txt, extracted from the
same Vita archives. It writes <name>.py next to each <name>.bin; that folder
is DECOMPILED_DIR. (It imports some packages it only needs for other tools,
such as aiohttp, rsa and xmltodict: install them or stub them out.) A few
scenarios don't decompile (FC t0031, t0032); their menus stay untagged.


  * Each Menu is followed once per answer, with the menu result known: a Jc
    (jump if the condition is false) or Switch on EXPR_GET_RESULT takes only
    the edge for that answer, RunExpression(0x0, ...) rewrites the result, and
    any op that isn't known to leave it alone makes it unknown (then both
    edges are taken). The walk stops at Return/ExitThread, at any Menu, at a
    jump back above the menu, and at the end of the function. A Call into a
    function with no other Call or Event in the game, and not named by the
    scenario tables (NPCs, triggers, entry points), is followed.
  * A talk op reached by some but not all of the answers is tagged with them,
    unless the menu's function also reaches it from its start without going
    through the menu. Menus with ◆/◇ (debug) answers are dropped (see
    is_debug_menu in sky-evo-add-choices.py).
    Talk ops are matched to rows by their Japanese text, in order (rows sorted
    by where their text sits in the .bin); a talk op tagged by two different
    menus, or whose text is shared with another line that gets a different
    tag, is left untagged.
  * Menus merged into one Choice row (the same menu shown in several
    branches) are followed together.

Input: the live rows for one game as `copy (select id, game_id, fname, scene,
row, eng_chr_name, eng_search_text, eng_html_text, jpn_chr_name,
jpn_search_text, jpn_html_text, op_name, pc_icon_html, evo_icon_html from
script where game_id = N order by fname, row) to stdout` output. Output: SQL
that replaces the game's rows, unchanged apart from the branch columns, the
English HTML cleanup of sky-evo-add-choices.py's strip_trailers() (which
needs the Vita msg/ folders, JP_MSG_DIR and EN_MSG_DIR), and without the Choice
rows of debug menus (and, in SC, the 30 never-shown 「◆セリフ無し。」
placeholder rows).

usage: sky-evo-add-branches.py GAME LIVE.tsv JP_SCENARIO_DIR EN_SCENARIO_DIR JP_MSG_DIR EN_MSG_DIR
       DECOMPILED_DIR OUT.sql
       [--exclude NAME ...]   (the same exclusions given to sky-evo-add-choices.py)
"""
import ast
import collections
import difflib
import importlib.util
import os
import re
import sys

_spec = importlib.util.spec_from_file_location(
    'sky_evo_add_choices', os.path.join(os.path.dirname(os.path.abspath(__file__)), 'sky-evo-add-choices.py'))
ch = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(ch)

OUT_COLS = ch.OUT_COLS + ['branch_key', 'eng_branch_text', 'jpn_branch_text']
TALK = ('ChrTalk', 'NpcTalk', 'AnonymousTalk')
STOP = ('Return', 'ExitThread', 'ExitScene')
# Ops seen between menus and the tests of their result that don't touch it.
KEEPS_RESULT = {'MenuEnd', 'OP_5F', 'OP_4F', 'FadeToBright', 'FadeToDark', 'Sleep', 'CloseMessageWindow',
                'SetMessageWindowPos', 'OP_56', 'OP_A2', 'OP_A3', 'label', 'Jump', 'OP_28', 'OP_E5',
                'OP_0D', 'Fade', 'WaitChrThread', 'AddParty', 'ClearParty', 'TurnDirection',
                'SetChrChipByIndex', 'SetMapFlags'}


# ---------------------------------------------------------------- decompile

def name_of(call):
    f = call.func
    return f.id if isinstance(f, ast.Name) else getattr(f, 'attr', None)


def strings(node):
    return [n.value for n in ast.walk(node) if isinstance(n, ast.Constant) and isinstance(n.value, str)]


def talk_text(call):
    args = call.args[2:] if name_of(call) == 'NpcTalk' else call.args  # NpcTalk(chr, name, text...)
    return ''.join(s for a in args for s in strings(a))


def expr_terms(node):
    """(scpexpr(...), ...) -> [(op, args...)]"""
    out = []
    for e in (node.elts if isinstance(node, ast.Tuple) else [node]):
        if isinstance(e, ast.Call) and name_of(e) == 'scpexpr':
            args = []
            for a in e.args:
                if isinstance(a, ast.Name):
                    args.append(a.id)
                elif isinstance(a, ast.Constant):
                    args.append(a.value)
                else:
                    args.append(ast.unparse(a))
            out.append(tuple(args))
    return out


def reads_result(terms):
    return any(t and t[0] == 'EXPR_GET_RESULT' for t in terms)


BIN = {'EXPR_EQU': lambda a, b: int(a == b), 'EXPR_NEQ': lambda a, b: int(a != b),
       'EXPR_LSS': lambda a, b: int(a < b), 'EXPR_GTR': lambda a, b: int(a > b),
       'EXPR_LEQ': lambda a, b: int(a <= b), 'EXPR_GE': lambda a, b: int(a >= b),
       'EXPR_GEQ': lambda a, b: int(a >= b)}


def evaluate(terms, result):
    """Value of an expression with GET_RESULT = result; None if unknown."""
    st = []
    for t in terms:
        op = t[0]
        if op == 'EXPR_END':
            break
        if op == 'EXPR_STUB':
            continue
        if op == 'EXPR_PUSH_LONG':
            st.append(t[1])
        elif op == 'EXPR_GET_RESULT':
            st.append(result)
        elif op in BIN:
            if len(st) < 2:
                return None
            b, a = st.pop(), st.pop()
            st.append(None if a is None or b is None else BIN[op](a, b))
        elif op == 'EXPR_EQUZ':
            if not st:
                return None
            a = st.pop()
            st.append(None if a is None else int(a == 0))
        elif op in ('EXPR_NAND', 'EXPR_AND', 'EXPR_OR', 'EXPR_NOT'):
            return None
        else:
            st.append(None)  # flags, variables, character state: unknown
    return st[-1] if len(st) == 1 else None


class Script:
    def __init__(self, path):
        raw = open(path, 'rb').read()
        try:
            src = raw.decode('utf-8-sig')
        except UnicodeDecodeError:
            src = raw.decode('cp932')
        main = next(n for n in ast.parse(src).body if isinstance(n, ast.FunctionDef) and n.name == 'main')
        self.stmts = []
        for n in main.body:
            if isinstance(n, ast.Expr) and isinstance(n.value, ast.Call):
                self.stmts.append((name_of(n.value), n.value))
            elif isinstance(n, ast.FunctionDef):
                self.stmts.append(('def', n))  # label marker or an inline thread body
        self.labels = {}
        self.func_off = []  # byte offset of each statement's function
        off = -1
        for i, (op, c) in enumerate(self.stmts):
            if op == 'label':
                lab = c.args[0].value
                self.labels[lab] = i
                m = re.match(r'Function_\d+_([0-9A-Fa-f]+)$', lab)
                if m:
                    off = int(m.group(1), 16)
            self.func_off.append(off)
        # talk ops, including those inside inline thread bodies, with the
        # statement they belong to
        self.talks = []
        self.talk_index = {}
        for i, (op, c) in enumerate(self.stmts):
            calls = [c] if op in TALK else (
                [n for n in ast.walk(c) if isinstance(n, ast.Call) and name_of(n) in TALK] if op == 'def' else [])
            for t in calls:
                self.talk_index[id(t)] = len(self.talks)
                self.talks.append((i, t))
        # byte order: functions by offset, statements in order within one
        self.talk_order = sorted(range(len(self.talks)),
                                 key=lambda k: (self.func_off[self.talks[k][0]], self.talks[k][0]))
        self.menus = [(i, [s.rstrip('\x01') for s in strings(c) if s.strip('\x01')])
                      for i, (op, c) in enumerate(self.stmts) if op == 'Menu']
        self.menu_order = sorted(range(len(self.menus)),
                                 key=lambda k: (self.func_off[self.menus[k][0]], self.menus[k][0]))

    def succ(self, i, result=None):
        op, c = self.stmts[i]
        nxt = [i + 1] if i + 1 < len(self.stmts) else []
        if op in STOP:
            return []
        if op == 'Jump':
            return [self.labels[c.args[0].value]]
        if op == 'Jc':
            terms = expr_terms(c.args[0])
            tgt = self.labels[c.args[1].value]
            if result is not None and reads_result(terms):
                v = evaluate(terms, result)
                if v is not None:
                    return nxt if v else [tgt]
            return nxt + [tgt]
        if op == 'Switch':
            terms = expr_terms(c.args[0])
            cases, default = [], None
            for a in c.args[1:]:
                k, lab = a.elts[0], self.labels[a.elts[1].value]
                if isinstance(k, ast.Name) and k.id == 'SWITCH_DEFAULT':
                    default = lab
                else:
                    cases.append((ast.literal_eval(k), lab))
            if result is not None and reads_result(terms) and len(terms) == 2:
                for k, lab in cases:
                    if k == result:
                        return [lab]
                return [default] if default is not None else nxt
            return [lab for _, lab in cases] + ([default] if default is not None else nxt)
        return nxt


def base_of(name):
    return re.match(r'(.*?)(_\d+)?$', name).group(1)


def slot_file(caller, slot):
    b = base_of(caller)
    return b if slot == 0 else '%s_%d' % (b, slot)


class Game:
    def __init__(self, decomp_dir):
        self.scripts = {f[:-3]: Script(os.path.join(decomp_dir, f))
                        for f in sorted(os.listdir(decomp_dir)) if f.endswith('.py')}
        self.entry = {}
        for n, s in self.scripts.items():
            for lab, i in s.labels.items():
                m = re.match(r'Function_(\d+)_', lab)
                if m:
                    self.entry[(n, int(m.group(1)))] = i
        # Scenario slots: CreateScenaFile's IncludedScenario names them; an
        # empty slot k means <base>_k (slot 0: <base>).
        self.included = {}
        for n, s in self.scripts.items():
            inc = next((kw.value for op, c in s.stmts if op == 'CreateScenaFile'
                        for kw in c.keywords if kw.arg == 'IncludedScenario'), None)
            self.included[n] = [e.value.rsplit('/', 1)[-1] for e in inc.elts] if inc is not None else []
        # A Call is followed only into a function with that one reference:
        # count every Call and Event (including those inside thread bodies),
        # and treat functions the scenario tables name (NPC, monster, actor
        # and event triggers, entry points) as entered from elsewhere.
        self.calls = collections.Counter()
        self.entered = set()
        for n, s in self.scripts.items():
            for op, c in s.stmts:
                nodes = [c] if op != 'def' else [x for x in ast.walk(c) if isinstance(x, ast.Call)]
                for x in nodes:
                    op2 = name_of(x)
                    t = self.target(n, x)
                    if op2 in ('Call', 'Event') and t:
                        self.calls[t] += 1
                    elif op2 and op2.startswith('Decl'):
                        kw = {k.arg: k.value.value for k in x.keywords
                              if isinstance(k.value, ast.Constant) and isinstance(k.value.value, int)}
                        for k, fn in kw.items():
                            if k.endswith('FunctionIndex') and fn >= 0:
                                slot = kw.get(k[:-len('FunctionIndex')] + 'ScenaIndex', 0)
                                self.entered.add((self.slot_file(n, max(slot, 0)), fn))
                                self.entered.add((n, fn))
                        if op2 == 'DeclEvent' and 'Unknown_1C' in kw:
                            self.entered.add((n, kw['Unknown_1C'] & 0xFFFF))

    def slot_file(self, name, slot):
        inc = self.included.get(name, [])
        if slot < len(inc) and inc[slot]:
            return inc[slot]
        return slot_file(name, slot)

    def target(self, name, c):
        if len(c.args) < 2:
            return None
        slot, fn = c.args[0], c.args[1]
        if not (isinstance(slot, ast.Constant) and isinstance(fn, ast.Constant)
                and isinstance(slot.value, int) and isinstance(fn.value, int)):
            return None
        t = (self.slot_file(name, slot.value), fn.value)
        return t if t in self.entry else None

    def call_target(self, name, op, c):
        """The function a Call statement enters, if it may be followed."""
        if op != 'Call':
            return None
        t = self.target(name, c)
        return t if t and self.calls[t] == 1 and t not in self.entered else None

    def walk(self, name, start, result, bypass=None):
        """Talk op indexes in file `name` reached after menu statement `start`
        when the player picks `result`. With bypass (a set of menu
        statements), the talk ops reached from statement `start` (a
        function's entry) without passing those menus instead."""
        talks, seen = set(), set()
        stack = [(name, start + 1, result, False)]
        while stack:
            f, i, val, callee = stack.pop()
            s = self.scripts[f]
            if i >= len(s.stmts) or (f, i, val, callee) in seen:
                continue
            seen.add((f, i, val, callee))
            op, c = s.stmts[i]
            if op == 'Menu' and (bypass is None or (f == name and i in bypass)):
                continue
            if f == name:
                if op in TALK:
                    talks.add(s.talk_index[id(c)])
                elif op == 'def':
                    for n2 in ast.walk(c):
                        if isinstance(n2, ast.Call) and name_of(n2) in TALK:
                            talks.add(s.talk_index[id(n2)])
            t = self.call_target(f, op, c)
            if t:
                stack.append((t[0], self.entry[t] + 1, None, True))
            v2 = val
            if op == 'RunExpression' and len(c.args) >= 2 and getattr(c.args[0], 'value', None) == 0:
                v2 = evaluate(expr_terms(c.args[1]), val) if not callee else None
            elif op not in ('Jc', 'Switch', 'def') and op not in KEEPS_RESULT:
                v2 = None
            for j in s.succ(i, val if not callee else None):
                if bypass is None and f == name and not callee and j <= start:
                    continue  # back above the menu: its question, or the menu again
                if j < len(s.stmts):
                    op2, c2 = s.stmts[j]
                    if op2 == 'label' and c2.args[0].value.startswith('Function_'):
                        continue  # never fall into the next function
                stack.append((f, j, v2, callee))
        return talks


# ---------------------------------------------------------------- matching

def norm(s):
    s = re.sub(r'#\d+[A-Za-z]', '', s)
    s = re.sub(r'[\u30a1-\u30fa\u30fc\u3041-\u3096]+#', '', s)  # furigana: reading + '#'
    s = re.sub(r'[\x00-\x1f]', '', s)
    return re.sub(r'[\s\u3000]', '', s)


def row_norm(t):
    t = re.sub(r'<rt>.*?</rt>', '', t or '')
    t = re.sub(r'<[^>]+>', '', t)
    return norm(ch.html.unescape(t))


def align(talk_texts, row_texts):
    """Order-preserving one-to-one matching of talk ops to rows: exact text
    first, then (inside the gaps between exact matches, in order) a shared
    8-character prefix or suffix. Returns {talk position: row position}."""
    sm = difflib.SequenceMatcher(None, talk_texts, row_texts, autojunk=False)
    pairs = {}
    for a, b, n in sm.get_matching_blocks():
        for k in range(n):
            if talk_texts[a + k]:
                pairs[a + k] = b + k
    # fill gaps
    anchors = sorted(pairs.items())
    bounds = [(-1, -1)] + anchors + [(len(talk_texts), len(row_texts))]
    for (a0, b0), (a1, b1) in zip(bounds, bounds[1:]):
        j = b0 + 1
        for a in range(a0 + 1, a1):
            t = talk_texts[a]
            if len(t) < 8:
                continue
            for jj in range(j, b1):
                r = row_texts[jj]
                if len(r) >= 8 and (t[:8] == r[:8] or t[-8:] == r[-8:]):
                    pairs[a] = jj
                    j = jj + 1
                    break
    return pairs


def answers_of(choice_html):
    h = re.sub(r'<div class="choices-title">.*?</div>', '', choice_html or '')
    return re.findall(r'<div>(.*?)</div>', h, re.S)


def is_choice(r):
    return r['jpn_chr_name'] == ch.CHOICE_NAMES[1] and (r['jpn_html_text'] or '').startswith('<div class="choices">')


def rebuild_groups(fname, rows, jb, eb, exclude, has_scenes):
    """Re-run sky-evo-add-choices.py's grouping and placement for one file on
    its non-Choice rows. Returns (sequence, groups): sequence lists ('row', i)
    and ('choice', g) in output order; each group lists the .bin menu offsets
    it merged. None if the file had no menus there."""
    jm, em = ch.menus(jb), ch.menus(eb)
    if not jm or any(fname.startswith(x) for x in exclude):
        return None
    dev = [k for k, (_, a) in enumerate(em) if any(ch.JAPANESE_RE.search(x) for x in a)
           and not set(ch.norm(a)) <= ch.YES_NO]
    for k, (p, a) in enumerate(em):
        if k not in dev and any(ch.JAPANESE_RE.search(x) for x in a):
            em[k] = (p, None)
    dev += [k for k, (_, a) in enumerate(jm) if k not in dev and ch.is_debug_menu(a)]
    if dev and len(jm) == len(em):
        jm = [m for k, m in enumerate(jm) if k not in dev]
        em = [m for k, m in enumerate(em) if k not in dev]
    if not jm or len(jm) != len(em) or any(c[1] is not None and len(a[1]) != len(c[1]) for a, c in zip(jm, em)):
        return None
    pos = ch.locate(rows, jb)
    funcs = ch.functions(jb)
    located = sorted((p, i) for i, p in enumerate(pos) if p is not None)
    groups = []
    for (mp, ja), (_, ea) in zip(jm, em):
        fn = ch.func_of(funcs, mp)
        before = [(p, i) for p, i in located if p < mp]
        after = [(p, i) for p, i in located if p > mp]
        if before and ch.func_of(funcs, before[-1][0]) == fn:
            key, scene = before[-1][1] + 0.5, rows[before[-1][1]]['scene']
        elif after and ch.func_of(funcs, after[0][0]) == fn:
            key, scene = after[0][1] - 0.5, rows[after[0][1]]['scene']
        elif before:
            key, scene = before[-1][1] + 0.5, rows[before[-1][1]]['scene']
        else:
            key, scene = -0.5, rows[0]['scene'] if rows else ('1' if has_scenes else None)
        if groups and groups[-1]['key'] == key and ch.norm(groups[-1]['jp']) == ch.norm(ja) \
                and groups[-1]['en'] is not None and ea is not None and ch.norm(groups[-1]['en']) == ch.norm(ea):
            groups[-1]['menus'].append(mp)
            continue
        groups.append({'key': key, 'scene': scene, 'jp': ja, 'en': ea, 'menus': [mp], 'fname': fname})
    keyed = [(i, 0, ('row', i)) for i in range(len(rows))] + [(g['key'], 1, ('choice', g)) for g in groups]
    keyed.sort(key=lambda t: (t[0], t[1]))
    return [k[2] for k in keyed], groups, pos


PLACEHOLDER_RE = re.compile(r'^◆セリフ無し。?$')


def drop_placeholders(out_rows, stats, report):
    """Drop the developer placeholder lines (「◆セリフ無し。」, "no line") the
    old SC extractor kept. In the scenarios each one sits behind a Jump that
    skips it, so the game never shows it (and EDDecompiler, which follows
    the code, never outputs one). The file's later rows move up."""
    out, by_file = [], collections.defaultdict(list)
    for r in out_rows:
        by_file[r['fname']].append(r)
    for fname, rows in by_file.items():
        drop = [r for r in rows if PLACEHOLDER_RE.match(r['jpn_search_text'] or '')
                and PLACEHOLDER_RE.match(r['eng_search_text'] or '')]
        if drop:
            report.append('%s: dropped placeholder rows %s' % (fname, ', '.join(r['row'] for r in drop)))
            stats['placeholder rows dropped'] += len(drop)
            stats['rows tagged'] -= sum(1 for r in drop if r['branch_key'])
            ids = {id(r) for r in drop}
            rows = [r for r in rows if id(r) not in ids]
            new_no = {r['row']: str(k + 1) for k, r in enumerate(rows)}
            for r in rows:
                r['row'] = new_no[r['row']]
                if r['branch_key']:
                    c, a = r['branch_key'].split(':')
                    r['branch_key'] = '%s:%s' % (new_no[c], a)
        out += rows
    return out


# ---------------------------------------------------------------- main

def main(argv):
    exclude = []
    if '--exclude' in argv:
        i = argv.index('--exclude')
        exclude, argv = argv[i + 1:], argv[:i]
    game, live_path, jp_dir, en_dir, jp_msg_dir, en_msg_dir, decomp_dir, out_path = argv
    live = ch.read_live(live_path)
    has_scenes = any(r['scene'] is not None for rows in live.values() for r in rows)
    g = Game(decomp_dir)
    stats = collections.Counter()
    for fname, rows in live.items():
        ch.strip_trailers(fname, rows, jp_msg_dir, en_msg_dir, stats)
    report = []
    out_rows = []
    for fname in sorted(live):
        rows = [dict(r) for r in live[fname]]
        # Choice rows of developer menus, which sky-evo-add-choices.py leaves
        # out since it also drops ◆ menus. The file's later rows move up.
        debug = [r for r in rows if is_choice(r) and
                 ch.is_debug_menu([ch.html.unescape(a) for a in answers_of(r['jpn_html_text'])])]
        if debug:
            report.append('%s: dropped debug menu rows %s' % (fname, ', '.join(r['row'] for r in debug)))
            stats['debug menu rows dropped'] += len(debug)
            rows = [r for r in rows if all(r is not d for d in debug)]
            for k, r in enumerate(rows):
                r['row'] = str(k + 1)
        for r in rows:
            r['branch_key'] = r['eng_branch_text'] = r['jpn_branch_text'] = None
        out_rows += rows
        choice_rows = [r for r in rows if is_choice(r)]
        if not choice_rows:
            continue
        stats['files with menus'] += 1
        stats['menus'] += len(choice_rows)
        jp_path = os.path.join(jp_dir, fname + '.bin')
        if fname not in g.scripts or not os.path.exists(jp_path):
            report.append('%s: no decompiled script, %d menus untagged' % (fname, len(choice_rows)))
            stats['menus in files without a decompile'] += len(choice_rows)
            continue
        s = g.scripts[fname]
        jb = open(jp_path, 'rb').read()
        eb = open(os.path.join(en_dir, fname + '.bin'), 'rb').read()
        plain = [r for r in rows if not is_choice(r)]
        rebuilt = rebuild_groups(fname, plain, jb, eb, exclude, has_scenes)
        # the rebuilt order must be the live order
        ok = rebuilt is not None
        if ok:
            seq, groups, pos = rebuilt
            ok = len(seq) == len(rows)
            if ok:
                for (kind, x), r in zip(seq, rows):
                    if (kind == 'choice') != is_choice(r):
                        ok = False
                        break
                    if kind == 'choice':
                        if ch.norm(x['jp']) != [ch.html.unescape(a) for a in answers_of(r['jpn_html_text'])]:
                            ok = False
                            break
                        x['row'] = r
                    else:
                        if plain[x] is not r:
                            ok = False
                            break
        if not ok:
            report.append('%s: rebuilt menu placement differs from live, %d menus untagged' % (fname, len(choice_rows)))
            stats['menus in files whose placement could not be rebuilt'] += len(choice_rows)
            continue
        # .bin menu offset -> decompiled Menu statement (same answers, in order)
        bin_menus = ch.menus(jb)
        dmenus = [s.menus[k] for k in s.menu_order]
        sm = difflib.SequenceMatcher(None, [tuple(a) for _, a in bin_menus], [tuple(a) for _, a in dmenus],
                                     autojunk=False)
        stmt_of = {}
        for a, b, n in sm.get_matching_blocks():
            for k in range(n):
                stmt_of[bin_menus[a + k][0]] = dmenus[b + k][0]
        # talk op -> row (non-Choice rows ordered by their place in the .bin)
        order = sorted((p, i) for i, p in enumerate(pos) if p is not None)
        row_seq = [i for _, i in order]
        talk_seq = s.talk_order
        tpairs = align([norm(talk_text(s.talks[k][1])) for k in talk_seq],
                       [row_norm(plain[i]['jpn_html_text']) for i in row_seq])
        row_of_talk = {talk_seq[a]: row_seq[b] for a, b in tpairs.items()}
        stats['talk ops'] += len(s.talks)
        stats['talk ops matched to rows'] += len(row_of_talk)
        # walk each menu
        tags = collections.defaultdict(set)  # talk op -> {(choice row, answers)}
        for grp in groups:
            crow = grp['row']
            n = len(answers_of(crow['jpn_html_text']))
            stmts = [stmt_of.get(mp) for mp in grp['menus']]
            if None in stmts:
                report.append('%s row %s: menu not found in the decompile' % (fname, crow['row']))
                stats['menus not found in the decompile'] += 1
                continue
            # talk ops the menu's function reaches without the menu
            entries = set()
            for st in stmts:
                k = st
                while k > 0 and not (s.stmts[k][0] == 'label' and s.stmts[k][1].args[0].value.startswith('Function_')):
                    k -= 1
                entries.add(k)
            bypassed = set()
            for k in entries:
                bypassed |= g.walk(fname, k, None, bypass=set(stmts))
            reach = collections.defaultdict(set)  # talk op -> answers
            for st in stmts:
                if len(s.menus[[m[0] for m in s.menus].index(st)][1]) != n:
                    reach = None
                    break
                for a in range(n):
                    for t in g.walk(fname, st, a):
                        reach[t].add(a)
            if reach is None:
                stats['menus with a different answer count in the decompile'] += 1
                continue
            tagged = 0
            for t, ans in reach.items():
                if t in bypassed:
                    stats['talk ops also reached without the menu (untagged)'] += 1
                    continue
                if 0 < len(ans) < n:
                    tags[t].add((crow['row'], tuple(sorted(ans))))
                    tagged += 1
            grp['tagged'] = tagged
        # talk ops -> rows; drop talk ops tagged by two menus
        row_tag = {}
        for t, ts in tags.items():
            if len({c for c, _ in ts}) > 1:
                stats['talk ops reached from two menus (untagged)'] += 1
                continue
            crow_no, ans = sorted(ts)[0] if len(ts) == 1 else (None, None)
            if crow_no is None:  # one menu, several answer sets: union
                crow_no = next(iter(ts))[0]
                ans = tuple(sorted(set(a for _, aa in ts for a in aa)))
            if t not in row_of_talk:
                stats['tagged talk ops without a row'] += 1
                continue
            row_tag[row_of_talk[t]] = (crow_no, ans)
        # Lines whose Japanese text occurs more than once with different tags:
        # which copy in the .bin a row is depends on where its neighbours
        # are, so keep its tag only if its place lies between theirs.
        by_text = collections.defaultdict(list)
        for i, r in enumerate(plain):
            by_text[row_norm(r['jpn_html_text'])].append(i)
        for txt, idxs in by_text.items():
            if len(idxs) < 2 or len({row_tag.get(i) for i in idxs}) < 2:
                continue
            same = set(idxs)
            for i in idxs:
                if i not in row_tag:
                    continue
                prev = next((pos[j] for j in range(i - 1, -1, -1) if j not in same and pos[j] is not None), None)
                nxt = next((pos[j] for j in range(i + 1, len(plain)) if j not in same and pos[j] is not None), None)
                p = pos[i]
                if p is None or (prev is not None and not prev < p) or (nxt is not None and not p < nxt):
                    del row_tag[i]
                    stats['rows untagged: repeated line placed out of order'] += 1
        choice_by_row = {r['row']: r for r in choice_rows}
        for i, (crow_no, ans) in row_tag.items():
            r = plain[i]
            crow = choice_by_row[crow_no]
            ja, ea = answers_of(crow['jpn_html_text']), answers_of(crow['eng_html_text'])
            r['branch_key'] = '%s:%s' % (crow_no, ','.join(map(str, ans)))
            r['jpn_branch_text'] = ' / '.join(ja[a] for a in ans)
            r['eng_branch_text'] = ' / '.join(ea[a] for a in ans) if ea else None
        stats['rows tagged'] += len(row_tag)
        tagged_menus = {crow_no for crow_no, _ in row_tag.values()}
        stats['menus with tagged rows'] += len(tagged_menus)
        stats['answers with tagged rows'] += len({(c, a) for c, ans in row_tag.values() for a in ans})
    out_rows = drop_placeholders(out_rows, stats, report)
    with open(out_path, 'w', encoding='utf-8', newline='\n') as f:
        f.write('delete from script where game_id = %s;\n' % game)
        f.write('insert into script (%s) values\n' % ', '.join(OUT_COLS))
        f.write(',\n'.join('(' + ','.join(ch.sql_val(r[c]) for c in OUT_COLS) + ')' for r in out_rows))
        f.write(';\n')
    for line in report:
        print(line)
    for k, v in sorted(stats.items()):
        print('%s: %d' % (k, v))


if __name__ == '__main__':
    main(sys.argv[1:])
