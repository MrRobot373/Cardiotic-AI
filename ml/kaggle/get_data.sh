#!/bin/sh
# Download the public training data into the layout the research code expects (data/raw/<dataset>/).
# Run from the repository root, on Kaggle (Internet: On) or any Linux machine:
#   sh ml/kaggle/get_data.sh core        PTB-XL + Ningbo + MIT-BIH + NSTDB + AFDB + CinC 2017  (about 10 GB, 30-60 min)
#   sh ml/kaggle/get_data.sh ptbxl       one dataset only (ptbxl | ningbo | mitdb | afdb | cinc2017 | incartdb | ltafdb)
# Every dataset is public on PhysioNet; licences: PTB-XL and Ningbo CC BY 4.0, MIT-BIH/NSTDB/AFDB/CinC 2017/INCART/LTAFDB ODC-By 1.0
# (attribution required; recorded in docs/regulatory/MODEL_CARDS.md). Chapman-Shaoxing (external test only) comes from figshare: see the guide.
# Never put hospital or patient data on Kaggle.
set -eu
DATA=${CARDIOTIC_DATA:-data/raw}
get() {  # get <physionet project/version> <folder>
  echo "== $2 (physionet.org/files/$1)"
  mkdir -p "$DATA/$2"
  wget -q --show-progress -r -N -c -np -nH --cut-dirs=3 -R "index.html*" -e robots=off -P "$DATA/$2" "https://physionet.org/files/$1/"
}
one() {
  case "$1" in
    ptbxl)    get ptb-xl/1.0.3 ptbxl ;;
    ningbo)   get ecg-arrhythmia/1.0.0 ningbo ;;
    afdb)     get afdb/1.0.0 afdb ;;
    incartdb) get incartdb/1.0.0 incartdb ;;   # for future work: more supraventricular beats (not used by the current code)
    ltafdb)   get ltafdb/1.0.0 ltafdb ;;       # for future work: 84 long AF recordings (not used by the current code)
    cinc2017)
      echo "== cinc2017"; mkdir -p "$DATA/cinc2017"
      for f in REFERENCE-v3.csv training2017.zip; do wget -q --show-progress -N -c -P "$DATA/cinc2017" "https://physionet.org/files/challenge-2017/1.0.0/$f"; done ;;
    mitdb)    CARDIOTIC_DATA="$DATA" python -m cardiotic_ml.cli download ;;   # MIT-BIH Arrhythmia + Noise Stress Test
    *) echo "unknown dataset: $1"; exit 2 ;;
  esac
}
if [ "${1:-core}" = core ]; then
  for d in ptbxl ningbo mitdb afdb cinc2017; do one "$d"; done
else
  for d in "$@"; do one "$d"; done
fi
du -sh "$DATA"/* 2>/dev/null
echo "done: $DATA"
