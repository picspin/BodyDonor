"""e1a 权重 manifest 单测（M7-NEXT-PLAN §1.6 第 1 项 + §4#9，红先于绿）。

e1a 验收（用户已定，2026-12-05）：manifest 哈希确定性；calib 与 gate 相交时
check_derived_source 拒收；unknown 不被补成 0 或 1；缺项、来源泄漏、类别错位
和哈希变化能被拦截。Hypothesis 属性测试（§4#9 顺带补 V4）：哈希确定性、
unknown 不被补值、权重 ∈ [0,1]、calib ∩ gate = ∅。
"""

from __future__ import annotations

import importlib
import json
import sys
from pathlib import Path

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

SRC = Path(__file__).resolve().parents[1] / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

e1a = importlib.import_module("bodydonor.e1a_weighting")
from bodydonor.distill_data import DISTILL_CLASSES  # noqa: E402
from bodydonor.holdout import LeakError, case_ids_hash  # noqa: E402

D15 = sorted(DISTILL_CLASSES.values())


# ---------------------------------------------------------------------------
# 冻结划分：三集两两不相交
# ---------------------------------------------------------------------------


class TestFrozenSplit:
    """冻结划分（§1.6 第 1 项：calib 与 gate 相交时 check_derived_source 拒收）。"""

    def test_frozen_split_three_sets_disjoint(self, tmp_path: Path) -> None:
        """train / calib / gate 两两不相交（check_leak + check_derived_source 断言）。"""
        from bodydonor.holdout import check_leak

        train = [f"t{i:04d}" for i in range(1, 26)] + ["s0045", "s0071"]
        calib = [f"c{i:04d}" for i in range(1, 26)]
        gate = [f"g{i:04d}" for i in range(1, 16)]
        # train ∩ gate = ∅（check_leak）
        assert check_leak(train, holdout_case_ids=gate) == []
        # calib ∩ gate = ∅（check_derived_source）
        e1a.assert_calib_disjoint(calib, gate)
        # calib ∩ train = ∅（e1a 断言，D5 原则）
        e1a.assert_calib_disjoint(calib, train)

    def test_calib_gate_overlap_raises(self) -> None:
        """calib 与 gate 相交 → LeakError（M7-PLAN §4.3.2，不静默放行）。"""
        calib = ["amos_0001", "s0045"]  # 两者都是 gate case
        gate = ["amos_0001", "s0045", "amos_0002"]
        with pytest.raises(LeakError):
            e1a.assert_calib_disjoint(calib, gate)

    def test_real_split_disjoint(self) -> None:
        """真实冻结划分（train 池 + holdout.txt）不相交——数据在场时跑。"""
        pool = e1a.frozen_train_pool()
        gate_ids = e1a.frozen_gate_ids()
        calib_ids = e1a.frozen_calib_ids()
        if calib_ids is None:
            pytest.skip("calib 集未冻结（calib_split.json 不在场）")
        from bodydonor.holdout import check_leak

        assert check_leak([c.case_id for c in pool], holdout_case_ids=gate_ids) == []
        e1a.assert_calib_disjoint(calib_ids, gate_ids)
        e1a.assert_calib_disjoint(calib_ids, [c.case_id for c in pool])


# ---------------------------------------------------------------------------
# 数值 reliability_score：unknown 不补值、支持数、范围
# ---------------------------------------------------------------------------


class TestReliabilityScore:
    """数值 reliability_score（§1.3：由 calib 上教师对 GT 的逐类表现推导）。"""

    def test_unknown_not_filled(self) -> None:
        """n < min_support 的类记 unknown，不补成 0 或 1（§1.6 第 1 项）。"""
        scores = e1a.reliability_from_calib_dice(
            {"liver": [0.9, 0.95],
             "duodenum": [0.6, 0.7, 0.8, 0.7, 0.8, 0.6, 0.7, 0.8, 0.7, 0.8]},
            min_support=10,
        )
        assert scores["liver"]["reliability_score"] == "unknown"
        assert scores["liver"]["n"] == 2
        assert scores["duodenum"]["reliability_score"] == pytest.approx(0.72)
        assert scores["duodenum"]["n"] == 10

    def test_reliability_score_in_unit_interval(self) -> None:
        """数值 reliability ∈ [0,1]（逐类 Dice 均值）。"""
        scores = e1a.reliability_from_calib_dice(
            {"aorta": [0.5] * 12, "liver": [1.0] * 10},
            min_support=10,
        )
        assert 0.0 <= scores["aorta"]["reliability_score"] <= 1.0
        assert scores["liver"]["reliability_score"] == 1.0

    def test_empty_class_list_is_unknown(self) -> None:
        """无支持数据（n=0）→ unknown，不伪造可靠性（D4）。"""
        scores = e1a.reliability_from_calib_dice({"prostate": []}, min_support=10)
        assert scores["prostate"]["reliability_score"] == "unknown"
        assert scores["prostate"]["n"] == 0

    def test_no_holdout_fallback(self) -> None:
        """禁静默回退 holdout_results.json（§1.3）：无 calib 数据 → 全 unknown，
        不读教师 hold-out 评估产物。"""
        scores = e1a.reliability_from_calib_dice({}, min_support=10, classes=D15)
        assert len(scores) == len(D15)
        assert all(s["reliability_score"] == "unknown" for s in scores.values())
        assert all(s["n"] == 0 for s in scores.values())


# ---------------------------------------------------------------------------
# agreement：raw_dice 与实际权重分开、零权重保护、空类规则
# ---------------------------------------------------------------------------


class TestAgreement:
    """agreement（D2 用户已定：冻结 S0 与教师逐样本逐类 Dice）。"""

    def test_empty_empty_class_rule(self) -> None:
        """空类规则：GT 与预测均空 → 1.0（无差异，interaction_metrics.dice_binary
        同语义）；教师空学生非空 → 0.0。"""
        assert e1a.raw_dice(0, 0) == 1.0
        assert e1a.raw_dice(5, 0) == 0.0
        assert e1a.raw_dice(0, 5) == 0.0
        assert e1a.raw_dice(3, 3) == 1.0
        # 非零不等计数须传交集（不猜 Dice）；3+7=10 体素、交集 2 → 0.4
        assert e1a.raw_dice(3, 7, intersection=2) == pytest.approx(0.4)
        with pytest.raises(ValueError):
            e1a.raw_dice(3, 7)

    def test_weight_floor_protects_zero_agreement(self) -> None:
        """零权重保护：agreement=0 → w=下限（0.1，工程初值），不是 0
        （教师对、学生漏时直接相乘会让学生失去最需要学习的监督，D2）。"""
        w = e1a.weight_for(0.95, 0.0, floor=0.1)
        assert w == 0.1
        w2 = e1a.weight_for(0.95, 0.05, floor=0.1)
        assert w2 == pytest.approx(0.095) or w2 == 0.1  # 下限只作用于乘积低于下限
        assert w2 >= 0.1

    def test_raw_dice_and_weight_stored_separately(self) -> None:
        """raw_dice 与实际权重分开保存（D2：分别保存）。"""
        entry = e1a.agreement_entry(case_id="s0045", cls="liver", raw=0.8, weight=0.76)
        assert entry["raw_dice"] == 0.8
        assert entry["weight"] == 0.76
        assert entry["raw_dice"] != entry["weight"] or raw_is_preserved(entry)


def raw_is_preserved(entry: dict) -> bool:
    """raw_dice 字段独立存在（展示舍入不改语义）。"""
    return "raw_dice" in entry and "weight" in entry


class TestWeightComputation:
    """权重公式 w = reliability × agreement（§1.3 已定公式）。"""

    def test_weight_formula(self) -> None:
        assert e1a.weight_for(0.8, 0.5, floor=0.1) == pytest.approx(0.4)
        assert e1a.weight_for(1.0, 1.0, floor=0.1) == 1.0

    def test_unknown_reliability_marks_unweighted_unknown(self) -> None:
        """reliability unknown → 权重位置记 unknown（D4 unweighted_unknown 策略），
        不补数值。"""
        w = e1a.weight_for("unknown", 0.5, floor=0.1)
        assert w == "unknown"


# ---------------------------------------------------------------------------
# manifest：哈希确定性、缺项/类别错位/哈希变化拦截、per-arm 缓存隔离字段
# ---------------------------------------------------------------------------


class TestManifest:
    """权重 manifest 生成（§1.4 第 1 项字段清单 + §1.6 第 1 项拦截测试）。"""

    def _manifest_inputs(self, tmp_path: Path) -> dict:
        return {
            "schema_version": "1",
            "teacher_id": "totalsegmentator",
            "task": "total",
            "modality": "ct",
            "sequence": "n/a",
            "train_case_ids": ["s0045", "s0071", "amos_0024"],
            "calib_case_ids": ["amos_0069", "amos_0071"],
            "gate_case_ids": ["amos_0001", "amos_0004"],
            "reliability": {
                cls: {"reliability_score": 0.9, "n": 25, "method": "mean_dice_on_calib",
                      "source_hash": "abc123"}
                for cls in D15
            },
            "agreement": {
                "s0045": {cls: 0.8 for cls in D15},
                "s0071": {cls: 0.6 for cls in D15},
                "amos_0024": {cls: 0.5 for cls in D15},
            },
            "min_support": 10,
            "weight_floor": 0.1,
            "rule_config": {"min_support": 10, "weight_floor": 0.1,
                            "empty_class_rule": "empty_empty_eq_1"},
            "registry_version": "v1",
            "s0_checkpoint": "/tmp/s0.pth",
            "s0_checkpoint_sha256": "deadbeef",
        }

    def test_manifest_schema_fields(self, tmp_path: Path) -> None:
        """§1.4 第 1 项字段全在：schema_version / teacher_id / task / modality /
        sequence / rule_config_hash / registry_version / calib_case_ids_hash /
        train_case_ids_hash / weights / manifest_sha256 + reliability_score。"""
        out = tmp_path / "weight_manifest.json"
        e1a.build_manifest(self._manifest_inputs(tmp_path), out_path=out)
        doc = json.loads(out.read_text(encoding="utf-8"))
        for k in ("schema_version", "teacher_id", "task", "modality", "sequence",
                  "rule_config_hash", "registry_version", "calib_case_ids_hash",
                  "train_case_ids_hash", "weights", "manifest_sha256",
                  "reliability_score"):
            assert k in doc, f"manifest 缺字段 {k}"
        assert set(doc["weights"].keys()) == {"s0045", "s0071", "amos_0024"}
        assert set(doc["weights"]["s0045"].keys()) == set(D15)
        assert "cache_isolation" in doc  # per-arm 缓存隔离接口（e1b 用）

    def test_manifest_hash_deterministic(self, tmp_path: Path) -> None:
        """同一输入同一哈希（v3 §9.2）；落盘两次哈希一致。"""
        out1, out2 = tmp_path / "m1.json", tmp_path / "m2.json"
        inputs = self._manifest_inputs(tmp_path)
        built = e1a.build_manifest(inputs, out_path=out1)
        e1a.build_manifest(dict(inputs), out_path=out2)
        d1 = json.loads(out1.read_text(encoding="utf-8"))
        d2 = json.loads(out2.read_text(encoding="utf-8"))
        assert d1["manifest_sha256"] == d2["manifest_sha256"] == built["manifest_sha256"]
        assert d1["rule_config_hash"] == d2["rule_config_hash"]

    def test_manifest_hash_changes_with_rule_config(self, tmp_path: Path) -> None:
        """规则配置变化 → rule_config_hash 与 manifest_sha256 变（§1.6 第 1 项）。"""
        inputs = self._manifest_inputs(tmp_path)
        out = tmp_path / "m.json"
        m1 = e1a.build_manifest(inputs, out_path=out)
        inputs2 = dict(inputs)
        inputs2["rule_config"] = {"min_support": 5, "weight_floor": 0.1,
                                  "empty_class_rule": "empty_empty_eq_1"}
        m2 = e1a.build_manifest(inputs2, out_path=tmp_path / "m2.json")
        assert m1["rule_config_hash"] != m2["rule_config_hash"]
        assert m1["manifest_sha256"] != m2["manifest_sha256"]

    def test_manifest_rejects_missing_class(self, tmp_path: Path) -> None:
        """类别错位/缺项拦截：agreement 缺某类 → ValueError（不静默缺位）。"""
        inputs = self._manifest_inputs(tmp_path)
        inputs["agreement"]["s0045"] = {c: 0.8 for c in D15[:-1]}  # 缺最后一类
        with pytest.raises(ValueError):
            e1a.build_manifest(inputs, out_path=tmp_path / "m.json")

    def test_manifest_rejects_missing_reliability_class(self, tmp_path: Path) -> None:
        """reliability 缺类 → ValueError（缺项拦截，不静默）。"""
        inputs = self._manifest_inputs(tmp_path)
        inputs["reliability"] = {c: {"reliability_score": 0.9, "n": 25,
                                     "method": "m", "source_hash": "h"}
                                 for c in D15[:-1]}
        with pytest.raises(ValueError):
            e1a.build_manifest(inputs, out_path=tmp_path / "m.json")

    def test_manifest_rejects_case_without_agreement(self, tmp_path: Path) -> None:
        """train case 缺 agreement 条目 → ValueError（case 不全不静默）。"""
        inputs = self._manifest_inputs(tmp_path)
        inputs["agreement"] = {"s0045": {c: 0.8 for c in D15}}
        with pytest.raises(ValueError):
            e1a.build_manifest(inputs, out_path=tmp_path / "m.json")

    def test_manifest_rejects_calib_gate_overlap(self, tmp_path: Path) -> None:
        """来源泄漏拦截：calib ∩ gate ≠ ∅ → 拒绝生成（不落盘）。"""
        inputs = self._manifest_inputs(tmp_path)
        inputs["calib_case_ids"] = ["amos_0001"]  # gate case
        with pytest.raises(LeakError):
            e1a.build_manifest(inputs, out_path=tmp_path / "m.json")
        assert not (tmp_path / "m.json").exists()

    def test_manifest_weights_are_strings_or_numbers(self, tmp_path: Path) -> None:
        """weights 值 ∈ [0,1] 数值或字面 "unknown"（不补 0/1）。"""
        inputs = self._manifest_inputs(tmp_path)
        inputs["reliability"]["prostate"] = {
            "reliability_score": "unknown", "n": 5, "method": "mean_dice_on_calib",
            "source_hash": "abc123",
        }
        m = e1a.build_manifest(inputs, out_path=tmp_path / "m.json")
        for case_weights in m["weights"].values():
            for _cls, w in case_weights.items():
                assert w == "unknown" or (isinstance(w, float) and 0.0 <= w <= 1.0)
        assert m["weights"]["s0045"]["prostate"] == "unknown"

    def test_manifest_cache_isolation_fields(self, tmp_path: Path) -> None:
        """per-arm 缓存隔离接口（§1.4 第 5 项）：arm_id 可变且进哈希，
        W/U 两臂同数据不同 arm_id → 哈希不同。"""
        inputs = self._manifest_inputs(tmp_path)
        m_u = e1a.build_manifest({**inputs, "arm_id": "u"}, out_path=tmp_path / "u.json")
        m_w = e1a.build_manifest({**inputs, "arm_id": "w"}, out_path=tmp_path / "w.json")
        assert m_u["manifest_sha256"] != m_w["manifest_sha256"]
        assert m_u["cache_isolation"]["arm_id"] == "u"
        assert m_w["cache_isolation"]["arm_id"] == "w"


# ---------------------------------------------------------------------------
# Hypothesis 属性测试（§4#9，顺带补 V4）
# ---------------------------------------------------------------------------


class TestManifestProperties:
    """属性：哈希确定性、unknown 不被补值、权重 ∈ [0,1]、calib ∩ gate = ∅。"""

    @settings(derandomize=True, max_examples=50, deadline=None)
    @given(
        raw=st.floats(min_value=0.0, max_value=1.0, allow_nan=False),
        rel=st.one_of(
            st.floats(min_value=0.0, max_value=1.0, allow_nan=False),
            st.just("unknown"),
        ),
        floor=st.floats(min_value=0.0, max_value=0.5, allow_nan=False),
    )
    def test_weight_in_unit_interval_or_unknown(self, raw: float, rel, floor: float) -> None:
        """权重 ∈ [0,1]；unknown 位置永远输出 "unknown"，不被补成数值。"""
        w = e1a.weight_for(rel, raw, floor=floor)
        if rel == "unknown":
            assert w == "unknown"
        else:
            assert 0.0 <= w <= 1.0

    @settings(derandomize=True, max_examples=30, deadline=None)
    @given(
        ids=st.lists(
            st.text(alphabet="ab_", min_size=1, max_size=8), min_size=0, max_size=20
        ),
    )
    def test_hash_determinism_arbitrary_ids(self, ids: list[str]) -> None:
        """case_ids_hash 排序无关、重复调用同哈希（集合身份凭据）。"""
        h1 = case_ids_hash(ids)
        h2 = case_ids_hash(list(reversed(ids)))
        h3 = case_ids_hash(ids + [])
        assert h1 == h2 == h3
        assert len(h1) == 16

    @settings(derandomize=True, max_examples=30, deadline=None)
    @given(
        calib=st.lists(st.sampled_from(["amos_0069", "amos_0070", "amos_0072"]),
                       min_size=0, max_size=3),
        gate=st.lists(st.sampled_from(["amos_0001", "amos_0004", "s0045"]),
                      min_size=0, max_size=3),
    )
    def test_calib_gate_disjoint_property(self, calib: list[str], gate: list[str]) -> None:
        """calib 与 gate 不相交时通过、相交时 LeakError（V4：calib ∩ gate = ∅）。"""
        if set(calib) & set(gate):
            with pytest.raises(LeakError):
                e1a.assert_calib_disjoint(calib, gate)
        else:
            e1a.assert_calib_disjoint(calib, gate)

    @settings(derandomize=True, max_examples=30, deadline=None)
    @given(
        dice=st.lists(
            st.floats(min_value=0.0, max_value=1.0, allow_nan=False),
            min_size=0, max_size=15,
        ),
        min_support=st.integers(min_value=1, max_value=10),
    )
    def test_reliability_unknown_or_unit_interval(self, dice: list[float],
                                                  min_support: int) -> None:
        """reliability_score 要么 unknown（n<min_support）要么 ∈ [0,1]——
        不被补成 0 或 1（§1.6 第 1 项）。"""
        scores = e1a.reliability_from_calib_dice(
            {"cls": dice}, min_support=min_support
        )
        r = scores["cls"]["reliability_score"]
        if len(dice) < min_support:
            assert r == "unknown"
            assert scores["cls"]["n"] == len(dice)
        else:
            assert 0.0 <= r <= 1.0

    # §4#9 补：manifest 哈希确定性（build_manifest 输出，非仅 case_ids_hash）
    @settings(derandomize=True, max_examples=25, deadline=None)
    @given(
        agreement_vals=st.lists(
            st.floats(min_value=0.0, max_value=1.0, allow_nan=False),
            min_size=3,
            max_size=3,
        ),
    )
    def test_manifest_hash_deterministic_property(self, agreement_vals: list[float]) -> None:
        """任意 agreement 取值：同一输入两次 build → manifest_sha256 相同；
        任一 agreement 改动 → 哈希变；weights 值 ∈ [0,1] 或 "unknown"。"""
        base = {
            "schema_version": "1",
            "teacher_id": "totalsegmentator",
            "task": "total",
            "modality": "ct",
            "sequence": "n/a",
            "train_case_ids": ["c0", "c1", "c2"],
            "calib_case_ids": ["amos_0069"],
            "gate_case_ids": ["amos_0001"],
            "reliability": {
                cls: {"reliability_score": 0.9, "n": 25, "method": "m", "source_hash": "h"}
                for cls in D15
            },
            "agreement": {
                cid: {cls: agreement_vals[i] for cls in D15}
                for i, cid in enumerate(["c0", "c1", "c2"])
            },
            "min_support": 10,
            "weight_floor": 0.1,
            "rule_config": {
                "min_support": 10,
                "weight_floor": 0.1,
                "empty_class_rule": "empty_empty_eq_1",
            },
            "registry_version": "v1",
            "s0_checkpoint": "/tmp/s0.pth",
            "s0_checkpoint_sha256": "deadbeef",
        }
        m1 = e1a.build_manifest(dict(base))
        m2 = e1a.build_manifest(dict(base))
        assert m1["manifest_sha256"] == m2["manifest_sha256"]
        for per_case in m1["weights"].values():
            for w in per_case.values():
                assert w == "unknown" or 0.0 <= w <= 1.0
        # 改动一个 agreement → 哈希变（内容敏感）
        changed = json.loads(json.dumps(base))
        changed["agreement"]["c0"]["liver"] = (agreement_vals[0] + 0.5) % 1.0
        if changed["agreement"]["c0"]["liver"] != base["agreement"]["c0"]["liver"]:
            assert e1a.build_manifest(changed)["manifest_sha256"] != m1["manifest_sha256"]
