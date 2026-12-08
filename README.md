# Cardiotic AI

AI-assisted ECG analysis and cardiac monitoring for hospitals, ICUs and operation theatres.
For hospitals and medical-equipment manufacturers. On-premise. Markets: India and USA first, then EU.

> **Status: working system, not yet validated or cleared for clinical use.** The AI (signal quality,
> heartbeat detection, beat classification, rhythm, 12-lead measurements and 71 diagnostic statements) is
> measured on public data, on patients the models never saw ([ml/reports/RESULTS.md](ml/reports/RESULTS.md)).
> Around it runs a complete on-premise product: ECG file readers (DICOM, HL7 aECG, GE MUSE, Philips, SCP-ECG, EDF, CSV,
> and paper ECGs as PDF or image), machine feeds (folder, DICOM), HIS links in both directions (ADT and orders in, signed
> reports with PDF out), accounts with LDAP, OpenID Connect and two-factor sign-in, reading and sign-off with password confirmation, a keyed and anchorable audit log,
> critical-result notifications, 24 h Holter with beat relabelling and reports, patient data export and erasure, site-threshold management, Live Assist for OT/ICU, install, backup, restore-drill and load-test tools, hashed lock file, SBOM and CI workflow. What this repository cannot contain is listed in
> [What this repository does not contain](#what-this-repository-does-not-contain).

## Start here

| | |
|---|---|
| [docs/AI_ML_ROADMAP.md](docs/AI_ML_ROADMAP.md) | **The AI**: every model, what it learns from, how it is tested, build order |
| [docs/AI_TRAINING_GUIDE.md](docs/AI_TRAINING_GUIDE.md) | **Every model's honest score, and how to improve each one by training on Kaggle** (step by step; GPU-ready code, data download script) |
| [docs/DEPLOYMENT_PLAN.md](docs/DEPLOYMENT_PLAN.md) | **Deploying on your own server for a demo**: step by step, HTTPS, demo ECGs, backups, demo script, troubleshooting |
| [deploy/INSTALL.md](deploy/INSTALL.md) | **Installing at a hospital**: requirements, install, site set-up, HIS, backup, security checklist |
| [server/](server/) | **The server**: accounts, upload and analysis, review and sign-off, audit chain, HL7/FHIR delivery ([API and rules](server/README.md)) |
| [frontend/](frontend/) | **The web app**: worklist, 12-lead review, Holter, reports, settings. One build runs against the server or, without one, on recorded sample data ([how to run](frontend/README.md)) |
| [engine/](engine/) | **The AI engine**: ONNX models with integrity checks, ECG file readers, per-site operating points, HTTP API ([API](engine/README.md)) |
| [ml/](ml/) | AI research code: data loaders, signal processing, models, training, evaluation ([how to run](ml/README.md)) |
| [ml/reports/RESULTS.md](ml/reports/RESULTS.md) | Measured results on patients the models never saw |
| [docs/01_FEATURES_AND_LOGIC.md](docs/01_FEATURES_AND_LOGIC.md) | Every feature, how it works, the rules and logic behind it |
| [docs/02_REMAINING_DEVELOPMENT.md](docs/02_REMAINING_DEVELOPMENT.md) | Development status: what is done and the few engineering items still open |
| [docs/03_MANAGEMENT_ACTIONS.md](docs/03_MANAGEMENT_ACTIONS.md) | What the owner and management must do: regulatory, clinical, legal, security, people |
| [docs/04_ARCHITECTURE.md](docs/04_ARCHITECTURE.md) | Architecture, modules, API, database, deployment, tests |
| [docs/05_OWNER_TODO.md](docs/05_OWNER_TODO.md) | **What remains, in order, for the owner and management** (decisions, regulatory, clinical, data, security, go-to-market) |
| [docs/OPERATIONS_RUNBOOK.md](docs/OPERATIONS_RUNBOOK.md) | Running it: monitoring, backup and restore drill, upgrade, incidents, capacity (measured) |
| [docs/regulatory/](docs/regulatory/README.md) | **Draft regulatory pack** for the consultant: intended use options, requirements and traceability, risk analysis, threat model, model cards, validation protocol, instructions for use |
| [docs/PRODUCT_PLAN.md](docs/PRODUCT_PLAN.md) | Review of the original research, product definition, regulatory path, data, AI/ML design, architecture, roadmap, team, risks and **open decisions** (section 14) |
| [docs/ui-concept/index.html](docs/ui-concept/index.html) | Earlier static UI concept (superseded by frontend/). Open it in a browser; switch screens with the bar at the top and switch theme with the moon icon |

![ECG review — demo app](frontend/screenshots/review-light.png)

## Product line

| | Product | What it does |
|---|---|---|
| A | **ECG Review** | Recorded 12-lead and long ECGs: signal quality, measurements (rate, PR, QRS, QT/QTc, axis), rhythm findings, clinician review and signed reports. First commercial product |
| B | **Live Assist** | Advisory review flags from live monitor streams, beside (never instead of) the bedside monitor's alarms. Silent-mode study first |
| C | **Periop Insight** | ECG time-aligned with ABP, SpO₂ and other vitals for intra-operative case review |

## What this repository does not contain

Everything below needs a real hospital, real equipment or an agency, not more code:

| Gap | Why it matters |
|---|---|
| Regulatory clearance (CDSCO / FDA), a quality system (ISO 13485 / IEC 62304 / ISO 14971) and a clinical validation on a partner hospital's ECGs | Nothing here may be used for patient care until then |
| Real vendor files and real devices: the ECG readers, the DICOM receiver, the HL7 links, LDAP and OpenID Connect are tested against the specifications and test counterparts, not against each cart model, the hospital's interface engine or its identity provider | Each installation tests each of them once with the hospital's own equipment (deploy/INSTALL.md) |
| Monitor gateways: Live Assist takes a documented JSON stream (`POST /api/live/ingest`); the converter from a given monitor vendor's own protocol to it is part of the hospital's integration | A gateway, or a vendor-specific adapter, is needed per monitor make |
| Phone photographs of paper ECGs with perspective and shadows are not simulated in the digitiser tests; scans and PDFs are | Test with the hospital's own printouts |
| AI limits, measured: atrial flutter and long QT stay weak (a flutter detector was tried and did not clear its pre-declared bar); women's MI AUC 0.92 vs men's 0.95; the 12-lead signal-quality model flags clean limb leads; QRS, QT and QTc are not reported from 3 × 4 printouts | ml/reports/RESULTS.md §7.6, §2.1, §9, §11 |
| Silent-mode study of Live Assist before flags are shown to clinicians (site default: silent) | docs/PRODUCT_PLAN.md |

## Stack (as built)

| Part | Technology | Why |
|---|---|---|
| AI engine | Python 3.13, NumPy/SciPy, **ONNX Runtime** (CPU) | small, deterministic, no GPU needed; models verified by SHA-256 at start |
| Server | Python standard-library HTTP server (`server/`), one process, behind **nginx** (TLS, buffering, timeouts) | no web framework to patch; socket timeouts and a connection cap built in; load-tested (docs/OPERATIONS_RUNBOOK.md) |
| Database | **SQLite** (WAL, full sync), one file on a Docker volume; schema migrations; keyed hash-chained audit log | right for one hospital server; backups with `deploy/backup_docker.sh` |
| Authentication | scrypt passwords, server-side sessions (HttpOnly, Secure, SameSite=Strict), lockout, TOTP, LDAP/AD, OpenID Connect, roles checked on every API route | |
| Web app | React 18, TypeScript, Vite, Tailwind, Radix | runs against the server, or offline on sample data for demonstrations |
| Integration | HL7 v2.5.1 over MLLP (TLS optional), FHIR R4, DICOM C-STORE, watched folders | |
| Packaging | One Docker image (Python 3.13 and Node 22 pinned by digest, hashed lock file), docker compose, SBOM | |
| Training (research only) | PyTorch | not shipped |

The original plan (`docs/PRODUCT_PLAN.md`) named FastAPI, PostgreSQL/TimescaleDB and MinIO; they were not needed for a single-server
product. Moving to PostgreSQL and an ASGI server is the scaling step for multi-site or very large installations (`docs/05_OWNER_TODO.md`).
**Note:** the `main` branch still holds only the early static web demo (no server, no database, demo sign-in); the product is on `claude/ml-foundation`.

## Intended-use caution

Cardiotic AI is intended to support qualified clinicians. It is not a substitute for clinical
judgement or for the bedside monitor's alarms. No version of this software is cleared or
approved as a medical device yet.
