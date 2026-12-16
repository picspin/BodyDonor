#!/usr/bin/env python3
"""M7-e1c 扩评估集数据源只读盘点（不下载、不推理、不写库）。

    ~/work/BodyDonor/.venv/bin/python eval/e1c_expand_inventory.py

读：eval/holdout.txt（gate）、eval/e1a_calib_split.json（calib）、Dataset501 labelsTr（train）、
    AMOS22 zip central directory 清单（n1/amos22_mri/_zip_inventory.json，即 Zenodo 7262581
    amos22.zip 的成员表，不含像素）、AMOS 元数据 CSV、本地已有 AMOS / CT-Lite 标签（抽值集合）。
写：eval/e1c_expand_inventory.json。
排重（患者级）：case_id 不相交 + 元数据 (Birth Date, Sex) 相同视为疑似同患者。
"""

from __future__ import annotations

import collections
import csv
import json
import re
from pathlib import Path

import nibabel as nib
import numpy as np
from scipy import stats as st

ROOT = Path(__file__).resolve().parents[1]
D = Path.home() / "data/BodyDonor"
ZIP_INV = D / "downloads/n1/amos22_mri/_zip_inventory.json"
META = D / "amos22_meta/labeled_data_meta_0000_0599.csv"
OUT = ROOT / "eval/e1c_expand_inventory.json"
SD_PAIRED = 0.0093500  # 门禁逐例配对差 SD（ddof=1，e1c_stats_recheck.json）
N_GRID = [30, 50, 75, 100, 150, 200]


def sets() -> dict[str, set[str]]:
    gate = {ln.split("\t")[0] for ln in (ROOT / "eval/holdout.txt").read_text().splitlines() if ln}
    calib = set(json.loads((ROOT / "eval/e1a_calib_split.json").read_text())["case_ids"])
    train = {
        p.name[:-7]
        for p in (D / "nnUNet_raw/Dataset501_BodyDonorDistill/labelsTr").glob("*.nii.gz")
    }
    assert (len(gate), len(calib), len(train)) == (30, 25, 35)
    assert not (gate & calib or gate & train or calib & train)
    return {"gate": gate, "calib": calib, "train": train}


def amos_members() -> dict[str, dict[str, int]]:
    mem: dict[str, dict[str, int]] = {}
    for name, _usize, csize, _x in json.loads(ZIP_INV.read_text()):
        m = re.match(r"amos22/(\w+)/(amos_(\d+))\.nii\.gz$", name)
        if m and int(m[3]) < 500:  # readme：id<500 为 CT
            mem.setdefault(m[2], {})[m[1]] = csize
    return mem


def label_values(paths: list[Path]) -> dict:
    cnt: collections.Counter = collections.Counter()
    for p in paths:
        cnt.update(int(v) for v in np.unique(np.asarray(nib.load(str(p)).dataobj)) if v != 0)
    return {"n_files": len(paths), "cases_with_value": dict(sorted(cnt.items()))}


def main() -> int:
    sets_ = sets()
    used = set().union(*sets_.values())
    role = {c: r for r, cs in sets_.items() for c in cs}
    mem = amos_members()
    labeled = sorted(
        c
        for c, v in mem.items()
        if {"labelsTr", "labelsVa"} & v.keys() and {"imagesTr", "imagesVa"} & v.keys()
    )
    split = {c: "Tr" if "labelsTr" in mem[c] else "Va" for c in labeled}
    assert all(split[c] == "Tr" for c in used if c.startswith("amos_"))
    base = [c for c in labeled if c not in used]

    rows = list(csv.DictReader(META.open(encoding="utf-8")))
    meta = {f"amos_{int(r['amos_id']):04d}": r for r in rows if int(r["amos_id"]) < 500}
    assert all(c in meta for c in labeled)
    by_key = collections.defaultdict(list)
    for c, r in meta.items():
        by_key[(r["Patient's Birth Date"], r["Patient's Sex"])].append(c)
    groups = {k: sorted(v) for k, v in by_key.items() if len(v) > 1}

    linked_used, within = {}, []
    for k, cs in groups.items():
        u = [c for c in cs if c in used]
        cands = [c for c in cs if c in base]
        for c in cands:
            if u:
                linked_used[c] = {"partners": [(x, role[x]) for x in u], "key": list(k)}
        if not u and len(cands) > 1:
            within.append({"key": list(k), "cases": cands, "keep": cands[0], "drop": cands[1:]})
    drop_within = {c for g in within for c in g["drop"]}
    clean = [c for c in base if c not in linked_used and c not in drop_within]
    assert not set(clean) & sets_["calib"]

    def summ(cs):
        return {
            "n": len(cs),
            "by_split": dict(collections.Counter(split[c] for c in cs)),
            "by_sex": dict(collections.Counter(meta[c]["Patient's Sex"] for c in cs)),
            "by_site": dict(collections.Counter(meta[c]["Site"] for c in cs)),
            "by_manufacturer": dict(collections.Counter(meta[c]["Manufacturer"] for c in cs)),
            "zip_compressed_GB": sum(sum(mem[c].values()) for c in cs) / 1e9,
        }

    hw = {n: float(st.t.ppf(0.975, n - 1) * SD_PAIRED / np.sqrt(n)) for n in N_GRID + [len(clean)]}
    local_amos = sorted((D / "downloads/amos22_subset/train/labelsTr").glob("*.nii.gz")) + sorted(
        (D / "calib/amos22_ct").glob("*/labelsTr.nii.gz")
    )
    out = {
        "sets": {k: sorted(v) for k, v in sets_.items()},
        "amos_ct_in_zip": {
            "labeled_with_image": len(labeled),
            "by_split": dict(collections.Counter(split.values())),
            "imagesTs_ct_unlabeled": sum(1 for v in mem.values() if "imagesTs" in v),
            "used_amos": len([c for c in used if c.startswith("amos_")]),
        },
        "after_id_dedup": summ(base),
        "excluded_linked_to_used": linked_used,
        "within_candidate_same_patient_groups": within,
        "clean": summ(clean),
        "clean_case_ids": clean,
        "same_key_groups_all_ct": {f"{k[0]}|{k[1]}": v for k, v in groups.items()},
        "local_amos_ct_label_values": label_values(local_amos),
        "ci_half_width_t95_by_n": {"sd_paired": SD_PAIRED, "half_width": hw},
    }
    OUT.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps({k: out[k] for k in ("amos_ct_in_zip", "after_id_dedup", "clean")}, indent=1))
    print("linked_to_used", {c: v["partners"] for c, v in linked_used.items()})
    print("within", [(g["cases"], g["drop"]) for g in within])
    print("label values", out["local_amos_ct_label_values"])
    print("half-width", {k: round(v, 6) for k, v in hw.items()})
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
