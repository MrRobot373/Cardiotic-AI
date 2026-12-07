# Demo ECG files

35 files that behave like files from an ECG cart, for demonstrations: **32 resting 12-lead ECGs (DICOM)** and **3 Holter recordings of
30 minutes (EDF)**. Regenerate with `python3 deploy/demo/make_demo_files.py` (needs numpy and pydicom).

- **Real ECGs from public research databases**: PTB-XL 1.0.3 (CC BY 4.0, Wagner et al., PhysioNet), Chapman–Shaoxing (CC0) and MIT-BIH
  Arrhythmia (ODC-By 1.0). `ecgs/index.csv` names each file's source record and the database cardiologists' labels.
- **Patient names and MRNs are fictional.** The file name starts with the MRN, so uploads register 18 demo patients
  (e.g. `UH-20400_Ramesh-Kulkarni_E0002.dcm`).
- The 12-lead files are the sample set's stored copies (10 s at 250 Hz, already filtered). Uploaded, they give the same findings as the
  web app's sample data (checked on all 32: median overlap 100%).
- They contain no recording time, so the server shows them as recorded when they arrive.
- Not patient data. Do not present them as a hospital's own patients.

## What the set shows

Triage the AI gave each file when uploaded (checked; the reason is shown in the app):

| Triage | Files (by sample number) |
|---|---|
| Critical | E0002, E0008, E0009, E0010, E0011, E0012, E0029 |
| Urgent | E0001, E0004, E0006, E0014, E0017, E0018, E0025, E0026, E0027, E0028, E0030 |
| Routine | E0003, E0005, E0007, E0013, E0020, E0031, E0032 |
| Normal | E0015, E0016, E0019, E0021–E0024 |
| Holter, 30 min | H001 (atrial fibrillation), H002, H003 |

Two ways to show them: drag a few onto the **Upload** page, or drop them into a watched folder (Settings → Integrations → ECG machines) and
they appear on the worklist on their own, as from a cart. Uploading a critical one raises the red banner for cardiologists and technicians.
