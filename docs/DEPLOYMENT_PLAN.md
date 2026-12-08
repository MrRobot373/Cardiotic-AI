# Deployment plan — local server, for a client and management demonstration

**Goal:** Cardiotic AI running on your own server, reachable from the demo laptops on your network over HTTPS, loaded with demo ECGs,
backed up, and rehearsed. **Time:** about one working day for the first install (half a day if Docker and nginx are already there),
plus one rehearsal.

**What this deployment is:** a demonstration of a working product with sample (public, de-identified) ECGs and fictional patients.
It is **not** a clinical installation: no real patients, no connection to a hospital system, no clinical claims (see section 9).

Every step below was tested on 7 Dec 2026 in a clean Linux machine with the image built from commit `3683c05` or later:
HTTPS through nginx with a self-signed certificate, sign-in from the server's own screen over `http://localhost`, the watched-folder
feed inside Docker, the Docker backup and its verification, all 35 demo files, and the full container acceptance test.

---

## 0. Before you start (decide and collect)

| Item | Decision / what to have |
|---|---|
| Code version | Use the branch **`claude/ml-foundation`** (or merge it into `main` first). **`main` today holds only the early web demo with no server**, so do not deploy from it. |
| Server | Linux (Ubuntu 22.04 or 24.04 LTS recommended), **4 CPU cores, 8 GB RAM, 50 GB free disk**, on the office network, with a fixed IP address |
| Name | A name the laptops can open, e.g. `cardiotic.local` (an entry in your office DNS, or in each demo laptop's hosts file) |
| Certificate | Your company's internal certificate authority if you have one; otherwise a self-signed certificate (step 4) |
| People | One IT person to install (half a day); the presenter; someone playing "technician" in the demo |
| Laptops | Chrome or Edge (the only browsers tested) |
| Internet | Needed once, to build the image (step 2). The server itself needs no internet to run. |

## 0b. On a shared Windows server (your case)

Your server is a Windows machine (2 × Xeon Platinum 8173M, 112 threads, 128 GB RAM, RTX 6000 Ada) shared with other projects.
Cardiotic AI needs only a small, fixed slice of it, and **no GPU** (the AI runs on the CPU with ONNX Runtime; measured: 20 readers and
continuous uploads on 4 cores, 0 errors). Give it a **Hyper-V virtual machine running Ubuntu Server 24.04 LTS** and do steps 1–11 inside it:

| VM setting | Value | Why |
|---|---|---|
| vCPU | 4 | what the load test used; more is not needed for a demo |
| Memory | 8 GB, **static** (dynamic memory off) | predictable; the other projects keep the rest |
| Disk | 60 GB dynamically expanding VHDX, on the SSD RAID | about 150 KB per 12-lead ECG, 1.5 MB per 30-minute Holter |
| Network | an **External** virtual switch on "Ethernet 2", fixed IP (DHCP reservation or static) | the VM gets its own address on the office network, so ports 80/443 never clash with the other projects or IIS |
| Generation / boot | Generation 2, Secure Boot template "Microsoft UEFI Certificate Authority" | needed for Ubuntu on Hyper-V |
| GPU | none | not used |
| Checkpoints | take one after step 8 ("demo ready") | one-click return to a known state before the demo |

Windows side (administrator PowerShell, once): `Enable-WindowsOptionalFeature -Online -FeatureName Microsoft-Hyper-V -All` (Windows 10/11 Pro)
or `Install-WindowsFeature -Name Hyper-V -IncludeManagementTools -Restart` (Windows Server); then create the switch and VM in Hyper-V Manager
and install Ubuntu Server from its ISO with OpenSSH enabled. **These Windows steps were not tested by the developers** (everything from step 1
on was); ask your IT team, who know the other projects on this machine, to do them.

If Hyper-V cannot be used: WSL2 with Ubuntu and Docker Engine inside it also works for a demo, but (a) other laptops reach it only after a
Windows port-forward (`netsh interface portproxy`) and a firewall rule, (b) it shares ports 80/443 with anything else on the machine (use
e.g. 8443 in the nginx config), and (c) limit its share in `%UserProfile%\.wslconfig` (`[wsl2]` `processors=4`, `memory=8GB`). Do not run the
Python server directly on Windows: it has never been tested there.

## 1. Prepare the server (IT, ~1 hour)

```bash
# Docker Engine with the compose plugin (Docker's own repository: https://docs.docker.com/engine/install/ubuntu/)
sudo apt-get update && sudo apt-get install -y ca-certificates curl git nginx openssl chrony
#   ... install docker-ce, docker-ce-cli, containerd.io, docker-compose-plugin as in Docker's guide, then:
docker --version && docker compose version          # Docker 24 or newer
timedatectl status                                  # clock synchronised: yes  (signatures and the audit log carry the server time)
sudo ufw allow 22/tcp && sudo ufw allow 80/tcp && sudo ufw allow 443/tcp && sudo ufw enable   # only SSH and the web ports
```

## 2. Get the code and build the image (~20–30 min)

On the server if it has internet, otherwise on any Linux machine with internet and Docker:

```bash
sudo git clone -b claude/ml-foundation https://github.com/MrRobot373/Cardiotic-AI.git /opt/cardiotic
cd /opt/cardiotic
docker build -t cardiotic:0.1.0 .
#   Docker Hub refuses ("rate limit")? use the same official images from Google's mirror:
#   docker build -t cardiotic:0.1.0 --build-arg NODE_IMAGE=mirror.gcr.io/library/node:22-slim@sha256:5ec23b7c622b00547753bc6ffd78085dd868a68aeb41c8e0a1418f033e13d96d \
#       --build-arg BASE_IMAGE=mirror.gcr.io/library/python:3.13-slim@sha256:09a17cad02668ae61ece136b4fd36ac3849e14f670ebedb637ea3e15580525bc .
```
Built elsewhere? Move it: `docker save cardiotic:0.1.0 | gzip > cardiotic-0.1.0.tar.gz`, copy the file and the `/opt/cardiotic`
folder to the server, then `docker load < cardiotic-0.1.0.tar.gz`.

## 3. Start it (~5 min)

```bash
cd /opt/cardiotic
docker compose up -d
curl -s http://127.0.0.1:8720/api/health      # {"status": "ok", "models_verified": true, ...}
docker compose exec cardiotic cardiotic-server create-user admin "IT Administrator" admin --title "IT administrator"   # asks for a password
```
- The app listens on **127.0.0.1:8720 only**; other computers reach it through nginx (step 4).
- Data (patients, ECGs, reports, audit log, **audit key**) lives in the Docker volume `cardiotic_cardiotic-data`.
- **Quick check on the server's own screen:** open `http://localhost:8720` in Chrome on the server and sign in as `admin`. (Tested: works without HTTPS on the same machine only.)

## 4. HTTPS for the demo laptops (~30 min)

The app sets secure-only sign-in cookies, so **other computers must use HTTPS** (over plain `http://server-ip` sign-in will not work).

**Certificate.** Best: ask your IT for one from the company CA for `cardiotic.local`. Otherwise make a self-signed one:
```bash
sudo mkdir -p /etc/cardiotic/tls && cd /etc/cardiotic/tls
sudo openssl req -x509 -newkey rsa:2048 -nodes -days 365 -subj "/CN=cardiotic.local" \
  -addext "subjectAltName=DNS:cardiotic.local,IP:<SERVER-IP>" -keyout cardiotic.key -out cardiotic.crt
```
With a self-signed certificate the browser shows a warning. **Install `cardiotic.crt` as a trusted certificate on each demo laptop**
(Windows: double-click → Install Certificate → Local Machine → "Trusted Root Certification Authorities"), so the client never sees a warning.

**nginx.**
```bash
sudo cp /opt/cardiotic/deploy/nginx.conf.example /etc/nginx/sites-available/cardiotic
sudo sed -i -e 's/cardiotic.hospital.example/cardiotic.local/g' \
  -e 's#/etc/ssl/certs/cardiotic.crt#/etc/cardiotic/tls/cardiotic.crt#' -e 's#/etc/ssl/private/cardiotic.key#/etc/cardiotic/tls/cardiotic.key#' \
  /etc/nginx/sites-available/cardiotic
sudo ln -sf /etc/nginx/sites-available/cardiotic /etc/nginx/sites-enabled/cardiotic && sudo rm -f /etc/nginx/sites-enabled/default
sudo nginx -t && sudo systemctl reload nginx
```
**Name.** Add `<SERVER-IP> cardiotic.local` to your office DNS, or to each laptop's hosts file
(Windows: `C:\Windows\System32\drivers\etc\hosts`, edit as administrator).

**Check from a laptop:** `https://cardiotic.local` shows the sign-in page with a padlock, and `http://cardiotic.local` redirects to it.

The included `docker-compose.yml` already makes the app see each laptop's own address through nginx (so one person's wrong passwords
never block the others, and the request log shows who is who). Tested.

## 5. Set up the site and users (~30 min, in the browser as `admin`)

1. **Settings → Site:** site name (your company or the client's department; it is printed on every report), **time zone `Asia/Kolkata`**.
2. **Settings → Users & roles:** create the demo users, for example
   - `drdemo` — Cardiologist (reads and signs)
   - `techdemo` — Technician (uploads, sends for reading)

   Each must choose their own password at first sign-in (by design). Do that before the demo day, and write the passwords down for the presenters.
3. **Settings → Integrations → Result notifications:** keep *Critical* on and *Sound* on (it is part of the demo).
4. Leave **two-factor**, **LDAP/SSO**, **HIS** and **Live Assist** off for this demo unless you want to show them; they need extra set-up.

## 6. Load the demo ECGs (~15 min)

The repository has 35 ready demo files in `deploy/demo/ecgs/` (real public ECGs, fictional patients; see `deploy/demo/README.md`).

**Option A — show "a machine sending ECGs" (recommended, tested inside Docker):**
```bash
sudo mkdir -p /srv/ecg-inbox/cart1 && sudo chown -R 10001 /srv/ecg-inbox      # 10001 = the app's user inside the container
# in docker-compose.yml, under volumes, uncomment:   - /srv/ecg-inbox:/inbox
docker compose up -d
```
Then **Settings → Integrations → ECG machines → Export folders:** name `Cart 1`, path `/inbox/cart1`, location `OPD ECG room`, Save.
During the demo, copy a few files into `/srv/ecg-inbox/cart1/` (for example from a laptop with WinSCP). They appear on the worklist within
about 10 seconds, and imported files move to `processed/`.

**Option B — upload in the browser:** sign in as `techdemo`, open **Upload**, and drop files from `deploy/demo/ecgs/`.

Pre-load about **20 ECGs and one Holter** before the demo, so the worklist looks like a working department. Keep 2–3 (including a
critical one, e.g. `UH-20400_Ramesh-Kulkarni_E0002.dcm`) to add live during the demo.

## 7. Backups and safety (~15 min)

```bash
sudo mkdir -p /backup/cardiotic
# nightly at 02:00
( sudo crontab -l 2>/dev/null; echo "0 2 * * * cd /opt/cardiotic && sh deploy/backup_docker.sh /backup/cardiotic >> /var/log/cardiotic-backup.log 2>&1" ) | sudo crontab -
sh deploy/backup_docker.sh /backup/cardiotic        # run once now: prints "... audit chain ok"
# keep a copy of the audit key somewhere safe and separate (needed to verify the log after a restore):
docker compose cp cardiotic:/data/cardiotic.db.audit.key /root/cardiotic-audit.key && sudo chmod 600 /root/cardiotic-audit.key
```
Check a backup can be read (a throw-away container; nothing on the live system changes):
```bash
mkdir -p /tmp/drill && cp /backup/cardiotic/cardiotic-*.db.gz /root/cardiotic-audit.key /tmp/drill/ && cd /tmp/drill && gunzip -f *.gz && chmod -R a+rwX /tmp/drill
docker run --rm -v /tmp/drill:/b -e CARDIOTIC_AUDIT_KEY_FILE=/b/cardiotic-audit.key cardiotic:0.1.0 --db /b/$(ls /tmp/drill | grep '\.db$' | tail -1) verify-audit   # {'ok': True, ...}
```

## 8. Verify before the demo day (~30 min)

- [ ] `https://cardiotic.local` opens on every demo laptop with a padlock (no warning)
- [ ] Sign in as `techdemo`, upload one file, then sign out; sign in as `drdemo`, open it, accept the findings, **Sign & send report** (asks for the password), **View report** opens the PDF
- [ ] A critical ECG shows the **red banner**; *Acknowledge* removes it
- [ ] A Holter opens (trend, events, strip); clicking a beat as `drdemo` opens the relabel dialog
- [ ] **Audit log** (left rail, as `admin` or `drdemo`) shows everything you just did
- [ ] `docker compose restart` and sign in again: the data is still there
- [ ] Optional, on the server if it has Node.js 22 and internet once (`cd frontend && npm ci && npx playwright install --with-deps chromium`): `sh deploy/container_test.sh` runs the full automated acceptance test (**it uses its own port, volume and data and does not touch your installation**). It must end with `all container checks passed`.

## 9. The demo itself (suggested 20 minutes)

| Min | Show | Say |
|---|---|---|
| 0–2 | Sign-in page, site name | "Runs on our own server; no patient data leaves the building." |
| 2–5 | Technician: drop 2 files into the cart folder (or Upload); they appear analysed; the **critical banner** appears | "Machines send ECGs automatically (DICOM, GE, Philips, SCP, EDF, even PDFs and photos of paper ECGs). The AI sorts the worklist by urgency." |
| 5–11 | Cardiologist: worklist → open the critical ECG → 12-lead view, measurements, AI findings with confidence → accept/reject → **sign with password** | "The AI suggests; the cardiologist decides. Nothing leaves before a signature." |
| 11–13 | **View report** (PDF), the HL7/FHIR delivery queue | "The signed report goes to the hospital system automatically." |
| 13–16 | Holter: AF episode, relabel a beat, Holter report | "24-hour recordings analysed in minutes." |
| 16–18 | Audit log, users and roles, security settings | "Every action is recorded and tamper-evident; roles, two-factor, hospital sign-in." |
| 18–20 | Questions | |

**Do not say:** "clinically validated", "FDA/CDSCO approved", "AI diagnosis", "replaces the cardiologist", or any accuracy figure as if it were
measured at a hospital. **Do say:** "research use only; validation with a partner hospital is the next step." Atrial flutter, long QT,
anterior infarction and high-grade AV block are weak in the current models; do not promise them. If the client brings their own ECG files,
try them **before** the meeting, never live for the first time.

## 10. If something goes wrong

| Symptom | Likely cause | Fix |
|---|---|---|
| Sign-in "works" but returns to the sign-in page (laptop) | Opened over `http://` or an IP without HTTPS | Use `https://cardiotic.local` |
| Browser certificate warning | Self-signed certificate not installed on that laptop | Install `cardiotic.crt` as trusted (step 4) |
| "502 Bad Gateway" | The app is not running | `docker compose ps`, `docker compose logs --tail 50 cardiotic`, `docker compose up -d` |
| Exits with "MODEL INTEGRITY CHECK FAILED" (code 3) | A model file changed | Rebuild or reload the original image; do not edit files in the image |
| "account is locked" | Five wrong passwords | Wait 5 minutes, or admin: Settings → Users → reset the password |
| Files in the cart folder are not imported | Folder not owned by user 10001, or the folder feed path is wrong | `sudo chown -R 10001 /srv/ecg-inbox`; path must be `/inbox/...` |
| A file is refused on upload | Format not readable (the message says why), or the same ECG already uploaded | Check the message; duplicates are refused on purpose |
| Disk full | Docker images and build cache | `docker system df`; `docker builder prune` |

**Rollback / start again:** `docker compose down` stops it with the data kept. `docker compose down -v` **deletes all data** (patients,
ECGs, reports, audit log, the audit key) — use it only to reset a demo server, after a backup.

## 11. After the demo

- Collect the client's questions and the ECG machine makes they use; ask for a few real exported files (to test before any pilot).
- Moving from a demo to a hospital pilot is a different step: regulatory work, a partner hospital and its validation study, a penetration
  test, the data-licence check, and the hospital's own certificate, network and HIS link. The ordered list is `docs/05_OWNER_TODO.md`;
  the full install guide for a hospital is `deploy/INSTALL.md`; day-to-day running is `docs/OPERATIONS_RUNBOOK.md`.
