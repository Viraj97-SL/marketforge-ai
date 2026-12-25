# PLAN-002: CI and release safety net

| Field | Value |
|---|---|
| Status | Approved (2026-12-25) |
| Spec | [SPEC-002](../specs/SPEC-002-safety-net.md) (approved 2026-12-25) |

## Facts that shape this plan

- Railway's "Wait for CI" needs a workflow that runs on push. It is a dashboard setting, so the owner must turn it on.
- With that setting on, users report that variable changes also wait for CI. An urgent change may need the setting off first.
- A package installed from a Git commit has no hash. The core package is therefore installed on its own, by commit, after the locked packages.
- The backend has no `conftest.py`, and its tests differ from the core copies on purpose or by neglect. Nobody has run them in CI, so some may fail on the first run.
- Reformatting touches 72 files, so it comes last, after open branches are merged.

## Tasks

### A. Protect production
- [ ] **T1. Backend CI** (FR-6, FR-8). Install the pinned requirements, import the API and the worker, run the tests, and compare `api/` with the pinned core commit. Repair stale tests without weakening them, and list each one changed. Tests: AC-4, AC-6.
- [ ] **T2. Frontend CI** (FR-7). Type check, lint and build. Tests: AC-5.
- [ ] **T3. Railway waits for CI** (FR-12). **Owner turns the setting on.** I then push a branch-only test and confirm the next release waited. Tests: AC-9.

### B. Checks that mean something
- [x] **T4. Lint baseline** (FR-1, FR-3). Record today's findings per file and rule. New ones fail. Run `mypy --strict` on the listed modules. Tests: AC-1.
- [ ] **T5. Audit and secret scan** (FR-4, FR-5). In all three repos, with dated exceptions. Pin actions to commits and make workflows read-only. Tests: AC-2, AC-3. Core repo done.
- [x] **T6. Coverage** (FR-15). Print what is left out, and remove the upload that always fails.

### C. Repeatable builds
- [ ] **T7. Backend lockfile** (FR-10). Hashed, with CPU-only PyTorch and a pinned `uv`. Compare two builds. Tests: AC-8.
- [ ] **T8. Remove unused copies** (FR-9). Build and start the API and worker without them first. Update the backend's `CLAUDE.md` and `README.md`, which still say the copies are live. Tests: AC-7.
- [ ] **T9. Dependabot** (FR-11). Weekly and grouped, with security updates at once. Core repo done.

### D. Finish
- [ ] **T10. Release check** (FR-14). A workflow that calls the live site after each release. It also confirms that www.marketforge.digital may call the API. Tests: AC-10.
- [ ] **T11. Formatting commit** (FR-2), listed in `.git-blame-ignore-revs`.
- [ ] **T12. Branch protection** (FR-13), with the owner override. Update `sync-repos.sh` if it needs a pull request.

## Test plan

Each gate is proved on a throwaway branch with a deliberate fault: it must fail, then pass once the fault is removed. The faults are never merged.

## Risks

- **The lockfile changes versions in production.** It is released alone, with a before-and-after comparison of versions, API replies and one career summary.
- **"Wait for CI" can skip a deployment** if a check hangs for two hours. T10 notices, because the live version does not change.
- **The audit fails with no change from us.** Dated exceptions, as in the spec.

## Rollback

Each task is its own pull request and can be reverted alone. For the lockfile, restore the previous `requirements.txt` and `Dockerfile`.

## What approval covers

All tasks through to release in the three repos, including deleting the unused backend copies (T8) and setting branch protection (T12). The owner's part is the Railway setting in T3.
