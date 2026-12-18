# Backup & Restore Runbook

Copy this file to `docs/runbooks/backups.md` and fill every section. Keep it in the repo so it is reviewed with code; reference secret names, never secret values.

- **Owner:** <team/person responsible for backups>
- **Last drill:** <YYYY-MM-DD> — result: <Pass / Pass with issues / Failed / Not verified>
- **Next drill due:** <YYYY-MM-DD>
- **RPO target:** <e.g. ≤ 15 minutes> — actual last drill: <value>
- **RTO target:** <e.g. ≤ 2 hours> — actual last drill: <value>

## 1. Data inventory

| System | Store / location | Regenerable? | Backup mechanism | Schedule (UTC) | Retention | Offsite / isolation | Encryption / key owner | Access (secret names / IAM role) |
|---|---|---|---|---|---|---|---|---|
| Primary database | <provider / host / db name> | No | <PITR + automated snapshots / pg_dump cron / ...> | <continuous / 02:00 daily> | <e.g. 14 days PITR, 30 daily> | <region / account / bucket> | <KMS key alias / key owner> | <env var / role> |
| User uploads | <S3 bucket / R2 / Supabase Storage> | No | <versioning + replication / r2 sync job> | <continuous / hourly> | <...> | <...> | <...> | <...> |
| Auth provider | <Auth0 / Clerk / Firebase> | Partial | <config in git + user export> | <weekly> | <...> | <...> | <...> | <...> |
| Secrets / env | <secret manager> | No | <escrow copy in password manager/vault> | <on change> | <...> | <...> | <...> | <...> |
| Queue / cache | <Redis> | Yes (cache) / No (jobs) | <none — documented regenerable / RDB copy> | — | — | — | — | — |
| Third-party state | <Stripe / CMS / ...> | Vendor-managed | <export / vendor responsibility> | <...> | <...> | <...> | <...> | <...> |

## 2. Backup jobs and alerting

| Job | Where it runs | Expected cadence | Failure alert destination | Staleness alert (no success in N hours) | Healthcheck |
|---|---|---|---|---|---|
| <pg_dump backup> | <cron / GitHub Actions / worker> | <daily 02:00 UTC> | <Slack #alerts / email> | <26 h> | <healthchecks.io URL / dashboard> |
| <storage sync> | <...> | <hourly> | <...> | <3 h> | <...> |

## 3. Restore procedures

Copy-paste runnable commands. Use `<PLACEHOLDER>` for account-specific values. Never restore over production — restore to an isolated target first.

### 3.1 Primary database — point-in-time / snapshot restore

**When:** bad deploy, accidental delete/update, corruption. **Decision owner:** <name/role>.

Prerequisites: <console/CLI access role>, <tools and versions>, <backup encryption key access>.

```bash
# Provider PITR example (adapt to provider — see docs):
# aws rds restore-db-instance-to-point-in-time ... / neonctl branches create --timestamp ... / Supabase dashboard restore
# Self-managed pg_dump artifact example:
aws s3 cp s3://<backup-bucket>/postgres/<file>.dump ./restore.dump
sha256sum -c <(echo "<expected-sha256>  restore.dump")
pg_restore --list restore.dump >/dev/null
createdb -h <restore-host> -U <admin> <restore-db>
pg_restore --no-owner --no-privileges -j 4 -d "postgres://<restore-connection>" restore.dump
```

**Verification:**

```sql
SELECT count(*) FROM <key_table>;                       -- compare to expected baseline
SELECT * FROM <key_table> ORDER BY created_at DESC LIMIT 1;  -- latest known row exists
SELECT last_value FROM pg_sequences WHERE sequencename = '<table>_id_seq';  -- >= max(id)
-- App-level: run health check/smoke test against restored DB; insert a test row to confirm sequences.
```

**Cutover:** <how to point the app at the restored instance; who approves; how secrets/DNS are swapped; how to notify users>.

**Cleanup:** <delete/stop restored instance; remove temp credentials>.

### 3.2 Object storage / uploads restore

```bash
# S3 example: recover a deleted object from a version or backup bucket
aws s3api list-object-versions --bucket <primary-bucket> --prefix <path>
aws s3api get-object --bucket <primary-bucket> --key <path> --version-id <version-id> ./recovered
# Or copy back from the backup bucket/prefix using rclone/aws s3 sync for a prefix.
```

**Verification:** download the restored object, confirm checksum/size matches the manifest, confirm the app can serve it (signed URL or public URL per policy).

### 3.3 Configuration, secrets, auth provider

- Restore secret values from <escrow location>; rotate anything exposed during the incident.
- Re-import auth users/config: <exact provider command or dashboard path>; verify test login and provider connections.
- Re-apply IaC state / DNS records from <location>.

### 3.4 Full region/account loss

<Ordered steps: declare disaster (decision owner), notify, provision in secondary region/account, restore latest database PITR/snapshot + storage replica, restore secrets, repoint DNS, verify, communicate. Record expected duration vs RTO.>

## 4. Roles and escalation

| Role | Who | Contact | Responsibility |
|---|---|---|---|
| Incident decision owner | <name> | <...> | Declares disaster, approves restore/cutover |
| Backup operator | <name/team> | <...> | Runs restore, verifies data |
| Provider support | <vendor / plan / contact> | <portal> | Escalation for managed-service restore |
| Communications owner | <name> | <...> | User/status-page updates |

## 5. Drill log

| Date (UTC) | System | Artifact used (timestamp, path, checksum) | Restore target | RTO actual | RPO actual | Checks passed | Problems found | Follow-ups (owner, due) | Result |
|---|---|---|---|---|---|---|---|---|---|
| <YYYY-MM-DD> | <primary DB> | <...> | <isolated instance> | <minutes> | <minutes> | <counts, canary, login, migrations> | <none> | <none> | Pass |
| | | | | | | | | | |

## 6. Known gaps / unverified items

- <e.g. "Backup not verified: no isolated restore target/credentials; artifact check passed; drill steps above ready — owner: X">
- <e.g. "PITR window is 1 day on current plan; RPO target is 15 min — recommend upgrading plan (pending customer approval)">
- <e.g. "Redis queue state is not backed up; accepted risk because jobs are idempotent and replayed from source events">
