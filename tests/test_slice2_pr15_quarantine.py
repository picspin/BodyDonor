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


def _forge_v2(d: Path, *, n_series: int = 40) -> Path:
    import hashlib

    d.mkdir()
    rep: dict = {}
    for i in range(n_series):
        case, seq = str(i // 2 + 1), ("T1DUAL", "T2SPIR")[i % 2]
        e = {
            "n_slices": 30,
            "n_slices_with_gt": 30,
            "pixel_layer_check": True,
            "gt_layer_check": True,
            "gt_covers_all_layers": True,
            "residual_after_mm": 1e-4,
            "residual_reread_mm": 1e-4,
        }
        for kind in ("image", "label"):
            f = d / f"chaos_{case}_{seq}_{kind}.nii.gz"
            f.write_bytes(f"{case}{seq}{kind}".encode())
            e[f"{kind}_sha256"] = hashlib.sha256(f.read_bytes()).hexdigest()
        rep.setdefault(case, {})[seq] = e
    (d / "convert_report.json").write_text(json.dumps(rep), encoding="utf-8")
    (d / "version.json").write_text(
        json.dumps(
            {
                "conversion_version": "v2_mr_geometry",
                "n_series": n_series,
                "residual_threshold_mm": 1e-3,
            }
        ),
        encoding="utf-8",
    )
    return d


class TestResolveForgedDirs:
    """Minor4：手工伪造目录（仅 version.json / 缺文件 / 缺 report / 哈希不符）被拒。"""

    def _err(self):
        from bodydonor.chaos_mr_geometry import ChaosSourceError

        return ChaosSourceError

    def test_version_json_only_rejected(self, tmp_path: Path) -> None:
        from bodydonor.chaos_mr_geometry import resolve_chaos_nifti_dir

        d = tmp_path / "v2_mr_geometry"
        d.mkdir()
        (d / "version.json").write_text(
            json.dumps({"conversion_version": "v2_mr_geometry"}), encoding="utf-8"
        )
        with pytest.raises(self._err(), match="convert_report"):
            resolve_chaos_nifti_dir(d)

    def test_missing_file_rejected(self, tmp_path: Path) -> None:
        from bodydonor.chaos_mr_geometry import resolve_chaos_nifti_dir

        d = _forge_v2(tmp_path / "v2_mr_geometry")
        (d / "chaos_20_T2SPIR_label.nii.gz").unlink()
        with pytest.raises(self._err(), match="清单不全"):
            resolve_chaos_nifti_dir(d)

    def test_short_series_count_rejected(self, tmp_path: Path) -> None:
        from bodydonor.chaos_mr_geometry import resolve_chaos_nifti_dir

        with pytest.raises(self._err(), match="series 数"):
            resolve_chaos_nifti_dir(_forge_v2(tmp_path / "v2_mr_geometry", n_series=38))

    def test_tampered_content_rejected(self, tmp_path: Path) -> None:
        from bodydonor.chaos_mr_geometry import resolve_chaos_nifti_dir

        d = _forge_v2(tmp_path / "v2_mr_geometry")
        (d / "chaos_3_T1DUAL_image.nii.gz").write_bytes(b"tampered")
        with pytest.raises(self._err(), match="sha256"):
            resolve_chaos_nifti_dir(d)
        assert resolve_chaos_nifti_dir(d, verify_hashes=False) == d

    def test_tampered_threshold_rejected(self, tmp_path: Path) -> None:
        """C2：version.json 阈值与冻结常量不一致 → 拒绝（不信任可变产物值）。"""
        from bodydonor.chaos_mr_geometry import resolve_chaos_nifti_dir

        d = _forge_v2(tmp_path / "v2_mr_geometry")
        ver = json.loads((d / "version.json").read_text(encoding="utf-8"))
        ver["residual_threshold_mm"] = 1.0
        (d / "version.json").write_text(json.dumps(ver), encoding="utf-8")
        with pytest.raises(self._err(), match="冻结阈值"):
            resolve_chaos_nifti_dir(d)

    @pytest.mark.parametrize(
        "patch",
        [
            {"pixel_layer_check": False},
            {"gt_layer_check": False},
            {"gt_covers_all_layers": False},
            {"n_slices_with_gt": 29},
            {"residual_after_mm": 5e-3},
            {"residual_reread_mm": 5e-3},
        ],
    )
    def test_acceptance_failure_rejected(self, tmp_path: Path, patch: dict) -> None:
        """C24：pixel/GT 标志 False 或残差超冻结阈值 → resolve 拒绝（与 build 同判定）。"""
        from bodydonor.chaos_mr_geometry import resolve_chaos_nifti_dir

        d = _forge_v2(tmp_path / "v2_mr_geometry")
        rep = json.loads((d / "convert_report.json").read_text(encoding="utf-8"))
        rep["5"]["T1DUAL"].update(patch)
        (d / "convert_report.json").write_text(json.dumps(rep), encoding="utf-8")
        with pytest.raises(self._err(), match="验收未通过"):
            resolve_chaos_nifti_dir(d)

    def test_legacy_field_name_gt_coverage_by_counts(self, tmp_path: Path) -> None:
        """盘上旧报告只有 gt_names_subset_of_dcm（恒真）：覆盖按 n_slices_with_gt 判。"""
        from bodydonor.chaos_mr_geometry import resolve_chaos_nifti_dir

        d = _forge_v2(tmp_path / "v2_mr_geometry")
        rep = json.loads((d / "convert_report.json").read_text(encoding="utf-8"))
        for v in rep.values():
            for e in v.values():
                e["gt_names_subset_of_dcm"] = e.pop("gt_covers_all_layers")
        (d / "convert_report.json").write_text(json.dumps(rep), encoding="utf-8")
        assert resolve_chaos_nifti_dir(d) == d
        rep["3"]["T2SPIR"]["n_slices_with_gt"] = 10
        (d / "convert_report.json").write_text(json.dumps(rep), encoding="utf-8")
        with pytest.raises(self._err(), match="GT 未覆盖"):
            resolve_chaos_nifti_dir(d)

    @pytest.mark.local_artifacts
    def test_real_v2_passes_full_check(self) -> None:
        from bodydonor.chaos_mr_geometry import resolve_chaos_nifti_dir

        if not V2.exists():
            pytest.skip("v2_mr_geometry 不在本机")
        assert resolve_chaos_nifti_dir(V2) == V2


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
        # 完整版本目录放行（40 series 文件 + convert_report 哈希对得上）
        good = _forge_v2(tmp_path / "v2_mr_geometry")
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


class TestQuarantineUpdateFailClosed:
    """C17/C2/C24/[54]：入口 resolve_chaos_nifti_dir 整目录核验（版本+40 条+文件+哈希），
    任一不符报错退出、零写入（不产生 repaired/geometry_passed/inference_eligible=true）。"""

    def _setup(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
        mod = _load_script("update_slice2_quarantine_status.py")
        d = _forge_v2(tmp_path / "v2_mr_geometry")
        q = tmp_path / "quarantine.json"
        q.write_text(
            json.dumps({"series": [{"case_id": "chaos_1_T1DUAL", "n_slices": 30}]}),
            encoding="utf-8",
        )
        monkeypatch.setattr(mod, "QUARANTINE", q)
        monkeypatch.setattr(mod, "N1_DATA", tmp_path / "nodata")
        monkeypatch.setattr("sys.argv", ["x", "--v2-dir", str(d)])
        return mod, d, q

    def test_valid_dir_passes_and_writes(self, tmp_path: Path, monkeypatch) -> None:
        mod, d, q = self._setup(tmp_path, monkeypatch)
        assert mod.main() == 0
        s = json.loads(q.read_text(encoding="utf-8"))["series"][0]
        assert s["geometry_status_after_rebuild"] == "passed"
        assert s["geometry_passed"] is True
        assert s["inference_eligible"] is True

    def test_tampered_threshold_rejected(self, tmp_path: Path, monkeypatch) -> None:
        mod, d, q = self._setup(tmp_path, monkeypatch)
        before = q.read_text(encoding="utf-8")
        ver = json.loads((d / "version.json").read_text(encoding="utf-8"))
        ver["residual_threshold_mm"] = 1.0
        (d / "version.json").write_text(json.dumps(ver), encoding="utf-8")
        assert mod.main() == 1
        assert q.read_text(encoding="utf-8") == before

    @pytest.mark.parametrize("patch", [{"pixel_layer_check": False}, {"residual_reread_mm": 5e-3}])
    def test_acceptance_failure_rejected_no_write(self, tmp_path, monkeypatch, patch) -> None:
        """[54] 逐 series 验收失败 → 报错退出、零写入（不再写 failed 状态）。"""
        mod, d, q = self._setup(tmp_path, monkeypatch)
        before = q.read_text(encoding="utf-8")
        rep = json.loads((d / "convert_report.json").read_text(encoding="utf-8"))
        rep["1"]["T1DUAL"].update(patch)
        (d / "convert_report.json").write_text(json.dumps(rep), encoding="utf-8")
        assert mod.main() == 1
        assert q.read_text(encoding="utf-8") == before

    def test_missing_entry_rejected_no_write(self, tmp_path, monkeypatch) -> None:
        mod, d, q = self._setup(tmp_path, monkeypatch)
        before = q.read_text(encoding="utf-8")
        rep = json.loads((d / "convert_report.json").read_text(encoding="utf-8"))
        rep["1"].pop("T1DUAL")
        (d / "convert_report.json").write_text(json.dumps(rep), encoding="utf-8")
        assert mod.main() == 1
        assert q.read_text(encoding="utf-8") == before

    def test_wrong_conversion_version_rejected_no_write(self, tmp_path, monkeypatch) -> None:
        """[54] conversion_version 不是 v2_mr_geometry → 拒绝。"""
        mod, d, q = self._setup(tmp_path, monkeypatch)
        before = q.read_text(encoding="utf-8")
        ver = json.loads((d / "version.json").read_text(encoding="utf-8"))
        ver["conversion_version"] = "v3_future"
        (d / "version.json").write_text(json.dumps(ver), encoding="utf-8")
        assert mod.main() == 1
        assert q.read_text(encoding="utf-8") == before

    def test_missing_file_rejected_no_write(self, tmp_path, monkeypatch) -> None:
        mod, d, q = self._setup(tmp_path, monkeypatch)
        before = q.read_text(encoding="utf-8")
        (d / "chaos_1_T1DUAL_image.nii.gz").unlink()
        assert mod.main() == 1
        assert q.read_text(encoding="utf-8") == before

    def test_hash_mismatch_rejected_no_write(self, tmp_path, monkeypatch) -> None:
        mod, d, q = self._setup(tmp_path, monkeypatch)
        before = q.read_text(encoding="utf-8")
        (d / "chaos_1_T1DUAL_label.nii.gz").write_bytes(b"tampered")
        assert mod.main() == 1
        assert q.read_text(encoding="utf-8") == before
