"""M7 第二轮 nit-e 测试：record_research_run DB 落库接进三处 run_total 直调入口。

三处入口（eval/evaluate_holdout.ts_teacher_inference、
scripts/qc_coldstart.ts_teacher_mask、scripts/run_distill_teacher_inference 主循环）
现状只在 research_cfg.enabled 时落 log_run_line 结构化日志（stderr，不落库）；
DB 写入函数 record_research_run 已备齐但未接线。
"""

from __future__ import annotations

import importlib.util
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
import yaml
from sqlalchemy.orm import Session

from bodydonor.db import _engine, init_db

EVAL_SCRIPT = Path(__file__).resolve().parents[1] / "eval" / "evaluate_holdout.py"
COLDSTART_SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "qc_coldstart.py"
DISTILL_SCRIPT = (
    Path(__file__).resolve().parents[1] / "scripts" / "run_distill_teacher_inference.py"
)


def _write_cfg(tmp_path: Path, **over) -> Path:
    cfg = {
        "enabled": True,
        "acknowledged": True,
        "purpose": "nit-e 接线冒烟",
        "dataset_name": "amos22",
        "max_cases": None,
        "operator": "nit-e-op",
        "budget_mode": "independent",
        "expires_at": (datetime.now(UTC) + timedelta(days=30)).date().isoformat(),
        "scope": ["total", "CT"],
    }
    cfg.update(over)
    p = tmp_path / "research_eval.yaml"
    p.write_text(yaml.safe_dump({"research_eval": cfg}), encoding="utf-8")
    return p


def _load_script(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(mod)
    return mod


def _patch_entry_settings(monkeypatch, mod, url: str) -> None:
    """入口模块的 load_settings 引用指 tmp DB（模块级 from-import，须改模块属性）。"""
    from bodydonor.config import DatabaseConfig, Settings

    def fake_load_settings():
        s = Settings()
        s.database = DatabaseConfig(url=url)
        return s

    monkeypatch.setattr(mod, "load_settings", fake_load_settings)


@pytest.fixture
def tmp_db(tmp_path: Path, monkeypatch):
    """临时 DB（各入口经模块级 load_settings 引用拿 URL，测试内 patch）。"""
    url = f"sqlite:///{tmp_path / 'runs.db'}"
    init_db(url)
    return url


def _fake_lock():
    class FakeLock:
        def release(self):
            return None

    return FakeLock()


def _fake_runner():
    class FakeRunner:
        peak_vram_mb = None
        classes = ["liver"]

    return FakeRunner()


def _run_rows(url: str):
    from bodydonor.models import ResearchEvalRun

    engine = _engine(url)
    try:
        s = Session(engine)
        try:
            return s.query(ResearchEvalRun).all()
        finally:
            s.close()
    finally:
        engine.dispose()


class TestEvaluateHoldoutRunRecord:
    def test_ts_teacher_inference_persists_run_record(
        self, tmp_db, monkeypatch, tmp_path
    ) -> None:
        """eval 入口（ts_teacher_inference）：research enabled → DB 落一条
        ResearchEvalRun（entry_source=eval，run_id=holdout-*）。"""
        _write_cfg(tmp_path)
        monkeypatch.setattr(
            "bodydonor.research_eval.RESEARCH_EVAL_PATH", tmp_path / "research_eval.yaml"
        )
        eh = _load_script("evaluate_holdout", EVAL_SCRIPT)
        _patch_entry_settings(monkeypatch, eh, tmp_db)
        monkeypatch.setattr(
            "bodydonor.segmentation.run_total",
            lambda *a, **k: _fake_runner(),
            raising=False,
        )
        monkeypatch.setattr(
            "bodydonor.gpu_lock.acquire", lambda *a, **k: _fake_lock(), raising=False
        )
        out, peak = eh.ts_teacher_inference(
            tmp_path / "img.nii.gz", tmp_path / "out", modality="CT"
        )
        assert peak is None
        rows = _run_rows(tmp_db)
        assert len(rows) == 1
        assert rows[0].entry_source == "eval"
        assert rows[0].run_id.startswith("holdout-")
        assert rows[0].operator == "nit-e-op"
        assert rows[0].input_key == str(tmp_path / "img.nii.gz")


class TestColdstartAndDistillRunRecord:
    def test_ts_teacher_mask_persists_run_record(
        self, tmp_db, monkeypatch, tmp_path
    ) -> None:
        """coldstart 入口（ts_teacher_mask）：research enabled → DB 落一条
        ResearchEvalRun（entry_source=coldstart，run_id=coldstart-*）。"""
        _write_cfg(tmp_path)
        monkeypatch.setattr(
            "bodydonor.research_eval.RESEARCH_EVAL_PATH", tmp_path / "research_eval.yaml"
        )
        cs = _load_script("qc_coldstart", COLDSTART_SCRIPT)
        _patch_entry_settings(monkeypatch, cs, tmp_db)
        monkeypatch.setattr(
            "bodydonor.segmentation.run_total",
            lambda *a, **k: _fake_runner(),
            raising=False,
        )
        monkeypatch.setattr(
            "bodydonor.gpu_lock.acquire", lambda *a, **k: _fake_lock(), raising=False
        )
        # merge_ts_output 依赖 runner 产物；接线点在推理分支内，此处 mock 掉合并
        monkeypatch.setattr(
            "bodydonor.segmentation.merge_ts_output",
            lambda out_dir, img: (type("I", (), {"dataobj": b""})(), ["liver"]),
            raising=False,
        )
        arr, names, _ = cs.ts_teacher_mask(
            tmp_path / "img.nii.gz", tmp_path / "out", modality="CT"
        )
        rows = _run_rows(tmp_db)
        assert len(rows) == 1
        assert rows[0].entry_source == "coldstart"
        assert rows[0].run_id.startswith("coldstart-")
        assert rows[0].input_key == str(tmp_path / "img.nii.gz")

    def test_distill_main_loop_persists_run_record(
        self, tmp_db, monkeypatch, tmp_path, capsys
    ) -> None:
        """distill 入口（main 主循环）：research enabled → 每个 case 落一条
        ResearchEvalRun（entry_source=distill，run_id=distill-teacher-*）。

        main 经 argparse 走（build_train_pool 扫真实目录）：mock 池 + 完整
        teacher_out 判定，走真实主循环。
        """
        _write_cfg(tmp_path)
        monkeypatch.setattr(
            "bodydonor.research_eval.RESEARCH_EVAL_PATH", tmp_path / "research_eval.yaml"
        )
        dl = _load_script("run_distill_teacher_inference", DISTILL_SCRIPT)
        _patch_entry_settings(monkeypatch, dl, tmp_db)
        monkeypatch.setattr(
            "bodydonor.segmentation.run_total",
            lambda *a, **k: _fake_runner(),
            raising=False,
        )
        monkeypatch.setattr(
            "bodydonor.gpu_lock.acquire", lambda *a, **k: _fake_lock(), raising=False
        )
        entry = tmp_path / "case1"
        entry.mkdir(parents=True)
        (tmp_path / "img.nii.gz").write_bytes(b"")
        dc = type(
            "DC",
            (),
            {
                "case_id": "amos_0001",
                "source": "amos",
                "image_path": tmp_path / "img.nii.gz",
                "teacher_out": entry,
                "modality": None,
            },
        )()
        monkeypatch.setattr(dl, "build_train_pool", lambda *a, **k: [dc])
        monkeypatch.setattr(dl, "teacher_out_complete", lambda p: False)
        monkeypatch.setattr(
            "bodydonor.segmentation.resolve_modality", lambda c: "CT", raising=False
        )
        monkeypatch.setattr(
            dl, "write_teacher_source_json", lambda *a, **k: None
        )
        # P1-4：实测记录输出路径显式注入 tmp_path，不写真实研究摘要路径。
        monkeypatch.setattr(
            "sys.argv",
            [
                "run_distill_teacher_inference",
                "--summary-out",
                str(tmp_path / "distill_teacher_inference.json"),
            ],
        )
        real_out = (
            Path.home() / "data/BodyDonor/nnUNet_raw/distill_teacher_inference.json"
        )
        real_before = real_out.read_bytes() if real_out.exists() else None
        rc = dl.main()
        assert rc == 0
        summary_path = tmp_path / "distill_teacher_inference.json"
        assert summary_path.exists()
        import json

        summary = json.loads(summary_path.read_text(encoding="utf-8"))
        assert summary["n_cases"] == 1
        assert summary["results"][0]["case_id"] == "amos_0001"
        if real_before is None:
            assert not real_out.exists()
        else:
            assert real_out.read_bytes() == real_before
        rows = _run_rows(tmp_db)
        assert len(rows) == 1
        assert rows[0].entry_source == "distill"
        assert rows[0].run_id.startswith("distill-teacher-")


class TestDisabledConfigNoRecord:
    def test_disabled_config_no_db_record(
        self, tmp_db, monkeypatch, tmp_path
    ) -> None:
        """默认关（enabled=false）：入口行为不变，不落 DB 行（差分 = 0）。"""
        eh = _load_script("evaluate_holdout", EVAL_SCRIPT)
        _patch_entry_settings(monkeypatch, eh, tmp_db)
        monkeypatch.setattr(
            "bodydonor.segmentation.run_total",
            lambda *a, **k: _fake_runner(),
            raising=False,
        )
        monkeypatch.setattr(
            "bodydonor.gpu_lock.acquire", lambda *a, **k: _fake_lock(), raising=False
        )
        eh.ts_teacher_inference(tmp_path / "img.nii.gz", tmp_path / "out", modality="CT")
        assert _run_rows(tmp_db) == []


class TestResearchBudgetEnforced:
    """P2-7：三入口统一预算校验——批次共享 seen，拒绝在推理前，重试不重复计。"""

    def test_eval_budget_rejects_second_input(
        self, tmp_db, monkeypatch, tmp_path
    ) -> None:
        from bodydonor.research_eval import ResearchBudgetError

        _write_cfg(tmp_path, max_cases=1)
        monkeypatch.setattr(
            "bodydonor.research_eval.RESEARCH_EVAL_PATH", tmp_path / "research_eval.yaml"
        )
        eh = _load_script("evaluate_holdout", EVAL_SCRIPT)
        _patch_entry_settings(monkeypatch, eh, tmp_db)
        calls: list = []

        def counting_runner(*a, **k):
            calls.append(1)
            return _fake_runner()

        monkeypatch.setattr(
            "bodydonor.segmentation.run_total", counting_runner, raising=False
        )
        monkeypatch.setattr(
            "bodydonor.gpu_lock.acquire", lambda *a, **k: _fake_lock(), raising=False
        )
        seen: set[str] = set()
        eh.ts_teacher_inference(
            tmp_path / "img1.nii.gz", tmp_path / "out1", modality="CT", seen=seen
        )
        assert len(calls) == 1
        with pytest.raises(ResearchBudgetError):
            eh.ts_teacher_inference(
                tmp_path / "img2.nii.gz", tmp_path / "out2", modality="CT", seen=seen
            )
        assert len(calls) == 1  # 拒绝在推理前
        assert len(_run_rows(tmp_db)) == 1  # 被拒 case 不落审计行

    def test_eval_budget_retry_same_input_not_double_counted(
        self, tmp_db, monkeypatch, tmp_path
    ) -> None:
        from bodydonor.research_eval import ResearchBudgetError

        _write_cfg(tmp_path, max_cases=1)
        monkeypatch.setattr(
            "bodydonor.research_eval.RESEARCH_EVAL_PATH", tmp_path / "research_eval.yaml"
        )
        eh = _load_script("evaluate_holdout", EVAL_SCRIPT)
        _patch_entry_settings(monkeypatch, eh, tmp_db)
        calls: list = []

        def counting_runner(*a, **k):
            calls.append(1)
            return _fake_runner()

        monkeypatch.setattr(
            "bodydonor.segmentation.run_total", counting_runner, raising=False
        )
        monkeypatch.setattr(
            "bodydonor.gpu_lock.acquire", lambda *a, **k: _fake_lock(), raising=False
        )
        seen: set[str] = set()
        eh.ts_teacher_inference(
            tmp_path / "img.nii.gz", tmp_path / "out", modality="CT", seen=seen
        )
        eh.ts_teacher_inference(
            tmp_path / "img.nii.gz", tmp_path / "out", modality="CT", seen=seen
        )
        assert len(calls) == 2  # 同一输入重试不重复计
        assert len(_run_rows(tmp_db)) == 2

    def test_coldstart_budget_rejects_second_input(
        self, tmp_db, monkeypatch, tmp_path
    ) -> None:
        from bodydonor.research_eval import ResearchBudgetError

        _write_cfg(tmp_path, max_cases=1)
        monkeypatch.setattr(
            "bodydonor.research_eval.RESEARCH_EVAL_PATH", tmp_path / "research_eval.yaml"
        )
        cs = _load_script("qc_coldstart", COLDSTART_SCRIPT)
        _patch_entry_settings(monkeypatch, cs, tmp_db)
        calls: list = []

        def counting_runner(*a, **k):
            calls.append(1)
            return _fake_runner()

        monkeypatch.setattr(
            "bodydonor.segmentation.run_total", counting_runner, raising=False
        )
        monkeypatch.setattr(
            "bodydonor.gpu_lock.acquire", lambda *a, **k: _fake_lock(), raising=False
        )
        monkeypatch.setattr(
            "bodydonor.segmentation.merge_ts_output",
            lambda out_dir, img: (type("I", (), {"dataobj": b""})(), ["liver"]),
            raising=False,
        )
        seen: set[str] = set()
        cs.ts_teacher_mask(
            tmp_path / "img1.nii.gz", tmp_path / "out1", modality="CT", seen=seen
        )
        assert len(calls) == 1
        with pytest.raises(ResearchBudgetError):
            cs.ts_teacher_mask(
                tmp_path / "img2.nii.gz", tmp_path / "out2", modality="CT", seen=seen
            )
        assert len(calls) == 1
