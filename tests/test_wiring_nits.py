"""M7 第二轮 nit 修复测试（a–f 逐项；每项先失败测试后修）。

- nit b：allowlist 统一强制路径——直接 ingest(DicomwebRef) 受部署方
  config/settings.yaml 清单约束（不绕回硬编码默认清单）。
- nit c：DicomwebRef._pixel_dir 显式参数（不 object.__setattr__ 注入）。
"""

from __future__ import annotations

from pathlib import Path

import pytest


class TestAllowlistDirectCallEnforced:
    """nit b：直接调 ingest(DicomwebRef) 也受部署方 on_prem.ingest 清单约束。"""

    def test_direct_call_respects_deployed_allowlist(
        self, tmp_path: Path, monkeypatch
    ) -> None:  # noqa: ANN001
        """部署方 config 无 dicomweb（restrictive 清单）→ 直接 ingest(DicomwebRef)
        拒收（现状：回退硬编码默认清单含 dicomweb，直接调用绕过部署方配置）。"""
        import yaml

        from bodydonor.ingest import DicomwebRef, IngestError, ingest

        # 部署方 restrictive 清单（config/settings.yaml 同形态，无 dicomweb）
        cfg = tmp_path / "settings.yaml"
        cfg.write_text(
            yaml.safe_dump(
                {"limits": {"on_prem": {"ingest": ["upload", "folder_import"]}}}
            ),
            encoding="utf-8",
        )
        from bodydonor.config import load_settings

        monkeypatch.setattr(
            "bodydonor.ingest._deployed_settings", lambda: load_settings(cfg)
        )
        sess_dir = tmp_path / "sess" / "pixels" / "1.2.4"
        sess_dir.mkdir(parents=True)
        ref = DicomwebRef(
            base_url="http://mock",
            study_uid="1.2.3",
            series_uid="1.2.4",
            pixel_dir=sess_dir,
        )
        # limits=None（直接调用现状）——须按部署方清单拒收，不回退默认清单
        with pytest.raises(IngestError) as e:
            ingest(ref, limits=None)
        assert "dicomweb" in str(e.value)
        assert "清单" in str(e.value)

    def test_session_path_with_restrictive_limits_still_rejects(self) -> None:
        """会话路径强制不回退（既有行为回归）：InstitutionSession 持 restrictive
        清单时 fetch_series 拒收。"""
        from bodydonor.config import OnPremLimits
        from bodydonor.dicomweb_client import SeriesRef
        from bodydonor.institution_session import new_institution_session

        sess = new_institution_session(
            base_url="http://mock",
            limits=OnPremLimits(ingest=["upload"]),
        )
        with pytest.raises(Exception, match="dicomweb"):
            sess.fetch_series(SeriesRef("http://mock", "1.2.3", "1.2.4"))

    def test_default_deployed_config_allows_dicomweb(
        self, tmp_path: Path, monkeypatch
    ) -> None:  # noqa: ANN001
        """默认部署配置（清单含 dicomweb）→ 直接调用不因 allowlist 拒收
        （走原路径：无会话临时目录报缺失）。"""
        from bodydonor.ingest import DicomwebRef, IngestError, ingest

        monkeypatch.setattr(
            "bodydonor.ingest._deployed_settings", lambda: _default_settings()
        )
        ref = DicomwebRef(base_url="http://mock", study_uid="1.2.3", series_uid="1.2.4")
        with pytest.raises(IngestError, match="无会话临时目录"):
            ingest(ref, limits=None)


def _default_settings():
    from bodydonor.config import Settings

    return Settings()


class TestPixelDirExplicitParam:
    """nit c：_pixel_dir 改 DicomwebRef 显式参数（默认 None=无会话临时目录）。"""

    def test_pixel_dir_kwarg_accepted(self, tmp_path: Path) -> None:
        """pixel_dir 作为显式 dataclass 字段可传（不 object.__setattr__ 注入）。"""
        from bodydonor.ingest import DicomwebRef

        ref = DicomwebRef(
            base_url="http://mock",
            study_uid="1.2.3",
            series_uid="1.2.4",
            pixel_dir=tmp_path / "pixels",
        )
        assert ref.pixel_dir == tmp_path / "pixels"

    def test_pixel_dir_default_none(self) -> None:
        """缺省 pixel_dir=None（无会话临时目录），ingest 报缺失同现状。"""
        from dataclasses import fields

        from bodydonor.ingest import DicomwebRef

        names = [f.name for f in fields(DicomwebRef)]
        assert "pixel_dir" in names
        assert DicomwebRef(
            base_url="http://mock", study_uid="1.2.3", series_uid="1.2.4"
        ).pixel_dir is None

    def test_setattr_injection_no_longer_needed(self) -> None:
        """object.__setattr__ 注入路径退役：显式字段即可（frozen 不变）。"""
        import pytest as _pytest

        from bodydonor.ingest import DicomwebRef

        ref = DicomwebRef(
            base_url="http://mock", study_uid="1.2.3", series_uid="1.2.4"
        )
        with _pytest.raises(Exception):  # noqa: B017 — frozen dataclass 仍拒绝改字段
            ref.base_url = "http://other"
