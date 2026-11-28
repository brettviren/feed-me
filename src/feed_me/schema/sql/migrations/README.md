Layout migrations for the sqlite store (docs/design/evolution.md section 10).

Files are named `NNNN-name.sql` where NNNN is the layout the script produces (the baseline is layout 1, so the first
migration is `0002-...`).  Each script runs in its own transaction after a backup of the database file.  Scripts only add
tables, columns and indexes.  There are none yet.
