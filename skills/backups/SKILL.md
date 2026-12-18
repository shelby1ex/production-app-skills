---
name: backups
description: "Design, implement, and verify production backups for any app: databases (Postgres, MySQL/MariaDB, SQLite, MongoDB, Redis), object storage and user uploads, configuration and secrets. Covers RPO/RTO, retention, scheduled dumps, PITR, WAL/binlog archiving, encryption, offsite and immutable copies, failure alerting, runbooks, and restore drills. Includes managed-service checks for RDS/Aurora, Neon, Supabase, Cloud SQL, Atlas, S3/R2 and self-managed engine recipes. Use when adding backups, auditing data safety, or proving a restore actually works."
---

# Backups

A backup that has never been restored is a hope, not a backup. The deliverable is not "backups are enabled" — it is **a documented, automated, monitored, encrypted copy of every irreplaceable data store, plus a recorded restore drill that shows how long recovery takes and what data is lost.**

## Core rules

1. **Write down RPO and RTO before choosing tooling.** RPO = maximum acceptable data loss (minutes/hours); RTO = maximum acceptable time to be back online. If the product has no stated requirement, propose defaults (for example RPO 24 h / RTO 4 h for small apps, RPO ≤ 5 min with PITR for payments) and flag them for confirmation.
2. **Back up what cannot be regenerated.** Primary database; object storage/user uploads; configuration, secrets and keys needed to rebuild; third-party/SaaS state with no export; optionally DNS/zone config. A read replica, a CDN cache, a container image, git-committed code, or a multi-AZ standby is **not** a backup.
3. **Prefer the provider's managed automated backups + PITR** when the database is managed — but verify the **plan tier** actually includes backup retention and PITR, the retention window, and the restore target. Don't assume a feature exists because the vendor offers it.
4. **Self-managed stores need scheduled logical/physical dumps plus WAL/binlog archiving** for PITR, with verification (`pg_restore --list`, checksum, integrity check) in the backup job itself. See `references/engines.md`.
5. **Isolate and protect the copies.** Store backups in a separate bucket/account/region (or at minimum a separate provider) from production; encrypt in transit and at rest; use versioned/immutable storage (object lock, versioning, MFA delete); give the backup writer its own least-privilege credentials so compromised app credentials cannot delete history. Keep encryption keys recoverable — an encrypted backup whose key lives only in the deleted account is useless.
6. **Automate, checksum, and alert.** Every run records timestamp, size, checksum, duration and exit status. Alert on job failure **and on missed runs** (no successful backup in N hours). Never rely on a cron log nobody reads.
7. **Restore must be practiced.** Restore a real backup into an **isolated** environment, verify data at the application level, measure actual RTO/RPO, and record the result in `docs/runbooks/backups.md` (template in `assets/restore-drill-template.md`). If you lack credentials or infrastructure to run a drill, write **"backup not verified"** and list the exact drill steps for the owner.
8. **Retention is a policy decision.** Keep enough history for accidental deletion, bad migrations, and ransomware (commonly 7 daily, 4 weekly, 12 monthly, or provider PITR window 7–35 days). Expiring old versions in object storage must not silently delete the only backup.
9. **Never put backups in the repo or in logs.** Backups contain production data; encrypt them, restrict access, and don't dump them to stdout/CI artifacts. Sanitize backups used for local dev (anonymize PII).

## Workflow

### 1. Inventory every data store

| Data | Where it lives | Regenerable? | Current backup? | Owner |
|---|---|---|---|---|
| Primary DB | e.g. Postgres on Neon/RDS | No | ? | |
| User uploads | S3/R2/Supabase bucket | No | ? | |
| Auth users / sessions | DB or Auth0/Clerk/Firebase | Partial | ? | |
| Secrets / `.env` / keys | Secret manager / Vercel env | No | ? | |
| Redis queues / cache | Redis | Queue maybe | ? | |
| Search index / vector DB | e.g. pgvector/Meilisearch | Rebuildable | ? | |
| Third-party state | e.g. Stripe products, CMS | Vendor export | ? | |

Grep the repo and infra config for buckets, storage providers, database URLs, volumes, and scheduled jobs. If a store is not backed up, it must be either explicitly regenerable (document why) or a finding.

### 2. Set target and policy

- RPO/RTO per store (money/auth data usually stricter).
- Backup frequency (must meet RPO), retention window, encryption method, offsite destination, who can restore, and where the runbook lives.
- Decide managed vs self-managed (see `references/managed-services.md` and `references/engines.md`).

### 3. Implement

- **Managed database:** turn on automated backups, set retention to meet policy, enable PITR, enable deletion protection, copy snapshots/backups to a second region/account where supported, and verify a restore to a new instance/branch.
- **Self-managed database:** schedule dumps via cron/systemd/worker/sidecar, upload encrypted outputs to object storage with a lifecycle policy, verify archive integrity, alert on failure. Use the Postgres script in `assets/backup-postgres.sh` as a starting point.
- **Object storage / uploads:** enable versioning and cross-region/account replication (or a scheduled sync to a separate backup bucket/account). Remember deleting an object in the primary store does not delete its replicated/versioned copies if configured correctly — verify lifecycle rules do not expire noncurrent versions prematurely.
- **Configuration and secrets:** keep config in git/IaC; store secrets in a secret manager with a documented export/escrow procedure; keep a recovery copy of critical keys (e.g. signing keys, KMS key policies, OAuth credentials) in an offline/separate secure location.
- **Auth providers / SaaS:** document how to export users/data (Auth0 bulk export/job, Clerk export, Firebase Auth export via `firebase auth:export`, Stripe account backups are handled by Stripe). If no export exists, record the risk and a manual recovery plan.

### 4. Verify the backup job itself

- Run the backup job manually once and confirm exit code 0, expected file size, checksum generated, and upload succeeded (list the object in the backup bucket).
- Confirm restore tooling can read the artifact: `pg_restore --list file.dump`, `gunzip -t`, `mongorestore --dryRun`, `sqlite3 file "PRAGMA integrity_check;"` (after restore).
- Test a failure path: point to a wrong path or stop the destination and confirm the alert fires — a silent job is worse than none.

### 5. Run the restore drill

Follow `references/restore-drill.md`. Minimum drill:

1. Restore into a fresh isolated database/bucket — never over production.
2. Verify application-level checks: row counts vs expected, the latest known row, a test login query, an image fetch from restored storage, and (if PITR) rows before the chosen timestamp exist and later rows do not.
3. Record actual RTO (time from "declare disaster" to usable app) and RPO (timestamp of last recoverable data), the backup used, checksum, and issues found.
4. Tear down the restored environment and rotate any temporary credentials.
5. Log the drill in the runbook with date, operator, result, and follow-up actions.

### 6. Write `docs/runbooks/backups.md`

Copy `assets/restore-drill-template.md` and fill every section: inventory, schedule, retention, restore commands per store (copy-paste runnable, with env var names), verification queries, decision owners/on-call, drill log. Keep credentials out of the runbook — reference the secret names instead.

## What good looks like by scale

| App stage | Sensible baseline |
|---|---|
| Side project / MVP | Managed DB with automated daily backups + PITR if available; object storage versioning + cross-region copy; `.env`/secrets in password manager; manual restore drill recorded once |
| Production SaaS | PITR with 7–35 day window; encrypted offsite copies in a separate account/region; immutable backup storage; backup failure + staleness alerts; restore drill quarterly and after schema/infra changes; documented RPO/RTO and owners |
| High-compliance / large | Cross-account/region copies, object lock/WORM, separate backup credentials/KMS keys, automated periodic restore verification, formal DR runbook with measured RTO/RPO, tabletop + live drills |

## Definition of done

- [ ] Data inventory exists: every store is either backed up or documented as regenerable.
- [ ] RPO/RTO stated per store; backup schedule + retention meets them (and plan tier checked for managed services).
- [ ] Backups are automated, encrypted in transit and at rest, stored offsite/isolated with versioning or object lock where available.
- [ ] Backup jobs verify their output (size/checksum/list/integrity) and alert on failure **and** missed runs.
- [ ] Restore procedure is written in `docs/runbooks/backups.md` with exact commands and decision owners.
- [ ] A restore drill was executed against an isolated environment with recorded result, duration, and verification checks — or the runbook explicitly states **"backup not verified"** with the reason and pending steps.
- [ ] Secrets/keys needed to decrypt or rebuild are recoverable independently of production.
- [ ] Restored environments are destroyed/isolated after drills.

## Anti-patterns

- "We use a managed database, so backups are handled" — without confirming retention, PITR, plan tier, and a restore test.
- Treating a read replica, Multi-AZ standby, or RAID as a backup.
- Copying the live PostgreSQL data directory with `cp`/`rsync` while the server is running.
- Backups stored only in the same account/bucket/region as production (ransomware/compromised credentials wipe both).
- Backup credentials with delete permissions on the backup bucket held by the app runtime.
- Lifecycle rule that expires all object versions after 30 days — silently deleting the only copy.
- `.env` only on a laptop or in Slack; secrets with no recovery copy.
- Object storage bucket without versioning/replication; the database is backed up but user uploads are not.
- A cron job whose failures are never alerted and whose log nobody reads.
- Restoring over the production database during a "test".
- Claiming "backups verified" when only the backup job was observed succeeding.
- Keeping production data backups unencrypted/unredacted on developer machines.

## References

- [references/engines.md](references/engines.md) — self-managed recipes for Postgres, MySQL/MariaDB, SQLite, MongoDB, Redis, object storage, files/volumes, Kubernetes, and secrets.
- [references/managed-services.md](references/managed-services.md) — managed database/object-storage backup checks (RDS/Aurora, Cloud SQL, Azure, Neon, Supabase, Railway/Render, Atlas, Redis, S3/R2/GCS, auth providers) and PITR verification.
- [references/restore-drill.md](references/restore-drill.md) — drill types, step-by-step procedure, verification queries, runbook structure, failure modes, and how to report "not verified".
- [assets/backup-postgres.sh](assets/backup-postgres.sh) — consistent Postgres `pg_dump` backup script with verification, checksum, optional S3 upload, retention, and healthcheck ping.
- [assets/restore-drill-template.md](assets/restore-drill-template.md) — copy to `docs/runbooks/backups.md` and fill in.
