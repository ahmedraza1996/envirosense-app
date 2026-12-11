# Operating the application database

PostgreSQL 17 with PostGIS runs as the system service on the server (`pg_lsclusters`), listening on 127.0.0.1:5432 only. Everything the application
keeps, except imagery files and the large assessment records, is in the database `envirosense`.

## What is where

| Schema | Holds | Written by |
| --- | --- | --- |
| `iam` | units (tree), users, sessions, sign-in throttling | `api/auth.py` |
| `audit` | `log`: append-only, hash-chained | `api/audit.py` |
| `sem` | damage classes, metric definitions, glossary, model versions, thresholds | migrations; `db/semantic.py` |
| `ingest` | uploads, jobs (queue with retries), job steps | `api/uploads.py` |
| `core` | assessments and alerts (PostGIS outlines) | `api/registry.py` |
| `wf` | alert reviews and their immutable history | `api/reviews.py` |

Files that stay on disk: the uploaded images and aligned JPEGs (`runs/app/uploads/<id>/`), the assessment records and damage maps (`runs/app/assessments/`),
and the caches. The database refers to them; deleting an upload removes both.

## Roles and configuration

- `envirosense_owner` owns the schema and runs migrations and backups. `envirosense_app` is what the running app uses: it reads and writes rows, cannot
  change the schema, and cannot update or delete audit rows or review history.
- Connection strings: `DATABASE_URL` (app) and `DATABASE_MIGRATE_URL` (owner), from the environment or `~/envirosense/.env.db` (mode 600, written by
  `scripts/db_bootstrap.sh`). The session signing key is `ENVIROSENSE_SECRET_KEY` (hex) or `runs/app/auth/secret.key`.
- One-time set-up on a new server: install `postgresql-17 postgresql-17-postgis-3`, run `sudo sh scripts/db_bootstrap.sh`, then
  `cd app && alembic -c alembic.ini upgrade head` with `DATABASE_MIGRATE_URL` set. Data from the file-based version: `python -m app.scripts.db_import_files --apply`.

## Demo accounts
At every start the backend writes a fixed organisation (National, with Punjab and Sindh below it and Karachi below Sindh) and eight accounts
to the database (`api/seed.py`): `admin`, `nda.admin` (administrators), `nda.officer`, `punjab.officer`, `sindh.officer` (approving
officers), `karachi.analyst1`, `karachi.analyst2` (analysts) and `nda.auditor` (auditor). All use the password `abc12345`
(`ENVIROSENSE_DEMO_PASSWORD`), have no forced password change, and are put back to this role, unit and password at the next start if they
were changed. The sign-in page lists them for one-click sign-in. Passwords are still stored only as scrypt hashes.
**Switch this off on any real deployment** with `ENVIROSENSE_DEMO_ACCOUNTS=0`: the accounts are then neither created nor reset, and the
sign-in page no longer lists them (`GET /api/auth/demo-accounts` answers 404).

## Roles and permissions

Roles are rows (`iam.roles`), what a role may do is `iam.role_permissions`, and which permission a route needs is `iam.route_policy` (first matching rule wins, a route without a rule is refused).
The four built-in roles (administrator, analyst, approving officer, auditor) are fixed by the database. An administrator of the top unit creates other roles in the Roles screen or with
`POST /api/admin/roles` (optionally `based_on` an existing role) and changes them with `PUT /api/admin/roles/{key}/permissions` (a reason is required); both are written to the audit log.
`iam.permission_conflicts` lists permission pairs no role may hold together (managing users or reading the audit log, with handling imagery, alerts or exports); the database refuses such a role.
Roles are shared by the whole organisation, so only the top unit manages them; a unit's administrator can assign them. A process keeps roles for up to 10 seconds, a change made through the
application shows at once in that process. The route policy is changed by a migration, not in the application, because a new route needs its rule written with it (a test checks every route has one).

## Approval requests

`wf.approval_requests` holds requests to change the approved default model, a threshold (review confidence) or a custom role's permissions; `wf.approval_policy` says which permission may decide each kind
(`model_approve` for the first two, `users` in the top unit for roles) and how many days a request lives (7). The application files a request instead of making the change; a different active user with
the approving permission approves or rejects it in the Approvals screen (`GET /api/approvals`, `POST /api/approvals/{id}/approve|reject|withdraw`; a rejection needs a reason). The change is made in the same
database transaction as the approval. The database refuses a decision by the requester, edits to a decided request, and a second pending request for the same subject. A request is checked when it is filed by
running the change and rolling it back, so one that could never apply (for example a role that would hold conflicting permissions) is refused at once; one that stops applying before it is decided fails
without changing anything. When no other active user holds the approving permission (one administrator) the change is made at once and recorded as self-approved; the database refuses that flag as soon as
another eligible approver exists. To bring a second administrator in, create the account under Users.

## Migrations

The schema is SQL in `db/migrations/versions/`. Change it by adding a new revision (`alembic -c alembic.ini revision -m "what"`), never by editing an applied one.
The test suite builds the schema from scratch with `downgrade base` then `upgrade head` on `envirosense_test`, so a migration that cannot go both ways fails the tests.

## Backups

`sh scripts/db_backup.sh` writes a compressed dump to `runs/backups/` (keeps the newest 14) and lists it to prove it is readable. `sh scripts/db_restore_check.sh`
restores the newest dump into the test database and compares row counts with the live database. To run it nightly add to the crontab of the project user:

    30 2 * * *  cd $HOME/envirosense && sh scripts/db_backup.sh >> runs/logs/db_backup.log 2>&1

Limits to know: the backups sit on the same disk as the database, so copy `runs/backups/` to another machine or storage as well; imagery and assessment records
are not in the dump (they are files and need their own copy); point-in-time recovery (WAL archiving) is not configured.

## Audit chain

Each audit row carries the hash of the one before. The application's role cannot update or delete rows and the database refuses a row that does not follow the last
one. Someone with administrator rights on the database server could still rewrite the whole chain. To make that detectable, write down the chain head from time to time
in a place the server does not control (the decision log, an email to the supervisor):

    psql "$DATABASE_MIGRATE_URL" -c "select seq, hash from audit.log order by seq desc limit 1"

`GET /api/audit/verify` walks the chain; it matches the written-down head only if the number of entries has not been cut back.

## Ingestion jobs

An upload creates a row in `ingest.jobs`. A worker thread in each app process claims one job at a time (`FOR UPDATE SKIP LOCKED`), beats a heartbeat every 20 s and records
each step in `ingest.job_steps`. A job whose heartbeat is older than 120 s (the process died or the server restarted) goes back to the queue, up to `max_attempts` (3),
then fails with a message. A pipeline error (bad image, no coverage) fails the job at once and is not retried. `GET /api/jobs` lists jobs and steps for the caller's unit tree.

## Semantic layer

`GET /api/semantic/{classes,metrics,glossary,models,thresholds}` serve the governed definitions. The review confidence threshold is read from `sem.thresholds` (cached for 30 s);
an administrator changes it with `PUT /api/admin/thresholds/review_confidence` (value and reason), which keeps the old value in the history and writes the audit log. The approved
default model is the one `sem.model_versions` row with status `approved` (the database allows only one).

## Governance operations (migration 0007)
- **Every quarter:** run the test suite (it records each test's result for the Compliance page), open Compliance and click **Run checks**, download
  the technical file, carry out the internal audit and the oversight test, and file their records in `governance/records/` (`README.md` there).
  Every six months: the incident drill. Review every account on **Access review**.
- **Reference ranges of the unusual-image check:** re-measure after a new training set with `uv run --no-sync python -m app.scripts.reference_image_stats`.
- **Control matrix document:** regenerate after editing `governance/controls.json` with `python app/scripts/control_matrix.py`.
- **Two-step sign-in:** each person switches it on from the account menu. If someone loses their phone, an administrator resets their password
  (Users page): the reset also switches two-step off, so the person signs in with the temporary password, chooses a new one and sets two-step up
  again. The audit row of the reset says that two-step was cleared.
- **Thresholds** are append-only: a value is changed only through an approval request (Thresholds page). The test suite's owner-only clean-up is the
  only place the trigger is switched off.

## Agents (migrations 0008 and 0009)

- **Services**: `sh app/scripts/agents.sh start|stop|status` starts four processes on 127.0.0.1, each with its own log in `runs/logs/agent_*.log`:
  - the tool server (MCP, :8104);
  - the report drafter (A2A, :8101);
  - the incident investigator (A2A, :8102);
  - the audit assistant (A2A, :8103).

  A service refuses to start with less than 1.5 GB of memory available.
- **Memory**: about 0.8 GB for the tool server, which loads the application modules, and about 0.12 GB per agent.
- **GPU server settings**: `app/.env` (git-ignored, mode 600) holds `GPUSTACK_BASE_URL`, `GPUSTACK_API_KEY`, `MODEL_NAME` (qwen3.8-27b),
  `AGENT_MODEL_FAST` and `GUARD_MODEL` (gpt-oss-safeguard-20b). `.env.example` lists the names only. The VM reaches the GPU server over Tailscale.
- **Context window**: the agent model's context is 16,384 tokens. `AGENT_CONTEXT_TOKENS` sets it if the deployment changes.
- **Keys**: the gateway's Ed25519 key is `runs/app/auth/agents_ed25519.pem` (owner-only); agents and the tool server need only the `.pub` file.
  Pseudonyms use an HMAC of the application secret.
- **OS-level isolation is not in place**: the agents and the tool server run under the same operating-system user as the application, so separation
  is enforced in software. Running each agent as its own OS user, without read access to the database settings or the private key, is the
  production hardening step; it needs administrator rights on the host.
- **Traces**: set `OTEL_EXPORTER_OTLP_ENDPOINT` (for example a local Jaeger at http://127.0.0.1:4318) before starting the services. Spans carry
  the `gen_ai.*` attributes, metadata only; prompts and answers stay in the run ledger.
- **Evaluation**:
  - `.venv/bin/python -m app.agents.evals.run_evals drafter|audit` reads only the records.
  - `sh app/scripts/agents_eval.sh drills|injection` runs the planted incidents and the injection cases on the test database.
  - `run_evals scorecard` writes each running version's scorecard, which the release gate reads.

  Results are in `runs/agents/evals/`.
- **Switching agents off**:
  - all agents: the threshold `agents_enabled` (two people);
  - one agent: **Suspend** on the Agents page (one administrator; resuming needs two).
- **Stale runs**: a run still open 20 minutes after it started, with no gateway thread behind it, is closed as failed the next time the Agents page loads.
