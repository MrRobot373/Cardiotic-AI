# AI models: honest scores, and how to improve them by training on Kaggle

Part A lists every algorithm and model with its measured score. Part B is the step-by-step Kaggle training procedure.
Part C gives the improvement recipe for each model, and Part D how a better model gets into the product.

All scores are measured on **public research datasets, on patients the model never saw**, and come from `ml/reports/RESULTS.md`
and the JSON files beside it. None is from an Indian or US hospital.

---

## Part A — every algorithm and model, with its score

**How to read the scores.** "Sensitivity" means how many of the real cases it finds. "PPV" means how many of its "yes" answers are right.
**AUC** ranks how well it separates yes from no: 1.0 is perfect, 0.5 is guessing. A single "accuracy %" can mislead on rare
conditions; for example, a model that always says "no AF" is 95% "accurate" if 5% of ECGs have AF. That is why several numbers are given.

### Algorithms (no training; fixed rules or signal processing)

| # | Algorithm | What it does | Measured score | Improve by training? |
|---|---|---|---|---|
| 1 | **Heartbeat detection** (Pan-Tompkins, 1985) | finds every QRS (heartbeat) | **99.5% of beats found, 99.3% of detections right** (all 48 MIT-BIH records, 91,285 beats scored) | No; already at the level of published detectors |
| 2 | **Measurements** (rules on a median beat) | heart rate, PR, QRS, QT, QTc, axis | vs the manufacturer's algorithm, 2,198 ECGs: rate **97.4%** within 5 bpm · QRS **85.7%** within 10 ms · QT **90.0%** within 20 ms · QTc **85.0%** within 20 ms · **PR 59.4%** within 10 ms | Tuning, not training (C-7); needs the licensed CSE reference set |
| 3 | **Triage** (fixed medical rules) | critical / urgent / routine / normal | no score of its own: as good as the findings it uses (weak for heart block and long QT) | No; improves when model 4 improves |
| 4 | **Paper digitiser** (grid and trace finding) | turns a scanned or PDF ECG back into signal | match with the original: PDF **1.000** · scan **0.948** · simulated photo **0.943** (correlation, 40 ECGs) | No; needs real phone photos to test |

### AI models (trained neural networks)

| # | Model | What it does | Size | Measured score |
|---|---|---|---|---|
| 5 | **Signal quality** `quality_net` v0.3 | good / noisy / unusable, per 2.5 s of a lead | 0.3 MB, small CNN | unusable caught **98.7%** · accuracy **86.5%** · **weak:** calls 19% of clean 12-lead leads "noisy" |
| 6 | **Beat classifier** `beat_net` v0.1 | each Holter beat: normal / supraventricular (S) / ventricular (V) / fusion (F) | 0.6 MB, CNN + timing network | normal **95.6%** · ventricular **84.9%** (PPV 96.5%) · **supraventricular 32%** (PPV 26%) · **fusion ~0%** · overall accuracy 91.8% (49,685 beats) |
| 7 | **Rhythm** `rhythm_net` v0.1 | each 30 s: sinus / AF / other / too noisy | 4 MB, 1D-ResNet + irregularity network | AF found **97.4%**, AF calls right **92.8%** (AFDB + MIT-BIH test) · **weak:** only **60%** of AF calls right in recordings with many extra beats · accuracy **85.5%** on CinC 2017 |
| 8 | **12-lead diagnosis** `ecg12_net` v0.3 | 71 findings + 5 groups from a 10 s 12-lead ECG | 11.5 MB, 1D-ResNet | average AUC **0.921** (all 71) · rhythm findings 0.951 · diagnostic 0.935 · form 0.865 — see the next table |
| 9 | **Paper-ECG version** `ecg12_net_print` | the same 71 findings from a digitised paper ECG | 11.5 MB | AUC **0.920** original · **0.913** PDF · **0.908** scan (196 ECGs) |

**Model 8, finding by finding** (PTB-XL test, at the default threshold):

| Strong (claimable after site validation) | Moderate | Weak (do not claim) |
|---|---|---|
| AF: finds **86%** (PTB-XL), **97%** (Chapman, external) · Sinus tachycardia **94%** · Complete LBBB **93%** · Normal ECG **92%** · Pacing (PPV 91%) | Inferior MI **61%** · LVH **71%** · 1st-degree AV block **67%** | **Anterior MI 8.6%** · **Long QT 18%** · **Atrial flutter 43%** (9% external) · **Complete AV block** (2 test cases) · **2nd-degree AV block** (1 test case) |

**Fairness:** MI detection is weaker in women (AUC 0.917 vs men 0.939).

---

## Part B — training on Kaggle, step by step

### What Kaggle gives you, and the limits
- A free GPU notebook: **NVIDIA T4 ×2 or P100, 16 GB each**. There's a **weekly GPU quota (about 30 hours)** and each run is limited to **about 12 hours**.
  Check the current limits in the notebook's settings panel, because Kaggle changes them.
- **About 20 GB saved output** per notebook (`/kaggle/working`), plus extra temporary disk while a run is active.
- **Rule: only public datasets go on Kaggle.** Never upload hospital ECGs or any patient data: that breaks privacy law (DPDP Act) and your data agreements.
  Train on hospital data on your **own server** instead; it has an RTX 6000 Ada (48 GB), which is better than Kaggle's GPUs anyway.

### Step 1 — Account (once)
1. Create a Kaggle account and **verify your phone number**. Kaggle requires this for GPU and Internet in notebooks.
2. If the GitHub repository is **private**, create a read-only GitHub token (GitHub → Settings → Developer settings → Fine-grained tokens,
   repository `Cardiotic-AI`, permission *Contents: Read*). In Kaggle: notebook → *Add-ons → Secrets* → add `GITHUB_TOKEN`.
   (The repository is currently **public**, so this isn't needed. If you make it private, which is recommended, it is.)

### Step 2 — Create the notebook
Kaggle → *Create → New Notebook*. In the right-hand panel set **Accelerator: GPU T4 ×2** (or P100), **Internet: On**, and **Persistence: Files only**.

### Step 3 — Get the code (first cell)
```python
!git clone -b main https://github.com/MrRobot373/Cardiotic-AI.git /kaggle/working/cardiotic-ai
# private repository instead:
# from kaggle_secrets import UserSecretsClient; t = UserSecretsClient().get_secret("GITHUB_TOKEN")
# !git clone -b main https://x-access-token:{t}@github.com/MrRobot373/Cardiotic-AI.git /kaggle/working/cardiotic-ai
%cd /kaggle/working/cardiotic-ai
!pip install -q -e "./ml[research]"        # PyTorch is already installed on Kaggle with GPU support
```

### Step 4 — Check the GPU (2 minutes; do this before anything long)
```python
import torch; print(torch.cuda.is_available(), torch.cuda.get_device_name(0))
!cd ml && python -m pytest -q tests/test_device.py      # must say "2 passed"
```
The training code picks the GPU by itself (`cardiotic_ml/train_utils.py: device()`). If something looks wrong, setting `CARDIOTIC_DEVICE=cpu`
forces the CPU so you can compare. **GPU support was added in December 2026 and has only been tested on CPU so far;** this cell is its first real test.

### Step 5 — Download the data (once; then keep it as a Kaggle Dataset)
```python
%env CARDIOTIC_DATA=/kaggle/working/data/raw
!sh ml/kaggle/get_data.sh core            # PTB-XL, Ningbo, MIT-BIH, NSTDB, AFDB, CinC 2017: about 10 GB, 30-60 min
```
Then save the data so you never download it again: **Save Version → Save & Run All**. Afterwards, from the notebook's *Output* tab, choose
**New Dataset** and call it, for example, `cardiotic-raw-data` (Private). In later notebooks, *Add Input →* your dataset, and set
`%env CARDIOTIC_DATA=/kaggle/input/cardiotic-raw-data/data/raw`.
*(Chapman–Shaoxing, used only for the external test, comes from figshare — "A 12-lead electrocardiogram database for arrhythmia research covering
more than 10,000 patients": put `ECGData.zip` and `Diagnostics.xlsx` in `data/raw/chapman/`.)*

### Step 6 — Run a training (each model's command is in Part C)
- For anything longer than a few minutes, use **Save Version → Save & Run All (Commit)**. It runs in the background for up to about 12 hours, even with your browser closed.
- The 12-lead training **saves a checkpoint after every epoch** (`ml/cache/ecg12_net_<version>.resume.pt`). If a run is cut off, run the same
  command again and it continues from the last epoch.

### Step 7 — Apply the acceptance rule (on validation data only)
Every candidate is judged by a rule written **before** it was trained (Part C names each one). The command prints `chosen`.
If the rule says no, the new model is **not** used, however good its test score looks. This discipline is what lets you defend your results to
a regulator.

### Step 8 — Download the results
From the notebook's *Output* tab, download `ml/artifacts/<model>.pt`, `<model>.card.json` and `ml/reports/*.json` for the new version.
Bring them into the product as described in Part D.

---

## Part C — how to improve each model

Commands run in the notebook from the repository root, after `%cd ml` (or with `python -m cardiotic_ml.cli ...` from `ml/`).

### Model 8 — 12-lead diagnosis (highest value)

**C-8a. Bigger model on the GPU — ready now.**
```python
%cd /kaggle/working/cardiotic-ai/ml
!python -m cardiotic_ml.cli train-ecg12 --version v0.5            # width 128, 40 epochs: roughly 1-3 h on a T4
!python -m cardiotic_ml.cli select-ecg12 --candidate v0.5 --current v0.3
```
*Rule, fixed before training:* adopt v0.5 only if the PTB-XL validation AUC is **≥ 0.005 higher** than v0.3, and Ningbo validation is no more than 0.002 lower.
**Expected:** a small gain at most (about +0.005 to +0.02 AUC), because v0.3 is already close to published results on this benchmark. It's a cheap
experiment, but **it won't fix the weak findings**; only more data does that (C-8b).

**C-8b. More data — the real fix for anterior MI, long QT, flutter and AV block.** *Needs a data loader written first (ask Claude: about 1–2 days per dataset).*

| Dataset | Size | Licence | What it adds |
|---|---|---|---|
| CODE-15% (Brazil, Zenodo) | 345,000 ECGs | CC BY 4.0 | AF, LBBB, RBBB, 1st-degree AV block, sinus bradycardia/tachycardia at huge scale |
| PhysioNet Challenge 2021 sets (Georgia, CPSC 2018 + Extra, St Petersburg…) | about 88,000 ECGs | CC BY 4.0 (checked Dec 2026) | **Georgia (USA): 1,391 long QT, 186 flutter**; CPSC-Extra: 27 complete and 21 second-degree AV block (see Part E) |
| MIMIC-IV-ECG (USA) | about 800,000 ECGs | **access and commercial-use terms must be checked** on PhysioNet | US population (FDA will want US data) |
| **Your partner hospital** (Indian patients) | hundreds to thousands, labelled by 2 cardiologists | your data agreement | **the most valuable**: your population and devices. Train on **your own server**, never on Kaggle |

Steps once a loader exists:
1. Add the dataset to the training mix as a new version (for example v0.6), masking statements the dataset doesn't label, like Ningbo today.
2. Write its acceptance rule before training.
3. Train, select, and score the test set once.

For the rare findings, **enrich on purpose**: search the hospital archive for confirmed flutter, long QT, heart block and anterior MI cases, so that each has **at least 100–150 examples**.

**C-8c. Per-hospital thresholds — no training at all.** The installation tool (`cardiotic-engine site-config`) sets each finding's yes/no point on
the hospital's own labelled ECGs. On a simulated installation this raised flutter detection from 9% to about 67%, but only about 22% of those flutter calls were right.

**C-8d. Women's MI gap.** The weighting attempt (v0.4) failed its rule. The fix is more MI cases from women, then a check by sex on every new version (`ecg12-sex-gap`).

### Model 7 — Rhythm (AF)
- **Today, without training:** the "screening" AF mode is already shipped (Settings → Site).
- **Next (needs a small loader; data reachable now: `sh ml/kaggle/get_data.sh ltafdb`):** add the **Long-Term AF Database** (84 long AF recordings).
  Also add recordings with many extra beats but no AF (MIT-BIH and INCART), so the model learns that ectopic beats are not AF. Train a candidate
  `train-rhythm --version v0.6` (a recipe has to be added) and judge it with the existing rule (`select-rhythm`): AF sensitivity must not drop, and false AF must fall.
- Existing commands to reproduce today's models: `train-rhythm --version v0.4`, `eval-rhythm-afdb`, `eval-rhythm-mitdb`, `select-rhythm`.

### Model 6 — Beat classifier (S and F beats)
- **Cause:** only 647 S and 414 F beats in training.
- **Fix:** add **INCART** (75 half-hour 12-lead records, ODC-By; `sh ml/kaggle/get_data.sh incartdb`), which has many more S beats, and train a v0.3 with:
  1. class weights;
  2. per-patient RR features (each beat compared with *that* patient's normal rhythm);
  3. an inter-patient split, so no patient is in both training and test.

  *Needs:* an INCART loader and a v0.3 recipe (about 1 day of code).
- **Keep the rule:** judge on held-out patients; supraventricular sensitivity must rise without ventricular sensitivity falling.
- Reproduce today's model: `train-beats --version v0.2`, then `calibrate-beats`.

### Model 5 — Signal quality
- **Public option first:** PhysioNet Challenge 2011 (ODC-By 1.0) has 12-lead recordings labelled acceptable / unacceptable (per recording, not per lead). It can train or check a 12-lead quality gate; a loader is needed.
- **Training can't fix this fully without labels.** Three attempts (v0.4–v0.6) failed their rule, because the "noisy" labels came from simulated noise and
  technician notes. **Fix:** have technicians label about 2,000 real 12-lead leads as readable / noisy / unusable (a few hours of work with a simple
  labelling page; ask Claude to build one). Then retrain with `select-quality` and its existing rule.

### Model 9 — Paper-ECG version
- **Fix:** real printouts and phone photos from the hospital's ECG machines (with the original digital file for each). Then fine-tune a print-v0.2
  with photo-style distortions and judge it with `select-print`. Needs: the files.

### Algorithm 2 — Measurements (PR especially)
- Not a training problem. Get the **CSE reference database** (licensed; required by IEC 60601-2-25) and tune the onset/offset rules against it
  (`tune-ecg12-measure`, `eval-ecg12-measure`). PR is the weakest (59% within 10 ms).

### Priority order (most value per effort)
1. **Partner-hospital data, trained on your own GPU server** — the only route to claimable accuracy on your patients.
2. **CODE-15% loader + v0.6** on Kaggle — biggest public gain for the common findings.
3. **v0.5** on Kaggle — cheap, quick, small gain; do it first to learn the workflow.
4. **INCART + LTAFDB** — beats and AF false alarms.
5. Quality labels and real printouts — when the hospital is on board.

---

## Part D — bringing a better model into the product (on your computer or server, not Kaggle)

1. Put the downloaded `ml/artifacts/<model>.pt`, `<model>.card.json` and `ml/reports/*.json` into the repository on a new branch.
2. Point the product at the new version. For 12-lead: in `ml/cardiotic_ml/ecg12/analyze.py`, set `ECG12_MODEL = "ecg12_net_v0.5"`.
3. Export it to the engine; this checks the ONNX output against PyTorch:
   `cd ml && python -m cardiotic_ml.cli export-engine`
4. Run the checks: engine and server tests, `engine/validation/equivalence.py` (the engine must equal the research code on real data), and `python -m cardiotic_ml.cli report` (refreshes RESULTS.md).
5. **Site thresholds made for the old model stop working** (they're tied to the model version); the server switches them off and says so. Re-run the site calibration.
6. Rebuild the Docker image, run `deploy/container_test.sh`, open a pull request, and let CI pass.
7. Update `docs/regulatory/MODEL_CARDS.md` with the new numbers, including any that got worse. After regulatory clearance, a model change needs the change-control process agreed with the regulator.

---

## Part E — the weak findings: real data counts and a plan for each (checked 8 Dec 2026)

**Why they're weak:** too few examples. Counts across all 21,799 PTB-XL ECGs (what the model mainly learned from) and in the whole public
PhysioNet Challenge 2021 collection (about 88,000 ECGs, CC BY 4.0; counts from the organisers' `dx_mapping_*.csv`):

| Finding | Measured now | PTB-XL (all folds) | Already in training via Ningbo | **New** public cases available | Public data can fix it? |
|---|---|---:|---:|---|---|
| Long QT | 18% | 117 | 337 | **Georgia 1,391**, Chapman 57 (external test only) | **Yes, best chance.** Georgia is US data too |
| Atrial flutter | 43% (9% external) | 73 | Ningbo's 7,615 are **not trusted** (found to be mislabelled AF; RESULTS §8) | Georgia 186, CPSC-Extra 54 (about 240) | **Partly.** Hospital cases are still needed |
| Complete heart block (3AVB) | unknown (2 test cases) | 16 | 75 | CPSC-Extra 27, Georgia 8 (35) | **No:** about 126 in all public data. Needs hospital archive cases |
| 2nd-degree AV block | unknown (1 test case) | 14 | 58 | Georgia 23, CPSC-Extra 21 (44) | **No:** same as above |
| Anterior MI ("AMI" label) | 8.6% | 353 | 57 | CPSC-Extra 62 | **Mostly a label issue:** PTB-XL codes most anterior infarcts as *anteroseptal* (ASMI, 2,357 ECGs), which the model catches **78%** (AUC 0.969). Next step: score "any anterior MI" (AMI + ASMI + ALMI) together. Acute MI/STEMI is a different question (only 55 public cases): hospital data needed |
| Inferior MI | 61% | 2,676 | partly | few | Partly. More MI data (hospital) and a bigger model (v0.5) |
| MI in women | 0.917 vs 0.939 | women with MI 1,961 (19%) vs men 3,327 (29%) | | | Hospital data with enough women; check by sex on every version |
| Supraventricular beats (Holter) | 32% | — | — | **INCART 1,960** (training today: 647) | **Yes, likely a clear gain** (ODC-By 1.0) |
| Fusion beats (Holter) | ~0% | — | — | INCART 219 (today: 414) | **No.** Too rare everywhere; consider merging fusion into "ventricular" (clinically acceptable) rather than chasing it |
| AF over-call with many extra beats | 60% right | — | — | **Long-Term AF Database: 84 recordings of about 24 h** (ODC-By), INCART's 20,013 ventricular beats as AF-negative examples | **Yes, likely** |
| 12-lead signal quality | 19% false "noisy" | — | — | **Challenge 2011**: 12-lead, acceptable/unacceptable (ODC-By) | **Partly**; per-lead labels from technicians are still best |

**Correction to earlier advice:** using a QTc measurement rule instead of the AI for long QT was already tested (`ecg12_rules_v0.1.json`): the rule
scored worse (F1 0.06 vs the model's 0.29 on PTB-XL validation; 0.05 vs 0.02 on Chapman), partly because the datasets' long-QT labels are themselves
inconsistent. Georgia's 1,391 labelled cases are the better route.

### What has to be built before training (code; ask Claude)
| Loader | Unlocks | Effort |
|---|---|---|
| **Challenge 2021 loader** (Georgia + CPSC-Extra; WFDB files with SNOMED codes, like the existing Ningbo loader) | long QT, flutter, AV blocks, more MI | 1–2 days |
| **INCART loader** (12-lead Holter, beat annotations) | supraventricular beats, AF-negative ectopy | about 1 day |
| **Long-Term AF loader** | AF over-call | about 1 day |
| **Challenge 2011 loader** | 12-lead quality gate | about 1 day |

### Order on Kaggle (after the loaders exist)
1. `get_data.sh` with the new datasets → save as a Kaggle Dataset.
2. **12-lead v0.6** = v0.3's recipe + Georgia + CPSC-Extra (statements each set doesn't label are masked). Write its rule first: validation AUC
   not lower and long-QT / flutter validation sensitivity higher. Train on the GPU, select on validation, and score the test set and Chapman once.
3. **Beats v0.3** with INCART (inter-patient split) and **rhythm v0.6** with LTAFDB + INCART ectopy, each with its own rule.
4. Complete heart block, 2nd-degree block and acute MI: **only hospital data can settle them**. Collect at least 100–150 confirmed cases each from
   the partner hospital's archive and train on **your own server** (never Kaggle).
