"""Extract Trails beyond the Horizon (game 13) dialogue into horizon.sql.

Parses .ing files decompiled by Ingert. Dialogue is expressed as
`system[5,6](chrId, ..., text, ...)` calls with text lines inline;
speaker-name overrides use `chr_set_display_name(chrId, "name")`. Each
top-level `fn name()` is a scene. Line-number labels (`NNN@`) are stripped
before parsing. Each interesting call is extracted with balanced-paren
scanning and parsed via `ast.parse` (the calls themselves are valid
Python once labels are stripped).

Format is identical to game 12 (db2) — differences from db2:
  - EN/JP script roots: `horizon.ing/script_eng`, `horizon.ing/script`
  - Portrait inventory: no noteface tier (0 files in horizon itp)
  - Portrait variant priority: _c15 > _c10 > bare > other

Active voice (the party banter that plays on the field) comes from
t_active_voice.tbl and goes in as one more file, `active_voice`; see
active_voice_exchanges.

Dialogue choices: menu_create(id, ...) starts a menu, menu_additem(id,
"answer", value) adds an answer (often in if/else branches, so the answers
of every branch are listed, repeats merged) and menu_open(id, ...) shows
it. Each shown menu is one row where it is shown, speaker Choice / 選択肢
(CHOICE_NAMES), the answers listed in <div class="choices">. Menus in the
developers' maps (a0000-a4xxx, debug, personaltemplate) and test functions
(DEBUG_MENU_FN_RE) are left out.
"""

import ast
import bisect
import json
import os
import re
import sys

HORIZON_SCRIPT_ROOT = os.path.join(os.path.expanduser('~'), 'Documents', 'programming', 'Ingert', 'data', 'horizon.ing')
HORIZON_TBL_ROOT = os.path.join(os.path.expanduser('~'), 'Documents', 'programming', 'KuroTools', 'horizon_extract')
EN_ROOT = os.path.join(HORIZON_SCRIPT_ROOT, 'script_eng')
JP_ROOT = os.path.join(HORIZON_SCRIPT_ROOT, 'script')
EN_TNAME = os.path.join(HORIZON_TBL_ROOT, 'en_json', 't_name.json')
JP_TNAME = os.path.join(HORIZON_TBL_ROOT, 'jp_json', 't_name.json')
JP_TVOICE = os.path.join(HORIZON_TBL_ROOT, 'jp_json', 't_voice.json')
GAME_ID = 13
OUTPUT = 'horizon.sql'

# t_active_voice.tbl from the Steam release, staged with the books under
# KuroTools/books_20261017 (see kuro-extractbooks-database.py) and converted
# with `python tbl2json.py t_active_voice.tbl`.
ACTIVE_VOICE_ROOT = os.path.join(os.path.expanduser('~'), 'Documents', 'programming', 'KuroTools', 'books_20261017', 'horizon')
EN_ACTIVE = os.path.join(ACTIVE_VOICE_ROOT, 'en', 't_active_voice.json')
JP_ACTIVE = os.path.join(ACTIVE_VOICE_ROOT, 'jp', 't_active_voice.json')
ACTIVE_VOICE_FNAME = 'active_voice'
# Groups from here up are test entries after the game's own, never played:
# 'Test 1' / 'Test 2' and a few sample exchanges.
ACTIVE_VOICE_TEST_GROUPS = 99990

# 0xFFFE / 0xFFFF are engine sentinels for anonymous narration. horizon's
# t_name has a stray entry mapping 65535 to "Overlord Auguste"/chr0298.
# Skip the name and portrait lookup for these; latched overrides still apply.
ANONYMOUS_CHR_IDS = frozenset({0xFFFE, 0xFFFF})

# Subdirs under each script root that contain real dialogue. `battle`,
# `obj`, `ai`, `demo` have zero `system[5,6]` calls and are skipped.
DIALOGUE_SUBDIRS = ('scena', 'cutscene', 'minigame', 'ani')

# Full face portraits (55 files in itp/*.dds — converted to webp).
AVAILABLE_PORTRAITS = {
    'avfc0000.webp', 'avfc0000_c15.webp',
    'avfc0002.webp', 'avfc0002_c15.webp',
    'avfc0004.webp', 'avfc0004_c15.webp',
    'avfc0006.webp', 'avfc0009.webp',
    'avfc0111.webp', 'avfc0112.webp', 'avfc0113.webp',
    'avfc0118.webp', 'avfc0120.webp', 'avfc0120_c03.webp',
    'avfc0123.webp', 'avfc0124.webp', 'avfc0125.webp', 'avfc0126.webp',
    'avfc0301.webp', 'avfc0303.webp', 'avfc0304.webp', 'avfc0306.webp',
    'avfc5001.webp', 'avfc5001_c03.webp', 'avfc5001_c10.webp', 'avfc5001_c15.webp',
    'avfc5003.webp', 'avfc5003_c15.webp',
    'avfc5005.webp', 'avfc5005_c15.webp',
    'avfc5007.webp', 'avfc5007_c03.webp', 'avfc5007_c15.webp',
    'avfc5008.webp', 'avfc5009.webp', 'avfc5009_00.webp',
    'avfc5110.webp', 'avfc5110_c10.webp', 'avfc5110_c15.webp',
    'avfc5112.webp', 'avfc5112_c00.webp',
    'avfc5113.webp', 'avfc5113_c00.webp',
    'avfc5114.webp', 'avfc5114_c10.webp',
    'avfc5117.webp', 'avfc5117_c10.webp',
    'avfc5118.webp', 'avfc5119.webp', 'avfc5119_c03.webp',
    'avfc5120.webp', 'avfc5121.webp', 'avfc5122.webp',
    'avfc5302.webp', 'avfc5327.webp',
}

# Battle faces (243 files) — fallback when no avfc matches.
AVAILABLE_BTLFACE = {
    'btlface0_c0000.webp', 'btlface0_c0000_c15.webp',
    'btlface0_c0002.webp', 'btlface0_c0002_1.webp', 'btlface0_c0002_c15.webp',
    'btlface0_c0004.webp', 'btlface0_c0004_c15.webp', 'btlface0_c0004_c49.webp',
    'btlface0_c0006.webp', 'btlface0_c0009.webp', 'btlface0_c0009_c00.webp',
    'btlface0_c0010.webp', 'btlface0_c0010_c00.webp', 'btlface0_c0011.webp',
    'btlface0_c0111.webp', 'btlface0_c0112.webp', 'btlface0_c0113.webp',
    'btlface0_c0114.webp', 'btlface0_c0114_c10.webp',
    'btlface0_c0115.webp', 'btlface0_c0115_c00.webp', 'btlface0_c0115_c02.webp',
    'btlface0_c0115_c10.webp', 'btlface0_c0115_c10b.webp',
    'btlface0_c0116.webp', 'btlface0_c0116_c02.webp',
    'btlface0_c0117.webp', 'btlface0_c0117_c00.webp',
    'btlface0_c0118.webp',
    'btlface0_c0120.webp', 'btlface0_c0120_c03.webp',
    'btlface0_c0121.webp', 'btlface0_c0121_c00.webp',
    'btlface0_c0122.webp', 'btlface0_c0122_c00.webp',
    'btlface0_c0122_c10.webp', 'btlface0_c0122_c11.webp',
    'btlface0_c0123.webp', 'btlface0_c0124.webp', 'btlface0_c0125.webp',
    'btlface0_c0126.webp', 'btlface0_c0127.webp', 'btlface0_c0127_1.webp',
    'btlface0_c0127_2.webp', 'btlface0_c0129.webp',
    'btlface0_c0130.webp', 'btlface0_c0130_c10.webp',
    'btlface0_c0298.webp', 'btlface0_c0299.webp',
    'btlface0_c0300.webp', 'btlface0_c0301.webp',
    'btlface0_c0302.webp', 'btlface0_c0302_1.webp',
    'btlface0_c0303.webp', 'btlface0_c0304.webp', 'btlface0_c0304_c00.webp',
    'btlface0_c0305_c00.webp', 'btlface0_c0305_c01.webp',
    'btlface0_c0306.webp',
    'btlface0_c0307.webp', 'btlface0_c0307_c99.webp',
    'btlface0_c0311_c10.webp', 'btlface0_c0314.webp',
    'btlface0_c0316.webp', 'btlface0_c0317.webp', 'btlface0_c0318.webp',
    'btlface0_c0328.webp', 'btlface0_c0329.webp',
    'btlface0_c0330_c00.webp', 'btlface0_c0334.webp', 'btlface0_c0336.webp',
    'btlface0_c0409.webp', 'btlface0_c0426.webp',
    'btlface0_c0443.webp', 'btlface0_c0446.webp', 'btlface0_c0490.webp',
    'btlface0_c0500.webp', 'btlface0_c0501.webp', 'btlface0_c0503.webp',
    'btlface0_c0510a.webp', 'btlface0_c0549.webp',
    'btlface0_c0550a.webp', 'btlface0_c0551.webp',
    'btlface0_c0660_c01a.webp', 'btlface0_c0665_c01.webp',
    'btlface0_c0668_c03.webp', 'btlface0_c0711_c01.webp',
    'btlface0_c0712.webp', 'btlface0_c0712a.webp',
    'btlface0_c0725.webp', 'btlface0_c0725_c01.webp',
    'btlface0_c0725_c02.webp', 'btlface0_c0725_c03.webp',
    'btlface0_c0726.webp', 'btlface0_c0726_40s.webp',
    'btlface0_c0726_c01.webp', 'btlface0_c0726_c01_40s.webp',
    'btlface0_c0726_c01_e.webp', 'btlface0_c0726_e.webp',
    'btlface0_c0727.webp', 'btlface0_c0727_c01.webp',
    'btlface0_c0728.webp', 'btlface0_c0728_c01.webp',
    'btlface0_c0731_c01.webp', 'btlface0_c0750.webp', 'btlface0_c0755.webp',
    'btlface0_c0757.webp',
    'btlface0_c0760.webp', 'btlface0_c0760_c01.webp',
    'btlface0_c0760a.webp', 'btlface0_c0760a_c01.webp',
    'btlface0_c0760b.webp', 'btlface0_c0760b_c01.webp',
    'btlface0_c0765.webp', 'btlface0_c0765_c01.webp',
    'btlface0_c0770.webp', 'btlface0_c0770_c01.webp',
    'btlface0_c0775.webp', 'btlface0_c0775_c01.webp',
    'btlface0_c0780.webp', 'btlface0_c0780_c01.webp',
    'btlface0_c0781.webp', 'btlface0_c0781_c01.webp',
    'btlface0_c0782.webp', 'btlface0_c0782_c01.webp',
    'btlface0_c0782_c01_e.webp', 'btlface0_c0782_c02.webp',
    'btlface0_c0782_e.webp',
    'btlface0_c0783.webp', 'btlface0_c0783_c01.webp',
    'btlface0_c0785.webp', 'btlface0_c0785_c01.webp',
    'btlface0_c0785_e.webp', 'btlface0_c0785_w2.webp',
    'btlface0_c0785a_w1.webp', 'btlface0_c0785a_w3.webp',
    'btlface0_c0786.webp', 'btlface0_c0786_e.webp',
    'btlface0_c0786_w1.webp', 'btlface0_c0786_w2.webp',
    'btlface0_c0786a.webp', 'btlface0_c0786a_w1.webp',
    'btlface0_c0786a_w3.webp',
    'btlface0_c0787.webp', 'btlface0_c0787_e.webp',
    'btlface0_c0787_w2.webp', 'btlface0_c0787a_w1.webp',
    'btlface0_c0787a_w3.webp',
    'btlface0_c0790.webp', 'btlface0_c0790_c01.webp',
    'btlface0_c0791.webp', 'btlface0_c0791_c01.webp',
    'btlface0_c0791_c01_e.webp', 'btlface0_c0791_e.webp',
    'btlface0_c0792.webp', 'btlface0_c0792_c01.webp',
    'btlface0_c0792_c01_e.webp', 'btlface0_c0792_c02.webp',
    'btlface0_c0792_e.webp',
    'btlface0_c0795.webp', 'btlface0_c0795_c01.webp',
    'btlface0_c0795_c01_e.webp', 'btlface0_c0795_e.webp',
    'btlface0_c0800.webp', 'btlface0_c0800_e.webp',
    'btlface0_c0801.webp', 'btlface0_c0801_e.webp',
    'btlface0_c0802.webp', 'btlface0_c0802_e.webp',
    'btlface0_c0831_c01.webp', 'btlface0_c0832.webp', 'btlface0_c0840.webp',
    'btlface0_c5001.webp', 'btlface0_c5001_c03.webp',
    'btlface0_c5001_c10.webp', 'btlface0_c5001_c15.webp',
    'btlface0_c5003.webp', 'btlface0_c5003_1.webp', 'btlface0_c5003_c15.webp',
    'btlface0_c5005.webp', 'btlface0_c5005_c15.webp',
    'btlface0_c5005_c15_cl.webp', 'btlface0_c5005p_cl.webp',
    'btlface0_c5007.webp', 'btlface0_c5007_c03.webp',
    'btlface0_c5007_c03_1.webp', 'btlface0_c5007_c15.webp',
    'btlface0_c5008.webp', 'btlface0_c5009.webp', 'btlface0_c5009_c00.webp',
    'btlface0_c5110.webp', 'btlface0_c5110_c10.webp', 'btlface0_c5110_c15.webp',
    'btlface0_c5112.webp', 'btlface0_c5112_c00.webp',
    'btlface0_c5113.webp', 'btlface0_c5113_c00.webp',
    'btlface0_c5114.webp', 'btlface0_c5114_1.webp', 'btlface0_c5114_c10.webp',
    'btlface0_c5115.webp', 'btlface0_c5115_c10.webp',
    'btlface0_c5116.webp',
    'btlface0_c5117.webp', 'btlface0_c5117_c10.webp', 'btlface0_c5117_c12.webp',
    'btlface0_c5118.webp', 'btlface0_c5119.webp', 'btlface0_c5119_c03.webp',
    'btlface0_c5120.webp', 'btlface0_c5120_c00.webp',
    'btlface0_c5121.webp', 'btlface0_c5122.webp', 'btlface0_c5123.webp',
    'btlface0_c5300.webp', 'btlface0_c5300_1.webp',
    'btlface0_c5301.webp', 'btlface0_c5301_c10.webp',
    'btlface0_c5302.webp',
    'btlface0_c5311.webp', 'btlface0_c5313.webp', 'btlface0_c5314.webp',
    'btlface0_c5315.webp', 'btlface0_c5316.webp',
    'btlface0_c5319.webp', 'btlface0_c5320.webp',
    'btlface0_c5322.webp', 'btlface0_c5323.webp', 'btlface0_c5323_c03.webp',
    'btlface0_c5324.webp',
    'btlface0_c5325.webp', 'btlface0_c5325_c15.webp',
    'btlface0_c5327.webp', 'btlface0_c5329.webp',
    'btlface0_c5404.webp', 'btlface0_c5490.webp',
    'btlface0_c5511b.webp', 'btlface0_c5541_c01.webp',
    'btlface0_c5680.webp', 'btlface0_c5710.webp', 'btlface0_c5711.webp',
    'btlface0_c5750.webp', 'btlface0_c5751.webp',
}

# Any <tag> (angle-bracketed control code). Handles <k>, <#E..>, <#M..>,
# <#B..>, <S5>, <K>, <c888>, <W500> etc. all in one pass.
ANGLE_TAG_RE = re.compile(r'<[^>]*>')
WHITESPACE_RE = re.compile(r'[ \t]+')

# Furigana: `<R>翠耀石</Rエスメラス>` — base between `<R>` and `</R`, reading
# before the closing `>`.
#
# Both halves are deliberately confined to one string argument (`[^"<>]`).
# `<R>` doubles as a plain formatting code, and every JP script carries a
# handful of unclosed ones (e.g. `"<C1><R>おや、村は…"`). A `.*?` match would
# sail past those into the *next* dialogue call and swallow hundreds of
# characters of unrelated text before finding some later `</R`.
RUBY_RE = re.compile(r'<R>([^"<>]*)</R([^"<>]*)>')

# Furigana has to outlive ANGLE_TAG_RE so that clean_text() can render it
# differently per column, so it is parked behind sentinels first. \x01-\x03
# occur nowhere in the game text.
RUBY_OPEN, RUBY_SEP, RUBY_CLOSE = '\x01', '\x02', '\x03'
RUBY_MARK_RE = re.compile(r'\x01([^\x01-\x03]*)\x02([^\x01-\x03]*)\x03')

# `NNN@` line-number labels are sprinkled before statements and inside
# argument lists. They're not part of the logic — strip before parsing.
LABEL_RE = re.compile(r'\d+@')

# Top-level scene function. `prelude fn ...` (system opcode alias) starts
# with 'prelude' so `(?m)^fn` excludes preludes.
FN_HEADER_RE = re.compile(r'(?m)^fn\s+(\w+)\s*\(')

# Dialogue opcode: system[5,6](chrId, ...args...)
DIALOGUE_CALL_RE = re.compile(r'\bsystem\s*\[\s*5\s*,\s*(?:0|6|8)\s*\]\s*\(')

# OP-27 equivalent: chr_set_display_name(chrId, "name")
DISPLAY_NAME_CALL_RE = re.compile(r'\bchr_set_display_name\s*\(')


def _find_balanced(s, open_paren_idx):
    """Given position of an opening '(' in s, return index AFTER the
    matching ')'. String literals are respected so parens inside strings
    don't count. Returns -1 if unmatched."""
    depth = 0
    i = open_paren_idx
    in_str = None
    escape = False
    n = len(s)
    while i < n:
        c = s[i]
        if in_str:
            if escape:
                escape = False
            elif c == '\\':
                escape = True
            elif c == in_str:
                in_str = None
        else:
            if c == '"' or c == "'":
                in_str = c
            elif c == '(':
                depth += 1
            elif c == ')':
                depth -= 1
                if depth == 0:
                    return i + 1
        i += 1
    return -1


def _const_value(node):
    """ast.Constant → python value; handle unary minus on ints/floats;
    reject anything else."""
    if isinstance(node, ast.Constant):
        return node.value
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.USub):
        if isinstance(node.operand, ast.Constant) and isinstance(node.operand.value, (int, float)):
            return -node.operand.value
    return None


def _parse_call_args(call_text):
    """`call_text` is a single Python call like `system[5,6]("a", 10, "b")`.
    Return the list of argument AST nodes, or None on parse failure."""
    try:
        tree = ast.parse(call_text, mode='eval')
    except SyntaxError:
        return None
    if not isinstance(tree.body, ast.Call):
        return None
    return tree.body.args


# --- Choice branches -------------------------------------------------------
# Dialogue that follows one answer of a menu gets branch_key
# ('<row of the Choice row>:<answer indexes>') and the answer labels. The
# .ing decompile is structured (if / else if / else, switch / case with
# fallthrough, while), so each function is parsed into blocks and walked
# once, tracking which variables hold a menu's result:
#   - `var X = menu_wait(id)`, `set_global_work(n, X)`, and selector
#     functions that store the pick in global_work(n) or `return varN`;
#   - `set_global_work(n, k)` inside the branch of exactly answer k;
#   - branches testing it (==, !=, ||, and `r == k && ...`, which limits r
#     to k without saying anything about the else); `else` gets the answers
#     no earlier branch took;
#   - after an if with an early exit (a branch ending in return/break/
#     continue), the code that follows gets the answers that can still
#     arrive;
#   - assigning one of the menu's own answer values (cancel handling) keeps
#     the variable, as does assigning one on the cancel path
#     (`if menu_is_canceled(n)`); any other assignment drops it;
#   - where paths meet, a variable holding different menus (or an unknown
#     value) on different paths is dropped; a path that never set it, or set
#     it to a non-answer like -1, doesn't count.
# A row is tagged with the innermost menu whose branch it is in. Calls are
# not followed into, apart from reading a selector's result. Anything this
# can't read leaves rows untagged. Answer values map to display positions
# through the answer text, since values need not be in display order.
BR_IF_RE = re.compile(r'^if (.*) \{$')
BR_ELSEIF_RE = re.compile(r'^\} else if (.*) \{$')
BR_WHILE_RE = re.compile(r'^while (.*) \{$')
BR_SWITCH_RE = re.compile(r'^switch (.*) \{$')
BR_CASE_RE = re.compile(r'^case (-?\w+):$')
BR_FN_RE = re.compile(r'^fn (\w+)\s*\(')
BR_MENU_RE = re.compile(r'\bmenu_(create|additem|open)\s*\(')
BR_WAIT_RE = re.compile(r'^(?:var )?(\w+) = menu_wait\((\d+)\);$')
BR_SETGW_RE = re.compile(r'^set_global_work\((\d+), (.*)\);$')
BR_CALL_RE = re.compile(r'^(?:(?:var )?(\w+) = )?(\w+)\((.*)\);$')
BR_RET_RE = re.compile(r'^return (\w+);$')
BR_ASSIGN_RE = re.compile(r'^(?:var )?(\w+) = ')
BR_EQ_RE = re.compile(r'^(\w+(?:\(\d+\))?) (==|!=) (-?\d+)$')
BR_EXITS = ('return;', 'break;', 'continue;')


class BranchMenu:
    """One menu: answers by value (raw additem text)."""
    def __init__(self, mid):
        self.mid = mid
        self.answers = {}


class BranchRow(tuple):
    """A parse_script tuple carrying its branch context (ctx: tuple of
    (BranchMenu, frozenset of values), outermost first) and, for a menu row,
    its BranchMenu."""
    ctx = ()
    menu = None


def branch_row(t, ctx=(), menu=None):
    r = BranchRow(t)
    r.ctx = tuple(ctx)
    r.menu = menu
    return r


class _BranchBlocks:
    def __init__(self, lines):
        self.L = lines
        self.i = 0

    def block(self, stop_case=False):
        items = []
        L = self.L
        while self.i < len(L):
            a, b, t = L[self.i]
            if not t:
                self.i += 1
                continue
            if t.startswith('}'):
                return items
            if stop_case and (BR_CASE_RE.match(t) or t == 'default:'):
                return items
            m = BR_IF_RE.match(t)
            if m:
                branches = []
                cond = m.group(1)
                self.i += 1
                while True:
                    body = self.block()
                    end = L[self.i][2]
                    branches.append((cond, body))
                    e = BR_ELSEIF_RE.match(end)
                    if e:
                        cond = e.group(1)
                        self.i += 1
                        continue
                    if end == '} else {':
                        self.i += 1
                        branches.append((None, self.block()))
                    self.i += 1
                    break
                items.append(('if', a, branches))
                continue
            m = BR_WHILE_RE.match(t)
            if m:
                self.i += 1
                body = self.block()
                self.i += 1
                items.append(('while', a, m.group(1), body))
                continue
            m = BR_SWITCH_RE.match(t)
            if m:
                self.i += 1
                cases = []
                while not L[self.i][2].startswith('}'):
                    lt = L[self.i][2]
                    if not lt:
                        self.i += 1
                        continue
                    c = BR_CASE_RE.match(lt)
                    if c:
                        vals = [c.group(1)]
                    elif lt == 'default:':
                        vals = ['default']
                    else:
                        raise ValueError('unexpected line in switch: %r' % lt)
                    self.i += 1
                    cases.append((vals, self.block(stop_case=True)))
                self.i += 1
                items.append(('switch', a, m.group(1), cases))
                continue
            items.append(('stmt', a, b, t))
            self.i += 1
        return items


def _branch_functions(src):
    lines = []
    p = 0
    for ln in src.split('\n'):
        lines.append((p, p + len(ln), ln.strip()))
        p += len(ln) + 1
    fns = []
    i = 0
    while i < len(lines):
        m = BR_FN_RE.match(lines[i][2])
        if m and src.startswith('fn ', lines[i][0]):
            bp = _BranchBlocks(lines)
            bp.i = i + 1
            fns.append((m.group(1), bp.block()))
            i = bp.i + 1
        else:
            i += 1
    return fns


class _BranchWalker:
    def __init__(self, fns):
        self.fns = fns
        self.selectors = {}
        self.cancel_menu = None  # the menu whose cancel branch is being walked
        self.bypos = {}     # menu_create line -> BranchMenu
        self.line_ctx = []  # (start, end, ctx) per statement line, in order
        self.open_at = {}   # menu_open line -> BranchMenu

    def run(self):
        for record in (False, True):
            for name, body in self.fns:
                env = {}
                self.cur = {}
                self.walk(body, env, [], record)
                if not record:
                    sel = {k: v for k, v in env.items()
                           if v is not None and (k.startswith('global_work(') or k == 'return')}
                    if sel:
                        self.selectors[name] = sel
        self.line_ctx.sort(key=lambda x: x[0])

    @staticmethod
    def _keeps(env, name, rhs):
        menu = env.get(name)
        rhs = rhs.strip()
        return menu is not None and re.fullmatch(r'-?\d+', rhs) is not None and int(rhs) in menu.answers

    def _assign(self, env, name, rhs):
        if self._keeps(env, name, rhs):
            return
        rhs = rhs.strip()
        m = self.cancel_menu
        if m is not None and re.fullmatch(r'-?\d+', rhs) and int(rhs) in m.answers:
            # `if menu_is_canceled(1) { set_global_work(0, 4); }`: cancel
            # counts as that answer.
            env[name] = m
        else:
            self._drop(env, name, rhs)

    @staticmethod
    def _drop(env, name, rhs):
        # A value that can't be an answer (-1, or not one of the bound
        # menu's) only rules this path out of later tests: forget the
        # binding. Anything else is unknown, and stays unknown where paths
        # meet (None).
        rhs = rhs.strip()
        menu = env.get(name)
        if re.fullmatch(r'-?\d+', rhs) and (int(rhs) < 0 or (menu is not None and int(rhs) not in menu.answers)):
            env.pop(name, None)
        else:
            env[name] = None

    def stmt(self, t, a, b, env, ctx, record):
        for m in BR_MENU_RE.finditer(t):
            end = _find_balanced(t, m.end() - 1)
            args = _parse_call_args(t[m.start():end]) if end != -1 else None
            mid = _const_value(args[0]) if args else None
            if not isinstance(mid, int):
                continue
            kind = m.group(1)
            if kind == 'create':
                menu = self.bypos.get(a)
                if menu is None:
                    prev = self.cur.get(mid)
                    # One menu built in each branch of an if/else.
                    menu = prev if prev is not None and not getattr(prev, '_opened', False) else BranchMenu(mid)
                    self.bypos[a] = menu
                self.cur[mid] = menu
            elif kind == 'additem' and mid in self.cur and len(args) >= 3:
                text = _const_value(args[1])
                value = _const_value(args[2])
                if isinstance(text, str) and isinstance(value, int):
                    self.cur[mid].answers.setdefault(value, text)
            elif kind == 'open' and mid in self.cur:
                self.cur[mid]._opened = True
                self.open_at[a] = self.cur[mid]
        w = BR_WAIT_RE.match(t)
        asg = BR_ASSIGN_RE.match(t)
        if asg and not w:
            self._assign(env, asg.group(1), t[asg.end():].rstrip(';'))
        if w:
            menu = self.cur.get(int(w.group(2)))
            if menu is not None:
                env[w.group(1)] = menu
            else:
                env[w.group(1)] = None
        g = BR_SETGW_RE.match(t)
        if g:
            key = 'global_work(%s)' % g.group(1)
            k = g.group(2).strip()
            if env.get(k) is not None:
                env[key] = env[k]
            elif ctx and re.fullmatch(r'-?\d+', k) and ctx[-1][1] == frozenset([int(k)]):
                # `case 1: set_global_work(0, 1);` -- the answer, by value.
                env[key] = ctx[-1][0]
            else:
                self._assign(env, key, k)
        c = BR_CALL_RE.match(t)
        if c and c.group(2) in self.selectors:
            for k, menu in self.selectors[c.group(2)].items():
                if k == 'return':
                    if c.group(1):
                        env[c.group(1)] = menu
                else:
                    env[k] = menu
        r = BR_RET_RE.match(t)
        if r and env.get(r.group(1)) is not None:
            env['return'] = env[r.group(1)]
        if record:
            self.line_ctx.append((a, b, tuple(ctx)))

    @staticmethod
    def cond_values(cond, env):
        """-> (menu, values that can make cond true, exact) or None.

        exact: cond is true for exactly those values, so the code that
        follows it in an else gets the rest. A test of the result `&&`-ed
        with something else only limits the values (r == 1 && flag(5));
        `||` of such terms gives their union. Grouping parentheses aren't
        read."""
        if re.search(r'(^|[^\w\s])\s*\(|!\s*\(', cond):
            return None
        menu = None
        vals = set()
        exact = True
        disjuncts = [d.strip() for d in cond.split('||')]
        for d in disjuncts:
            terms = [t.strip() for t in d.split('&&')]
            here = None
            for t in terms:
                e = BR_EQ_RE.match(t)
                m = env.get(e.group(1)) if e else None
                if m is None:
                    exact = False
                    continue
                if menu is not None and m is not menu:
                    return None
                menu = m
                allv = set(m.answers)
                k = int(e.group(3))
                tv = {k} & allv if e.group(2) == '==' else allv - {k}
                here = tv if here is None else here & tv
            if here is None:
                return None
            vals |= here
        if len(disjuncts) > 1 and any('!=' in d for d in disjuncts):
            exact = False
        return menu, vals, exact

    @staticmethod
    def _within(ctx, menu, vals):
        # A test inside another branch of the same menu: only the values
        # that got this far.
        vals = frozenset(vals)
        for m, v in reversed(ctx):
            if m is menu:
                return vals & v
        return vals

    @staticmethod
    def exits(body):
        last = body[-1] if body else None
        return bool(last and last[0] == 'stmt' and (last[3] in BR_EXITS or last[3].startswith('return ')))

    def walk(self, items, env, ctx, record):
        ctx = list(ctx)
        for it in items:
            if it[0] == 'stmt':
                self.stmt(it[3], it[1], it[2], env, ctx, record)
            elif it[0] == 'while':
                self.walk(it[3], env, ctx, record)
            elif it[0] == 'if':
                excluded = {}   # menu -> values exactly taken by earlier branches
                snap = dict(env)
                outs = []       # (env, exits, {menu: values that reach the branch})
                # The cancel path: `if menu_is_canceled(n)`, or the else of
                # `if !menu_is_canceled(n)`.
                cancel_at, cancel_menu = None, None
                c = re.fullmatch(r'(!?)menu_is_canceled\((\d+)\)', it[2][0][0] or '')
                if c:
                    cancel_menu = self.cur.get(int(c.group(2)))
                    if not c.group(1):
                        cancel_at = 0
                    elif len(it[2]) == 2 and it[2][1][0] is None:
                        cancel_at = 1
                for bi, (cond, body) in enumerate(it[2]):
                    env.clear()
                    env.update(snap)
                    saved = self.cancel_menu
                    if bi == cancel_at:
                        self.cancel_menu = cancel_menu
                    r = self.cond_values(cond, snap) if cond else None
                    nctx = list(ctx)
                    if r:
                        menu, tv, exact = r
                        nctx.append((menu, self._within(ctx, menu, tv - excluded.get(menu, set()))))
                        if exact:
                            excluded[menu] = excluded.get(menu, set()) | tv
                    elif cond is None:
                        for menu, ex in excluded.items():
                            nctx.append((menu, self._within(ctx, menu, set(menu.answers) - ex)))
                    self.walk(body, env, nctx, record)
                    self.cancel_menu = saved
                    outs.append((dict(env), self.exits(body), dict(nctx[len(ctx):])))
                if it[2][-1][0] is not None:
                    # No else: the values no branch took fall through.
                    outs.append((snap, False, {m: self._within(ctx, m, set(m.answers) - ex) for m, ex in excluded.items()}))
                paths = [o for o in outs if not o[1]]
                env.clear()
                for k in set().union(*(o[0] for o in paths)) if paths else ():
                    vals = [o[0][k] for o in paths if k in o[0]]
                    env[k] = vals[0] if all(v is vals[0] for v in vals) else None
                # After the if: the values that can arrive through a branch
                # that doesn't exit (early returns narrow what follows).
                if paths and len(paths) < len(outs):
                    for menu in {m for o in outs for m in o[2]}:
                        if all(menu in o[2] for o in paths):
                            left = frozenset().union(*(o[2][menu] for o in paths))
                            ctx.append((menu, self._within(ctx, menu, left)))
            elif it[0] == 'switch':
                menu = env.get(it[2].strip())
                if menu is None:
                    for _vals, body in it[3]:
                        self.walk(body, env, ctx, record)
                    continue
                explicit = set()
                for vals, _body in it[3]:
                    for v in vals:
                        if v != 'default' and re.fullmatch(r'-?\d+', v):
                            explicit.add(int(v))
                carry = set()
                for vals, body in it[3]:
                    here = set()
                    for v in vals:
                        if v == 'default':
                            here |= set(menu.answers) - explicit
                        elif re.fullmatch(r'-?\d+', v):
                            here.add(int(v))
                    reach = (here | carry) & set(menu.answers)
                    self.walk(body, env, ctx + [(menu, self._within(ctx, menu, reach))], record)
                    last = body[-1] if body else None
                    ends = last and last[0] == 'stmt' and last[3] in BR_EXITS
                    carry = set() if ends else reach


class BranchInfo:
    """Branch context by source position, for one file's (label-stripped)
    source. Empty when the file can't be read."""
    def __init__(self, src):
        self.starts = []
        self.lines = []
        self.open_at = {}
        try:
            w = _BranchWalker(_branch_functions(src))
            w.run()
        except (ValueError, IndexError, RecursionError):
            self.failed = True
            return
        self.failed = False
        self.lines = w.line_ctx
        self.starts = [x[0] for x in w.line_ctx]
        self.open_at = w.open_at

    def _line(self, pos):
        k = bisect.bisect_right(self.starts, pos) - 1
        if k >= 0 and self.lines[k][0] <= pos <= self.lines[k][1]:
            return self.lines[k]
        return None

    def ctx(self, pos):
        x = self._line(pos)
        return x[2] if x else ()

    def menu(self, pos):
        x = self._line(pos)
        return self.open_at.get(x[0]) if x else None


def branch_tags(file_rows, answer_key, display, same_scene=True):
    """Fill branch_key / labels for one file.

    file_rows: (row list, en tuple, jp tuple) per output row, in order.
    answer_key(text): an additem text as parse_script stores it.
    display(answers): [(index into answers, html)] for the answers a Choice
    row shows, in order.
    Sets row[12:15]; returns (tagged rows, EN/JP disagreements)."""
    menus = ({}, {})       # per language: id(BranchMenu) -> (rownum, value -> display index)
    labels = {}            # rownum -> ([EN html...], [JP html...])
    scenes = {}            # Choice rownum -> its scene
    for row, en_t, jp_t in file_rows:
        rn = int(row[3])
        scenes[rn] = row[2]
        for side, t in enumerate((en_t, jp_t)):
            if t is None or getattr(t, 'menu', None) is None:
                continue
            shown = display(t[2])
            pos = {}
            for di, (ai, _html) in enumerate(shown):
                pos.setdefault(t[2][ai], di)
            vmap = {}
            for v, text in t.menu.answers.items():
                key = answer_key(text)
                if key in pos:
                    vmap[v] = pos[key]
            menus[side][id(t.menu)] = (rn, vmap, len(shown))
            labels.setdefault(rn, ([], []))[side][:] = [h for _ai, h in shown]

    def side_tag(t, side):
        for menu, vals in reversed(getattr(t, 'ctx', ())):
            hit = menus[side].get(id(menu))
            if hit is None:
                continue
            rn, vmap, n = hit
            inside = {vmap[v] for v in vals if v in vmap}
            outside = {d for v, d in vmap.items() if v not in vals}
            if not inside or inside & outside or len(inside) == n:
                return None
            return rn, tuple(sorted(inside))
        return None

    tagged = disagree = 0
    for row, en_t, jp_t in file_rows:
        if (en_t is not None and getattr(en_t, 'menu', None) is not None) or \
           (jp_t is not None and getattr(jp_t, 'menu', None) is not None):
            continue
        te = side_tag(en_t, 0) if en_t is not None else None
        tj = side_tag(jp_t, 1) if jp_t is not None else None
        if en_t is not None and jp_t is not None and te != tj:
            disagree += 1
            continue
        tag = te or tj
        if not tag:
            continue
        rn, idx = tag
        if same_scene and row[2] != scenes.get(rn):
            # A menu shown from more than one place (a selector called
            # twice) has its Choice row at the first call only; branches at
            # the other calls would point at a menu that isn't there.
            continue
        en_l, jp_l = labels.get(rn, ([], []))
        row[12] = '%d:%s' % (rn, ','.join(str(i) for i in idx))
        row[13] = ' / '.join(en_l[i] for i in idx) if en_l and max(idx) < len(en_l) else None
        row[14] = ' / '.join(jp_l[i] for i in idx) if jp_l and max(idx) < len(jp_l) else None
        tagged += 1
    return tagged, disagree
# ---------------------------------------------------------------------------


def parse_script(path):
    """Parse one .ing file and return a list of dialogue tuples:
      (scene_idx, chr_id, lines, voice_id, override)

    Scenes are top-level `fn` declarations. `chr_set_display_name(chrId,
    "name")` latches a display name per chrId until overwritten; the
    latch resets at scene (function) boundaries.
    """
    with open(path, 'r', encoding='utf-8') as f:
        src = f.read()
    src = LABEL_RE.sub('', src)
    br = BranchInfo(src)

    # Collect events (scene boundaries + dialogue calls + name-overrides)
    # in source order, keyed by their character offset.
    events = []

    for m in FN_HEADER_RE.finditer(src):
        events.append((m.start(), 'fn', m.group(1)))

    for m in DIALOGUE_CALL_RE.finditer(src):
        open_paren = m.end() - 1
        end = _find_balanced(src, open_paren)
        if end == -1:
            continue
        events.append((m.start(), 'dialogue', src[m.start():end]))

    for m in DISPLAY_NAME_CALL_RE.finditer(src):
        open_paren = m.end() - 1
        end = _find_balanced(src, open_paren)
        if end == -1:
            continue
        events.append((m.start(), 'set_name', src[m.start():end]))

    menus_ok = not DEBUG_MENU_FILE_RE.match(os.path.basename(path))
    for m in MENU_CALL_RE.finditer(src) if menus_ok else ():
        end = _find_balanced(src, m.end() - 1)
        if end != -1:
            events.append((m.start(), 'menu_' + m.group(1), src[m.start():end]))
    # Selector functions: open a menu, hand the pick to the caller (no
    # dialogue of their own, or the pick stored with set_global_work /
    # returned), and are called from another function in this file. Their
    # rows move, in order, to the first such call.
    fns = [(m.start(), m.group(1)) for m in FN_HEADER_RE.finditer(src)]
    selectors = {}
    for i, (start, name) in enumerate(fns):
        end = fns[i + 1][0] if i + 1 < len(fns) else len(src)
        body = src[start:end]
        if 'menu_open' not in body or (DIALOGUE_CALL_RE.search(body)
                                       and not SELECTOR_RESULT_RE.search(body)):
            continue
        for m in re.finditer(r'\b%s\s*\(' % re.escape(name), src):
            if not start <= m.start() < end:
                selectors[name] = m.start()
                events.append((m.start(), 'call', name))
                break

    events.sort(key=lambda e: e[0])

    dialogues = []
    moved = {}          # selector name -> its rows (scene filled in at the call)
    scene_idx = -1
    latched = {}
    fn_name = ''
    menus = {}

    for pos, kind, payload in events:
        if kind == 'fn':
            scene_idx += 1
            latched = {}
            fn_name = payload
            menus = {}
            continue
        if scene_idx < 0:
            continue
        if kind == 'call':
            (moved.setdefault(fn_name, []) if fn_name in selectors else dialogues).append(
                ('CALL', payload, scene_idx, br.ctx(pos)))
            continue
        args = _parse_call_args(payload)
        if args is None:
            continue

        if kind.startswith('menu_'):
            if not args or DEBUG_MENU_FN_RE.search(fn_name):
                continue
            key = ast.dump(args[0])
            if kind == 'menu_create':
                # A menu created in each branch of an if/else is one
                # menu with every branch's answers.
                menus.setdefault(key, [])
            elif kind == 'menu_additem':
                text = _const_value(args[1]) if len(args) > 1 else None
                if key in menus and isinstance(text, str):
                    text = menu_answer(text)
                    if text and text not in menus[key]:
                        menus[key].append(text)
            elif menus.get(key):
                (moved.setdefault(fn_name, []) if fn_name in selectors else dialogues).append(
                    branch_row((scene_idx, MENU_CHR, menus.pop(key), None, ''), br.ctx(pos), br.menu(pos)))
            continue

        if kind == 'set_name':
            if len(args) >= 2:
                cid = _const_value(args[0])
                nm = _const_value(args[1])
                if isinstance(cid, int) and isinstance(nm, str):
                    # Empty name = the game's "reset to the real name"
                    # signal; clear the latch instead of ignoring it.
                    if nm:
                        latched[cid] = nm
                    else:
                        latched.pop(cid, None)
            continue

        if kind == 'dialogue':
            decoded = _decode_dialogue(args)
            if decoded:
                chr_id, lines, voice_id = decoded
                override = latched.get(chr_id, '')
                (moved.setdefault(fn_name, []) if fn_name in selectors else dialogues).append(
                    branch_row((scene_idx, chr_id, lines, voice_id, override), br.ctx(pos)))

    def expand(name, scene, seen, ctx):
        # A selector's rows, in its caller's scene and inside the call's
        # branch context; a selector it calls itself is expanded in place.
        for d in moved.get(name, []):
            if d[0] == 'CALL':
                if d[1] not in seen:
                    yield from expand(d[1], scene, seen | {d[1]}, ctx + d[3])
            else:
                yield branch_row((scene,) + d[1:], ctx + d.ctx, d.menu)

    out = []
    for d in dialogues:
        if d[0] == 'CALL':
            out.extend(expand(d[1], d[2], frozenset([d[1]]), d[3]))
        else:
            out.append(d)
    return out


def _decode_dialogue(args):
    """Decode the arg list of a `system[5,6](...)` call.

    Layout: first arg is chrId. Remaining args are a mix of:
      - strings: text lines (in reading order) and/or pure-control tags
        like `"<#E[5]#M_0#B_0>"` (dropped after tag-stripping leaves them
        empty);
      - int 11 followed by an int: voice marker + voice_id;
      - int 10: line separator (ignored; string order is preserved in the
        arg list);
      - other ints: rare per-call flags (ignored).

    Returns (chrId, [lines], voice_id or None), or None if the call had
    no usable text.
    """
    if not args:
        return None
    chr_id = _const_value(args[0])
    # Variable chr_id (e.g. `var0`) — keep dialogue, resolve via voice prefix.
    if not isinstance(chr_id, int):
        chr_id = None

    lines = []
    voice_id = None
    i = 1
    while i < len(args):
        v = _const_value(args[i])
        if isinstance(v, str):
            # Park furigana first; whatever `<R>` survives that pass was a
            # formatting code, and gets stripped like any other tag.
            cleaned = ANGLE_TAG_RE.sub('', _mark_ruby(v)).strip()
            if cleaned:
                lines.append(cleaned)
        elif isinstance(v, int) and v == 11 and i + 1 < len(args):
            nxt = _const_value(args[i + 1])
            if isinstance(nxt, int):
                voice_id = nxt
                i += 1  # consume the voice_id slot
        # Other ints (10 = separator; rare flags in ani files)
        # are ignored; string order is preserved so we don't need them.
        i += 1

    if not lines:
        return None
    return chr_id, lines, voice_id


def load_tname(path):
    """Parse t_name.json. Returns dict chrId -> {name, full_name_en, model}.
    First entry per chrId wins (outfit-variant rows come later and are
    skipped)."""
    with open(path, 'r', encoding='utf-8') as f:
        doc = json.load(f)
    out = {}
    for block in doc.get('data', []):
        for entry in block.get('data', []):
            cid = entry.get('character_id')
            if cid is None or cid in out:
                continue
            # Skip variant-tag placeholders like "Leon_Towel".
            nm = entry.get('name', '') or ''
            if '_' in nm and ' ' not in nm:
                continue
            out[cid] = {
                'name': nm,
                'full_name': entry.get('full_name') or '',
                'full_name_en': entry.get('full_name_en') or '',
                'model': entry.get('model') or '',
                'face': entry.get('face') or '',
            }
    return out


def load_tvoice(path):
    """Parse t_voice.json. Returns dict id -> filename stem."""
    with open(path, 'r', encoding='utf-8') as f:
        doc = json.load(f)
    out = {}
    for block in doc.get('data', []):
        for entry in block.get('data', []):
            vid = entry.get('id')
            fn = entry.get('filename')
            if vid is None or not fn or vid in out:
                continue
            out[vid] = fn
    return out


def _resolve_tier(stem, suffix, inventory, prefix):
    """Priority ladder within a single tier (avfc or btlface).
      1. {prefix}{stem}_c15 — horizon canonical variant
      2. {prefix}{stem}_c10
      3. {prefix}{stem}    — bare
      4. {prefix}{suffix}  — exact model match (when suffix differs)
      5. Any other {prefix}{stem}_c## — lowest sorts first
    Returns the filename or None."""
    tried = [
        f'{prefix}{stem}_c15.webp',
        f'{prefix}{stem}_c10.webp',
        f'{prefix}{stem}.webp',
        f'{prefix}{suffix}.webp',
    ]
    for c in tried:
        if c in inventory:
            return c
    variants = sorted(p for p in inventory
                      if p.startswith(f'{prefix}{stem}_') and p not in tried)
    if variants:
        return variants[0]
    return None


def portrait_for(entry):
    """Resolve portrait filename for a t_name entry.
    Tier order: avfc → btlface. No noteface tier in horizon.
    Within each tier, _c15 wins over _c10 wins over bare."""
    if not entry:
        return None, None
    model = entry.get('model') or ''
    if not model.startswith('chr'):
        return None, None
    suffix = model[len('chr'):]        # e.g. '0000_c15' or '0000'
    if not suffix:
        return None, None
    stem = suffix.split('_')[0]        # e.g. '0000'

    pf = _resolve_tier(stem, suffix, AVAILABLE_PORTRAITS, 'avfc')
    if pf:
        return pf, 'face'

    pf = _resolve_tier(stem, suffix, AVAILABLE_BTLFACE, 'btlface0_c')
    if pf:
        return pf, 'btl'

    return None, None


def pc_icon_html(filename, tier):
    if not filename:
        return ''
    cls = {'face': 'itp-kuro', 'btl': 'itp-btlface'}[tier]
    return f'<img class="{cls}" src="itp/{GAME_ID}/{filename}"/>'


def voice_wrap(html_text, voice_file):
    return (
        f'<a href="javascript:void(0)" class="dialogue-line" '
        f'data-audio="talk/{GAME_ID}/{voice_file}.opus">'
        f'{html_text}</a>'
    )


def _mark_ruby(text):
    """Park `<R>base</Rreading>` furigana behind sentinels.

    Called before the generic tag strip so ANGLE_TAG_RE cannot eat the
    reading, which lives inside the closing tag rather than between the tags.
    """
    def park(m):
        base, reading = m.group(1).strip(), m.group(2).strip()
        # `<R>本題</R>` with no reading is emphasis markup, not furigana —
        # keep the base and drop the tags rather than emit an empty <rt>.
        #
        # Trim both halves: a padded base (`<R> Ｂ Ｏ Ｅ</R…>`) used to be
        # trimmed along with the whole argument, and parking the padding
        # inside the sentinel would put it out of reach of the whitespace
        # collapse and double a space in the search column.
        if not reading or not base:
            return m.group(1)
        return RUBY_OPEN + base + RUBY_SEP + reading + RUBY_CLOSE

    return RUBY_RE.sub(park, text)


def _render_ruby(text, html):
    """Resolve parked furigana into the shape each column wants.

    HTML gets `<ruby>base<rt>reading</rt></ruby>`; the search column keeps the
    base alone, so a search for 翠耀石 still hits and the reading does not
    pollute the text. Matches what games 1-10 already emit.
    """
    if html:
        text = RUBY_MARK_RE.sub(r'<ruby>\1<rt>\2</rt></ruby>', text)
    else:
        text = RUBY_MARK_RE.sub(r'\1', text)
    # Belt and braces: a sentinel must never reach the database.
    for ch in (RUBY_OPEN, RUBY_SEP, RUBY_CLOSE):
        text = text.replace(ch, '')
    return text


def clean_text(lines, joiner):
    """Join dialogue lines. `_decode_dialogue` already strips <...> tags;
    this just joins + collapses whitespace for the search column."""
    text = joiner.join(line.strip() for line in lines if line.strip())
    if joiner == ' ':
        text = WHITESPACE_RE.sub(' ', text)
    # Decompiler mismaps Shift-JIS NEC `♥` (0x87 0x9D) onto `㈱`
    # (0x87 0x9F) — both bytes are CP932 NEC special chars and the
    # lookup is off by one. Patch back here before emit.
    text = text.replace('㈱', '♥')
    text = _render_ruby(text, html=(joiner == '<br/>'))
    return text.strip()


# Dialogue choices; see the module docstring. MENU_CHR stands in for the
# speaker so EN and JP menus pair like dialogue.
MENU_CHR = 'MENU'
CHOICE_NAMES = ('Choice', '選択肢')
MENU_CALL_RE = re.compile(r'\bmenu_(create|additem|open)\s*\(')
SELECTOR_RESULT_RE = re.compile(r'set_global_work\(\s*\d+\s*,\s*var\d+\s*\)|\breturn var\d+;')
DEBUG_MENU_FILE_RE = re.compile(r'^(a\d|debug|personaltemplate)')
# Scene-jump NPCs, pose and motion viewers, cut pickers and test functions.
DEBUG_MENU_FN_RE = re.compile(r'^(TK_Dummykun|TKFront$|DadaPlayMotion$|SelectScene$)|[Tt][Ee][Ss][Tt]')


def menu_answer(text):
    return ANGLE_TAG_RE.sub('', _mark_ruby(text)).strip(' \u3000')


def choice_row(stem, scene, rownum, en_answers, jp_answers):
    def side(answers, html):
        answers = [x for x in (clean_text([a], '<br/>' if html else ' ') for a in answers) if x]
        if not answers:
            return ''
        if not html:
            return ' / '.join(answers)
        return '<div class="choices">' + ''.join(f'<div>{a}</div>' for a in answers) + '</div>'
    return [str(GAME_ID), stem, str(scene), str(rownum),
            CHOICE_NAMES[0] if en_answers else '', side(en_answers, False), side(en_answers, True),
            CHOICE_NAMES[1] if jp_answers else '', side(jp_answers, False), side(jp_answers, True),
            '', '']


def branch_display(answers):
    # The answers choice_row shows, with their html.
    return [(i, clean_text([a], '<br/>')) for i, a in enumerate(answers) if clean_text([a], ' ')]


def sql_escape(s):
    return s.replace('\\', '\\\\').replace("'", "''").replace('\x1a', '\\Z')


def collect_files(root):
    """Scan DIALOGUE_SUBDIRS under `root` and return {stem: full_path}.
    Stems are unique across subdirs, so a flat dict is safe."""
    out = {}
    for sub in DIALOGUE_SUBDIRS:
        d = os.path.join(root, sub)
        if not os.path.isdir(d):
            continue
        for entry in os.listdir(d):
            if not entry.endswith('.ing'):
                continue
            stem = entry[:-4]
            out.setdefault(stem, os.path.join(d, entry))
    return out


def _lcs_pairs(a, b):
    """LCS alignment on (scene_idx, chr_id) signatures."""
    n, m = len(a), len(b)
    dp = [[0] * (m + 1) for _ in range(n + 1)]
    for i in range(n):
        ai = (a[i][0], a[i][1])
        for j in range(m):
            if ai == (b[j][0], b[j][1]):
                dp[i + 1][j + 1] = dp[i][j] + 1
            else:
                dp[i + 1][j + 1] = max(dp[i + 1][j], dp[i][j + 1])
    out = []
    i, j = n, m
    while i > 0 and j > 0:
        if (a[i - 1][0], a[i - 1][1]) == (b[j - 1][0], b[j - 1][1]):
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
    """Align dialogues scene-by-scene via LCS on (scene_idx, chr_id). Scene
    (fn) counts match across EN/JP, so grouping by scene_idx is a safe
    reset boundary. Handles mid-file signature drift without cross-pairing
    unrelated characters."""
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


def build_chr_alias(parsed_files, jp_tname, tvoice):
    """Build (chr_alias, voice_prefix_to_known) maps from voice prefixes.

    Voice files are recorded one-per-VA. Two uses:
      - chr_alias[unk_chr_id] -> known_chr_id (for IDs absent from t_name)
      - voice_prefix_to_known[prefix] -> known_chr_id (for runtime variable
        chr_ids that can't be parsed at all)."""
    from collections import Counter
    prefix_known = {}
    unk_prefixes = {}
    for parsed in parsed_files:
        for d in parsed:
            chr_id, voice_id = d[1], d[3]
            if voice_id is None:
                continue
            fn = tvoice.get(voice_id) or ''
            if not fn or not fn.startswith('v'):
                continue
            prefix = fn[:4]
            # Sentinel chr_ids (0xFFFF "Overlord Auguste" etc.) appear in
            # t_name but are debug placeholders — exclude from the bridge
            # so they don't hijack voice-prefix attribution.
            if chr_id in ANONYMOUS_CHR_IDS:
                continue
            if chr_id in jp_tname:
                prefix_known.setdefault(prefix, Counter())[chr_id] += 1
            elif chr_id is not None:
                unk_prefixes.setdefault(chr_id, Counter())[prefix] += 1
    voice_prefix_to_known = {
        prefix: cnt.most_common(1)[0][0] for prefix, cnt in prefix_known.items()
    }
    alias = {}
    for unk_cid, prefixes in unk_prefixes.items():
        dominant_prefix, _ = prefixes.most_common(1)[0]
        if dominant_prefix in voice_prefix_to_known:
            alias[unk_cid] = voice_prefix_to_known[dominant_prefix]
    return alias, voice_prefix_to_known


def load_active_voice(path):
    """ActiveVoiceTableData rows in table order, as
    (group, chr_ids, voice_id, text).
    The speaker's chr_id is int1's high 16 bits; int3 is the t_voice id
    (0 = unvoiced)."""
    with open(path, 'r', encoding='utf-8') as f:
        doc = json.load(f)
    out = []
    for block in doc.get('data', []):
        for r in block.get('data', []):
            out.append((r['id'], [(r['int1'] & 0xFFFFFFFF) >> 16], r['int3'] or None, r['voice_subtitle']))
    return out


def active_voice_exchanges():
    """Pair EN/JP active voice rows and group them into exchanges (the
    table's `id`), in table order. Variants of one exchange for different
    triggers repeat its lines, so a line (speaker, voice, text) is emitted
    once, in the first exchange that plays it. Rows with no text are
    dropped, and so are the test groups (ACTIVE_VOICE_TEST_GROUPS)."""
    en = load_active_voice(EN_ACTIVE)
    jp = load_active_voice(JP_ACTIVE)
    assert [r[:3] for r in en] == [r[:3] for r in jp], 'EN/JP active voice tables differ'
    groups = {}
    seen = set()
    for e, j in zip(en, jp):
        group, chr_ids, voice_id, text = e
        if group >= ACTIVE_VOICE_TEST_GROUPS or not (text.strip() or j[3].strip()):
            continue
        key = (tuple(chr_ids), voice_id, text)
        if key in seen:
            continue
        seen.add(key)
        groups.setdefault(group, []).append((e, j))
    return list(groups.values())


def active_voice_lines(text):
    return [ANGLE_TAG_RE.sub('', _mark_ruby(line)).strip() for line in text.split('\n')]


def main():
    en_files = collect_files(EN_ROOT)
    jp_files = collect_files(JP_ROOT)
    print(f'files  EN={len(en_files)}  JP={len(jp_files)}')

    en_tname = load_tname(EN_TNAME)
    jp_tname = load_tname(JP_TNAME)
    tvoice = load_tvoice(JP_TVOICE)
    print(f't_name  EN={len(en_tname)}  JP={len(jp_tname)}  t_voice={len(tvoice)}')

    print('Pre-pass: building chr_id alias map...', file=sys.stderr)
    parsed_jp = {stem: parse_script(jp_files[stem]) for stem in jp_files}
    chr_alias, voice_prefix_to_known = build_chr_alias(parsed_jp.values(), jp_tname, tvoice)
    print(f'  resolved {len(chr_alias)} unknown chr_ids via voice-prefix bridge', file=sys.stderr)

    def _resolve_via_voice(voice_id, side_tname, side_field):
        if voice_id is None:
            return ''
        fn = tvoice.get(voice_id) or ''
        if len(fn) < 4:
            return ''
        known_cid = voice_prefix_to_known.get(fn[:4])
        if known_cid is None:
            return ''
        entry = side_tname.get(known_cid)
        if not entry:
            return ''
        return (entry.get(side_field) or entry.get('name') or '').strip()

    def speaker(chr_id, override, side_tname, side_field, voice_id=None):
        if override:
            return override.strip()
        if chr_id in ANONYMOUS_CHR_IDS:
            return ''
        if chr_id is None:
            return _resolve_via_voice(voice_id, side_tname, side_field)
        entry = side_tname.get(chr_id)
        if not entry and chr_id in chr_alias:
            entry = side_tname.get(chr_alias[chr_id])
        if not entry:
            return ''
        val = entry.get(side_field) or entry.get('name') or ''
        return val.strip()

    def _check_mask(chr_id, tier, override_en, override_jp):
        # Suppress only when chr_set_display_name masks a named character's
        # avfc face. Generic btlface combat models match override roles
        # (Mafioso/Gangster/etc.) legitimately, so leave those alone.
        if tier != 'face':
            return False
        overrides = {(o or '').strip() for o in (override_en, override_jp)}
        overrides.discard('')
        if not overrides:
            return False
        real = set()
        for src in (en_tname.get(chr_id), jp_tname.get(chr_id)):
            if not src:
                continue
            real.add((src.get('name') or '').strip())
            real.add((src.get('full_name_en') or '').strip())
        real.discard('')
        return not (overrides & real)

    def portrait(chr_id, voice_id=None, override_en='', override_jp=''):
        if chr_id in ANONYMOUS_CHR_IDS:
            return None, None
        if chr_id is None:
            if voice_id is None:
                return None, None
            fn = tvoice.get(voice_id) or ''
            if len(fn) < 4:
                return None, None
            known_cid = voice_prefix_to_known.get(fn[:4])
            if known_cid is None:
                return None, None
            entry = jp_tname.get(known_cid) or en_tname.get(known_cid)
            pf, tier = portrait_for(entry)
            if _check_mask(known_cid, tier, override_en, override_jp):
                return None, None
            return pf, tier
        entry = jp_tname.get(chr_id) or en_tname.get(chr_id)
        if not entry and chr_id in chr_alias:
            aliased = chr_alias[chr_id]
            entry = jp_tname.get(aliased) or en_tname.get(aliased)
        pf, tier = portrait_for(entry)
        if _check_mask(chr_id, tier, override_en, override_jp):
            return None, None
        return pf, tier

    rows = []
    branch_stats = {'rows tagged': 0, 'EN/JP disagreements': 0}
    stems = sorted(set(en_files) | set(jp_files))
    for stem in stems:
        en_d = parse_script(en_files[stem]) if stem in en_files else []
        jp_d = parsed_jp.get(stem, []) if stem in jp_files else []
        pairs = align_scenes(en_d, jp_d)
        if not pairs:
            continue
        unpaired = sum(1 for e, j in pairs if e is None or j is None)
        if unpaired:
            print(f'WARN {stem}: {unpaired} unpaired rows '
                  f'(EN={len(en_d)} JP={len(jp_d)})', file=sys.stderr)
        rownum = 1
        first = len(rows)
        for en_t, jp_t in pairs:
            en_scene, en_chr, en_lines, en_voice, en_override = (
                en_t if en_t else (0, None, [], None, '')
            )
            jp_scene, jp_chr, jp_lines, jp_voice, jp_override = (
                jp_t if jp_t else (0, None, [], None, '')
            )
            scene = jp_scene if jp_t else en_scene
            chr_id = jp_chr if jp_chr is not None else en_chr
            vid = jp_voice or en_voice

            if (en_t or jp_t)[1] == MENU_CHR:
                rows.append(choice_row(stem, scene, rownum,
                                       en_lines if en_t else [], jp_lines if jp_t else [])
                            + [None, None, None])
                rownum += 1
                continue

            eng_chr = speaker(en_chr if en_t else chr_id, en_override,
                              en_tname, 'name', voice_id=vid)
            jpn_chr = speaker(jp_chr if jp_t else chr_id, jp_override,
                              jp_tname, 'name', voice_id=vid)

            pfile, tier = portrait(chr_id, voice_id=vid,
                                   override_en=en_override,
                                   override_jp=jp_override)
            pc_icon = pc_icon_html(pfile, tier)

            jp_html = clean_text(jp_lines, '<br/>')
            vfile = tvoice.get(vid) if vid is not None else None
            if vfile and jp_html:
                jp_html = voice_wrap(jp_html, vfile)

            rows.append([
                str(GAME_ID), stem, str(scene), str(rownum),
                eng_chr,
                clean_text(en_lines, ' '),
                clean_text(en_lines, '<br/>'),
                jpn_chr,
                clean_text(jp_lines, ' '),
                jp_html,
                '', pc_icon, None, None, None,
            ])
            rownum += 1
        assert len(rows) - first == len(pairs)
        t, dis = branch_tags([(r, e, j) for r, (e, j) in zip(rows[first:], pairs)],
                             menu_answer, branch_display)
        branch_stats['rows tagged'] += t
        branch_stats['EN/JP disagreements'] += dis

    # Active voice: one exchange per scene, after the scripts. A single
    # speaker is named by chr_id, or -- for the anonymous ids and ids t_name
    # doesn't know (bosses) -- by the voice clip's actor prefix, as the
    # scripts do. Lines several speakers say together ('Yeah!') get the
    # scripts' joint-speaker form, 'A & B'.
    rownum = 1
    for scene, exchange in enumerate(active_voice_exchanges(), start=1):
        for (_, chr_ids, vid, en_text), (_, _, _, jp_text) in exchange:
            if len(chr_ids) == 1:
                cid = chr_ids[0]
                if cid in ANONYMOUS_CHR_IDS or not (cid in en_tname or cid in chr_alias):
                    cid = None
                eng_chr = speaker(cid, '', en_tname, 'name', voice_id=vid)
                jpn_chr = speaker(cid, '', jp_tname, 'name', voice_id=vid)
                pc_icon = pc_icon_html(*portrait(cid, voice_id=vid))
            else:
                eng_chr = ' & '.join(n for n in (speaker(c, '', en_tname, 'name') for c in chr_ids) if n)
                jpn_chr = '＆'.join(n for n in (speaker(c, '', jp_tname, 'name') for c in chr_ids) if n)
                pc_icon = ''
            en_lines = active_voice_lines(en_text)
            jp_lines = active_voice_lines(jp_text)
            jp_html = clean_text(jp_lines, '<br/>')
            vfile = tvoice.get(vid) if vid is not None else None
            if vfile and jp_html:
                jp_html = voice_wrap(jp_html, vfile)
            rows.append([
                str(GAME_ID), ACTIVE_VOICE_FNAME, str(scene), str(rownum),
                eng_chr,
                clean_text(en_lines, ' '),
                clean_text(en_lines, '<br/>'),
                jpn_chr,
                clean_text(jp_lines, ' '),
                jp_html,
                '', pc_icon, None, None, None,
            ])
            rownum += 1
    print(f'active voice  rows={rownum - 1}')

    with open(OUTPUT, 'w', encoding='utf-8') as f:
        f.write(f'delete from script where game_id = {GAME_ID};\n')
        for row in rows:
            f.write(
                'insert into script (game_id, fname, scene, row, eng_chr_name, eng_search_text, '
                'eng_html_text, jpn_chr_name, jpn_search_text, jpn_html_text, op_name, pc_icon_html, '
                'branch_key, eng_branch_text, jpn_branch_text) values\n'
            )
            f.write('(%s);\n' % ','.join('null' if c is None else "'%s'" % sql_escape(c) for c in row))

    print('branches: ' + ', '.join(f'{k} {v}' for k, v in branch_stats.items()))

    print(f'TOTAL = {len(rows)}')


if __name__ == '__main__':
    main()
