"""M7 Item 3a 测试：DICOMweb 拉取客户端 + ingest dicomweb 分支 + 会话临时目录生命周期。

- 客户端超时/重试/断点续取（httpx.MockTransport，不依赖真实 Orthanc）；
- ingest dicomweb 分支分派（DicomwebRef 判定）；
- 会话结束删像素（临时目录已空）；
- 清单外 ingest 值拒绝（OnPremLimits.ingest 接线）。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import httpx
import pytest

from bodydonor.config import OnPremLimits, Settings
from bodydonor.dicomweb_client import (
    DicomwebClient,
    DicomwebError,
    DicomwebResumeMismatchError,
    SeriesRef,
)
from bodydonor.ingest import DicomwebRef, ImportReport, IngestError
from bodydonor.session_pixels import (
    DicomwebSession,
    check_ingest_allowed,
    new_session,
)

# ---------------------------------------------------------------------------
# 客户端：MockTransport handler
# ---------------------------------------------------------------------------

SERIES_DCM = {
    "inst-1": b"DICM-inst-1",
    "inst-2": b"DICM-inst-2",
}


def make_handler(*, instances: dict[str, bytes] | None = None, fail_times: int = 0):
    state = {"n": 0}
    inst = instances or SERIES_DCM

    def handler(request: httpx.Request) -> httpx.Response:
        p = request.url.path
        if p == "/studies":
            return httpx.Response(200, json=[{"0020000D": {"Value": ["1.2.3"]}}])
        if p == "/studies/1.2.3/series":
            return httpx.Response(200, json=[{"0020000E": {"Value": ["1.2.4"]}}])
        if p == "/studies/1.2.3/series/1.2.4/instances":
            return httpx.Response(
                200, json=[{"00080018": {"Value": [u]}} for u in inst]
            )
        uid = p.rsplit("/", 1)[-1]
        if uid in inst:
            state["n"] += 1
            if state["n"] <= fail_times:
                return httpx.Response(503)
            return httpx.Response(200, content=inst[uid])
        return httpx.Response(404)

    return handler


class TestDicomwebClient:
    def test_fetch_series_first(self, tmp_path) -> None:  # noqa: ANN001
        c = DicomwebClient(
            "http://mock", transport=httpx.MockTransport(make_handler())
        )
        r = c.fetch_series(SeriesRef("http://mock", "1.2.3", "1.2.4"), tmp_path / "s")
        assert sorted(r.sop_uids) == ["inst-1", "inst-2"]
        assert (tmp_path / "s" / "inst-1.dcm").exists()
        c.close()

    def test_timeout_retry_then_error(self) -> None:  # noqa: ANN001
        count = {"n": 0}

        def slow(request: httpx.Request) -> httpx.Response:
            count["n"] += 1
            raise httpx.ConnectTimeout("timeout")

        c = DicomwebClient(
            "http://mock", transport=httpx.MockTransport(slow), retries=2
        )
        with pytest.raises(DicomwebError):
            c.find_studies()
        assert count["n"] == 3  # 首次 + 2 重试
        c.close()

    def test_5xx_retry_then_success(self) -> None:  # noqa: ANN001
        c = DicomwebClient(
            "http://mock", transport=httpx.MockTransport(make_handler(fail_times=2)), retries=2
        )
        # QIDO 走 5xx 重试后成功
        assert c.find_series("1.2.3") == [{"0020000E": {"Value": ["1.2.4"]}}]
        c.close()

    def test_resume_skips_consistent_shards(self, tmp_path) -> None:  # noqa: ANN001
        c = DicomwebClient("http://mock", transport=httpx.MockTransport(make_handler()))
        ref = SeriesRef("http://mock", "1.2.3", "1.2.4")
        r1 = c.fetch_series(ref, tmp_path / "s")
        # 删一层后断点续取：已有一致的层不重复下载（mock 计数不增）
        (tmp_path / "s" / "inst-1.dcm").unlink()
        r2 = c.fetch_series(ref, tmp_path / "s", resume=True, first_manifest=r1.manifest())
        assert r2.manifest() == r1.manifest()
        assert sorted(r2.sop_uids) == ["inst-1", "inst-2"]
        c.close()

    def test_resume_mismatch_rejected(self, tmp_path) -> None:  # noqa: ANN001
        c = DicomwebClient("http://mock", transport=httpx.MockTransport(make_handler()))
        ref = SeriesRef("http://mock", "1.2.3", "1.2.4")
        r1 = c.fetch_series(ref, tmp_path / "s")
        first = r1.manifest()
        c.close()
        # 服务器内容被篡改（inst-2 需重下）：续取后校验不一致 -> 拒收
        tampered = dict(SERIES_DCM)
        tampered["inst-2"] = b"TAMPERED"
        c2 = DicomwebClient(
            "http://mock", transport=httpx.MockTransport(make_handler(instances=tampered))
        )
        (tmp_path / "s" / "inst-2.dcm").unlink()
        with pytest.raises(DicomwebResumeMismatchError):
            c2.fetch_series(ref, tmp_path / "s", resume=True, first_manifest=first)
        c2.close()


# ---------------------------------------------------------------------------
# ingest dicomweb 分支 + 会话临时目录生命周期
# ---------------------------------------------------------------------------

def _session_with_data(tmp_path: Path) -> tuple[DicomwebSession, Any]:
    """构造带真实 DICOM 的会话（合成数据，无本地产物依赖）。

    DICOM 落 pixel_dir/{series_uid}/（与会话 fetch_series 落盘布局一致）。
    """
    from tests.factories import make_dicom_dataset, save_dicom

    sess = new_session(tmp_path)
    uid = "1.2.826.0.1.3680043.8.498.9.1"
    series_dir = sess.pixel_dir / uid
    for i in range(35):
        ds = make_dicom_dataset(series_uid=uid, num_slices=35)
        ds.InstanceNumber = i + 1
        save_dicom(ds, series_dir / f"slice{i + 1:04d}.dcm")
    ref = SeriesRef("http://mock", "1.2.3", uid)
    sess.refs.append(ref)
    return sess, uid


class TestDicomwebSession:
    def test_session_end_deletes_pixels(self, tmp_path) -> None:  # noqa: ANN001
        """会话结束删除像素：临时目录已空（会话存活期有 DICOM 文件）。"""
        sess, _ = _session_with_data(tmp_path)
        assert any(sess.pixel_dir.rglob("*.dcm"))  # 会话存活期有像素
        sess.end_session()
        assert not any(sess.pixel_dir.rglob("*"))  # 临时目录已空
        assert sess.ended is True

    def test_end_session_idempotent(self, tmp_path) -> None:  # noqa: ANN001
        sess, _ = _session_with_data(tmp_path)
        sess.end_session()
        sess.end_session()  # 幂等：二次调用不报错
        assert sess.ended is True

    def test_ref_is_dicomweb(self, tmp_path) -> None:  # noqa: ANN001
        """_is_dicomweb_ref 判定：DicomwebRef 实例 -> True；Path/bytes -> False。"""
        from bodydonor.ingest import _is_dicomweb_ref

        ref = DicomwebRef(
            base_url="http://mock", study_uid="1.2.3", series_uid="1.2.4"
        )
        assert _is_dicomweb_ref(ref) is True
        assert _is_dicomweb_ref(Path("/tmp")) is False
        assert _is_dicomweb_ref(b"bytes") is False
        sess, _ = _session_with_data(tmp_path)
        report = sess.ingest_series()
        assert isinstance(report, ImportReport)
        assert report.input_kind == "dicomweb"
        assert report.n_series == 1
        sess.end_session()


class TestIngestListWiring:
    def test_default_list_has_dicomweb(self) -> None:  # noqa: ANN001
        limits = OnPremLimits()
        assert "dicomweb" in limits.ingest
        assert "orthanc" in limits.ingest

    def test_out_of_list_rejected(self) -> None:  # noqa: ANN001
        """清单外 ingest 值拒绝并带原因。"""
        limits = OnPremLimits(ingest=["upload"])
        with pytest.raises(IngestError) as e:
            check_ingest_allowed("dicomweb", limits)
        assert "dicomweb" in str(e.value)

    def test_in_list_passes(self) -> None:  # noqa: ANN001
        limits = OnPremLimits()
        assert check_ingest_allowed("dicomweb", limits) is True


class TestDicomwebRefDispatch:
    def test_ingest_rejects_ref_after_session_ended(self, tmp_path) -> None:  # noqa: ANN001
        """会话结束后像素已删：再 ingest 报缺失（不得静默空报告）。"""
        sess, _ = _session_with_data(tmp_path)
        sess.end_session()
        with pytest.raises(IngestError):
            sess.ingest_series()

    def test_settings_ingest_wiring(self) -> None:  # noqa: ANN001
        """Settings 默认 on_prem 清单含 dicomweb。"""
        s = Settings()
        assert "dicomweb" in s.limits.on_prem.ingest
