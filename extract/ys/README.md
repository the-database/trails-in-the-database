# Ys extract scripts

Extractors for the Ys site, a sibling of Trails in the Database on the same
API and frontend code. The Ys database has the same schema as `trails`, so
the output loads the same way; only the data differs.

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

## Creating the database

The schema is `schema.sql` in the Go repo (`trails-in-the-database-go`).
`is_debug_fname()` is defined per database; Ys has no debug files (the
extractor skips the `tes*` dev scripts), so it returns false.

```
createdb -T template0 -E UTF8 ys
psql -d ys -1 -v ON_ERROR_STOP=1 -f schema.sql
psql -d ys -c "CREATE OR REPLACE FUNCTION is_debug_fname(text) RETURNS boolean
  LANGUAGE sql IMMUTABLE PARALLEL SAFE AS \$\$ SELECT false \$\$"
```

Then load each game (game row first: `script` and `file` reference it) and
refresh the materialized views, `game_chr_mv` before `chr_detail_mv`:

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
