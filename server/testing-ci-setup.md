# Testing & CI/CD Pipeline

This document describes the automated **verification** pipeline for the project:
unit tests, integration tests, and static security analysis, all wired into
GitHub Actions so they run on **every push** and **every pull request**.

The pipeline **never deploys**. Deployment to the Kubernetes cluster is a manual
step performed by the operator (see `platform-setup.md`). CI only *checks* the
code and reports back.

---

## 1. Overview

| Workflow | File | Purpose |
| --- | --- | --- |
| CI | `.github/workflows/ci.yml` | Tests, build, lint, dependency & secret scanning |
| CodeQL | `.github/workflows/codeql.yml` | GitHub's semantic SAST (Python + JS/TS) |

Both trigger on `push`, `pull_request`, and can be started manually
(`workflow_dispatch` / the weekly CodeQL schedule).

### Jobs in `ci.yml`

| Job | What it does | Blocking? |
| --- | --- | --- |
| `backend-test` | Spins up PostgreSQL 16, applies migrations, runs the pytest suite with coverage | ✅ yes |
| `backend-quality` | `ruff` lint + format check and `mypy` on the backend | ℹ️ report-only |
| `frontend` | `tsc` type-check and production `vite` build (Biome is report-only) | ✅ yes (type-check + build) |
| `sast-bandit` | Bandit SAST on the backend (blocking) and on vscode-manager (report-only) | ✅ yes (backend) |
| `dependency-audit` | `pip-audit` against the resolved dependency set | ℹ️ report-only |
| `trivy` | Filesystem scan: dependencies, Dockerfiles, Kubernetes manifests, secrets | ℹ️ report-only |
| `secret-scan` | `gitleaks` secret scan across the git history | ✅ yes |

**Why some jobs are report-only.** The pre-existing code was written before the
pinned tool versions used here, so `ruff`/`mypy`/Biome currently report a large
backlog of style/type findings that are unrelated to any single change.
Likewise, dependency CVEs accumulate over time no matter what you push. Blocking
every push on that backlog would be noise, so those jobs run in **report-only**
mode (`continue-on-error: true`) — they still show their output, they just don't
fail the pipeline. The gates that protect correctness and *your own* code
(tests, type-check/build, bandit-on-backend, secret scanning) are blocking.

To make a report-only job blocking later, delete its `continue-on-error: true`
line.

---

## 2. The tests

The backend is a FastAPI + SQLModel application. Two kinds of tests were added,
under `server/learning-platform/backend/tests/`:

### Unit tests (`tests/unit/`) — no database

Fast, isolated tests of pure logic:

- `test_security.py` — password hashing (Argon2) round-trips, wrong-password
  rejection, salting, and JWT access-token creation / signature / expiry.
- `test_seb.py` — the Safe Exam Browser lockdown helpers: header hashing per the
  SEB spec, request verification (config-key / browser-exam-key / user-agent
  fallback), `enforce_seb` returning 403, and the `.seb` file round-trip.
- `test_config.py` — CORS parsing and the computed PostgreSQL DSN.

### Integration tests (`tests/api/routes/`) — against a real database

Full request-path tests (routing → JWT auth → role-based access control →
persistence). They run against a real PostgreSQL, so they also validate the
migrations and ORM mappings:

- `test_courses.py` — create/read/list/update/delete courses, and the RBAC rules
  (a professor only sees their own courses, students are forbidden, etc.).
- `test_groups.py` — admin-only group management, adding members, and the
  "a student belongs to at most one group" rule.
- Plus the pre-existing `test_login.py` and `test_user.py`.

> While writing `test_groups.py`, a real bug surfaced: moving a student between
> groups violated the `uq_student_one_group` unique constraint because
> SQLAlchemy ordered the new `INSERT` before the old `DELETE`. It is fixed in
> `app/api/routes/groups.py` with a `session.flush()` — a good illustration of
> tests catching a genuine defect.

### Running the tests locally

The backend uses [uv](https://docs.astral.sh/uv/). You need a PostgreSQL to test
against; the simplest is a throwaway container:

```bash
cd server/learning-platform/backend

# 1. A disposable PostgreSQL 16 (matches production)
docker run -d --name licenta-test-db \
  -e POSTGRES_USER=postgres -e POSTGRES_PASSWORD=postgres -e POSTGRES_DB=app \
  -p 5432:5432 postgres:16-alpine

# 2. Point the app at it (these override the committed .env)
export ENVIRONMENT=local PROJECT_NAME="Learning Platform" \
  SECRET_KEY=local-dev-secret \
  POSTGRES_SERVER=localhost POSTGRES_PORT=5432 \
  POSTGRES_USER=postgres POSTGRES_PASSWORD=postgres POSTGRES_DB=app \
  FIRST_SUPERUSER=admin@example.com FIRST_SUPERUSER_PASSWORD=local-dev-password

# 3. Install, migrate, test
uv sync
uv run alembic upgrade head
uv run coverage run -m pytest tests/
uv run coverage report
```

---

## 3. Static analysis for vulnerabilities

Four complementary tools cover different classes of problem:

- **Bandit** — SAST for Python. Finds insecure code patterns in *our* source
  (e.g. disabled TLS verification, unsafe subprocess use). The two intentional
  `verify=False` calls on internal cluster traffic are marked `# nosec B501`, so
  bandit stays meaningful and only fails on *new* issues.
- **pip-audit** — matches the resolved Python dependencies against the PyPI
  advisory database (known CVEs).
- **Trivy** — a broad filesystem scan: dependency CVEs, plus **misconfigurations**
  in the Dockerfiles and the Kubernetes manifests, plus a secret scan.
- **CodeQL** — GitHub's semantic analysis engine, run over Python and
  JavaScript/TypeScript with the `security-and-quality` query pack. Results
  appear under the repo's **Security → Code scanning** tab.
- **gitleaks** — scans the whole git history for committed secrets.

### CodeQL / code scanning availability

Publishing CodeQL (and any SARIF) results to the **Security → Code scanning**
tab requires GitHub **code scanning**, which is:

- **free for public repositories**, but
- for **private** repositories requires **GitHub Advanced Security (GHAS)** —
  and GHAS is only available on **organization** accounts, not personal ones.

This repository is a **private personal** repo, so code scanning is currently
unavailable and CodeQL would have nowhere to upload its results. To avoid a
perpetually-failing run, the CodeQL job is **guarded** with
`if: ${{ !github.event.repository.private }}` — it is skipped while the repo is
private and starts running automatically once the repo is made **public** (or
moved to an org with GHAS). Meanwhile the portable scanners in `ci.yml`
(bandit, pip-audit, Trivy, gitleaks) provide the static vulnerability analysis
and work regardless.

> The `codeql.yml` matrix is intentionally limited to `python` and
> `javascript-typescript`. Without that, CodeQL auto-detects every language in
> the repo and tries to build the C/C++ and Go samples under `client/`, which
> fails.

---

## 4. Known findings to address (surfaced by the pipeline)

The pipeline already highlights a few pre-existing issues worth following up:

1. **Committed credentials.** `server/learning-platform/.env` contains
   placeholder credentials (including a `SECRET_KEY`). Production overrides these
   with Kubernetes secrets, so they are not the live values, but committing them
   is still poor hygiene. Recommended: replace with a `.env.example`, add `.env`
   to `.gitignore`, and rotate the values. These example files are allow-listed
   in `.gitleaks.toml` so the scan stays green; remove the allow-list entry once
   the files are gone.
2. **Dependency CVEs.** `pip-audit`/Trivy report several advisories against the
   resolved dependency versions. Review and bump where a fixed version exists.
3. **vscode-manager bandit findings.** Reported in report-only mode; triage and
   either fix or annotate with `# nosec` + justification.

---

## 5. Notes

- Dependencies are installed reproducibly with `uv sync --frozen` against the
  committed `server/learning-platform/uv.lock` (a uv workspace whose one member
  is `backend`).
- The `backend-test` job's environment variables are **throwaway CI values** for
  an ephemeral database — not secrets.
