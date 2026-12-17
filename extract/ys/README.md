# Ys extract scripts

Extractors for the Ys site, a sibling of Trails in the Database on the same
API and frontend code. The Ys database has the same schema as `trails`, so
the output loads the same way; only the data differs.

## Game ids

A game's id is its number in the series (Origin, set before Ys I, is 0),
plus 100 for each version of that number already on the site: a second
Ys X would be 110, a third 210. Ids never change. Which version of a number
is the main one is kept apart: the others have `game.remake_of` set to it,
and `MAIN_VERSION` in the web repo's `src/sites/ys/series.js` names it when
it isn't the plain number.

## Portraits

`ys-portraits.py <game>` saves every face at 512x512, sharp in the site's
128px cell up to 4x pixel density (phones). Faces smaller than that go
through a 4x upscaling model first: set `MANGAJANAI_DIR` to a
[mangajanai CLI](https://github.com/the-database/MangaJaNaiCLI) folder
holding `UPSCALE_MODEL` in its `models/`. Without it they are only resized,
which is blurrier. The extractors link each image as `<name>.webp?v=2`;
images are cached for a year, so bump the `?v=` in every `PORTRAIT_HTML`
when the images change.

## Ys Origin (game 0)

Origin's data is in NNI archives (`.na`/`.ni`), which Kyuuhachi's
[nani.py](https://gist.github.com/Kyuuhachi/42b6acd38a99f7cc8d924286617a9c02)
unpacks (`-X utf8` keeps its console output from failing on Windows; it is
slow without numpy). `R` is the install's `release` folder:

```
python -X utf8 nani.py -o ~/Documents/programming/Falcom/data/yso/data "$R/data.ni"
python -X utf8 nani.py -o ~/Documents/programming/Falcom/data/yso/data_us "$R/data_us.ni"
python 0-origin-extractscripts-database.py   # -> origin.sql, origin-places.sql, origin-game.sql
```

The extractor only reads `map/**/*.xso` and `misc/`. Its docstring describes
the compiled script format, which Felghana and Ys VI share. About 1% of rows
have no speaker: the protagonist's lines in a branch for "anyone but
Yunica". There are no place names (they exist only in the English program).
Roo speech (about 240 rows) is in the Roo's own runes in the game, so its
HTML is a `<span class="roo roo-runes">` that the site sets in those runes,
showing the letters when clicked. The font is made from the game's glyphs by
`ys-roo-font.py` (needs `magick`; its docstring has the letter and emoticon
mapping, from the program); copy its `yso-roo.woff` to the frontend's
`src/sites/ys/fonts/` with Ys II's `ys2-roo.woff`:

```
python ys-roo-font.py   # -> yso-roo.woff, ys2-roo.woff
```

Portraits: each line names a face of its speaker, an image in the
character's `ani/f_<cast>.aia` in `data.ni`. `ys-portraits.py` reads them
from the archive itself (`YSO_DIR`, default the Steam folder) and decodes
them (its docstring describes the format). Run it before the extractor, in
the same folder: the extractor only names images it finds in `itp/0/`. Copy
`itp/0/` to the site root:

```
python ys-portraits.py origin   # -> itp/0/f_<cast>_<face>.webp (220 files; takes a few minutes)
python 0-origin-extractscripts-database.py
```

About three rows in four have one. Narration, Eolia's voice and the Roo have
none.

## Ys I Chronicles (game 1)

The Steam "Ys I & II Chronicles+" has no Japanese, so the Japanese comes from
the Japanese Windows "Ys I&II Chronicles" (2009) disc. Put four files in
`~/Documents/programming/Falcom/data/ys1` (or `YS1_DATA`):

```
en/scena.dat    # etc/scena.dat from the Steam release/data_ys1.ni (nani.py, as for Origin)
en/ys1plus.exe  # the Steam program
jp/ys1data.dat  # the disc's YsC/ys1data.dat
jp/ys1c.exe     # the disc's YsC/ys1c.exe
python 1-ys1-extractscripts-database.py   # -> ys1.sql, ys1-places.sql, ys1-game.sql
```

The strings are in `scena.dat` (lightly scrambled); speakers come from an
event table compiled into each program. The docstring describes both. Ys I
has no script files, so a "file" here is a run of conversations led by one
character, named after them ("0412_doctor_bludo"), and that name is its
place name. Rows without a speaker are narration and menu choices.

Portraits: the game shows no faces in dialogue, but its event pictures and
shop scenes draw the main people and the shopkeepers, in two sets of art the
player chooses between: Complete (2001) and Chronicles (2009).
`ys-portraits.py ys1` crops the faces of both from the Steam install's
`release/data_ys1.ni` (`YS1_DIR`, default the Steam "Ys I" folder), as
`cp_<face>` and `ch_<face>`, and the extractor's `FACES` says whose face each
is. Complete goes in `pc_icon_html`, the default, and Chronicles in
`evo_icon_html`, the site's switch (as for Trails' Evolution faces). Run it
before the extractor, in the same folder, and copy `itp/1/` to the site root:

```
python ys-portraits.py ys1   # -> itp/1/{cp,ch}_{ev_<n>,shop_<n>}.webp (34 files)
python 1-ys1-extractscripts-database.py
```

About half the rows have one; most townsfolk have no picture.

## Ys II Chronicles (game 2)

English from the Steam release, Japanese from the same disc as Ys I. Put
three files in `~/Documents/programming/Falcom/data/ys2` (or `YS2_DATA`):

```
en/ys2_libre.ys2  # the Steam release/ys2_libre.ys2
en/ys2plus.exe    # the Steam ys2plus.exe
jp/libre.ys2      # the disc's YsC/DATA2/libre.ys2
python 2-ys2-extractscripts-database.py   # -> ys2.sql, ys2-places.sql, ys2-game.sql
```

`libre.ys2` holds all the text and the event bytecode, scrambled; speakers
come from the bytecode's message calls and a name table in the Steam program.
The docstring describes the format. Files are grouped as for Ys I. About 1,500
lines the program picks itself (mostly gift and fire-magic reactions) have no
speaker and go in "reactions" files. Roo speech (#R#, about 20 rows) is a
`<span class="roo roo-runes roo-ys2">`, shown in the Roo runes until
clicked: Ys II has the same runes as Origin, so `ys-roo-font.py` also makes
its font (`ys2-roo.woff`) from Origin's glyphs.

Portraits: as for Ys I, in both sets of art. Ys II's people are drawn in its
shop scenes (Lilia at home, her mother Banoa, Guido, Jade, Nurse Sarina,
Dr. Flair, Regg and Zalem) and its event pictures (Tarf, Gorto, Keith,
Maria, Goban, Luta Gemma, Dalles, Feena and Reah); `ys-portraits.py ys2`
crops them from the Steam install's `release/data_ys2.ni` (`YS2_DIR`,
default the Steam "Ys II" folder), with the palettes in `init/colorf.pal` and
`init/color.pal` (an event picture's block is picked by the game program, so
the script lists them), and the extractor's `FACES` says whose face each is.
Run it before the extractor, in the same folder, and copy `itp/2/` to the
site root:

```
python ys-portraits.py ys2   # -> itp/2/{cp,ch}_{shop,event}_<n>.webp (34 files)
python 2-ys2-extractscripts-database.py
```

Over one row in five has one.

## Ys: The Oath in Felghana (game 3)

Felghana's archives unpack the same way, into
`~/Documents/programming/Falcom/data/ysf`; here `data.ni` is the English and
`data_us.ni` the Japanese:

```
python -X utf8 nani.py -o ~/Documents/programming/Falcom/data/ysf/data "$R/data.ni"
python -X utf8 nani.py -o ~/Documents/programming/Falcom/data/ysf/data_us "$R/data_us.ni"
python 3-felghana-extractscripts-database.py   # -> felghana.sql, felghana-places.sql, felghana-game.sql
```

Its scripts are an older version of Origin's format, described in the
extractor's docstring. The English rewrote a few scenes' branches; where a
block's lines don't match in number, its lines go in as rows in one
language (about 170 rows). Place names are the developers' map names from
`map/scenelist.sl`, translated ("Town Road", "Quarry 1-2").

Portraits work as in Origin: each line names a face of its speaker, an image
in `ani/f_<cast>.aia`, here in the Japanese archive `data_us.ni`.
`ys-portraits.py` reads them from the archive (`YSF_DIR`, default the Steam
folder); run it before the extractor, in the same folder, and copy `itp/3/`
to the site root:

```
python ys-portraits.py felghana   # -> itp/3/f_<cast>_<face>.webp (78 files)
python 3-felghana-extractscripts-database.py
```

About nine rows in ten have one. Narration, lines with no face (face -1) and
the bosses of the added stages, which have no portrait, have none.

## Ys: Memories of Celceta (game 4)

`4-celceta-extractscripts-database.py` also reads the Steam install directly
(`YSC_DIR`, default the Steam folder). The scripts are compiled, but simply:
the extractor decodes them itself, and its docstring describes the format.
Speaker names come from each map's file, except the party's, which it lists.
Celceta is a retelling of Ys IV, hence id 4.

```
python 4-celceta-extractscripts-database.py   # -> celceta.sql, celceta-places.sql, celceta-game.sql
```

Portraits: a dialogue box with a portrait opens with a face code, and the
image is `visual/f_<code>.itp` (raw 32-bit pixels). `ys-portraits.py`
converts them to 320x320 WebP with ImageMagick (`magick` on the PATH, or
`MAGICK`); the extractor names them in `pc_icon_html` with class `itp-ys`.
Copy `itp/4/` to the site root:

```
python ys-portraits.py celceta   # -> itp/4/f_<code>.webp (254 files, about 4 MB; takes a few minutes)
```

About half the rows have one: the party and the named characters, as in the
game. Adol's lines, narration and minor characters have none.

## Ys V: Lost Kefin, Kingdom of Sand (game 5)

The Japanese is the Super Famicom cartridge; the English is the Aeon Genesis
fan translation (v1.00), which the extractor applies in memory. Point it at
the headerless Japanese dump (CRC32 `5E08C48C`) and at Aeon Genesis's
`ys5.ips`, or the `ys5.zip` it comes in:

```
YS5_ROM=path/to/ys5.sfc YS5_PATCH=path/to/ys5.zip python 5-ys5-extractscripts-database.py   # -> ys5.sql, ys5-places.sql, ys5-game.sql
```

It reads nothing else. The docstring describes the ROM: compressed map and
event modules, the 16-bit Japanese text and its font table, and the English
patch's one-byte text, paired through the pointers in each module's code. A
file is a module (`m0305`: bank 3, block 5). Only a few modules show a place
caption, so most files have no place name; rows without a speaker are
narration, signs, choices and nameless townsfolk.

## Ys VI: The Ark of Napishtim (game 6)

Ys VI unpacks like Origin (`data.ni` is Japanese, `data_us.ni` English):

```
python -X utf8 nani.py -o ~/Documents/programming/Falcom/data/ys6/data "$R/data.ni"
python -X utf8 nani.py -o ~/Documents/programming/Falcom/data/ys6/data_us "$R/data_us.ni"
python 6-ys6-extractscripts-database.py   # -> ys6.sql, ys6-places.sql, ys6-game.sql
```

It is the Felghana extractor with Ys VI's differences (cast table entry size,
the player-name codes in both languages, unused untranslated script copies
skipped); the docstring lists them. Only `map/` and `misc/` are read.
Places are the map names.

Portraits are as in Felghana, from `ani/f<cast>.aia` (no underscore) in
`data.ni` (`YS6_DIR`, default the Steam folder). Ernst, Gash and the Romun
soldiers speak as other cast entries than their portraits' (the extractor's
`FACE_FILES`). Run `ys-portraits.py` first and copy `itp/6/` to the site root:

```
python ys-portraits.py ys6   # -> itp/6/f_<cast>_<face>.webp (79 files)
python 6-ys6-extractscripts-database.py
```

About nine rows in ten have one. Narration, lines with no face and
swimsuit Olha (no portrait of her own) have none.

## Ys SEVEN (game 7)

Reads the Steam install directly (`YS7_DIR`); nothing needs unpacking:

```
python 7-ys7-extractscripts-database.py   # -> ys7.sql, ys7-places.sql, ys7-game.sql
```

The text is in `lang/<en|ja>/text/script.dbin` tables that the compiled
scripts (Celceta's format) name by row; the two languages pair exactly by
row. Speakers come from name boxes, face codes and each map's `.arg` NPC
list; the docstring has the order. NPCs often have a personal name in
English and a description in Japanese ("Michael Wootton" / 熱心な学者), as in
the game.

Portraits work as Celceta's: the box's face code names `visual/f_<code>.itp`,
here compressed 8-bit images (ITP 1004) that `ys-portraits.py` decodes
itself (its docstring describes the format). It crops them to frame the
faces as Celceta's are. Copy `itp/7/` to the site root:

```
python ys-portraits.py ys7   # -> itp/7/f_<code>.webp (178 files; takes a few minutes)
```

Half the rows have one: the party and the named characters. Adol's lines,
narration and the townsfolk have none.

## Ys VIII: Lacrimosa of Dana (game 8)

`8-ys8-extractscripts-database.py` reads the Steam install directly: Ys VIII
ships its scripts as source, with English in per-file translation tables, so
there is nothing to unpack or decompile. Its docstring describes the inputs.
The install path is `YS8_DIR` if set, else the default Steam folder.

```
python 8-ys8-extractscripts-database.py   # -> ys8.sql, ys8-places.sql, ys8-game.sql
```

It prints coverage to stderr: rows, strings with no translation, and speakers
it could not name. Lines spoken by `LEADER` (the character the player
controls) stay unnamed unless voiced.

Portraits: the game shows no faces in dialogue, so they come from the
character notebook's drawings (`visual/chara/dr_<name>.itp`, BC7 in ITP
version 5), cropped to the face. `ys-portraits.py ys8` converts them
(`YS8_DIR`, as for the extractor); run it before the extractor, in the same
folder, and copy `itp/8/` to the site root:

```
python ys-portraits.py ys8   # -> itp/8/dr_<name>.webp (38 files, about 1 MB)
python 8-ys8-extractscripts-database.py
```

A line takes the drawing whose notebook name (`text/{ja,en}/drchara.csv`)
is its speaker's, so about four rows in five have one. Titles and aliases
("Goddess Dana", "Guard Rastell", "???") and the townsfolk and Eternians
with no notebook entry get none. Ura's drawing is the robed one: the
unmasked one would give away who Ura is.

## Ys IX: Monstrum Nox (game 9)

Reads the Steam install directly (`YS9_DIR`): Japanese from `script/` and
`text/`, English from `script_en/` and `text_en/`:

```
python 9-ys9-extractscripts-database.py   # -> ys9.sql, ys9-places.sql, ys9-game.sql
```

The scripts are Celceta's compiled format with three small changes (the
docstring lists them); both languages have the same dialogue commands in the
same order. Active Voice is one more file, `active_voice`, read from
compressed tables the extractor decompresses itself. About 3% of spoken
lines have no speaker, mostly the townsfolk's shared remarks.

Portraits: a few boxes name a dialogue face (`visual/talkface/`); a speaker
who has one keeps it on their other lines, and everyone else takes their
picture from the character or quest notebook (`visual/topic/`), by the name
`text/name.csv` gives it. `ys-portraits.py ys9` converts them (`YS9_DIR`, as
for the extractor); run it before the extractor, in the same folder, and copy
`itp/9/` to the site root:

```
python ys-portraits.py ys9   # -> itp/9/{f_<face>,ps_<label>,qs_<label>}.webp (80 files, about 1 MB)
python 9-ys9-extractscripts-database.py
```

About five rows in eight have one. The Monstrum and the people behind them
keep apart: a Monstrum name (White Cat) shows only the Monstrum's face, the
everyday name (Krysha) only hers, and a line that would put one form's face
under the other's name gets none. Aliases ("Crimson King", "???"), titled
names the notebook lists without the title ("Zola the Alchemist"), and most
townsfolk get none.

## Ys X: Proud Nordics (game 10)

Ys X runs on the Kuro engine, like Trails through Daybreak, so its scripts
are compiled `.dat` files inside `.p3a` archives. Stage them first
(`p3a-extract.py` needs the `zstandard` package; `G` is the Steam install):

```
python p3a-extract.py "$G/script.p3a" ~/Documents/programming/Ingert/data/ysx script/ script_eng/
python p3a-extract.py "$G/script.p3a" ~/Documents/programming/KuroTools/ysx_extract table/ table_eng/
python p3a-extract.py "$G/misc.p3a" ~/Documents/programming/KuroTools/ysx_extract maya_scene/ maya_scene_eng/
python p3a-extract.py "$G/asset_image.p3a" ~/Documents/programming/KuroTools/ysx_extract asset/dx11/image/avfc asset/dx11/image/tkfc
cd ~/Documents/programming/Ingert && ./target/release/ingert.exe data/ysx   # -> data/ysx.ing
```

Ingert decompiles every Ys X script; the only warnings are in `debug.dat`.
Then:

```
python 10-ysx-extractscripts-database.py   # -> ysx.sql, ysx-places.sql, ysx-game.sql
```

Its docstring describes what it reads. Besides the scripts it takes the
field banter (`t_active_voice`, as the file `active_voice`) and the subtitles
of the pre-built cutscenes (`maya_scene`), which go in where the script plays
them. About 1% of rows have no speaker name: the NPC you are talking to
(`268435454` in `TK_*` functions, `1048577` for shopkeepers) is named by the
map's scene data, which isn't read yet.

Portraits: the game shows faces only by its field banter, but `t_name`
gives every main and named character one (an `avfc`/`tkfc` image, staged
above). `ys-portraits.py ysx` converts them (`YSX_TBL`, as for the
extractor); run it before the extractor, in the same folder, and copy
`itp/10/` to the site root:

```
python ys-portraits.py ysx   # -> itp/10/f_<face>.webp (45 files)
python 10-ysx-extractscripts-database.py
```

A line takes its speaker's face; renamed lines take the face of the name
they show (a character's own voice, "カージャの声", keeps it), so aliases
("Lighthouse Keeper"), "???" and unnamed voices ("Man's Voice") get none.
About three rows in four have one; the old man, most townsfolk and
islanders have no portrait.

## Creating the database

The schema is `schema.sql` in the Go repo (`trails-in-the-database-go`).
`is_debug_fname()` is defined per database; Ys has no debug files (the
extractors skip the developers' test scripts), so it returns false.

```
createdb -T template0 -E UTF8 ys
psql -d ys -1 -v ON_ERROR_STOP=1 -f schema.sql
psql -d ys -c "CREATE OR REPLACE FUNCTION is_debug_fname(text) RETURNS boolean
  LANGUAGE sql IMMUTABLE PARALLEL SAFE AS \$\$ SELECT false \$\$"
```

Then load each game (game row first: `script` and `file` reference it; the
other games are the same with `ysx*.sql`, `celceta*.sql`, `origin*.sql`,
`felghana*.sql`, `ys1*.sql`, `ys2*.sql`, `ys5*.sql`, `ys6*.sql`, `ys7*.sql` and
`ys9*.sql`)
and refresh the materialized views, `game_chr_mv` before `chr_detail_mv`:

```
psql -d ys -1 -v ON_ERROR_STOP=1 -f ys8-game.sql
psql -d ys -1 -v ON_ERROR_STOP=1 -f ys8-places.sql
psql -d ys -1 -v ON_ERROR_STOP=1 -f ys8.sql
psql -d ys -c "REFRESH MATERIALIZED VIEW file_detail_mv;
  REFRESH MATERIALIZED VIEW game_stat_mv;
  REFRESH MATERIALIZED VIEW game_chr_mv;
  REFRESH MATERIALIZED VIEW chr_detail_mv;"
```

## Running the site locally

The Ys frontend's dev server proxies `/api` to the live site, yslog.app. To
try a local database, run the Go API against it on port 8088 and point
`origin` in `src/sites/ys/meta.js` at `http://localhost:8088` (don't commit
that):

```
DATABASE_URL=postgres://postgres:postgres@localhost:5432/ys LISTEN_ADDR=:8088 ./trails-api-go
VITE_SITE=ys npm start          # in the web repo's frontend/
```
