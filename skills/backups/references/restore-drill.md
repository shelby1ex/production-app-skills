# Restore Drills and Runbook

The restore drill is the only proof a backup works. Do it into an **isolated** environment, verify at the application level, measure real RTO/RPO, and write down what happened.

## Drill types

| Type | What it proves | Cost | When |
|---|---|---|---|
| **Tabletop walkthrough** | Runbook steps exist, owners know roles, commands reference valid env vars/secrets | 30–60 min, no infra | First pass if no restore access yet; after staffing/process changes |
| **Artifact check** | Backup files exist, are recent, decrypt, checksum matches, can be listed/read by restore tooling (`pg_restore --list`, `mongorestore --dryRun`, `sqlite3 PRAGMA integrity_check` on copy) | Minutes | Every backup run (automated) and when access is limited |
| **Full isolated restore** | Actual recovery time, data completeness, app compatibility | 1–3 h + infra | Before launch; quarterly for production; after major schema/infra/backup changes |
| **PITR drill** | Point-in-time recovery works within RPO | 1–2 h | Quarterly for databases using PITR; after changing retention/WAL/binlog settings |
| **Partial restore** | Single table/bucket prefix/object version can be recovered (accidental deletion, bad migration) | 15–60 min | Quarterly alongside full drill |

## Full restore drill — step by step

### Before

- [ ] Runbook (`docs/runbooks/backups.md`) exists with commands and secret/env-var names.
- [ ] You have access to the backup storage and decryption key **without** relying on production credentials.
- [ ] Choose an isolated target: new database instance/schema/branch, local/staging container, separate bucket/prefix. Never restore over production.
- [ ] Announce/schedule if prod credentials or shared staging are involved; create a drill log entry with start time.

### Execute

1. **Select the artifact.** Pick the latest scheduled backup **and** one older backup within retention (to prove history). Record: source system, backup timestamp (UTC), storage location, size, checksum.
2. **Verify the artifact before restoring.** Checksum matches manifest; for Postgres `pg_restore --list`; for MySQL `gzip -t`; for SQLite copy `PRAGMA integrity_check`; for object storage list a sample of keys and checksums; note decryption worked.
3. **Restore into the isolated target.** Start the clock: record exact start time. Use the documented commands from the runbook with only target connection strings/env overrides. Note errors/warnings (restore errors are drill findings).
4. **Stop the clock when usable.** RTO = start of restore to the point where the application can serve from the restored data — include DNS/secret swap assumptions in the estimate and state them.
5. **Verify data (app level, not just "restore exited 0"):**
   - Row counts for key tables (compare to a recorded baseline or source if still available; small drift okay for PITR, not for full snapshot).
   - A row you know exists (e.g., latest signup before backup, a specific order) — query it.
   - Sequence/autoincrement values are ≥ max(id) — insert a test row in the restore to confirm no duplicate-key error.
   - Migrations table matches expected version; run `prisma migrate status` / `alembic current` / `rails db:migrate:status` if applicable; app boots and answers a health check.
   - Sign in with a test account (or verify password hash rows exist); fetch an image/document from restored object storage.
   - For PITR: insert-canary test (see `managed-services.md`) — rows before target exist, rows after target do not.
6. **Security check:** the restored environment is not publicly reachable; temporary credentials/users created for the drill are removed; data is destroyed at the end (or kept only in a restricted, encrypted drill environment with an expiry date).
7. **Teardown:** delete/stop restored instances, buckets, branches; remove temporary secrets; confirm billing stops.

### Record

Fill in the drill log (see `assets/restore-drill-template.md`):

| Field | Value |
|---|---|
| Date (UTC) | |
| Store / system | |
| Backup artifact(s) used | timestamp, path, checksum |
| Restore target | isolated instance/branch |
| Time to restore (RTO actual) | |
| Data loss window (RPO actual) | |
| Verification checks passed/failed | counts, canary, login, object fetch, migrations |
| Problems found | |
| Follow-up actions + owners | |
| Result | Pass / Pass with issues / Failed / Not verified |

## If you cannot run a drill

State honestly: **"Backup not verified"** and record why (no restore credentials, no budget for a second instance, managed-service console access belongs to the customer, encryption key held elsewhere). Never write "restore tested" without a date and evidence. Then:

- Run the artifact check at minimum (can the backup file be listed/decrypted? does it have the expected size?).
- Put exact drill steps, required permissions, and an owner in the runbook so the user can run it.
- Report this as an open risk in the final summary.

## Runbook structure (`docs/runbooks/backups.md`)

```markdown
# Backup & Restore Runbook

Owner: <name/team>   Last drill: <YYYY-MM-DD>   Next drill due: <YYYY-MM-DD>
RPO target: <...>    RTO target: <...>

## Data inventory
| System | Store | Backup mechanism | Schedule | Retention | Offsite copy | Encryption/key | Secret/env names |
|---|---|---|---|---|---|---|---|

## Restore procedures
### 1. <Primary database>
When to use / Prerequisites (access, tools, versions)
Commands (copy-paste runnable, placeholders in <...>)
Verification (queries, expected output)
Cutover (how the app points at restored DB; who decides)
### 2. <Object storage>
### 3. <Config/secrets/auth>

## Failure handling
- Alert channels, who is on-call, escalation, vendor support contacts/plan
- What to do if backup job has been failing for N days (check WAL archive, snapshots, corruption)

## Drill log
| Date | System | Artifact | Target | RTO actual | RPO actual | Result | Issues/actions |
|---|---|---|---|---|---|---|---|
```

## Common failure modes (check for these in every drill)

- **Silent backup failure:** expired credentials, revoked bucket policy, disk full on backup host, dump exiting non-zero mid-stream (pipe without `set -o pipefail`).
- **Wrong thing backed up:** backup points at staging or the wrong database/schema; a tenant's rows excluded; only the DB backed up, uploads not.
- **Encryption/key loss:** KMS key scheduled for deletion; encryption key only on the host that was lost; key not available to the person on call.
- **Lifecycle deletes:** object-storage lifecycle expires noncurrent versions quickly; retention config shorter than policy; PITR add-on expired after trial.
- **Restore fails:** version mismatch (pg_dump newer than pg_restore), missing extension (`pgcrypto`, `postgis`, `pgvector`), missing roles, restore target lacks disk/space, permissions/ownership errors, timezone/encoding issues.
- **WAL/binlog gap:** archive command failing unnoticed → PITR stops at the gap; validate archive health.
- **Data beyond the DB:** Auth0/Clerk/Firebase config, storage buckets, search indexes, queues.
- **RTO exceeded:** restore slow because of size/IOPS, parallel restore not used, egress from cold storage (Glacier/instant retrieval), manual approval delays.
- **Stale data:** backup ran earlier than expected because the schedule/timezone is wrong; reuse of a fixed filename overwrote history.
- **Restored environment leaks:** drill database left running with public IP or real PII; temporary credentials never revoked.

## Anti-patterns

- Restoring into production or a shared staging DB used by others without warning.
- "Restore drill" that only checks the backup job status page.
- Measuring restore time by the restore command's duration only, ignoring app cutover and verification.
- Keeping the drill only in someone's head or a closed ticket — log it in the runbook.
- Deleting the previous backup immediately after a drill without confirming the artifact was intact.
- Not recording the checksum/artifact used — a later failure can't be correlated.
- Ignoring warnings during restore ("it mostly worked") — treat errors as findings.
- Failing to schedule the next drill.
