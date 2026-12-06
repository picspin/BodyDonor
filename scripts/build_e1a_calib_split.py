#!/usr/bin/env python3
"""e1a calib 集构建（M7-NEXT-PLAN §1.3 D5）：AMOS22 CT 未进 train/gate 的公开病例。

calib 来源（用户已定 D5：优先补未进 train/gate 的公开 CT 病例，20–30 例启动）：

- 本地公开 CT 已全部用尽：AMOS22 CT 子集 40 例（25 训练 + 15 gate）+ CT-Lite
  25 例（10 训练 + 15 gate），无剩余。
- 下载源：Zenodo AMOS22（record 7262581，CC BY 4.0，24.23 GB zip）。API 端点
  支持范围请求（206 实测；record 页面无 Accept-Ranges 头，n1 的 rz_amos.py 同
  路径已走通）。本脚本用 **zip 范围提取**只抓需要的 case，不全量下载（24 GB
  全量在 1 MB/s 单流下 >6h，不必要）。
- 类别映射：AMOS labelsTr 官方 1-15 编码 = Dataset501 的 15 类
  （DISTILL_CLASSES / AMOS_LABEL_MAP 同源），零映射成本；GT 是人工标注
  （独立于 TS 教师，非 TS 派生——可靠性估计不被同源偏置污染）。
- 患者排重：AMOS22 每 case 一患者（case_id 即患者标识），calib 集内无重复；
  与 train/gate 的排重由三集两两不相交断言保证（check_leak +
  check_derived_source，写进 calib_split.json）。
- 冻结：calib_split.json 含 case 列表、来源、哈希（case_ids_hash 同格式）、
  三集不相交断言结果；manifest 引用其 case_ids_hash。

用法：
    .venv/bin/python scripts/build_e1a_calib_split.py --list            # 列出可取 CT case
    .venv/bin/python scripts/build_e1a_calib_split.py --n 25            # 取前 N 个未用 CT case
    .venv/bin/python scripts/build_e1a_calib_split.py --n 25 --freeze   # 下载 + 冻结
"""

from __future__ import annotations

import argparse
import io
import json
import re
import sys
import time
import zipfile
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT / "src"))

from bodydonor.distill_data import DISTILL_CLASSES  # noqa: E402
from bodydonor.holdout import case_ids_hash  # noqa: E402

# Zenodo AMOS22（24.23 GB zip，API 端点支持 Range；record 页面端点不支持）
ZENODO_URL = "https://zenodo.org/api/records/7262581/files/amos22.zip/content"
# 本地 n1 已落盘的 zip 成员清单（rz_amos.py 产出的 _zip_inventory.json 同源格式）
INVENTORY_PATH = Path.home() / "data/BodyDonor/downloads/n1/amos22_mri/_zip_inventory.json"
OUT_ROOT = Path.home() / "data/BodyDonor/calib/amos22_ct"
SPLIT_PATH = PROJECT_ROOT / "eval" / "e1a_calib_split.json"
FETCH_CHUNK = 1 << 20  # 范围提取按 1 MiB member 流式读


def _inventory_entries() -> list[tuple[str, int, int]]:
    """_zip_inventory.json -> [(name, file_size, compress_size)]。"""
    doc = json.loads(INVENTORY_PATH.read_text(encoding="utf-8"))
    return [(e[0], int(e[1]), int(e[2])) for e in doc]


def available_ct_cases() -> dict[str, dict[str, int]]:
    """zip 里可取的 CT case（id ≤ 500，AMOS22 CT 段）with imagesTr+labelsTr 成员。

    返回 {case_id: {image: file_size, label: file_size}}（成员 offset 在
    inventory 无——rz_amos.py 只存 size；实际抓取走实时 zip 流，见 _fetch_case）。
    """
    inv = _inventory_entries()
    out: dict[str, dict[str, int]] = {}
    img_re = re.compile(r"^amos22/imagesTr/amos_(\d+)\.nii\.gz$")
    lab_re = re.compile(r"^amos22/labelsTr/amos_(\d+)\.nii\.gz$")
    imgs: dict[str, int] = {}
    labs: dict[str, int] = {}
    for name, fsize, _csize in inv:
        m = img_re.match(name)
        if m and int(m.group(1)) <= 500:
            imgs[f"amos_{m.group(1)}"] = fsize
            continue
        m = lab_re.match(name)
        if m and int(m.group(1)) <= 500:
            labs[f"amos_{m.group(1)}"] = fsize
    for cid in sorted(set(imgs) & set(labs)):
        out[cid] = {"image": imgs[cid], "label": labs[cid]}
    return out


def used_case_ids() -> set[str]:
    """train 池 + gate 的全部 case_id（排重基准，两处同源）。"""
    from bodydonor.distill_data import build_train_pool
    from bodydonor.holdout import load_holdout

    ids = {c.case_id for c in build_train_pool()}
    ids |= {e.case_id for e in load_holdout()}
    return ids


def _fetch_member(url: str, filename_re: str, want_size: int) -> bytes:
    """zip 范围流式提取单 member（raw deflate/gzip，CRC 校验后返回原始字节）。

    方法（n1 rz_amos.py 同路径，实测走通）：zipfile.ZipFile 包一个实现
    seek/read 的流对象，Range 请求按需拉字节；成员解压校验交给 zipfile。
    本函数直接用 Range 拉完整 member 字节流（inventory 无 central directory
    offset——用实时流式 ZipFile 打开远端 zip 后按名读成员）。
    """
    class _RemoteZipStream(io.RawIOBase):
        def __init__(self) -> None:
            self.n = int(_head(url)["Content-Length"])
            self.p = 0

        def seekable(self) -> bool:
            return True

        def readable(self) -> bool:
            return True

        def tell(self) -> int:
            return self.p

        def seek(self, offset: int, whence: int = 0) -> int:
            if whence == 0:
                self.p = offset
            elif whence == 1:
                self.p += offset
            else:
                self.p = self.n + offset
            return self.p

        def readinto(self, b) -> int:  # type: ignore[no-untyped-def]
            k = min(len(b), self.n - self.p)
            if k <= 0:
                return 0
            data = _range(url, self.p, self.p + k - 1)
            b[: len(data)] = data
            self.p += len(data)
            return len(data)

    pat = re.compile(filename_re)
    stream = _RemoteZipStream()
    with zipfile.ZipFile(io.BufferedReader(stream, buffer_size=FETCH_CHUNK)) as zf:
        for info in zf.infolist():
            if pat.match(info.filename) and info.file_size == want_size:
                with zf.open(info) as f:
                    return f.read()
    raise RuntimeError(f"zip 成员未找到（size={want_size}）：{filename_re}")


def _head(url: str):
    """HEAD 请求（返回 headers Message，大小写不敏感取值）。"""
    import urllib.request

    req = urllib.request.Request(url, method="HEAD")
    with urllib.request.urlopen(req, timeout=30) as r:
        return r.headers


def _range(url: str, start: int, end: int, retries: int = 4) -> bytes:
    """Range 抓取 [start, end]（含）；不齐重试，不猜结果（dl_ct_lite 同语义）。

    IncompleteRead 是 http.client.HTTPException 子类（非 OSError）：实测
    1 MiB 块抓取中被截断（1028760/1048576），不接住会让整个 freeze 中途死。
    """
    import http.client
    import urllib.request

    expect = end - start + 1
    last_err: Exception | None = None
    for _attempt in range(retries + 1):
        req = urllib.request.Request(url, headers={"Range": f"bytes={start}-{end}"})
        try:
            with urllib.request.urlopen(req, timeout=120) as r:
                data = r.read()
            if len(data) == expect:
                return data
            last_err = RuntimeError(f"Range 长度不符 [{start},{end}]：got {len(data)}")
        except (OSError, http.client.HTTPException) as e:
            last_err = e
        time.sleep(3)
    raise RuntimeError(f"Range 抓取失败 [{start},{end}]：{last_err}")


def download_case(url: str, case_id: str, sizes: dict[str, int], out_dir: Path) -> None:
    """下载一个 CT case 的 image + label 到 calib/amos22_ct/{case_id}/。"""
    case_dir = out_dir / case_id
    case_dir.mkdir(parents=True, exist_ok=True)
    img_out = case_dir / f"{case_id}.nii.gz"
    lab_out = case_dir / "labelsTr.nii.gz"
    if img_out.exists() and lab_out.exists():
        return
    if not img_out.exists():
        data = _fetch_member(url, rf"^amos22/imagesTr/{case_id}\.nii\.gz$", sizes["image"])
        _atomic_write(img_out, data)
    if not lab_out.exists():
        data = _fetch_member(
            url, rf"^amos22/labelsTr/{case_id}\.nii\.gz$", sizes["label"]
        )
        _atomic_write(lab_out, data)


def _atomic_write(path: Path, data: bytes) -> None:
    tmp = path.with_suffix(path.suffix + ".part")
    tmp.write_bytes(data)
    tmp.replace(path)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--list", action="store_true", help="列出可取 CT case 后退出")
    ap.add_argument("--n", type=int, default=25, help="取前 N 个未用 CT case（默认 25）")
    ap.add_argument("--freeze", action="store_true", help="下载并冻结 calib_split.json")
    args = ap.parse_args()

    avail = available_ct_cases()
    used = used_case_ids()
    unused = [c for c in sorted(avail) if c not in used]
    print(f"[e1a-calib] zip 内 CT case {len(avail)} 个，未进 train/gate {len(unused)} 个")

    if args.list:
        for cid in unused:
            print(f"{cid}\timage={avail[cid]['image']}\tlabel={avail[cid]['label']}")
        return 0

    selected = unused[: args.n]
    if len(selected) < 20:
        print(f"[e1a-calib] 未用 CT case 不足 20（{len(selected)} 个），停下不冻结")
        return 1

    if args.freeze:
        for cid in selected:
            print(f"[e1a-calib] {cid} 下载中（image {avail[cid]['image']/1e6:.1f}MB + label）")
            download_case(ZENODO_URL, cid, avail[cid], OUT_ROOT)
        from bodydonor.distill_data import build_train_pool

        train_ids = sorted(c.case_id for c in build_train_pool())
        # 三集两两不相交断言（冻结前强制）：train∩gate 用 check_leak（只传
        # train 池——used_case_ids() 是 train∪gate，直接传会让断言假阳性）
        from bodydonor import e1a_weighting as e1a
        from bodydonor.holdout import check_leak, load_holdout

        gate_ids = [e.case_id for e in load_holdout()]
        check_leak(train_ids, holdout_case_ids=gate_ids)
        e1a.assert_calib_disjoint(selected, gate_ids)
        e1a.assert_calib_disjoint(selected, train_ids)
        doc = {
            "dataset": "amos22_ct",
            "source": "Zenodo record 7262581 amos22.zip（CC BY 4.0，Range 提取）",
            "license": "CC BY 4.0（AMOS22）",
            "label_encoding": {
                str(v): k for k, v in sorted(DISTILL_CLASSES.items())
            },
            "label_encoding_note": (
                "AMOS labelsTr 官方 1-15 编码 = Dataset501 的 15 类"
                "（DISTILL_CLASSES / evaluate_holdout.AMOS_LABEL_MAP 同源）；"
                "GT 是人工标注（独立于 TS 教师，非 TS 派生）"
            ),
            "patient_dedup": (
                "AMOS22 每 case 一患者（case_id 即患者标识）；calib 集内无重复；"
                "与 train/gate 排重由三集两两不相交断言保证"
            ),
            "case_ids": selected,
            "n_cases": len(selected),
            "calib_case_ids_hash": case_ids_hash(selected),
            "train_case_ids_hash": case_ids_hash(train_ids),
            "gate_case_ids_hash": case_ids_hash(gate_ids),
            "disjointness": {
                "calib_vs_gate": "empty（check_derived_source 断言通过）",
                "calib_vs_train": "empty（e1a.assert_calib_disjoint 断言通过）",
                "train_vs_gate": "empty（check_leak 断言通过）",
            },
            "download_dir": str(OUT_ROOT),
        }
        SPLIT_PATH.write_text(
            json.dumps(doc, ensure_ascii=False, indent=1), encoding="utf-8"
        )
        print(f"[e1a-calib] 冻结 {len(selected)} 例 -> {SPLIT_PATH}")
        print(f"[e1a-calib] calib_case_ids_hash={doc['calib_case_ids_hash']}")
        return 0

    print("[e1a-calib] 未加 --freeze，只列出将选择的 case：", selected)
    return 0


if __name__ == "__main__":
    sys.exit(main())
