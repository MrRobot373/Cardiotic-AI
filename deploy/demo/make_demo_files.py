"""Demo ECG files for a sales or management demonstration: real, public ECGs written as the files an ECG cart produces.

    python3 deploy/demo/make_demo_files.py            # writes deploy/demo/ecgs/ (needs numpy and pydicom)

Source: the web app's sample set (frontend/public/data): 28 PTB-XL ECGs (CC BY 4.0, Wagner et al., PhysioNet), 4 Chapman-Shaoxing ECGs
(CC0) and 3 MIT-BIH Arrhythmia Holter segments (ODC-By 1.0). The 12-lead ECGs are the stored display copies (10 s, 250 Hz, already
band-pass filtered), so the analysis of an uploaded file can differ slightly from the sample set's. Patient names and MRNs are FICTIONAL
(from the sample set); the dataset record numbers are in index.csv. Not patient data; for demonstrations only.
"""

from __future__ import annotations

import base64
import csv
import io
import json
import re
from datetime import date
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / "frontend" / "public" / "data"
OUT = Path(__file__).resolve().parent / "ecgs"
LEADS = ["I", "II", "III", "AVR", "AVL", "AVF", "V1", "V2", "V3", "V4", "V5", "V6"]
PRETTY = {"AVR": "aVR", "AVL": "aVL", "AVF": "aVF"}


def _leads(d: dict) -> np.ndarray:
    return np.stack([np.frombuffer(base64.b64decode(d["leads"][l]), dtype="<i2").astype(np.float64) / 1000 for l in LEADS])  # mV


def _birth(age) -> str:
    return f"{date.today().year - int(age)}0101" if age else ""


def dicom(x: np.ndarray, fs: float, patient: dict) -> bytes:
    import pydicom
    from pydicom.dataset import Dataset, FileMetaDataset
    from pydicom.sequence import Sequence
    from pydicom.uid import ExplicitVRLittleEndian, generate_uid

    def ds(**kw):
        d = Dataset()
        for k, v in kw.items():
            setattr(d, k, v)
        return d

    chans = [ds(ChannelSourceSequence=Sequence([ds(CodeValue="2:1", CodingSchemeDesignator="MDC", CodeMeaning=f"Lead {PRETTY.get(l, l)}")]),
                ChannelSensitivity="1", ChannelSensitivityCorrectionFactor="1", ChannelBaseline="0", ChannelSampleSkew="0", WaveformBitsStored=16,
                ChannelSensitivityUnitsSequence=Sequence([ds(CodeValue="uV", CodingSchemeDesignator="UCUM", CodeMeaning="microvolt")])) for l in LEADS]
    data = np.clip(np.round(x * 1000), -32767, 32767).astype("<i2").T.copy()
    grp = ds(WaveformOriginality="ORIGINAL", NumberOfWaveformChannels=12, NumberOfWaveformSamples=x.shape[1], SamplingFrequency=str(fs),
             ChannelDefinitionSequence=Sequence(chans), WaveformBitsAllocated=16, WaveformSampleInterpretation="SS", WaveformData=data.tobytes())
    meta = FileMetaDataset()
    meta.MediaStorageSOPClassUID = "1.2.840.10008.5.1.4.1.1.9.1.1"  # 12-lead ECG waveform storage
    meta.MediaStorageSOPInstanceUID = generate_uid()
    meta.TransferSyntaxUID = ExplicitVRLittleEndian
    d = Dataset()
    d.file_meta = meta
    d.SOPClassUID, d.SOPInstanceUID = meta.MediaStorageSOPClassUID, meta.MediaStorageSOPInstanceUID
    family, _, given = patient["name"].rpartition(" ")[2], "", patient["name"].rpartition(" ")[0]
    d.PatientID, d.PatientName, d.PatientSex = patient["mrn"], f"{family}^{given}", patient.get("sex") or ""
    d.PatientBirthDate = _birth(patient.get("age"))
    d.Manufacturer, d.ManufacturerModelName = "Demo set", "PTB-XL / Chapman"
    d.WaveformSequence = Sequence([grp])
    buf = io.BytesIO()
    pydicom.dcmwrite(buf, d, enforce_file_format=True)
    return buf.getvalue()


def edf(sig_mv: np.ndarray, fs: float, patient: dict) -> bytes:
    """Single-lead EDF (lead II / MLII), physical range ±10 mV, 1 s records."""
    n_rec = len(sig_mv) // int(fs)
    spr = int(fs)
    sig = sig_mv[: n_rec * spr]
    dig = np.clip(np.round(sig / 10 * 32767), -32768, 32767).astype("<i2")
    sex = patient.get("sex") or "X"
    pid = f"{patient['mrn']} {sex} 01-JAN-{_birth(patient.get('age'))[:4] or '1900'} {patient['name'].replace(' ', '_')}"
    head = (f"{'0':<8}{pid[:80]:<80}{'Startdate X X X X':<80}{'01.01.26':<8}{'00.00.00':<8}{512:<8}{'':<44}{n_rec:<8}{1:<8}{1:<4}").encode()
    sh = (f"{'II':<16}{'ECG':<80}{'mV':<8}{-10:<8}{10:<8}{-32768:<8}{32767:<8}{'':<80}{spr:<8}{'':<32}").encode()
    return head + sh + dig.tobytes()


def main() -> None:
    OUT.mkdir(exist_ok=True)
    cat = json.loads((SRC / "catalog.json").read_text())
    pats = {p["id"]: p for p in cat["patients"]}
    rows = []
    for e in cat["ecgs"]:
        d = json.loads((SRC / "ecg" / f"{e['id']}.json").read_text())
        p = pats[e["patient_id"]]
        name = f"{p['mrn']}_{re.sub(r'[^A-Za-z]+', '-', p['name']).strip('-')}_{e['id']}.dcm"
        (OUT / name).write_bytes(dicom(_leads(d), d["fs"], p))
        rows.append([name, "12-lead DICOM", p["mrn"], p["name"], e["source"]["dataset"], e["source"]["record"], e["source"]["licence"],
                     "; ".join(e.get("reference_statements", [])[:5])])
    for h in cat["holters"]:
        meta = json.loads((SRC / "holter" / f"{h['id']}.json").read_text())
        sig = np.fromfile(SRC / "holter" / f"{h['id']}.i16", dtype="<i2").astype(np.float64) / 1000
        p = pats[h["patient_id"]]
        name = f"{p['mrn']}_{re.sub(r'[^A-Za-z]+', '-', p['name']).strip('-')}_{h['id']}-holter.edf"
        (OUT / name).write_bytes(edf(sig, float(meta.get("fs", h["fs"])), p))
        rows.append([name, f"Holter EDF, {h['duration_s'] / 60:.0f} min", p["mrn"], p["name"], h["source"]["dataset"], h["source"]["record"], h["source"]["licence"], ""])
    with open(OUT / "index.csv", "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["file", "type", "mrn (fictional)", "name (fictional)", "dataset", "record", "licence", "dataset cardiologists' labels"])
        w.writerows(rows)
    print(f"{len(rows)} files in {OUT}")


if __name__ == "__main__":
    main()
