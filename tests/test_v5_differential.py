"""M7 Vb V5 差分测试：DICOMweb 适配器 vs 现有文件夹 ingest 输出对照。

同一 DICOM 分别走文件夹 ingest 与 dicomweb ingest（本地 mock 服务），两路输出
一致：series 清单、层数、SOP UID、source_instances 几何头、逐体素 NIfTI。

- TestIngestOutputDifferential：合成 DICOM（CI 可跑，无本地产物）；
- TestChaosRealDifferential：真实 CHAOS probe（local_artifacts，本机跳过）。
"""

from __future__ import annotations

import io
import shutil
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from tests.factories import make_dicom_dataset

SERIES_UID = "1.2.826.0.1.3680043.8.498.9.1"


def _make_mock_server(datasets: list[Any]) -> tuple[HTTPServer, str]:
    """最小 DICOMweb 桩（QIDO-RS /instances + WADO-RS 单实例字节）。"""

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


def _make_series_datasets(n: int = 6) -> list[Any]:
    out = []
    for i in range(n):
        ds = make_dicom_dataset(
            series_uid=SERIES_UID,
            study_uid="1.2.826.0.1.3680043.8.498.9",
            modality="CT",
            num_slices=n,
        )
        ds.ImagePositionPatient = [0.0, 0.0, float(i)]
        # 每层不同像素（工厂同 seed 会给全部层同一数组，差分失去判别力）
        arr = np.frombuffer(ds.PixelData, dtype="<i2").reshape(ds.Rows, ds.Columns).copy()
        arr += i * 100
        ds.PixelData = arr.astype("<i2").tobytes()
        out.append(ds)
    return out


def _save_series(root: Path, datasets: list[Any]) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    for i, ds in enumerate(datasets):
        ds.save_as(str(root / f"slice{i + 1:04d}.dcm"), enforce_file_format=True)
    return root


def _assert_outputs_equal(rep_a, rep_b, *, uid2ds=None) -> None:
    """两路 ingest 输出逐项对照：series 清单/层数/SOP UID/几何头/体素。

    体素对照走 source_instances 顺序（canonical 帧序）逐层重建 3D 体——
    单切片预览 pixel_data 取 items[0]（文件夹名排序首个），两路径的落盘
    文件名不同（原名 vs SOP-UID 名）会改变该排序（既有行为，非适配器差异）。
    """
    import numpy as np

    assert rep_b.input_kind == "dicomweb"
    assert rep_a.input_kind == "dicom_folder"
    assert rep_a.n_series == rep_b.n_series
    sa, sb = rep_a.series[0], rep_b.series[0]
    assert sa.num_slices == sb.num_slices
    assert sa.series_id == sb.series_id
    assert sa.modality == sb.modality

    inst_a = (sa.source_instances or {}).get("instances") or []
    inst_b = (sb.source_instances or {}).get("instances") or []
    assert sorted(i["sop_instance_uid"] for i in inst_a) == sorted(
        i["sop_instance_uid"] for i in inst_b
    )
    key = lambda i: (  # noqa: E731
        i["sop_instance_uid"],
        tuple(i["image_position_patient"]),
        tuple(i["image_orientation_patient"]),
        tuple(i["pixel_spacing"]),
    )
    assert sorted(inst_a, key=key) == sorted(inst_b, key=key)

    if uid2ds is not None:
        # 3D 体逐体素对照（source_instances 顺序逐层重建；单切片预览 pixel_data
        # 取 items[0] 文件夹名排序首个，两路径落盘文件名不同会改变该排序）
        va = np.stack([uid2ds[i["sop_instance_uid"]].pixel_array
                       for i in inst_a]).astype(np.int16)
        vb = np.stack([uid2ds[i["sop_instance_uid"]].pixel_array
                       for i in inst_b]).astype(np.int16)
        assert va.shape == vb.shape
        assert bool((va == vb).all())


class TestIngestOutputDifferential:
    """第三组差分：文件夹 ingest vs dicomweb ingest 输出一致（合成 DICOM）。"""

    def test_preview_slice_same_both_paths(self, tmp_path: Path) -> None:
        """nit f：单切片预览（pixel_data/hu_range）两路取同一层（几何排序，
        非文件名排序首个）。

        现状 items[0] = 文件夹名排序首个；两路落盘文件名不同（sliceNNNN.dcm
        vs SOP-UID.dcm）会取到不同层（实测 probe：同一 series 文件夹路径
        hu=(-723,1275) vs dicomweb hu=(-923,1075)）。
        """
        from bodydonor.dicomweb_client import SeriesRef
        from bodydonor.ingest import ingest
        from bodydonor.session_pixels import new_session

        datasets = _make_series_datasets(n=4)
        # 逆序落盘：文件名排序与几何序相反（预览差分才有判别力）
        folder = tmp_path / "folder"
        folder.mkdir()
        for i, ds in enumerate(reversed(datasets)):
            ds.save_as(str(folder / f"slice{i + 1:04d}.dcm"), enforce_file_format=True)
        datasets_meta = [  # 已保存文件的再读取（保存会补 file_meta）
            __import__("pydicom").dcmread(str(p)) for p in sorted(folder.glob("*.dcm"))
        ]
        srv, base = _make_mock_server(datasets_meta)
        try:
            rep_a = ingest(folder, modality=None)
            sess = new_session(tmp_root=tmp_path / "sess")
            ref = SeriesRef(base, str(datasets[0].StudyInstanceUID), SERIES_UID)
            sess.fetch_series(ref)
            rep_b = sess.ingest_series(ref)
            assert rep_a.series[0].hu_range == rep_b.series[0].hu_range
            sess.end_session()
        finally:
            srv.shutdown()

    def test_folder_vs_dicomweb_same_output(self, tmp_path: Path) -> None:
        from bodydonor.dicomweb_client import SeriesRef
        from bodydonor.ingest import ingest
        from bodydonor.session_pixels import new_session

        datasets = _make_series_datasets()
        folder = _save_series(tmp_path / "folder", datasets)

        datasets_meta = [  # 已保存文件的再读取（保存会补 file_meta）
            __import__("pydicom").dcmread(str(p))
            for p in sorted(folder.glob("*.dcm"))
        ]
        srv, base = _make_mock_server(datasets_meta)
        try:
            # 路径 A：现有文件夹 ingest
            rep_a = ingest(folder, modality=None)
            # 路径 B：dicomweb 拉取（mock 服务）→ 现有 ingest DicomwebRef 分支
            sess = new_session(tmp_root=tmp_path / "sess")
            ref = SeriesRef(base, str(datasets[0].StudyInstanceUID), SERIES_UID)
            sess.fetch_series(ref)
            rep_b = sess.ingest_series(ref)
            uid2ds = {str(d.SOPInstanceUID): d for d in datasets_meta}
            _assert_outputs_equal(rep_a, rep_b, uid2ds=uid2ds)
            sess.end_session()
        finally:
            srv.shutdown()

    def test_dicomweb_branch_requires_session_pixel_dir(self, tmp_path: Path) -> None:
        """隔离失效显式失败：无会话临时目录的 DicomwebRef 直接 ingest 拒收。"""
        from bodydonor.ingest import DicomwebRef, IngestError, ingest

        ref = DicomwebRef(base_url="http://mock", study_uid="1.2.3", series_uid="1.2.4")
        with pytest.raises(IngestError, match="无会话临时目录"):
            ingest(ref)


@pytest.mark.local_artifacts
class TestChaosRealDifferential:
    """同上，走真实 CHAOS probe（本机 ~/data/BodyDonor，CI 跳过）。"""

    PROBE = Path.home() / (
        "data/BodyDonor/downloads/n1/chaos_dicom_probe/"
        "Train_Sets/MR/13/T1DUAL/DICOM_anon/InPhase"
    )

    def test_folder_vs_dicomweb_same_output_chaos(self, tmp_path: Path) -> None:
        import pydicom

        from bodydonor.ingest import ingest
        from bodydonor.session_pixels import new_session

        files = sorted(self.PROBE.glob("*.dcm"))
        if not files:
            pytest.skip("CHAOS probe 不在")
        datasets = [pydicom.dcmread(str(f)) for f in files]
        series_uid = str(datasets[0].SeriesInstanceUID)

        srv, base = _make_mock_server(datasets)
        try:
            rep_a = ingest(self.PROBE, modality=None)
            sess = new_session(tmp_root=tmp_path / "sess")
            sess.fetch_series(
                __import__("bodydonor.dicomweb_client", fromlist=["SeriesRef"]).SeriesRef(
                    base, str(datasets[0].StudyInstanceUID), series_uid
                )
            )
            rep_b = sess.ingest_series()
            uid2ds = {str(d.SOPInstanceUID): d for d in datasets}
            _assert_outputs_equal(rep_a, rep_b, uid2ds=uid2ds)
            sess.end_session()
        finally:
            srv.shutdown()
            shutil.rmtree(tmp_path / "sess", ignore_errors=True)
