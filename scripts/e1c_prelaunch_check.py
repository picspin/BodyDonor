#!/usr/bin/env python3
"""e1c-freeze task5：W/U 成对全训启动前检查（只读：不训练、不写库、不改训练产物）。

逐项打印 PASS/FAIL；任一 FAIL 退出码 1。--json 写结果到指定路径。
用法（主 venv）：PYTHONPATH=src ~/work/BodyDonor/.venv/bin/python scripts/e1c_prelaunch_check.py
"""

from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import sqlite3
import subprocess
import sys
import tempfile
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
CFG = ROOT / "config/e1c_frozen_config.yaml"
PREPROC = Path.home() / "data/BodyDonor/nnUNet_preprocessed/Dataset501_BodyDonorDistill"
PROD_DB = Path.home() / "work/BodyDonor/bodydonor.db"


def _sha(p: Path) -> str:
    return hashlib.sha256(Path(p).expanduser().read_bytes()).hexdigest()


def _mod(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def checks(c: dict, arm: str | None = None, resume: bool = False) -> list[tuple[str, bool, str]]:
    # arm=None：两臂启动前独立预检（两臂都须空）；arm="w"/"u"：顺序执行时只校验将启动的臂
    # resume=True（须给 arm）：续跑该臂——仅该臂空目录检查改为"已有 checkpoint"，其余照跑
    if arm not in (None, "w", "u"):
        raise ValueError(f"arm 须为 None/'w'/'u'，实际 {arm!r}")
    if resume and arm is None:
        raise ValueError("resume 须指定续跑臂 arm")
    from bodydonor.e1b_trainer import (
        E1C_W_MANIFEST_SHA256,
        check_arm_manifest,
        load_manifest_checked,
    )
    from bodydonor.holdout import case_ids_hash, load_holdout

    out: list[tuple[str, bool, str]] = []

    def add(name: str, fn) -> None:
        try:
            ok, ev = fn()
        except Exception as e:  # noqa: BLE001 - 检查项异常即 FAIL 并记录
            ok, ev = False, f"{type(e).__name__}: {e}"
        out.append((name, bool(ok), ev))

    w, u = c["arms"]["w"], c["arms"]["u"]
    req = {
        "status",
        "user_decisions",
        "reproducibility",
        "s0",
        "initialization",
        "splits",
        "preprocessing",
        "budget",
        "arms",
        "launch",
        "label15_evidence",
        "evaluation_isolation",
        "acceptance",
    }
    add(
        "config.fields",
        lambda: (
            c["status"] == "frozen" and req <= set(c),
            f"status={c['status']} missing={sorted(req - set(c))}",
        ),
    )
    # 哈希
    add(
        "hash.s0_checkpoint",
        lambda: (
            _sha(c["s0"]["checkpoint"]) == c["s0"]["checkpoint_sha256"],
            c["s0"]["checkpoint_sha256"][:16],
        ),
    )
    add(
        "hash.splits_final",
        lambda: (
            _sha(PREPROC / "splits_final.json") == c["splits"]["train"]["splits_final_sha256"],
            "fold0",
        ),
    )
    add(
        "hash.plans",
        lambda: (
            _sha(PREPROC / "nnUNetPlans.json") == c["preprocessing"]["plans_sha256"],
            "nnUNetPlans.json",
        ),
    )
    for k in ("calib", "gate"):
        s = c["splits"][k]
        add(f"hash.{k}_file", lambda s=s: (_sha(ROOT / s["file"]) == s["file_sha256"], s["file"]))
    ev = c["label15_evidence"]
    add(
        "hash.label15",
        lambda: (
            _sha(ROOT / ev["file"]) == ev["file_sha256"]
            and _sha(ROOT / ev["builder"]) == ev["builder_sha256"],
            ev["file"],
        ),
    )

    def split_hashes():
        tr = json.loads((PREPROC / "splits_final.json").read_text())[0]
        cal = json.loads((ROOT / c["splits"]["calib"]["file"]).read_text())["case_ids"]
        gate = [e.case_id for e in load_holdout()]
        got = {
            "train": (len(tr["train"]) + len(tr["val"]), case_ids_hash(tr["train"] + tr["val"])),
            "calib": (len(cal), case_ids_hash(cal)),
            "gate": (len(gate), case_ids_hash(gate)),
        }
        want = {k: (c["splits"][k]["n"], c["splits"][k]["case_ids_hash"]) for k in got}
        disjoint = not (
            set(tr["train"] + tr["val"]) & set(cal)
            or set(cal) & set(gate)
            or set(tr["train"] + tr["val"]) & set(gate)
        )
        return got == want and disjoint, f"{got} disjoint={disjoint}"

    add("splits.case_ids_hash", split_hashes)
    # 两臂一致性 + 隔离
    add(
        "arms.same_seed_budget_init",
        lambda: (
            {ln.split("--seed ")[1].split()[0] for ln in c["launch"]}
            == {str(c["initialization"]["seed"])}
            and c["initialization"]["mode"] == "random_same_seed"
            and c["budget"]["epochs"] == 1000
            and c["budget"]["iterations_per_epoch"] == 250,
            f"seed={c['initialization']['seed']} init={c['initialization']['mode']}",
        ),
    )
    add(
        "arms.output_dirs_isolated",
        lambda: (
            w["output_dir"] != u["output_dir"]
            and w["trainer"] != u["trainer"]
            and w["output_dir"] != w["legacy_output_dir"]
            and u["output_dir"] != u["legacy_output_dir"],
            "w≠u, new≠legacy",
        ),
    )

    def new_dirs_empty():
        if resume:
            # 续跑臂目录本就非空；改查 checkpoint 在场（否则 nnunetv2 --c 会静默从头训）
            d = Path(c["arms"][arm]["output_dir"]).expanduser() / "fold_0"
            ck = [n for n in ("checkpoint_latest.pth", "checkpoint_final.pth") if (d / n).is_file()]
            return bool(ck), f"arm={arm} 续跑：跳过空目录检查，checkpoint={ck}"
        st = {
            a: (
                Path(c["arms"][a]["output_dir"]).expanduser().is_dir()
                and not any(Path(c["arms"][a]["output_dir"]).expanduser().iterdir())
            )
            for a in ("w", "u")
        }
        return all(st[a] for a in ((arm,) if arm else ("w", "u"))), f"arm={arm} {st}"

    add("arms.new_dirs_exist_empty", new_dirs_empty)

    def stage2b_dirs():
        m = _mod("stage2b_prelaunch", ROOT / "scripts/run_nnunet_stage2b.py")
        res = {}
        for ln in c["launch"]:
            arm = ln.split("--arm ")[1].split()[0]
            root = Path(ln.split("--results-root ")[1].split()[0]).expanduser()
            res[arm] = (
                m.arm_output_dir(m.arm_trainer(arm, "train"), results_root=root)
                == Path(c["arms"][arm]["output_dir"]).expanduser()
            )
        return all(res.values()) and set(res) == {"w", "u"}, str(res)

    add("arms.launch_resolves_to_new_dirs", stage2b_dirs)
    # manifest 按臂加载
    add(
        "manifest.w_v2",
        lambda: (
            check_arm_manifest(
                load_manifest_checked(ROOT / w["manifest"], expect_file_sha256=w["file_sha256"]),
                "w",
            )
            is None
            and w["manifest_sha256"] == E1C_W_MANIFEST_SHA256,
            "非全 1 + pin 98ff4d5c…",
        ),
    )
    add(
        "manifest.u_all_ones",
        lambda: (
            check_arm_manifest(
                load_manifest_checked(
                    ROOT / u["manifest"], expect_file_sha256=u["file_sha256"], expect_arm_id="u"
                ),
                "u",
            )
            is None
            and load_manifest_checked(ROOT / u["manifest"])["manifest_sha256"]
            == u["manifest_sha256"],
            "全 1 + arm_id=u",
        ),
    )

    def w_rejects_u():
        try:
            check_arm_manifest(load_manifest_checked(ROOT / u["manifest"]), "w")
        except RuntimeError as e:
            return True, f"拒绝：{e}"
        return False, "W 接受了 U 全 1 manifest"

    add("manifest.w_rejects_u", w_rejects_u)

    def tamper():
        doc = json.loads((ROOT / w["manifest"]).read_text(encoding="utf-8"))
        cid = sorted(doc["weights"])[0]
        cls = sorted(k for k, v in doc["weights"][cid].items() if v != "unknown")[0]
        doc["weights"][cid][cls] = 0.123
        body = {k: v for k, v in doc.items() if k != "manifest_sha256"}
        doc["manifest_sha256"] = hashlib.sha256(
            json.dumps(body, sort_keys=True, ensure_ascii=False).encode()
        ).hexdigest()
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "tampered.json"
            p.write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")
            m = load_manifest_checked(p)  # 自校验能过
            try:
                check_arm_manifest(m, "w")
            except RuntimeError as e:
                return "pin" in str(e), f"临时篡改副本被检出：{str(e)[:60]}"
        return False, "篡改副本未被检出"

    add("manifest.tamper_detected", tamper)
    add(
        "manifest.w_v2_original_untouched",
        lambda: (_sha(ROOT / w["manifest"]) == w["file_sha256"], w["file_sha256"][:16]),
    )

    # label-15 --verify
    def l15():
        r = subprocess.run(
            [sys.executable, str(ROOT / ev["builder"]), "--verify"],
            capture_output=True,
            text=True,
            cwd=ROOT,
        )
        return r.returncode == 0, (r.stdout.strip().splitlines() or ["(no output)"])[-1]

    add("label15.verify", l15)

    # DB 隔离（只读 URI）
    def db():
        con = sqlite3.connect(f"file:{PROD_DB}?mode=ro", uri=True)
        try:
            rows = con.execute("select model_version_id from model_versions").fetchall()
        finally:
            con.close()
        ids = [r[0] for r in rows]
        exp = [i for i in ids if i.startswith(c["evaluation_isolation"]["model_version_prefix"])]
        return ids == [c["s0"]["model_version_id"]] and not exp, f"rows={ids} exp={len(exp)}"

    add("db.prod_only_s0_no_exp", db)

    # 旧目录盘点
    def inv():
        m = _mod("inv_prelaunch", ROOT / "scripts/e1c_inventory_w_logs.py")
        res = m.check(json.loads(m.OUT.read_text(encoding="utf-8")))
        return all(not r["missing_or_changed"] for r in res.values()), json.dumps(
            {a: {k: len(v) for k, v in r.items()} for a, r in res.items()}
        )

    add("inventory.legacy_logs_intact", inv)
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--json", type=Path, default=None)
    ap.add_argument("--arm", choices=("w", "u"), default=None,
                    help="只校验将启动臂的新目录为空（顺序执行）；不传=两臂都校验")
    ap.add_argument("--config", type=Path, default=CFG,
                    help="冻结配置（默认 config/e1c_frozen_config.yaml；种子对变体同口径）")
    ap.add_argument("--resume", action="store_true",
                    help="续跑 --arm 臂：仅该臂空目录检查改为 checkpoint 在场检查（须给 --arm）")
    args = ap.parse_args()
    if args.resume and not args.arm:
        ap.error("--resume 须同时给 --arm")
    if args.resume:
        print(f"[prelaunch] 续跑声明：臂 {args.arm} 跳过空目录检查，其余检查照跑")
    res = checks(yaml.safe_load(args.config.read_text(encoding="utf-8")), arm=args.arm,
                 resume=args.resume)
    for name, ok, ev in res:
        print(f"{'PASS' if ok else 'FAIL'}  {name}  {ev}")
    n_fail = sum(not ok for _, ok, _ in res)
    print(f"[prelaunch] {len(res) - n_fail}/{len(res)} PASS")
    if args.json:
        args.json.write_text(
            json.dumps(
                [{"check": n, "pass": ok, "evidence": e} for n, ok, e in res],
                ensure_ascii=False,
                indent=1,
            ),
            encoding="utf-8",
        )
    return 1 if n_fail else 0


if __name__ == "__main__":
    sys.exit(main())
