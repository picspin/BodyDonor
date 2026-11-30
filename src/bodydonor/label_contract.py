"""Item 2a：修正标签契约三区记录（M7-INSTITUTION-ADAPTATION §3.4）。

一次 submit-nni 提交成功 ≠ 全器官已审核为真值。三区记录把"医生看过/改过
哪里"与"医生没看过哪里"分开，供 §4.1 偏好对构造与 §3.2 缓存条目（2b）
校验使用；训练时未审核区域不得当作真值（§3.4 执行点③，helper 在此、
训练器接线在 §4）。

三区定义域口径：**定义域 = 基线 mask 前景 ∪ 修正前景**（全器官体素，
DOMAIN_KEY 常量）。三区互斥、完备：

- 替换区域（LABEL_REPLACE）：corr>0 的体素——本次提交写为目标标签的区域，
  来源 = 医生修正笔触/交互提示（prompts 已在 provenance.prompts 全量记录）。
- 可删除区域（LABEL_DELETABLE）：医生删除意图掩码 ∩ 定义域，且不与替换区
  重叠（替换区优先）。删除意图 = 请求可选的 deletionMask 掩码文件（独立
  输入/存储形态，落盘 + provenance 留痕）；**无删除意图时显式记为空**
  （provenance.deletionIntent="empty"），与"无记录"（deletionIntent
  缺失/None）区分——不得只靠"没画就等于删了"。
- 未审核区域（LABEL_UNREVIEWED）：定义域 − 替换 − 可删除。训练不得当真值。

合并逻辑不改（app.py `arr[corr_arr > 0] = target_label` 只覆盖正区域）；
删除意图只作记录，不改变合并产物。
"""

from __future__ import annotations

from typing import Any

import numpy as np

DOMAIN_KEY = "baseline_fg ∪ correction_fg"
LABEL_REPLACE = 1
LABEL_DELETABLE = 2
LABEL_UNREVIEWED = 3


def partition_regions(
    baseline_fg: np.ndarray,
    corr_fg: np.ndarray,
    deletion_fg: np.ndarray | None,
) -> dict[str, np.ndarray]:
    """三区记录：{domain, replace, deletable, unreviewed}（bool 数组，同形）。

    - 定义域 = 基线前景 ∪ 修正前景；替换 = corr>0 ∩ 定义域；可删除 =
      删除意图 ∩ 定义域 − 替换（替换区优先，两两不重叠）；未审核 =
      定义域 − 替换 − 可删除。
    - deletion_fg=None（无删除意图）→ 可删除区显式为全 False 空数组，
      不等于"无记录"。
    - 删除意图落在定义域外（无前景处）不计入（非假阳性删除）。
    """
    domain = np.asarray(baseline_fg, dtype=bool) | np.asarray(corr_fg, dtype=bool)
    replace = np.asarray(corr_fg, dtype=bool) & domain
    deletable = np.zeros(domain.shape, dtype=bool)
    if deletion_fg is not None:
        deletable = np.asarray(deletion_fg, dtype=bool) & domain & ~replace
    unreviewed = domain & ~replace & ~deletable
    return {
        "domain": domain,
        "replace": replace,
        "deletable": deletable,
        "unreviewed": unreviewed,
    }


def assert_partition(regions: dict[str, np.ndarray]) -> None:
    """三区记录守卫：四键齐全 + 互斥 + 完备（并集 = 定义域）。"""
    for key in ("domain", "replace", "deletable", "unreviewed"):
        if key not in regions:
            raise ValueError(f"三区记录缺失：{key}")
    domain = np.asarray(regions["domain"], dtype=bool)
    replace = np.asarray(regions["replace"], dtype=bool)
    deletable = np.asarray(regions["deletable"], dtype=bool)
    unreviewed = np.asarray(regions["unreviewed"], dtype=bool)
    if (
        (replace & deletable).any()
        or (replace & unreviewed).any()
        or (deletable & unreviewed).any()
    ):
        raise ValueError("三区记录重叠：replace/deletable/unreviewed 须两两不交")
    union = replace | deletable | unreviewed
    if not np.array_equal(union, domain):
        raise ValueError("三区记录不完备：并集 ≠ 定义域")


def reviewed_mask(regions: dict[str, np.ndarray]) -> np.ndarray:
    """已审核区域掩码：替换区 + 可删除区 = 1，未审核区 = 0（uint8，同形）。

    只提供 helper，不接训练器（§3.4 执行点③训练时接线不在本轮）。
    """
    m = (
        np.asarray(regions["replace"], dtype=bool) | np.asarray(regions["deletable"], dtype=bool)
    ).astype(np.uint8)
    return m


def label_contract_record(
    regions: dict[str, np.ndarray],
    deletion_intent: str,
    deletion_source: str | None,
) -> dict[str, Any]:
    """provenance.labelContract 记录形态（存 MaskVersion.provenance）。

    deletion_intent: "recorded"（有删除意图掩码）| "empty"（无删除意图，
    显式记录，非缺记录）。deletion_source: 删除掩码 storage key 或 None。
    counts 为三区 + 定义域的体素计数（int，JSON 可序列化）。
    """
    assert_partition(regions)
    return {
        "domain": DOMAIN_KEY,
        "deletionIntent": deletion_intent,
        "deletionSource": deletion_source,
        "counts": {
            "domain": int(regions["domain"].sum()),
            "replace": int(regions["replace"].sum()),
            "deletable": int(regions["deletable"].sum()),
            "unreviewed": int(regions["unreviewed"].sum()),
        },
    }


class CacheEntryError(ValueError):
    """缓存条目校验失败（§3.2）：缺失三区记录等，拒绝入缓存并带原因。"""


# §3.2 执行点②预留接线点：缓存写入路径（持久缓存表/触发，不在本轮）调用
# validate_cache_entry，抛 CacheEntryError 即拒绝入缓存（原因指明缺哪项）。
# 预期条目形态：{"provenance": <MaskVersion.provenance（含 labelContract：
# 四键 + counts + reviewedMaskKey，app.py submit-nni 写入）>,
# "input_refs": <影像引用/版本/哈希>}。
_LABEL_CONTRACT_KEYS = ("domain", "deletionIntent", "deletionSource", "counts")
_COUNT_KEYS = ("domain", "replace", "deletable", "unreviewed")


def validate_cache_entry(entry: dict[str, Any]) -> bool:
    """校验缓存条目（§3.2 执行点②）：三区记录齐全，缺失即拒绝并带原因。

    - provenance.labelContract 须齐全（四键 + counts 四键 + reviewedMaskKey）；
    - input_refs 须在场（§3.2 存什么：影像引用 + 输入版本与哈希）。
    通过返回 True；不通过 raise CacheEntryError（消息指明缺哪一项）。
    """
    provenance = entry.get("provenance") if isinstance(entry, dict) else None
    if not isinstance(provenance, dict):
        raise CacheEntryError("缓存条目缺失 provenance：拒绝入缓存")
    lc = provenance.get("labelContract")
    if not isinstance(lc, dict):
        raise CacheEntryError("缓存条目缺失 provenance.labelContract（三区记录）：拒绝入缓存")
    missing = [k for k in _LABEL_CONTRACT_KEYS if k not in lc]
    if missing:
        raise CacheEntryError(f"缓存条目 labelContract 缺失：{missing}：拒绝入缓存")
    counts = lc.get("counts")
    if not isinstance(counts, dict):
        raise CacheEntryError(
            f"缓存条目 labelContract.counts 须为 dict（null/缺键同拒）：{type(counts).__name__}"
        )
    missing_counts = [k for k in _COUNT_KEYS if k not in counts]
    if missing_counts:
        raise CacheEntryError(
            f"缓存条目 labelContract.counts 缺失：{missing_counts}：拒绝入缓存"
        )
    if not lc.get("reviewedMaskKey"):
        raise CacheEntryError(
            "缓存条目缺失 labelContract.reviewedMaskKey（已审核区域掩码 key）：拒绝入缓存"
        )
    if not entry.get("input_refs"):
        raise CacheEntryError("缓存条目缺失 input_refs（影像引用/版本/哈希）：拒绝入缓存")
    return True
