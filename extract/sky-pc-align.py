"""Rebuild the "patched" English scenario scripts that 1-skyfc / 2-skysc /
3-sky3rd read (FC-, SC- and TC-PC-USA-patched).

Those extractors pair the n-th dialogue call of a PC script with the n-th
message of the Vita script, so the PC scripts have to hold exactly the same
messages. The Steam scripts don't: some calls are missing, extra or in another
place, and the site's text has wording edits. The English Vita patch has every
message, edits included, in the Vita order, so each Steam script is aligned
with it:

  same text      the Steam call is kept as it is (line breaks, portraits)
  edited text    the Steam call gets the patch's text
  no Steam call  a call is written from the patch's text and the Japanese
                 script's speaker (or the same line in another part of the
                 map: Steam and the Vita split some maps differently)
  no message     the Steam call is dropped

Chest messages (OP_ED in SC, OP_FE in the 3rd) aren't in the Vita message
files but the extractors count them, so each keeps one call.

Reads sky-evo/<game>/{jp,en} (sky-evo-unpack.py) and sky-pc/<game>
(sky-pc-unpack.py) under ~/Documents/programming/Falcom/data; writes OUT_DIR.
The 3rd's calls go to <NAME>-msg.csv, next to an unchanged <NAME>.py.

usage: python sky-pc-align.py fc|sc|3rd OUT_DIR
"""
import collections
import csv
import difflib
import glob
import os
import re
import shutil
import struct
import sys

DATA = os.path.expanduser('~/Documents/programming/Falcom/data')
NO_CALL = b'?'  # Call.who of a message the Japanese script never shows: the Steam call says who it is
GAMES = {'fc': ('data', '0', None), 'sc': ('data_sc', '1', b'OP_ED'), '3rd': ('data_3rd', '2', b'OP_FE')}
PC_CALL_RE = re.compile(rb'([a-zA-Z]+Talk)\(((?:.|\n)+?)    \)')
STRING_RE = re.compile(rb'"([^"]+?)"')
PAGE_RE = re.compile(rb'\x02[\x01\x03]')
CODE_RE = re.compile(rb'#-?\d+[A-Z]|#N|#C[A-Z]#')


def read_messages(path):
    """The messages of a Vita .mbin."""
    with open(path, 'rb') as f:
        b = f.read()
    heads, p = [], 0
    while p + 5 <= len(b):
        heads.append(struct.unpack_from('<i', b, p)[0])
        p += 8
        if b[p - 4] == 0:
            break
    if len(heads) < 2:
        return []
    body = b[heads[0] * 8 + 7:]
    starts = heads[1:]
    # Offsets can go backwards (messages reused from further up); those end at their terminator.
    return [body[s:e] if e > s else body[s:].split(b'\x02\0')[0] + b'\x02\0'
            for s, e in zip(starts, starts[1:] + [len(body)])]


def unescape(s):
    return re.sub(rb'\\x(..)', lambda m: bytes([int(m.group(1), 16)]), s)


def escape(s):
    out, i = bytearray(), 0
    while i < len(s):
        c = s[i]
        if c == 0x1F:  # item code, two raw bytes
            out += b''.join(b'\\x%02X' % x for x in s[i:i + 3])
            i += 3
            continue
        if (0x81 <= c <= 0x9F or 0xE0 <= c <= 0xFC) and i + 1 < len(s):
            out += s[i:i + 2]
            i += 2
            continue
        out += b'\\x%02X' % c if c < 0x20 else bytes([c])
        i += 1
    return bytes(out)


def key(raw):
    """Letters and digits only: ignores codes, spacing, wrapping, punctuation."""
    raw = re.sub(rb'\x1f..|\x07.', b'', raw, flags=re.S)
    raw = re.sub(rb'#\d+i', b'', CODE_RE.sub(b'', raw))
    return re.sub(r'[^\w]', '', raw.decode('cp932', 'ignore')).lower().replace('_', '')


class Call:
    """A dialogue call: op, speaker argument, NpcTalk name, raw text."""
    def __init__(self, op, who, name, text, src=None, span=None):
        self.op, self.who, self.name, self.text, self.src, self.span = op, who, name, text, src, span
        self.key = key(text)


SCPSTR_RE = re.compile(rb'scpstr\((\w+)(?:, (\w+))?\)')
SCPSTR_CODES = {b'SCPSTR_CODE_ENTER': 2, b'SCPSTR_CODE_COLOR': 7}


def control_code(m):
    if m.group(1) == b'SCPSTR_CODE_ITEM':  # the extractors take the item from the Japanese
        return rb'"\x1F\x00\x00"'
    code = SCPSTR_CODES.get(m.group(1))
    if code is None:  # 0x18, SCPSTR_CODE_09
        code = int(m.group(1).split(b'_')[-1], 16)
    out = b'\\x%02X' % code
    return b'"%s"' % (out + (b'\\x%02X' % int(m.group(2), 0) if m.group(2) else b''))


def pc_calls(src):
    out = []
    for m in PC_CALL_RE.finditer(src):
        op, body = m.group(1), m.group(2)
        parts = [unescape(x) for x in STRING_RE.findall(SCPSTR_RE.sub(control_code, body))]
        name = parts.pop(0) if op == b'NpcTalk' and parts else b''
        who = b'' if op == b'AnonymousTalk' else body.split(b',')[0].strip()
        out.append(Call(op, who, name, b''.join(parts), m.group(0), m.span()))
    return out


def speaker(src, pos, part, main_src):
    """Who 0xFE (the character being talked to) is at src[pos:], as the
    extractors work it out: from TalkBegin, else the NPC with this function."""
    begin = None
    for m in re.finditer(rb'TalkBegin\((\w+)\)', src[:pos]):
        begin = m.group(1)
    if begin and int(begin, 0) < 0xFE:
        return begin
    funcs = re.findall(rb'def Function_(\d+)_', src[:pos])
    names = re.search(rb'BuildStringList\((?:.|\n)+?# (\d+)', main_src)
    if not funcs or not names:
        return None
    npc = re.search(rb'TalkFunctionIndex\s+= %d,\s+TalkScenaIndex\s+= %d\b' % (part, int(funcs[-1])), main_src)
    if not npc:
        return None
    return b'0x%X' % (int(names.group(1)) + main_src[:npc.start()].count(b'DeclNpc') - 1)


def chr_names(src):
    """{character number: name} of a map script."""
    m = re.search(rb'BuildStringList\((?:.|\n)+?\n    \)', src)
    found = re.findall(rb"""['"](.*?)['"], +# (\d+)""", m.group(0)) if m else []
    return {int(n) - 1: name for name, n in found[1:]}  # the first is '@FileName'


def line_speakers(scripts, folder, chest):
    """{message key: names of the characters who say it} over all Japanese maps."""
    said = collections.defaultdict(set)
    for name, src in scripts.items():
        path = os.path.join(folder, name + '.mbin')
        if not os.path.exists(path):
            continue
        main, _, part = name.partition('_')
        main_src = scripts.get(main, src) if part.isdigit() else src
        names, messages = chr_names(main_src), read_messages(path)
        for op, who, n in jp_heads(src, chest, int(part) if part.isdigit() else 0, main_src):
            if op == b'ChrTalk' and n is not None and n < len(messages) and re.fullmatch(rb'0x[0-9A-Fa-f]+|\d+', who):
                k = key(messages[n])
                if len(k) > 8 and int(who, 0) in names:
                    said[k].add(names[int(who, 0)])
    return said


def unowned_speaker(src, main_src, jp_messages, chest, part, said):
    """Some maps hold a leftover copy of a talk function that no character points
    to, e.g. the editor-in-chief's in FC t4137 (his map is t4130), so 0xFE says
    nothing there. Who it is: the one character of this map who says most of
    those lines in other maps."""
    lines = [n for op, who, n in jp_heads(src, chest, part, main_src)
             if op == b'ChrTalk' and who == b'0xFE' and n is not None and n < len(jp_messages)]
    count = collections.Counter(next(iter(who)) for who in (said.get(key(jp_messages[n]), ()) for n in lines)
                                if len(who) == 1)
    for name, k in count.most_common(1):
        ids = [i for i, x in chr_names(main_src).items() if x == name]
        if k * 2 > len(lines) and len(ids) == 1:
            return b'0x%X' % ids[0]
    return None


def jp_heads(src, chest, part, main_src):
    """(op, speaker argument, message number) of each Japanese call, in order."""
    ops = rb'[a-zA-Z]+Talk' + (rb'|' + chest if chest else b'')
    out, number = [], None
    # The message number comes before the call: OP_E5(low, high) in FC, OP_EC(n) in SC, OP_FD(n) in the 3rd.
    mark = {None: rb'OP_E5', b'OP_ED': rb'OP_EC', b'OP_FE': rb'OP_FD'}[chest]
    for m in re.finditer(rb'(' + mark + rb')\((\w+)(?:, (\w+))?\)|(' + ops + rb')\(\s*([^,)]*)', src):
        if m.group(1):
            number = int(m.group(2), 0) + int(m.group(3) or b'0', 0) * 0x100
        else:
            who = b'' if m.group(4) == b'AnonymousTalk' else m.group(5).strip()
            if m.group(4) == b'ChrTalk' and who == b'0xFE':
                who = speaker(src, m.start(), part, main_src) or who
            out.append((m.group(4), who, number))
    return out


def targets(game, jp_src, messages, part=0, main_src=b'', unowned=None):
    chest = GAMES[game][2]
    heads = jp_heads(jp_src, chest, part, main_src or jp_src)
    if unowned:
        heads = [(op, unowned if op == b'ChrTalk' and who == b'0xFE' else who, n) for op, who, n in heads]
    by_number = {}
    for op, who, n in heads:
        by_number.setdefault(n, (op, who))
    # One slot per message, and SC and the 3rd have one per chest call in between.
    slots, k = [], 0
    for op, _, _ in heads if chest else []:
        slots.append(chest if op == chest else None)
        k += op != chest
    slots += [None] * (len(messages) - k)
    out, k = [], 0
    for slot in slots:
        if slot:
            out.append(Call(chest, b'', b'', b''))
            continue
        if k >= len(messages):
            break
        # A message ends at its \x02 \x00; what follows is padding or the next file part.
        op, who = by_number.get(k, (b'AnonymousTalk', NO_CALL))
        if op == chest:
            op = b'AnonymousTalk'
        name, text, has_name = b'', messages[k], False
        k += 1
        parts = re.split(rb'(?<!\x07)(?<!\x1f)\0', text, maxsplit=1)  # \x07 \0 is a colour
        if (op == b'NpcTalk' or k - 1 not in by_number) and len(parts) == 2:
            head, rest = parts
            if b'#' not in head and b'\x02' not in head:  # else the message has no name
                name, text, has_name = head or b' ', rest, True
                op, who = b'NpcTalk', b'0xFE' if who in (b'', NO_CALL) else who
        if chest and op == b'NpcTalk' and not has_name:  # a message without the name the call has
            op, who = b'AnonymousTalk', b''
        out.append(Call(op, who, name, text))
    return out


def similarity(t, c):
    if t.op in (b'OP_ED', b'OP_FE'):
        return 0.5 if re.search(r'found|chest|obtained|received|inventory|empty', c.key) else -0.1
    bonus = 0.1 * (t.op == c.op) + 0.1 * (t.who == c.who)
    m = difflib.SequenceMatcher(None, t.key, c.key, False)
    return bonus - 0.35 + (m.ratio() if m.quick_ratio() > 0.3 else 0)


def align(ts, cs):
    """For each target the index of its call, or None."""
    pick = [None] * len(ts)
    blocks = difflib.SequenceMatcher(None, [t.key or f'\0{i}' for i, t in enumerate(ts)],
                                     [c.key or f'\1{i}' for i, c in enumerate(cs)], False).get_matching_blocks()
    a = b = 0
    for x, y, n in blocks:
        gap_t, gap_c = range(a, x), range(b, y)
        if len(gap_t) == len(gap_c):
            for i, j in zip(gap_t, gap_c):
                pick[i] = j
        elif gap_t and gap_c:
            nt, nc = len(gap_t), len(gap_c)
            sim = [[similarity(ts[i], cs[j]) for j in gap_c] for i in gap_t]
            best = [[0.0] * (nc + 1) for _ in range(nt + 1)]
            for i in range(nt - 1, -1, -1):
                for j in range(nc - 1, -1, -1):
                    best[i][j] = max(best[i + 1][j], best[i][j + 1], best[i + 1][j + 1] + sim[i][j])
            i = j = 0
            while i < nt and j < nc:
                if best[i][j] == best[i + 1][j]:
                    i += 1
                elif best[i][j] == best[i][j + 1]:
                    j += 1
                else:
                    pick[gap_t[i]] = gap_c[j]
                    i, j = i + 1, j + 1
        for d in range(n):
            pick[x + d] = y + d
        a, b = x + n, y + n
    return pick


def pages(c):
    return len(PAGE_RE.split(c.text.split(b'\x02\0')[0]))


def patch_text(text, portraits):
    """The patch's text without its Vita codes, with the Steam call's portraits."""
    text = re.sub(rb'\x1f..', b'#0i', text, flags=re.S)  # the extractors take the item from the Japanese
    text = re.sub(rb'\x07.', b'', text, flags=re.S)
    text = re.split(rb'\x02?\0', text, maxsplit=1)[0]  # the rest is padding
    text = CODE_RE.sub(b'', text).replace(b'"', b"''")
    if not text.endswith(b'\x02'):
        text += b'\x02'
    parts = PAGE_RE.split(text)
    for i, p in enumerate(portraits[:len(parts)]):
        parts[i] = p + parts[i]
    return b'\x02\x03'.join(parts)


def write_call(c):
    strings = re.findall(rb'(?:[^\x01\x02]|\x02(?![\x01\x03]))+(?:\x01|\x02[\x01\x03])?|\x01|\x02[\x01\x03]', c.text)
    body = b''.join(b'            "%s",\n' % escape(s) for s in strings)
    args = (b'        %s,\n' % (c.who or b'0xFE') if c.op != b'AnonymousTalk' else b'')
    if c.op == b'NpcTalk':
        args += b'        "%s",\n' % escape(c.name)
    call = b'%s(\n%s        (\n%s        )\n    )' % (c.op, args, body)
    return call.replace(b'\n', b'\r\n')  # the extractors count on it


def faces(message):
    """The portrait codes of each page of a message."""
    return [b''.join(re.findall(rb'#\d+F', p)) for p in PAGE_RE.split(message)]


def patch(ts, cs, chest, others, jp_messages, unowned=None):
    """The final call list: (Call, source call index or None). others: the calls
    of the map's other Steam parts by key; the Vita splits some maps differently.
    jp_messages: for the portraits of lines Steam doesn't have."""
    pick, out, stats, n = align(ts, cs), [], [0, 0, 0, 0], -1
    for t, j in zip(ts, pick):
        c = cs[j] if j is not None else None
        if t.op == chest:
            out.append((c or Call(b'AnonymousTalk', b'', b'', b'(chest)\x02'), j))
            continue
        n += 1
        vita = faces(jp_messages[n]) if n < len(jp_messages) else []
        if t.who == NO_CALL:
            # A name in an NpcTalk is part of the message, and this one has none.
            t = Call(c.op, c.who, b'', t.text) if c and c.op == b'ChrTalk' else Call(t.op, b'', b'', t.text)
        if c and unowned and t.who == unowned and c.who == b'0xFE':
            c = Call(c.op, unowned, c.name, c.text)
        if c and c.key == t.key and pages(c) == pages(t) and (key(c.name) == key(t.name) or not t.name):
            stats[0] += 1
            if chest and c.op != t.op:  # SC and the 3rd go by the Japanese call's type
                c = Call(t.op, t.who, t.name or c.name, c.text)
            out.append((c, j))
        elif c:
            stats[1] += 1
            name = t.name or c.name
            op, who = (t.op, t.who) if chest and c.op != t.op else (c.op, c.who)
            out.append((Call(op, who, name if op == b'NpcTalk' else b'', patch_text(t.text, faces(c.text))), j))
        else:
            stats[2] += 1
            c = others.get(t.key) if len(t.key) > 12 else None  # not "What!?": anyone says that
            if c and pages(c) == pages(t) and any(faces(c.text)):
                out.append((Call(t.op, t.who, t.name, c.text), None))
            else:
                out.append((Call(t.op, t.who, t.name, patch_text(t.text, vita)), None))
    stats[3] = len(cs) - sum(j is not None for j in pick)
    return out, stats


def rewrite(src, cs, final):
    """The PC script with its calls replaced by the final list, in order."""
    used = {j for _, j in final if j is not None}
    out, pos, k = bytearray(), 0, 0
    for j, c in enumerate(cs):
        if j in used:
            while final[k][1] != j:  # calls the Steam script doesn't have
                out += src[pos:c.span[0]] + write_call(final[k][0]) + b'\r\n\r\n    '
                pos = c.span[0]
                k += 1
            out += src[pos:c.span[0]] + (final[k][0].src or write_call(final[k][0]))
            k += 1
        else:
            out += src[pos:c.span[0]] + b'pass'
        pos = c.span[1]
    for c, _ in final[k:]:
        out += b'\r\n\r\n    ' + write_call(c)
    # The added calls have to come before anything that follows the last one.
    return bytes(out) + src[pos:]


def r1204_messages(evo, ddir, name):
    """The English patch puts the PC version of this scene (r1204_pc) in place of
    the Vita's; the Vita's own lines are looked up in it by voice or by text."""
    en = read_messages(os.path.join(evo, 'en', ddir, 'msg', 'r1204.mbin'))
    if name == 'R1204_PC':
        return en
    jp = [read_messages(os.path.join(evo, 'jp', ddir, 'msg', n + '.mbin')) for n in ('r1204_pc', 'r1204')]
    voice = lambda m: re.findall(rb'#(\d+)V', m)[:1]
    by_text = {key(m): e for m, e in zip(jp[0], en)}
    by_voice = {voice(e)[0]: e for e in en if voice(e)}
    out = []
    for m in jp[1]:
        e = by_voice.get((voice(m) or [None])[0]) or by_text.get(key(m)) or b'\x02\0'
        spoken = set(re.findall(rb'#(\d+)V', m))
        parts = [p for p in PAGE_RE.split(e) if voice(p) and voice(p)[0] in spoken]
        if parts and len(parts) == len(PAGE_RE.split(m.split(b'\x02\0')[0])):  # the Vita's line can be shorter
            e = b'\x02\x03'.join(parts)
        out.append(e)
    return out


def main(argv):
    if len(argv) != 2 or argv[0] not in GAMES:
        sys.exit(__doc__)
    game, out = argv
    ddir, scen, chest = GAMES[game]
    pc, evo = os.path.join(DATA, 'sky-pc', game), os.path.join(DATA, 'sky-evo', game)
    os.makedirs(out, exist_ok=True)
    total = [0, 0, 0, 0]
    for path in sorted(glob.glob(os.path.join(pc, '*.*'))):
        shutil.copyfile(path, os.path.join(out, os.path.basename(path)))
    sdir = os.path.join(evo, 'jp', ddir, 'scenario', scen)
    names = {os.path.basename(p)[:-3] for p in glob.glob(os.path.join(pc, '*.py'))}
    vita = {os.path.basename(p)[:-3].upper() for p in glob.glob(os.path.join(sdir, '*.py'))}
    if game == '3rd':
        vita.add('R1204_PC')
    scripts = {}
    for path in glob.glob(os.path.join(sdir, '*.py')):
        with open(path, 'rb') as f:
            scripts[os.path.basename(path)[:-3].lower()] = f.read()
    said = line_speakers(scripts, os.path.join(evo, 'jp', ddir, 'msg'), chest)
    for name in sorted(names - vita):
        print('no Vita script:', name)
    for name in sorted(vita):
        jp = os.path.join(sdir, name.lower() + '.py')
        msg = os.path.join(evo, 'en', ddir, 'msg', name.lower() + '.mbin')
        if name == 'R1204_PC':
            jp, msg = os.path.join(evo, 'r1204_pc.py'), msg.replace('_pc', '')
        # r1204_pc is built on the map's own Steam script. Other Vita-only files are leftovers.
        path = os.path.join(pc, ('R1204' if name == 'R1204_PC' else name) + '.py')
        if not os.path.exists(path) or not os.path.exists(msg):
            print('no Steam script or message file:', name)
            continue
        with open(path, 'rb') as f:
            src = f.read()
        with open(jp, 'rb') as f:
            jp_src = f.read()
        cs = pc_calls(src)
        messages = r1204_messages(evo, ddir, name) if name.startswith('R1204') and game == '3rd' else read_messages(msg)
        main, _, part = name.lower().partition('_')
        main_src = b''
        if part.isdigit() and os.path.exists(os.path.join(os.path.dirname(jp), main + '.py')):
            with open(os.path.join(os.path.dirname(jp), main + '.py'), 'rb') as f:
                main_src = f.read()
        part = int(part) if part.isdigit() else 0
        jp_messages = read_messages(os.path.join(evo, 'jp', ddir, 'msg', name.lower() + '.mbin'))
        unowned = unowned_speaker(jp_src, main_src or jp_src, jp_messages, chest, part, said)
        if unowned:
            print(f'{name}: lines without an owner are said by {unowned.decode()}')
        ts = targets(game, jp_src, messages, part, main_src, unowned)
        others = {}
        for other in glob.glob(os.path.join(pc, name.partition('_')[0] + '*.py')):
            if os.path.normcase(other) != os.path.normcase(path):
                with open(other, 'rb') as f:
                    for c in pc_calls(f.read()):
                        others.setdefault(c.key, c)
        final, stats = patch(ts, cs, chest, others, jp_messages, unowned)
        total = [a + b for a, b in zip(total, stats)]
        if game == '3rd':
            with open(os.path.join(out, name + '-msg.csv'), 'w', encoding='cp932', newline='') as f:
                w = csv.writer(f, delimiter='|', quotechar='`', lineterminator='\n')
                for c, _ in final:
                    w.writerow([escape(x).decode('cp932') for x in (c.op, c.name, c.text)])
            if name not in names:
                shutil.copyfile(path, os.path.join(out, name + '.py'))
        else:
            with open(os.path.join(out, name + '.py'), 'wb') as f:
                f.write(rewrite(src, cs, final))
    print(f'{game}: {total[0]} calls kept, {total[1]} reworded, {total[2]} added, {total[3]} dropped')


if __name__ == '__main__':
    main(sys.argv[1:])
