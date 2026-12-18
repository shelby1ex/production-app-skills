# Managed Service Backups

Managed providers make backups easy to enable and easy to **think** you enabled. Check the plan tier, the retention window, the restore target, and run a restore test. Feature names and limits change — verify in the provider's current docs/console before reporting.

## What to verify for any managed database

1. **Automated backups are on** in the actual environment (not only the default/dev project).
2. **Retention window** is at least your policy (7 days is common minimum; 30–35 days on higher tiers).
3. **Point-in-time recovery (PITR)** is enabled and covers the required window — some providers gate PITR behind a paid add-on or plan.
4. **Deletion protection** / final snapshot on delete is on for production.
5. **Copies exist outside the primary region/account** (cross-region snapshot copy, geo-redundant backup, second provider) if RPO/RTO or disaster policy requires regional failure.
6. **Who can restore** (console/API credentials, IAM roles) and whether the app runtime credentials could delete backups.
7. **Restore target:** a new instance, a branch/clone, or a point-in-time database — know the exact procedure and how connection strings/secrets are swapped.
8. **What is NOT covered** by DB backups: object storage/uploads, auth provider configuration, Redis cache/queue data, search indexes, external SaaS data, DNS, app secrets.

## Provider notes

### Amazon RDS / Aurora (PostgreSQL, MySQL, MariaDB)

- Automated backups + PITR: set **Backup retention period** 1–35 days (0 disables!). Enable in the parameter group/instance settings; check `BackupRetentionPeriod`.
- Multi-AZ is synchronous HA, **not** a backup; snapshots/backups are separate.
- Copy snapshots cross-region (`aws rds copy-db-snapshot --source-region ... --kms-key-id ...`) or use AWS Backup vault with cross-region/cross-account copy and Vault Lock for immutability.
- Deletion protection: `DeletionProtection=true`; "final snapshot on delete" should be enabled.
- Aurora: backtrack is not a substitute for PITR; Aurora continuous backups support PITR within retention.
- Restore drill: `aws rds restore-db-instance-to-point-in-time --source-db-instance-identifier prod-db --restore-time 2026-12-18T10:00:00Z --target-db-instance-identifier drill-db ...` (or `restore-db-cluster-to-point-in-time` for Aurora), point a staging app at it, verify, delete.
- Also back up: S3 buckets (versioning + replication), EBS volumes, Secrets Manager values (export/escrow).

### Google Cloud SQL / AlloyDB

- Cloud SQL: automated backups + **point-in-time recovery** requires binary logging/WAL archiving enabled (`--enable-bin-log` for MySQL, `point_in_time_recovery_enabled` / WAL archiving settings for Postgres; check current flag). Retention set per instance (`retained_backups` / transactions logs days).
- On-demand backups plus cross-region backup copies where configured; deletion protection.
- Restore: clone instance to a point in time (`gcloud sql instances clone ... --point-in-time ...`), verify, then delete clone.
- GCS: object versioning + retention policies / bucket lock + dual-region or transfer.

### Azure Database for PostgreSQL / MySQL / SQL

- Automated backups with configurable retention (7–35 days typically) and geo-redundant backup storage option; PITR included in retention window for flexible servers.
- Verify "geo-redundant backup" is actually enabled and in the right paired region; deletion protection/locks on the server and resource group.
- Restore: point-in-time restore creates a new server; verify then delete. Azure Backup vaults with soft delete/immutable vault for VM/disk workloads.

### Neon (serverless Postgres)

- Restore window (PITR) depends on plan (e.g., hours on free, days on paid) — check current plan limits in console/docs.
- Restore via **branching**: create a branch at a timestamp/LSN before the incident, verify data on a branch, then repoint the app's connection string or promote/restore.
- Destruction is retained for a limited window (per plan) — deleting a project is not instantly irreversible, but do not rely on it as backup.
- Take periodic `pg_dump` snapshots to separate object storage if you need protection beyond the plan window or against account loss.

### Supabase

- Database: daily backups on paid plans; **PITR** is an add-on with a retention window (e.g., 1–28 days depending on add-on) — confirm it is enabled on the project.
- Restore via Dashboard/CLI (PITR to a point in time or backup restore); restoring overwrites the project DB — snapshot a safety backup first and understand downtime.
- **Not covered by DB backups:** Storage objects (back up via scheduled sync/replication), Auth configuration/providers/email templates (export config; users live in `auth.users` which is in the DB), Edge Function secrets, Realtime config, RLS policies live in DB migrations.
- Keep schema/migrations in git; treat the dashboard as configuration that must be reproducible.

### Railway, Render, Fly.io, Heroku, DigitalOcean App Platform

- Backup/PITR features vary by add-on and plan: Railway/Heroku Postgres offer scheduled backups/PITR at higher tiers (verify current plan); Render Postgres has PITR on paid tiers; Fly Postgres volumes need `fly volumes snapshots`/manual dumps (Fly does not automatically back up your volume the way a managed DB does) — verify.
- For any of these, if PITR is not included in your plan: run scheduled `pg_dump`/`pg_restore`-verified backups from CI/cron to a separate S3/R2 bucket, and store snapshots off-platform.
- Heroku: `pg:backups:schedule`, `pg:backups:capture`, `pg:backups:restore`; downloads via `pg:backups:download`; verify plan retention.
- Render: check `backupsEnabled`/PITR per plan; download manual backups to external storage if needed.
- Fly.io: schedule `pg_dump` via a Fly machine/cron to Tigris/S3; snapshots of volumes are same-provider only.

### MongoDB Atlas

- Cloud Backup / Continuous Cloud Backups depend on cluster tier (M0/M2/M5 have limited or no backup; M10+ supports snapshot/cloud backup; continuous backups require higher tiers/options) — verify in the Atlas console under Database → Backup.
- Restore: export/download snapshot or restore to a new cluster/point in time; test restores monthly/quarterly.
- Configure alert: Backup Jobs failing / oplog window smaller than backup interval. Oplog size limits PITR window on the low end.
- Enable multi-region/cross-region snapshot distribution where required; restrict backup restore permissions.

### Redis Cloud / Upstash / ElastiCache / MemoryDB

- Most managed Redis persistence (RDB/AOF) is for node recovery, not point-in-time history. Upstash has daily backups / PITR on certain plans (verify); Redis Cloud has backup/PITR options per subscription; ElastiCache (non-serverless) supports snapshots; ElastiCache Serverless has no backups for data (verify).
- If Redis is only a cache, record "no backup required — regenerable" explicitly. If it holds queue state or durable data, either export RDBs offsite or move that state to a backed-up store.

### Object storage

| Provider | Built-in | Offsite/isolation checklist |
|---|---|---|
| **Amazon S3** | Versioning, Cross-Region Replication, Object Lock, MFA delete | Replication destination in separate account; replication role separate from app role; block public access; lifecycle does not expire noncurrent versions early; S3 Inventory or listing manifest |
| **Cloudflare R2** | Versioning (check plan), object lifecycle | No cross-region replication on all plans — sync to a second account/provider with `rclone`/Worker cron; enable versioning; bucket locks for immutability |
| **Google Cloud Storage** | Object versioning, dual-region, Transfer Service, retention policy + bucket lock | Replication/transfer to second project; uniform bucket-level access; versioned retention |
| **Azure Blob** | Versioning, point-in-time restore for block blobs, geo-redundant storage, immutable containers | RA-GRS + immutable policy; separate subscription copy |
| **Supabase Storage** | None beyond the bucket | Scheduled backup bucket/account sync + versioning; verify restore of an object |
| **Backblaze B2 / Wasabi** | Object versioning, lifecycle | Secondary provider copy for 3-2-1 if the primary is B2/Wasabi |

### Auth and SaaS data

- **Auth0:** user export via bulk user export job (`POST /api/v2/jobs/users-exports`) or `auth0 export:users`; configuration (clients, connections, actions, rules) via Auth0 Deploy CLI / Terraform — store in git. Password hashes are exportable subject to policy; document the recovery path.
- **Clerk:** users export via Backend API/dashboard; instance configuration in code/dashboard. Check plan export limits.
- **Firebase Auth:** `firebase auth:export users.json --format=json` (includes password hashes only with additional permission/conditions); keep users in a backed-up store or run scheduled exports.
- **Stripe / payment providers:** Stripe maintains your account data; still export/record products, prices, webhook endpoints, and keep API keys in the secret manager. You cannot "restore" Stripe from your backup, so document operational dependency.
- **CMS/SaaS (Sanity, Contentful, Airtable, Notion):** check built-in history/backup windows; schedule API exports for content you cannot regenerate.

## PITR verification (do this once, then repeat quarterly)

PITR is easy to believe in and easy to misconfigure. Prove it:

1. **Create a canary:** insert a uniquely identifiable row (e.g., `id = 'pitr-canary-<timestamp>'`) into a production table and note the UTC timestamp just after commit (T1). Wait a minute; note T2. Delete the row (or wait for the real incident scenario) and note T3.
2. **Restore to T1+30 s** into a new instance/branch/clone using the provider's PITR mechanism.
3. **Verify:** canary row exists in the restored instance; rows created after T3 do not; sequences/constraints intact; run a read-only query the app uses.
4. **Measure:** restore start → ready time (component of RTO); gap between last recoverable data and incident (actual RPO).
5. **Clean up:** delete the restored instance/branch; delete the canary from production if still present.
6. **Log** the drill in the runbook with timestamp, instance identifiers, and result.

If PITR is unavailable on your plan, that is a finding against the RPO requirement; either upgrade (ask the user before changing billing) or increase backup frequency + offsite copies and state the real RPO.

## Verification checklist

- [ ] For every managed store: plan tier, backup retention, PITR window, and deletion protection confirmed from console/CLI output (not assumed).
- [ ] Cross-region/cross-account copies configured where required; backup credentials separated from app credentials.
- [ ] Object storage versioning/replication enabled and an object-deletion restore was tested.
- [ ] Auth provider configuration/users export path documented and tested (at least list/export count).
- [ ] Restore/PITR drill executed and logged in `docs/runbooks/backups.md`; actual RTO/RPO recorded.
- [ ] Billing/plan limitations that prevent meeting RPO/RTO reported to the user with a recommendation.
