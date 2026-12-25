"""Unpack the PS Vita Evolution data of Trails in the Sky FC / SC / the 3rd
(games 1-3) that sky-evo-add-choices.py and sky-evo-add-branches.py read.

For each game this reads the decrypted Vita dump's gamedata/data.psarc (and
data0.psarc, for its .txt files) and the English fan patch zip, then writes:

  OUT/<game>/jp/<data dir>/   Japanese: scenario/<n>/*.bin, msg/, text/, every .txt
  OUT/<game>/en/<data dir>/   English-patched: scenario/<n>/*.bin, msg/, text/

and decompiles the Japanese scenarios with EDDecompiler, which writes <name>.py
next to each <name>.bin in jp/<data dir>/scenario/<n>/. The archives and zips
are only read. The English archive is made by applying the patch's
data.psarc.xdelta (VCDIFF) to data.psarc in OUT/<game>/, and is deleted once
its files are out.

  game  dump          data dir  scenario  patch zip
  fc    PCSG00488dec  data      0         TLOHTITSFCE_English-*.zip
  sc    PCSG00489dec  data_sc   1         TLOHTITSSCE_English-*.zip
  3rd   PCSG00490dec  data_3rd  2         TLOHTITS3E_English-*.zip

The decompiler is EDDecompiler (github.com/AGraber/EDDecompiler) with the
PyLibs repo, both checked out in ~/Documents/programming/. It imports some
packages it only needs for other tools (aiohttp, rsa, xmltodict, ...); they
are replaced by dummy modules here. Two FC scenarios don't decompile (t0031,
t0032).

Then, from extract/ (G = OUT/fc, OUT/sc or OUT/3rd, with its data dir D and
scenario number N):

  python sky-evo-add-branches.py GAME LIVE.tsv G/jp/D/scenario/N G/en/D/scenario/N
      G/jp/D/msg G/en/D/msg G/jp/D/scenario/N OUT.sql

usage: python sky-evo-unpack.py VITA_DIR [OUT_DIR] [--game fc|sc|3rd] [--no-decompile]
  VITA_DIR holds the PCSG0048xdec/ dump folders and the patch zips.
  OUT_DIR defaults to ~/Documents/programming/Falcom/data/sky-evo.
"""
import glob
import lzma
import os
import shutil
import struct
import subprocess
import sys
import zipfile
import zlib

HOME = os.path.expanduser('~/Documents/programming')
GAMES = {
    # game: (dump folder, patch zip tag, data dir, scenario number, decompiler module, where the decompiler
    # looks for the data dir below its game path; None: the game path is the data dir itself)
    'fc': ('PCSG00488dec', 'FC', 'data', '0', 'ED6FCEvoScenarioScript', None),
    'sc': ('PCSG00489dec', 'SC', 'data_sc', '1', 'ED6SCEvoScenarioScript', None),
    '3rd': ('PCSG00490dec', '3', 'data_3rd', '2', 'ED63RDEvoScenarioScript', 'gamedata'),
}


# --- PSARC ----------------------------------------------------------------

class Psarc:
    def __init__(self, path):
        self.f = open(path, 'rb')
        hdr = self.f.read(32)
        magic, _ver, self.comp, toc_len, ent_size, n, self.block, _flags = struct.unpack('>4sI4sIIIII', hdr)
        assert magic == b'PSAR', (path, magic)
        toc = hdr + self.f.read(toc_len - 32)
        self.entries = []
        p = 32
        for _ in range(n):
            e = toc[p:p + ent_size]
            p += ent_size
            self.entries.append((struct.unpack('>I', e[16:20])[0], int.from_bytes(e[20:25], 'big'),
                                 int.from_bytes(e[25:30], 'big')))
        w = {65536: 2, 16777216: 3}.get(self.block, 4)
        zs = toc[p:]
        self.zsizes = [int.from_bytes(zs[i:i + w], 'big') for i in range(0, len(zs) - w + 1, w)]
        manifest = self.read(self.entries[0]).decode('utf-8', 'replace').split('\n')
        self.files = [(m.lstrip('/'), e) for m, e in zip(manifest, self.entries[1:])]

    def read(self, entry):
        zi, length, off = entry
        out = bytearray()
        self.f.seek(off)
        while len(out) < length:
            zsz = self.zsizes[zi] or self.block
            data = self.f.read(zsz)
            if zsz == min(self.block, length - len(out)) or self.zsizes[zi] == 0:
                out += data
            elif data[:2] in (b'\x78\xda', b'\x78\x9c', b'\x78\x01', b'\x78\x5e'):
                out += zlib.decompress(data)
            elif self.comp == b'lzma':
                out += lzma.decompress(data, format=lzma.FORMAT_ALONE)
            else:
                out += data
            zi += 1
        return bytes(out[:length])

    def extract(self, out, keep):
        n = 0
        for name, e in self.files:
            if keep(name):
                dst = os.path.join(out, name)
                os.makedirs(os.path.dirname(dst), exist_ok=True)
                with open(dst, 'wb') as f:
                    f.write(self.read(e))
                n += 1
        return n

    def close(self):
        self.f.close()


# --- VCDIFF (RFC 3284; default code table, no secondary compression) -------

def _code_table():
    t: list[tuple[int, ...]] = [(2, 0, 0, 0, 0, 0)]  # (type1, size1, mode1, type2, size2, mode2); 0 NOOP 1 ADD 2 RUN 3 COPY
    for s in [0] + list(range(1, 18)):
        t.append((1, s, 0, 0, 0, 0))
    for m in range(9):
        t.append((3, 0, m, 0, 0, 0))
        for s in range(4, 19):
            t.append((3, s, m, 0, 0, 0))
    for m in range(6):
        for a in range(1, 5):
            for c in range(4, 7):
                t.append((1, a, 0, 3, c, m))
    for m in range(6, 9):
        for a in range(1, 5):
            t.append((1, a, 0, 3, 4, m))
    for m in range(9):
        t.append((3, 4, m, 1, 1, 0))
    assert len(t) == 256
    return t


VCD_TABLE = _code_table()


def _rint(b, p):
    v = 0
    while True:
        c = b[p]
        p += 1
        v = (v << 7) | (c & 0x7f)
        if not c & 0x80:
            return v, p


def vcdiff_apply(src_path, patch, out_path):
    assert patch[:3] == b'\xd6\xc3\xc4', 'not VCDIFF'
    ind = patch[4]
    p = 5
    assert not ind & 0x03, 'secondary compression / custom code table not supported'
    if ind & 0x04:
        n, p = _rint(patch, p)
        p += n
    with open(src_path, 'rb') as src, open(out_path, 'wb') as out:
        while p < len(patch):
            wi = patch[p]
            p += 1
            seg = b''
            if wi & 0x03:
                assert not wi & 0x02, 'VCD_TARGET windows not supported'
                slen, p = _rint(patch, p)
                spos, p = _rint(patch, p)
                src.seek(spos)
                seg = src.read(slen)
            _, p = _rint(patch, p)  # delta length
            tlen, p = _rint(patch, p)
            assert patch[p] == 0, 'compressed sections not supported'
            p += 1
            dl, p = _rint(patch, p)
            il, p = _rint(patch, p)
            al, p = _rint(patch, p)
            ck = None
            if wi & 0x04:  # xdelta3 puts the adler32 before the sections
                ck = int.from_bytes(patch[p:p + 4], 'big')
                p += 4
            data = memoryview(patch)[p:p + dl]
            p += dl
            inst = patch[p:p + il]
            p += il
            addrs = patch[p:p + al]
            p += al
            t = bytearray(seg)
            base = len(seg)
            near = [0] * 4
            ni = 0
            same = [0] * 768
            dp = ip = ap = 0
            while ip < len(inst):
                op = VCD_TABLE[inst[ip]]
                ip += 1
                for typ, size, mode in ((op[0], op[1], op[2]), (op[3], op[4], op[5])):
                    if typ == 0:
                        continue
                    if size == 0:
                        size, ip = _rint(inst, ip)
                    if typ == 1:
                        t += data[dp:dp + size]
                        dp += size
                    elif typ == 2:
                        t += bytes([data[dp]]) * size
                        dp += 1
                    else:
                        here = len(t)
                        if mode == 0:
                            a, ap = _rint(addrs, ap)
                        elif mode == 1:
                            a, ap = _rint(addrs, ap)
                            a = here - a
                        elif mode < 6:
                            a, ap = _rint(addrs, ap)
                            a += near[mode - 2]
                        else:
                            a = same[(mode - 6) * 256 + addrs[ap]]
                            ap += 1
                        near[ni] = a
                        ni = (ni + 1) % 4
                        same[a % 768] = a
                        if a + size <= here:
                            t += t[a:a + size]
                        else:
                            for k in range(size):
                                t.append(t[a + k])
            w = t[base:]
            assert len(w) == tlen, (len(w), tlen)
            assert ck is None or zlib.adler32(w) == ck, 'checksum mismatch'
            out.write(w)


# --- decompiler -------------------------------------------------------------

def run_decompiler(module, game_path, folder, *extra, prepare=None):
    """Runs in its own process (python -I sky-evo-unpack.py --decompile ...)."""
    import asyncio
    import importlib.abc
    import importlib.machinery
    import runpy
    import types
    asyncio.set_event_loop(asyncio.new_event_loop())
    stub = ('xmltodict', 'aiohttp', 'rsa', 'hexdump', 'pyasn1', 'pyasn1_modules', 'Crypto', 'Cryptodome',
            'requests', 'win32api', 'win32con')

    class Dummy:
        def __init__(self, *a, **k): pass
        def __call__(self, *a, **k): return Dummy()
        def __getattr__(self, n): return Dummy()
        def __mro_entries__(self, bases): return (object,)

    class Finder(importlib.abc.MetaPathFinder, importlib.abc.Loader):
        def find_spec(self, name, path, target=None):
            if name.split('.')[0] in stub:
                return importlib.machinery.ModuleSpec(name, self, is_package=True)

        def create_module(self, spec):
            m = types.ModuleType(spec.name)
            m.__path__ = []
            m.__getattr__ = lambda n: Dummy()
            return m

        def exec_module(self, m): pass

    sys.meta_path.insert(0, Finder())
    sys.path[:0] = [os.path.join(HOME, 'EDDecompiler', 'Decompiler'), os.path.join(HOME, 'PyLibs')]
    sys.argv = [module + '.py', '--gp=' + game_path, *extra, folder]
    init = prepare() if prepare else None
    runpy.run_module(module, init_globals=init, run_name='__main__')


# --- main -------------------------------------------------------------------

def unpack(game, vita, out, decompile):
    dump, tag, ddir, scen, module, gp = GAMES[game]
    gdir = os.path.join(out, game)
    jp, en = os.path.join(gdir, 'jp'), os.path.join(gdir, 'en')
    for d in (jp, en):
        if os.path.isdir(d):
            shutil.rmtree(d)
    gamedata = os.path.join(vita, dump, 'gamedata')
    wanted = tuple(ddir + '/' + s for s in ('scenario/', 'msg/', 'text/'))

    a = Psarc(os.path.join(gamedata, 'data.psarc'))
    n = a.extract(jp, lambda m: m.startswith(wanted) or m.endswith('.txt'))
    a.close()
    a = Psarc(os.path.join(gamedata, 'data0.psarc'))
    n += a.extract(jp, lambda m: m.endswith('.txt'))
    a.close()
    print(f'{game}: {n} Japanese files')

    zips = sorted(glob.glob(os.path.join(vita, f'TLOHTITS{tag}E_English-*.zip')))
    assert zips, f'no English patch zip for {game} in {vita}'
    with zipfile.ZipFile(zips[-1]) as z:
        patch = z.read(next(i for i in z.namelist() if i.endswith('data.psarc.xdelta') and 'data0' not in i))
    tmp = os.path.join(gdir, 'data-en.psarc')
    vcdiff_apply(os.path.join(gamedata, 'data.psarc'), patch, tmp)
    a = Psarc(tmp)
    n = a.extract(en, lambda m: m.startswith(wanted))
    a.close()
    os.remove(tmp)
    print(f'{game}: {n} English files ({os.path.basename(zips[-1])})')

    if decompile:
        run_decompile_step(game, gdir, os.path.join(jp, ddir), ddir, scen, module, gp)
        if game == '3rd':
            decompile_r1204_pc(gdir, ddir, scen, module, gp)


def decompile_r1204_pc(gdir, ddir, scen, module, gp):
    """The English patch puts the PC version of one 3rd scene in place of the
    Vita's r1204; the Japanese data has its messages as r1204_pc.mbin but no
    script. Decompiles the patch's script to 3rd/r1204_pc.py."""
    tmp = os.path.join(gdir, 'r1204_pc')
    data = os.path.join(tmp, ddir)
    for src in glob.glob(os.path.join(gdir, 'jp', ddir, '**', '*.txt'), recursive=True):
        dst = os.path.join(data, os.path.relpath(src, os.path.join(gdir, 'jp', ddir)))
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        shutil.copyfile(src, dst)
    sdir = os.path.join(data, 'scenario', scen)
    os.makedirs(sdir, exist_ok=True)
    shutil.copyfile(os.path.join(gdir, 'en', ddir, 'scenario', scen, 'r1204.bin'), os.path.join(sdir, 'r1204_pc.bin'))
    run_decompile_step('3rd r1204_pc', tmp, data, ddir, scen, module, gp)
    shutil.copyfile(os.path.join(sdir, 'r1204_pc.py'), os.path.join(gdir, 'r1204_pc.py'))
    shutil.rmtree(tmp)


def run_decompile_step(game, gdir, data, ddir, scen, module, gp):
    sdir = os.path.join(data, 'scenario', scen)
    game_path, tmp = data, None
    if gp:  # a throwaway game folder with only the .txt files the decompiler looks up
        game_path = tmp = os.path.join(gdir, 'gamepath')
        for src in glob.glob(os.path.join(data, '**', '*.txt'), recursive=True):
            dst = os.path.join(tmp, gp, ddir, os.path.relpath(src, data))
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            shutil.copyfile(src, dst)
    log = os.path.join(gdir, 'decompile.log')
    try:
        # On an error the decompiler can wait for a key instead of exiting, hence the timeout.
        with open(log, 'w', encoding='utf-8') as f:
            subprocess.run([sys.executable, '-I', os.path.abspath(__file__), '--decompile', module, game_path, sdir],
                           stdin=subprocess.DEVNULL, stdout=f, stderr=subprocess.STDOUT, timeout=900, cwd=gdir,
                           env={**os.environ, 'PYTHONUTF8': '1'})
    except subprocess.TimeoutExpired:
        sys.exit(f'{game}: the decompiler hung, see {log}')
    finally:
        for name in ('fc_sn_text.json', 'text.json'):  # debug output of the decompiler
            if os.path.exists(os.path.join(gdir, name)):
                os.remove(os.path.join(gdir, name))
        if tmp:
            shutil.rmtree(tmp, ignore_errors=True)
    bins = glob.glob(os.path.join(sdir, '*.bin'))
    missing = sorted(os.path.basename(b)[:-4] for b in bins if not os.path.exists(b[:-4] + '.py'))
    if len(missing) == len(bins):
        sys.exit(f'{game}: nothing decompiled, see {log}')
    print(f'{game}: decompiled {len(bins) - len(missing)}/{len(bins)}'
          + (f', failed: {" ".join(missing)}' if missing else ''))


def main(argv):
    if argv[:1] == ['--decompile']:
        run_decompiler(*argv[1:4])
        return
    decompile = '--no-decompile' not in argv
    games = list(GAMES)
    if '--game' in argv:
        games = [argv[argv.index('--game') + 1]]
    pos = [a for i, a in enumerate(argv) if not a.startswith('--') and (i == 0 or argv[i - 1] != '--game')]
    if not pos:
        sys.exit(__doc__)
    vita = pos[0]
    out = pos[1] if len(pos) > 1 else os.path.join(HOME, 'Falcom', 'data', 'sky-evo')
    for g in games:
        unpack(g, vita, out, decompile)


if __name__ == '__main__':
    main(sys.argv[1:])
