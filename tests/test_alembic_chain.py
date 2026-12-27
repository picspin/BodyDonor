"""M7 §4#4 Alembic 最小纪律守卫（链自洽 + 单 head + 往返 + 生产库事实如实）。

纪律文本：docs/M7-ALEMBIC-MINIMAL-DISCIPLINE.md。
- 迁移链按 revision 图（revision / down_revision）自洽，无悬空父版本、无分叉。
- 唯一 head = 链尾；head 名写在这里，新迁移加链尾时同步更新（跟随 head，不 hardcode 全历史）。
- 每个迁移都定义了 upgrade / downgrade（D-A 往返前提）。
- 往返：临时库 upgrade head → downgrade base → upgrade head。
- 生产库（若在本机）只读核对 alembic_version；落后 head 时断言文档已如实标注
  （不改库、不升级）。
"""

from __future__ import annotations

import ast
import os
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
VERSIONS = REPO / "alembic" / "versions"
EXPECTED_HEAD = "d2e6a8f4b1c7"
DOC = REPO / "docs/M7-ALEMBIC-MINIMAL-DISCIPLINE.md"
PROD_DB = Path.home() / "work/BodyDonor/bodydonor.db"


def _migrations() -> dict[str, dict[str, str | None]]:
    """revision -> {revision, down_revision, path}（AST 读，不 import 迁移模块）。"""
    out: dict[str, dict[str, str | None]] = {}
    for path in sorted(VERSIONS.glob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        values: dict[str, str | None] = {}
        for node in tree.body:
            target = None
            value = None
            if isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
                target = node.target.id
                value = node.value
            elif (
                isinstance(node, ast.Assign)
                and len(node.targets) == 1
                and isinstance(node.targets[0], ast.Name)
            ):
                target = node.targets[0].id
                value = node.value
            if target in ("revision", "down_revision"):
                if isinstance(value, ast.Constant):
                    values[target] = value.value
                elif isinstance(value, ast.Tuple):  # 多父（merge）不在本仓使用
                    values[target] = ",".join(
                        c.value for c in value.elts if isinstance(c, ast.Constant)
                    )
        assert "revision" in values, f"{path.name} 缺 revision 定义"
        out[str(values["revision"])] = {
            "revision": values["revision"],
            "down_revision": values.get("down_revision"),
            "path": path.name,
        }
    return out


def test_chain_self_consistent_single_head() -> None:
    """链自洽：每个 down_revision 指向存在的 revision；唯一 head；head=链尾。"""
    migs = _migrations()
    assert migs, "alembic/versions 为空"
    children: dict[str, list[str]] = {}
    for rev, m in migs.items():
        parent = m["down_revision"]
        if parent is not None:
            assert parent in migs, f"{m['path']} 的 down_revision={parent} 不存在（悬空父版本）"
            children.setdefault(parent, []).append(rev)
    heads = sorted(r for r in migs if r not in children)
    assert heads == [EXPECTED_HEAD], (
        f"head 不是单一 {EXPECTED_HEAD}：{heads}（新增迁移接链尾后同步本测试与纪律文档）"
    )
    # 每个非 head 恰好一个子节点（无分叉）
    for rev, kids in children.items():
        assert len(kids) == 1, f"revision {rev} 分叉：{kids}"


def test_every_migration_has_upgrade_and_downgrade() -> None:
    """D-A 往返前提：每个迁移模块都定义 upgrade() 与 downgrade()。"""
    for path in sorted(VERSIONS.glob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        funcs = {n.name for n in tree.body if isinstance(n, ast.FunctionDef)}
        assert {"upgrade", "downgrade"} <= funcs, f"{path.name} 缺 upgrade/downgrade"


def test_alembic_heads_reports_expected_head() -> None:
    """CLI `alembic heads` 与 revision 图一致（真实入口，非仅 AST）。"""
    r = subprocess.run(
        [sys.executable, "-m", "alembic", "heads"],
        cwd=REPO,
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert r.returncode == 0, r.stderr[-500:]
    assert f"{EXPECTED_HEAD} (head)" in r.stdout, r.stdout


def test_roundtrip_upgrade_downgrade_upgrade(tmp_path: Path) -> None:
    """D-A：临时库 upgrade head → downgrade base → upgrade head 全部成功。"""
    db = tmp_path / "chain.db"
    url = f"sqlite:///{db}"

    def run(*args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, "-m", "alembic", "-x", f"db_url={url}", *args],
            cwd=REPO,
            capture_output=True,
            text=True,
            timeout=180,
        )

    for args in (("upgrade", "head"), ("downgrade", "base"), ("upgrade", "head")):
        r = run(*args)
        assert r.returncode == 0, f"{args}: {r.stdout[-500:]}{r.stderr[-500:]}"
    con = sqlite3.connect(db)
    try:
        assert con.execute("SELECT version_num FROM alembic_version").fetchone() == (EXPECTED_HEAD,)
        assert con.execute("PRAGMA foreign_key_check").fetchall() == []
    finally:
        con.close()


@pytest.mark.local_artifacts
def test_production_db_fact_documented() -> None:
    """生产库只读核对：alembic_version 若落后 head，纪律文档必须如实标注。

    不升级、不写库（mode=ro）；本机无生产库时跳过。
    """
    if not PROD_DB.exists():
        pytest.skip("production db not on this machine")
    con = sqlite3.connect(f"file:{PROD_DB}?mode=ro", uri=True)
    try:
        row = con.execute("SELECT version_num FROM alembic_version").fetchone()
    finally:
        con.close()
    assert row is not None
    version = row[0]
    doc = DOC.read_text(encoding="utf-8")
    assert version in doc, f"生产库版本 {version} 未在纪律文档中如实记录"
    if version != EXPECTED_HEAD:
        # 落后时文档必须写明"落后"且不改库
        assert "落后" in doc
        assert os.stat(PROD_DB).st_size > 0
