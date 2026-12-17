"""Unpack files from a Falcom .p3a archive (Kuro engine: Ys X, Daybreak).

    python p3a-extract.py ARCHIVE OUTDIR [PREFIX ...]

Writes every file whose path starts with one of the PREFIXes (all files if
none are given) under OUTDIR, keeping the archive's paths. Needs the
`zstandard` package.

Format (version 1200, as in Ys X): an 8-byte magic `PH3ARCV\\0`, u32 flags,
u32 version, u64 file count, a 16-byte hash, u32 unknown and u32 entry size;
then one entry per file: a 256-byte NUL-padded path, then u64 compression,
compressed size, uncompressed size, offset and two hashes. Flag bit 0 means
a zstd dictionary follows the table (`P3ADICT\\0`, u64 size, data).
Compression 0 is stored, 1 lz4, 2 zstd, 3 zstd with the dictionary.
"""

import os
import struct
import sys

import zstandard


def read_toc(f):
    magic, flags, version, count = struct.unpack('<8sIIQ', f.read(24))
    if magic != b'PH3ARCV\0':
        sys.exit(f'not a p3a archive: {magic!r}')
    if version != 1200:
        sys.exit(f'unsupported p3a version {version}')
    f.read(16)
    _, entry_size = struct.unpack('<II', f.read(8))
    entries = []
    for _ in range(count):
        e = f.read(entry_size)
        name = e[:256].split(b'\0')[0].decode()
        comp, csize, usize, offset = struct.unpack('<4Q', e[256:288])
        entries.append((name, comp, csize, usize, offset))
    dictionary = None
    if flags & 1:
        if f.read(8) != b'P3ADICT\0':
            sys.exit('expected a zstd dictionary after the file table')
        size, = struct.unpack('<Q', f.read(8))
        dictionary = zstandard.ZstdCompressionDict(f.read(size))
    return entries, dictionary


def unpack(f, entry, dictionary):
    name, comp, csize, usize, offset = entry
    f.seek(offset)
    data = f.read(csize)
    if comp == 0:
        return data
    if comp == 1:
        import lz4.block
        return lz4.block.decompress(data, uncompressed_size=usize)
    if comp in (2, 3):
        d = zstandard.ZstdDecompressor(dict_data=dictionary if comp == 3 else None)
        return d.decompress(data, max_output_size=usize)
    sys.exit(f'{name}: unknown compression {comp}')


def main():
    if len(sys.argv) < 3:
        sys.exit(__doc__)
    archive, outdir, prefixes = sys.argv[1], sys.argv[2], tuple(sys.argv[3:])
    n = 0
    with open(archive, 'rb') as f:
        entries, dictionary = read_toc(f)
        for entry in entries:
            name = entry[0]
            if prefixes and not name.startswith(prefixes):
                continue
            data = unpack(f, entry, dictionary)
            if len(data) != entry[3]:
                sys.exit(f'{name}: got {len(data)} bytes, expected {entry[3]}')
            path = os.path.join(outdir, *name.split('/'))
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, 'wb') as out:
                out.write(data)
            n += 1
    print(f'{n} files', file=sys.stderr)


if __name__ == '__main__':
    main()
