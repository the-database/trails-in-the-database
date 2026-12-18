"""Extract Ys I Chronicles (game 1) dialogue into ys1.sql.

English is the Steam "Ys I & II Chronicles+" (2013), Japanese the Japanese
Windows "Ys I&II Chronicles" (2009); the Steam release has no Japanese.
`YS1_DATA` (default ~/Documents/programming/Falcom/data/ys1) holds:

  en/scena.dat    etc/scena.dat from the Steam data_ys1 archive (unpacked
                  with Kyuuhachi's nani.py, see README.md)
  en/ys1plus.exe  the Steam game program
  jp/ys1data.dat  the Japanese disc's YsC/ys1data.dat
  jp/ys1c.exe     the Japanese disc's YsC/ys1c.exe

ys1data.dat is a u32 count, that many u32 sizes and the files back to back,
with no names; one of them is the Japanese scena.dat.

scena.dat holds every string of the game: a u32 count, the u32 size of the
text, a u32 length per string id (0xFFFFFFFF for an unused id) and the
strings (cp932, NUL-terminated, each byte XORed with 0xA5) one after
another.
Ids 0-210 are items, their descriptions and the name list; the rest is
dialogue, in conversations (runs of ids between unused or empty ones) ordered
by area and character. The Japanese has the same conversations in the same
order and, but for one list of item-use reactions with two more lines, the
same number of lines in each, so the two are paired conversation by
conversation.

Events are compiled into the game program. It has a table of 40-byte records
indexed by string id: a type, the speaker (a string id from the name list, 0
for narration and menus), the next string id and the record's own id. The
table is found by looking for records whose own id follows the previous
one's. Both programs give the same speaker for every paired line.

A choice is its question (a line whose next string id is 0) and then its
answers: lines with no speaker whose next ids are their branches, not the
line after them (the last may be 0, as "Leave" often is). One menu has no
question: the line before it points at an empty record. The question is a
row as any other line; the answers are one row after it, with the speaker
CHOICE_NAMES and the answers listed (CHOICE_HTML).

Branches: the event table is a graph. A text record (type TEXT_RECORD) goes
on to its next id; the other records branch two ways (fields 1 and 2) on a
flag or a hook in the program. Each answer's path is followed from its next
id until it comes back to its own menu, to a line above it in the same
conversation or to an earlier menu's question. A line reached by some of a
menu's answers only (not all), and by no other menu, is that menu's branch.
The same menu is often repeated for later in the story (Jeba's "Which shall
I read?"); a line reached from several copies of one menu (the same question
and answers, the same ones of them) belongs to the nearest copy above it. A line some other
record leads to (a shared "not enough gold", a first-meeting introduction),
or that another menu's path goes back up to, can be reached without the
answer, so it and every line after it stay untagged. Then
branch_key is the Choice row and the answers' places in it ("3:0,2"; with
the menu's file in front, "1316_lisa/31:0", when the line is in another file,
as the tavern's people are), eng/jpn_branch_text their labels. English and Japanese are walked apart and
a line is tagged only when both agree. Lines a branch reaches only through a
hook in the program (Feena's menu) can't be followed and stay untagged.

Ids 212-322 are characters' reactions to an item being used near them; they
make one file, 0212_reactions. Ids 323-411 are system text (area and chapter
names, menu words, error messages; speaker 0) and are left out. From 2783
on, straight after the last conversation, is field text (signposts, locked
doors, using items), the file 2783_field_text.

Ys I has no script files. Here a "file" is a run of conversations led by the
same character (the one speaking most), named after the first string id and
the character ("0412_doctor_bludo"); narration-only conversations join the
file before them. Each file's place name is its character's name.

Portraits: the game shows no faces in dialogue, but its event pictures and
shops draw the main people and the shopkeepers, in two sets of art the player
picks from: Complete (2001), in pc_icon_html, and Chronicles (2009), in
evo_icon_html (the site's switch, as for Trails' Evolution faces). FACES
names who is who, by the speaker's English name (checked against the art and
the notebook's sprites); `ys-portraits.py ys1` crops the faces to
`itp/1/cp_<face>.webp` and `itp/1/ch_<face>.webp`. Run it first, in the same
directory: the columns name only the images it wrote. Everyone else (most of
the townsfolk) has no picture.

Text: `\\n` breaks lines; `#0N` (colors) and, in Japanese, `>N` and `<N`
(spacing) are dropped.

Writes ys1.sql, ys1-places.sql and ys1-game.sql to the current directory.
"""

import collections
import difflib
import os
import re
import struct
import sys
from pathlib import Path

GAME_ID = 1
GAME_ROW = ('Ys I Chronicles', 'Ys I Chronicles', 'イースI クロニクルズ')

ROOT = Path(os.environ.get('YS1_DATA', Path.home() / 'Documents' / 'programming' / 'Falcom' / 'data' / 'ys1'))
EN_SCENA, EN_EXE = ROOT / 'en' / 'scena.dat', ROOT / 'en' / 'ys1plus.exe'
JP_ARCHIVE, JP_EXE = ROOT / 'jp' / 'ys1data.dat', ROOT / 'jp' / 'ys1c.exe'
ENC = 'cp932'
KEY = 0xA5
UNUSED = 0xFFFFFFFF

FIRST_DIALOGUE_ID = 212          # after the name list and its '****' end marker
STORY_START = 412                # English id of the first conversation ("Ah, good. You're awake.")
REACTIONS = ('0212_reactions', 'Reactions', '反応')
FIELD_START = 2783               # English id where the field text starts, inside Dark Fact's run
FIELD = ('2783_field_text', 'Signs, doors and items', '看板・扉・アイテム')
RECORD = 0x28                    # event record size
REC_SPEAKER, REC_NEXT, REC_ID = 1, 2, 3
NARRATION = 0
TEXT_RECORD = 256                # record type of a line; others branch (fields 1, 2)
CHOICE_NAMES = ('Choice', '選択肢')
CHOICE_HTML = '<div class="choices">{}</div>'

CODE_RE = re.compile(r'#0\d|[<>]\d')
WHITESPACE_RE = re.compile(r'\s+')
DROP_RE = re.compile(r'^Line cut from PC88 version$')
PORTRAIT_DIR = Path('itp') / str(GAME_ID)
PORTRAIT_HTML = '<img class="itp-ys" width="160" height="160" src="itp/{game}/{name}.webp?v=2"/>'
# Speaker (English name) -> face, in both sets. Event pictures: Reah (hooded, with her
# harmonica), Sara, Feena, Dogi, Luta Gemma, Raba and Dark Fact. Shops: each
# keeper's shop (Rosetty's Weaponry, Dios' Armory, Klaus' Clinic, Pim's Pawn,
# the Mayor's Home, Jeba's Home, the Thieves' Den, the Militia HQ, Bludo's
# Clinic).
FACES = {
    'Reah': 'ev_000',
    'Sara': 'ev_010',
    'Feena': 'ev_030',
    'Dogi': 'ev_041',
    'Luta Gemma': 'ev_051',
    'Raba': 'ev_060',
    'Dark Fact': 'ev_090',
    'Rosetty': 'shop_000',
    'Dios': 'shop_010',
    'Lisa': 'shop_040',
    'Pim': 'shop_060',
    'Mayor Robels': 'shop_070',
    'Jeba': 'shop_080',
    'Goban': 'shop_100',
    'Slaff': 'shop_110',
    'Ayla': 'shop_130a',
    'Doctor Bludo': 'shop_130b',
}
# The Japanese name list has Adol as アドルさん (how others address him).
JP_NAME_FIXES = {'アドルさん': 'アドル'}


# --- Strings ----------------------------------------------------------------

def parse_scena(data):
    """scena.dat (still XORed) -> {string id: text}, or None if it isn't one."""
    if len(data) < 8:
        return None
    n, total = struct.unpack_from('<II', data, 0)
    if not 0 < n < 0x10000 or 8 + 4 * n + total != len(data):
        return None
    lengths = struct.unpack_from(f'<{n}I', data, 8)
    pos, out = 8 + 4 * n, {}
    for i, length in enumerate(lengths):
        if length == UNUSED:
            continue
        text = bytes(b ^ KEY for b in data[pos:pos + length])
        out[i] = text.split(b'\0')[0].decode(ENC, 'replace')
        pos += length
    return out if pos == len(data) else None


def jp_scena():
    """The Japanese scena.dat: the entry of ys1data.dat that parses as one."""
    data = JP_ARCHIVE.read_bytes()
    n, = struct.unpack_from('<I', data, 0)
    sizes = struct.unpack_from(f'<{n}I', data, 4)
    pos = 4 + 4 * n
    for size in sizes:
        strings = parse_scena(data[pos:pos + size])
        if strings:
            return strings
        pos += size
    raise SystemExit(f'{JP_ARCHIVE}: no scena.dat entry')


# --- Event table ------------------------------------------------------------

def table_base(data):
    """Offset of event record 0 in the program."""
    bases = collections.Counter()
    for pos in range(0, len(data) - 2 * RECORD, 4):
        a = struct.unpack_from('<I', data, pos + 4 * REC_ID)[0]
        if 200 < a < 0x10000 and struct.unpack_from('<I', data, pos + RECORD + 4 * REC_ID)[0] == a + 1:
            bases[pos - a * RECORD] += 1
    return bases.most_common(1)[0][0]


def event_records(exe):
    """{record id: the record's ten u32 fields}, every record of the table."""
    data = exe.read_bytes()
    base = table_base(data)
    out, i = {}, 0
    while base + (i + 1) * RECORD <= len(data):
        rec = struct.unpack_from('<10I', data, base + i * RECORD)
        if rec[REC_ID] != i and i > FIRST_DIALOGUE_ID:
            break
        out[i] = rec
        i += 1
    return out


def event_table(exe, ids):
    """{string id: (speaker string id, next string id)} from the program's
    event table."""
    data = exe.read_bytes()
    base = table_base(data)
    out = {}
    for i in ids:
        rec = struct.unpack_from('<10I', data, base + i * RECORD)
        if rec[REC_ID] != i:
            raise SystemExit(f'{exe}: no event record for string {i}')
        out[i] = rec[REC_SPEAKER], rec[REC_NEXT]
    return out


def menu_answers(table, strings):
    """{answer id: its menu's first answer id}."""
    out = {}
    for i in sorted(table):
        if i in out or i - 1 not in table or table[i - 1][1] != 0:
            continue
        k = i
        while k in table and strings.get(k) and table[k][0] == NARRATION and table[k][1] != k + 1:
            out[k] = i
            k += 1
            if table[k - 1][1] == 0:
                break
        if k - i == 1 and table[i][1] == 0:
            del out[i]          # a lone narration line ending a scene, not a menu
    # A menu with no question: the line before points at an empty record, and
    # two or more answers follow it.
    for i in sorted(table):
        if i in out or i + 1 in out or i - 1 in table or table.get(i - 2, (0, 0))[1] != i - 1:
            continue
        run = []
        k = i
        while k in table and strings.get(k) and table[k][0] == NARRATION and table[k][1] != k + 1:
            run.append(k)
            k += 1
        if len(run) >= 2:
            out.update((x, i) for x in run)
    return out


def branch_tags(records, strings, menus, runs):
    """{line id: (menu's first answer id, frozenset of answer ids)} for lines
    that only some answers of one menu reach."""
    groups = collections.defaultdict(list)
    for a, first in menus.items():
        groups[first].append(a)
    run_of = {i: n for n, run in enumerate(runs) for i in run}
    questions = {first - 1 for first in groups}

    def successors(k):
        rec = records[k]
        if rec[0] == TEXT_RECORD:
            return [rec[REC_NEXT]] if rec[REC_NEXT] else []
        return [x for x in (rec[1], rec[2]) if x]

    claims = collections.defaultdict(set)
    walked, loops = {}, []
    for first, answers in groups.items():
        stop = set(answers) | {first - 1}
        for a in answers:
            seen = walked[a] = set()
            todo = [records[a][REC_NEXT]] if records[a][REC_NEXT] else []
            while todo:
                k = todo.pop()
                if k in stop or k in seen or k not in records:
                    continue
                if k < first and run_of.get(k) == run_of.get(first) or k in questions and k < first:
                    loops.append(k)     # back above the menu, or to an earlier menu
                    continue
                seen.add(k)
                if records[k][0] == TEXT_RECORD and strings.get(k) and k not in menus:
                    claims[k].add((first, a))
                todo.extend(successors(k))
    labels = {first: (strings.get(first - 1), tuple(strings[a] for a in answers))
              for first, answers in groups.items()}
    out = {}
    for k, c in claims.items():
        per_menu = collections.defaultdict(set)
        for first, a in c:
            per_menu[first].add(groups[first].index(a))
        if len({(labels[f], frozenset(p)) for f, p in per_menu.items()}) != 1:
            continue                # reached from different menus
        above = [f for f in per_menu if f < k]
        if not above:
            continue
        first = max(above)          # the nearest copy above the line
        places = per_menu[first]
        if len(places) < len(groups[first]):
            out[k] = (first, frozenset(groups[first][p] for p in places))
    # Lines another record leads to, and all after them, are reached without the answer.
    preds = collections.defaultdict(set)
    for k in records:
        for x in successors(k):
            preds[x].add(k)
    todo = list(loops)
    for k in out:
        answers = {a for _, a in claims[k]}
        if preds[k] - answers - set().union(*(walked[a] for a in answers)):
            todo.append(k)
    reached = set()
    while todo:
        k = todo.pop()
        if k not in reached and k in records:
            reached.add(k)
            todo.extend(successors(k))
    return {k: tag for k, tag in out.items() if k not in reached}


# --- Pairing ----------------------------------------------------------------

def conversations(strings):
    """Runs of consecutive dialogue ids with text."""
    out, cur = [], []
    for i in range(FIRST_DIALOGUE_ID, max(strings) + 2):
        if strings.get(i):
            cur.append(i)
        elif cur:
            out.append(cur)
            cur = []
    return out


def pair(en_runs, jp_runs, en_spk, jp_spk):
    """[(en run, jp run, [(en id|None, jp id|None)])], aligned by run length
    and, inside runs of different lengths, by speaker."""
    out = []
    sm = difflib.SequenceMatcher(None, [len(r) for r in en_runs], [len(r) for r in jp_runs],
                                 autojunk=False)
    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        if tag == 'equal' or (tag == 'replace' and i2 - i1 == j2 - j1):
            for e, j in zip(en_runs[i1:i2], jp_runs[j1:j2]):
                if len(e) == len(j):
                    out.append((e, j, list(zip(e, j))))
                    continue
                lines = []
                inner = difflib.SequenceMatcher(None, [en_spk[x] for x in e], [jp_spk[x] for x in j],
                                                autojunk=False)
                for t, a1, a2, b1, b2 in inner.get_opcodes():
                    if t == 'equal' or (t == 'replace' and a2 - a1 == b2 - b1):
                        lines += list(zip(e[a1:a2], j[b1:b2]))
                    else:
                        lines += [(x, None) for x in e[a1:a2]] + [(None, x) for x in j[b1:b2]]
                out.append((e, j, lines))
        else:
            out += [(e, [], [(x, None) for x in e]) for e in en_runs[i1:i2]]
            out += [([], j, [(None, x) for x in j]) for j in jp_runs[j1:j2]]
    return out


# --- Output -----------------------------------------------------------------

def clean_lines(text):
    lines = [line.strip(' 　') for line in CODE_RE.sub('', text).split('\n')]
    return [line for line in lines if line]


def render(lines, html):
    return '<br/>'.join(lines) if html else WHITESPACE_RE.sub(' ', ' '.join(lines)).strip()


def slug(name):
    return re.sub(r'[^a-z0-9]+', '_', name.lower()).strip('_')


def sql(s):
    return "'" + str(s).replace("'", "''") + "'"


def main():
    err = sys.stderr
    en = parse_scena(EN_SCENA.read_bytes())
    if not en:
        raise SystemExit(f'{EN_SCENA}: not a scena.dat')
    jp = jp_scena()
    en_runs, jp_runs = conversations(en), conversations(jp)
    en_table = event_table(EN_EXE, [i for r in en_runs for i in r])
    jp_table = event_table(JP_EXE, [i for r in jp_runs for i in r])
    en_spk = {i: spk for i, (spk, _) in en_table.items()}
    jp_spk = {i: spk for i, (spk, _) in jp_table.items()}
    en_menu, jp_menu = menu_answers(en_table, en), menu_answers(jp_table, jp)
    en_tags = branch_tags(event_records(EN_EXE), en, en_menu, en_runs)
    jp_tags = branch_tags(event_records(JP_EXE), jp, jp_menu, jp_runs)
    jp_to_en = {}
    for _, _, lines in pair(en_runs, jp_runs, en_spk, jp_spk):
        jp_to_en.update((j, e) for e, j in lines if e is not None and j is not None)

    def tag_of(e, j):
        """(menu's first English answer id, frozenset of English answer ids)
        when English and Japanese agree, else None."""
        te = en_tags.get(e) if e is not None else None
        tj = jp_tags.get(j) if j is not None else None
        if tj is not None:
            ids = [jp_to_en.get(x) for x in (tj[0], *tj[1])]
            tj = None if None in ids else (ids[0], frozenset(ids[1:]))
            if tj is None:
                stats['branch disagreements'] += 1
                return None
        if e is not None and j is not None and te != tj:
            stats['branch disagreements'] += 1
            return None
        return te if e is not None else tj

    def name(spk, lang):
        if spk == NARRATION:
            return ''
        return en.get(spk, '') if lang == 'en' else JP_NAME_FIXES.get(jp.get(spk, ''), jp.get(spk, ''))

    if not PORTRAIT_DIR.is_dir():
        print(f'no {PORTRAIT_DIR}: run ys-portraits.py ys1 here first for portraits', file=err)

    def portrait(spk, art):
        """The <img> of the speaker's face in one set ('cp' Complete, 'ch'
        Chronicles), or ''."""
        face = FACES.get(name(spk, 'en'))
        if face and (PORTRAIT_DIR / f'{art}_{face}.webp').exists():
            return PORTRAIT_HTML.format(game=GAME_ID, name=f'{art}_{face}')
        return ''

    stats = collections.Counter()
    files = []   # [fname, lead speaker, [(e, j)]]
    segments = []
    for e_run, j_run, lines in pair(en_runs, jp_runs, en_spk, jp_spk):
        cut = next((k for k, (e, _) in enumerate(lines) if e is not None and e >= FIELD_START), None)
        if cut:
            segments += [(e_run, j_run, lines[:cut]), (None, None, lines[cut:])]
        else:
            segments.append((e_run, j_run, lines))
    for e_run, j_run, lines in segments:
        if e_run is None and j_run is None:
            files.append([FIELD[0], FIELD, lines])
            continue
        if e_run and e_run[0] < STORY_START:
            # Reactions to an item, one character each, then system text.
            kept = [(e, j) for e, j in lines
                    if (en_spk[e] if e is not None else jp_spk[j]) != NARRATION]
            stats['system strings'] += len(lines) - len(kept)
            if files and files[-1][0] == REACTIONS[0]:
                files[-1][2] += kept
            else:
                files.append([REACTIONS[0], REACTIONS, kept])
            continue
        spk = en_spk if e_run else jp_spk
        talkers = collections.Counter(spk[x] for x in (e_run or j_run) if spk[x] != NARRATION)
        lead = talkers.most_common(1)[0][0] if talkers else None
        if files and (lead is None or lead == files[-1][1]):
            files[-1][2] += lines
            continue
        first = (e_run or j_run)[0]
        files.append([f'{first:04d}_{slug(name(lead, "en") or "narration")}', lead, list(lines)])

    def menu_of(e, j):
        if e is not None and e in en_menu:
            return 'en', en_menu[e]
        if j is not None and j in jp_menu:
            return 'jp', jp_menu[j]
        return None

    shown = {}   # menu's first English answer id -> (fname, Choice row, answers' ids, labels)

    def choice_row(fname, row, answers):
        en_ans = [render(clean_lines(en[e]), False) for e, _ in answers if e is not None]
        jp_ans = [render(clean_lines(jp[j]), False) for _, j in answers if j is not None]
        stats['menus'] += 1
        stats['answers'] += len(answers)
        if all(e is not None and j is not None for e, j in answers):
            shown[answers[0][0]] = (fname, row, [e for e, _ in answers], en_ans, jp_ans)
        return (GAME_ID, fname, 1, row, CHOICE_NAMES[0], ' / '.join(en_ans),
                CHOICE_HTML.format(''.join(f'<div>{x}</div>' for x in en_ans)), CHOICE_NAMES[1],
                ' / '.join(jp_ans), CHOICE_HTML.format(''.join(f'<div>{x}</div>' for x in jp_ans)),
                '', '', '')

    rows, places, row_tags = [], {}, []
    for fname, lead, lines in files:
        row = 0
        menu, answers = None, []
        for e, j in lines + [(None, None)]:
            found = menu_of(e, j)
            if answers and found != menu:
                row += 1
                rows.append(choice_row(fname, row, answers))
                row_tags.append(None)
                answers = []
            if found is not None:
                menu = found
                answers.append((e, j))
                continue
            if e is None and j is None:
                continue
            en_lines = clean_lines(en[e]) if e is not None else []
            jp_lines = clean_lines(jp[j]) if j is not None else []
            if en_lines and DROP_RE.match(' '.join(en_lines)):
                stats['dropped'] += 1
                continue
            if not en_lines and not jp_lines:
                continue
            if e is not None and j is not None and en_spk[e] != jp_spk[j]:
                stats['speaker mismatch'] += 1
            if e is None or j is None:
                stats['one-language rows'] += 1
            spk = en_spk[e] if e is not None else jp_spk[j]
            row += 1
            rows.append((GAME_ID, fname, 1, row, name(spk, 'en'), render(en_lines, False),
                         render(en_lines, True), name(spk, 'ja'), render(jp_lines, False),
                         render(jp_lines, True), '', portrait(spk, 'cp'), portrait(spk, 'ch')))
            tag = tag_of(e, j)
            row_tags.append((fname, *tag) if tag else None)
            stats['Complete portraits'] += bool(rows[-1][-2])
            stats['Chronicles portraits'] += bool(rows[-1][-1])
        if row:
            stats['files'] += 1
            if lead in (REACTIONS, FIELD):
                places[fname] = lead[1:]
            elif lead is not None:
                places[fname] = (name(lead, 'en'), name(lead, 'ja'))

    # Branch columns: the Choice row (and its file, if not the row's) and the answers' places.
    tagged = []
    for r, tag in zip(rows, row_tags):
        branch = (None, None, None)
        if tag:
            fname, first, answers = tag
            menu = shown.get(first)
            if menu:
                menu_file, choice, ids, en_ans, jp_ans = menu
                idx = sorted(ids.index(a) for a in answers)
                where = '' if menu_file == fname else menu_file + '/'
                branch = (f'{where}{choice}:{",".join(map(str, idx))}', ' / '.join(en_ans[i] for i in idx),
                          ' / '.join(jp_ans[i] for i in idx))
                stats['branch rows'] += 1
                stats['branch rows whose menu is in another file'] += bool(where)
            else:
                stats['branch rows whose menu has a one-language answer'] += 1
        tagged.append(r + branch)
    rows = tagged

    cols = ('game_id, fname, scene, row, eng_chr_name, eng_search_text, eng_html_text, '
            'jpn_chr_name, jpn_search_text, jpn_html_text, op_name, pc_icon_html, evo_icon_html, '
            'branch_key, eng_branch_text, jpn_branch_text')

    def value(v):
        return 'null' if v is None else sql(v)

    out = [f'delete from script where game_id = {GAME_ID};\n']
    for r in rows:
        stats['no English'] += not r[5]
        stats['no Japanese'] += not r[8]
        stats['no speaker'] += not r[4]
        stats['leftover markup'] += bool(re.search(r'#\d|[<>]\d|\\n', r[5] + r[8]))
        out.append(f'insert into script ({cols}) values\n({",".join(value(v) for v in r)});\n')
    Path('ys1.sql').write_text(''.join(out), encoding='utf-8')
    place_sql = [f'delete from file where game_id = {GAME_ID};\n']
    for fname, (eng, jpn) in sorted(places.items()):
        place_sql.append('insert into file (game_id, fname, place_name_eng, place_name_jpn) values\n'
                         f'({sql(GAME_ID)},{sql(fname)},{sql(eng)},{sql(jpn)});\n')
    Path('ys1-places.sql').write_text(''.join(place_sql), encoding='utf-8')
    Path('ys1-game.sql').write_text(
        'insert into game (id, title_eng, title_jpn_roman, title_jpn) values\n'
        f'({sql(GAME_ID)},{",".join(sql(v) for v in GAME_ROW)})\n'
        'on conflict (id) do update set\n'
        '  title_eng = excluded.title_eng,\n'
        '  title_jpn_roman = excluded.title_jpn_roman,\n'
        '  title_jpn = excluded.title_jpn;\n', encoding='utf-8')

    print(f'{len(en_runs)} English and {len(jp_runs)} Japanese conversations; '
          f'{len(rows)} rows in {stats["files"]} files; {len(places)} place rows', file=err)
    print(f'rows with no English: {stats["no English"]}; with no Japanese: {stats["no Japanese"]} '
          f'(one-language rows: {stats["one-language rows"]}); with no speaker: {stats["no speaker"]}; '
          f'speaker mismatches: {stats["speaker mismatch"]}; leftover markup: {stats["leftover markup"]}; '
          f'dropped: {stats["dropped"]}; system strings left out: {stats["system strings"]}', file=err)
    print(f'rows with a portrait: {stats["Complete portraits"]} Complete, '
          f'{stats["Chronicles portraits"]} Chronicles', file=err)
    print(f'choices: {stats["menus"]} menus, {stats["answers"]} answers', file=err)
    print(f'branches: {stats["branch rows"]} rows tagged; {stats["branch disagreements"]} English/Japanese '
          f'disagreements; {stats["branch rows whose menu is in another file"]} of them in another file than '
          f'their menu; {stats["branch rows whose menu has a one-language answer"]} left untagged as their menu '
          'has a one-language answer',
          file=err)


if __name__ == '__main__':
    sys.stdout.reconfigure(encoding='utf-8')
    sys.stderr.reconfigure(encoding='utf-8')
    main()
