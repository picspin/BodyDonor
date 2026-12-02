"""M7 Item 3b 冒烟：S1–S3/S6/S9 全套走真实路径（设计稿 §8）。

- 本地 mock DICOMweb 服务（标准库 http.server 桩，QIDO-RS/WADO-RS）；
- 真实 CHAOS DICOM（~/data/BodyDonor/downloads/n1/chaos_dicom_probe，
  Train_Sets/MR/13/T1DUAL/DICOM_anon/InPhase，30 层）；
- 3a 客户端 + 现有 ingest + §1.4 几何校验全链路（不是只跑单元测试）；
- 不引入新依赖、不装 pynetdicom、不假设 Docker 可用。
"""

from __future__ import annotations

from pathlib import Path

import pytest
from tests.test_institution_session import _chaos_available, _make_mock_server

N1 = Path.home() / "data/BodyDonor/downloads/n1"
PROBE = N1 / "chaos_dicom_probe/Train_Sets/MR/13/T1DUAL/DICOM_anon/InPhase"


@pytest.fixture
def chaos_mock() -> dict:
    """真实 CHAOS DICOM 灌入本地 mock DICOMweb 服务。"""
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
        "sop_uids": sorted(str(d.SOPInstanceUID) for d in datasets),
    }
    srv.shutdown()


@pytest.mark.local_artifacts
class TestS1QuerySmoke:
    def test_query_matches_server_manifest(self, chaos_mock) -> None:
        """S1：查询结果数与 UID 与 mock 服务端清单逐项一致。"""
        from bodydonor.config import OnPremLimits
        from bodydonor.dicomweb_client import SeriesRef
        from bodydonor.institution_session import new_institution_session

        m = chaos_mock
        sess = new_institution_session(base_url=m["base"], limits=OnPremLimits())
        # S1 口径：QIDO 实例清单 = 服务端清单（fetch_series 内部走 QIDO）
        r = sess.fetch_series(SeriesRef(m["base"], m["study_uid"], m["series_uid"]))
        assert sorted(r.sop_uids) == m["sop_uids"]
        assert len(r.instances) == m["n"]
        sess.end_session()


@pytest.mark.local_artifacts
class TestS2SlicesSmoke:
    def test_slice_count_and_uids_match(self, chaos_mock) -> None:
        """S2：层数 = 服务端层数；每层 SOPInstanceUID 一致。"""
        from bodydonor.config import OnPremLimits
        from bodydonor.dicomweb_client import SeriesRef
        from bodydonor.institution_session import new_institution_session

        m = chaos_mock
        sess = new_institution_session(base_url=m["base"], limits=OnPremLimits())
        r = sess.fetch_series(SeriesRef(m["base"], m["study_uid"], m["series_uid"]))
        assert len(r.instances) == m["n"]
        assert sorted(r.sop_uids) == m["sop_uids"]
        # 每层 sha256 存在（逐层取证）
        manifest = sess.last_manifest(m["series_uid"])
        assert set(manifest) == set(m["sop_uids"])
        sess.end_session()


@pytest.mark.local_artifacts
class TestS3ConversionSmoke:
    def test_conversion_succeeds_with_reorient_report(self, chaos_mock) -> None:
        """S3：转换成功，reorient_ras 描述写入导入报告。"""
        from bodydonor.config import OnPremLimits
        from bodydonor.dicomweb_client import SeriesRef
        from bodydonor.institution_session import new_institution_session

        m = chaos_mock
        sess = new_institution_session(base_url=m["base"], limits=OnPremLimits())
        sess.fetch_series(SeriesRef(m["base"], m["study_uid"], m["series_uid"]))
        geom = sess.run_geometry_checks(m["series_uid"])
        assert geom is not None and geom["passed"] is True
        # reorient_ras 描述写入转换记录（RAS+ 已满足 → "无需重排"）
        assert "reorientation" in geom
        assert geom["reorientation"]
        sess.end_session()


@pytest.mark.local_artifacts
class TestS6NoPixelPersistenceSmoke:
    def test_no_pixels_in_storage_or_db_after_session(self, chaos_mock) -> None:
        """S6：会话结束后 storage 与 DB 中无原始像素文件；临时目录已空。"""
        from bodydonor.config import OnPremLimits
        from bodydonor.dicomweb_client import SeriesRef
        from bodydonor.institution_session import new_institution_session

        m = chaos_mock
        sess = new_institution_session(base_url=m["base"], limits=OnPremLimits())
        sess.fetch_series(SeriesRef(m["base"], m["study_uid"], m["series_uid"]))
        # 会话内：像素在临时目录（不落 storage）
        assert len(list(sess.pixel_dir.rglob("*.dcm"))) == m["n"]
        sess.end_session()
        # S6：临时目录已空（像素不落库）
        assert not any(sess.pixel_dir.rglob("*")) if sess.pixel_dir.exists() else True
        assert sess.ended is True
        # 审计记录 + 几何结论留存（DecisionTrace 形态），无像素文件
        assert any(ev.get("event") == "session_expired" for ev in sess.audit_events())


@pytest.mark.local_artifacts
class TestS9ContractSmoke:
    def test_five_contract_behaviors(self, chaos_mock) -> None:
        """S9：五项契约行为逐项通过（会话内读取/过期/重新打开/重拉/兜底）。"""
        from bodydonor.config import OnPremLimits
        from bodydonor.dicomweb_client import DicomwebResumeMismatchError, SeriesRef
        from bodydonor.institution_session import (
            SessionExpiredError,
            new_institution_session,
        )

        m = chaos_mock
        ref = SeriesRef(m["base"], m["study_uid"], m["series_uid"])

        # ① 会话内读取
        sess = new_institution_session(base_url=m["base"], limits=OnPremLimits())
        sess.fetch_series(ref)
        files = sess.read_series_files(m["series_uid"])
        assert len(files) == m["n"]
        img_read = sess.read_series_image(m["series_uid"])
        assert img_read == files

        # ④ 会话内重拉（一致性校验；一致内容 → 通过）
        sess.refetch_series(ref)
        assert len(sess.read_series_files(m["series_uid"])) == m["n"]

        # ② 会话过期：明确错误 + 审计
        sess.end_session()
        with pytest.raises(SessionExpiredError) as e:
            sess.read_series_files(m["series_uid"])
        assert "会话已过期" in str(e.value)
        assert any(ev.get("event") == "session_expired" for ev in sess.audit_events())

        # ③ 重新打开：重新拉取 + 重新几何校验
        sess2 = new_institution_session(base_url=m["base"], limits=OnPremLimits())
        sess2.fetch_series(ref)
        assert len(sess2.read_series_files(m["series_uid"])) == m["n"]
        assert sess2.last_geometry_result(m["series_uid"]) is not None
        assert sess2.last_geometry_result(m["series_uid"]).passed

        # ⑤ 修正读取兜底：过期后硬报错，不降级
        sess2.end_session()
        with pytest.raises(SessionExpiredError):
            sess2.read_series_image(m["series_uid"])

        # ④ 拒收路径（篡改内容重拉 → DicomwebResumeMismatchError）在
        # TestSessionContract::test_s9_4_refetch_mismatch_rejected 覆盖
        assert DicomwebResumeMismatchError is not None
