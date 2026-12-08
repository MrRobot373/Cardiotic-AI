# Response to the December 2026 code review

A teammate reviewed the repository and concluded it had no database, a client-side-only login, no persistent audit trail, and an
unauthenticated, unbounded engine service. **That review was done on the `main` branch**, which still holds only the early static web demo
(merged 27 Oct 2026). The product is on `claude/ml-foundation`. Checked with git on 8 Dec 2026:

| | `main` | `claude/ml-foundation` |
|---|---|---|
| `server/` (accounts, database, review, audit, integrations) | absent | 20 files, 118 tests |
| Database | none | SQLite, 14 tables, migrations, nightly backup + restore check |
| Password hashing | none | scrypt |
| Top-level Dockerfile / compose | absent | present, acceptance-tested |
| ONNX models | 4 | 5 |

## Point by point (against `claude/ml-foundation`)

| Review point | Finding | Status |
|---|---|---|
| Demo login with hard-coded users; roles and sign-offs in `localStorage` | True only of the offline sample mode, which runs when no server answers `/api/health`. With the server, sign-in, sessions (HttpOnly, Secure, SameSite=Strict, idle/absolute timeouts), roles and sign-offs are server-side; every API route checks the role | not a defect of the product |
| Route guards only hide links | Pages may render, but their data comes from the server, which answers 401/403. The report page (outside the app frame) now also redirects to sign-in | tidied |
| `next` passed to `navigate` unchecked | **True.** Now only an in-app path (`/…`, not `//…`, `/\…` or control characters) is followed; unit-tested. The server-side single-sign-on `next` was already checked | **fixed** |
| No database, audit in `localStorage` | Not true of the product: SQLite; append-only, HMAC-keyed hash-chained audit with anchors; reads of patient data audited | — |
| Engine `/v1` unauthenticated; Dockerfile binds 0.0.0.0 | **True** for the optional equipment-maker service. Now: bearer token (`CARDIOTIC_ENGINE_TOKEN`) on every route but health, and it refuses to listen beyond loopback without one (exit 7) unless `--allow-unauthenticated`. The hospital product does not run this service | **fixed** |
| No socket timeout, unbounded threads (slow-loris) | **True** of both servers. Now: 60 s socket timeout on both; the main server allows at most 128 simultaneous connections (then an immediate 503). Tested with stalled connections | **fixed** |
| 256 MB bodies read into memory | Uploads are read only after authentication; the monitor endpoint now checks its device token before reading anything; nginx in front buffers and limits; a 24 h Holter is analysed in 30-minute sections (about 1.2 GB peak, not 2.9 GB) | mitigated |
| Standard-library `http.server` "not for production" | A fair point. It runs behind nginx (TLS, buffering, timeouts), with the limits above, and was load-tested (0 errors, 20 readers + continuous uploads). Moving to an ASGI server (e.g. Uvicorn) and PostgreSQL is the scaling step for multi-site or large installations; it is listed as remaining work | accepted, planned |
| README "Planned stack: FastAPI, PostgreSQL, MinIO" | Outdated text that made the plan look like the build; replaced with the stack as built | **fixed** |

**Verification after the fixes:** engine 58, server 118 (+1 needs research data), web 29 unit tests, 2 + 10 browser flows,
Docker image rebuilt and every container acceptance check passed.

**What remains true:** this is not yet a clinically validated or certified product, no independent penetration test has been done, and the
`main` branch should be updated from `claude/ml-foundation` so that nobody reviews or deploys the old demo by mistake.
