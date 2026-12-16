#!/usr/bin/env python3
"""M7-e1c 扩评估集阶段②：按冻结名单下载 AMOS22 CT 并做完整性校验（不推理）。

    ~/work/BodyDonor/.venv/bin/python eval/e1c_expand_download.py download [--workers 4]
    ~/work/BodyDonor/.venv/bin/python eval/e1c_expand_download.py integrity

名单 = eval/e1c_expand_inventory.json 的 clean_case_ids（218 例），不增删不替换。
来源 = Zenodo 7262581 amos22.zip，Range 按成员提取（scripts/build_e1a_calib_split.py 同路径）。
写：~/data/BodyDonor/e1c_expanded_eval/{images,labels}/amos_XXXX.nii.gz、
    该目录下 download_log.txt / download_result.json；
    integrity 写 eval/e1c_expanded_integrity.json。
幂等：本地文件 CRC32 与 zip 中央目录一致则跳过。每例至多 3 次尝试，失败记入清单不替换。
"""

from __future__ import annotations

import argparse
import collections
import csv
import hashlib
import io
import json
import sys
import threading
import time
import zipfile
import zlib
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import nibabel as nib
import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from build_e1a_calib_split import ZENODO_URL, _head, _range  # noqa: E402

D = Path.home() / "data/BodyDonor"
OUT = D / "e1c_expanded_eval"
INV = ROOT / "eval/e1c_expand_inventory.json"
META = D / "amos22_meta/labeled_data_meta_0000_0599.csv"
INTEGRITY = ROOT / "eval/e1c_expanded_integrity.json"
MAX_ATTEMPTS = 3
BUF = 16 << 20  # 16 MiB 一次 Range，减少请求数
_log_lock = threading.Lock()


def case_ids() -> list[str]:
    ids = json.loads(INV.read_text(encoding="utf-8"))["clean_case_ids"]
    assert len(ids) == 218 == len(set(ids)), len(ids)
    return ids


def log(msg: str) -> None:
    line = f"{time.strftime('%H:%M:%S')} {msg}"
    with _log_lock, (OUT / "download_log.txt").open("a", encoding="utf-8") as f:
        f.write(line + "\n")
    print(line, flush=True)


class _Remote(io.RawIOBase):
    def __init__(self, n: int) -> None:
        self.n, self.p = n, 0

    def seekable(self) -> bool:
        return True

    def readable(self) -> bool:
        return True

    def tell(self) -> int:
        return self.p

    def seek(self, off: int, whence: int = 0) -> int:
        self.p = {0: off, 1: self.p + off, 2: self.n + off}[whence]
        return self.p

    def readinto(self, b) -> int:  # type: ignore[no-untyped-def]
        k = min(len(b), self.n - self.p)
        if k <= 0:
            return 0
        data = _range(ZENODO_URL, self.p, self.p + k - 1)
        b[: len(data)] = data
        self.p += len(data)
        return len(data)


def open_zip(n: int) -> zipfile.ZipFile:
    return zipfile.ZipFile(io.BufferedReader(_Remote(n), buffer_size=BUF))


def crc32(p: Path) -> int:
    c = 0
    with p.open("rb") as f:
        while chunk := f.read(1 << 22):
            c = zlib.crc32(chunk, c)
    return c


def members(zf: zipfile.ZipFile, cid: str) -> dict[str, zipfile.ZipInfo]:
    """{'image': info, 'label': info}；Tr/Va 各自成对，两边都有或都缺则报错。"""
    out = {}
    for kind, dirs in (("image", ("imagesTr", "imagesVa")), ("label", ("labelsTr", "labelsVa"))):
        hits = [i for d in dirs for i in zf.infolist() if i.filename == f"amos22/{d}/{cid}.nii.gz"]
        assert len(hits) == 1, (cid, kind, [h.filename for h in hits])
        out[kind] = hits[0]
    return out


def fetch_case(zf: zipfile.ZipFile, cid: str) -> dict:
    mem = members(zf, cid)
    rec = {"case_id": cid, "split": mem["label"].filename.split("/")[1][-2:], "attempts": 0}
    for attempt in range(1, MAX_ATTEMPTS + 1):
        rec["attempts"] = attempt
        try:
            for kind, info in mem.items():
                dst = OUT / f"{kind}s" / f"{cid}.nii.gz"
                if dst.exists() and dst.stat().st_size == info.file_size and crc32(dst) == info.CRC:
                    rec[f"{kind}_status"] = "skipped_verified"
                    continue
                tmp = dst.with_suffix(".gz.part")
                with zf.open(info) as src, tmp.open("wb") as f:  # zipfile 读完校验 CRC
                    while chunk := src.read(1 << 22):
                        f.write(chunk)
                assert tmp.stat().st_size == info.file_size
                tmp.replace(dst)
                rec[f"{kind}_status"] = "downloaded"
            rec["ok"] = True
            return rec
        except Exception as e:  # noqa: BLE001 — 有界重试，失败如实记录
            rec["last_error"] = f"{type(e).__name__}: {e}"
            log(f"{cid} attempt {attempt} failed: {rec['last_error']}")
            for kind in mem:
                (OUT / f"{kind}s" / f"{cid}.nii.gz.part").unlink(missing_ok=True)
            time.sleep(5 * attempt)
    rec["ok"] = False
    return rec


def download(workers: int) -> int:
    ids = case_ids()
    for sub in ("images", "labels"):
        (OUT / sub).mkdir(parents=True, exist_ok=True)
    for attempt in range(1, MAX_ATTEMPTS + 1):  # HEAD 也有界重试（实测 SSL 读超时整轮死）
        try:
            n = int(_head(ZENODO_URL)["Content-Length"])
            break
        except OSError as e:
            log(f"HEAD attempt {attempt} failed: {type(e).__name__}: {e}")
            if attempt == MAX_ATTEMPTS:
                raise
            time.sleep(30)
    log(f"start: {len(ids)} cases, zip {n} bytes, workers={workers}")
    local = threading.local()

    def job(cid: str) -> dict:
        if not hasattr(local, "zf"):
            local.zf = open_zip(n)  # 每线程一份远端 ZipFile（文件指针不可共享）
        t = time.time()
        rec = fetch_case(local.zf, cid)
        log(
            f"{cid} {'OK' if rec['ok'] else 'FAILED'} {time.time() - t:.0f}s "
            f"{rec.get('image_status')}"
        )
        return rec

    with ThreadPoolExecutor(workers) as ex:
        recs = list(ex.map(job, ids))
    failed = [r["case_id"] for r in recs if not r["ok"]]
    (OUT / "download_result.json").write_text(
        json.dumps(
            {"n": len(recs), "n_ok": len(recs) - len(failed), "failed": failed, "cases": recs},
            ensure_ascii=False,
            indent=1,
        ),
        encoding="utf-8",
    )
    log(f"done: ok={len(recs) - len(failed)} failed={failed}")
    return 1 if failed else 0


def sha256(p: Path) -> str:
    h = hashlib.sha256()
    with p.open("rb") as f:
        while chunk := f.read(1 << 22):
            h.update(chunk)
    return h.hexdigest()


def check_case(cid: str, meta: dict) -> dict:
    img_p, lab_p = OUT / "images" / f"{cid}.nii.gz", OUT / "labels" / f"{cid}.nii.gz"
    r: dict = {
        "case_id": cid,
        "site": meta["Site"],
        "manufacturer": meta["Manufacturer"],
        "sex": meta["Patient's Sex"],
        "anomalies": [],
    }
    if not (img_p.exists() and lab_p.exists()):
        r["anomalies"].append("missing_file")
        return r
    r |= {
        "image_bytes": img_p.stat().st_size,
        "label_bytes": lab_p.stat().st_size,
        "image_sha256": sha256(img_p),
        "label_sha256": sha256(lab_p),
    }
    try:
        img, lab = nib.load(str(img_p)), nib.load(str(lab_p))
        a = np.asarray(img.dataobj)  # 全量解压，确认像素可读
        lv = np.asarray(lab.dataobj)
    except Exception as e:  # noqa: BLE001
        r["anomalies"].append(f"unreadable: {type(e).__name__}: {e}")
        return r
    r |= {
        "image_shape": list(a.shape),
        "label_shape": list(lv.shape),
        "image_spacing": [float(x) for x in img.header.get_zooms()[:3]],
        "label_spacing": [float(x) for x in lab.header.get_zooms()[:3]],
        "image_finite": bool(np.isfinite(a).all()),
        "label_dtype": str(lv.dtype),
    }
    vals = np.unique(lv)
    r["label_values"] = [int(v) if float(v).is_integer() else float(v) for v in vals]
    if a.shape != lv.shape:
        r["anomalies"].append("shape_mismatch")
    if not np.allclose(r["image_spacing"], r["label_spacing"], atol=1e-3):
        r["anomalies"].append("spacing_mismatch")
    if not np.allclose(img.affine, lab.affine, atol=1e-3):
        r["anomalies"].append("affine_mismatch")
    if not r["image_finite"]:
        r["anomalies"].append("image_nonfinite")
    bad = [v for v in r["label_values"] if v not in range(16)]
    if bad:
        r["anomalies"].append(f"label_values_outside_0_15: {bad}")
    r["label_missing_classes"] = [k for k in range(1, 16) if k not in r["label_values"]]
    if not r["label_values"] or r["label_values"] == [0]:
        r["anomalies"].append("label_empty")
    return r


def integrity() -> int:
    ids = case_ids()
    meta = {f"amos_{int(m['amos_id']):04d}": m for m in csv.DictReader(META.open(encoding="utf-8"))}
    dl = json.loads((OUT / "download_result.json").read_text(encoding="utf-8"))
    split = {c["case_id"]: c["split"] for c in dl["cases"]}
    recs = []
    for i, cid in enumerate(ids):
        r = check_case(cid, meta[cid])
        r["split"] = split.get(cid)
        recs.append(r)
        print(f"[{i + 1}/{len(ids)}] {cid} {r['anomalies'] or 'ok'}", flush=True)

    def value_cov(rs: list[dict]) -> dict:
        cnt = collections.Counter(v for r in rs for v in r.get("label_values", []) if v)
        return {
            "n_cases": len(rs),
            "cases_with_value": {str(k): cnt[k] for k in sorted(cnt)},
            "union_values": sorted({v for r in rs for v in r.get("label_values", [])}),
        }

    readable = [r for r in recs if "image_shape" in r]
    out = {
        "n": len(recs),
        "n_ok": sum(not r["anomalies"] for r in recs),
        "download_failed": dl["failed"],
        "anomalous": {r["case_id"]: r["anomalies"] for r in recs if r["anomalies"]},
        "label_value_coverage": {
            "Tr": value_cov([r for r in readable if r["split"] == "Tr"]),
            "Va": value_cov([r for r in readable if r["split"] == "Va"]),
        },
        "note": "标签异常只记录不剔除；剔除按冻结协议停止条件在推理段执行",
        "cases": recs,
    }
    INTEGRITY.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    print(
        json.dumps(
            {
                k: out[k]
                for k in ("n", "n_ok", "download_failed", "anomalous", "label_value_coverage")
            },
            ensure_ascii=False,
            indent=1,
        )
    )
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("mode", choices=["download", "integrity"])
    ap.add_argument("--workers", type=int, default=4)
    a = ap.parse_args()
    return download(a.workers) if a.mode == "download" else integrity()


if __name__ == "__main__":
    raise SystemExit(main())
