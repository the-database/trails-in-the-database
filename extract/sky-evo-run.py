"""Build the full script SQL for Trails in the Sky FC / SC / the 3rd (games
1-3) from game files. Never reads the database.

  1. sky-pc-align.py lines the Steam scripts up with the Vita version
  2. 1-skyfc / 2-skysc / 3-sky3rd-extractscripts-database.py make the rows, in
     a temporary folder laid out the way they expect
  3. sky-evo-add-choices.py adds the choices
  4. sky-evo-add-branches.py tags the lines that follow a choice

Reads, all under ~/Documents/programming/:
  Falcom/data/sky-evo/<game>/   from sky-evo-unpack.py (Vita, and its English patch)
  Falcom/data/sky-pc/<game>/    from sky-pc-unpack.py (Steam)
  books_raw/skyfc/ED6_DT02/T_NAME  ._DT, books_raw/skysc/ED6_DT22/T_NAME  ._DT

usage: python sky-evo-run.py fc|sc|3rd     -> skyfc.sql / skysc.sql / sky3rd.sql
       --keep DIR leaves the temporary folder, with the extractor's log, in DIR
"""
import importlib.util
import os
import re
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
HOME = os.path.expanduser('~/Documents/programming')
DATA = os.path.join(HOME, 'Falcom', 'data', 'sky-evo')
GAMES = {'fc': ('1', 'data', '0'), 'sc': ('2', 'data_sc', '1'), '3rd': ('3', 'data_3rd', '2')}
# game: extractor, its output, folder prefix, Vita title id, Steam name table and where it goes
EXTRACTORS = {
    'fc': ('1-skyfc', 'snkfcevo.sql', 'FC', 'PCSG00488', 'skyfc/ED6_DT02', 'ED6_DT02'),
    'sc': ('2-skysc', 'snkscevo.sql', 'SC', 'PCSG00489', 'skysc/ED6_DT22', 'SC-PC-USA-text'),
    '3rd': ('3-sky3rd', 'snk3rdevo.sql', 'TC', 'PCSG00490', None, None),
}
# Rows of test and unused maps the site has never had, as (map, first row).
SKIP = {'fc': {'t0001': 26, 't4214': 1}, 'sc': {'t0031': 6, 't0032': 1}, '3rd': {}}
# Speakers the scripts don't give: the name set for someone else is still in
# place, or no call shows the line. (map, row before choices): English, Japanese.
SPEAKERS = {
    'sc': {
        ('t0121', 585): ('Estelle', 'エステル'), ('t0121', 586): ('Kloe', 'クローゼ'),
        ('t0121', 604): ('Agate', 'アガット'), ('t0121', 605): ('Olivier', 'オリビエ'),
        ('t0121', 606): ('Zin', 'ジン'), ('t0121', 607): ('Kloe', 'クローゼ'), ('t0121', 608): ('Tita', 'ティータ'),
        ('t0121_1', 146): ('Estelle', 'エステル'), ('t0121_1', 147): ('Kloe', 'クローゼ'),
        ('t2130', 298): ('Kevin', 'ケビン'), ('t2130_1', 240): ('Eletta', 'エレッタ'), ('t2513', 29): ('Kloe', 'クローゼ'),
    },
}
COLS = ['game_id', 'fname', 'scene', 'row', 'eng_chr_name', 'eng_search_text', 'eng_html_text', 'jpn_chr_name',
        'jpn_search_text', 'jpn_html_text', 'op_name', 'pc_icon_html', 'evo_icon_html']
TSV_ESCAPES = {'\\': '\\\\', '\t': '\\t', '\n': '\\n', '\r': '\\r', '\b': '\\b', '\f': '\\f', '\v': '\\v'}


def load(name):
    spec = importlib.util.spec_from_file_location(name.replace('-', '_'), os.path.join(HERE, name + '.py'))
    assert spec and spec.loader
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def write_tsv(path, rows):
    """Rows as the TSV sky-evo-add-choices.py's read_live() takes."""
    with open(path, 'w', encoding='utf-8', newline='') as f:
        for k, vals in enumerate(rows):
            row = [str(k + 1)]  # id: not used, but read_live() expects it first
            for v in vals:
                row.append('\\N' if v is None else re.sub(r'[\\\t\n\r\x08\f\v]', lambda m: TSV_ESCAPES[m.group(0)], v))
            f.write('\t'.join(row) + '\n')


def sql_to_tsv(sql_path, tsv_path, n_cols):
    """The rows of sky-evo-add-choices.py's SQL as the TSV its read_live() takes."""
    with open(sql_path, encoding='utf-8', newline='') as f:
        text = f.read()
    text = text[text.index(' values\n'):]
    vals = [None if m.group(1) is None else m.group(1).replace("''", "'")
            for m in re.finditer(r"'((?:[^']|'')*)'|null", text)]
    assert len(vals) % n_cols == 0, (len(vals), n_cols)
    write_tsv(tsv_path, (vals[k:k + n_cols] for k in range(0, len(vals), n_cols)))


def write_words(patched, path):
    """The word list the extractors join words split over two lines with
    ("tech-" + "nology"): every word of the game's own text."""
    words = set()
    for name in os.listdir(patched):
        if name.endswith(('.py', '.csv')):
            with open(os.path.join(patched, name), encoding='cp932', errors='ignore') as f:
                words.update(re.findall(r"(?<![\w-])[A-Za-z]{4,}(?![\w-])", re.sub(r'\\x..', ' ', f.read())))
    with open(path, 'w', encoding='ascii') as f:
        f.write('\n'.join(sorted(words)) + '\n')


def names(scenario):
    i = scenario.rfind(b'@FileName')
    return scenario[i:].split(b'\0') if i >= 0 else []


def extract(game, ws):
    """Lay out the extractor's input in ws, run it and return its rows."""
    script, sql, prefix, title, table, table_dir = EXTRACTORS[game]
    _, ddir, scen = GAMES[game]
    jp = os.path.join(DATA, game, 'jp', ddir)
    vita = os.path.join(ws, prefix + '-VITA-JPN-SOURCE', title + '.VPK', 'gamedata', ddir)
    for sub in ('msg', 'text', os.path.join('scenario', scen)):
        shutil.copytree(os.path.join(jp, sub), os.path.join(vita, sub))
    if game == '3rd':
        shutil.copy(os.path.join(DATA, game, 'r1204_pc.py'), os.path.join(vita, 'scenario', scen))
    if table:
        os.makedirs(os.path.join(ws, table_dir))
        shutil.copyfile(os.path.join(HOME, 'books_raw', table, 'T_NAME  ._DT'), os.path.join(ws, table_dir, 't_name._dt'))
    os.makedirs(os.path.join(ws, 'out'))
    patched = os.path.join(ws, prefix + '-PC-USA-patched')
    env = dict(os.environ, PYTHONUTF8='1')
    subprocess.run([sys.executable, os.path.join(HERE, 'sky-pc-align.py'), game, patched], check=True, env=env)
    write_words(patched, os.path.join(ws, 'en_US-words.txt'))
    if game == 'fc':
        # 1-skyfc pairs Japanese with English names by position. The Vita scripts
        # stand in for the Japanese PC ones where the two lists are as long.
        jpn = os.path.join(ws, 'FC-PC-JPN', 'ED6_DT01')
        os.makedirs(jpn)
        for f in os.listdir(os.path.join(jp, 'scenario', scen)):
            eng = os.path.join(patched, f[:-4] + '._SN')
            if f.endswith('.bin') and os.path.exists(eng):
                with open(os.path.join(jp, 'scenario', scen, f), 'rb') as a, open(eng, 'rb') as b:
                    vita_script, steam_script = a.read(), b.read()
                if len(names(vita_script)) == len(names(steam_script)) > 0:
                    with open(os.path.join(jpn, f[:-4] + '   ._SN'), 'wb') as g:
                        g.write(vita_script)
    with open(os.path.join(ws, 'extract.log'), 'w', encoding='utf-8') as log:
        subprocess.run([sys.executable, os.path.join(HERE, script + '-extractscripts-database.py')],
                       cwd=ws, env=env, stdout=log, stderr=log, check=True)
    with open(os.path.join(ws, sql), encoding='utf-8') as f:  # \r\n -> \n: strip_trailers() expects \n
        text = f.read()
    rows = []
    for m in re.finditer(r"insert into script \(([^)]*)\) values\n\(((?:'(?:[^']|'')*',?)+)\);\n", text):
        vals = [v.replace("''", "'") for v in re.findall(r"'((?:[^']|'')*)'", m.group(2))]
        row = dict(zip(m.group(1).split(', '), vals))
        row.setdefault('scene', None)
        rows.append(row)
    assert len(rows) == text.count('insert into script'), 'unread rows'
    by_place = {(r['fname'], int(r['row'])): r for r in rows}
    for place, (eng, jpn) in SPEAKERS.get(game, {}).items():
        assert by_place[place]['eng_chr_name'] in ('', 'Aina'), place  # else the rows have moved
        by_place[place].update(eng_chr_name=eng, jpn_chr_name=jpn)
    return [r for r in rows if int(r['row']) < SKIP[game].get(r['fname'], 1 << 30)]


def main(argv):
    keep = None
    if '--keep' in argv:
        i = argv.index('--keep')
        keep = os.path.abspath(argv[i + 1])
        argv = argv[:i] + argv[i + 2:]
    if len(argv) != 1 or argv[0] not in GAMES:
        sys.exit(__doc__)
    game_id, ddir, scen = GAMES[argv[0]]
    g = os.path.join(DATA, argv[0])
    jp, en = os.path.join(g, 'jp', ddir), os.path.join(g, 'en', ddir)
    dirs = [os.path.join(jp, 'scenario', scen), os.path.join(en, 'scenario', scen),
            os.path.join(jp, 'msg'), os.path.join(en, 'msg')]
    for p in dirs + [os.path.join(HOME, 'Falcom', 'data', 'sky-pc', argv[0])]:
        if not os.path.exists(p):
            sys.exit('missing ' + p)
    choices, branches = load('sky-evo-add-choices'), load('sky-evo-add-branches')
    with tempfile.TemporaryDirectory() as tmp:
        ws = keep or os.path.join(tmp, 'ws')
        os.makedirs(ws)  # stops if --keep names a folder that exists
        print('== base rows')
        rows = extract(argv[0], ws)
        print(len(rows), 'rows')
        base, sql, tsv = (os.path.join(tmp, n) for n in ('base.tsv', 'choices.sql', 'choices.tsv'))
        write_tsv(base, ([r[c] for c in COLS] for r in rows))
        print('== choices')
        choices.main([game_id, base] + dirs + [sql, '--exclude', 't0001'])  # t0001*: developer test maps
        sql_to_tsv(sql, tsv, len(choices.OUT_COLS))
        print('== branches')
        branches.main([game_id, tsv] + dirs + [dirs[0], f'sky{argv[0]}.sql'])


if __name__ == '__main__':
    main(sys.argv[1:])
