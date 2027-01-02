"""冻结输入/只读归档树名单与路径判定的单一来源（PR15 Fix3 N2/N3/N4）。

全部写盘入口（rebuild / calib / legacy 复现 Python 与 shell）共用本模块：
名单只在 FROZEN_SUBPATHS 定义一次；shell 入口以脚本方式调用本文件（仅依赖
标准库，不 import bodydonor 包，total-mr worktree 的 sys.path 下也能按文件加载）。

判定对象是**具体写入目标**（目录、结果文件、内层 ts_out/<cid> 等）解析后的路径：
等于冻结根或在其内即拒绝；resolve 跟随已存在的符号链接，尚不存在的叶子按字面
拼接判定。

CLI：python frozen_paths.py [--n1 DIR] PATH... → 任一命中 exit 2（stderr 说明），否则 0。
"""

from __future__ import annotations

import sys
from pathlib import Path

# 相对 n1 数据根的冻结/归档树（唯一名单）
FROZEN_SUBPATHS = (
    "mri_gate",  # 历史归档（results/summary/jsonl/DB/storage/ts_out 只读）
    "chaos_nii",  # legacy CHAOS NIfTI 只读归档
    "chaos_nii_v2/v2_mr_geometry",  # v2 冻结输入（含 convert 指纹）
)


def default_n1_root() -> Path:
    return Path.home() / "data/BodyDonor/downloads/n1"


def frozen_roots(n1: Path | None = None) -> list[Path]:
    base = default_n1_root() if n1 is None else Path(n1)
    return [base / s for s in FROZEN_SUBPATHS]


def frozen_hit(path: Path, roots: list[Path] | None = None) -> Path | None:
    """path 解析后等于某冻结根或在其内 → 返回该根（解析后）；否则 None。"""
    p = Path(path).expanduser().resolve()
    for root in frozen_roots() if roots is None else roots:
        g = Path(root).expanduser().resolve()
        if p == g or g in p.parents:
            return g
    return None


def assert_not_frozen(path: Path, *, what: str, roots: list[Path] | None = None) -> Path:
    """写入目标落在冻结树内 → SystemExit（先于一切写盘调用）；否则返回解析后路径。"""
    g = frozen_hit(path, roots)
    if g is not None:
        raise SystemExit(
            f"{what}={Path(path).expanduser().resolve()} 在冻结输入/只读归档 {g} 内，拒绝写入"
        )
    return Path(path).expanduser().resolve()


def _main(argv: list[str]) -> int:
    n1 = None
    if argv[:1] == ["--n1"]:
        n1, argv = Path(argv[1]), argv[2:]
    roots = frozen_roots(n1)
    rc = 0
    for a in argv:
        g = frozen_hit(Path(a), roots)
        if g is not None:
            print(
                f"{Path(a).expanduser().resolve()} 在冻结输入/只读归档 {g} 内，拒绝",
                file=sys.stderr,
            )
            rc = 2
    return rc


if __name__ == "__main__":
    sys.exit(_main(sys.argv[1:]))
