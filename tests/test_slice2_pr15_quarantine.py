"""切片 2 PR15：隔离状态机器可读字段 + 默认消费路径 + 缓存内容指纹（P1-2）。"""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
N1 = Path.home() / "data/BodyDonor/downloads/n1"
V2 = N1 / "chaos_nii_v2/v2_mr_geometry"
LEGACY = N1 / "chaos_nii"
SLICE2 = N1 / "slice2_eval"
QUARANTINE = REPO / "eval/oblique_series_quarantine.json"
MASKS = SLICE2 / "ts_out/new"


def _load_script(name: str):
    path = REPO / "scripts" / name
    spec = importlib.util.spec_from_file_location(f"pr15_{path.stem}", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _oblique_ids() -> list[str]:
    doc = json.loads(QUARANTINE.read_text(encoding="utf-8"))
    return [s["case_id"] for s in doc["series"]]


class TestQuarantineMachineReadable:
    def test_per_series_machine_fields(self) -> None:
        doc = json.loads(QUARANTINE.read_text(encoding="utf-8"))
        assert len(doc["series"]) == 12
        for s in doc["series"]:
            assert s["legacy_geometry_status"] == "quarantined", s["case_id"]
            assert s["current_geometry_status"] == "repaired", s["case_id"]
            assert s["conversion_version"] == "v2_mr_geometry", s["case_id"]
            assert s["geometry_passed"] is True, s["case_id"]
            assert s["inference_eligible"] is True, s["case_id"]
            eligible = s["n_slices"] >= 30
            assert s["score_eligible"] is eligible, s["case_id"]
            if eligible:
                assert s["score_exclusion_reason"] is None, s["case_id"]
            else:
                assert s["score_exclusion_reason"] == "insufficient_slices", s["case_id"]
            # 历史字段与历史数值原样保留
            assert s["max_residual_mm"] >= 2.2
            assert s["geometry_status_after_rebuild"] == "passed"
            assert len(s["rebuilt_input_sha256"]) == 64

    def test_legacy_archive_fingerprints_recorded(self) -> None:
        doc = json.loads(QUARANTINE.read_text(encoding="utf-8"))
        la = doc["legacy_archive"]
        assert la["status"] == "readonly_legacy"
        assert "只读" in la["purpose"] and "v2_mr_geometry" in la["purpose"]
        assert la["input_content_comparison"]["n_compared"] == 40
        assert la["input_content_comparison"]["n_image_sha256_different"] == 40
        assert la["input_content_comparison"]["n_label_sha256_different"] == 40
        assert len(la["legacy_convert_report_sha256"]) == 64
        assert len(la["current_version_json_sha256"]) == 64

    @pytest.mark.local_artifacts
    def test_legacy_fingerprints_and_readmes_on_disk(self) -> None:
        import hashlib

        doc = json.loads(QUARANTINE.read_text(encoding="utf-8"))
        la = doc["legacy_archive"]
        if not LEGACY.exists() or not V2.exists():
            pytest.skip("legacy / v2 目录不在本机")

        def sha(p: Path) -> str:
            return hashlib.sha256(p.read_bytes()).hexdigest()

        assert sha(LEGACY / "convert_report.json") == la["legacy_convert_report_sha256"]
        assert sha(V2 / "version.json") == la["current_version_json_sha256"]
        assert sha(V2 / "convert_report.json") == la["current_convert_report_sha256"]
        # 历史 summary 指纹按记录核对（只读归档，不改文件内容）
        hist = N1 / "mri_gate"
        if (hist / "chaos_summary.json").exists():
            assert sha(hist / "chaos_summary.json") == la["historical_chaos_summary_sha256"]
        # legacy 数据目录 README 标注（只读、历史复现、新研究默认 v2）
        for readme in (LEGACY / "LEGACY_README.md", hist / "LEGACY_README.md"):
            assert readme.exists(), readme
            text = readme.read_text(encoding="utf-8")
            assert "只读" in text and "历史复现" in text and "v2_mr_geometry" in text


class TestDefaultConsumptionPath:
    def test_default_dir_and_legacy_rejected(self, tmp_path: Path) -> None:
        from bodydonor.chaos_mr_geometry import (
            ChaosSourceError,
            default_chaos_nifti_dir,
            resolve_chaos_nifti_dir,
        )

        default = default_chaos_nifti_dir()
        assert default.parts[-2:] == ("chaos_nii_v2", "v2_mr_geometry")
        # 无 version.json 的目录（legacy chaos_nii 形态）拒绝放行
        raw = tmp_path / "chaos_nii"
        raw.mkdir()
        with pytest.raises(ChaosSourceError):
            resolve_chaos_nifti_dir(raw)
        # conversion_version 不符同样拒绝
        bad = tmp_path / "other_version"
        bad.mkdir()
        (bad / "version.json").write_text(
            json.dumps({"conversion_version": "v1"}), encoding="utf-8"
        )
        with pytest.raises(ChaosSourceError):
            resolve_chaos_nifti_dir(bad)
        # 版本目录放行
        good = tmp_path / "v2_mr_geometry"
        good.mkdir()
        (good / "version.json").write_text(
            json.dumps({"conversion_version": "v2_mr_geometry"}), encoding="utf-8"
        )
        assert resolve_chaos_nifti_dir(good) == good
        if LEGACY.exists():
            with pytest.raises(ChaosSourceError):
                resolve_chaos_nifti_dir(LEGACY)

    @pytest.mark.local_artifacts
    def test_chaos_new_ids_include_all_oblique_and_use_v2(self) -> None:
        mod = _load_script("run_slice2_mr_calib.py")
        if not V2.exists():
            pytest.skip("v2_mr_geometry 不在本机")
        ids = mod._chaos_new_ids()
        assert len(ids) == 40
        # 12 个历史隔离 series 不再被跳过（几何已修复）
        assert set(_oblique_ids()) <= set(ids)
        assert mod.CHAOS_NEW.parts[-2:] == ("chaos_nii_v2", "v2_mr_geometry")

    @pytest.mark.local_artifacts
    def test_old_new_content_fingerprints_differ_40_of_40(self) -> None:
        """新旧转换输入内容 sha256 不同：缓存身份按内容指纹，不复用旧预测。"""
        import hashlib

        if not LEGACY.exists() or not V2.exists():
            pytest.skip("legacy / v2 目录不在本机")
        diff_img = diff_lab = n = 0
        for old in sorted(LEGACY.glob("chaos_*_image.nii.gz")):
            name = old.name
            new = V2 / name
            assert new.exists(), name
            n += 1
            if (
                hashlib.sha256(old.read_bytes()).hexdigest()
                != hashlib.sha256(new.read_bytes()).hexdigest()
            ):
                diff_img += 1
            old_l = LEGACY / name.replace("_image.nii.gz", "_label.nii.gz")
            new_l = V2 / name.replace("_image.nii.gz", "_label.nii.gz")
            if (
                hashlib.sha256(old_l.read_bytes()).hexdigest()
                != hashlib.sha256(new_l.read_bytes()).hexdigest()
            ):
                diff_lab += 1
        assert n == 40
        assert diff_img == 40
        assert diff_lab == 40
        # 隔离记录的 rebuilt_input_sha256 与磁盘 v2 image 一致
        doc = json.loads(QUARANTINE.read_text(encoding="utf-8"))
        for s in doc["series"]:
            p = V2 / f"{s['case_id']}_image.nii.gz"
            assert hashlib.sha256(p.read_bytes()).hexdigest() == s["rebuilt_input_sha256"]
