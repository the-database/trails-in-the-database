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
the current pick with ★) become one row. One-answer menus are kept: they are
real (document viewers walk through a text one section at a time). Left out:
menus the English patch leaves in Japanese (developer
menus) except plain Yes/No ones, which are kept without English, and menus of
◇ answers (developer flag setters). Menus of ◆ answers (developer
battle-result overrides, translated by the patch) are kept.

Input: the live rows for one game as `copy (select * from script where
game_id = N order by fname, row) to stdout` output. Output: SQL that replaces
the game's rows, with the English HTML cleaned by strip_trailers().

JP_MSG_DIR / EN_MSG_DIR are the Vita msg/ folders (*.mbin) of the same
archives, Japanese and English-patched (see strip_trailers).

usage: sky-evo-add-choices.py GAME LIVE.tsv JP_SCENARIO_DIR EN_SCENARIO_DIR JP_MSG_DIR EN_MSG_DIR OUT.sql
       [--exclude NAME ...]   (file names, prefix match, e.g. t0001)
"""
import collections
import difflib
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


# ---------------------------------------------------------------- trailers
#
# The old extractors (1-skyfc, 2-skysc, 3-sky3rd) cut each message out of the
# Vita msg/<fname>.mbin from its offset to the next message's (getpointers +
# getsplitbodybytes there), so every message but a file's last one ends with
# the next one's 3-byte header: \x00 and the u16 id of the character who says
# it. Their HTML cleanup turned \x01 into <br/> and dropped only \x00-\x09 and
# \xfe-\xff, so the rest of those bytes stayed at the end of the English HTML
# (inside the last page's </a> when it has a voice link): a control character
# for NPC slots 0x0a-0x1f, a stray letter, digit or sign for slots 0x20 and up,
# and <br/> or <br/><br/> for party members (0x101...). Their SQL writer then
# wrote \x1a as \Z, and \r reached the database as \n.
#
# strip_trailers() cuts each message out the same way, finds the row's message
# by its Japanese text, and removes exactly those characters, only where the
# English HTML ends with the message's last page in the English-patched .mbin
# followed by them: so nothing else is touched and it changes nothing on rows
# already cleaned. It also removes the control characters item codes left in
# the HTML (ITEM_CODE_RE); the item names stay missing.

def mbin_messages(path):
    """The old extractors' message slices of a .mbin; None if they could not read it."""
    b = open(path, 'rb').read()
    ptrs, o = [], 0
    while True:
        if o + 5 > len(b):
            return None
        length, cmd = struct.unpack_from('<i', b, o)[0], b[o + 4]
        o += 8
        ptrs.append(length)
        if cmd == 0:
            break
    body = b[ptrs[0] * 8 + 7:]
    return [body[ptrs[i]:ptrs[i + 1] if i < len(ptrs) - 1 else None] for i in range(1, len(ptrs))]


def html_bytes(b):
    return re.sub(rb'#\d+[A-Z]|[\x00-\x09\xfe-\xff]', b'', b.replace(b'\x01', b'<br/>'))


def as_live(b):
    return b.decode('cp932').replace('\r', '\n').replace('\x1a', '\\Z')


KEY_DROP_RE = re.compile('[^\u3040-\u30ff\u4e00-\u9fff\uff10-\uff19\uff21-\uff3a\uff41-\uff5a0-9A-Za-z]')


def message_key(m):
    t = m[:m.find(b'\x02\x00') + 1] if b'\x02\x00' in m else m
    t = re.sub(rb'#\d*R[^#]*#', b'', t)  # ruby
    t = re.sub(rb'#\d+[A-Za-z]|\x1f..', b'', t, flags=re.S)  # codes, items
    return KEY_DROP_RE.sub('', t.decode('cp932', 'ignore'))


def row_key(jpn_html):
    h = re.sub(r'<rt>.*?</rt>', '', jpn_html or '')
    h = html.unescape(re.sub(r'<[^>]+>', '', h))
    h = re.sub(r'item\(0x[0-9a-fA-F]+\)(?:<?br/>)?', '', h)
    return KEY_DROP_RE.sub('', h)


def match_messages(rows, msgs):
    """Row index -> message index, in order, by Japanese text. Runs of 3+
    rows equal to messages anchor it; the rows between are aligned to the
    messages between by the best-scoring order-keeping pairing (equal text,
    else a message that ends with the row's text: NpcTalk messages start with
    the speaker's name)."""
    a = [row_key(r['jpn_html_text']) for r in rows]
    b = [message_key(m) for m in msgs]
    # an NpcTalk message's text without the speaker's name before it
    said = [message_key(re.sub(rb'^[^\x00-\x1f#][^\x00]*\x00(?=#)', b'', m)) for m in msgs]

    def score(x, j):
        if x == b[j] or x == said[j]:
            return 3 if x else 1
        if x and (b[j].endswith(x) or (len(x) >= 4 and x in b[j])):
            return 2
        return 0

    out = {}
    blocks = [(i, j, n) for i, j, n in difflib.SequenceMatcher(None, a, b, autojunk=False).get_matching_blocks()
              if n >= 3 or n == 0]
    pi = pj = 0
    for i0, j0, n in blocks:
        # best pairing of a[pi:i0] with b[pj:j0]
        rr, cc = range(pi, i0), range(pj, j0)
        best = [[0] * (len(cc) + 1) for _ in range(len(rr) + 1)]
        for x in range(len(rr) - 1, -1, -1):
            for y in range(len(cc) - 1, -1, -1):
                sc = score(a[rr[x]], cc[y])
                best[x][y] = max(best[x + 1][y], best[x][y + 1], best[x + 1][y + 1] + sc if sc else 0)
        x = y = 0
        while x < len(rr) and y < len(cc):
            sc = score(a[rr[x]], cc[y])
            if sc and best[x][y] == best[x + 1][y + 1] + sc:
                out[rr[x]] = cc[y]
                x += 1
                y += 1
            elif best[x][y] == best[x + 1][y]:
                x += 1
            else:
                y += 1
        out.update((i0 + k, j0 + k) for k in range(n))
        pi, pj = i0 + n, j0 + n
    return out, b, said


def trailer_cut(eng_html, jp_msg, en_msg, last, same_text):
    """(residue, cut HTML, how) if eng_html ends with the residue of jp_msg's
    trailer right after en_msg's last page. Where the database's English
    differs from the patch's: also if the residue starts with a character no
    text has (a control character or \\Z), or if the row's Japanese is the
    message's (same_text); then only if the HTML doesn't already end with the
    patch's page and the cut HTML doesn't end with the residue too, so that a
    second run changes nothing. Else None."""
    if last:
        return None
    try:
        res = as_live(html_bytes(jp_msg[-3:]))
        page = en_msg[:-3].split(b'\x02\x03')[-1] if en_msg else b''
        # an NpcTalk message starts with the speaker's name and a \x00
        pages = [as_live(html_bytes(p)) for p in (page, re.split(rb'(?<![\x00-\x1f])\x00', page)[-1])]
    except UnicodeDecodeError:
        return None
    if not res:
        return None
    close = '</a>' if eng_html.endswith('</a>') else ''
    t = eng_html[:len(eng_html) - len(close)]
    if not t.endswith(res):
        return None
    cut = t[:-len(res)] + close
    if any(p and t.endswith(p + res) for p in pages):
        return res, cut, 'after the patch text'
    if any(p and t.endswith(p) for p in pages) or t[:-len(res)].endswith(res):
        return None  # already clean, or can't tell
    if re.match(r'[\x0a-\x1f]|\\Z', res):
        return res, cut, 'control character'
    if same_text:
        return res, cut, 'same Japanese text'
    return None


# An item code is \x1f and the u16 item id; the cleanup left the \x1f and an id
# byte of 0x0a-0x1f (SC's "Received \x1f\x17." is item 0x417). Printable id
# bytes and <br/> are left alone: they can't be told from text.
ITEM_CODE_RE = re.compile('\x1f[\x0a-\x1f]?')


def strip_trailers(fname, rows, jp_msg_dir, en_msg_dir, stats, changes=None):
    """Clean eng_html_text of one file's rows in place (see above)."""
    jp_path = os.path.join(jp_msg_dir, fname + '.mbin')
    jp = mbin_messages(jp_path) if os.path.exists(jp_path) else None
    en = None
    # the 3rd's English patch ships r1204_pc's messages as r1204
    for name in (fname, fname[:-3] if fname.endswith('_pc') else None):
        en_path = os.path.join(en_msg_dir, '%s.mbin' % name)
        if name and os.path.exists(en_path):
            en = mbin_messages(en_path)
            if jp and en and len(en) == len(jp):
                break
    plain = [r for r in rows if r['jpn_chr_name'] != CHOICE_NAMES[1]]
    if not jp:
        stats['trailers: rows in files without a readable .mbin'] += len(plain)
        jp, en = [], None
    if jp and (not en or len(en) != len(jp)):
        stats['trailers: rows in files without the English .mbin (control characters only)'] += len(plain)
        en = None
    match, keys, said = match_messages(plain, jp)
    stats['trailers: rows'] += len(plain)
    stats['trailers: rows matched to a message'] += len(match)
    for i, r in enumerate(plain):
        if i not in match or not r['eng_html_text']:
            if r['eng_html_text'] and ITEM_CODE_RE.search(r['eng_html_text']):
                r['eng_html_text'] = ITEM_CODE_RE.sub('', r['eng_html_text'])
                stats['trailers: rows with item-code control characters only'] += 1
            continue
        j = match[i]
        rk = row_key(r['jpn_html_text'])
        same = lambda k: bool(rk) and rk in (keys[k], said[k])
        hit = trailer_cut(r['eng_html_text'], jp[j], en and en[j], j == len(jp) - 1, same(j))
        if hit is None:
            # a line repeated nearby can be matched to the wrong copy
            near = [k for k in range(max(0, j - 3), min(len(jp), j + 4)) if k != j and keys[k] == keys[j]]
            hits = [(k, h) for k in near
                    for h in [trailer_cut(r['eng_html_text'], jp[k], en and en[k], k == len(jp) - 1, same(k))]
                    if h is not None]
            if hits and len({h[:2] for _, h in hits}) == 1:
                j, hit = hits[0]
                stats['trailers: matched to a neighbouring copy of the line'] += 1
        new = r['eng_html_text']
        if hit is not None:
            new = hit[1]
            stats['trailers: rows stripped (%s)' % hit[2]] += 1
        new = ITEM_CODE_RE.sub('', new)
        if new != r['eng_html_text']:
            if hit is None:
                stats['trailers: rows with item-code control characters only'] += 1
            if changes is not None:
                changes.append((fname, r, r['eng_html_text'], new, j, hit))
            r['eng_html_text'] = new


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


def is_debug_menu(answers):
    """Japanese answers marked ◇ (flags set to skip ahead): developer menus
    the patch left untranslated. Menus of ◆ answers (a battle taken as won or
    lost, e.g. SC c5317's 「◆勝った事にする」（使用セズ）, "DO NOT USE") are developer
    menus too, shown only with a debug flag on, but they are in the game's
    scripts and translated, so they are kept (see is_marked_menu)."""
    return any(a.strip('\u3000 【').startswith('◇') for a in answers)


def is_marked_menu(answers):
    """Answers marked ◆ or ◇: developer menus, kept but never tagged."""
    return any(a.strip('\u3000 【').startswith(('◇', '◆')) for a in answers)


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
    game, live_path, jp_dir, en_dir, jp_msg_dir, en_msg_dir, out_path = argv
    live = read_live(live_path)
    has_scenes = any(r['scene'] is not None for rows in live.values() for r in rows)
    stats = collections.Counter()
    for fname, rows in live.items():
        strip_trailers(fname, rows, jp_msg_dir, en_msg_dir, stats)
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
        # Developer menus: ones the English patch left in Japanese, and ones
        # whose answers are marked ◇ (see is_debug_menu).
        # A plain Yes/No the patch missed is kept, with no English.
        dev = [k for k, (_, a) in enumerate(em) if any(JAPANESE_RE.search(x) for x in a)
               and not set(norm(a)) <= YES_NO]
        for k, (p, a) in enumerate(em):
            if k not in dev and any(JAPANESE_RE.search(x) for x in a):
                report.append('kept %s with no English (patch leaves it untranslated): %s' % (fname, ' / '.join(a)))
                stats['untranslated Yes/No menus kept without English'] += 1
                em[k] = (p, None)
        dev += [k for k, (_, a) in enumerate(jm) if k not in dev and is_debug_menu(a)]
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
