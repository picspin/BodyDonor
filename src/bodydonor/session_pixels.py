"""会话级临时目录生命周期（M7 Item 3a，设计稿 §1.3）。

像素不落库的执行定义：原始 DICOM 像素进会话临时目录（不进 storage、不进 DB）；
会话结束删除像素（临时目录已空可验证）；DICOM 头元数据经现有 ingest →
source_instances 持久化路径保留（头字段不是像素）。

临时目录根：~/data/BodyDonor/tmp（原生盘，与 zip 流式解压同根，env 可覆盖）。
"""

from __future__ import annotations

import shutil
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .config import OnPremLimits
from .dicomweb_client import DicomwebClient, SeriesRef
from .ingest import DicomwebRef, IngestError

# 会话临时目录根（原生盘；与 ingest._zip_tmp_dir 同根）
SESSION_TMP_ENV = "BODYDONOR_ZIP_TMP_DIR"
DEFAULT_SESSION_TMP_DIR = Path.home() / "data" / "BodyDonor" / "tmp"


def _session_tmp_dir() -> Path:
    env = __import__("os").environ.get(SESSION_TMP_ENV)
    return Path(env) if env else DEFAULT_SESSION_TMP_DIR


def check_ingest_allowed(kind: str, limits: OnPremLimits) -> bool:
    """OnPremLimits.ingest 清单接线（设计稿 §1.2 新增点 ④）。

    清单外的 ingest 通道拒绝并带原因（IngestError）。
    """
    if kind in limits.ingest:
        return True
    raise IngestError(
        f"ingest 通道 {kind!r} 不在 on_prem.ingest 清单内"
        f"（允许：{limits.ingest}）——config 扩容后才可启用"
    )


@dataclass
class DicomwebSession:
    """一个拉取会话：refs + 临时目录 + 客户端。会话结束删除像素。

    会话内：fetch_series 逐层落临时目录；ingest_series 从临时目录走现有
    ingest()（DicomwebRef 分支）。会话后：临时目录删除（像素不落库）；
    DICOM 头元数据经 ingest → source_instances → commit 落库保留。
    """

    tmp_root: Path
    pixel_dir: Path = field(init=False)
    refs: list[SeriesRef] = field(default_factory=list)
    client: DicomwebClient | None = None
    ended: bool = False

    def __post_init__(self) -> None:
        self.tmp_root = Path(self.tmp_root)
        self.pixel_dir = self.tmp_root / "pixels"
        self.pixel_dir.mkdir(parents=True, exist_ok=True)

    def fetch_series(
        self, ref: SeriesRef, *, resume: bool = False, first_manifest: dict[str, str] | None = None
    ) -> Any:
        """WADO-RS 取回单 series 全层进会话临时目录。"""
        if self.ended:
            raise IngestError(f"会话已结束（pixels 已删），series {ref.series_uid} 须重新拉取")
        if self.client is None:
            self.client = DicomwebClient(ref.base_url)
        self.refs.append(ref)
        return self.client.fetch_series(
            ref,
            self.pixel_dir / ref.series_uid,
            resume=resume,
            first_manifest=first_manifest,
        )

    def ingest_series(self, ref: SeriesRef | None = None) -> Any:
        """会话临时目录 → 现有 ingest()（DicomwebRef 分支，下游全部复用）。"""
        if self.ended:
            raise IngestError("会话已结束（像素已删除），不得再 ingest（须重新拉取）")
        from .ingest import ingest  # 局部导入避免与本模块命名冲突

        target = ref or (self.refs[-1] if self.refs else None)
        if target is None:
            raise IngestError("会话内无已拉取 series")
        # DicomwebRef 附带 _pixel_dir：ingest 分派到该临时目录
        dref = DicomwebRef(
            base_url=target.base_url,
            study_uid=target.study_uid,
            series_uid=target.series_uid,
        )
        object.__setattr__(dref, "_pixel_dir", self.pixel_dir / target.series_uid)
        return ingest(dref)

    def end_session(self) -> None:
        """会话结束：删除临时目录（像素不落库；临时目录已空可验证）。幂等。"""
        if self.ended:
            return
        if self.tmp_root.exists():
            shutil.rmtree(self.tmp_root)
        self.ended = True
        if self.client is not None:
            self.client.close()
            self.client = None


def new_session(tmp_root: Path | None = None) -> DicomwebSession:
    """新建会话：tmp_root/pixels（原生盘），会话结束整树删除。"""
    root = Path(tmp_root) if tmp_root else _session_tmp_dir() / f"session-{uuid.uuid4().hex[:12]}"
    return DicomwebSession(tmp_root=root)
