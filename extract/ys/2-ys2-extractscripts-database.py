"""Extract Ys II Chronicles (game 2) dialogue into ys2.sql.

English is the Steam "Ys I & II Chronicles+" (2013), Japanese the Japanese
Windows "Ys I&II Chronicles" (2009); the Steam release has no Japanese.
`YS2_DATA` (default ~/Documents/programming/Falcom/data/ys2) holds:

  en/ys2_libre.ys2  the Steam release/ys2_libre.ys2
  en/ys2plus.exe    the Steam game program
  jp/libre.ys2      the Japanese disc's YsC/DATA2/libre.ys2

libre.ys2 is all of the game's text and event scripts. It is scrambled: a
u32 seed and a u32 length, then that many bytes, from each of which the top
16 bits of seed = seed * 0x3D09 (mod 2^32) are subtracted. The result starts
"ASN" and has six sections; the u32 at 0xC + 4k is section k's offset (from
8). A section is a u16 kind, a u16 count, a u32 size, count u32 offsets and
the entries. Section 1 is the event bytecode (one entry per script),
section 5 the text records.

A text record is a u16 length, a u16 flag word, then u16 fields for some
flags (0x4000, 0x8000, 0x2000, in that order; 0x1000 adds two) and the text,
NUL-terminated. English is cp932 (all ASCII but for ♪). Japanese packs its
text: half-width katakana stand for hiragana (with ﾞ and ﾟ for voiced
sounds), and bytes 0x01-0x1F for the characters in CONTROL_CHARS (a table in
the Japanese program); 0x0A is a line break. Records 14-114 are character
names, 115-336 menus, profiles and the bestiary, then dialogue; 3018-3157 in
English are an untranslated developers' menu and are left out.

A line is shown by bytecode opcode 0x8D: a u16 actor and a u16 record. The
actor's name is a record number in a table of 16-byte entries in the game
program (the u16 at +2), found through the instruction in the 0x8D handler
that reads it. Actor 0 is narration; villagers and monsters have no name.

A record's 0x4000 field names its next page, which is stored before it
(4205 "Adol, where've you been?" -> 4204 -> 4203), so the call names the
first page and the rest take its speaker and follow it. A choice is its
answers (flag 0x2000), usually last first, then the question; it is shown
question first. Opcode 0x8E shows it: a byte n, a u16 actor, then n - 1 u16
records, the question and the answers in the order the menu lists them (the
password gate asks one question three times, with the words in a new order
each time). The question is a row as any other line; a menu's answers are
one row after it, with the speaker CHOICE_NAMES and the answers listed
(CHOICE_HTML). About 1,500 lines, mostly the gift and fire-magic reactions from
record 4200 on, are picked by the program, not by a call; runs of ten or more
go in "reactions" files with no speaker, shorter runs stay in their
conversation. Roo speech (#R#) is in the Roo runes, with 1 for a space; the
site sets it in them (ys-roo-font.py's ys2-roo.woff) and shows the letters
when it is clicked (ROO_HTML).

Branches: an answer's 0x2000 field is the script it runs. The lines that
script shows (and their later pages) follow that answer, when no other
script shows them and the script doesn't lead back (through its own menus'
answers) to the menu's script. A line some of a menu's answers lead to, not
all, is tagged with that menu's Choice row and those answers' places in it
("3:0,2", branch_key) and their labels (eng/jpn_branch_text), when the
Choice row is above it in the same file; or, when the menu is not in the
line's file but in one earlier file (Lilia's lines after her mother's
"Speak to Lilia"), with that file's name in front ("0805_banoa/45:1"), and
of copies there, the last. A line several menus lead to is
tagged only when they ask the same question and it follows answers with the
same labels in each (the game repeats a menu, with answers added or dropped,
for later in the story; each copy's "Ys" runs the same script), with the
nearest such menu above it. English and Japanese are worked out apart and a line is
tagged only when they agree.

The two languages' message calls are in the same order, so they pair
records; the records between two such pairs are aligned by their headers,
and where those don't match a record gets a row in its language only (the
Japanese has 20 more lines).

Ys II has no script files. As for Ys I, a "file" is a run of conversations
(consecutive records shown by one script) led by the same character, named
after its first record and that character ("0874_banoa"); its place name is
the character's name.

Portraits: as in Ys I, the game shows no faces in dialogue; the shop scenes
draw the shopkeepers (and Lilia at home) and the event pictures the people
of the big scenes, in the two sets of art the player picks from: Complete
(2001), in pc_icon_html, and Chronicles (2009), in evo_icon_html (the site's
switch). FACES names who is who, by the speaker's English name (shops checked
against the art, the notebook's sprites and what each sells; event pictures
against who speaks while the script's opcode 0x6A shows them);
`ys-portraits.py ys2` crops the faces to `itp/2/cp_<face>.webp` and
`itp/2/ch_<face>.webp`. Run it first, in the same directory: the columns
name only the images it wrote. Everyone else has no picture.

Writes ys2.sql, ys2-places.sql and ys2-game.sql to the current directory.
"""

import collections
import difflib
import os
import re
import struct
import sys
import unicodedata
from pathlib import Path

GAME_ID = 2
GAME_ROW = ('Ys II Chronicles', 'Ys II Chronicles', 'イースII クロニクルズ')

ROOT = Path(os.environ.get('YS2_DATA', Path.home() / 'Documents' / 'programming' / 'Falcom' / 'data' / 'ys2'))
EN_LIBRE, EN_EXE, JP_LIBRE = ROOT / 'en' / 'ys2_libre.ys2', ROOT / 'en' / 'ys2plus.exe', ROOT / 'jp' / 'libre.ys2'
ENC = 'cp932'

SEED_MUL = 0x3D09
SCRIPTS, TEXTS = 1, 5
MSG_OP = 0x8D
MENU_OP = 0x8E
CHOICE_NAMES = ('Choice', '選択肢')
CHOICE_HTML = '<div class="choices">{}</div>'
FLAG_LINK, FLAG_CHOICE, FLAG_ID, FLAG_POS = 0x4000, 0x8000, 0x2000, 0x1000
NAME_FIRST, NAME_LAST = 14, 114
FIRST_DIALOGUE = 337
DEBUG_EN = range(3018, 3158)
NARRATION = 0
ACTOR_ENTRY = 16
# In the 0x8D handler: shl ebp, 4; lea edx, [esp+10h]; movzx ecx, word [ebp + table + 2]
ACTOR_LOOKUP = re.compile(rb'\xc1\xe5\x04\x8d\x54\x24\x10\x0f\xb7\x8d(.{4})', re.S)
# Bytes 0x00-0x1F of the Japanese text, from a table at file offset 0xF77D8 of the
# Japanese ys2c.exe (0x0A, a line break, is ※ there).
CONTROL_CHARS = '　がじずぜぞだでど※\nばッ※アイラスマリルンダド…人魔物女神殿村'

# Roo speech: #R#...#R#, or closed by a lone # or the record's end.
ROO_RE = re.compile(r'#R#(.*?)(?:#R#|#|$)', re.S)
# Roo speech in the site's HTML: in the Roo runes until clicked (the game
# draws it in them; the player can't read it).
ROO_HTML = '<span class="roo roo-runes roo-ys2" role="button" tabindex="0" title="Roo speech: click to read">{}</span>'
ROO_START, ROO_END = '\x01', '\x02'
REACTIONS = ('reactions', 'Reactions', '反応')
REACTION_MIN = 10
CODE_RE = re.compile(r'#[A-Za-z]\d*#')
PORTRAIT_DIR = Path('itp') / str(GAME_ID)
PORTRAIT_HTML = '<img class="itp-ys" width="160" height="160" src="itp/{game}/{name}.webp?v=2"/>'
# Speaker (English name) -> face, in both sets: Lilia's home (Lilia, and her
# mother Banoa alone), Guido's arms, Jade's items, Dr. Flair's clinic (Nurse
# Sarina alone, then the doctor with her), Regg's well and Zalem's weapons.
FACES = {
    'Lilia': 'shop_000',
    'Banoa': 'shop_001',
    'Guido': 'shop_010',
    'Jade': 'shop_020',
    'Nurse Sarina': 'shop_030',
    'Flair Rall': 'shop_035',
    'Regg': 'shop_040',
    'Zalem': 'shop_050',
    'Tarf': 'event_tarf',
    'Gorto': 'event_gorto',
    'Keith': 'event_keith',
    'Maria': 'event_maria',
    'Goban': 'event_goban',
    'Luta Gemma': 'event_luta',
    'Dalles': 'event_dalles',
    'Feena': 'event_feena',
    'Reah': 'event_reah',
}
WHITESPACE_RE = re.compile(r'\s+')


# --- libre.ys2 --------------------------------------------------------------

def decrypt(path):
    data = bytearray(path.read_bytes())
    seed, n = struct.unpack_from('<II', data, 0)
    for i in range(n):
        seed = seed * SEED_MUL & 0xFFFFFFFF
        data[8 + i] = data[8 + i] - (seed >> 16) & 0xFF
    data = bytes(data[8:8 + n])
    if data[:3] != b'ASN':
        raise SystemExit(f'{path}: not a libre.ys2')
    return data


def section(data, k):
    """Section k's entries as byte strings."""
    pos = 8 + struct.unpack_from('<I', data, 0xC + 4 * k)[0]
    _, n, size = struct.unpack_from('<HHI', data, pos - 8)
    offsets = list(struct.unpack_from(f'<{n}I', data, pos)) + [size - 8 - 4 * n]
    base = pos + 4 * n
    return [data[base + offsets[i]:base + offsets[i + 1]] for i in range(n)]


def parse_record(rec):
    """(flag word, link field, raw text) of a text record."""
    if len(rec) < 4:
        return 0, 0, b''
    flags = struct.unpack_from('<H', rec, 2)[0]
    pos, link = 4, 0
    if flags & FLAG_LINK:
        link = struct.unpack_from('<H', rec, pos)[0]
        pos += 2
    pos += 2 * bool(flags & FLAG_CHOICE) + 2 * bool(flags & FLAG_ID) + 4 * bool(flags & FLAG_POS)
    return flags, link, rec[pos:].split(b'\0')[0]


def decode_jp(raw):
    out, i = [], 0
    while i < len(raw):
        c = raw[i]
        if c < 0x20:
            out.append(CONTROL_CHARS[c])
            i += 1
        elif 0x81 <= c <= 0x9F or 0xE0 <= c <= 0xFC:
            out.append(raw[i:i + 2].decode(ENC, 'replace'))
            i += 2
        elif 0xA1 <= c <= 0xDF:
            ch = unicodedata.normalize('NFKC', bytes([c]).decode(ENC))
            if c in (0xDE, 0xDF) and out:
                ch = unicodedata.normalize('NFC', out.pop() + ('゙' if c == 0xDE else '゚'))
            elif 'ァ' <= ch <= 'ン':
                ch = chr(ord(ch) - 0x60)
            out.append(ch)
            i += 1
        else:
            out.append(chr(c))
            i += 1
    return ''.join(out)


def message_calls(scripts, n_records):
    """[(script, actor, record)] for every 0x8D in the bytecode, in order."""
    out = []
    for s, code in enumerate(scripts):
        for m in re.finditer(rb'\x8d(..)(..)', code, re.S):
            actor, record = struct.unpack('<HH', m.group(1) + m.group(2))
            if actor < 0x400 and NAME_FIRST <= record < n_records:
                out.append((s, actor, record))
    return out


def menus(scripts, recs):
    """{answer record: (menu, position)} of every 0x8E menu: menu is (script,
    offset), position the answer's place in the list."""
    out = {}
    for s, code in enumerate(scripts):
        for m in re.finditer(bytes([MENU_OP]) + rb'([\x02-\x10])', code, re.S):
            n, p = m.group(1)[0], m.end()
            if p + 2 * n > len(code):
                continue
            ids = struct.unpack_from(f'<{n - 1}H', code, p + 2)
            if not all(FIRST_DIALOGUE <= x < len(recs) for x in ids):
                continue
            if not all(parse_record(recs[x])[0] & FLAG_ID for x in ids[1:]):
                continue
            for pos, x in enumerate(ids[1:]):
                out[x] = ((s, m.start()), pos)
    return out


def answer_script(rec):
    """The script an answer record runs (its 0x2000 field), or None."""
    flags = struct.unpack_from('<H', rec, 2)[0]
    if not flags & FLAG_ID:
        return None
    return struct.unpack_from('<H', rec, 4 + 2 * bool(flags & FLAG_LINK) + 2 * bool(flags & FLAG_CHOICE))[0] or None


def branch_claims(scripts, recs, menu_of, calls):
    """{record: {(menu's question, its answers in order): frozenset of the
    positions whose scripts show it}}, for records only answers' scripts show."""
    groups = collections.defaultdict(dict)
    for a, (menu, pos) in menu_of.items():
        groups[menu][pos] = a
    leads_to = collections.defaultdict(set)     # script -> scripts its menus' answers run
    for (s, _), answers in groups.items():
        leads_to[s].update(t for t in map(lambda a: answer_script(recs[a]), answers.values()) if t)

    def reaches(t, s):
        seen, todo = set(), [t]
        while todo:
            k = todo.pop()
            if k == s:
                return True
            if k not in seen:
                seen.add(k)
                todo.extend(leads_to[k])
        return False

    shown_by = collections.defaultdict(set)
    for s, _, r in calls:
        shown_by[r].add(s)
    by_script = collections.defaultdict(set)
    for r, ss in shown_by.items():
        for s in ss:
            by_script[s].add(r)
    claims = collections.defaultdict(lambda: collections.defaultdict(set))
    for (s, off), answers in groups.items():
        order = (struct.unpack_from('<H', scripts[s], off + 4)[0], tuple(answers[p] for p in sorted(answers)))
        for p, a in answers.items():
            t = answer_script(recs[a])
            if t is None or t >= len(scripts) or reaches(t, s):
                continue
            for r in by_script[t]:
                if shown_by[r] == {t}:
                    claims[r][order].add(p)
    return {r: {m: frozenset(p) for m, p in c.items()} for r, c in claims.items()}


def va_to_offset(data, va):
    pe = struct.unpack_from('<I', data, 0x3C)[0]
    n_sections, opt_size = struct.unpack_from('<H', data, pe + 6)[0], struct.unpack_from('<H', data, pe + 20)[0]
    rva = va - struct.unpack_from('<I', data, pe + 24 + 28)[0]
    for k in range(n_sections):
        vsize, vaddr, rsize, raw = struct.unpack_from('<4I', data, pe + 24 + opt_size + 40 * k + 8)
        if vaddr <= rva < vaddr + max(vsize, rsize):
            return raw + rva - vaddr
    raise ValueError(hex(va))


def actor_names(exe):
    """{actor: name record} from the table opcode 0x8D reads names from."""
    data = exe.read_bytes()
    m = ACTOR_LOOKUP.search(data)
    if not m:
        raise SystemExit(f'{exe}: no actor table')
    base = va_to_offset(data, struct.unpack('<I', m.group(1))[0] - 2)
    out, empty, a = {}, 0, 1
    while empty < 32:
        rec = struct.unpack_from('<H', data, base + ACTOR_ENTRY * a + 2)[0]
        if NAME_FIRST <= rec <= NAME_LAST:
            out[a], empty = rec, 0
        else:
            empty += 1
        a += 1
    return out


# --- Pairing ----------------------------------------------------------------

def signature(i, rec):
    flags, link, _ = parse_record(rec)
    return flags, (link - i) if link and abs(link - i) < 5 else bool(link)


def pair(en_recs, jp_recs, en_calls, jp_calls):
    """[(en record|None, jp record|None)] in English order."""
    sm = difflib.SequenceMatcher(None, [a for _, a, _ in en_calls], [a for _, a, _ in jp_calls],
                                 autojunk=False)
    anchors = {}
    for b in sm.get_matching_blocks():
        for k in range(b.size):
            anchors.setdefault(en_calls[b.a + k][2], jp_calls[b.b + k][2])
    # Keep anchors that increase in both languages.
    chain, last_j = [(-1, -1)], -1
    for e in sorted(anchors):
        j = anchors[e]
        if j > last_j:
            chain.append((e, j))
            last_j = j
    chain.append((len(en_recs), len(jp_recs)))
    out = []
    for (e0, j0), (e1, j1) in zip(chain, chain[1:]):
        es, js = list(range(e0 + 1, e1)), list(range(j0 + 1, j1))
        if len(es) == len(js):
            out += list(zip(es, js))
        else:
            inner = difflib.SequenceMatcher(None, [signature(i, en_recs[i]) for i in es],
                                            [signature(i, jp_recs[i]) for i in js], autojunk=False)
            for t, a1, a2, b1, b2 in inner.get_opcodes():
                if t == 'equal' or (t == 'replace' and a2 - a1 == b2 - b1):
                    out += list(zip(es[a1:a2], js[b1:b2]))
                else:
                    out += [(x, None) for x in es[a1:a2]] + [(None, x) for x in js[b1:b2]]
        if e1 < len(en_recs):
            out.append((e1, j1))
    return out


def chains(recs):
    """{record: (first page, position)}: a record's link field names its next page."""
    nxt = {}
    for i, rec in enumerate(recs):
        link = parse_record(rec)[1]
        if link and link != i:
            nxt[i] = link
    linked_to = set(nxt.values())
    out = {}
    for i in range(len(recs)):
        if i in linked_to:
            continue
        k, pos = i, 0
        while k is not None and k not in out:
            out[k] = (i, pos)
            pos += 1
            k = nxt.get(k)
    return out


# --- Output -----------------------------------------------------------------

def clean_lines(text):
    # Roo speech is in a Roo font, with 1 for a space and 2 for an apostrophe;
    # each of its lines is marked (ROO_START/ROO_END) for render.
    def roo(m):
        words = m.group(1).replace('1', ' ').replace('2', "'")
        return '\n'.join(ROO_START + line.strip(' 　') + ROO_END for line in words.split('\n'))
    text = ROO_RE.sub(roo, text)
    lines = [line.strip(' 　') for line in CODE_RE.sub('', text).split('\n')]
    return [line for line in lines if line.strip(ROO_START + ROO_END)]


def render(lines, html):
    if html:
        return re.sub(f'{ROO_START}(.*?){ROO_END}', lambda m: ROO_HTML.format(m.group(1)), '<br/>'.join(lines))
    text = ' '.join(lines).replace(ROO_START, '').replace(ROO_END, '')
    return WHITESPACE_RE.sub(' ', text).strip()


def slug(name):
    return re.sub(r'[^a-z0-9]+', '_', name.lower()).strip('_')


def sql(s):
    return "'" + str(s).replace("'", "''") + "'"


def main():
    err = sys.stderr
    en_data, jp_data = decrypt(EN_LIBRE), decrypt(JP_LIBRE)
    en_recs, jp_recs = section(en_data, TEXTS), section(jp_data, TEXTS)
    en_scripts, jp_scripts = section(en_data, SCRIPTS), section(jp_data, SCRIPTS)
    en_calls = message_calls(en_scripts, len(en_recs))
    jp_calls = message_calls(jp_scripts, len(jp_recs))
    en_menus, jp_menus = menus(en_scripts, en_recs), menus(jp_scripts, jp_recs)
    en_claims = branch_claims(en_scripts, en_recs, en_menus, en_calls)
    jp_claims = branch_claims(jp_scripts, jp_recs, jp_menus, jp_calls)
    names = actor_names(EN_EXE)

    def first_call(calls):
        out = {}
        for s, actor, rec in calls:
            out.setdefault(rec, (s, actor))
        return out
    en_by, jp_by = first_call(en_calls), first_call(jp_calls)

    def en_text(i):
        return parse_record(en_recs[i])[2].decode(ENC, 'replace')

    def jp_text(i):
        return decode_jp(parse_record(jp_recs[i])[2])

    def name(actor, lang):
        rec = names.get(actor)
        if rec is None:
            return ''
        return render(clean_lines(en_text(rec) if lang == 'en' else jp_text(rec))[:1], False)

    if not PORTRAIT_DIR.is_dir():
        print(f'no {PORTRAIT_DIR}: run ys-portraits.py ys2 here first for portraits', file=err)

    def portrait(actor, art):
        """The <img> of the speaker's face in one set ('cp' Complete, 'ch'
        Chronicles), or ''."""
        face = FACES.get(name(actor, 'en'))
        if face and (PORTRAIT_DIR / f'{art}_{face}.webp').exists():
            return PORTRAIT_HTML.format(game=GAME_ID, name=f'{art}_{face}')
        return ''

    stats = collections.Counter()
    pairs = pair(en_recs, jp_recs, en_calls, jp_calls)
    en_chain, jp_chain = chains(en_recs), chains(jp_recs)
    jp_to_en = {j: e for e, j in pairs if e is not None and j is not None}

    def branch_of(e, j):
        """{menu's English answers: positions} both languages agree on, or None."""
        en_c = en_claims.get(en_chain.get(e, (e, 0))[0]) if e is not None else None
        jp_c = jp_claims.get(jp_chain.get(j, (j, 0))[0]) if j is not None else None
        if jp_c is not None:
            mapped = {}
            for (question, menu), places in jp_c.items():
                en_menu = tuple(jp_to_en.get(a) for a in menu)
                if None in en_menu or jp_to_en.get(question) is None:
                    stats['branch disagreements'] += 1
                    return None
                mapped[jp_to_en[question], en_menu] = places
            jp_c = mapped
        if e is not None and j is not None and (en_c or None) != (jp_c or None):
            stats['branch disagreements'] += 1
            return None
        return en_c if e is not None else jp_c

    def shown(e, j):
        """(script, actor) of the message call showing this record's first page, or None."""
        if e is not None and en_chain.get(e, (e, 0))[0] in en_by:
            return en_by[en_chain[e][0] if e in en_chain else e]
        if j is not None and jp_chain.get(j, (j, 0))[0] in jp_by:
            return jp_by[jp_chain[j][0] if j in jp_chain else j]
        return None

    # Display order: each page chain in the place of its first page.
    jp_first_to_en = {}
    for e, j in pairs:
        if e is not None and j is not None:
            jp_first_to_en.setdefault(jp_chain.get(j, (j, 0))[0], en_chain.get(e, (e, 0))[0])
    items, key = [], (0, 0, 0)
    for e, j in pairs:
        if e is not None:
            first, pos = en_chain.get(e, (e, 0))
            key = (first, pos, 0)
        else:
            first, pos = jp_chain.get(j, (j, 0))
            key = (jp_first_to_en[first], pos, 1) if first in jp_first_to_en else key[:2] + (1,)
        items.append((key, e, j))
    items.sort(key=lambda item: item[0])
    items = [(e, j) for _, e, j in items]

    def flags(e, j):
        return parse_record(en_recs[e] if e is not None else jp_recs[j])[0]

    # A choice is stored as its answers (flag 0x2000), last first, then its question
    # (no high flags); show the question first.
    menu, i = set(), 0
    while i < len(items):
        k = i
        while k < len(items) and flags(*items[k]) & FLAG_ID:
            k += 1
        if k > i and k < len(items) and not flags(*items[k]) & 0xF000:
            items[i:k + 1] = [items[k]] + items[i:k][::-1]
            menu.update(items[i:k + 1])
        i = k + 1 if k > i else i + 1

    segments = []   # [script or None, [(e, j, actor)]]
    for e, j in items:
        if e is not None and e in DEBUG_EN:
            continue
        called = shown(e, j)
        if (e if e is not None else j) < FIRST_DIALOGUE and not called:
            continue
        if e is not None and j is not None:
            en_call = en_by.get(en_chain.get(e, (e, 0))[0])
            jp_call = jp_by.get(jp_chain.get(j, (j, 0))[0])
            if en_call and jp_call and en_call[1] != jp_call[1]:
                stats['speaker mismatch'] += 1
        script, actor = called if called else (None, None)
        if (e, j) in menu and segments:
            script = segments[-1][0]
        if not segments or segments[-1][0] != script:
            segments.append([script, []])
        segments[-1][1].append((e, j, actor))

    files = []   # [fname, lead, lines]
    for script, lines in segments:
        first = next(x for x in (lines[0][0], lines[0][1]) if x is not None)
        if script is None:
            if len(lines) >= REACTION_MIN or not files:
                files.append([f'{first:04d}_{REACTIONS[0]}', REACTIONS, list(lines)])
            else:
                files[-1][2] += lines
            continue
        talkers = collections.Counter(a for _, _, a in lines if a in names)
        lead = talkers.most_common(1)[0][0] if talkers else None
        if files and files[-1][1] is not REACTIONS and (lead is None or lead == files[-1][1]):
            files[-1][2] += lines
            continue
        files.append([f'{first:04d}_{slug(name(lead, "en")) if lead else "narration"}', lead, list(lines)])

    def answer(e, j):
        """((language, menu), position) if this record is a menu's answer."""
        if e is not None and e in en_menus:
            return ('en',) + en_menus[e][:1], en_menus[e][1]
        if j is not None and j in jp_menus:
            return ('jp',) + jp_menus[j][:1], jp_menus[j][1]
        return None

    choices = collections.defaultdict(list)   # fname -> [(row, English answers, labels)]

    def choice_row(fname, row, answers):
        en = [render(clean_lines(en_text(e)), False) for _p, e, _j in answers if e is not None]
        jp = [render(clean_lines(jp_text(j)), False) for _p, _e, j in answers if j is not None]
        stats['menus'] += 1
        stats['answers'] += len(answers)
        if all(e is not None and j is not None for _p, e, j in answers):
            choices[fname].append((row, [e for _p, e, _j in answers], en, jp))
        return (GAME_ID, fname, 1, row, CHOICE_NAMES[0], ' / '.join(en),
                CHOICE_HTML.format(''.join(f'<div>{x}</div>' for x in en)), CHOICE_NAMES[1],
                ' / '.join(jp), CHOICE_HTML.format(''.join(f'<div>{x}</div>' for x in jp)), '', '', '')

    rows, places, row_branches = [], {}, []
    for fname, lead, lines in files:
        row = 0
        menu_key, answers = None, []
        for e, j, actor in lines + [(None, None, None)]:
            found = answer(e, j)
            if answers and (found is None or found[0] != menu_key):
                row += 1
                rows.append(choice_row(fname, row, sorted(answers)))
                row_branches.append(None)
                answers = []
            if found is not None:
                menu_key = found[0]
                answers.append((found[1], e, j))
                continue
            if e is None and j is None:
                continue
            en_lines = clean_lines(en_text(e)) if e is not None else []
            jp_lines = clean_lines(jp_text(j)) if j is not None else []
            if not en_lines and not jp_lines:
                continue
            if not en_lines or not jp_lines:
                stats['one-language rows'] += 1
            if actor is None:
                stats['not shown by a message call'] += 1
            row += 1
            rows.append((GAME_ID, fname, 1, row, name(actor, 'en'), render(en_lines, False),
                         render(en_lines, True), name(actor, 'ja'), render(jp_lines, False),
                         render(jp_lines, True), '', portrait(actor, 'cp'), portrait(actor, 'ch')))
            stats['Complete portraits'] += bool(rows[-1][-2])
            stats['Chronicles portraits'] += bool(rows[-1][-1])
            row_branches.append(branch_of(e, j))
        if row:
            stats['files'] += 1
            if lead is REACTIONS:
                places[fname] = REACTIONS[1:]
            elif lead is not None:
                places[fname] = (name(lead, 'en'), name(lead, 'ja'))

    def labels(menu):
        return tuple(render(clean_lines(en_text(a)), False) for a in menu)

    def asked(question):
        return render(clean_lines(en_text(question)), False)

    def branch_columns(fname, row, claim):
        """(branch_key, eng_branch_text, jpn_branch_text) of a row."""
        if not claim:
            return None, None, None
        if len({(asked(q), tuple(sorted(labels(m)[x] for x in p))) for (q, m), p in claim.items()}) != 1:
            stats['branch rows several menus lead to'] += 1
            return None, None, None
        for choice, ids, en, jp in sorted(choices[fname], reverse=True):
            if choice > row:
                continue
            for (_q, menu), places in claim.items():
                if sorted(ids) == sorted(menu) and len(places) < len(menu):
                    idx = sorted(ids.index(menu[p]) for p in places)
                    stats['branch rows'] += 1
                    return (f'{choice}:{",".join(map(str, idx))}', ' / '.join(en[i] for i in idx),
                            ' / '.join(jp[i] for i in idx))
        # The menu in another file: only if all its copies are in one earlier file; the last of them.
        found = [(f, choice, ids, en, jp, menu, places) for f, menus_in in choices.items()
                 for choice, ids, en, jp in menus_in for (_q, menu), places in claim.items()
                 if sorted(ids) == sorted(menu) and len(places) < len(menu)]
        if found and len({x[0] for x in found}) == 1 and found[0][0] < fname:
            f, choice, ids, en, jp, menu, places = max(found, key=lambda x: x[1])
            idx = sorted(ids.index(menu[p]) for p in places)
            stats['branch rows'] += 1
            stats['branch rows whose menu is in another file'] += 1
            return (f'{f}/{choice}:{",".join(map(str, idx))}', ' / '.join(en[i] for i in idx),
                    ' / '.join(jp[i] for i in idx))
        stats['branch rows with no Choice row above in the file'] += 1
        return None, None, None

    rows = [r + branch_columns(r[1], r[3], claim) for r, claim in zip(rows, row_branches)]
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
        stats['leftover markup'] += bool(re.search(r'#[A-Za-z]\d*#|[\x00-\x09\x0b-\x1f]', r[5] + r[8]))
        out.append(f'insert into script ({cols}) values\n({",".join(value(v) for v in r)});\n')
    Path('ys2.sql').write_text(''.join(out), encoding='utf-8')
    place_sql = [f'delete from file where game_id = {GAME_ID};\n']
    for fname, (eng, jpn) in sorted(places.items()):
        place_sql.append('insert into file (game_id, fname, place_name_eng, place_name_jpn) values\n'
                         f'({sql(GAME_ID)},{sql(fname)},{sql(eng)},{sql(jpn)});\n')
    Path('ys2-places.sql').write_text(''.join(place_sql), encoding='utf-8')
    Path('ys2-game.sql').write_text(
        'insert into game (id, title_eng, title_jpn_roman, title_jpn) values\n'
        f'({sql(GAME_ID)},{",".join(sql(v) for v in GAME_ROW)})\n'
        'on conflict (id) do update set\n'
        '  title_eng = excluded.title_eng,\n'
        '  title_jpn_roman = excluded.title_jpn_roman,\n'
        '  title_jpn = excluded.title_jpn;\n', encoding='utf-8')

    print(f'{len(en_recs)} English and {len(jp_recs)} Japanese records; {len(en_calls)} and '
          f'{len(jp_calls)} message calls; {len(rows)} rows in {stats["files"]} files; '
          f'{len(places)} place rows', file=err)
    print(f'rows with no English: {stats["no English"]}; with no Japanese: {stats["no Japanese"]} '
          f'(one-language rows: {stats["one-language rows"]}); with no speaker: {stats["no speaker"]} '
          f'({stats["not shown by a message call"]} not shown by a message call); '
          f'speaker mismatches: {stats["speaker mismatch"]}; leftover markup: {stats["leftover markup"]}',
          file=err)
    print(f'choices: {stats["menus"]} menus, {stats["answers"]} answers', file=err)
    print(f'branches: {stats["branch rows"]} rows tagged; {stats["branch disagreements"]} English/Japanese '
          f'disagreements; left untagged: {stats["branch rows several menus lead to"]} rows several menus '
          f'lead to, {stats["branch rows with no Choice row above in the file"]} with no Choice row above '
          f'in the file; {stats["branch rows whose menu is in another file"]} of the tagged rows are in '
          'another file than their menu', file=err)
    print(f'rows with a portrait: {stats["Complete portraits"]} Complete, '
          f'{stats["Chronicles portraits"]} Chronicles', file=err)


if __name__ == '__main__':
    sys.stdout.reconfigure(encoding='utf-8')
    sys.stderr.reconfigure(encoding='utf-8')
    main()
