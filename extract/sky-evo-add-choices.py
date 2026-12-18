"""Add dialogue-choice rows to Trails in the Sky FC / SC / the 3rd (games 1-3).

The original extractors (1-skyfc, 2-skysc, 3-sky3rd) need decompiled scenario
scripts, so instead this splices menu rows into the rows already in the
database, using the PS Vita Evolution scenario files:

  * Japanese menus come from the Vita scenario .bin files, English menus from
    the same files with the English fan patch applied (the patch keeps the
    instruction stream and only swaps the strings).
  * A menu is op 0x5D: u16 id, i16 x, i16 y, u8 flag, then a cp932 string of
    answers, each ending in \\x01, then \\x00.
  * The Japanese talk text is inline in the .bin, so each existing row is
    located by its Japanese text. The header's function table (u16 offset,
    u16 size at 0x60) says which function a menu is in. A menu goes after the
    row just before it in the same function (else before the row just after
    it there) and takes that row's scene.

Menus shown one after another with the same answers (one per branch, marking
the current pick with ★) become one row. Left out: one-answer menus (headings
in document viewers), menus the English patch leaves in Japanese (developer
menus) except plain Yes/No ones, which are kept without English, and menus of
◇ answers (developer flag setters).

Input: the live rows for one game as `copy (select * from script where
game_id = N order by fname, row) to stdout` output. Output: SQL that replaces
the game's rows.

usage: sky-evo-add-choices.py GAME LIVE.tsv JP_SCENARIO_DIR EN_SCENARIO_DIR OUT.sql
       [--exclude NAME ...]   (file names, prefix match, e.g. t0001)
"""
import collections
import glob
import html
import os
import re
import struct
import sys

COLS = ['id', 'game_id', 'fname', 'scene', 'row', 'eng_chr_name', 'eng_search_text', 'eng_html_text',
        'jpn_chr_name', 'jpn_search_text', 'jpn_html_text', 'op_name', 'pc_icon_html', 'evo_icon_html']
OUT_COLS = COLS[1:]
CHOICE_NAMES = ('Choice', '選択肢')

MENU_RE = re.compile(
    rb'\x5d(.{2})(.{2})(.{2})([\x00\x01])((?:[\x81-\x9f\xe0-\xfc][\x40-\xfc]|[\x20-\x7e\xa1-\xdf]|\x01)+?\x01)\x00',
    re.S)


def unescape_copy(v):
    if v == '\\N':
        return None
    def esc(m):
        e = m.group(1)
        if e[0] == 'x':
            return chr(int(e[1:], 16))
        if e[0] in '01234567':
            return chr(int(e, 8))
        return {'b': '\b', 'f': '\f', 'n': '\n', 'r': '\r', 't': '\t', 'v': '\v'}.get(e, e)
    return re.sub(r'\\(x[0-9a-fA-F]{1,2}|[0-7]{1,3}|.)', esc, v)


def read_live(path):
    rows = collections.defaultdict(list)
    with open(path, encoding='utf-8', newline='') as f:
        for line in f.read().split('\n'):
            if not line:
                continue
            vals = [unescape_copy(v) for v in line.split('\t')]
            r = dict(zip(COLS, vals[:len(COLS)]))
            rows[r['fname']].append(r)
    return rows


def functions(b):
    off, size = struct.unpack_from('<HH', b, 0x60)
    return sorted(struct.unpack_from('<%dH' % (size // 2), b, off)) if size else []


def func_of(funcs, pos):
    k = -1
    for i, f in enumerate(funcs):
        if f <= pos:
            k = i
    return k


def menus(b):
    out = []
    for m in MENU_RE.finditer(b):
        try:
            text = m.group(5).decode('cp932')
        except UnicodeDecodeError:
            continue
        answers = text[:-1].split('\x01')
        if any(not a.strip() for a in answers) or len(text) < 3:
            continue
        if any('\ue000' <= ch <= '\uf8ff' or '\uff61' <= ch <= '\uff9f' for ch in text):
            continue
        out.append((m.start(), answers))
    return out


def chunks(jpn_html):
    """Plain-text pieces of a row's Japanese HTML, longest first."""
    t = re.sub(r'<rt>.*?</rt>', '\x00', jpn_html or '')
    t = re.sub(r'<[^>]+>', '\x00', t)
    t = html.unescape(t)
    parts = [p.strip('\u3000 \r\n') for p in re.split(r'[\x00\r\n]', t)]
    parts = [p for p in parts if len(p) >= 2]
    return sorted(parts, key=len, reverse=True)


def encodable(c):
    try:
        return c.encode('cp932')
    except UnicodeEncodeError:
        return None


def occurrences(b, enc):
    out = []
    i = b.find(enc)
    while i >= 0:
        out.append(i)
        i = b.find(enc, i + 1)
    return out


def locate(rows, b):
    """Byte offset of each row's text in b; None if not found.

    Rows mostly follow the .bin's order, but not always (the order comes from
    the message file), so each row takes the first unused place its text
    occurs at after the previous row's, else the first unused one anywhere.
    Rows not found whole are tried again with the longest prefix or suffix of
    their text (item and party names are codes in the .bin)."""
    pos = []
    used = set()
    cur = 0

    def pick(cands):
        free = [i for i in cands if i not in used]
        after = [i for i in free if i >= cur]
        return (after or free or [None])[0]

    for whole in (True, False):
        cur = 0
        for k, r in enumerate(rows):
            if whole:
                pos.append(None)
            elif pos[k] is not None:
                cur = pos[k] + 1
                continue
            hit = None
            for c in chunks(r['jpn_html_text'])[:3]:
                pieces = [c] if whole else [x for n in range(len(c) - 1, 4, -1) for x in (c[:n], c[-n:])]
                for piece in pieces:
                    enc = encodable(piece)
                    hit = pick(occurrences(b, enc)) if enc else None
                    if hit is not None:
                        break
                if hit is not None:
                    break
            if hit is not None:
                pos[k] = hit
                used.add(hit)
                cur = hit + 1
    return pos


JAPANESE_RE = re.compile('[\u3040-\u30ff\u4e00-\u9fff]')
YES_NO = {'【はい】', '【いいえ】', 'はい', 'いいえ'}


def clean(a):
    """Drop the mark for the current pick (★, * in English) and the padding
    that lines the answers up."""
    a = a.strip('\u3000 ').lstrip('★*').strip('\u3000 ')
    a = re.sub('([【\\[])[\u3000 ]+', r'\1', a)
    a = re.sub('[\u3000 ]+([】\\]])', r'\1', a)
    # 【は  い】: spaces padding a kana-only answer to the width of the others
    a = re.sub('【([\u3040-\u30ff\u3000 ]+)】', lambda m: '【%s】' % re.sub('[\u3000 ]', '', m.group(1)), a)
    return re.sub('[\u3000 ]', '', a) if re.fullmatch('[\u3040-\u30ff\u3000 ]+', a) else a


def norm(answers):
    return [clean(a) for a in answers]


def choice_row(fname, scene, eng, jpn, game):
    def side(ans):
        if ans is None:
            return '', ''
        ans = [clean(a) for a in ans]
        h = '<div class="choices">' + ''.join('<div>%s</div>' % html.escape(a, quote=False) for a in ans) + '</div>'
        return ' / '.join(ans), h
    es, eh = side(eng)
    js, jh = side(jpn)
    return {'game_id': str(game), 'fname': fname, 'scene': scene, 'row': None,
            'eng_chr_name': CHOICE_NAMES[0], 'eng_search_text': es, 'eng_html_text': eh,
            'jpn_chr_name': CHOICE_NAMES[1], 'jpn_search_text': js, 'jpn_html_text': jh,
            'op_name': 'Menu', 'pc_icon_html': '', 'evo_icon_html': ''}


def sql_val(v):
    if v is None:
        return 'null'
    return "'" + v.replace("'", "''") + "'"


def main(argv):
    verbose = '--verbose' in argv
    argv = [a for a in argv if a != '--verbose']
    exclude = []
    if '--exclude' in argv:
        i = argv.index('--exclude')
        exclude = argv[i + 1:]
        argv = argv[:i]
    game, live_path, jp_dir, en_dir, out_path = argv
    live = read_live(live_path)
    has_scenes = any(r['scene'] is not None for rows in live.values() for r in rows)
    stats = collections.Counter()
    report = []
    out_rows = []
    names = sorted(set(live) | {os.path.basename(p)[:-4] for p in glob.glob(os.path.join(jp_dir, '*.bin'))})
    for fname in names:
        rows = live.get(fname, [])
        jp_path = os.path.join(jp_dir, fname + '.bin')
        en_path = os.path.join(en_dir, fname + '.bin')
        if not os.path.exists(jp_path):
            stats['live files without .bin'] += 1
            out_rows += rows
            continue
        jb = open(jp_path, 'rb').read()
        eb = open(en_path, 'rb').read()
        jm, em = menus(jb), menus(eb)
        if jm and any(fname.startswith(x) for x in exclude):
            report.append('excluded %s: %d menus, e.g. %s' % (fname, len(jm), ' / '.join(jm[0][1])))
            stats['excluded menus'] += len(jm)
            jm, em = [], []
        if not rows and not jm:
            continue
        # One-answer menus are headings drawn in a menu window (document
        # viewers, notice boards), not choices.
        single = [k for k, (_, a) in enumerate(jm) if len(a) == 1]
        if single and len(jm) == len(em):
            for k in single:
                report.append('left out %s (heading, one answer): %s | %s' % (fname, jm[k][1][0], em[k][1][0]))
            stats['one-answer headings left out'] += len(single)
            jm = [m for k, m in enumerate(jm) if k not in single]
            em = [m for k, m in enumerate(em) if k not in single]
            if not rows and not jm:
                continue
        # Developer menus: ones the English patch left in Japanese, and ones
        # whose answers are marked ◇ (flag setters for skipping ahead).
        # A plain Yes/No the patch missed is kept, with no English.
        dev = [k for k, (_, a) in enumerate(em) if any(JAPANESE_RE.search(x) for x in a)
               and not set(norm(a)) <= YES_NO]
        for k, (p, a) in enumerate(em):
            if k not in dev and any(JAPANESE_RE.search(x) for x in a):
                report.append('kept %s with no English (patch leaves it untranslated): %s' % (fname, ' / '.join(a)))
                stats['untranslated Yes/No menus kept without English'] += 1
                em[k] = (p, None)
        dev += [k for k, (_, a) in enumerate(jm) if k not in dev and any(x.strip('\u3000 【').startswith('◇') for x in a)]
        if dev and len(jm) == len(em):
            for k in dev:
                report.append('left out %s (developer menu): %s | %s' % (fname, ' / '.join(jm[k][1]), ' / '.join(em[k][1])))
            stats['developer menus left out'] += len(dev)
            jm = [m for k, m in enumerate(jm) if k not in dev]
            em = [m for k, m in enumerate(em) if k not in dev]
            if not rows and not jm:
                continue
        if len(jm) != len(em) or any(c[1] is not None and len(a[1]) != len(c[1]) for a, c in zip(jm, em)):
            report.append('MISMATCH %s: %d JP menus, %d EN menus' % (fname, len(jm), len(em)))
            stats['mismatched files'] += 1
            out_rows += rows
            continue
        pos = locate(rows, jb)
        stats['rows'] += len(rows)
        stats['rows located'] += sum(p is not None for p in pos)
        funcs = functions(jb)
        # Each menu goes after the row just before it in its function, else
        # before the row just after it in its function, else after the row
        # just before it anywhere. Keys are live row indexes +/- 0.5.
        located = sorted((p, i) for i, p in enumerate(pos) if p is not None)
        groups = []
        for (mp, ja), (_, ea) in zip(jm, em):
            fn = func_of(funcs, mp)
            before = [(p, i) for p, i in located if p < mp]
            after = [(p, i) for p, i in located if p > mp]
            if before and func_of(funcs, before[-1][0]) == fn:
                key, scene, how = before[-1][1] + 0.5, rows[before[-1][1]]['scene'], 'after the row before it'
            elif after and func_of(funcs, after[0][0]) == fn:
                key, scene, how = after[0][1] - 0.5, rows[after[0][1]]['scene'], 'before the row after it'
            elif before:
                key, scene, how = before[-1][1] + 0.5, rows[before[-1][1]]['scene'], 'no row in its function'
            else:
                key, scene, how = -0.5, rows[0]['scene'] if rows else ('1' if has_scenes else None), \
                    'no row in its function'
            if verbose and how == 'no row in its function':
                report.append('%s: %s placed %s' % (fname, ' / '.join(ja), 'first' if key < 0 else 'after row %d' % (key + 0.5)))
            if groups and groups[-1]['key'] == key and norm(groups[-1]['jp']) == norm(ja) \
                    and groups[-1]['en'] is not None and ea is not None and norm(groups[-1]['en']) == norm(ea):
                groups[-1]['n'] += 1
                continue
            stats['menus placed: ' + how] += 1
            groups.append({'key': key, 'scene': scene, 'jp': ja, 'en': ea, 'n': 1})
        stats['menus'] += len(jm)
        stats['menu rows'] += len(groups)
        stats['answers'] += sum(len(g['jp']) for g in groups)
        stats['merged repeats'] += sum(g['n'] - 1 for g in groups)
        if not rows:
            stats['menu-only files'] += 1
            report.append('menu-only file %s (%d menu rows)' % (fname, len(groups)))
        keyed = [(i, 0, r) for i, r in enumerate(rows)]
        keyed += [(g['key'], 1, choice_row(fname, g['scene'], g['en'], g['jp'], game)) for g in groups]
        keyed.sort(key=lambda t: (t[0], t[1]))
        for n, (_, _, r) in enumerate(keyed, 1):
            r = dict(r)
            r['row'] = str(n)
            out_rows.append(r)
    with open(out_path, 'w', encoding='utf-8', newline='\n') as f:
        f.write('delete from script where game_id = %s;\n' % game)
        f.write('insert into script (%s) values\n' % ', '.join(OUT_COLS))
        f.write(',\n'.join('(' + ','.join(sql_val(r[c]) for c in OUT_COLS) + ')' for r in out_rows))
        f.write(';\n')
    for line in report:
        print(line)
    for k, v in stats.items():
        print('%s: %d' % (k, v))


if __name__ == '__main__':
    main(sys.argv[1:])
