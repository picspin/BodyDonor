"""e1c 前置任务 3：label-15 独立语义证据制品的内部一致性（不读原始影像；
凭原始数据重算用 scripts/build_label15_evidence.py --verify）。"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

DOC = json.loads((ROOT / "eval/label15_semantics_evidence.json").read_text(encoding="utf-8"))
UTERUS = ["amos_0076", "amos_0083", "amos_0086", "amos_0094", "amos_0097", "amos_0109"]


def test_covers_calib_25_and_groups() -> None:
    split = json.loads((ROOT / "eval/e1a_calib_split.json").read_text(encoding="utf-8"))
    assert sorted(c["case_id"] for c in DOC["cases"]) == sorted(split["case_ids"])
    assert DOC["groups"]["prostate"]["n"] == 18
    assert DOC["groups"]["uterus"]["case_ids"] == UTERUS
    assert DOC["groups"]["none"]["case_ids"] == ["amos_0104"]


def test_judgment_follows_metadata_sex_and_image_agrees() -> None:
    for c in DOC["cases"]:
        if not c["label15_present"]:
            assert c["judgment"] == "none"
            continue
        assert c["judgment"] == {"M": "prostate", "F": "uterus"}[c["sex_meta"]]
        assert (c["si_delta_mm"] < 0) == (c["judgment"] == "prostate")
        assert c["image_si_agrees"] is True
    assert DOC["image_si_disagreements"] == []


def test_prostate_reliability_derivable_and_matches_manifest_v2() -> None:
    from bodydonor.label15_semantics import REAL_V2_PROSTATE

    r = DOC["prostate_reliability"]
    dices = [c["teacher_prostate_dice"] for c in DOC["cases"] if c["judgment"] == "prostate"]
    assert len(dices) == r["n"] == REAL_V2_PROSTATE["n"]
    assert sum(dices) / len(dices) == pytest.approx(r["mean"], abs=1e-6)
    assert r["mean"] == pytest.approx(REAL_V2_PROSTATE["reliability_score"], abs=1e-6)
    v2 = json.loads((ROOT / "eval/e1b_weight_manifest_v2.json").read_text(encoding="utf-8"))
    v2_pros = v2["reliability_score"]["prostate"]["reliability_score"]
    assert v2_pros == pytest.approx(r["mean"], abs=1e-6)


def test_second_measure_separates_groups() -> None:
    g = DOC["group_ranges"]
    # 第二量度：label-15 体积——prostate 组上界 < uterus 组下界（不重叠）
    assert g["prostate"]["volume_ml"][1] < g["uterus"]["volume_ml"][0]
    assert all(c["teacher_prostate_dice"] == 0.0 for c in DOC["cases"] if c["judgment"] == "uterus")
