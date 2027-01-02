"""切片 2 文档与守卫：称呼订正（A5）、三档规则（B3）、隔离记录不变式、导入卫生。"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
SCRIPTS = REPO / "scripts"


def test_chaos_gate_terminology_corrected_in_live_script() -> None:
    """当前生效的泛化层跑分脚本不再把输出叫 gate，并注明正式 gate 是 AMOS 30 例。"""
    text = (SCRIPTS / "rerun_chaos_gate_f2.py").read_text(encoding="utf-8")
    assert "「CHAOS gate」不是门禁" in text
    assert "正式 MR gate 是 AMOS 30 例" in text
    assert '"gate_notes"' not in text  # 输出字段名同步改为 notes
    # 历史冻结产物不动：chaos_summary.json 里的历史键名不在本仓、本切片不改
    assert not (REPO / "eval" / "chaos_summary.json").exists()


def test_quarantine_record_keeps_history_and_adds_correction() -> None:
    """隔离记录：历史残差/字段名保留（不改旧数值），新增称呼订正说明。"""
    doc = json.loads((REPO / "eval/oblique_series_quarantine.json").read_text(encoding="utf-8"))
    assert len(doc["series"]) == 12
    assert doc["chaos_gate_note_correction"].startswith("称呼订正")
    assert "不是门禁" in doc["chaos_gate_note_correction"]
    residuals = [s["max_residual_mm"] for s in doc["series"]]
    assert min(residuals) == pytest.approx(2.249)  # 历史数值原样
    assert max(residuals) == pytest.approx(25.579)


def test_tier_rules_doc_present_and_old_proposal_marked_superseded() -> None:
    rules = (REPO / "docs/M7-SLICE2-TIER-SELECTION-RULES.md").read_text(encoding="utf-8")
    assert "不启用任何新阈值" in rules
    assert "各档互斥" in rules
    assert "低样本只报告" in rules
    assert "GT 分档与 QC 分档分别验证" in rules
    old = (REPO / "docs/M7-MR-CALIBRATION-TIER-PROPOSAL.md").read_text(encoding="utf-8")
    assert "已被替代" in old
    assert "docs/M7-SLICE2-TIER-SELECTION-RULES.md" in old


def test_slice2_scripts_have_no_import_side_effects() -> None:
    """nnU-Net 外部 trainer 发现会 import scripts/ 全部模块：顶层不得改 environ/sys.path。"""
    probe = (
        "import contextlib, io, json, os, sys\n"
        "env0, path0 = dict(os.environ), list(sys.path)\n"
        "import importlib.util\n"
        "for name in ('rebuild_chaos_mr_geometry', 'run_slice2_mr_calib', "
        "'build_slice2_calib_report'):\n"
        "    path = sys.argv[1] + '/' + name + '.py'\n"
        "    spec = importlib.util.spec_from_file_location(name, path)\n"
        "    m = importlib.util.module_from_spec(spec)\n"
        "    with contextlib.redirect_stdout(io.StringIO()):\n"
        "        spec.loader.exec_module(m)\n"
        "print(json.dumps({'env_changed': sorted(k for k in set(env0) | set(os.environ) "
        "if env0.get(k) != os.environ.get(k)), 'path_added': "
        "[p for p in sys.path if p not in path0]}))\n"
    )
    r = subprocess.run(
        [sys.executable, "-c", probe, str(SCRIPTS)],
        capture_output=True,
        text=True,
        cwd=str(REPO),
        env={"PYTHONPATH": str(REPO / "src"), "PATH": "/usr/bin:/bin", "HOME": str(Path.home())},
    )
    assert r.returncode == 0, r.stderr[-2000:]
    out = json.loads(r.stdout)
    assert out["env_changed"] == []
    # 只允许本仓路径注入（与既有脚本惯例一致），不得指向别的 worktree
    assert all(p == str(REPO) or p.startswith(str(REPO) + "/") for p in out["path_added"]), out
