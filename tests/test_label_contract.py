"""Item 2a：修正标签契约三区记录测试（label_contract.py）。

三区定义域口径（§3.4）：定义域 = 基线 mask 前景 ∪ 修正前景（全器官体素）。
- 替换区域 = corr>0（本次写为目标标签的体素）。
- 可删除区域 = 医生删除意图掩码 ∩ 定义域，且不与替换区重叠；无删除意图时
  显式记为空（deletion_fg=None → 空数组，与"无记录"不混同——记录形态本身
  区分：deletion_fg=None 记 none_recorded）。
- 未审核区域 = 定义域 − 替换 − 可删除。
三区互斥完备：并集 = 定义域，两两不交。已审核区域 = 替换 ∪ 可删除。
"""

from __future__ import annotations

import numpy as np
import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from bodydonor.label_contract import (
    DOMAIN_KEY,
    LABEL_DELETABLE,
    LABEL_REPLACE,
    LABEL_UNREVIEWED,
    CacheEntryError,
    assert_partition,
    label_contract_record,
    partition_regions,
    reviewed_mask,
    validate_cache_entry,
)


def _cube(shape: tuple[int, int, int], box: tuple[int, int, int, int, int, int]):
    a = np.zeros(shape, dtype=np.uint8)
    x0, x1, y0, y1, z0, z1 = box
    a[x0:x1, y0:y1, z0:z1] = 1
    return a


SHAPE = (8, 8, 8)
BASE = _cube(SHAPE, (1, 5, 1, 5, 1, 5)).astype(bool)  # 64
CORR = _cube(SHAPE, (0, 2, 0, 2, 0, 2)).astype(bool)  # 8，与 BASE 不交


class TestPartitionRegions:
    def test_three_regions_complete_and_disjoint(self) -> None:
        r = partition_regions(BASE, CORR, None)
        domain = r["domain"]
        assert int(domain.sum()) == 71  # 64 + 8 − 1（(1,1,1) 重叠）
        assert int(r["replace"].sum()) == 8
        assert int(r["deletable"].sum()) == 0  # 无删除意图 → 显式空
        assert int(r["unreviewed"].sum()) == 63
        assert_partition(r)  # 不 raise

    def test_deletable_region_recorded(self) -> None:
        # 医生删除意图：基线前景内一块假阳性（3:5,3:5,3:5）= 8 体素
        dele = _cube(SHAPE, (3, 5, 3, 5, 3, 5)).astype(bool)
        r = partition_regions(BASE, CORR, dele)
        assert int(r["deletable"].sum()) == 8
        assert int(r["unreviewed"].sum()) == 55  # 71 − 8 替换 − 8 删除
        assert_partition(r)

    def test_deletable_never_overlaps_replace(self) -> None:
        # 删除意图落在修正体素上 → 替换区优先，可删除区不与之重叠
        dele = CORR.copy()
        r = partition_regions(BASE, CORR, dele)
        assert int(r["deletable"].sum()) == 0
        assert not (r["replace"] & r["deletable"]).any()

    def test_deletion_outside_domain_dropped(self) -> None:
        # 删除意图画在定义域外（无前景处）→ 不计入三区（非假阳性删除）
        dele = _cube(SHAPE, (6, 8, 6, 8, 6, 8)).astype(bool)
        r = partition_regions(BASE, CORR, dele)
        assert int(r["deletable"].sum()) == 0

    def test_missing_region_record_raises(self) -> None:
        r = partition_regions(BASE, CORR, None)
        bad = dict(r)
        bad.pop("unreviewed")  # 三区记录缺失
        with pytest.raises(ValueError, match="unreviewed"):
            assert_partition(bad)

    def test_incomplete_partition_raises(self) -> None:
        r = partition_regions(BASE, CORR, None)
        bad = dict(r)
        bad["unreviewed"] = r["unreviewed"].copy()
        bad["unreviewed"][4, 4, 4] = False  # 并集 < 定义域（该体素在未审核区）
        with pytest.raises(ValueError, match="完备"):
            assert_partition(bad)

    def test_overlapping_regions_raise(self) -> None:
        r = partition_regions(BASE, CORR, None)
        bad = dict(r)
        bad["deletable"] = r["replace"].copy()  # 两区重叠
        with pytest.raises(ValueError, match="重叠"):
            assert_partition(bad)


class TestReviewedMask:
    def test_reviewed_is_replace_plus_deletable(self) -> None:
        dele = _cube(SHAPE, (3, 5, 3, 5, 3, 5)).astype(bool)
        r = partition_regions(BASE, CORR, dele)
        m = reviewed_mask(r)
        assert m.shape == SHAPE
        assert m.dtype == np.uint8
        assert set(np.unique(m)) <= {0, 1}
        assert int(m.sum()) == 16  # 8 替换 + 8 可删除
        assert int(m[CORR].sum()) == 8  # 替换区已审核
        assert int(m[_cube(SHAPE, (3, 5, 3, 5, 3, 5)).astype(bool)].sum()) == 8
        # 未审核区为 0（训练不得当真值的区域）
        unrev = r["unreviewed"]
        assert int(m[unrev].sum()) == 0

    def test_no_deletion_intent(self) -> None:
        r = partition_regions(BASE, CORR, None)
        m = reviewed_mask(r)
        assert int(m.sum()) == 8  # 只有替换区已审核


class TestPartitionProperties:
    """Hypothesis 属性：随机 mask 组合下三区互斥 + 并集 = 定义域。"""

    @settings(derandomize=True, max_examples=50, deadline=None)
    @given(
        bx0=st.integers(0, 4),
        bx1=st.integers(4, 8),
        cx0=st.integers(0, 4),
        cx1=st.integers(4, 8),
        dx0=st.integers(0, 4),
        dx1=st.integers(4, 8),
        has_deletion=st.booleans(),
    )
    def test_partition_complete_and_disjoint(
        self, bx0, bx1, cx0, cx1, dx0, dx1, has_deletion
    ) -> None:
        shape = (8, 8, 8)
        base = _cube(shape, (bx0, bx1, bx0, bx1, bx0, bx1)).astype(bool)
        corr = _cube(shape, (cx0, cx1, cx0, cx1, cx0, cx1)).astype(bool)
        dele = _cube(shape, (dx0, dx1, dx0, dx1, dx0, dx1)).astype(bool) if has_deletion else None
        r = partition_regions(base, corr, dele)
        domain = base | corr
        # 完备：三区并集 = 定义域
        union = r["replace"] | r["deletable"] | r["unreviewed"]
        assert np.array_equal(union, domain)
        # 互斥：两两交集为空
        assert not (r["replace"] & r["deletable"]).any()
        assert not (r["replace"] & r["unreviewed"]).any()
        assert not (r["deletable"] & r["unreviewed"]).any()
        # 替换区恒 = corr>0 ∩ 定义域
        assert np.array_equal(r["replace"], corr & domain)
        assert_partition(r)

    @settings(derandomize=True, max_examples=20, deadline=None)
    @given(
        bx0=st.integers(0, 4),
        bx1=st.integers(4, 8),
        cx0=st.integers(0, 4),
        cx1=st.integers(4, 8),
    )
    def test_reviewed_mask_complement_of_unreviewed_in_domain(
        self, bx0, bx1, cx0, cx1
    ) -> None:
        shape = (8, 8, 8)
        base = _cube(shape, (bx0, bx1, bx0, bx1, bx0, bx1)).astype(bool)
        corr = _cube(shape, (cx0, cx1, cx0, cx1, cx0, cx1)).astype(bool)
        r = partition_regions(base, corr, None)
        m = reviewed_mask(r)
        # 已审核 1 区 = 定义域 − 未审核区
        assert np.array_equal(m.astype(bool), (base | corr) & ~r["unreviewed"])
        assert int(m[r["unreviewed"]].sum()) == 0


def test_domain_key_constant() -> None:
    assert DOMAIN_KEY == "baseline_fg ∪ correction_fg"
    assert {LABEL_REPLACE, LABEL_DELETABLE, LABEL_UNREVIEWED} == {1, 2, 3}


class TestCacheEntryValidation:
    """Item 2b：§3.2 缓存条目校验——三区记录缺失的条目拒绝入缓存并带原因。

    缓存条目 = provenance（含 labelContract）+ input_refs（§3.2 存什么：
    影像引用 + 输入版本与哈希）。校验只看条目自洽性；持久缓存表与
    阈值触发不在本轮。
    """

    def _entry(self, **overrides):
        """合法缓存条目（labelContract 来自 label_contract_record，非手拼）。"""
        r = partition_regions(BASE, CORR, None)
        lc = label_contract_record(r, "empty", None)
        lc["reviewedMaskKey"] = "s/nninteractive-correction/reviewed_mask.nii.gz"
        provenance = {"labelContract": lc}
        input_refs = {"study_uid": "1.2.3", "series_uid": "1.2.4", "sop_uids": ["1.2.5"]}
        entry = {"provenance": provenance, "input_refs": input_refs}
        entry.update(overrides)
        return entry

    def test_valid_entry_passes(self) -> None:
        result = validate_cache_entry(self._entry())
        assert result is True

    def test_missing_label_contract_rejected_with_reason(self) -> None:
        entry = self._entry()
        entry["provenance"].pop("labelContract")  # 旧提交无三区记录
        with pytest.raises(CacheEntryError, match="labelContract"):
            validate_cache_entry(entry)

    def test_missing_reviewed_mask_key_rejected(self) -> None:
        entry = self._entry()
        entry["provenance"]["labelContract"].pop("reviewedMaskKey")
        with pytest.raises(CacheEntryError, match="reviewedMaskKey"):
            validate_cache_entry(entry)

    def test_missing_input_refs_rejected(self) -> None:
        entry = self._entry()
        entry.pop("input_refs")
        with pytest.raises(CacheEntryError, match="input_refs"):
            validate_cache_entry(entry)

    def test_partial_label_contract_rejected(self) -> None:
        # 三区记录不完整（counts 缺键 / deletionIntent 缺失）同样拒绝
        entry = self._entry()
        entry["provenance"]["labelContract"].pop("counts")
        with pytest.raises(CacheEntryError, match="counts"):
            validate_cache_entry(entry)
        entry2 = self._entry()
        entry2["provenance"]["labelContract"].pop("deletionIntent")
        with pytest.raises(CacheEntryError, match="deletionIntent"):
            validate_cache_entry(entry2)

    def test_counts_none_rejected_as_cache_entry_error(self) -> None:
        # nit a：counts=None（JSON null）报 CacheEntryError，不抛 TypeError
        entry = self._entry()
        entry["provenance"]["labelContract"]["counts"] = None
        with pytest.raises(CacheEntryError, match="counts"):
            validate_cache_entry(entry)

    def test_rejected_reason_message_names_field(self) -> None:
        entry = self._entry()
        entry["provenance"].pop("labelContract")
        try:
            validate_cache_entry(entry)
        except CacheEntryError as e:
            assert "labelContract" in str(e)
        else:
            pytest.fail("未拒绝")
