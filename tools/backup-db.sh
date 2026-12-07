#!/bin/sh
# SPDX-License-Identifier: GPL-3.0-or-later
# Nightly ToolsDB backup with 14-day rotation (scheduled via jobs.yaml).
# Requires TOOLHUB_DB_NAME (e.g. s12345__toolhub_evolved) in the tool's envvars.
# Restore drill: docs/RUNBOOK.md § Backups.
set -eu

DB="${TOOLHUB_DB_NAME:?set TOOLHUB_DB_NAME (e.g. s12345__toolhub_evolved)}"
DEST="${TOOLHUB_BACKUP_DIR:-$HOME/backups}"
HOST="${TOOLHUB_DB_HOST:-tools.db.svc.wikimedia.cloud}"
KEEP=14

umask 077
mkdir -p "$DEST"
STAMP="$(date -u +%Y%m%d-%H%M)"
OUT="$DEST/$DB-$STAMP.sql.gz"
TMP="$(mktemp -d "$DEST/.$DB-$STAMP.XXXXXX")"

cleanup() {
	rm -f "$TMP/dump.sql" "$TMP/dump.sql.gz"
	rmdir "$TMP"
}
trap cleanup EXIT
trap 'exit 1' HUP INT TERM

if command -v mariadb-dump >/dev/null 2>&1; then
	DUMP_BIN="mariadb-dump"
elif command -v mysqldump >/dev/null 2>&1; then
	DUMP_BIN="mysqldump"
else
	echo "backup: mariadb-dump or mysqldump not found" >&2
	exit 1
fi

# replica.my.cnf holds the tool's ToolsDB credentials (standard on Toolforge).
"$DUMP_BIN" --defaults-file="$HOME/replica.my.cnf" --single-transaction --quick -h "$HOST" "$DB" >"$TMP/dump.sql"
gzip -c "$TMP/dump.sql" >"$TMP/dump.sql.gz"
mv -- "$TMP/dump.sql.gz" "$OUT"
echo "backup: wrote $OUT ($(du -h "$OUT" | cut -f1))"

# Rotate: keep the newest $KEEP dumps.
ls -1t "$DEST/$DB"-*.sql.gz | tail -n +"$((KEEP + 1))" | while read -r old; do
	rm -- "$old"
	echo "backup: rotated out $old"
done
