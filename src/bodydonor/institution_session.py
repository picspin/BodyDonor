"""院内直连接入层：会话影像读取契约（§1.6）+ 部署边界核查（§1.5）。

会话契约（§1.6 五项）：
1. 会话内读取：read_series_files / read_series_image 以 series_id 读会话
   临时目录影像（不绕过契约直读 storage 的院内影像路径）。
2. 会话过期：过期后读取 raise SessionExpiredError（"会话已过期"，不静默
   返回空影像）；过期事件写入审计记录（audit_events，DecisionTrace 形态）。
3. 重新打开：新会话 fetch_series 重新拉取（不复用已删临时目录）；重新拉取后
   重新走 §1.4 几何校验（不沿用上一次会话的校验结论）。
4. 会话内重拉：refetch_series 校验内容一致性（SOP UID 清单 + 逐层哈希与首次
   拉取比对），不一致即拒收并记录原因（DicomwebResumeMismatchError）。
5. 修正读取兜底：read_series_image 在会话影像不可读时硬报错，不降级为
   空影像/旧 mask 继续。

部署边界（§1.5）：BodyDonor 推理服务 + 临时目录 + 训练器 + 持久 mask/元数据
四者同在院内边界内；任一处落在边界外即拒绝启动（不默认放行）。mock 环境下
边界即本地工作区。真实院内部署核查待 §9 Q10 信息，另议。

会话内重拉的几何校验（Item 4 接线）：fetch/refetch 后对会话 DICOM 走
§1.4 三项校验（geometry_check）+ record_geometry_trace，失配拒收。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .config import OnPremLimits
from .dicomweb_client import DicomwebClient, SeriesRef
from .ingest import DicomwebRef, IngestError
from .session_pixels import check_ingest_allowed


class SessionExpiredError(IngestError):
    """会话已过期（像素已删）：读取返回明确错误，不静默返回空影像。"""


# ---------------------------------------------------------------------------
# §1.5 部署边界核查
# ---------------------------------------------------------------------------


@dataclass
class BoundaryResult:
    """边界核查结果：passed + 未在边界内的组件清单。"""

    passed: bool
    reasons: list[str] = field(default_factory=list)
    details: dict[str, Any] = field(default_factory=dict)


def deployment_boundary_root(settings: Any, workspace: Path) -> Path:
    """部署边界根：mock 环境即本地工作区（显式传入 workspace）。

    真实院内部署核查待 §9 Q10 信息（连接/认证/网络/授权），另议。
    """
    return Path(workspace)


def check_deployment_boundary(
    settings: Any,
    *,
    inference_dir: Path,
    tmp_dir: Path,
    trainer_dir: Path,
    storage_dir: Path,
    workspace: Path | None = None,
) -> BoundaryResult:
    """§1.5：四项组件均在边界内才放行（否则拒绝启动，不默认放行）。

    workspace：显式边界工作区（mock=本地工作区）；缺省从 settings 解析
    （resolved_data_dir，即院内部署的数据目录）。
    """
    root = deployment_boundary_root(
        settings, workspace=workspace or _boundary_workspace(settings)
    )
    components = {
        "inference": Path(inference_dir),
        "tmp": Path(tmp_dir),
        "trainer": Path(trainer_dir),
        "storage": Path(storage_dir),
    }
    reasons: list[str] = []
    for name, p in components.items():
        try:
            p.resolve().relative_to(root.resolve())
        except ValueError:
            reasons.append(f"{name} 目录 {p} 不在部署边界内（边界根：{root}）")
    return BoundaryResult(
        passed=not reasons,
        reasons=reasons,
        details={"boundary_root": str(root), "components_checked": len(components)},
    )


def _boundary_workspace(settings: Any) -> Path:
    """边界工作区：resolved_data_dir（院内部署的数据目录）或当前工作目录。"""
    data_dir = getattr(settings, "data_dir", None)
    if data_dir is not None:
        return Path(data_dir)
    resolved = getattr(settings, "resolved_data_dir", None)
    if resolved is not None:
        return Path(resolved)
    return Path.cwd()


def ensure_deployment_boundary(settings: Any, **components: Path) -> None:
    """启动核查（§1.5）：任一组件在边界外即 raise（拒绝启动）。"""
    res = check_deployment_boundary(settings, **components)
    if not res.passed:
        raise IngestError(
            "部署边界核查失败（§1.5）：" + "；".join(res.reasons) + "——拒绝启动"
        )


# ---------------------------------------------------------------------------
# 会话（§1.6 五项 + Item 4 几何接线）
# ---------------------------------------------------------------------------


class InstitutionSession:
    """院内直连接入层的一个拉取会话（§1.6 契约载体）。

    持有 allowlist（OnPremLimits.ingest）：fetch_series/ingest_series 入口
    先校验（生产接线，清单外的 ingest 值在生产路径上被拒绝）。
    """

    def __init__(
        self,
        *,
        base_url: str,
        tmp_root: Path,
        limits: OnPremLimits | None = None,
    ) -> None:
        self.base_url = base_url
        self.limits = limits or OnPremLimits()
        self.tmp_root = Path(tmp_root)
        self.pixel_dir = self.tmp_root / "pixels"
        self.pixel_dir.mkdir(parents=True, exist_ok=True)
        self.client: DicomwebClient | None = None
        self.ended = False
        self._manifests: dict[str, dict[str, str]] = {}
        self._geometry: dict[str, dict[str, Any]] = {}
        self._audit: list[dict[str, Any]] = []
        # 启动核查（§1.5）：四项均在边界内（mock=本地工作区=tmp_root）
        ensure_deployment_boundary(
            _session_settings(self),
            inference_dir=self.tmp_root,
            tmp_dir=self.tmp_root,
            trainer_dir=self.tmp_root,
            storage_dir=self.tmp_root,
            workspace=self.tmp_root,
        )

    # -- §1.2/§1.6 ④：拉取 + 重拉（allowlist 生产接线） ----------------------

    def _check_allowed(self) -> None:
        check_ingest_allowed("dicomweb", self.limits)

    def _client_for(self, ref: SeriesRef) -> DicomwebClient:
        # 客户端按 ref.base_url 对齐：会话内换端点（如重拉指向同 PACS 的另一 base）时
        # 重建客户端，不沿用旧端点连接
        if self.client is None or self.client.base_url != ref.base_url.rstrip("/"):
            if self.client is not None:
                self.client.close()
            self.client = DicomwebClient(ref.base_url)
        return self.client

    def fetch_series(self, ref: SeriesRef) -> Any:
        """拉取单 series 全层进会话临时目录（入口先校验 allowlist）。"""
        self._check_allowed()
        if self.ended:
            raise SessionExpiredError(
                f"会话已过期（pixels 已删），series {ref.series_uid} 须重新拉取"
                "（新会话重新 fetch，不复用已删除的临时目录内容）"
            )
        result = self._client_for(ref).fetch_series(
            ref, self.pixel_dir / ref.series_uid
        )
        self._manifests[ref.series_uid] = result.manifest()
        # Item 4 接线：拉取后走 §1.4 几何校验（失配拒收）
        self.run_geometry_checks(ref.series_uid)
        return result

    def refetch_series(self, ref: SeriesRef) -> Any:
        """§1.6 ④：会话内重拉（内容一致性校验）。

        全量重新下载（不走断点续取的跳过路径——已落盘分片与首次一致时 resume
        会跳过，重新拉取须覆盖重下以取证服务端内容变化）；SOP UID 清单 +
        逐层哈希与首次拉取比对，不一致即拒收并记录原因。
        """
        self._check_allowed()
        if self.ended:
            raise SessionExpiredError(f"会话已过期，series {ref.series_uid} 须重新拉取")
        first = self._manifests.get(ref.series_uid)
        if first is None:
            raise IngestError(
                f"series {ref.series_uid} 无首次拉取记录（重拉一致性校验无依据）"
            )
        try:
            result = self._client_for(ref).fetch_series(
                ref,
                self.pixel_dir / ref.series_uid,
                resume=False,
                first_manifest=first,
            )
        except Exception as e:
            self._audit.append(
                {
                    "event": "refetch_mismatch",
                    "series_uid": ref.series_uid,
                    "reason": str(e),
                }
            )
            raise
        self._manifests[ref.series_uid] = result.manifest()
        self.run_geometry_checks(ref.series_uid)
        return result

    # -- §1.6 ①：会话内读取 ---------------------------------------------------

    def read_series_files(self, series_uid: str) -> list[Path]:
        """会话内读取：series_id -> 会话临时目录内 DICOM 文件（契约接口）。"""
        self._require_alive()
        d = self.pixel_dir / series_uid
        if not d.exists():
            raise IngestError(f"会话内无 series {series_uid} 的影像（未拉取或已清空）")
        return sorted(d.glob("*.dcm"))

    def read_series_image(self, series_uid: str) -> list[Path]:
        """§1.6 ⑤：submit-nni 后续修正读取的兜底入口。

        会话影像不可读时硬报错（SessionExpiredError），不降级为空影像/旧 mask。
        """
        return self.read_series_files(series_uid)

    def store_series_baseline_mask(self, series_uid: str, payload: bytes) -> Path:
        """会话持有基线 mask（§1.6 ⑤ 接线，R1 主任务）：写会话临时目录。

        落处 = {tmp_root}/masks/{series_uid}/baseline_mask.nii.gz（不落 storage
        ——§1.3 像素不落库同一纪律；end_session 同树删除）。基线 mask 由上游
        教师推理产物提供（会话内直通，不落持久层）。
        """
        self._require_alive()
        d = self.tmp_root / "masks" / series_uid
        d.mkdir(parents=True, exist_ok=True)
        p = d / "baseline_mask.nii.gz"
        p.write_bytes(payload)
        return p

    def read_series_baseline_mask(self, series_uid: str) -> Path:
        """§1.6 ⑤：submit-nni 会话路径读基线 mask（契约接口）。

        会话过期/未存基线 mask 硬报错（不降级为空 mask/旧 mask 继续）。
        """
        self._require_alive()
        p = self.tmp_root / "masks" / series_uid / "baseline_mask.nii.gz"
        if not p.exists():
            raise IngestError(
                f"会话内无 series {series_uid} 的基线 mask（未存或已清空）："
                "先跑教师基线推理再提交修正"
            )
        return p

    def _require_alive(self) -> None:
        if self.ended:
            raise SessionExpiredError(
                "会话已过期（pixels 已删除），原影像不可再读；"
                "同一 series 须重新打开会话重新拉取（§1.6 ③）"
            )

    # -- §1.6 ②：过期 + 审计 ---------------------------------------------------

    def audit_events(self) -> list[dict[str, Any]]:
        """审计记录（DecisionTrace 形态：event/series_uid/timestamp）。"""
        return list(self._audit)

    # -- §1.6 ③：会话结束（过期） ----------------------------------------------

    def end_session(self) -> None:
        """会话结束：删除临时目录（像素不落库），标记过期。幂等。"""
        if self.ended:
            return
        self._audit.append({"event": "session_expired", "series_uid": None})
        import shutil

        if self.tmp_root.exists():
            shutil.rmtree(self.tmp_root)
        self.ended = True
        if self.client is not None:
            self.client.close()
            self.client = None

    # -- Item 4 接线：§1.4 几何校验 --------------------------------------------

    def last_manifest(self, series_uid: str) -> dict[str, str]:
        """首次拉取的 {sop_instance_uid: sha256}（重拉一致性校验依据）。"""
        return dict(self._manifests.get(series_uid, {}))

    def last_geometry_result(self, series_uid: str) -> Any:
        """最近一次几何校验结果（GeomCheckResult 或 None）。"""
        entry = self._geometry.get(series_uid)
        return entry.get("result") if entry else None

    def run_geometry_checks(self, series_uid: str) -> dict[str, Any] | None:
        """§1.4 三项校验 + record_geometry_trace（geometry_check 阶段）。

        会话 DICOM -> ingest（source_instances）-> 三项校验；失配拒收
        （passed=False + trace skip_reason）。trace 依赖 DB（mask_version_id
        非空列），会话阶段先构造 trace 对象记录校验结论（不落库——落库发生在
        commit 后的 pipeline 阶段）。

        转换层（会话内直通，不落 storage）：会话 DICOM -> NIfTI 由 nibabel 直接
        构造（体素 (row, col, k)，k = entries 帧序 = 法向降序；affine 取
        geometry_check._expected_affine 的同一重建）。不走 sitk 写盘——ITK 的
        LPS→RAS 写盘约定会面内转置体素数组，与 DICOM pixel_array 失配（CHAOS
        转置教训的同一形态）；nibabel 直构保证数组与 affine 同源一致。
        reorient_ras 结论照常写报告（RAS+ 已满足时为"无需重排"）。
        """
        import numpy as np
        import pydicom
        from nibabel import Nifti1Image

        from .geometry_check import (
            _expected_affine,
            check_affine_vs_dicom,
            check_geometry_correspondence,
            check_pixel_sampling,
        )
        from .ingest import ingest
        from .nifti_geom import reorient_ras
        from .qc_trace import record_geometry_trace

        files = self.read_series_files(series_uid)
        if not files:
            return None
        # source_instances：ingest() 的 dicomweb 分支（allowlist 校验同源）
        # P2-5：只扫描目标 series 目录，并按 series_uid 精确选择报告条目。
        dref = DicomwebRef(
            base_url=self.base_url, study_uid="", series_uid=series_uid,
            pixel_dir=self.pixel_dir / series_uid,
        )
        report = ingest(dref, limits=None)
        if not report.series:
            self._geometry[series_uid] = {
                "result": None,
                "passed": False,
                "trace_recorded": False,
                "reasons": ["ingest 无 series（deid/读取失败）"],
            }
            return self._geometry[series_uid]
        entry = next((s for s in report.series if s.series_id == series_uid), None)
        if entry is None:
            self._geometry[series_uid] = {
                "result": None,
                "passed": False,
                "trace_recorded": False,
                "reasons": [f"ingest 报告无 series {series_uid} 的条目"],
            }
            return self._geometry[series_uid]
        inst = entry.source_instances
        if not inst or not (inst.get("instances") or []):
            self._geometry[series_uid] = {
                "result": None,
                "passed": False,
                "trace_recorded": False,
                "reasons": ["source_instances_json 缺失，无法重建期望 affine"],
            }
            return self._geometry[series_uid]

        # 转换层：entries 帧序（法向降序）→ 体素 (row, col, k)；affine = 同源重建
        uid2ds = {str(d.SOPInstanceUID): d for d in (pydicom.dcmread(str(f)) for f in files)}
        by_uid = {e["sop_instance_uid"]: uid2ds[e["sop_instance_uid"]] for e in inst["instances"]}
        slices = [by_uid[e["sop_instance_uid"]].pixel_array for e in inst["instances"]]
        arr = np.stack(slices).astype(np.int16)  # (k, row, col)——像素抽检入参帧序
        # (col, row, k)：vox[i,j,k]=pixel(row=j,col=i)，配 _expected_affine 的 .T 约定
        arr_vol = np.transpose(arr, (2, 1, 0))
        expected = _expected_affine(inst)
        if expected is None:
            self._geometry[series_uid] = {
                "result": None,
                "passed": False,
                "trace_recorded": False,
                "reasons": ["无有效几何三要素（IOP/IPP/PixelSpacing），无法重建期望 affine"],
            }
            return self._geometry[series_uid]
        nib_img = Nifti1Image(arr_vol, expected)
        _, reorient_desc = reorient_ras(nib_img)
        res_affine = check_affine_vs_dicom(nib_img, inst)
        res_pixel = check_pixel_sampling(nib_img, inst, dicom_pixels=arr)
        res_corr = check_geometry_correspondence(nib_img, inst)
        results = {
            "affine_vs_dicom": res_affine,
            "pixel_sampling": res_pixel,
            "geometry_correspondence": res_corr,
        }
        passed = all(r.passed for r in results.values())
        trace = record_geometry_trace(
            series_id=series_uid,
            mask_version_id="pending-commit",
            results=results,
            modality=entry.modality,
        )
        self._geometry[series_uid] = {
            "result": res_corr if not passed else res_affine,
            "results": results,
            "passed": passed,
            "trace": trace,
            "trace_recorded": True,
            "reorientation": reorient_desc,
            "reasons": [
                f"{name}: {r.reasons[0]}"
                for name, r in results.items()
                if not r.passed
            ],
        }
        if not passed:
            reasons = self._geometry[series_uid]["reasons"]
            raise IngestError(
                f"几何校验拒收 series {series_uid}（§1.4）：" + "；".join(reasons)
            )
        return self._geometry[series_uid]

    # -- §1.6 ①：ingest（下游复用现有 ingest，DicomwebRef 分支） ----------------

    def ingest_series(self, ref: SeriesRef | None = None) -> Any:
        """会话临时目录 -> 现有 ingest()（allowlist 生产接线）。"""
        self._check_allowed()
        if self.ended:
            raise SessionExpiredError(
                "会话已过期（像素已删除），不得再 ingest（须重新拉取）"
            )
        target = ref or SeriesRef(self.base_url, "", "")
        from .ingest import ingest

        dref = DicomwebRef(
            base_url=target.base_url,
            study_uid=target.study_uid,
            series_uid=target.series_uid,
            pixel_dir=self.pixel_dir / target.series_uid,
        )
        return ingest(dref)

    def materialize_series_nifti(self, series_uid: str) -> Path:
        """会话 DICOM → NIfTI（会话临时目录内落盘，交互修正/submit-nni 的
        NIfTI 输入形态）。

        转换与 run_geometry_checks 同一 nibabel 直构（体素 (col, row, k)，
        vox[i,j,k]=pixel(row=j,col=i)，配 _expected_affine 的 .T 约定；
        k = entries 帧序法向降序；affine = _expected_affine 同源重建）——不走
        sitk 写盘（ITK LPS→RAS 约定会面内转置，CHAOS 教训同一形态）。落处 =
        {tmp_root}/nifti/{series_uid}/image.nii.gz（不落 storage，§1.3 像素不
        落库同一纪律；end_session 同树删除）。须先 run_geometry_checks 校验通过
        （几何失配的 series 不给下游 NIfTI）。
        """
        import numpy as np
        import pydicom
        from nibabel import Nifti1Image

        from .geometry_check import _expected_affine
        from .ingest import ingest

        geom = self._geometry.get(series_uid)
        if not geom or not geom.get("passed"):
            raise IngestError(
                f"series {series_uid} 几何校验未通过（§1.4）：不得给下游 NIfTI"
                "（先 run_geometry_checks 校验）"
            )
        files = self.read_series_files(series_uid)
        if not files:
            raise IngestError(f"会话内无 series {series_uid} 的影像")
        # P2-5：只扫描目标 series 目录，并按 series_uid 精确选择报告条目。
        dref = DicomwebRef(
            base_url=self.base_url, study_uid="", series_uid=series_uid,
            pixel_dir=self.pixel_dir / series_uid,
        )
        report = ingest(dref, limits=None)
        entry = next((s for s in report.series if s.series_id == series_uid), None)
        if entry is None or not entry.source_instances:
            raise IngestError(f"series {series_uid} ingest 无实例（deid/读取失败）")
        inst = entry.source_instances
        uid2ds = {str(d.SOPInstanceUID): d for d in (pydicom.dcmread(str(f)) for f in files)}
        # P1-3：逐层应用 modality scaling（RescaleSlope/Intercept），不强制 int16。
        from pydicom.pixels import apply_modality_lut

        slices = [
            apply_modality_lut(
                uid2ds[e["sop_instance_uid"]].pixel_array,
                uid2ds[e["sop_instance_uid"]],
            )
            for e in inst["instances"]
        ]
        arr = np.stack([np.asarray(s, dtype=np.float64) for s in slices])
        if np.all(arr == np.round(arr)):
            arr_i = arr.astype(np.int64)
            if arr_i.min() >= -32768 and arr_i.max() <= 32767:
                arr = arr_i.astype(np.int16)
            else:
                arr = arr_i.astype(np.int32)
        else:
            arr = arr.astype(np.float32)
        # (col, row, k)：vox[i,j,k]=pixel(row=j,col=i)，配 _expected_affine 的 .T 约定
        arr_vol = np.transpose(arr, (2, 1, 0))
        expected = _expected_affine(inst)
        if expected is None:
            raise IngestError(f"series {series_uid} 无有效几何三要素，无法重建 affine")
        out_dir = self.tmp_root / "nifti" / series_uid
        out_dir.mkdir(parents=True, exist_ok=True)
        out_path = out_dir / "image.nii.gz"
        Nifti1Image(arr_vol, expected).to_filename(str(out_path))
        return out_path


def _session_settings(sess: InstitutionSession) -> Any:
    """会话的边界核查 settings 形参（mock=本地工作区，边界即默认数据目录）。"""

    class _S:
        data_dir = None

        @property
        def resolved_data_dir(self) -> Path:
            return sess.tmp_root

    return _S()


def new_institution_session(
    *,
    base_url: str,
    tmp_root: Path | None = None,
    limits: OnPremLimits | None = None,
) -> InstitutionSession:
    """新建院内接入会话（§1.6 契约载体）。"""
    root = Path(tmp_root) if tmp_root else _default_tmp_root()
    return InstitutionSession(base_url=base_url, tmp_root=root, limits=limits)


def _default_tmp_root() -> Path:
    import os

    env = os.environ.get("BODYDONOR_ZIP_TMP_DIR")
    base = Path(env) if env else Path.home() / "data" / "BodyDonor" / "tmp"
    import uuid

    return base / f"institution-{uuid.uuid4().hex[:12]}"


__all__ = [
    "BoundaryResult",
    "InstitutionSession",
    "SessionExpiredError",
    "check_deployment_boundary",
    "deployment_boundary_root",
    "ensure_deployment_boundary",
    "new_institution_session",
]
