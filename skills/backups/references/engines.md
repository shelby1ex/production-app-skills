# Self-Managed Backup Engines

Recipes for apps that run their own databases or don't have managed PITR. Always test restore — a dump command that has never been restored is unverified. Prefer managed automated backups when available (`managed-services.md`).

## PostgreSQL

### Logical dump (works everywhere; portable across versions)

```bash
# Consistent custom-format dump. -Fc allows selective restore and parallel restore.
pg_dump "$DATABASE_URL" \
  --format=custom --compress=6 \
  --no-owner --no-privileges \
  --lock-wait-timeout=60s \
  --file "db-$(date -u +%Y%m%dT%H%M%SZ).dump"

# Verify the archive is readable before shipping it anywhere
pg_restore --list db-*.dump >/dev/null

# Checksum + upload to a separate bucket/account (KMS-encrypted)
sha256sum db-*.dump > db-*.dump.sha256
aws s3 cp db-*.dump "s3://my-backups/postgres/$(date -u +%Y%m%dT%H%M%SZ).dump" \
  --sse aws:kms --only-show-errors
```

- Use `--format=custom` (`-Fc`) + `pg_restore` (allows `-j` parallel restore, `--list`, `--table`). Plain SQL (`-Fp`) is fine only for tiny DBs.
- `pg_dump` gives a consistent snapshot without blocking writes (MVCC), but it does **not** dump roles/passwords (`pg_dumpall --globals-only`), replication slots, or large objects owned by extensions outside the DB. Back up globals separately if the restore target is a fresh cluster.
- `--no-owner --no-privileges` makes restores portable to a different role name; drop both to preserve ownership/grants.
- `pg_dump` version should be ≥ server major version. Use the matching client tools.
- **Restore:** `pg_restore --clean --if-exists --no-owner --no-privileges -d "$RESTORE_DATABASE_URL" backup.dump` (parallel: `-j 4`). For a fresh DB: `createdb target && pg_restore -d target backup.dump`. Check exit code and errors.
- Verify data: compare table row counts, sequences (`setval` values are included), and run app-level smoke checks.

### PITR with WAL archiving (pgBackRest / WAL-G)

For RPO of minutes you need continuous WAL archiving plus a base backup:

- **pgBackRest** (repo-hosted or S3/GCS/Azure): `archive_mode = on`, `archive_command = 'pgbackrest --stanza=main archive-push %p'`, schedule `pgbackrest --stanza=main backup --type=full` weekly and `--type=diff`/`incr` daily. Restore: `pgbackrest --stanza=main --delta --type=time "--target=2026-12-18 10:00:00+00" restore`, then start Postgres and verify recovery target in logs.
- **WAL-G**: `WALG_S3_PREFIX=s3://my-backups/pg`, `archive_mode=on`, `archive_command='wal-g wal-push %p'`, `restore_command='wal-g wal-fetch %f %p'`, base backup via `wal-g backup-push $PGDATA`; restore via `wal-g backup-fetch $PGDATA LATEST` + `recovery.signal`/`restore_command`.
- Monitor `pg_stat_archiver`: `failed_count` must stay 0 and `last_failed_wal` null; alert on archiving failures (a WAL gap breaks PITR).
- `pg_basebackup` alone (without WAL archive) gives crash-consistent full backups at the time of the copy, not PITR. Use for nightly base + archive for PITR.
- In Docker/Compose, run `pg_dump` via a scheduled container/sidecar or host cron with `docker exec -e PGPASSWORD ... postgres pg_dump ...` — never snapshot a running volume's files.

### Postgres verification queries after restore

```sql
-- Row count comparison (run on source and restore)
SELECT schemaname, relname, n_live_tup FROM pg_stat_user_tables ORDER BY relname;
-- Sequences exist and are past max(id)
SELECT sequencename, last_value FROM pg_sequences ORDER BY sequencename;
-- Migrations table (adapt to Prisma/Drizzle/Alembic/Rails)
SELECT * FROM "_prisma_migrations" ORDER BY finished_at DESC LIMIT 3;
```

## MySQL / MariaDB

### Logical dumps

```bash
mysqldump --defaults-extra-file=/etc/backup/my.cnf \
  --single-transaction --quick \
  --routines --triggers --events \
  --set-gtid-purged=OFF \
  --source-data=2 \
  --databases "$DB_NAME" \
  | gzip -9 > "mysql-$(date -u +%Y%m%dT%H%M%SZ).sql.gz"

gzip -t mysql-*.sql.gz && sha256sum mysql-*.sql.gz > mysql-*.sql.gz.sha256
```

- `--single-transaction` gives a consistent InnoDB snapshot without locking tables (InnoDB only; MyISAM is not consistent).
- MySQL 8.0.26+: `--source-data=2` (older: `--master-data=2`) writes binlog coordinates for PITR.
- `--set-gtid-purged=OFF` avoids GTID statements that break restores to non-GTID targets (omit when restoring into a GTID replica set).
- Don't put passwords on the command line; use `--defaults-extra-file` with mode 600.
- **MySQL Shell** alternative with better parallelism/consistency: `mysqlsh -- util dump-instance /backups/mysql --threads=4 --compression=zstd`; restore with `util load-dump`.
- **Restore:** `gunzip -c file.sql.gz | mysql "$RESTORE_DB"` (or `mysqlsh util load-dump`). Verify table counts and run app checks.
- **Large / busy DBs:** Percona XtraBackup for physical hot backups + binlog archiving (`binlog_expire_logs_seconds`, `mysqlbinlog` replay for PITR). Mariabackup for MariaDB.
- Set `binlog_expire_logs_seconds` (MySQL 8 default 30 days) longer than your longest acceptable restore window; archive binlogs off-host if PITR matters.
- Test version compatibility: dumps from newer MySQL major versions may not load into older servers.

## SQLite

```bash
# Online, consistent copy while the app is running (uses SQLite backup API)
sqlite3 /data/app.db ".backup '/backups/app-$(date -u +%Y%m%d).db'"
# Or, single-statement snapshot from a read connection
sqlite3 /data/app.db "VACUUM INTO '/backups/app-$(date -u +%Y%m%d).db';"

# Verify integrity of the copy (not the source)
sqlite3 /backups/app-$(date -u +%Y%m%d).db "PRAGMA integrity_check;"   # expect: ok
sha256sum /backups/app-*.db > /backups/app.db.sha256
```

- **Never `cp` a live SQLite file in WAL mode** — you get a torn database; copy the DB + `-wal` + `-shm` only after stopping the process, or use `.backup`.
- **Litestream** (continuous replication to S3/GCS/Azure/Backblaze): configure `litestream.yml` with a `replica` URL, run `litestream replicate` alongside the app (or as sidecar), verify generations with `litestream generations /data/app.db` and `litestream snapshots`. Restore: `litestream restore -o /restore/app.db s3://my-backups/sqlite/app`. Test restores regularly — Litestream replicates WAL continuously but is not a substitute for an offsite snapshot if credentials are shared; use separate credentials + object versioning.
- **Turso/libSQL:** use `turso db dump`/`turso db shell` or provider backups; verify plan features.
- Restore: copy the verified backup into place **while the app is stopped**, remove stale `-wal`/`-shm` files, start the app, run migrations status + smoke test.

## MongoDB

```bash
# Logical archive dump (self-managed or any provider)
mongodump --uri="$MONGODB_URI" --archive=/backups/mongo-$(date -u +%Y%m%dT%H%M%SZ).gz --gzip
# Verify it can be read and restore to an isolated database name
mongorestore --uri="$RESTORE_URI" --archive=/backups/mongo-YYYYMMDD.gz --gzip --nsFrom='app.*' --nsTo='app_restore.*' --dryRun
```

- `mongodump` walks collections without a cluster-wide snapshot; writes during the dump can make it inconsistent across collections. For strict consistency use a replica-set majority read with `--readPreference=primary` plus write pause, or filesystem snapshots of a **stopped** replica, or managed backups.
- PITR requires an oplog window ≥ the desired recovery window (`replSetResizeOplog`/oplog size) — most self-managed teams use Atlas continuous backups instead.
- Restore into a renamed DB first; verify collection counts (`db.<c>.estimatedDocumentCount()`), indexes (`getIndexes()`), then swap.
- **Atlas:** use Cloud Backup/Continuous Cloud Backups per tier; restore via UI/API to a new cluster or snapshot; see `managed-services.md`.

## Redis

Redis is usually cache/queue, not a system of record — confirm before treating it as data to back up.

- If Redis holds **only cache**: no backup needed; document that a wipe causes latency, not data loss.
- If Redis holds **queues/jobs/locks/rate-limit state**: losing it loses work in flight. Prefer durable queue semantics (e.g., BullMQ needs AOF `appendfsync everysec` at minimum) and back up RDB offsite: `redis-cli --rdb /backups/dump.rdb` (or `BGSAVE` + copy), upload with checksum. Restore by placing the RDB in the data dir while Redis is stopped and starting with `dbfilename`.
- Persistence (RDB/AOF) protects against process restarts, **not** against disk/account deletion — copy RDBs offsite or use a managed tier with backups if the data matters.
- Don't rely on `SAVE` (blocking) in production; use `BGSAVE`/`--rdb` and monitor `rdb_last_bgsave_status` and `aof_last_write_status`.
- Configure `maxmemory-policy noeviction` on any Redis whose data matters; an evicting instance can silently drop "backed up" state before the next snapshot.

## Object storage and user uploads

App uploads (S3, R2, GCS, Supabase Storage, Azure Blob) are frequently the un-backed-up half of an app.

- **S3:** enable bucket versioning; add cross-region replication (or same-region replication to a separate account) with a replication role that cannot be overwritten by app credentials; enable Object Lock (WORM) for compliance; enable MFA delete on the bucket; block public access; ensure lifecycle rules for noncurrent versions don't expire them before your retention. Verify: upload a file, delete it, confirm the version/replica still exists and can be downloaded from the backup account.
- **Cloudflare R2:** enable object versioning if available on your plan / use a scheduled copy to a second R2 bucket in another account, or to S3-compatible archive storage. R2 has no built-in cross-account replication for all plans — verify before relying on it.
- **GCS:** enable object versioning + dual-region/transfer jobs; add retention policy locks (bucket lock) for immutability.
- **Supabase Storage:** DB backups/PITR do **not** back up Storage objects or auth configuration. Enable Storage backup/replication or run a scheduled sync (`rclone sync` from a service-role key into a separate bucket/account with versioning) and test restoring a sample object.
- **Files on disk / Docker volumes:** block storage and container volumes disappear with the instance. Use restic/borg/rclone with encryption and retention (`restic backup`, `restic check`, `restic forget --keep-daily 7 --keep-weekly 4 --keep-monthly 12 --prune`) to a separate bucket; restore a random file to test.
- Track storage inventory with a manifest (object key + size + ETag/checksum where available) and alert on failed sync jobs.

## Configuration, secrets, and Kubernetes

- Keep config/manifests in git or IaC (that's version control, not a backup of the remote state). Also back up **Terraform state** (encrypted remote backend with versioning + locking) — losing it is losing infrastructure control.
- Secrets: store in a secret manager with a documented export/escrow path; keep recovery copies of critical keys (JWT signing keys, encryption keys/KMS key policies, OAuth client secrets, backup encryption keys) offline or in a separate escrow account. Losing a signing key logs out all users; losing a DB encryption key makes backups useless.
- Kubernetes: managed clusters snapshot etcd automatically in most offerings (verify); application data lives in PVCs/databases that need their own backups. GitOps repos + sealed-secrets/external-secrets config are your rebuild path.
- `.env` files: production values live in the hosting/secret manager; ensure whoever is on-call can access them during an incident (break-glass procedure), and that deleting the hosting project doesn't delete the only copy.

## Engine verification checklist

- [ ] Backup command/script version-controlled (not memorized by one person) and runs from a scheduler.
- [ ] Job verifies its own artifact (archive list, checksum, `integrity_check`, decompression test) and exits non-zero on failure.
- [ ] Credentials used for backup have write-only/list permission on the backup destination and cannot delete objects older than retention (where supported).
- [ ] Backup lands in a separate bucket/account/region with encryption and versioning/object lock.
- [ ] Retention/lifecycle configured and tested; deleting a source object leaves the backup copy.
- [ ] Restore command tested into an isolated target; results recorded in the restore drill.
- [ ] PITR (if used): WAL/binlog archiving has no gaps (monitor `pg_stat_archiver` / `SHOW BINARY LOG STATUS` / replica errors) and a point-in-time restore was demonstrated.
