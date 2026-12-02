"""M2：niivue 审阅 API 端点测试（meta/image/mask/seg-meta/save + affine 守卫）。"""

from __future__ import annotations

import json
import tempfile
from pathlib import Path
from typing import Any

import nibabel as nib
import numpy as np
import pytest
from fastapi.testclient import TestClient
from hypothesis import HealthCheck
from hypothesis import given as _hyp_given
from hypothesis import settings as _hyp_settings
from hypothesis import strategies as _hyp_st
from tests.factories import make_nifti

from bodydonor.app import app
from bodydonor.pipeline import commit, scan
from bodydonor.storage import LocalFsStorage


def _write_correction(  # noqa: ANN001
    storage, key, img, target_label=1, voxels=((0, 4, 0, 4, 10),)
) -> str:
    """在 storage 写 nninteractive-correction/ 产物（二值修正 mask + sidecar）。"""
    import json as _json

    series_dir = "/".join(key.split("/")[:2])
    corr_arr = np.zeros(img.shape, dtype=np.uint8)
    for x0, x1, y0, y1, z in voxels:
        corr_arr[x0:x1, y0:y1, z] = 1
    corr = nib.Nifti1Image(corr_arr, img.affine)
    with tempfile.NamedTemporaryFile(suffix=".nii.gz", delete=False) as tf:
        tmp_name = tf.name
    try:
        nib.save(corr, tmp_name)
        payload = Path(tmp_name).read_bytes()
    finally:
        Path(tmp_name).unlink(missing_ok=True)
    storage.save(f"{series_dir}/nninteractive-correction/correction_mask.nii.gz", payload)
    sidecar = {
        "source": "nninteractive_guided",
        "license": "CC BY-NC-SA 4.0",
        "target_label": target_label,
        "provenance": {
            "sessionId": "sess-1",
            "baselineTeacherVersion": None,
            "prompts": [],
            "acceptedClasses": [],
        },
    }
    storage.save(
        f"{series_dir}/nninteractive-correction/correction_source.json",
        _json.dumps(sidecar).encode("utf-8"),
    )
    return series_dir


def _seed_session_series(isolate_db_url: str, sid: str = "sess-series-1") -> None:
    """落一个会话 series 行（storage_key=None，S6 口径像素不落库）。

    幂等：hypothesis example 重放复用函数级 fixture 的同一个临时库，
    重复 seed 同一 sid 不得撞 UNIQUE 约束。
    """
    from sqlalchemy import select

    from bodydonor import db
    from bodydonor.models import Case, Series

    db.init_db(isolate_db_url)
    engine = db._engine(isolate_db_url)
    try:
        with engine.connect() as conn:
            from sqlalchemy.orm import Session

            s = Session(conn)
            exists = s.scalars(
                select(Series).where(Series.series_id == sid)
            ).first()
            if exists is None:
                s.add(Case(case_id=f"{sid}-case", source="import"))
                s.add(
                    Series(
                        series_id=sid,
                        case_id=f"{sid}-case",
                        modality="CT",
                        storage_key=None,  # 会话像素不落库
                    )
                )
                s.commit()
            s.close()
    finally:
        engine.dispose()


@pytest.fixture
def committed_series(tmp_path, settings, monkeypatch, isolate_db_url):  # noqa: ANN001
    """commit 一个合成 NIfTI 序列（40 层，通过 <30 层防线）。

    DB URL 用 isolate_db_url（app.settings.database.url，与审阅端点同一个库）；
    app.storage 实例同步指向同一存储（审阅端点 _get_storage 用它）。
    """
    from bodydonor import app as app_module

    path = make_nifti(tmp_path / "img.nii.gz", shape=(40, 32, 32))
    settings.database.url = isolate_db_url
    outcome = scan(path, settings, modality="CT")
    storage = LocalFsStorage(tmp_path / "storage")
    monkeypatch.setattr(app_module, "storage", storage)
    committed = commit(outcome, settings, storage)
    sid = committed.selected_series_ids[0]

    # 落一个多类 mask（与 image 同 affine；label 1/2 两类）
    from sqlalchemy import select

    from bodydonor import db
    from bodydonor.models import Series

    engine = db._engine(settings.database.url)
    try:
        with engine.connect() as conn:
            from sqlalchemy.orm import Session

            s = Session(conn)
            row = s.execute(select(Series).where(Series.series_id == sid)).scalar_one()
            key = row.storage_key
            s.close()
    finally:
        engine.dispose()

    img = nib.load(str(storage.root / key))
    mask_arr = np.zeros(img.shape, dtype=np.uint8)
    mask_arr[5:15, 5:15, 5:15] = 1
    mask_arr[20:28, 20:28, 20:28] = 2
    mask = nib.Nifti1Image(mask_arr, img.affine)
    mask_key = key.replace("image.nii.gz", "mask.nii.gz")
    with tempfile.NamedTemporaryFile(suffix=".nii.gz", delete=False) as tf:
        tmp_name = tf.name
    try:
        nib.save(mask, tmp_name)
        payload = Path(tmp_name).read_bytes()
    finally:
        Path(tmp_name).unlink(missing_ok=True)
    storage.save(mask_key, payload)

    return sid, storage, key, mask_key, settings


def client() -> TestClient:
    return TestClient(app)


@pytest.fixture
def chaos_mock() -> Any:
    """真实 CHAOS DICOM 灌入 mock DICOMweb 服务（R1 全链路测试口径）。

    与 tests/test_institution_session.py 同一桩（标准库 http.server，QIDO/WADO-RS）。
    """
    from tests.test_institution_session import _chaos_available, _make_mock_server

    if not _chaos_available():
        pytest.skip("本机 CHAOS DICOM 不在")
    import pydicom

    probe = (
        Path.home()
        / "data/BodyDonor/downloads/n1/chaos_dicom_probe/Train_Sets/MR/13/T1DUAL/DICOM_anon/InPhase"
    )
    files = sorted(probe.glob("*.dcm"))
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


@pytest.fixture(autouse=True)
def isolate_db_url(monkeypatch, tmp_path: Path):  # noqa: ANN001
    """审阅端点用 app.py 全局 settings.database.url——测试指向临时库。

    app.settings 与 fixture 的 settings 不是同一对象；这里统一改 app.settings，
    committed_series fixture 也用 app.settings.database.url（同一个库）。
    """
    from bodydonor import app as app_module

    monkeypatch.setattr(
        app_module.settings,
        "database",
        type(app_module.settings.database)(url=f"sqlite:///{tmp_path}/review.db"),
    )
    return app_module.settings.database.url


class TestReviewPage:
    def test_review_page_served(self) -> None:
        """审阅页 HTML 可访问，含 niivue 引用。"""
        with client() as c:
            r = c.get("/review")
        assert r.status_code == 200
        assert "niivue" in r.text
        assert "BodyDonor" in r.text

    def test_static_js_served(self) -> None:
        """vendored niivue.umd.js 可访问（不走 CDN）。"""
        with client() as c:
            r = c.get("/static/niivue.umd.js")
        assert r.status_code == 200
        assert len(r.content) > 100_000

    def test_static_path_traversal_rejected(self) -> None:
        with client() as c:
            r = c.get("/static/..%2Freview.html")
        assert r.status_code in (404, 400)


class TestReviewMeta:
    def test_meta_with_mask(self, committed_series) -> None:  # noqa: ANN001
        sid, storage, key, mask_key, settings = committed_series
        with client() as c:
            r = c.get(f"/review/{sid}/meta")
        assert r.status_code == 200
        body = r.json()
        assert body["series_id"] == sid
        assert body["num_slices"] == 40
        assert body["has_mask"] is True

    def test_meta_unknown_series_404(self) -> None:
        with client() as c:
            r = c.get("/review/no-such-series/meta")
        assert r.status_code == 404

    def test_image_served(self, committed_series) -> None:  # noqa: ANN001
        import gzip

        sid, storage, *_ = committed_series
        with client() as c:
            r = c.get(f"/review/{sid}/image.nii.gz")
        assert r.status_code == 200
        assert len(r.content) > 100
        # 响应是 .nii.gz（gzip 压缩）；解压后 NIfTI magic 在 344 偏移
        raw = gzip.decompress(r.content)
        assert raw[344:348] in (b"n+1\x00", b"ni1\x00")

    def test_mask_served(self, committed_series) -> None:  # noqa: ANN001
        sid, *_ = committed_series
        with client() as c:
            r = c.get(f"/review/{sid}/mask.nii.gz")
        assert r.status_code == 200

    def test_seg_meta_lists_classes(self, committed_series) -> None:  # noqa: ANN001
        sid, *_ = committed_series
        with client() as c:
            r = c.get(f"/review/{sid}/seg-meta")
        assert r.status_code == 200
        body = r.json()
        classes = {s["label_value"] for s in body}
        assert classes == {1, 2}
        assert all(s["n_voxels"] > 0 for s in body)


class TestReviewSave:
    def test_save_deleted_class_new_version(self, committed_series, tmp_path) -> None:  # noqa: ANN001
        """整类删除 -> 新 MaskVersion（source=manual），mask 体素清零。"""
        sid, storage, key, mask_key, settings = committed_series
        with client() as c:
            r = c.post(
                f"/review/{sid}/save",
                json={"deleted_classes": ["label-1"], "drawing_nifti": None},
            )
        assert r.status_code == 200
        body = r.json()
        assert body["source"] == "manual"
        assert body["version"] == 1

        # 读回新 mask：label-1 清零，label-2 保留
        from sqlalchemy import select

        from bodydonor import db
        from bodydonor.models import MaskVersion

        engine = db._engine(settings.database.url)
        try:
            with engine.connect() as conn:
                from sqlalchemy.orm import Session

                s = Session(conn)
                mv = (
                    s.execute(select(MaskVersion).where(MaskVersion.series_id == sid))
                    .scalars()
                    .first()
                )
                s.close()
        finally:
            engine.dispose()
        assert mv is not None
        assert mv.source == "manual"
        new_img = nib.load(str(storage.root / mv.storage_key))
        arr = np.asarray(new_img.dataobj)
        assert int((arr == 1).sum()) == 0
        assert int((arr == 2).sum()) > 0

    def test_save_affine_mismatch_rejected(self, committed_series, tmp_path) -> None:  # noqa: ANN001
        """(b) affine 守卫：mask 与原图 affine 被篡改 -> raise（422/500，不静默重采样）。"""
        sid, storage, key, mask_key, settings = committed_series
        # 篡改磁盘上的 mask affine（平移不一致）
        img = nib.load(str(storage.root / key))
        bad_affine = img.affine.copy()
        bad_affine[0, 3] += 7.0
        bad_mask = nib.Nifti1Image(np.zeros(img.shape, dtype=np.uint8), bad_affine)
        with tempfile.NamedTemporaryFile(suffix=".nii.gz", delete=False) as tf:
            tmp_name = tf.name
        try:
            nib.save(bad_mask, tmp_name)
            payload = Path(tmp_name).read_bytes()
        finally:
            Path(tmp_name).unlink(missing_ok=True)
        storage.save(mask_key, payload)

        with client() as c:
            r = c.post(
                f"/review/{sid}/save",
                json={"deleted_classes": ["label-1"], "drawing_nifti": None},
            )
        assert r.status_code in (422, 500)
        assert "affine" in r.text

    def test_save_drawing_erases(self, committed_series, tmp_path) -> None:  # noqa: ANN001
        """画笔粗修：drawing 非零体素从 mask 删除。"""
        sid, storage, key, mask_key, settings = committed_series
        img = nib.load(str(storage.root / key))
        draw_arr = np.zeros(img.shape, dtype=np.uint8)
        draw_arr[5:15, 5:15, 5:15] = 1  # 擦掉 label-1 区域
        draw = nib.Nifti1Image(draw_arr, img.affine)
        with tempfile.NamedTemporaryFile(suffix=".nii.gz", delete=False) as tf:
            tmp_name = tf.name
        try:
            nib.save(draw, tmp_name)
            drawing_bytes = list(Path(tmp_name).read_bytes())
        finally:
            Path(tmp_name).unlink(missing_ok=True)

        with client() as c:
            r = c.post(
                f"/review/{sid}/save",
                json={"deleted_classes": [], "drawing_nifti": drawing_bytes},
            )
        assert r.status_code == 200

    def test_save_no_mask_422(self, tmp_path, settings, isolate_db_url) -> None:  # noqa: ANN001
        """无 mask 序列 -> 422。"""
        path = make_nifti(tmp_path / "img2.nii.gz", shape=(40, 32, 32))
        settings.database.url = isolate_db_url
        outcome = scan(path, settings, modality="CT")
        storage = LocalFsStorage(tmp_path / "storage3")
        committed = commit(outcome, settings, storage)
        sid = committed.selected_series_ids[0]
        with client() as c:
            r = c.post(
                f"/review/{sid}/save",
                json={"deleted_classes": ["label-1"], "drawing_nifti": None},
            )
        assert r.status_code == 422

    def test_save_second_input_includes_first_correction(self, committed_series) -> None:  # noqa: ANN001
        """连续两次保存：第二次以最新 MaskVersion 为基底，第一次修正保留。

        写路径落 mask_v{N}.nii.gz 不覆盖 mask.nii.gz 后，读基底必须是最新
        MaskVersion——否则第二次保存回到原始版、第一次修正丢失（回归测试）。
        顺带覆盖版本文件 key 派生规则（mask_v{N}.nii.gz）。
        """
        sid, storage, key, mask_key, settings = committed_series
        img = nib.load(str(storage.root / key))

        def _drawing_bytes(z: int) -> list[int]:
            """单层单行擦除画笔（z 层 x 5:15, y 5:6，擦掉 label-1 的一角）。"""
            draw_arr = np.zeros(img.shape, dtype=np.uint8)
            draw_arr[5:15, 5:6, z] = 1
            draw = nib.Nifti1Image(draw_arr, img.affine)
            with tempfile.NamedTemporaryFile(suffix=".nii.gz", delete=False) as tf:
                tmp_name = tf.name
            try:
                nib.save(draw, tmp_name)
                return list(Path(tmp_name).read_bytes())
            finally:
                Path(tmp_name).unlink(missing_ok=True)

        with client() as c:
            r1 = c.post(
                f"/review/{sid}/save",
                json={"deleted_classes": [], "drawing_nifti": _drawing_bytes(6)},
            )
            assert r1.status_code == 200
            v1 = r1.json()["version"]
            assert v1 == 1
            assert r1.json()["key"].endswith("mask_v1.nii.gz")  # key 派生规则

            r2 = c.post(
                f"/review/{sid}/save",
                json={"deleted_classes": [], "drawing_nifti": _drawing_bytes(7)},
            )
            assert r2.status_code == 200
            v2 = r2.json()["version"]
            assert v2 == 2
            assert r2.json()["key"].endswith("mask_v2.nii.gz")

        # 第二次 mask：第一次修正位置（z=6）与第二次（z=7）的体素都被擦除
        img_v2 = nib.load(str(storage.root / r2.json()["key"]))
        arr2 = np.asarray(img_v2.dataobj)
        assert int(arr2[5:15, 5:6, 6].sum()) == 0  # 第一次修正仍在
        assert int(arr2[5:15, 5:6, 7].sum()) == 0  # 第二次修正已应用
        # 基线区域其余部分未受影响（label-1 每层 100 体素，擦掉 10）
        assert int((arr2[:, :, 6] == 1).sum()) == 90
        assert int((arr2[:, :, 7] == 1).sum()) == 90
        # 原始 mask.nii.gz 未被覆盖（写路径规则）
        orig = np.asarray(nib.load(str(storage.root / mask_key)).dataobj)
        assert int((orig[:, :, 6] == 1).sum()) == 100

        # 历史行未改写：v1 的 storage_key 仍指向 mask_v1.nii.gz
        from sqlalchemy import select

        from bodydonor import db
        from bodydonor.models import MaskVersion

        engine = db._engine(settings.database.url)
        try:
            with engine.connect() as conn:
                from sqlalchemy.orm import Session

                s = Session(conn)
                rows = (
                    s.execute(
                        select(MaskVersion)
                        .where(MaskVersion.series_id == sid)
                        .order_by(MaskVersion.version)
                    )
                    .scalars()
                    .all()
                )
                s.close()
        finally:
            engine.dispose()
        assert [r.version for r in rows] == [1, 2]
        assert [r.storage_key for r in rows] == [
            key.replace("image.nii.gz", "mask_v1.nii.gz"),
            key.replace("image.nii.gz", "mask_v2.nii.gz"),
        ]


class TestReviewPropagate:
    """M5 修正传播端点：本层形态 → 相邻层空白处，不越类。"""

    def test_propagate_to_neighbours(self, committed_series) -> None:  # noqa: ANN001
        # fixture mask：label-1 在 x/y/z 5:15（每层 100 体素）；取块边缘层
        # z=14：z=13 已有该类（不重复写），只向空白的 z=15 传播 100 体素
        sid, storage, key, mask_key, settings = committed_series
        with client() as c:
            r = c.post(
                f"/review/{sid}/propagate",
                json={"slice": 14, "class_label": 1, "radius": 1},
            )
        assert r.status_code == 200
        body = r.json()
        assert body["propagated_voxels"] == 100
        assert body["per_slice"] == {"15": 100}
        assert body["source"] == "manual"
        img = nib.load(str(storage.root / body["key"]))
        arr = np.asarray(img.dataobj)
        assert int((arr[:, :, 15] == 1).sum()) == 100
        assert int((arr[:, :, 14] == 1).sum()) == 100

    def test_propagate_second_call_includes_first_correction(self, committed_series) -> None:  # noqa: ANN001
        """连续两次 propagate：第二次以最新 MaskVersion 为基底，第一次传播保留。

        第一次 propagate（slice 14 → z=15）落 mask_v1.nii.gz 后，第二次传播
        （slice 15 → z=16）必须从 mask_v1（含 z=15 体素）取本层形态——若仍回
        原始 mask.nii.gz，z=15 为空、第二次传播 0 体素被 422 拒（读路径回归测试）。
        """
        sid, storage, key, mask_key, settings = committed_series
        with client() as c:
            r1 = c.post(
                f"/review/{sid}/propagate",
                json={"slice": 14, "class_label": 1, "radius": 1},
            )
            assert r1.status_code == 200
            v1 = r1.json()["version"]
            assert v1 == 1
            assert r1.json()["key"].endswith("mask_v1.nii.gz")

            r2 = c.post(
                f"/review/{sid}/propagate",
                json={"slice": 15, "class_label": 1, "radius": 1},
            )
            assert r2.status_code == 200
            v2 = r2.json()["version"]
            assert v2 == 2
            assert r2.json()["key"].endswith("mask_v2.nii.gz")
            assert r2.json()["propagated_voxels"] == 100
            assert r2.json()["per_slice"] == {"16": 100}

        # 第二次 mask：第一次传播位置（z=15）与第二次（z=16）的体素都在
        img_v2 = nib.load(str(storage.root / r2.json()["key"]))
        arr2 = np.asarray(img_v2.dataobj)
        assert int((arr2[:, :, 15] == 1).sum()) == 100  # 第一次传播仍在
        assert int((arr2[:, :, 16] == 1).sum()) == 100  # 第二次传播已应用
        assert int((arr2[:, :, 14] == 1).sum()) == 100  # 源层不受第二次影响
        # 原始 mask.nii.gz 未被覆盖（写路径规则；z=15 仍为空）
        orig = np.asarray(nib.load(str(storage.root / mask_key)).dataobj)
        assert int((orig[:, :, 15] == 1).sum()) == 0
        assert int((orig[:, :, 16] == 1).sum()) == 0

        # 历史行未改写：v1/v2 的 storage_key 仍指向 mask_v{N}.nii.gz
        from sqlalchemy import select

        from bodydonor import db
        from bodydonor.models import MaskVersion

        engine = db._engine(settings.database.url)
        try:
            with engine.connect() as conn:
                from sqlalchemy.orm import Session

                s = Session(conn)
                rows = (
                    s.execute(
                        select(MaskVersion)
                        .where(MaskVersion.series_id == sid)
                        .order_by(MaskVersion.version)
                    )
                    .scalars()
                    .all()
                )
                s.close()
        finally:
            engine.dispose()
        assert [r.version for r in rows] == [1, 2]
        assert [r.storage_key for r in rows] == [
            key.replace("image.nii.gz", "mask_v1.nii.gz"),
            key.replace("image.nii.gz", "mask_v2.nii.gz"),
        ]

    def test_propagate_zero_refuses_empty_version(self, committed_series) -> None:  # noqa: ANN001
        sid, storage, key, mask_key, settings = committed_series
        with client() as c:
            r = c.post(
                f"/review/{sid}/propagate",
                json={"slice": 0, "class_label": 1, "radius": 1},
            )
        # z=0 层无 label-1：0 传播 → 422，不建空版本
        assert r.status_code == 422

    def test_propagate_bad_slice_422(self, committed_series) -> None:  # noqa: ANN001
        sid, storage, key, mask_key, settings = committed_series
        with client() as c:
            r = c.post(
                f"/review/{sid}/propagate",
                json={"slice": 99, "class_label": 1},
            )
        assert r.status_code == 422

    def test_propagate_unknown_series_404(self) -> None:
        with client() as c:
            r = c.post(
                "/review/no-such-series/propagate",
                json={"slice": 10, "class_label": 1},
            )
        assert r.status_code == 404


class TestReviewRiskQueue:
    """M5 异常驱动队列端点：M4 实测 Dice + 阶段 5 一致性 flag。"""

    @pytest.mark.local_artifacts
    def test_risk_queue_order(self, committed_series) -> None:  # noqa: ANN001
        sid, storage, key, mask_key, settings = committed_series
        with client() as c:
            r = c.get(f"/review/{sid}/risk-queue")
        assert r.status_code == 200
        body = r.json()
        q = body["queue"]
        assert len(q) == 15  # 学生 15 类
        assert q[0]["class"] == "prostate"  # M4 实测最低 0.6099 + flagged
        assert q[0]["risk"] == "high"
        assert q[-1]["class"] == "liver"  # 0.9433
        assert "student_holdout_results.json" in body["sources"]["per_class_dice"]

    def test_risk_queue_unknown_series_404(self) -> None:
        with client() as c:
            r = c.get("/review/no-such-series/risk-queue")
        assert r.status_code == 404


class TestReviewPageM5:
    """M5 前端静态检查：只断言标记/文案存在于 served HTML，不谎称渲染实测。

    真实渲染（niivue 画布、键盘交互）须浏览器实测，见 M5-REPORT §3.3。
    """

    M5_MARKERS = [
        "mode-badge",  # M5-a 角落状态徽标
        "mode-prompt-pos",
        "mode-prompt-neg",
        "mode-bbox",
        "mode-scribble",
        "prompt-preview",  # M5-a 悬停预览
        "draft-list",  # M5-b per-class 草稿
        "btn-submit-nni",
        "nnInteractive · 未确认",  # M5-c 草稿角标
        "nnI ✓",  # M5-c 确认角标
        "render-quick",  # 自适应渲染开关
        "render-fine",
        "btn-strip",  # 一键剥离
        "risk-list",  # 异常驱动队列面板
        "btn-propagate",  # 修正传播
        "applyM5Defaults",
    ]

    def test_review_page_contains_m5_markers(self) -> None:
        with client() as c:
            r = c.get("/review")
        assert r.status_code == 200
        missing = [m for m in self.M5_MARKERS if m not in r.text]
        assert not missing, f"review.html 缺 M5 标记：{missing}"

    def test_review_page_prompts_contract(self) -> None:
        """前端发全量 prompts（point/bbox/scribble），不再发旧 point/negative_point。"""
        with client() as c:
            r = c.get("/review")
        assert r.status_code == 200
        assert "prompts: merged.map" in r.text  # m5RunInference 发 prompts 列表
        assert "negative_point" not in r.text  # 旧字段已不再发送
        # 旧"仅支持点提示" toast 已改（接通后不再提示）
        assert "当前后端仅支持点提示" not in r.text


class TestReviewSubmitNni:
    """M5-e 提交端点：修正 mask 合并进基线 → MaskVersion(source=nninteractive_guided)。"""

    def test_submit_nni_creates_guided_version(self, committed_series) -> None:  # noqa: ANN001
        sid, storage, key, mask_key, settings = committed_series
        img = nib.load(str(storage.root / key))
        _write_correction(storage, key, img)  # 16 体素在 (0:4, 0:4, z=10)
        with client() as c:
            r = c.post(
                f"/review/{sid}/submit-nni",
                json={
                    "target_label": 1,
                    "prompts": [
                        {
                            "type": "point",
                            "x": 2,
                            "y": 2,
                            "z": 10,
                            "include": True,
                            "class": "label-1",
                        }
                    ],
                    "acceptedClasses": ["label-1"],
                    "sessionId": "sess-test",
                    "baselineTeacherVersion": None,
                },
            )
        assert r.status_code == 200
        body = r.json()
        assert body["source"] == "nninteractive_guided"
        assert body["n_corrected_voxels"] == 16
        assert body["provenance"]["sessionId"] == "sess-test"
        assert body["provenance"]["acceptedClasses"] == ["label-1"]
        assert len(body["provenance"]["prompts"]) == 1
        assert body["provenance"]["targetLabel"] == 1

        from sqlalchemy import select

        from bodydonor import db
        from bodydonor.models import MaskVersion

        engine = db._engine(settings.database.url)
        try:
            with engine.connect() as conn:
                from sqlalchemy.orm import Session

                s = Session(conn)
                mv = (
                    s.execute(
                        select(MaskVersion)
                        .where(MaskVersion.series_id == sid)
                        .order_by(MaskVersion.version.desc())
                    )
                    .scalars()
                    .first()
                )
                s.close()
        finally:
            engine.dispose()
        assert mv is not None and mv.source == "nninteractive_guided"
        assert mv.provenance["prompts"][0]["x"] == 2  # prompts 可重放
        merged = nib.load(str(storage.root / mv.storage_key))
        arr = np.asarray(merged.dataobj)
        assert int((arr[0:4, 0:4, 10] == 1).sum()) == 16  # 修正体素已合并
        assert int((arr[5:15, 5:15, 10] == 1).sum()) == 100  # 基线 label-1 保留

    def test_submit_nni_without_correction_422(self, committed_series) -> None:  # noqa: ANN001
        sid, storage, key, mask_key, settings = committed_series
        with client() as c:
            r = c.post(
                f"/review/{sid}/submit-nni",
                json={
                    "target_label": 1,
                    "prompts": [
                        {
                            "type": "point",
                            "x": 2,
                            "y": 2,
                            "z": 10,
                            "include": True,
                            "class": "label-1",
                        }
                    ],
                    "acceptedClasses": ["label-1"],
                },
            )
        assert r.status_code == 422

    def test_submit_nni_second_submit_includes_first_correction(self, committed_series) -> None:  # noqa: ANN001
        """连续两次 submit-nni：第二次以最新 MaskVersion 为基底，第一次修正保留。

        修正 mask A（z=10）先提交建 v1；再写修正 mask B（z=11）提交——第二次
        合并必须基于 v1（含 A 的体素），否则 A 丢失（读路径回归测试）。
        """
        sid, storage, key, mask_key, settings = committed_series
        img = nib.load(str(storage.root / key))
        _write_correction(storage, key, img, voxels=((0, 4, 0, 4, 10),))
        with client() as c:
            r1 = c.post(
                f"/review/{sid}/submit-nni",
                json={
                    "target_label": 1,
                    "prompts": [
                        {
                            "type": "point",
                            "x": 2,
                            "y": 2,
                            "z": 10,
                            "include": True,
                            "class": "label-1",
                        }
                    ],
                    "acceptedClasses": ["label-1"],
                    "sessionId": "sess-acc-1",
                },
            )
            assert r1.status_code == 200
            v1 = r1.json()["version"]
            assert v1 == 1

            # 第二次修正产物：不同位置（z=11）
            _write_correction(storage, key, img, voxels=((0, 4, 0, 4, 11),))
            r2 = c.post(
                f"/review/{sid}/submit-nni",
                json={
                    "target_label": 1,
                    "prompts": [
                        {
                            "type": "point",
                            "x": 2,
                            "y": 2,
                            "z": 11,
                            "include": True,
                            "class": "label-1",
                        }
                    ],
                    "acceptedClasses": ["label-1"],
                    "sessionId": "sess-acc-2",
                },
            )
            assert r2.status_code == 200
            v2 = r2.json()["version"]
            assert v2 == 2

        merged = nib.load(str(storage.root / r2.json()["key"]))
        arr = np.asarray(merged.dataobj)
        assert int((arr[0:4, 0:4, 10] == 1).sum()) == 16  # 第一次修正保留
        assert int((arr[0:4, 0:4, 11] == 1).sum()) == 16  # 第二次修正已应用
        assert int((arr[5:15, 5:15, 10] == 1).sum()) == 100  # 基线 label-1 保留

    def test_submit_nni_target_mismatch_422(self, committed_series) -> None:  # noqa: ANN001
        sid, storage, key, mask_key, settings = committed_series
        img = nib.load(str(storage.root / key))
        _write_correction(storage, key, img, target_label=2)
        with client() as c:
            r = c.post(
                f"/review/{sid}/submit-nni",
                json={
                    "target_label": 1,
                    "prompts": [
                        {
                            "type": "point",
                            "x": 2,
                            "y": 2,
                            "z": 10,
                            "include": True,
                            "class": "label-1",
                        }
                    ],
                    "acceptedClasses": ["label-1"],
                },
            )
        assert r.status_code == 422

    def test_save_human_source_and_provenance(self, committed_series) -> None:  # noqa: ANN001
        sid, storage, key, mask_key, settings = committed_series
        with client() as c:
            r = c.post(
                f"/review/{sid}/save",
                json={
                    "deleted_classes": ["label-2"],
                    "drawing_nifti": None,
                    "source": "human",
                    "provenance": {
                        "sessionId": "s1",
                        "baselineTeacherVersion": None,
                        "prompts": [],
                        "acceptedClasses": [],
                    },
                },
            )
        assert r.status_code == 200
        assert r.json()["source"] == "human"

    def test_save_rejects_guided_source(self, committed_series) -> None:  # noqa: ANN001
        sid, storage, key, mask_key, settings = committed_series
        with client() as c:
            r = c.post(
                f"/review/{sid}/save",
                json={
                    "deleted_classes": [],
                    "drawing_nifti": None,
                    "source": "nninteractive_guided",
                },
            )
        assert r.status_code == 422

    def test_submit_nni_resolves_baseline_version(self, committed_series) -> None:  # noqa: ANN001
        """未带 baselineTeacherVersion 时，后端查最新 MaskVersion 版本号补上。"""
        sid, storage, key, mask_key, settings = committed_series
        img = nib.load(str(storage.root / key))
        _write_correction(storage, key, img)
        with client() as c:
            # 先 save 一次，建 v1（manual）作为修正所基于的显示基线
            r0 = c.post(
                f"/review/{sid}/save",
                json={"deleted_classes": [], "drawing_nifti": None},
            )
            assert r0.status_code == 200 and r0.json()["version"] == 1
            r = c.post(
                f"/review/{sid}/submit-nni",
                json={
                    "target_label": 1,
                    "prompts": [
                        {
                            "type": "point",
                            "x": 2,
                            "y": 2,
                            "z": 10,
                            "include": True,
                            "class": "label-1",
                        }
                    ],
                    "acceptedClasses": ["label-1"],
                    "sessionId": "sess-base",
                    # baselineTeacherVersion 不带：后端自动解析
                },
            )
        assert r.status_code == 200
        assert r.json()["provenance"]["baselineTeacherVersion"] == 1


class TestSubmitNniLabelContract:
    """Item 2a：submit-nni 产物附带三区记录（provenance.labelContract）。

    三区定义域 = 基线 mask 前景 ∪ 修正前景；删除意图 = 请求可选
    deletion_mask 路径（负修正记录），无删除意图时显式记 empty（非缺记录）。
    """

    def _submit(self, sid, deletion_mask=None) -> dict:
        with client() as c:
            payload = {
                "target_label": 1,
                "prompts": [
                    {
                        "type": "point",
                        "x": 2,
                        "y": 2,
                        "z": 10,
                        "include": True,
                        "class": "label-1",
                    }
                ],
                "acceptedClasses": ["label-1"],
                "sessionId": "sess-2a",
                "baselineTeacherVersion": None,
            }
            if deletion_mask is not None:
                payload["deletionMask"] = deletion_mask
            return c.post(f"/review/{sid}/submit-nni", json=payload).json()

    def test_provenance_has_three_region_record(self, committed_series) -> None:  # noqa: ANN001
        sid, storage, key, mask_key, settings = committed_series
        img = nib.load(str(storage.root / key))
        _write_correction(storage, key, img)  # 16 体素 (0:4,0:4,z=10)
        body = self._submit(sid)
        lc = body["provenance"]["labelContract"]
        assert lc["domain"] == "baseline_fg ∪ correction_fg"
        assert lc["deletionIntent"] == "empty"  # 无删除意图 ≠ 缺记录
        assert lc["deletionSource"] is None
        assert set(lc["counts"]) == {"domain", "replace", "deletable", "unreviewed"}
        assert lc["counts"]["replace"] == 16
        # 已审核掩码落盘（与 mask 同形 0/1）
        reviewed = nib.load(str(storage.root / lc["reviewedMaskKey"]))
        arr = np.asarray(reviewed.dataobj)
        assert set(np.unique(arr)) == {0, 1}
        assert int((arr[0:4, 0:4, 10] == 1).sum()) == 16  # 替换区 = 1
        assert int((arr[5:15, 5:15, 5:15] == 1).sum()) == 0  # 未审核区 = 0
        assert int((arr[20:28, 20:28, 20:28] == 1).sum()) == 0

    def test_deletion_mask_recorded(self, committed_series) -> None:  # noqa: ANN001
        sid, storage, key, mask_key, settings = committed_series
        img = nib.load(str(storage.root / key))
        _write_correction(storage, key, img)
        # 删除意图掩码：基线 label-1 前景内一块假阳性 (5:7,5:7,5:7) = 8 体素
        dele_arr = np.zeros(img.shape, dtype=np.uint8)
        dele_arr[5:7, 5:7, 5:7] = 1
        dele = nib.Nifti1Image(dele_arr, img.affine)
        with tempfile.NamedTemporaryFile(suffix=".nii.gz", delete=False) as tf:
            dele_path = tf.name
            nib.save(dele, dele_path)
        try:
            body = self._submit(sid, deletion_mask=dele_path)
        finally:
            Path(dele_path).unlink(missing_ok=True)
        lc = body["provenance"]["labelContract"]
        assert lc["deletionIntent"] == "recorded"
        assert lc["counts"]["deletable"] == 8
        assert lc["counts"]["unreviewed"] == 992  # (1000+16)(定义域) - 16(替换) - 8(删除)
        reviewed = nib.load(str(storage.root / lc["reviewedMaskKey"]))
        arr = np.asarray(reviewed.dataobj)
        assert int((arr[5:7, 5:7, 5:7] == 1).sum()) == 8  # 可删除区 = 1

    def test_deletion_mask_affine_mismatch_422(self, committed_series) -> None:  # noqa: ANN001
        sid, storage, key, mask_key, settings = committed_series
        img = nib.load(str(storage.root / key))
        _write_correction(storage, key, img)
        dele_arr = np.zeros(img.shape, dtype=np.uint8)
        dele_arr[5:7, 5:7, 5:7] = 1
        bad_affine = img.affine.copy()
        bad_affine[0, 3] += 1.0
        dele = nib.Nifti1Image(dele_arr, bad_affine)
        with tempfile.NamedTemporaryFile(suffix=".nii.gz", delete=False) as tf:
            dele_path = tf.name
            nib.save(dele, dele_path)
        try:
            with client() as c:
                r = c.post(
                    f"/review/{sid}/submit-nni",
                    json={
                        "target_label": 1,
                        "prompts": [],
                        "acceptedClasses": ["label-1"],
                        "sessionId": "sess-2a",
                        "baselineTeacherVersion": None,
                        "deletionMask": dele_path,
                    },
                )
        finally:
            Path(dele_path).unlink(missing_ok=True)
        assert r.status_code == 422
        assert "deletion" in r.json()["detail"].lower()

    def test_storage_path_unchanged_except_reviewed_key(
        self, committed_series
    ) -> None:
        """P2-6 差分：storage 路径除 reviewed key 版本化 + 新增 sha256 外，其余行为一字不改。"""
        import hashlib
        import re

        sid, storage, key, mask_key, settings = committed_series
        img = nib.load(str(storage.root / key))
        _write_correction(storage, key, img)  # 16 体素 (0:4,0:4,z=10)
        with client() as c:
            r = c.post(
                f"/review/{sid}/submit-nni",
                json={
                    "target_label": 1,
                    "prompts": [
                        {
                            "type": "point",
                            "x": 2,
                            "y": 2,
                            "z": 10,
                            "include": True,
                            "class": "label-1",
                        }
                    ],
                    "acceptedClasses": ["label-1"],
                    "sessionId": "sess-diff",
                    "baselineTeacherVersion": None,
                },
            )
        assert r.status_code == 200, r.text
        body = r.json()
        # 合并 mask 与版本号：与修复前一致
        assert body["source"] == "nninteractive_guided"
        assert body["n_corrected_voxels"] == 16
        assert body["version"] == 1
        assert body["key"].endswith("mask_v1.nii.gz")
        lc = body["provenance"]["labelContract"]
        assert lc["domain"] == "baseline_fg ∪ correction_fg"
        assert lc["deletionIntent"] == "empty"
        assert lc["counts"]["replace"] == 16
        # 已审核掩码内容：与修复前一致
        reviewed = nib.load(str(storage.root / lc["reviewedMaskKey"]))
        arr = np.asarray(reviewed.dataobj)
        assert set(np.unique(arr)) == {0, 1}
        assert int((arr[0:4, 0:4, 10] == 1).sum()) == 16
        assert int((arr[5:15, 5:15, 5:15] == 1).sum()) == 0
        # 唯一允许的差分：key 版本化 + 新增 sha256
        assert re.search(r"reviewed_mask_mv-[0-9a-f]{8}\.nii\.gz$", lc["reviewedMaskKey"])
        sha = lc.get("reviewedMaskSha256")
        assert sha is not None
        assert sha == hashlib.sha256(
            (storage.root / lc["reviewedMaskKey"]).read_bytes()
        ).hexdigest()


class TestSubmitNniMergeDiff:
    """Item 2b：差分测试——同一输入走旧 merge 与新 merge，输出逐体素一致。

    2a 合并逻辑未改（`arr[corr_arr > 0] = target_label`，app.py 同行）；
    三区记录/已审核掩码只作旁路记录，不改变合并产物。差分 = 旧 merge
    重算 vs 端点保存的 vN mask，逐体素比较。
    """

    _PAYLOAD = {
        "target_label": 1,
        "prompts": [
            {
                "type": "point",
                "x": 2,
                "y": 2,
                "z": 10,
                "include": True,
                "class": "label-1",
            }
        ],
        "acceptedClasses": ["label-1"],
        "sessionId": "sess-diff",
        "baselineTeacherVersion": None,
    }

    def _old_merge(self, base_arr, corr_arr, target_label):
        """旧 merge（main HEAD 66a660e 口径）：只覆盖正区域，无删除语义。"""
        out = np.asarray(base_arr).astype(np.int32).copy()
        out[corr_arr > 0] = target_label
        return out

    def test_merge_diff_zero(self, committed_series) -> None:  # noqa: ANN001
        sid, storage, key, mask_key, settings = committed_series
        img = nib.load(str(storage.root / key))
        _write_correction(storage, key, img, voxels=((0, 4, 0, 4, 10),))
        with client() as c:
            r = c.post(f"/review/{sid}/submit-nni", json=self._PAYLOAD)
        assert r.status_code == 200
        saved = np.asarray(nib.load(str(storage.root / r.json()["key"])).dataobj)
        base = np.asarray(nib.load(str(storage.root / mask_key)).dataobj)
        corr_key = "/".join(key.split("/")[:2]) + "/nninteractive-correction/correction_mask.nii.gz"
        corr = np.asarray(nib.load(str(storage.root / corr_key)).dataobj)
        old = self._old_merge(base, corr, 1)
        assert np.array_equal(saved, old)  # 差分 = 0（逐体素）

    def test_merge_diff_zero_with_deletion_mask(self, committed_series) -> None:  # noqa: ANN001
        # 删除意图只作记录（2a 契约），不改变合并产物——带 deletionMask 差分仍 = 0
        sid, storage, key, mask_key, settings = committed_series
        img = nib.load(str(storage.root / key))
        _write_correction(storage, key, img, voxels=((0, 4, 0, 4, 10),))
        dele_arr = np.zeros(img.shape, dtype=np.uint8)
        dele_arr[5:7, 5:7, 5:7] = 1
        dele = nib.Nifti1Image(dele_arr, img.affine)
        with tempfile.NamedTemporaryFile(suffix=".nii.gz", delete=False) as tf:
            dele_path = tf.name
            nib.save(dele, dele_path)
        try:
            payload = dict(self._PAYLOAD, deletionMask=dele_path)
            with client() as c:
                r = c.post(f"/review/{sid}/submit-nni", json=payload)
        finally:
            Path(dele_path).unlink(missing_ok=True)
        assert r.status_code == 200
        saved = np.asarray(nib.load(str(storage.root / r.json()["key"])).dataobj)
        base = np.asarray(nib.load(str(storage.root / mask_key)).dataobj)
        corr_key = "/".join(key.split("/")[:2]) + "/nninteractive-correction/correction_mask.nii.gz"
        corr = np.asarray(nib.load(str(storage.root / corr_key)).dataobj)
        old = self._old_merge(base, corr, 1)
        assert np.array_equal(saved, old)  # 差分 = 0（删除意图不改变合并产物）

    def test_old_submit_without_record_rejected_by_validation(
        self, committed_series
    ) -> None:  # noqa: ANN001
        """三区记录"有 vs 无"对照：旧提交产物无三区记录 → 新校验拒绝并带原因。"""
        from bodydonor.label_contract import validate_cache_entry

        sid, storage, key, mask_key, settings = committed_series
        img = nib.load(str(storage.root / key))
        _write_correction(storage, key, img, voxels=((0, 4, 0, 4, 10),))
        with client() as c:
            r = c.post(f"/review/{sid}/submit-nni", json=self._PAYLOAD)
        assert r.status_code == 200
        prov = r.json()["provenance"]

        # 有三区记录：新提交产物 → 校验通过
        assert validate_cache_entry({"provenance": prov, "input_refs": {"k": "v"}}) is True

        # 无三区记录：模拟旧提交产物（剥掉 2a 新增字段）→ 拒绝并带原因
        old_prov = {
            k: v for k, v in prov.items() if k not in ("labelContract",)
        }
        import pytest as _pytest

        from bodydonor.label_contract import CacheEntryError

        with _pytest.raises(CacheEntryError, match="labelContract"):
            validate_cache_entry({"provenance": old_prov, "input_refs": {"k": "v"}})


class TestNninteractiveCorrectPrompts:
    """M5-e 后接线：/nninteractive-correct 接 prompts 列表（point/bbox/scribble）。

    mock correct_image（真实推理见 tests/test_nninteractive_backend.py + 真机
    CPU 小 patch 验证脚本）；本类只测端点契约：三种 prompt 的 JSON 校验、
    全量透传、旧 point/negative_point 兼容。
    """

    def _patch_endpoint(self, monkeypatch, captured) -> None:  # noqa: ANN001
        from bodydonor.nninteractive_backend import CorrectionResult

        def fake_correct(image_path, out_dir, prompts, **kwargs):
            captured["prompts"] = prompts
            captured["kwargs"] = kwargs
            return CorrectionResult(
                job_id=kwargs.get("job_id") or "nni-test",
                image_path=str(image_path),
                mask_path=str(out_dir / "correction_mask.nii.gz"),
                sidecar_path=str(out_dir / "correction_source.json"),
                n_target_voxels=8,
                prompts=prompts,
            )

        # 端点函数体内 from .nninteractive_backend import correct_image——
        # import 发生在调用时，patch 源模块属性即可
        import bodydonor.nninteractive_backend as nni_backend

        monkeypatch.setattr(nni_backend, "correct_image", fake_correct)

    def test_prompts_list_passthrough(self, committed_series, monkeypatch) -> None:  # noqa: ANN001
        sid, storage, key, mask_key, settings = committed_series
        captured: dict = {}
        self._patch_endpoint(monkeypatch, captured)
        with client() as c:
            r = c.post(
                f"/review/{sid}/nninteractive-correct",
                json={
                    "prompts": [
                        {"type": "point", "x": 10, "y": 10, "z": 10, "include": True},
                        {"type": "point", "x": 6, "y": 6, "z": 6, "include": False},
                        {"type": "bbox", "bbox": [[8, 12], [8, 12], [10, 11]]},
                        {"type": "scribble", "points": [[9, 9, 10], [10, 10, 10]]},
                    ],
                    "target_label": 1,
                },
            )
        assert r.status_code == 200
        assert len(captured["prompts"]) == 4
        by_type = {p["type"] for p in captured["prompts"]}
        assert by_type == {"point", "bbox", "scribble"}
        assert captured["prompts"][1]["include"] is False
        assert captured["prompts"][2]["bbox"] == [[8.0, 12.0], [8.0, 12.0], [10.0, 11.0]]
        assert captured["prompts"][3]["points"] == [[9.0, 9.0, 10.0], [10.0, 10.0, 10.0]]

    def test_prompts_bad_type_422(self, committed_series, monkeypatch) -> None:  # noqa: ANN001
        sid, storage, key, mask_key, settings = committed_series
        captured: dict = {}
        self._patch_endpoint(monkeypatch, captured)
        with client() as c:
            r = c.post(
                f"/review/{sid}/nninteractive-correct",
                json={"prompts": [{"type": "lasso", "points": [[1, 2, 3]]}]},
            )
        assert r.status_code == 422

    def test_prompts_bbox_bad_shape_422(self, committed_series, monkeypatch) -> None:  # noqa: ANN001
        sid, storage, key, mask_key, settings = committed_series
        captured: dict = {}
        self._patch_endpoint(monkeypatch, captured)
        with client() as c:
            r = c.post(
                f"/review/{sid}/nninteractive-correct",
                json={"prompts": [{"type": "bbox", "bbox": [[8, 12], [8, 12]]}]},
            )
        assert r.status_code == 422

    def test_prompts_scribble_empty_422(self, committed_series, monkeypatch) -> None:  # noqa: ANN001
        sid, storage, key, mask_key, settings = committed_series
        captured: dict = {}
        self._patch_endpoint(monkeypatch, captured)
        with client() as c:
            r = c.post(
                f"/review/{sid}/nninteractive-correct",
                json={"prompts": [{"type": "scribble", "points": []}]},
            )
        assert r.status_code == 422

    def test_old_point_contract_still_works(self, committed_series, monkeypatch) -> None:  # noqa: ANN001
        sid, storage, key, mask_key, settings = committed_series
        captured: dict = {}
        self._patch_endpoint(monkeypatch, captured)
        with client() as c:
            r = c.post(
                f"/review/{sid}/nninteractive-correct",
                json={
                    "point": {"x": 10, "y": 10, "z": 10},
                    "negative_point": {"x": 6, "y": 6, "z": 6},
                    "target_label": 1,
                },
            )
        assert r.status_code == 200
        assert len(captured["prompts"]) == 2
        assert captured["prompts"][0]["include"] is True
        assert captured["prompts"][1]["include"] is False


class TestSubmitNniSessionRouting:
    """R1 主任务：submit-nni 按 series 来源分流（storage 路径行为一字不改）。

    - storage 路径：行为不变（现有类覆盖）；
    - 会话路径（DICOMweb 会话 series 无 storage_key）：经会话契约读原影像与
      基线 mask（InstitutionSession.read_series_image / read_series_baseline_mask），
      会话过期硬报错不降级、不静默回落 storage 路径。
    - verify-loop R1-F1（失败测试先行）：接线前会话 series 调 submit-nni 会
      422（series 无像素即拒）——本类的 422 断言即失败链记录；接线后
      test_session_series_submit_nni_full_chain 走通全链路。
    """

    def _seed_session_series(self, isolate_db_url: str, sid: str = "sess-series-1") -> None:
        """落一个会话 series 行（storage_key=None，S6 口径像素不落库）。"""
        _seed_session_series(isolate_db_url, sid)

    def test_session_series_submit_nni_without_session_422(
        self, tmp_path, isolate_db_url
    ) -> None:
        """R1-F1 失败链：会话 series（无注册会话）调 submit-nni → 422（不降级）。

        storage_key=None 且无注册接入会话：现状报"series 无像素"（原语义），
        接线后不静默回落 storage 路径——仍 422 带无会话原因。
        """
        self._seed_session_series(isolate_db_url)
        with client() as c:
            r = c.post(
                "/review/sess-series-1/submit-nni",
                json={
                    "target_label": 1,
                    "prompts": [
                        {"type": "point", "x": 2, "y": 2, "z": 10, "include": True}
                    ],
                    "acceptedClasses": ["label-1"],
                    "sessionId": "sess-inst",
                },
            )
        assert r.status_code == 422
        assert "无注册的院内接入会话" in r.json()["detail"]


class TestSubmitNniSessionEndToEnd:
    """R1 任务 4：DICOMweb 会话 → 交互修正 → submit-nni 全链路（真实路径）。

    上轮冒烟同一口径：标准库 http.server mock DICOMweb（QIDO/WADO-RS）+
    真实 CHAOS DICOM（~/data/BodyDonor/downloads/n1/chaos_dicom_probe，
    Train_Sets/MR/13/T1DUAL/DICOM_anon/InPhase，30 层）。correct_image mock
    （真实 nnInteractive 推理在 tests/test_nninteractive_backend.py，与本类
    无关）；其余全走真实路径：会话拉取 + 几何校验 + 会话 NIfTI 物化 +
    端点路由 + 会话契约读取 + 合并 + MaskVersion 落库。
    """

    def test_session_correct_submit_full_chain(
        self, chaos_mock, tmp_path, isolate_db_url, monkeypatch
    ) -> None:
        """全链路：fetch → geometry → materialize → correct(mock) → submit-nni 200。"""
        from bodydonor.app import _register_institution_session
        from bodydonor.config import OnPremLimits
        from bodydonor.dicomweb_client import SeriesRef
        from bodydonor.institution_session import new_institution_session

        m = chaos_mock
        series_uid = m["series_uid"]
        sess = new_institution_session(
            base_url=m["base"],
            tmp_root=tmp_path / "inst-sess",
            limits=OnPremLimits(),
        )
        ref = SeriesRef(m["base"], m["study_uid"], series_uid)
        sess.fetch_series(ref)  # 真实拉取（QIDO+WADO 进会话临时目录）
        geom = sess.run_geometry_checks(series_uid)  # 真实几何校验
        assert geom is not None and geom["passed"] is True

        # 注册会话 + 落 DB series 行（storage_key=None）
        _seed_session_series(isolate_db_url, series_uid)
        _register_institution_session(series_uid, sess)

        # mock correct_image：落真实二值修正 mask 到 out_dir（会话临时目录）
        import bodydonor.nninteractive_backend as nni_backend
        from bodydonor.nninteractive_backend import CorrectionResult

        nifti = sess.materialize_series_nifti(series_uid)  # 会话 NIfTI 物化
        img = nib.load(str(nifti))

        def fake_correct(image_path, out_dir, prompts, **kwargs):
            # 修正 mask 与会话 NIfTI 同形（16 体素在 (0:4, 0:4, k=10)）
            arr = np.zeros(img.shape, dtype=np.uint8)
            arr[0:4, 0:4, 10] = 1
            out_dir.mkdir(parents=True, exist_ok=True)
            nib.save(nib.Nifti1Image(arr, img.affine), out_dir / "correction_mask.nii.gz")
            return CorrectionResult(
                job_id=kwargs.get("job_id") or "nni-e2e",
                image_path=str(image_path),
                mask_path=str(out_dir / "correction_mask.nii.gz"),
                sidecar_path=str(out_dir / "correction_source.json"),
                n_target_voxels=16,
                prompts=prompts,
            )

        monkeypatch.setattr(nni_backend, "correct_image", fake_correct)

        # 交互修正（会话路由：产物落会话临时目录）
        with client() as c:
            r_correct = c.post(
                f"/review/{series_uid}/nninteractive-correct",
                json={
                    "prompts": [
                        {"type": "point", "x": 2, "y": 2, "z": 10, "include": True}
                    ],
                    "target_label": 1,
                    "device": "cpu",
                },
            )
        assert r_correct.status_code == 200, r_correct.text

        # 侧写 sidecar（correct_image 生产路径写；mock 路径端点不写，手工补——
        # 与 _write_correction 同模式）
        corr_dir = sess.tmp_root / "nninteractive-correction" / series_uid
        (corr_dir / "correction_source.json").write_text(
            json.dumps(
                {
                    "source": "nninteractive_guided",
                    "target_label": 1,
                    "provenance": {"sessionId": "e2e", "prompts": []},
                }
            ),
            encoding="utf-8",
        )

        # 会话存基线 mask（上游教师产物；与 NIfTI 同形）
        mask_arr = np.zeros(img.shape, dtype=np.uint8)
        mask_arr[5:15, 5:15, 5:15] = 1
        sess.store_series_baseline_mask(
            series_uid,
            Path(
                nib.save(nib.Nifti1Image(mask_arr, img.affine), str(tmp_path / "b.nii.gz"))
                or str(tmp_path / "b.nii.gz")
            ).read_bytes(),
        )

        # submit-nni（会话路由：经契约读原影像与基线 mask）
        with client() as c:
            r = c.post(
                f"/review/{series_uid}/submit-nni",
                json={
                    "target_label": 1,
                    "prompts": [
                        {
                            "type": "point",
                            "x": 2,
                            "y": 2,
                            "z": 10,
                            "include": True,
                            "class": "label-1",
                        }
                    ],
                    "acceptedClasses": ["label-1"],
                    "sessionId": "e2e",
                },
            )
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["source"] == "nninteractive_guided"
        assert body["n_corrected_voxels"] == 16
        # 修正记录落库（MaskVersion 行建；storage_key 指向会话内路径）
        from sqlalchemy import select

        from bodydonor import db
        from bodydonor.models import MaskVersion

        engine = db._engine(isolate_db_url)
        try:
            with engine.connect() as conn:
                from sqlalchemy.orm import Session

                s = Session(conn)
                mv = (
                    s.execute(
                        select(MaskVersion)
                        .where(MaskVersion.series_id == series_uid)
                        .order_by(MaskVersion.version.desc())
                        .limit(1)
                    )
                    .scalars()
                    .first()
                )
                s.close()
        finally:
            engine.dispose()
        assert mv is not None and mv.source == "nninteractive_guided"
        assert mv.provenance["labelContract"]["deletionIntent"] == "empty"
        # 会话像素不落 storage（S6 口径全链印证）
        assert not any(Path("storage").rglob("*.dcm"))
        sess.end_session()


class TestSessionRoutingProperties:
    """验证框架 4：会话接线路径的 Hypothesis 属性测试（seed 固定）。

    属性：会话过期/未存基线 mask/无注册会话——三条失败路径全部硬报错
    （422 语义），不降级、不静默回落 storage 路径（§1.6 ⑤）。
    """

    # isolate_db_url 是 autouse fixture（函数级）：hypothesis 多 example 不重建，
    # 但每个 example 的 sid_suffix 唯一（DB 行不冲突），固定库是刻意行为。
    @_hyp_settings(
        derandomize=True,
        max_examples=20,
        deadline=None,
        suppress_health_check=[HealthCheck.function_scoped_fixture],
    )
    @_hyp_given(
        sid_suffix=_hyp_st.integers(min_value=0, max_value=10**6),
        fail_kind=_hyp_st.sampled_from(["expired", "no_mask", "no_session"]),
    )
    def test_session_failure_paths_hard_error(
        self, sid_suffix, fail_kind, isolate_db_url
    ) -> None:
        """属性：三条会话失败路径（过期/缺 mask/无会话）全部 422 硬报错。"""
        sid = f"sess-prop-{sid_suffix}"
        _seed_session_series(isolate_db_url, sid)

        from bodydonor.app import _register_institution_session
        from bodydonor.config import OnPremLimits
        from bodydonor.institution_session import new_institution_session

        sess = new_institution_session(
            base_url="http://mock",  # 不拉取：materialize 依赖几何校验会拒
            tmp_root=Path(f"/tmp/sess-prop-{sid_suffix}-{fail_kind}"),
            limits=OnPremLimits(),
        )
        if fail_kind != "no_session":
            _register_institution_session(sid, sess)
        if fail_kind == "expired":
            sess.end_session()  # 标记过期（像素已删）

        with client() as c:
            r = c.post(
                f"/review/{sid}/submit-nni",
                json={
                    "target_label": 1,
                    "prompts": [
                        {
                            "type": "point",
                            "x": 2,
                            "y": 2,
                            "z": 10,
                            "include": True,
                            "class": "label-1",
                        }
                    ],
                    "acceptedClasses": ["label-1"],
                    "sessionId": "prop",
                },
            )
        assert r.status_code == 422  # 三条路径全部硬报错，不降级


def _session_submit_once(chaos_mock, tmp_path, isolate_db_url, monkeypatch):
    """会话 submit 一次，返回 (series_uid, sess, img, corr_dir, body)。照抄 e2e 搭法。"""
    from bodydonor.app import _register_institution_session
    from bodydonor.config import OnPremLimits
    from bodydonor.dicomweb_client import SeriesRef
    from bodydonor.institution_session import new_institution_session

    m = chaos_mock
    series_uid = m["series_uid"]
    sess = new_institution_session(
        base_url=m["base"],
        tmp_root=tmp_path / "inst-sess",
        limits=OnPremLimits(),
    )
    ref = SeriesRef(m["base"], m["study_uid"], series_uid)
    sess.fetch_series(ref)
    geom = sess.run_geometry_checks(series_uid)
    assert geom is not None and geom["passed"] is True

    _seed_session_series(isolate_db_url, series_uid)
    _register_institution_session(series_uid, sess)

    import bodydonor.nninteractive_backend as nni_backend
    from bodydonor.nninteractive_backend import CorrectionResult

    nifti = sess.materialize_series_nifti(series_uid)
    img = nib.load(str(nifti))

    def fake_correct(image_path, out_dir, prompts, **kwargs):
        arr = np.zeros(img.shape, dtype=np.uint8)
        arr[0:4, 0:4, 10] = 1
        out_dir.mkdir(parents=True, exist_ok=True)
        nib.save(nib.Nifti1Image(arr, img.affine), out_dir / "correction_mask.nii.gz")
        return CorrectionResult(
            job_id=kwargs.get("job_id") or "nni-e2e",
            image_path=str(image_path),
            mask_path=str(out_dir / "correction_mask.nii.gz"),
            sidecar_path=str(out_dir / "correction_source.json"),
            n_target_voxels=16,
            prompts=prompts,
        )

    monkeypatch.setattr(nni_backend, "correct_image", fake_correct)

    with client() as c:
        r_correct = c.post(
            f"/review/{series_uid}/nninteractive-correct",
            json={
                "prompts": [
                    {"type": "point", "x": 2, "y": 2, "z": 10, "include": True}
                ],
                "target_label": 1,
                "device": "cpu",
            },
        )
    assert r_correct.status_code == 200, r_correct.text

    corr_dir = sess.tmp_root / "nninteractive-correction" / series_uid
    (corr_dir / "correction_source.json").write_text(
        json.dumps(
            {
                "source": "nninteractive_guided",
                "target_label": 1,
                "provenance": {"sessionId": "e2e", "prompts": []},
            }
        ),
        encoding="utf-8",
    )

    mask_arr = np.zeros(img.shape, dtype=np.uint8)
    mask_arr[5:15, 5:15, 5:15] = 1
    sess.store_series_baseline_mask(
        series_uid,
        Path(
            nib.save(nib.Nifti1Image(mask_arr, img.affine), str(tmp_path / "b.nii.gz"))
            or str(tmp_path / "b.nii.gz")
        ).read_bytes(),
    )

    with client() as c:
        r = c.post(
            f"/review/{series_uid}/submit-nni",
            json={
                "target_label": 1,
                "prompts": [
                    {
                        "type": "point",
                        "x": 2,
                        "y": 2,
                        "z": 10,
                        "include": True,
                        "class": "label-1",
                    }
                ],
                "acceptedClasses": ["label-1"],
                "sessionId": "e2e",
            },
        )
    assert r.status_code == 200, r.text
    return series_uid, sess, img, corr_dir, r.json()


class TestSessionSubmitPersistence:
    """P1-2 失败测试：会话提交结果须进持久存储，会话结束后仍可读。"""

    def test_session_submit_survives_end_session(
        self, chaos_mock, tmp_path, isolate_db_url, monkeypatch
    ) -> None:
        from bodydonor.app import _get_storage, _register_institution_session
        from bodydonor.config import OnPremLimits
        from bodydonor.dicomweb_client import SeriesRef
        from bodydonor.institution_session import new_institution_session

        m = chaos_mock
        series_uid = m["series_uid"]
        sess = new_institution_session(
            base_url=m["base"],
            tmp_root=tmp_path / "inst-sess",
            limits=OnPremLimits(),
        )
        ref = SeriesRef(m["base"], m["study_uid"], series_uid)
        sess.fetch_series(ref)
        geom = sess.run_geometry_checks(series_uid)
        assert geom is not None and geom["passed"] is True

        _seed_session_series(isolate_db_url, series_uid)
        _register_institution_session(series_uid, sess)

        import bodydonor.nninteractive_backend as nni_backend
        from bodydonor.nninteractive_backend import CorrectionResult

        nifti = sess.materialize_series_nifti(series_uid)
        img = nib.load(str(nifti))

        def fake_correct(image_path, out_dir, prompts, **kwargs):
            arr = np.zeros(img.shape, dtype=np.uint8)
            arr[0:4, 0:4, 10] = 1
            out_dir.mkdir(parents=True, exist_ok=True)
            nib.save(nib.Nifti1Image(arr, img.affine), out_dir / "correction_mask.nii.gz")
            return CorrectionResult(
                job_id=kwargs.get("job_id") or "nni-e2e",
                image_path=str(image_path),
                mask_path=str(out_dir / "correction_mask.nii.gz"),
                sidecar_path=str(out_dir / "correction_source.json"),
                n_target_voxels=16,
                prompts=prompts,
            )

        monkeypatch.setattr(nni_backend, "correct_image", fake_correct)

        with client() as c:
            r_correct = c.post(
                f"/review/{series_uid}/nninteractive-correct",
                json={
                    "prompts": [
                        {"type": "point", "x": 2, "y": 2, "z": 10, "include": True}
                    ],
                    "target_label": 1,
                    "device": "cpu",
                },
            )
        assert r_correct.status_code == 200, r_correct.text

        corr_dir = sess.tmp_root / "nninteractive-correction" / series_uid
        (corr_dir / "correction_source.json").write_text(
            json.dumps(
                {
                    "source": "nninteractive_guided",
                    "target_label": 1,
                    "provenance": {"sessionId": "e2e", "prompts": []},
                }
            ),
            encoding="utf-8",
        )

        mask_arr = np.zeros(img.shape, dtype=np.uint8)
        mask_arr[5:15, 5:15, 5:15] = 1
        sess.store_series_baseline_mask(
            series_uid,
            Path(
                nib.save(nib.Nifti1Image(mask_arr, img.affine), str(tmp_path / "b.nii.gz"))
                or str(tmp_path / "b.nii.gz")
            ).read_bytes(),
        )

        with client() as c:
            r = c.post(
                f"/review/{series_uid}/submit-nni",
                json={
                    "target_label": 1,
                    "prompts": [
                        {
                            "type": "point",
                            "x": 2,
                            "y": 2,
                            "z": 10,
                            "include": True,
                            "class": "label-1",
                        }
                    ],
                    "acceptedClasses": ["label-1"],
                    "sessionId": "e2e",
                },
            )
        assert r.status_code == 200, r.text
        body = r.json()
        mask_key = body["key"]
        reviewed_key = body["provenance"]["labelContract"]["reviewedMaskKey"]

        sess.end_session()

        # P1-2：key 须为相对 key，文件须在持久存储、会话结束后仍可读
        assert not Path(mask_key).is_absolute(), f"mask key 是绝对路径：{mask_key}"
        assert not Path(reviewed_key).is_absolute(), f"reviewed key 是绝对路径：{reviewed_key}"
        st = _get_storage()
        assert st.exists(mask_key), f"会话结束后 mask 不见了：{mask_key}"
        assert st.exists(reviewed_key), f"会话结束后 reviewed mask 不见了：{reviewed_key}"
        assert st.load(reviewed_key)  # 不报 ValueError
        # DB 行须可解析
        from sqlalchemy import select

        from bodydonor import db
        from bodydonor.models import MaskVersion

        engine = db._engine(isolate_db_url)
        try:
            with engine.connect() as conn:
                from sqlalchemy.orm import Session

                s = Session(conn)
                mv = (
                    s.execute(
                        select(MaskVersion)
                        .where(MaskVersion.series_id == series_uid)
                        .order_by(MaskVersion.version.desc())
                        .limit(1)
                    )
                    .scalars()
                    .first()
                )
                s.close()
        finally:
            engine.dispose()
        assert mv is not None
        assert st.load(mv.storage_key)  # DB 行不悬空

    def test_session_review_mask_readable_after_submit(
        self, chaos_mock, tmp_path, isolate_db_url, monkeypatch
    ) -> None:
        """P1-2：submit 后 review_mask 不报绝对 key 的 ValueError，应 200 有内容。"""
        series_uid, _sess, _img, _corr_dir, _body = _session_submit_once(
            chaos_mock, tmp_path, isolate_db_url, monkeypatch
        )
        with client() as c:
            r_mask = c.get(f"/review/{series_uid}/mask.nii.gz")
        assert r_mask.status_code == 200, r_mask.text
        assert len(r_mask.content) > 0

    def test_reviewed_mask_versioned_keys(
        self, chaos_mock, tmp_path, isolate_db_url, monkeypatch
    ) -> None:
        """P2-6：两次提交不同审核区域，reviewedMaskKey 不同，旧字节不被覆盖。"""
        import hashlib

        from bodydonor.app import _get_storage

        series_uid, _sess, img, corr_dir, body1 = _session_submit_once(
            chaos_mock, tmp_path, isolate_db_url, monkeypatch
        )
        key1 = body1["provenance"]["labelContract"]["reviewedMaskKey"]
        st = _get_storage()
        reviewed1_bytes = st.load(key1)  # 当前绝对 key：此处即报 ValueError
        sha1 = body1["provenance"]["labelContract"].get("reviewedMaskSha256")
        assert sha1 is not None, "缺 reviewedMaskSha256"
        assert sha1 == hashlib.sha256(reviewed1_bytes).hexdigest()

        # 第二次修正：直接改写 correction_mask（不同体素），再提交一次
        arr2 = np.zeros(img.shape, dtype=np.uint8)
        arr2[8:10, 8:10, 12] = 1
        nib.save(nib.Nifti1Image(arr2, img.affine), corr_dir / "correction_mask.nii.gz")
        with client() as c:
            r2 = c.post(
                f"/review/{series_uid}/submit-nni",
                json={
                    "target_label": 1,
                    "prompts": [
                        {
                            "type": "point",
                            "x": 2,
                            "y": 2,
                            "z": 10,
                            "include": True,
                            "class": "label-1",
                        }
                    ],
                    "acceptedClasses": ["label-1"],
                    "sessionId": "e2e",
                },
            )
        assert r2.status_code == 200, r2.text
        body2 = r2.json()
        key2 = body2["provenance"]["labelContract"]["reviewedMaskKey"]
        assert key2 != key1, f"两版本同 key：{key1}"
        assert st.load(key1) == reviewed1_bytes, "旧版本字节被覆盖"
        sha2 = body2["provenance"]["labelContract"].get("reviewedMaskSha256")
        assert sha2 is not None
        assert sha2 == hashlib.sha256(st.load(key2)).hexdigest()

    def test_session_image_route_alive(
        self, chaos_mock, tmp_path, isolate_db_url, monkeypatch
    ) -> None:
        """P1-2 image route：会话存活时影像路由返回原影像，会话结束后 404 且报错明确。"""
        series_uid, sess, img, _corr_dir, _body = _session_submit_once(
            chaos_mock, tmp_path, isolate_db_url, monkeypatch
        )
        with client() as c:
            r = c.get(f"/review/{series_uid}/image.nii.gz")
        assert r.status_code == 200, r.text
        assert len(r.content) > 0
        img_path = tmp_path / "got.nii.gz"
        img_path.write_bytes(r.content)
        got = nib.load(str(img_path))
        assert got.shape == img.shape
        assert np.allclose(np.asarray(got.dataobj), np.asarray(img.dataobj))
        assert np.allclose(got.affine, img.affine)

        sess.end_session()
        with client() as c:
            r2 = c.get(f"/review/{series_uid}/image.nii.gz")
        assert r2.status_code == 404
        assert "expired" in r2.json()["detail"]
