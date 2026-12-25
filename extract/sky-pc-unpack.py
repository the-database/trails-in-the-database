"""Unpack and decompile the English PC (Steam) scenario scripts of Trails in the
Sky FC / SC / the 3rd (games 1-3), which 1-skyfc / 2-skysc / 3-sky3rd read.

  game  source                                writes
  fc    books_raw/skyfc/ED6_DT01.dat + .dir   OUT/fc/<NAME>._SN and <NAME>.py
  sc    books_raw/skysc/ED6_DT21.dat + .dir   OUT/sc/...
  3rd   books_raw/sky3rd/ED6_DT21.dat + .dir  OUT/3rd/...

The archives sit in each game's install folder and are only read. The
decompiler setup is shared with sky-evo-unpack.py.

usage: python sky-pc-unpack.py [fc|sc|3rd ...] [--out DIR]
  OUT defaults to ~/Documents/programming/Falcom/data/sky-pc.
"""
import glob
import importlib.util
import os
import struct
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
HOME = os.path.expanduser('~/Documents/programming')
GAMES = {
    'fc': ('skyfc', 'ED6_DT01', 'ED6FCScenarioScript'),
    'sc': ('skysc', 'ED6_DT21', 'ED6SCScenarioScript'),
    '3rd': ('sky3rd', 'ED6_DT21', 'ED63RDScenarioScript'),
}


def decompress_bytes(b, p, end, out):
    """A byte-coded chunk, b[p:end]; appends to out."""
    while p < end:
        c = b[p]
        p += 1
        if c & 0x80:
            off, run = (c & 0x1F) << 8 | b[p], (c >> 5 & 3) + 4
            p += 1
            while p < end and b[p] & 0xE0 == 0x60:
                run += b[p] & 0x1F
                p += 1
            for _ in range(run):
                out.append(out[-off])
        elif c & 0x40:
            run = c & 0xF
            if c & 0x10:
                run = run << 8 | b[p]
                p += 1
            out += b[p:p + 1] * (run + 4)
            p += 1
        else:
            run = c & 0x1F
            if c & 0x20:
                run = run << 8 | b[p]
                p += 1
            out += b[p:p + run]
            p += run


def decompress_bits(b, p, out):
    """A bit-coded chunk starting at b[p]; appends to out."""
    flags, bits = b[p + 1], 8
    p += 2

    def flag():
        nonlocal flags, bits, p
        if bits == 0:
            flags, bits = b[p] | b[p + 1] << 8, 16
            p += 2
        f = flags & 1
        flags >>= 1
        bits -= 1
        return f

    def number(n):
        v = 0
        for _ in range(n):
            v = v << 1 | flag()
        return v

    while True:
        if not flag():
            out.append(b[p])
            p += 1
            continue
        if flag():
            off = number(5) << 8
            off |= b[p]
            p += 1
            if off == 0:
                return
            if off == 1:
                n = number(1)
                run = number(4)
                if n:
                    run = run << 8 | b[p]
                    p += 1
                out += b[p:p + 1] * (run + 14)
                p += 1
                continue
        else:
            off = b[p]
            p += 1
        for run in (2, 3, 4, 5):
            if flag():
                break
        else:
            if flag():
                run = number(3) + 6
            else:
                run = b[p] + 14
                p += 1
        for _ in range(run):
            out.append(out[-off])


def decompress(b):
    out, p = bytearray(), 0
    while True:
        size = struct.unpack_from('<H', b, p)[0]
        if b[p + 2]:
            decompress_bytes(b, p + 2, p + size, out)
        else:
            decompress_bits(b, p + 2, out)
        p += size
        more = b[p]
        p += 1
        if not more:
            return bytes(out)


def read_archive(base):
    """Yields (name, data) for every non-empty entry of base.dir/.dat."""
    with open(base + '.dir', 'rb') as f:
        index = f.read()
    with open(base + '.dat', 'rb') as f:
        dat = f.read()
    assert index[:6] == b'LB DIR' and dat[:6] == b'LB DAT', base
    for i in range(16, len(index) - 0x23, 0x24):
        name = index[i:i + 16].split(b'\0')[0].decode('ascii')
        size, offset = struct.unpack_from('<I', index, i + 24)[0], struct.unpack_from('<I', index, i + 32)[0]
        if size and not name.startswith('/'):
            yield name.replace(' ', ''), decompress(dat[offset:offset + size])


def load_evo():
    spec = importlib.util.spec_from_file_location('sky_evo_unpack', os.path.join(HERE, 'sky-evo-unpack.py'))
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def prepare(src):
    """What the PC decompiler modules need but don't set up themselves."""
    from Base import ED6FCBase

    class Names(list):
        """Sprite archives that aren't in books_raw: number their files."""
        def __getitem__(self, i):
            return '%04X' % i

    for i in range(0x100):
        ED6FCBase.DatFileNameTable['ED6_DT%02X' % i] = Names()
    return {'gp': src}


def run(game, out):
    folder, archive, _ = GAMES[game]
    src = os.path.join(HOME, 'books_raw', folder)
    dst = os.path.join(out, game)
    os.makedirs(dst, exist_ok=True)
    for f in glob.glob(os.path.join(dst, '*._SN')) + glob.glob(os.path.join(dst, '*.py')):
        os.remove(f)
    n = 0
    for name, data in read_archive(os.path.join(src, archive)):
        with open(os.path.join(dst, name.upper()), 'wb') as f:
            f.write(data)
        n += 1
    print(f'{game}: {n} files unpacked', flush=True)
    log = os.path.join(out, game + '-decompile.log')
    with open(log, 'w', encoding='utf-8') as f:
        subprocess.run([sys.executable, '-I', os.path.abspath(__file__), '--decompile', game, src, dst],
                       stdin=subprocess.DEVNULL, stdout=f, stderr=subprocess.STDOUT, timeout=900, cwd=dst,
                       env={**os.environ, 'PYTHONUTF8': '1'})
    for path in glob.glob(os.path.join(dst, '*.py')):  # the FC and SC modules write UTF-8; the extractors read cp932
        with open(path, 'rb') as f:
            data = f.read()
        if data.startswith(b'\xef\xbb\xbf'):
            head, sep, body = data.decode('utf-8-sig').partition('BuildStringList(')
            assert sep, path
            # The header has the decompiler's own (Chinese) name for the map in a comment.
            data = head.encode('cp932', 'replace') + (sep + body).encode('cp932')
            with open(path, 'wb') as f:
                f.write(data)
    missing = [os.path.basename(s)[:-4] for s in sorted(glob.glob(os.path.join(dst, '*._SN')))
               if not os.path.exists(s[:-4] + '.py')]
    print(f'{game}: decompiled {n - len(missing)}/{n}' + (f', failed: {" ".join(missing[:20])}' if missing else ''))


def main(argv):
    if argv[:1] == ['--decompile']:
        game, src, dst = argv[1:]
        load_evo().run_decompiler(GAMES[game][2], src, dst, '--cp=932', prepare=lambda: prepare(src))
        return
    out = os.path.join(HOME, 'Falcom', 'data', 'sky-pc')
    if '--out' in argv:
        i = argv.index('--out')
        out = os.path.abspath(argv[i + 1])
        del argv[i:i + 2]
    for game in argv or GAMES:
        run(game, out)


if __name__ == '__main__':
    main(sys.argv[1:])
