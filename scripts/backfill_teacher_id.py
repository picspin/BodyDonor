"""N1-6 一次性回填：按 teacher_id 语义给已有 DecisionTrace 行补 teacher_id。

语义（与 qc_pipeline._teacher_id_for_mask 同一口径，F4 修正后）：
- input_refs.mask_version_id -> MaskVersion.created_by 解析：
  - 教师产物：规范形 "{registry_id}:{task}" 原样；legacy "{registry_id}-{task}"
    （TOT-2 前历史行）→ "{registry_id}:{task}"。
  - nnInteractive 产物（review-ui-submit-nni）：teacher_id = 基线教师身份
    （基线 MaskVersion.created_by）。生产库 decision_traces 现为 0 行、
    nnInteractive 行解析需按 series 逐行查基线，此处不做 DB 查询 → 保持
    None（不猜教师、不回退版本号字符串）；生产路径由 qc_pipeline 运行时解析。
  - review-ui / review-ui-propagate / NULL → 不填（非教师产物，不冒充）。

用法（主 .venv + PYTHONPATH=src）：
  PYTHONPATH=src ~/work/BodyDonor/.venv/bin/python scripts/backfill_teacher_id.py \
      [--db sqlite:///~/work/BodyDonor/bodydonor.db] [--dry-run]

幂等：teacher_id 已非空的行跳过；只补 NULL 行。已提交（可复现）。
"""

from __future__ import annotations

import argparse

from bodydonor import db
from bodydonor.models import DecisionTrace, MaskVersion
from bodydonor.qc_pipeline import _teacher_id_for_mask


def main() -> int:
    import io
    import sys

    if sys.stdout.encoding and sys.stdout.encoding.lower() != "utf-8":
        sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")  # type: ignore[assignment]

    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default=None, help="数据库 URL（默认 settings.database.url）")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    from bodydonor.app import settings

    url = args.db or settings.database.url
    engine = db._engine(url)
    filled = skipped = no_mask = 0
    try:
        with db.write_lock, engine.connect() as conn:
            from sqlalchemy.orm import Session

            s = Session(conn)
            try:
                mv_map = {
                    mv.mask_version_id: mv for mv in s.query(MaskVersion).all()
                }
                rows = s.query(DecisionTrace).all()
                for t in rows:
                    if t.teacher_id is not None:
                        skipped += 1
                        continue
                    mv = mv_map.get(t.mask_version_id)
                    if mv is None:
                        no_mask += 1
                        continue
                    tid = _teacher_id_for_mask(mv)
                    if tid is not None:
                        t.teacher_id = tid
                        filled += 1
                if args.dry_run:
                    s.rollback()
                else:
                    s.commit()
            finally:
                s.close()
    finally:
        engine.dispose()
    print(f"filled={filled} skipped={skipped} no_mask={no_mask} dry_run={args.dry_run}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
