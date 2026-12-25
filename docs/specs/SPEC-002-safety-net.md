# SPEC-002: CI and release safety net

| Field | Value |
|---|---|
| Status | Approved (2026-12-25) |
| Owner | Viraj |
| Created / Updated | 2026-12-25 |
| Related | [PLAN-002](../plans/PLAN-002.md), [SPEC-001](SPEC-001-repair-collection-and-models.md) |

## 1. Problem

Our checks do not stop bad code, and one repo's checks do not cover the other two. Measured on 2026-12-25:

- All 31 finished CI runs on record have failed, so nobody can tell a new problem from an old one. The lint job has 1,613 findings; 181 can be fixed automatically. 72 files are not in the standard format.
- The lint job stops at the first failing step, so the format check never runs. `mypy` is installed in CI but never called.
- The dependency audit ends in `|| true`, so it can never fail.
- The backend and frontend have no CI. The backend deploys on every push to `master`, even if its tests would fail.
- `main` has no branch protection, so a merge is possible with failing checks.
- Neither Python repo has a lockfile. Production installs whatever versions are newest on the day it builds.
- The backend holds copies of core files by hand: `api/main.py`, `api/security.py` and unused, out-of-date copies under `src/marketforge/`. A missed copy reaches production without any warning.
- Coverage is reported as 74%, but 17 path patterns are left out of the count, including most agents. The coverage upload also fails, because it has no token.

## 2. Goals and success metrics

- G1: A red check always means a new problem. Baseline: no CI run has passed.
- G2: No commit reaches production without passing tests in its own repo.
- G3: Building the same commit twice installs the same versions.
- G4: The full set of checks takes under 8 minutes. Baseline: the test job takes 3 min 45 s.

## 3. Non-goals

- Fixing all 1,613 old findings by hand.
- Application security fixes (SPEC-005).
- Merging the three repos into one.
- Paid services.

## 4. Users and stories

- As the owner, I want a red mark to mean "stop", so that I can trust a green one.
- As the owner, I want last week's version back in minutes when a release goes wrong.

## 5. Functional requirements

| ID | Requirement | Priority |
|---|---|---|
| FR-1 | CI MUST fail on any lint finding that is not in a recorded baseline. The baseline MUST only shrink. | P0 |
| FR-2 | Automatic fixes and formatting MUST be applied once, in a commit that changes nothing else. | P1 |
| FR-3 | `mypy --strict` MUST run on a listed set of modules, starting with those added since SPEC-001. New modules MUST join the list. | P1 |
| FR-4 | The dependency audit MUST fail CI on a known vulnerability, unless it is listed with a reason and an expiry date of at most 90 days. | P0 |
| FR-5 | A secret scan MUST run in CI on all three repos. | P0 |
| FR-6 | The backend MUST have CI that installs its pinned requirements, imports `api.main` and `worker`, and runs its tests. | P0 |
| FR-7 | The frontend MUST have CI that runs the type check, lint and build. | P0 |
| FR-8 | Backend CI MUST fail if `api/main.py` or `api/security.py` differs from the pinned core commit. | P0 |
| FR-9 | The unused copies under the backend's `src/marketforge/` MUST be removed after a build proves they are never loaded. | P1 |
| FR-10 | Backend dependencies MUST install from a lockfile with hashes. | P0 |
| FR-11 | Dependency update pull requests MUST be opened weekly and grouped, with security updates at once. | P1 |
| FR-12 | Railway MUST wait for CI before it deploys. | P0 |
| FR-13 | `main` and `master` MUST require passing checks before a merge. | P1 |
| FR-14 | A check MUST call the live site after each release: health, snapshot, jobs and one page. It MUST NOT call a model. | P1 |
| FR-15 | The coverage report MUST state what is left out. The threshold MUST NOT fall. | P2 |

## 6. Acceptance criteria

- AC-1 (FR-1): Given a pull request that adds one unused import, then the lint job fails and names that line. Without it, the job passes.
- AC-2 (FR-4): Given a dependency with a known vulnerability that is not listed, then the audit fails. Given an expired exception, then it fails.
- AC-3 (FR-5): Given a commit with a fake key in a supported format, then the scan fails.
- AC-4 (FR-6): Given a `worker.py` that imports a name missing from the pinned package, then backend CI fails.
- AC-5 (FR-7): Given a type error in a page, then frontend CI fails.
- AC-6 (FR-8): Given a pin update without the copied API files, then backend CI fails and names the file.
- AC-7 (FR-9): Given the copies are removed, then the image builds, and the API and worker both start.
- AC-8 (FR-10): Given one commit built twice, then the installed versions are identical.
- AC-9 (FR-12): Given a backend commit with a failing test, then Railway does not deploy it.
- AC-10 (FR-14): Given a release that returns 500 on the snapshot, then the check fails within 5 minutes of the release.

## 7. Non-functional requirements

| ID | Category | Requirement |
|---|---|---|
| NFR-1 | Cost | GitHub's free allowance only. The three repos are public. |
| NFR-2 | Security | Workflows get read-only permissions, and third-party actions are pinned to a commit. |
| NFR-3 | Reliability | Tests make no live network calls. Only the release check does. |

## 8. Interfaces and data

No changes to the database, the public API or the pages.

## 9. Edge cases and failure modes

- A formatting commit makes old lines look new in `git blame`. List it in `.git-blame-ignore-revs`.
- Open branches will conflict with the formatting commit. Merge or close them first.
- An audit can fail on a day when nobody changed anything. The dated exception list is the way out.
- Four packages have known advisories and no fixed version: chromadb, lightgbm, orjson and pillow. They need exceptions on day one.
- A failing check must not block an urgent rollback. The owner can still redeploy the previous version in Railway.

## 10. Assumptions

- A1: Railway can wait for GitHub checks. Confirmed in its [documentation](https://docs.railway.com/deployments/github-autodeploys): the workflow must run on push, and the owner turns the setting on in the dashboard.
- A2: PyTorch can be locked to its CPU build with `uv`, which would also shrink the image. The option is documented as a preview feature, so the `uv` version is pinned.

## 11. Open questions

The owner approved the spec on 2026-12-25 with the recommended answers:

- Q1: Merges need passing checks, with an owner override for emergencies.
- Q2: The unused copies in the backend are deleted once AC-7 passes on a branch.

Still open:

- Q3: Are the backend and frontend repos meant to be public? All three are public today.

## 12. Rollout and rollback

1. Backend and frontend CI, and the copied-file check. These protect production and change no code.
2. Lint baseline, audit and secret scan.
3. Lockfile and Railway wait.
4. Formatting commit, then branch protection.

Rollback: each step is its own commit and can be reverted alone.

## 13. Traceability

| Requirement | Acceptance criteria | Planned tests | Status |
|---|---|---|---|
| FR-1 to FR-3 | AC-1 | Trial pull request with a deliberate fault | Done, except the formatting commit (T11) |
| FR-4, FR-5 | AC-2, AC-3 | Trial pull request with a deliberate fault | Done |
| FR-6 to FR-9 | AC-4 to AC-7 | Backend and frontend CI | Done |
| FR-10 to FR-13 | AC-8, AC-9 | Two builds compared; release seen to wait for CI | Done; a blocked deploy was not tried |
| FR-14, FR-15 | AC-10 | `tests/test_release_check.py` in the backend | Done |
