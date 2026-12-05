"""M7 Item 3b 测试：会话影像读取契约（§1.6）+ 部署边界核查（§1.5）+ 几何接线。

- 会话契约五项逐项（§1.6 ①–⑤）：会话内读取 / 会话过期 / 重新打开重新拉取 +
  重新几何校验 / 会话内重拉内容一致性 / submit-nni 修正读取兜底；
- 部署边界核查（§1.5）：启动时四项均在边界内，否则拒绝启动；
- 清单外 ingest 值在生产路径上被拒绝（生产接线，非裸函数）；
- 几何校验（Item 4）在 DICOMweb 转换层实际接线（§1.4 三项 + trace）。
"""

from __future__ import annotations

import io
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Any

import pytest

from bodydonor.config import OnPremLimits, Settings
from bodydonor.dicomweb_client import SeriesRef
from bodydonor.ingest import IngestError

N1 = Path.home() / "data/BodyDonor/downloads/n1"
PROBE = N1 / "chaos_dicom_probe/Train_Sets/MR/13/T1DUAL/DICOM_anon/InPhase"


def _chaos_available() -> bool:
    return PROBE.exists() and bool(list(PROBE.glob("*.dcm")))


# ---------------------------------------------------------------------------
# mock DICOMweb 服务（标准库 http.server；真实 CHAOS DICOM 字节）
# ---------------------------------------------------------------------------


def _make_mock_server(datasets: list[Any]) -> tuple[HTTPServer, str]:
    """最小 DICOMweb 桩：QIDO-RS /instances + WADO-RS 单实例字节。"""

    class H(BaseHTTPRequestHandler):
        def log_message(self, *a: Any) -> None:
            pass

        def do_GET(self) -> None:  # noqa: N802
            p = self.path
            if p.endswith("/instances"):
                body = b"[" + b",".join(
                    b'{"00080018":{"Value":["' + str(d.SOPInstanceUID).encode() + b'"]}}'
                    for d in datasets
                ) + b"]"
                self.send_response(200)
                self.send_header("Content-Type", "application/dicom+json")
                self.end_headers()
                self.wfile.write(body)
            elif "/instances/" in p:
                uid = p.rsplit("/", 1)[1]
                d = next(d for d in datasets if str(d.SOPInstanceUID) == uid)
                buf = io.BytesIO()
                d.save_as(buf, enforce_file_format=False)
                self.send_response(200)
                self.send_header("Content-Type", "application/dicom")
                self.end_headers()
                self.wfile.write(buf.getvalue())
            else:
                self.send_response(404)
                self.end_headers()

    srv = HTTPServer(("127.0.0.1", 0), H)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    return srv, f"http://127.0.0.1:{srv.server_port}"


@pytest.fixture
def chaos_mock() -> Any:
    """真实 CHAOS DICOM 灌入 mock 服务（QIDO/WADO-RS）。"""
    if not _chaos_available():
        pytest.skip("本机 CHAOS DICOM 不在")
    import pydicom

    files = sorted(PROBE.glob("*.dcm"))
    datasets = [pydicom.dcmread(str(f)) for f in files]
    srv, base = _make_mock_server(datasets)
    yield {
        "base": base,
        "study_uid": str(datasets[0].StudyInstanceUID),
        "series_uid": str(datasets[0].SeriesInstanceUID),
        "n": len(datasets),
        "datasets": datasets,
    }
    srv.shutdown()


# ---------------------------------------------------------------------------
# §1.6 会话契约五项（S9 冒烟，真实路径）
# ---------------------------------------------------------------------------


class TestSessionContract:
    def test_s9_1_in_session_read(self, chaos_mock, tmp_path: Path) -> None:
        """① 会话内读取：经契约接口以 series_id 读会话临时目录影像成功。"""
        from bodydonor.institution_session import (
            SessionExpiredError,
            new_institution_session,
        )

        m = chaos_mock
        sess = new_institution_session(
            base_url=m["base"],
            tmp_root=tmp_path / "sess",
            limits=OnPremLimits(),
        )
        ref = SeriesRef(m["base"], m["study_uid"], m["series_uid"])
        result = sess.fetch_series(ref)
        assert len(result.instances) == m["n"]
        # 契约读取接口：series_id -> 会话临时目录内 DICOM 文件
        files = sess.read_series_files(m["series_uid"])
        assert len(files) == m["n"]
        assert all(f.exists() for f in files)
        sess.end_session()
        with pytest.raises(SessionExpiredError):
            sess.read_series_files(m["series_uid"])

    def test_s9_2_expired_read_raises_with_trace(self, chaos_mock, tmp_path: Path) -> None:
        """② 会话过期：读取返回明确"会话已过期"错误 + 过期事件写入审计记录。"""
        from bodydonor.institution_session import (
            SessionExpiredError,
            new_institution_session,
        )

        m = chaos_mock
        sess = new_institution_session(
            base_url=m["base"],
            tmp_root=tmp_path / "sess",
            limits=OnPremLimits(),
        )
        ref = SeriesRef(m["base"], m["study_uid"], m["series_uid"])
        sess.fetch_series(ref)
        sess.end_session()
        with pytest.raises(SessionExpiredError) as e:
            sess.read_series_files(m["series_uid"])
        assert "会话已过期" in str(e.value)
        # 过期事件写入审计记录（DecisionTrace 形态）
        events = sess.audit_events()
        assert any(ev.get("event") == "session_expired" for ev in events)

    def test_s9_3_reopen_refetches_and_rechecks_geometry(
        self, chaos_mock, tmp_path: Path
    ) -> None:
        """③ 重新打开：重新拉取（不复用已删临时目录）+ 重新走几何校验。"""
        from bodydonor.institution_session import new_institution_session

        m = chaos_mock
        ref = SeriesRef(m["base"], m["study_uid"], m["series_uid"])
        sess = new_institution_session(
            base_url=m["base"], tmp_root=tmp_path / "sess", limits=OnPremLimits()
        )
        sess.fetch_series(ref)
        first_geom = sess.last_geometry_result(m["series_uid"])
        assert first_geom is not None and first_geom.passed
        n_fetch_1 = len(sess.read_series_files(m["series_uid"]))
        sess.end_session()

        # 重新打开（同 series 新会话）：须重新拉取
        sess2 = new_institution_session(
            base_url=m["base"], tmp_root=tmp_path / "sess2", limits=OnPremLimits()
        )
        sess2.fetch_series(ref)
        files2 = sess2.read_series_files(m["series_uid"])
        assert len(files2) == n_fetch_1
        # 重新拉取后重新走几何校验（新会话有独立校验结论）
        second_geom = sess2.last_geometry_result(m["series_uid"])
        assert second_geom is not None and second_geom.passed
        assert second_geom is not first_geom
        sess2.end_session()

    def test_s9_4_refetch_mismatch_rejected(self, chaos_mock, tmp_path: Path) -> None:
        """④ 会话内重拉：SOP UID 清单 + 逐层哈希与首次比对，不一致即拒收。"""
        from bodydonor.dicomweb_client import DicomwebResumeMismatchError
        from bodydonor.institution_session import new_institution_session

        m = chaos_mock
        ref = SeriesRef(m["base"], m["study_uid"], m["series_uid"])
        sess = new_institution_session(
            base_url=m["base"], tmp_root=tmp_path / "sess", limits=OnPremLimits()
        )
        sess.fetch_series(ref)
        first_manifest = sess.last_manifest(m["series_uid"])
        assert first_manifest
        # 内容被篡改（换一层字节）后重拉
        tampered = list(m["datasets"])
        buf = io.BytesIO()
        tampered[-1].save_as(buf, enforce_file_format=False)
        raw = bytearray(buf.getvalue())
        raw[-1] ^= 0xFF
        tampered[-1] = pydicom_dcmread_bytes(bytes(raw))
        srv2, base2 = _make_mock_server(tampered)
        try:
            ref2 = SeriesRef(base2, m["study_uid"], m["series_uid"])
            with pytest.raises(DicomwebResumeMismatchError):
                sess.refetch_series(ref2)
        finally:
            srv2.shutdown()
        # 拒收原因已记录
        events = sess.audit_events()
        assert any(ev.get("event") == "refetch_mismatch" for ev in events)
        sess.end_session()

    def test_s9_5_submit_nni_fallback_no_degraded_continue(
        self, chaos_mock, tmp_path: Path
    ) -> None:
        """⑤ 修正读取兜底：会话影像不可读时不得降级为空影像/旧 mask 继续。"""
        from bodydonor.institution_session import (
            SessionExpiredError,
            new_institution_session,
        )

        m = chaos_mock
        ref = SeriesRef(m["base"], m["study_uid"], m["series_uid"])
        sess = new_institution_session(
            base_url=m["base"], tmp_root=tmp_path / "sess", limits=OnPremLimits()
        )
        sess.fetch_series(ref)
        sess.end_session()
        # 过期后修正读取（submit-nni 下游走 read_series_image）必须硬报错
        with pytest.raises(SessionExpiredError) as e:
            sess.read_series_image(m["series_uid"])
        assert "会话已过期" in str(e.value)
        # 不得返回空影像
        assert not hasattr(sess, "_degraded_pixels")


def pydicom_dcmread_bytes(data: bytes) -> Any:
    import pydicom

    return pydicom.dcmread(io.BytesIO(data), force=False)


# ---------------------------------------------------------------------------
# §1.5 部署边界核查
# ---------------------------------------------------------------------------


class TestDeploymentBoundary:
    def test_all_inside_boundary_passes(self, tmp_path: Path) -> None:
        """四项均在边界内（边界=显式工作区）→ 核查通过。"""
        from bodydonor.institution_session import check_deployment_boundary

        s = Settings()
        inside = tmp_path / "workspace"
        ok = check_deployment_boundary(
            settings=s,
            inference_dir=inside / "inference",
            tmp_dir=inside / "tmp",
            trainer_dir=inside / "trainer",
            storage_dir=inside / "storage",
            workspace=inside,
        )
        assert ok.passed
        assert ok.details["components_checked"] == 4

    def test_component_outside_boundary_rejected(self, tmp_path: Path) -> None:
        """任一项落在边界外 → 拒绝启动（不默认放行）。"""
        from bodydonor.institution_session import check_deployment_boundary

        s = Settings()
        inside = tmp_path / "workspace"
        outside = Path("/opt/foreign")
        res = check_deployment_boundary(
            settings=s,
            inference_dir=inside / "inference",
            tmp_dir=outside / "tmp",
            trainer_dir=inside / "trainer",
            storage_dir=inside / "storage",
            workspace=inside,
        )
        assert not res.passed
        assert "tmp" in str(res.reasons)

    def test_mock_boundary_is_local_workspace(self, tmp_path: Path) -> None:
        """mock 环境边界即本地工作区（settings 未配置远端 → 本地根）。"""
        from bodydonor.institution_session import deployment_boundary_root

        s = Settings()
        root = deployment_boundary_root(s, workspace=tmp_path)
        assert Path(root).resolve() == tmp_path.resolve()


# ---------------------------------------------------------------------------
# 生产接线：清单外 ingest 值在生产路径上被拒绝（非裸函数）
# ---------------------------------------------------------------------------


class TestIngestListProductionWiring:
    def test_fetch_series_rejects_out_of_list(self, tmp_path: Path) -> None:
        """生产接线①：DicomwebSession.fetch_series 入口校验 allowlist。"""
        from bodydonor.institution_session import new_institution_session

        sess = new_institution_session(
            base_url="http://mock",
            tmp_root=tmp_path / "sess",
            limits=OnPremLimits(ingest=["upload"]),
        )
        ref = SeriesRef("http://mock", "1.2.3", "1.2.4")
        with pytest.raises(IngestError) as e:
            sess.fetch_series(ref)
        assert "dicomweb" in str(e.value)

    def test_ingest_series_rejects_out_of_list(self, tmp_path: Path) -> None:
        """生产接线②：ingest_series 入口校验 allowlist。"""
        from bodydonor.institution_session import new_institution_session

        sess = new_institution_session(
            base_url="http://mock",
            tmp_root=tmp_path / "sess",
            limits=OnPremLimits(ingest=["upload"]),
        )
        with pytest.raises(IngestError):
            sess.ingest_series()

    def test_dicomweb_ref_ingest_rejects_out_of_list(self, tmp_path: Path) -> None:
        """ingest() 的 dicomweb 分支接 allowlist：清单外值在生产路径被拒。"""
        from bodydonor.ingest import DicomwebRef, ingest

        ref = DicomwebRef(
            base_url="http://mock",
            study_uid="1.2.3",
            series_uid="1.2.4",
            pixel_dir=tmp_path / "pixels",
        )
        with pytest.raises(IngestError) as e:
            ingest(ref, limits=OnPremLimits(ingest=["upload"]))
        assert "dicomweb" in str(e.value)


# ---------------------------------------------------------------------------
# 几何校验（Item 4）在 DICOMweb 转换层实际接线（§1.4）
# ---------------------------------------------------------------------------


class TestGeometryWiringInConversion:
    def test_dicomweb_conversion_runs_geometry_checks(
        self, chaos_mock, tmp_path: Path
    ) -> None:
        """S3 转换走 §1.4 校验：三项 + record_geometry_trace，失配拒收。"""
        from bodydonor.institution_session import new_institution_session

        m = chaos_mock
        ref = SeriesRef(m["base"], m["study_uid"], m["series_uid"])
        sess = new_institution_session(
            base_url=m["base"], tmp_root=tmp_path / "sess", limits=OnPremLimits()
        )
        sess.fetch_series(ref)
        geom = sess.run_geometry_checks(m["series_uid"])
        assert geom is not None
        assert geom["passed"] is True
        assert set(geom["results"]) == {
            "affine_vs_dicom",
            "pixel_sampling",
            "geometry_correspondence",
        }
        assert all(r.passed for r in geom["results"].values())
        assert geom["trace_recorded"] is True
        assert geom["trace"].pipeline_stage == "geometry_check"
        sess.end_session()

    def test_dicomweb_conversion_rejects_corrupted_header(
        self, chaos_mock, tmp_path: Path
    ) -> None:
        """几何失配拒收：故意改错一层 IOP 后转换层拒收该 series。"""
        from bodydonor.institution_session import new_institution_session

        m = chaos_mock
        # 头部被篡改的服务端（第一层 IOP 行余弦错）
        bad = [d for d in m["datasets"]]
        bad[0].ImageOrientationPatient = [1.0, 0.0, 0.0, 0.5, 1.0, 0.0]
        srv2, base2 = _make_mock_server(bad)
        try:
            ref = SeriesRef(base2, m["study_uid"], m["series_uid"])
            sess = new_institution_session(
                base_url=base2, tmp_root=tmp_path / "sess", limits=OnPremLimits()
            )
            with pytest.raises(IngestError) as e:
                sess.fetch_series(ref)
            # 拒收原因已记录（§1.4：失配拒收 + 记录原因）
            assert "几何校验拒收" in str(e.value)
            geom = sess._geometry.get(m["series_uid"])
            assert geom is not None and geom["passed"] is False
            assert geom["trace_recorded"] is True
            sess.end_session()
        finally:
            srv2.shutdown()


class TestSessionIntensityScaling:
    """P1-3：会话物化须应用逐层 modality scaling 并保留合适数值类型。"""

    def _scaled_materialize(self, chaos_mock, tmp_path, tag, stored, slope, intercept):
        import copy

        import nibabel as nib
        import numpy as np

        from bodydonor.institution_session import new_institution_session

        base = chaos_mock["datasets"][:3]
        datasets = []
        for ds in base:
            d = copy.deepcopy(ds)
            rows, cols = int(d.Rows), int(d.Columns)
            d.PixelData = np.full((rows, cols), stored, dtype=np.uint16).tobytes()
            d.BitsAllocated = 16
            d.BitsStored = 16
            d.HighBit = 15
            d.PixelRepresentation = 0
            d.SamplesPerPixel = 1
            d.PhotometricInterpretation = "MONOCHROME2"
            d.RescaleSlope = slope
            d.RescaleIntercept = intercept
            datasets.append(d)
        srv, base_url = _make_mock_server(datasets)
        try:
            sess = new_institution_session(
                base_url=base_url,
                tmp_root=tmp_path / f"inst-scale-{tag}",
                limits=OnPremLimits(),
            )
            ref = SeriesRef(base_url, chaos_mock["study_uid"], chaos_mock["series_uid"])
            sess.fetch_series(ref)
            geom = sess.run_geometry_checks(chaos_mock["series_uid"])
            assert geom is not None and geom["passed"] is True
            nifti = sess.materialize_series_nifti(chaos_mock["series_uid"])
            img = nib.load(str(nifti))
            return np.asarray(img.dataobj), img.get_data_dtype()
        finally:
            srv.shutdown()

    def test_rescale_applied_and_dtype_preserved(self, chaos_mock, tmp_path) -> None:
        import numpy as np

        # 评审探针：存值 1000、slope 0.5、intercept -1024 → -524（int16）
        arr, dtype = self._scaled_materialize(chaos_mock, tmp_path, "a", 1000, 0.5, -1024)
        assert set(np.unique(arr)) == {-524}
        assert dtype == np.int16
        # unsigned 超 int16：存值 60000、slope 1 → 60000（int32，不回绕）
        arr, dtype = self._scaled_materialize(chaos_mock, tmp_path, "b", 60000, 1, 0)
        assert set(np.unique(arr)) == {60000}
        assert dtype == np.int32
        # 小数：存值 1001、slope 0.5、intercept -1024 → -523.5（float32）
        arr, dtype = self._scaled_materialize(chaos_mock, tmp_path, "c", 1001, 0.5, -1024)
        assert set(np.unique(arr)) == {-523.5}
        assert dtype == np.float32


class TestSessionMultiSeries:
    """P2-5：同一会话第二个序列不得用第一个序列的元数据。"""

    def _two_series_session(self, chaos_mock, tmp_path):
        import copy

        from bodydonor.institution_session import new_institution_session

        base = chaos_mock["datasets"]
        ds_a = []
        for ds in base[:3]:
            d = copy.deepcopy(ds)
            d.SeriesInstanceUID = "1.2.3.10"
            ds_a.append(d)
        ds_b = []
        for ds in base[3:6]:
            d = copy.deepcopy(ds)
            d.SeriesInstanceUID = "1.2.3.20"
            ds_b.append(d)
        srv_a, base_a = _make_mock_server(ds_a)
        srv_b, base_b = _make_mock_server(ds_b)
        try:
            sess = new_institution_session(
                base_url=base_a, tmp_root=tmp_path / "inst-multi", limits=OnPremLimits()
            )
            ref_a = SeriesRef(base_a, chaos_mock["study_uid"], "1.2.3.10")
            ref_b = SeriesRef(base_b, chaos_mock["study_uid"], "1.2.3.20")
            sess.fetch_series(ref_a)
            sess.fetch_series(ref_b)
            return sess
        finally:
            srv_a.shutdown()
            srv_b.shutdown()

    def test_second_series_uses_own_metadata(self, chaos_mock, tmp_path) -> None:
        import nibabel as nib

        sess = self._two_series_session(chaos_mock, tmp_path)
        for uid in ("1.2.3.10", "1.2.3.20"):
            geom = sess.run_geometry_checks(uid)
            assert geom is not None and geom["passed"] is True
            nifti = sess.materialize_series_nifti(uid)
            img = nib.load(str(nifti))
            assert img.shape[2] == 3  # 各 3 层，不串层


# ---------------------------------------------------------------------------
# N1 L501：materialize_series_nifti 与 L377 转换层同一 .T 布局约定
# （vox[i,j,k] = pixel(row=j, col=i)，配 _expected_affine）
# ---------------------------------------------------------------------------

# 方形 CHAOS 数据下转置对 affine 不可见，必须逐体素比像素值与物理位置；
# 取 i≠j 的非对角体素，覆盖边角与中部。
_L501_VOXELS = [
    (10, 200, 0),
    (199, 12, 5),
    (0, 287, 29),
    (287, 0, 17),
    (33, 101, 11),
    (250, 64, 27),
    (64, 250, 3),
    (143, 17, 20),
]


def _l501_session(chaos_mock, tmp_path: Path, tag: str) -> Any:
    from bodydonor.institution_session import new_institution_session

    m = chaos_mock
    sess = new_institution_session(
        base_url=m["base"], tmp_root=tmp_path / f"l501-{tag}", limits=OnPremLimits()
    )
    sess.fetch_series(SeriesRef(m["base"], m["study_uid"], m["series_uid"]))
    geom = sess.run_geometry_checks(m["series_uid"])
    assert geom is not None and geom["passed"] is True
    return sess


def _l501_frame_order(sess: Any, series_uid: str, datasets: list[Any]) -> list[Any]:
    """帧序取自真实 ingest()（与 run_geometry_checks / materialize 同源）。"""
    from bodydonor.ingest import DicomwebRef, ingest

    dref = DicomwebRef(
        base_url=sess.base_url,
        study_uid="",
        series_uid=series_uid,
        pixel_dir=sess.pixel_dir / series_uid,
    )
    report = ingest(dref, limits=None)
    entry = next(s for s in report.series if s.series_id == series_uid)
    by_uid = {str(d.SOPInstanceUID): d for d in datasets}
    return [by_uid[e["sop_instance_uid"]] for e in entry.source_instances["instances"]]


def _l501_std_ras(ds: Any, row: int, col: int) -> Any:
    """DICOM PS3.3 C.7.6.2.1-1：pixel(row,col) = IPP + col*PS[1]*R + row*PS[0]*C，
    LPS→RAS 取 x/y 负号。独立于 _expected_affine。"""
    import numpy as np

    iop = np.asarray(ds.ImageOrientationPatient, dtype=float)
    r_dir, c_dir = iop[:3], iop[3:]
    ps = [float(x) for x in ds.PixelSpacing]
    ipp = np.asarray(ds.ImagePositionPatient, dtype=float)
    lps = ipp + col * ps[1] * r_dir + row * ps[0] * c_dir
    return np.array([-lps[0], -lps[1], lps[2]])


class TestL501TransposeConvention:
    def test_materialize_voxels_match_dicom_physical_position(
        self, chaos_mock, tmp_path: Path
    ) -> None:
        """测试①：写盘 NIfTI 的 affine 物理坐标 == DICOM 标准公式（≤ 半体素），
        存储值 == 源像素 pixel(row=j, col=i)。"""
        import nibabel as nib
        import numpy as np

        sess = _l501_session(chaos_mock, tmp_path, "t1")
        uid = chaos_mock["series_uid"]
        frames = _l501_frame_order(sess, uid, chaos_mock["datasets"])
        nifti = sess.materialize_series_nifti(uid)
        img = nib.load(str(nifti))
        vol = np.asarray(img.dataobj)
        aff = img.affine
        half_vox = 0.5 * min(float(np.linalg.norm(aff[:3, c])) for c in range(3))
        assert vol.shape == (288, 288, len(frames))

        for i, j, k in _L501_VOXELS:
            ds = frames[k]
            pix = ds.pixel_array
            # 存储值：vox[i,j,k] 应为第 k 帧 pixel(row=j, col=i)
            assert float(vol[i, j, k]) == float(pix[j, i]), (i, j, k)
            # 物理位置：affine 算出的坐标 vs 标准公式
            world_affine = aff @ np.array([i, j, k, 1.0])
            world_std = _l501_std_ras(ds, row=j, col=i)
            err = float(np.linalg.norm(world_affine[:3] - world_std))
            assert err <= half_vox, f"voxel {(i, j, k)} err={err:.3f}mm > {half_vox:.3f}mm"
        sess.end_session()

    def test_materialize_matches_conversion_layer(
        self, chaos_mock, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """测试②：materialize 写盘输出 与 run_geometry_checks（L377 转换层）
        内存 nib_img 逐体素、affine 一致。两条真实代码路径，不复刻。"""
        import nibabel as nib
        import numpy as np

        captured: list[Any] = []
        orig = nib.Nifti1Image

        class _Recording(orig):  # type: ignore[misc, valid-type]
            def __init__(self, *a: Any, **k: Any) -> None:
                super().__init__(*a, **k)
                captured.append(self)

        monkeypatch.setattr(nib, "Nifti1Image", _Recording)
        sess = _l501_session(chaos_mock, tmp_path, "t2")
        uid = chaos_mock["series_uid"]
        conv_img = captured[0]  # run_geometry_checks L377 转换层的 nib_img
        assert np.asarray(conv_img.dataobj).shape == (288, 288, chaos_mock["n"])

        nifti = sess.materialize_series_nifti(uid)
        mat_img = nib.load(str(nifti))
        assert mat_img.shape == conv_img.shape
        np.testing.assert_array_equal(
            np.asarray(mat_img.dataobj), np.asarray(conv_img.dataobj)
        )
        np.testing.assert_allclose(mat_img.affine, conv_img.affine, atol=1e-6)
        sess.end_session()
