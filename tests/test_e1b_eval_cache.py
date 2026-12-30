"""e1b W/U 两臂评估缓存隔离单测（M7-NEXT-PLAN §1.4 第 5 项，e1b 验收 4，红先于绿）。

- 两臂输出目录、预测缓存、结果文件分离；
- 换 checkpoint / 输入 / 预处理后缓存失效重算，不返旧预测；
- 复现用户探针：换 checkpoint 后不得返回旧预测、推理调用须 > 0。
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

SRC = Path(__file__).resolve().parents[1] / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, SRC)

cache = pytest.importorskip("bodydonor.e1b_eval_cache")


class TestArmIsolation:
    """W/U 两臂输出目录、预测缓存、结果文件分离（e1b 验收 4）。"""

    def test_arm_dirs_differ(self, tmp_path: Path) -> None:
        w = cache.arm_dir(tmp_path, "w")
        u = cache.arm_dir(tmp_path, "u")
        assert w != u
        assert w.name.endswith("_w") and u.name.endswith("_u")

    def test_arm_summary_files_differ(self, tmp_path: Path) -> None:
        pw = cache.write_arm_summary(tmp_path / "r.json", "w", {"n": 1})
        pu = cache.write_arm_summary(tmp_path / "r.json", "u", {"n": 2})
        assert pw.name == pu.name  # 同名文件 per-arm 内容标 arm_id


class TestCacheKey:
    """缓存键含 checkpoint / 输入 / 预处理哈希 + arm_id；任一变化键变。"""

    def test_key_changes_with_checkpoint(self) -> None:
        k1 = cache.cache_key("a" * 64, "b" * 64, "c" * 64, "u")
        k2 = cache.cache_key("d" * 64, "b" * 64, "c" * 64, "u")
        assert k1 != k2

    def test_key_changes_with_input(self) -> None:
        k1 = cache.cache_key("a" * 64, "b" * 64, "c" * 64, "u")
        k2 = cache.cache_key("a" * 64, "e" * 64, "c" * 64, "u")
        assert k1 != k2

    def test_key_changes_with_arm(self) -> None:
        k1 = cache.cache_key("a" * 64, "b" * 64, "c" * 64, "u")
        k2 = cache.cache_key("a" * 64, "b" * 64, "c" * 64, "w")
        assert k1 != k2


class TestCacheInvalidation:
    """换 checkpoint / 输入 / 预处理后缓存失效重算，不返旧预测（验收探针）。"""

    def _seed(self, tmp_path: Path, key: str) -> Path:
        pred_dir = tmp_path / "pred"
        pred_dir.mkdir(parents=True, exist_ok=True)
        (pred_dir / "amos_0001.nii.gz").write_bytes(b"old-pred")
        cache.write_cached_pred(pred_dir, "amos_0001", key)
        return pred_dir

    def test_hit_returns_cached(self, tmp_path: Path) -> None:
        pred_dir = self._seed(tmp_path, "k1")
        p = cache.read_cached_pred(pred_dir, "amos_0001", "k1")
        assert p is not None and p.name == "amos_0001.nii.gz"

    def test_checkpoint_change_invalidates(self, tmp_path: Path) -> None:
        """用户探针：换 checkpoint（键变）后不得返回旧预测。"""
        pred_dir = self._seed(tmp_path, "k1")
        p = cache.read_cached_pred(pred_dir, "amos_0001", "k2")
        assert p is None  # 重算（推理调用 > 0）

    def test_missing_sidecar_invalidates(self, tmp_path: Path) -> None:
        pred_dir = tmp_path / "pred"
        pred_dir.mkdir(parents=True)
        (pred_dir / "amos_0001.nii.gz").write_bytes(b"pred")
        # 无键 sidecar（旧格式缓存）→ 失效重算，不返旧预测
        assert cache.read_cached_pred(pred_dir, "amos_0001", "k1") is None


# ---------------------------------------------------------------------------
# 评估脚本接线（evaluate_student_holdout.student_predict 按臂隔离）
# ---------------------------------------------------------------------------


@pytest.fixture(scope="module")
def esh():
    import importlib.util

    script = Path(__file__).resolve().parents[1] / "eval" / "evaluate_student_holdout.py"
    spec = importlib.util.spec_from_file_location("esh_isolated", script)
    mod = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(mod)
    return mod


class TestEvaluateScriptWiring:
    """evaluate_student_holdout 的缓存逻辑按臂隔离（训练入口/评估入口一起改）。"""

    def test_student_predict_uses_arm_cache(self, esh, monkeypatch, tmp_path: Path) -> None:
        """student_predict 命中键符缓存不推理；换 checkpoint（键变）重算。"""
        calls = {"n": 0}
        pred_dir = tmp_path / "pred"

        def fake_infer(image_path, case_id, out_dir, env, cmd_extra):
            calls["n"] += 1
            out_dir.mkdir(parents=True, exist_ok=True)
            out = out_dir / f"{case_id}.nii.gz"
            out.write_bytes(b"fresh-pred")
            return out

        # 模块级常量绑定 per-arm 目录
        monkeypatch.setattr(esh, "PRED_DIR", pred_dir)
        monkeypatch.setattr(esh, "_ARM_ID", "u", raising=False)
        monkeypatch.setattr(
            esh,
            "_CACHE_SEED",
            {"checkpoint_sha256": "a" * 64, "preprocess_sha256": "c" * 64},
            raising=False,
        )

        img = tmp_path / "img.nii.gz"
        img.write_bytes(b"x")
        # 第一次调用：无缓存 → 推理
        p1 = esh.student_predict_isolated(img, "amos_0001", infer=fake_infer)
        assert calls["n"] == 1
        # 第二次：键符 → 命中，不推理
        p2 = esh.student_predict_isolated(img, "amos_0001", infer=fake_infer)
        assert calls["n"] == 1 and p1 == p2
        # 换 checkpoint：键变 → 失效重算，不返旧预测
        monkeypatch.setattr(
            esh,
            "_CACHE_SEED",
            {"checkpoint_sha256": "d" * 64, "preprocess_sha256": "c" * 64},
            raising=False,
        )
        p3 = esh.student_predict_isolated(img, "amos_0001", infer=fake_infer)
        assert calls["n"] == 2, "换 checkpoint 后必须重算（探针：推理调用 > 0）"
        assert p3.read_bytes() == b"fresh-pred"

    def test_real_student_predict_does_not_skip_existing_pred(
        self, esh, monkeypatch, tmp_path: Path, capsys
    ) -> None:
        """真实 student_predict 不再按输出文件存在跳过（P1 复现：旧预测拿新缓存键）。

        复现：旧预测已在 pred/<case>.nii.gz，请求新 checkpoint（缓存键变）→
        旧代码 student_predict 见文件即返回，推理 0 次且写新缓存键。
        """
        pred_dir = tmp_path / "pred"
        pred_dir.mkdir()
        old = pred_dir / "amos_0001.nii.gz"
        old.write_bytes(b"old-pred")
        img = tmp_path / "img.nii.gz"
        img.write_bytes(b"x")
        calls = {"n": 0}

        def fake_run(cmd, env, capture_output, text):  # noqa: ARG001
            calls["n"] += 1
            old.write_bytes(b"new-pred")

            class P:
                returncode = 0
                stderr = ""

            return P()

        monkeypatch.setattr(esh, "PRED_DIR", pred_dir)
        monkeypatch.setattr(esh, "INPUT_DIR", tmp_path / "input")
        monkeypatch.setattr(esh, "STUDENT_DIR", tmp_path / "student")
        monkeypatch.setattr(esh, "_itk_readable", lambda p: True)
        monkeypatch.setattr(esh.subprocess, "run", fake_run)
        monkeypatch.setattr(esh, "load_settings", lambda: _FakeSettings(tmp_path))
        out = esh.student_predict(img, "amos_0001")
        assert calls["n"] == 1, "已有旧预测文件也必须真推理（不得跳过）"
        assert out.read_bytes() == b"new-pred"

    def test_entry_forces_reinference_and_invalidates_split(
        self, esh, monkeypatch, tmp_path: Path
    ) -> None:
        """实际入口 main()：换 checkpoint 必须真推理（计数 > 0）且旧拆分 mask 失效。

        复现用户探针（evaluate_student_holdout.py:461 附近）：旧预测 + 旧键
        sidecar 在场时换 checkpoint，旧代码 main() 里 student_predict 见输出文件
        即返回 → 推理 0 次、旧预测却写上新缓存键、旧拆分 mask 继续复用。
        """
        import nibabel as nib
        import numpy as np

        pred_dir = tmp_path / "pred"
        split_root = tmp_path / "student_holdout"
        case_id = "amos_0001"
        pred_dir.mkdir(parents=True)
        (pred_dir / f"{case_id}.nii.gz").write_bytes(b"old-pred")
        esh.write_cached_pred(pred_dir, case_id, "oldkey")
        old_split = split_root / case_id
        old_split.mkdir(parents=True)
        (old_split / "liver.nii.gz").write_bytes(b"old-split-mask")

        img = tmp_path / "images" / f"{case_id}.nii.gz"
        img.parent.mkdir(parents=True)
        arr = np.zeros((4, 4, 4), dtype=np.int16)
        arr[1:3, 1:3, 1:3] = 6  # liver（AMOS 值 6）
        nib.save(nib.Nifti1Image(arr, np.eye(4)), str(img))
        gt = tmp_path / "labels" / f"{case_id}.nii.gz"
        gt.parent.mkdir(parents=True)
        nib.save(nib.Nifti1Image(arr, np.eye(4)), str(gt))

        infer_calls = {"n": 0}

        def fake_predict(image_path, case_id_):
            infer_calls["n"] += 1
            pred_dir.mkdir(parents=True, exist_ok=True)
            p = pred_dir / f"{case_id_}.nii.gz"
            one = np.zeros((4, 4, 4), dtype=np.int16)
            one[1:3, 1:3, 1:3] = 6
            nib.save(nib.Nifti1Image(one, np.eye(4)), str(p))
            return p

        monkeypatch.setattr(esh, "PRED_DIR", pred_dir)
        monkeypatch.setattr(esh, "STUDENT_DIR", split_root)
        monkeypatch.setattr(esh, "INPUT_DIR", tmp_path / "input")
        monkeypatch.setattr(
            esh,
            "_paths_for",
            lambda cid: {
                "image": img,
                "gt": gt,
                "teacher_dir": tmp_path / "ts_out",
            },
        )
        monkeypatch.setattr(esh, "student_predict", fake_predict)
        monkeypatch.setattr(
            esh,
            "load_holdout",
            lambda *a, **k: [type("E", (), {"case_id": case_id, "source": "amos"})()],
        )
        monkeypatch.setattr(esh, "CHECKPOINT", _real_checkpoint(tmp_path))
        monkeypatch.setattr(esh, "_standard_values", lambda: {"liver": 6})
        monkeypatch.setattr(esh, "_preprocess_fingerprint", lambda: "p" * 16)
        monkeypatch.setattr(
            esh,
            "teacher_student_consistency",
            lambda *a, **k: {
                "overall": {"n_pairs": 0},
                "per_class": {},
                "below_080_classes": [],
            },
        )
        monkeypatch.setattr(esh, "SmiPoller", _NullPoller)
        _patch_dataset_files(esh, monkeypatch, tmp_path)
        monkeypatch.setattr(esh, "PROJECT_ROOT", tmp_path)
        monkeypatch.setattr(sys, "argv", ["x"])
        monkeypatch.setattr(
            esh,
            "_CACHE_SEED",
            {
                "checkpoint_sha256": "newcheckpoint",
                "preprocess_sha256": "",
            },
        )

        esh.main()
        assert infer_calls["n"] > 0, "换 checkpoint 后必须真推理（推理调用计数 > 0）"
        # 旧拆分 mask 失效：liver mask 为本次预测内容（全 1 区），不是旧字节
        new_mask = nib.load(str(split_root / case_id / "liver.nii.gz"))
        assert np.asarray(new_mask.dataobj).sum() == 8
        # 新缓存身份已写（键含新 checkpoint 与真实输入内容哈希）
        key = (pred_dir / f"{case_id}.cachekey").read_text(encoding="utf-8")
        assert key != "oldkey"
        input_sha = esh.case_input_sha256(img, case_id)
        assert key == esh._cache_key_now(input_sha)

    def test_cache_hit_avoids_reinference(self, esh, monkeypatch, tmp_path: Path) -> None:
        """同 checkpoint + 同输入内容：入口命中缓存不推理（键符才复用）。"""
        import nibabel as nib
        import numpy as np

        pred_dir = tmp_path / "pred"
        split_root = tmp_path / "student_holdout"
        case_id = "amos_0001"
        img = tmp_path / "images" / f"{case_id}.nii.gz"
        img.parent.mkdir(parents=True)
        arr = np.zeros((4, 4, 4), dtype=np.int16)
        nib.save(nib.Nifti1Image(arr, np.eye(4)), str(img))
        gt = tmp_path / "labels" / f"{case_id}.nii.gz"
        gt.parent.mkdir(parents=True)
        nib.save(nib.Nifti1Image(arr, np.eye(4)), str(gt))
        pred_dir.mkdir(parents=True)
        nib.save(nib.Nifti1Image(arr, np.eye(4)), str(pred_dir / f"{case_id}.nii.gz"))

        infer_calls = {"n": 0}

        def fake_predict(image_path, case_id_):
            infer_calls["n"] += 1
            return pred_dir / f"{case_id_}.nii.gz"

        monkeypatch.setattr(esh, "PRED_DIR", pred_dir)
        monkeypatch.setattr(esh, "STUDENT_DIR", split_root)
        monkeypatch.setattr(
            esh,
            "_paths_for",
            lambda cid: {
                "image": img,
                "gt": gt,
                "teacher_dir": tmp_path / "ts_out",
            },
        )
        monkeypatch.setattr(esh, "student_predict_isolated", fake_predict)
        monkeypatch.setattr(
            esh,
            "load_holdout",
            lambda *a, **k: [type("E", (), {"case_id": case_id, "source": "amos"})()],
        )
        monkeypatch.setattr(esh, "CHECKPOINT", _real_checkpoint(tmp_path))
        monkeypatch.setattr(esh, "_standard_values", lambda: {})
        monkeypatch.setattr(esh, "_preprocess_fingerprint", lambda: "p" * 16)
        monkeypatch.setattr(
            esh,
            "teacher_student_consistency",
            lambda *a, **k: {
                "overall": {"n_pairs": 0},
                "per_class": {},
                "below_080_classes": [],
            },
        )
        monkeypatch.setattr(esh, "SmiPoller", _NullPoller)
        _patch_dataset_files(esh, monkeypatch, tmp_path)
        monkeypatch.setattr(esh, "PROJECT_ROOT", tmp_path)
        monkeypatch.setattr(sys, "argv", ["x"])
        monkeypatch.setattr(
            esh,
            "_CACHE_SEED",
            {
                "checkpoint_sha256": "ck",
                "preprocess_sha256": "",
            },
        )
        # 预写键符 sidecar（键用真实输入内容指纹）
        esh.write_cached_pred(
            pred_dir, case_id, esh._cache_key_now(esh.case_input_sha256(img, case_id))
        )
        esh.main()
        assert infer_calls["n"] == 0, "键符缓存命中不得重算"

    def test_failed_inference_does_not_write_cache_identity(
        self, esh, monkeypatch, tmp_path: Path
    ) -> None:
        """验收失败（推理抛错）不得写新缓存身份，旧预测也不得被标成新键。"""
        pred_dir = tmp_path / "pred"
        split_root = tmp_path / "student_holdout"
        case_id = "amos_0001"
        import nibabel as nib
        import numpy as np

        img = tmp_path / "images" / f"{case_id}.nii.gz"
        img.parent.mkdir(parents=True)
        nib.save(nib.Nifti1Image(np.zeros((4, 4, 4), np.int16), np.eye(4)), str(img))
        gt = tmp_path / "labels" / f"{case_id}.nii.gz"
        gt.parent.mkdir(parents=True)
        nib.save(nib.Nifti1Image(np.zeros((4, 4, 4), np.int16), np.eye(4)), str(gt))
        pred_dir.mkdir(parents=True)
        (pred_dir / f"{case_id}.nii.gz").write_bytes(b"old-pred")
        esh.write_cached_pred(pred_dir, case_id, "oldkey")

        def boom(image_path, case_id_, **kw):
            raise RuntimeError("simulated inference failure")

        monkeypatch.setattr(esh, "PRED_DIR", pred_dir)
        monkeypatch.setattr(esh, "STUDENT_DIR", split_root)
        monkeypatch.setattr(
            esh,
            "_paths_for",
            lambda cid: {
                "image": img,
                "gt": gt,
                "teacher_dir": tmp_path / "ts_out",
            },
        )
        monkeypatch.setattr(esh, "student_predict_isolated", boom)
        monkeypatch.setattr(
            esh,
            "load_holdout",
            lambda *a, **k: [type("E", (), {"case_id": case_id, "source": "amos"})()],
        )
        monkeypatch.setattr(esh, "CHECKPOINT", _real_checkpoint(tmp_path))
        monkeypatch.setattr(esh, "_standard_values", lambda: {})
        monkeypatch.setattr(esh, "_preprocess_fingerprint", lambda: "p" * 16)
        monkeypatch.setattr(
            esh,
            "teacher_student_consistency",
            lambda *a, **k: {
                "overall": {"n_pairs": 0},
                "per_class": {},
                "below_080_classes": [],
            },
        )
        monkeypatch.setattr(esh, "SmiPoller", _NullPoller)
        _patch_dataset_files(esh, monkeypatch, tmp_path)
        monkeypatch.setattr(esh, "PROJECT_ROOT", tmp_path)
        monkeypatch.setattr(sys, "argv", ["x"])
        monkeypatch.setattr(
            esh,
            "_CACHE_SEED",
            {
                "checkpoint_sha256": "ck",
                "preprocess_sha256": "",
            },
        )
        assert esh.main() == 1
        # 旧缓存身份保持原样（失败不写新键）
        assert (pred_dir / f"{case_id}.cachekey").read_text(encoding="utf-8") == "oldkey"


class _FakeSettings:
    def __init__(self, root: Path) -> None:
        self.resolved_data_dir = root


def _real_checkpoint(tmp_path: Path) -> Path:
    p = tmp_path / "checkpoint_final.pth"
    p.write_bytes(b"ckpt")
    return p


def _patch_dataset_files(esh, monkeypatch, tmp_path: Path) -> None:
    """main() 读的 dataset.json 走 tmp（不改工作树真实文件）。"""
    raw = tmp_path / "nnUNet_raw/Dataset501_BodyDonorDistill"
    raw.mkdir(parents=True, exist_ok=True)
    (raw / "dataset.json").write_text(
        json.dumps({"labels": {"background": 0, "liver": 6}}), encoding="utf-8"
    )
    monkeypatch.setattr(esh, "DATA_ROOT", tmp_path, raising=False)


class _NullPoller:
    def start(self) -> None:
        pass

    def stop(self):
        return None

    def peak_delta_mb(self):
        return None


# ---------------------------------------------------------------------------
# 输入指纹按内容算（P2）：同路径换内容指纹必变、逐病例互不串扰、orthofix 纳入
# ---------------------------------------------------------------------------


def _nifti(path: Path, value: int = 0) -> Path:
    import nibabel as nib
    import numpy as np

    path.parent.mkdir(parents=True, exist_ok=True)
    arr = np.zeros((4, 4, 4), dtype=np.int16)
    arr[1:3, 1:3, 1:3] = value
    nib.save(nib.Nifti1Image(arr, np.eye(4)), str(path))
    return path


class TestInputContentFingerprint:
    """同路径替换文件内容指纹必变；逐病例指纹互不串扰；orthofix 副本纳入。"""

    def test_same_path_new_content_changes_fingerprint(self, esh, tmp_path: Path) -> None:
        img = _nifti(tmp_path / "images" / "amos_0001.nii.gz", value=6)
        before = esh.case_input_sha256(img, "amos_0001")
        _nifti(img, value=7)  # 同路径替换内容
        assert esh.case_input_sha256(img, "amos_0001") != before

    def test_fingerprint_is_per_case(self, esh, tmp_path: Path) -> None:
        a = _nifti(tmp_path / "a.nii.gz", value=6)
        b = _nifti(tmp_path / "b.nii.gz", value=6)
        c = _nifti(tmp_path / "c.nii.gz", value=6)
        # 内容相同的两个病例指纹相同（同内容），第三例改内容后自身变、其余不变
        assert esh.case_input_sha256(a, "case_a") == esh.case_input_sha256(b, "case_b")
        fa = esh.case_input_sha256(a, "case_a")
        fb = esh.case_input_sha256(b, "case_b")
        _nifti(c, value=7)
        assert esh.case_input_sha256(c, "case_c") != fa
        assert esh.case_input_sha256(a, "case_a") == fa
        assert esh.case_input_sha256(b, "case_b") == fb

    def test_orthofix_copy_content_in_fingerprint(self, esh, tmp_path: Path) -> None:
        """ITK 不可读 → 模型读 orthofix 副本；副本内容变化必须改变指纹。"""
        student = tmp_path / "student_holdout"
        esh_student = esh.STUDENT_DIR
        img = _nifti(tmp_path / "images" / "s0209.nii.gz", value=6)
        import nibabel as nib
        import numpy as np

        fixed = student / "_orthofix" / "s0209.nii.gz"
        fixed.parent.mkdir(parents=True)
        arr = np.asarray(nib.load(str(img)).dataobj)
        nib.save(nib.Nifti1Image(arr, np.eye(4)), str(fixed))
        fixed.with_suffix(".srchash").write_text(esh.file_sha256(img), encoding="utf-8")
        try:
            esh.STUDENT_DIR = student
            esh_itk = esh._itk_readable
            esh._itk_readable = lambda p: False  # 模拟 ITK 不可读，走副本
            f1 = esh.case_input_sha256(img, "s0209")
            # 源图不变、副本内容变（转换版本变化）→ 指纹必须变
            arr2 = arr.copy()
            arr2[0, 0, 0] = 1
            nib.save(nib.Nifti1Image(arr2, np.eye(4)), str(fixed))
            fixed.with_suffix(".srchash").write_text(esh.file_sha256(img), encoding="utf-8")
            f2 = esh.case_input_sha256(img, "s0209")
            assert f2 != f1, "orthofix 副本内容必须进指纹"
        finally:
            esh.STUDENT_DIR = esh_student
            esh._itk_readable = esh_itk

    def test_orthofix_rebuilt_when_source_content_changes(self, esh, tmp_path: Path) -> None:
        """源图同路径换内容 → 旧 orthofix 副本作废重建（不拿旧副本喂模型）。"""
        import numpy as np

        student = tmp_path / "student_holdout"
        img = _nifti(tmp_path / "images" / "s0209.nii.gz", value=6)
        # 非严格正交方向矩阵（模拟 s0209）
        import nibabel as nib

        src = nib.load(str(img))
        aff = np.eye(4)
        aff[:3, :3] = np.array(
            [
                [1.0, 0.0, 0.0],
                [0.00012, 1.0, 0.0],
                [0.0, 0.0, 1.0],
            ]
        )
        nib.save(nib.Nifti1Image(np.asarray(src.dataobj), aff, src.header), str(img))
        old_student = esh.STUDENT_DIR
        try:
            esh.STUDENT_DIR = student
            first = esh._ensure_orthofix(img, "s0209")
            assert np.asarray(nib.load(str(first)).dataobj).sum() == 8 * 6
            _nifti(img, value=7)  # 源图内容变
            second = esh._ensure_orthofix(img, "s0209")
            assert np.asarray(nib.load(str(second)).dataobj).sum() == 8 * 7, (
                "源变后副本必须重建（不能拿旧副本喂模型）"
            )
            assert second.with_suffix(".srchash").read_text(encoding="utf-8") == (
                esh.file_sha256(img)
            )
        finally:
            esh.STUDENT_DIR = old_student
