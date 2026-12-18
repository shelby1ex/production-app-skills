#!/usr/bin/env bash
# backup-postgres.sh — consistent, verified, checksummed Postgres backup with optional offsite upload.
#
# Usage:
#   DATABASE_URL="postgres://user:pass@host:5432/db" ./backup-postgres.sh
#
# Environment:
#   DATABASE_URL          Required. Connection string for pg_dump.
#   BACKUP_DIR            Local staging directory (default: /var/backups/postgres).
#   RETENTION_DAYS        Delete local db-*.dump* older than N days (default: 14, 0 = keep all).
#   PG_DUMP               pg_dump binary (default: pg_dump). Keep it >= server major version.
#   PG_RESTORE            pg_restore binary (default: pg_restore).
#   PG_DUMP_OPTS          Extra pg_dump flags (default: "--no-owner --no-privileges").
#   S3_BACKUP_URI         Optional, e.g. s3://my-backups/postgres. Requires AWS CLI v2 and credentials.
#   S3_STORAGE_CLASS      Optional S3 storage class (default: STANDARD_IA).
#   S3_SSE                Optional S3 server-side encryption flag value (default: aws:kms).
#   HEALTHCHECK_URL       Optional ping URL (healthchecks.io / Cronitor style) on success.
#   ENCRYPT_KEY_FILE      Optional path to a file used with `openssl enc -aes-256-cbc -pbkdf2 -salt`.
#                         Strongly recommended for offsite copies; decrypt with the same key during restore.
#
# Exit codes: 0 success, non-zero on any failure (safe to alert on).
#
# Notes:
#   - Uses custom format (-Fc) so archive integrity can be checked with `pg_restore --list`
#     and restores can run in parallel (`pg_restore -j 4`).
#   - Whole script fails on any error (`set -euo pipefail`), including inside pipelines.
#   - Do not log DATABASE_URL or the resulting backup contents.

set -euo pipefail

: "${BACKUP_DIR:=/var/backups/postgres}"
: "${RETENTION_DAYS:=14}"
: "${PG_DUMP:=pg_dump}"
: "${PG_RESTORE:=pg_restore}"
: "${PG_DUMP_OPTS:=--no-owner --no-privileges}"
: "${S3_STORAGE_CLASS:=STANDARD_IA}"
: "${S3_SSE:=aws:kms}"

log() { printf '%s %s\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "$*" >&2; }
die() { log "ERROR: $*"; exit 1; }

[ -n "${DATABASE_URL:-}" ] || die "DATABASE_URL is not set"
command -v "$PG_DUMP" >/dev/null 2>&1 || die "pg_dump not found: $PG_DUMP"
command -v "$PG_RESTORE" >/dev/null 2>&1 || die "pg_restore not found: $PG_RESTORE"
command -v sha256sum >/dev/null 2>&1 || die "sha256sum not found"

umask 077
mkdir -p "$BACKUP_DIR"

STAMP="$(date -u +%Y%m%dT%H%M%SZ)"
NAME="db-${STAMP}.dump"
FINAL="${BACKUP_DIR}/${NAME}"
TMP="${FINAL}.partial"
TMPDIR="$(mktemp -d "${TMPDIR:-/tmp}/pg-backup.XXXXXX")"

cleanup() {
  rm -f "$TMP" 2>/dev/null || true
  rm -rf "$TMPDIR" 2>/dev/null || true
}
trap cleanup EXIT

# Advisory lock so overlapping cron runs do not step on each other (best effort).
if command -v flock >/dev/null 2>&1; then
  exec 9>"${BACKUP_DIR}/.backup.lock"
  flock -n 9 || die "another backup is already running"
fi

log "starting pg_dump -> ${NAME}"
START_EPOCH="$(date +%s)"

# shellcheck disable=SC2086
"$PG_DUMP" "$DATABASE_URL" \
  --format=custom --compress=6 \
  --lock-wait-timeout=60s \
  $PG_DUMP_OPTS \
  --file "$TMP"

[ -s "$TMP" ] || die "pg_dump produced an empty file"

# Verify the archive can be listed (catches truncation/corrupt custom-format output).
"$PG_RESTORE" --list "$TMP" >/dev/null || die "pg_restore --list failed; archive is unreadable"
log "archive verified with pg_restore --list"

# Optional client-side encryption before anything leaves the host.
UPLOAD_FILE="$TMP"
if [ -n "${ENCRYPT_KEY_FILE:-}" ]; then
  [ -r "$ENCRYPT_KEY_FILE" ] || die "ENCRYPT_KEY_FILE is not readable"
  command -v openssl >/dev/null 2>&1 || die "openssl not found for encryption"
  ENC="${TMPDIR}/${NAME}.enc"
  openssl enc -aes-256-cbc -pbkdf2 -salt -in "$TMP" -out "$ENC" -pass "file:${ENCRYPT_KEY_FILE}"
  UPLOAD_FILE="$ENC"
  FINAL_ENC="${FINAL}.enc"
  NAME_OUT="${NAME}.enc"
else
  FINAL_ENC="$FINAL"
  NAME_OUT="$NAME"
fi

# Checksum of the file that will be stored offsite (encrypted bytes if encryption is enabled).
CHECKSUM="$(sha256sum "$UPLOAD_FILE" | awk '{print $1}')"
SIZE_BYTES="$(wc -c < "$UPLOAD_FILE" | tr -d ' ')"
DURATION="$(( $(date +%s) - START_EPOCH ))"

if [ -n "${ENCRYPT_KEY_FILE:-}" ]; then
  mv "$UPLOAD_FILE" "$FINAL_ENC"
else
  mv "$TMP" "$FINAL"
fi
printf '%s  %s\n' "$CHECKSUM" "$NAME_OUT" > "${FINAL_ENC}.sha256"
{
  printf 'created_at=%s\n' "$STAMP"
  printf 'database_host=%s\n' "$(printf '%s' "$DATABASE_URL" | sed -E 's#^[a-z]+://([^@/]+@)?##; s#[/?].*$##')"
  printf 'pg_dump=%s\n' "$("$PG_DUMP" --version 2>/dev/null | head -n 1 || echo unknown)"
  printf 'bytes=%s\n' "$SIZE_BYTES"
  printf 'sha256=%s\n' "$CHECKSUM"
  printf 'duration_seconds=%s\n' "$DURATION"
  printf 'encrypted=%s\n' "$([ -n "${ENCRYPT_KEY_FILE:-}" ] && echo yes || echo no)"
} > "${FINAL_ENC}.meta"

log "backup written: ${FINAL_ENC} (${SIZE_BYTES} bytes, sha256=${CHECKSUM:0:12}…, ${DURATION}s)"

# Offsite copy. Keep this destination in a bucket/account separate from production data,
# with versioning/object-lock enabled and lifecycle rules matching your retention policy.
if [ -n "${S3_BACKUP_URI:-}" ]; then
  command -v aws >/dev/null 2>&1 || die "aws CLI not found but S3_BACKUP_URI is set"
  URI="${S3_BACKUP_URI%/}"
  aws s3 cp "$FINAL_ENC" "${URI}/${NAME_OUT}" \
    --storage-class "$S3_STORAGE_CLASS" --sse "$S3_SSE" --only-show-errors
  aws s3 cp "${FINAL_ENC}.sha256" "${URI}/${NAME_OUT}.sha256" --only-show-errors
  aws s3 cp "${FINAL_ENC}.meta" "${URI}/${NAME_OUT}.meta" --only-show-errors
  log "uploaded to ${URI}/${NAME_OUT}"
fi

# Local retention (offsite retention is handled by bucket lifecycle rules).
if [ "$RETENTION_DAYS" -gt 0 ] 2>/dev/null; then
  find "$BACKUP_DIR" -maxdepth 1 -type f \( -name 'db-*.dump' -o -name 'db-*.dump.*' -o -name 'db-*.dump.enc*' \) \
    -mtime +"$RETENTION_DAYS" -print -delete | while IFS= read -r old; do log "pruned ${old}"; done
fi

if [ -n "${HEALTHCHECK_URL:-}" ]; then
  command -v curl >/dev/null 2>&1 && curl -fsS -m 10 --retry 2 "$HEALTHCHECK_URL" >/dev/null || log "WARN: healthcheck ping failed"
fi

log "done"
