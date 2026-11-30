"""DICOMweb 拉取客户端（M7 Item 3a，设计稿 §1.2）。

只读拉取：QIDO-RS 查询（Study/Series 级）+ WADO-RS 取回（单 series 全层）。
原始像素进会话临时目录（不落 storage/DB）；断点续取不重复下载已取回分片，
续取后校验 SOP UID 清单 + 逐层哈希与首次一致。

协议：DICOMweb 标准（QIDO/WADO-RS）。超时/重试由 httpx 客户端承担。
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from pathlib import Path

import httpx

# 超时与重试（拉取客户端默认；超时按网络边界保守取值）
DEFAULT_TIMEOUT_S = 30.0
DEFAULT_RETRIES = 2
RETRY_BACKOFF_S = 0.5


class DicomwebError(Exception):
    """DICOMweb 拉取失败（网络/HTTP 错误/续取内容不一致）。"""


class DicomwebResumeMismatchError(DicomwebError):
    """断点续取后内容校验失败（SOP UID 清单或逐层哈希与首次拉取不一致）。"""


@dataclass
class SeriesRef:
    """拉取目标引用：study/series UID + DICOMweb base URL。"""

    base_url: str
    study_uid: str
    series_uid: str


@dataclass
class FetchedInstance:
    """单层取回产物：SOP UID + 文件字节 + sha256。"""

    sop_instance_uid: str
    data: bytes
    sha256: str


@dataclass
class FetchResult:
    """一次 series 拉取的产物：逐层实例 + 汇总清单哈希。"""

    series_uid: str
    instances: list[FetchedInstance] = field(default_factory=list)

    @property
    def sop_uids(self) -> list[str]:
        return [i.sop_instance_uid for i in self.instances]

    def manifest(self) -> dict[str, str]:
        """{sop_instance_uid: sha256}（断点续取一致性校验依据）。"""
        return {i.sop_instance_uid: i.sha256 for i in self.instances}


def _hash(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


class DicomwebClient:
    """DICOMweb 只读客户端（QIDO-RS 查询 + WADO-RS 取回）。

    transport 测试注入用（httpx.MockTransport）；生产传 base_url。
    """

    def __init__(
        self,
        base_url: str,
        *,
        transport: httpx.BaseTransport | None = None,
        timeout_s: float = DEFAULT_TIMEOUT_S,
        retries: int = DEFAULT_RETRIES,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.timeout_s = timeout_s
        self.retries = retries
        self._client = httpx.Client(
            base_url=self.base_url,
            transport=transport,
            timeout=timeout_s,
        )

    def close(self) -> None:
        self._client.close()

    def _request(self, path: str, *, headers: dict[str, str] | None = None) -> httpx.Response:
        """GET 带重试：超时/连接错误/5xx 重试，重试耗尽 raise DicomwebError。"""
        import time

        last: Exception | None = None
        for attempt in range(self.retries + 1):
            try:
                r = self._client.get(path, headers=headers)
                if r.status_code >= 500:
                    raise DicomwebError(f"HTTP {r.status_code}: {path}")
                r.raise_for_status()
                return r
            except (httpx.TimeoutException, httpx.TransportError, DicomwebError) as e:
                last = e
                if attempt < self.retries:
                    time.sleep(RETRY_BACKOFF_S * (attempt + 1))
        raise DicomwebError(f"拉取失败（重试 {self.retries} 次后）：{path}: {last}") from last

    # -- QIDO-RS ------------------------------------------------------------

    def find_studies(self, params: dict[str, str] | None = None) -> list[dict]:
        """QIDO-RS Study 级查询：/studies（DICOM JSON）。"""
        r = self._request(
            "/studies",
            headers={"Accept": "application/dicom+json"},
        )
        return r.json() if r.content else []

    def find_series(self, study_uid: str) -> list[dict]:
        """QIDO-RS Series 级查询：/studies/{study}/series。"""
        r = self._request(
            f"/studies/{study_uid}/series",
            headers={"Accept": "application/dicom+json"},
        )
        return r.json() if r.content else []

    # -- WADO-RS ------------------------------------------------------------

    def fetch_series(
        self,
        ref: SeriesRef,
        dest_dir: Path,
        *,
        resume: bool = False,
        first_manifest: dict[str, str] | None = None,
    ) -> FetchResult:
        """WADO-RS 取回单 series 全层，逐层落 dest_dir（会话临时目录）。

        - QIDO 取 SOP UID 清单 → WADO 逐层取回（application/dicom）；
        - resume=True：已落盘且哈希与 first_manifest 一致的层跳过（断点续取）；
        - 续取完成后校验 SOP UID 清单 + 逐层哈希与 first_manifest 一致，
          不一致 raise DicomwebResumeMismatchError（§1.6 第 4 条同一纪律）。
        """
        dest_dir = Path(dest_dir)
        dest_dir.mkdir(parents=True, exist_ok=True)

        # QIDO：本 series 的实例清单（SOP UID）
        r = self._request(
            f"/studies/{ref.study_uid}/series/{ref.series_uid}/instances",
            headers={"Accept": "application/dicom+json"},
        )
        instances_meta = r.json() if r.content else []
        # (0008,0018) SOPInstanceUID；QIDO 值为 list[str]
        sop_uids = [
            str((m.get("00080018", {}).get("Value") or [""])[0]) for m in instances_meta
        ]
        if not sop_uids:
            raise DicomwebError(f"series {ref.series_uid} 实例清单为空（QIDO）")

        # 断点续取：已落盘且与 first_manifest 哈希一致的分片跳过
        prior: dict[str, FetchedInstance] = {}
        if resume and first_manifest is not None:
            for uid in sop_uids:
                p = dest_dir / f"{uid}.dcm"
                if p.exists():
                    data = p.read_bytes()
                    h = _hash(data)
                    expected = first_manifest.get(uid)
                    if expected is not None and h == expected:
                        prior[uid] = FetchedInstance(uid, data, h)
                    else:
                        # 已有分片与首次拉取不一致 → 重下该分片
                        p.unlink(missing_ok=True)

        fetched = dict(prior)
        for uid in sop_uids:
            if uid in fetched:
                continue
            r = self._request(
                f"/studies/{ref.study_uid}/series/{ref.series_uid}/instances/{uid}",
                headers={"Accept": "application/dicom"},
            )
            data = r.content
            inst = FetchedInstance(uid, data, _hash(data))
            (dest_dir / f"{uid}.dcm").write_bytes(data)
            fetched[uid] = inst

        result = FetchResult(series_uid=ref.series_uid, instances=[fetched[u] for u in sop_uids])

        # 续取后校验：SOP UID 清单 + 逐层哈希与首次一致
        if first_manifest is not None:
            new_manifest = result.manifest()
            if set(new_manifest) != set(first_manifest) or any(
                h != first_manifest[u] for u, h in new_manifest.items()
            ):
                raise DicomwebResumeMismatchError(
                    f"断点续取内容不一致：series {ref.series_uid}"
                    f"（SOP UID 清单或逐层哈希与首次拉取不匹配）"
                )
        return result
