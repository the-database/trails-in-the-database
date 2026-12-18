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
    """Dialogue of one script as (scene, speaker code, lines, name override,
    face): scene is the function's index; override is None, or the name 0x803f
    set ('' for none shown); face is the box's face code, or None."""
    data = path.read_bytes()
    out = []
    for scene, (_name, off, size) in enumerate(functions(data)):
        override = None
        answers = None          # the open menu's answers, until it shows
        for op, args in commands(data, off, size):
            if op == OP_MENU:
                if answers is None:
                    answers = []
            elif op == OP_CHOICE:
                answers = (answers or []) + [
                    ' '.join(clean_line(x) for x in mark_roo([a])) for a in args if isinstance(a, str)]
            elif op == OP_SHOW_MENU:
                if answers and any(answers):
                    out.append((scene, CHOICE, [x for x in answers if x], None, None))
                answers = None
            elif op == OP_SET_NAME and args and isinstance(args[0], str):
                name = args[0]
                override = None if name == '' else name.strip(' \u3000')
            elif op == OP_TALK and args:
                raw = [a for a in args[1:] if isinstance(a, str)]
                face = FACE_RE.search(''.join(raw))
                lines = [clean_line(a) for a in mark_roo(raw)]
                out.append((scene, args[0], [x for x in lines if x], override,
                            face and face.group(1)))
            elif op == OP_FLOAT:
                lines = [clean_line(a) for a in mark_roo([a for a in args if isinstance(a, str)])]
                out.append((scene, 'UNDEF', [x for x in lines if x], None, None))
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
    for d in scripts['en'].values():
        for _, _, lines, _, _ in d:
            for line in lines:
                words.update(w.lower() for w in WORD_RE.findall(line))

    stats = collections.Counter()
    unknown = collections.Counter()
    faces = set()
    rows = []
    for stem in stems:
        jp_d, en_d = scripts['ja'][stem], scripts['en'][stem]
        if [d[:2] for d in jp_d] != [d[:2] for d in en_d]:
            print(f'WARN {stem}: English and Japanese differ (JP={len(jp_d)} EN={len(en_d)}); skipped',
                  file=err)
            stats['skipped files'] += 1
            continue
        row = 0
        for j, e in zip(jp_d, en_d):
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
            rows.append((GAME_ID, stem, scene, row, eng, render(e[2], False, words, choice),
                         render(e[2], True, choice=choice), jpn, render(j[2], False, choice=choice),
                         render(j[2], True, choice=choice),
                         '', icon))
        stats['files'] += bool(row)

    cols = ('game_id, fname, scene, row, eng_chr_name, eng_search_text, eng_html_text, '
            'jpn_chr_name, jpn_search_text, jpn_html_text, op_name, pc_icon_html')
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


if __name__ == '__main__':
    sys.stdout.reconfigure(encoding='utf-8')
    sys.stderr.reconfigure(encoding='utf-8')
    main()
