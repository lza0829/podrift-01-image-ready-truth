from __future__ import annotations

from fastapi import APIRouter

from app.db import db
from app.services.common import rows

router = APIRouter(tags=["舱体"])


@router.get("/舱体")
def list_pods():
    with db(write=False) as conn:
        pod_rows = rows(
            conn.execute(
                """
                SELECT p.*,
                       i.name AS image_name,
                       i.tag AS image_tag,
                       i.ready_at AS image_ready_at,
                       i.ready_at AS ready_at,
                       CASE
                         WHEN i.id IS NULL THEN NULL
                         WHEN i.ready_at IS NOT NULL THEN '已就绪'
                         WHEN i.pull_state = '已就绪' THEN '拉取中'
                         ELSE i.pull_state
                       END AS pull_state,
                       CASE WHEN i.ready_at IS NOT NULL THEN 1 ELSE 0 END AS image_ready,
                       pr.color AS probe_color,
                       pr.fail_streak
                FROM pods p
                LEFT JOIN images i ON i.id = p.image_id
                LEFT JOIN probes pr ON pr.pod_id = p.id
                ORDER BY p.id
                """
            )
        )
    for item in pod_rows:
        item["image_ready"] = bool(item["image_ready"])
        item["ready"] = item["image_ready"]
        item["就绪"] = item["image_ready"]
        item["current_image_id"] = item["image_id"]
        if item.get("image_name") and item.get("image_tag"):
            item["current_image"] = f"{item['image_name']}:{item['image_tag']}"
        else:
            item["current_image"] = None
    return pod_rows
