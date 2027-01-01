"""PR15 Codex 评审：run_slice2_mr_calib 缓存复用须校验 image/GT 内容指纹。"""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
CID = "chaos_1_T1DUAL"


def _load():
    spec = importlib.util.spec_from_file_location(
        "run_slice2_mr_calib", REPO / "scripts/run_slice2_mr_calib.py"
    )
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _write(data_dir: Path, *, img_val: float, gt_shift: int) -> None:
    import nibabel as nib
    import numpy as np

    img = np.full((8, 8, 4), img_val, np.float32)
    gt = np.zeros((8, 8, 4), np.uint8)
    gt[gt_shift : gt_shift + 4, 2:6, :] = 63  # liver
    nib.save(nib.Nifti1Image(img, np.eye(4)), str(data_dir / f"{CID}_image.nii.gz"))
    nib.save(nib.Nifti1Image(gt, np.eye(4)), str(data_dir / f"{CID}_label.nii.gz"))


def _write_all_classes(out_dir: Path, *, skip: tuple[str, ...] = ()) -> None:
    """total_mr 50 类全部落文件（liver 有体素，其余空），skip 模拟缺文件。"""
    import nibabel as nib
    import numpy as np

    from bodydonor.ontology import load_total_mr_classes

    for c in load_total_mr_classes():
        name = c["totalseg_class"]
        if name in skip:
            continue
        m = np.zeros((8, 8, 4), np.uint8)
        if name == "liver":
            m[2:6, 2:6, :] = 1
        nib.save(nib.Nifti1Image(m, np.eye(4)), str(out_dir / f"{name}.nii.gz"))


@pytest.fixture
def env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):

    mod = _load()
    data = tmp_path / "chaos_nii"
    data.mkdir()
    monkeypatch.setattr(mod, "CHAOS_OLD", data)
    monkeypatch.setattr(mod, "_calib_ids", lambda: [(CID, "chaos_mri")])
    calls: list[str] = []

    def fake_infer(image_path: Path, out_dir: Path, job_id: str) -> dict:
        calls.append(job_id)
        _write_all_classes(out_dir)
        return {"wall_seconds": 0.0}

    monkeypatch.setattr(mod, "_infer", fake_infer)
    return mod, data, tmp_path / "out", calls


def _result(out: Path) -> dict:
    doc = json.loads((out / "chaos_old_results.json").read_text(encoding="utf-8"))
    return doc["results"][CID]


def test_unchanged_inputs_reuse_cache(env) -> None:
    mod, data, out, calls = env
    _write(data, img_val=1.0, gt_shift=2)
    assert mod._run_group("chaos_old", out, 0) == 0
    assert mod._run_group("chaos_old", out, 0) == 0
    assert len(calls) == 1
    assert _result(out)["mean"] == pytest.approx(1.0)


def test_gt_change_forces_rescore(env) -> None:
    mod, data, out, calls = env
    _write(data, img_val=1.0, gt_shift=2)
    mod._run_group("chaos_old", out, 0)
    _write(data, img_val=1.0, gt_shift=4)  # GT 内容变、image 不变
    mod._run_group("chaos_old", out, 0)
    assert len(calls) == 1  # 预测仍由同一 image 产出，不必重推
    assert _result(out)["mean"] == pytest.approx(0.5)  # 但分数须按新 GT 重算


def test_image_change_forces_reinference(env) -> None:
    mod, data, out, calls = env
    _write(data, img_val=1.0, gt_shift=2)
    mod._run_group("chaos_old", out, 0)
    _write(data, img_val=2.0, gt_shift=2)  # image 内容变
    mod._run_group("chaos_old", out, 0)
    assert len(calls) == 2
    fp = json.loads((out / "ts_out/old" / CID / "input_fingerprint.json").read_text())
    assert fp["image_sha256"] == _result(out)["input_sha256"]


def test_fingerprintless_pred_dir_not_trusted(env) -> None:
    """预测目录无指纹文件、也无上次记录 → 不能证明同输入，重推。"""
    mod, data, out, calls = env
    _write(data, img_val=1.0, gt_shift=2)
    stale = out / "ts_out/old" / CID
    stale.mkdir(parents=True)
    (stale / "liver.nii.gz").write_bytes(b"stale")
    mod._run_group("chaos_old", out, 0)
    assert len(calls) == 1


# ---------------------------------------------------------------------------
# PR15 Copilot 批次 4/5（C7/C10/C19/C21/C22）
# ---------------------------------------------------------------------------


def _jsonl(out: Path) -> list[dict]:
    p = out / "chaos_old_cases.jsonl"
    return [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines()]


def test_chaos_missing_class_file_errors_not_empty(env) -> None:
    """C7：推理后 spleen 文件缺失 ≠ 空预测 → 该例 error，不写 mean。"""
    mod, data, out, calls = env

    def partial_infer(image_path, out_dir, job_id):
        calls.append(job_id)
        _write_all_classes(out_dir, skip=("spleen",))
        return {}

    mod._infer = partial_infer
    _write(data, img_val=1.0, gt_shift=2)
    assert mod._run_group("chaos_old", out, 0) == 1
    rec = _result(out)
    assert "error" in rec and "mean" not in rec
    assert "spleen" in rec["error"]


def test_score_teacher_dir_missing_class_raises(tmp_path: Path) -> None:
    """C7：AMOS 分支 _score_teacher_dir 计分前断言 50 类齐全。"""
    import nibabel as nib
    import numpy as np

    mod = _load()
    _write_all_classes(tmp_path, skip=("pancreas",))
    img = nib.Nifti1Image(np.zeros((8, 8, 4), np.uint8), np.eye(4))
    with pytest.raises(FileNotFoundError, match="pancreas"):
        mod._score_teacher_dir(tmp_path, np.zeros((8, 8, 4)), img, {"pancreas": 10}, img)


def test_failed_record_does_not_vouch_partial_masks(env) -> None:
    """C19：失败记录（无 mean）不背书；部分 mask 不写指纹、下次重推而不是计分复用。"""
    mod, data, out, calls = env

    def partial_infer(image_path, out_dir, job_id):
        calls.append(job_id)
        _write_all_classes(out_dir, skip=("spleen",))
        return {}

    mod._infer = partial_infer
    _write(data, img_val=1.0, gt_shift=2)
    mod._run_group("chaos_old", out, 0)
    ts = out / "ts_out/old" / CID
    assert not (ts / "input_fingerprint.json").exists()
    assert "error" in _jsonl(out)[-1]
    # 失败记录带 input_sha256，但不得让 _pred_matches 回退信任
    assert not mod._pred_matches(ts, _jsonl(out)[-1]["input_sha256"], _jsonl(out)[-1], ts)
    mod._infer = lambda i, o, j: (calls.append(j), _write_all_classes(o), {})[-1]
    assert mod._run_group("chaos_old", out, 0) == 0
    assert len(calls) == 2  # 重推，而非复用部分 mask
    assert _result(out)["mean"] == pytest.approx(1.0)


def test_local_record_does_not_vouch_other_dir(tmp_path: Path) -> None:
    """C21：本地 jsonl 记录不为另一目录（如 mri_gate 历史目录）背书；指纹文件可以。"""
    mod = _load()
    local, other = tmp_path / "local", tmp_path / "mri_gate_ts"
    for d in (local, other):
        d.mkdir()
        (d / "liver.nii.gz").write_bytes(b"x")
    prev = {"input_sha256": "a" * 64, "mean": 0.9, "ts_dir": str(local)}
    assert mod._pred_matches(local, "a" * 64, prev, local)
    assert not mod._pred_matches(other, "a" * 64, prev, local)
    assert not mod._pred_matches(other, "a" * 64, {**prev, "ts_dir": str(other)}, local)
    (other / "input_fingerprint.json").write_text(json.dumps({"image_sha256": "a" * 64}))
    assert mod._pred_matches(other, "a" * 64, None, local)
    # 记录指向别的目录 → 不为本地目录背书
    assert not mod._pred_matches(local, "a" * 64, {**prev, "ts_dir": str(other)}, local)


def test_amos_reuse_dir_without_fingerprint_reinfers_locally(env, tmp_path, monkeypatch) -> None:
    """C21：mri_gate 复用目录无指纹 → 不复用、回本地目录重推（即使本地记录 input 一致）。"""
    mod, data, out, calls = env
    hist = tmp_path / "mri_gate_ts" / CID
    hist.mkdir(parents=True)
    _write_all_classes(hist)
    monkeypatch.setattr(
        mod, "_existing_worked", lambda: {CID: {"ts_dir": str(hist), "origin": "mri_gate"}}
    )
    prev = {"case_id": CID, "input_sha256": "x", "mean": 1.0, "ts_dir": str(hist)}
    assert not mod._pred_matches(hist, "x", prev, out / "ts_out" / CID)


def test_reinference_clears_stale_fingerprint(env) -> None:
    """C22：清旧 mask 时同步删旧指纹；推理失败后目录里不残留旧指纹背书新 mask。"""
    mod, data, out, calls = env
    _write(data, img_val=1.0, gt_shift=2)
    mod._run_group("chaos_old", out, 0)
    ts = out / "ts_out/old" / CID
    assert (ts / "input_fingerprint.json").exists()

    def boom(image_path, out_dir, job_id):
        calls.append(job_id)
        (out_dir / "liver.nii.gz").write_bytes(b"partial")
        raise RuntimeError("gpu died")

    mod._infer = boom
    _write(data, img_val=2.0, gt_shift=2)  # image 变 → 清旧 mask 重推，推理失败
    assert mod._run_group("chaos_old", out, 0) == 1
    assert not (ts / "input_fingerprint.json").exists()


def test_source_json_per_case_with_real_task(env, monkeypatch, tmp_path) -> None:
    """C8：amos_calib 路径 source.json 逐例写，task=total_mr、created_by=本脚本，互不覆盖。"""
    import nibabel as nib
    import numpy as np

    mod, data, out, calls = env
    ids = ["amos_0001", "amos_0002"]
    amos = tmp_path / "amos"
    for sub in ("imagesTr", "labelsTr"):
        (amos / sub).mkdir(parents=True)
    for i, cid in enumerate(ids):
        nib.save(
            nib.Nifti1Image(np.full((8, 8, 4), float(i), np.float32), np.eye(4)),
            str(amos / "imagesTr" / f"{cid}.nii.gz"),
        )
        nib.save(
            nib.Nifti1Image(np.zeros((8, 8, 4), np.uint8), np.eye(4)),
            str(amos / "labelsTr" / f"{cid}.nii.gz"),
        )
    monkeypatch.setattr(mod, "AMOS", amos)
    monkeypatch.setattr(mod, "_calib_ids", lambda: [(c, "amos_mri") for c in ids])
    monkeypatch.setattr(mod, "_existing_worked", lambda: {})
    assert mod._run_group("amos_calib", out, 0) == 0
    assert not (out / "ts_out/source.json").exists()
    for cid in ids:
        doc = json.loads((out / "ts_out" / cid / "source.json").read_text(encoding="utf-8"))
        assert doc["case_id"] == cid
        assert doc["task"] == "total_mr"
        assert doc["created_by"] == "scripts/run_slice2_mr_calib.py"
