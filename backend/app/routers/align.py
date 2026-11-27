from __future__ import annotations

from fastapi import APIRouter

from app.db import db
from app.services.common import row_dict, rows
from app.services.readiness import READINESS_SOURCE_LABEL

router = APIRouter(tags=["对读屏"])


def _stamp_text(ready_at: str | None) -> str:
    return ready_at if ready_at else "就绪戳未落成"


@router.get("/对读")
def align_view():
    with db(write=False) as conn:
        pod_rows = rows(
            conn.execute(
                """
                SELECT p.id, p.name, p.run_state,
                       p.image_id,
                       p.image_id AS current_image_id,
                       pr.color AS probe_color, pr.fail_streak,

                       ci.name AS image_name,
                       ci.tag AS image_tag,
                       ci.ready_at AS image_ready_at,
                       ci.name AS current_image_name,
                       ci.tag AS current_image_tag,
                       ci.ready_at AS current_ready_at,
                       CASE
                         WHEN ci.id IS NULL THEN NULL
                         WHEN ci.ready_at IS NOT NULL THEN '已就绪'
                         WHEN ci.pull_state = '已就绪' THEN '拉取中'
                         ELSE ci.pull_state
                       END AS pull_state,

                       o.id AS last_order_id,
                       o.action AS last_order_action,
                       o.target_image_id,
                       o.status AS last_order_status,
                       o.note AS last_order_note,
                       o.created_at AS last_order_created_at,
                       o.decision_ready_at AS last_decision_ready_at,

                       ti.name AS target_image_name,
                       ti.tag AS target_image_tag,
                       ti.ready_at AS target_ready_at,
                       CASE
                         WHEN ti.id IS NULL THEN NULL
                         WHEN ti.ready_at IS NOT NULL THEN '已就绪'
                         WHEN ti.pull_state = '已就绪' THEN '拉取中'
                         ELSE ti.pull_state
                       END AS target_pull_state

                FROM pods p
                LEFT JOIN probes pr ON pr.pod_id = p.id
                LEFT JOIN images ci ON ci.id = p.image_id
                LEFT JOIN start_orders o ON o.id = (
                  SELECT MAX(id) FROM start_orders WHERE pod_id = p.id
                )
                LEFT JOIN images ti ON ti.id = o.target_image_id
                ORDER BY p.id
                """
            )
        )
        quota_row = conn.execute("SELECT * FROM quotas WHERE id=1").fetchone()
        policy_row = conn.execute("SELECT * FROM restart_policy WHERE id=1").fetchone()

    for item in pod_rows:
        current_ready = item["current_ready_at"] is not None
        target_ready = item["target_ready_at"] is not None
        item["current_image_ready"] = current_ready
        item["target_image_ready"] = target_ready
        # Backward-compatible aliases: the pod's image cell follows the current
        # image's materialized stamp.
        item["image_ready"] = current_ready
        item["ready"] = current_ready
        item["就绪"] = current_ready
        item["当前就绪"] = current_ready
        item["目标就绪"] = target_ready

        current_id = item["current_image_id"]
        target_id = item["target_image_id"]
        if current_id is not None:
            current_cell = (
                f"当前 #{current_id} {item['current_image_name']}:"
                f"{item['current_image_tag']} [{item['pull_state']} · "
                f"{_stamp_text(item['current_ready_at'])}]"
            )
        else:
            current_cell = "当前 未绑定镜像"

        if target_id is not None and target_id != current_id:
            target_cell = (
                f"最新{ item['last_order_action'] }单目标 #{target_id} "
                f"{item['target_image_name']}:{item['target_image_tag']} "
                f"[{item['target_pull_state']} · {_stamp_text(item['target_ready_at'])}]"
            )
            item["image_cell"] = current_cell + " ｜ " + target_cell
        elif target_id is not None:
            item["image_cell"] = (
                current_cell
                + f" ｜ 最新单目标 #{target_id} 与舱体当前镜像一致"
            )
        else:
            item["image_cell"] = current_cell
        item["镜像格"] = item["image_cell"]
        item["镜像"] = item["image_cell"]

    return {
        "就绪真源": READINESS_SOURCE_LABEL,
        "readiness_source": "materialized_ready_at",
        "舱体投影": pod_rows,
        "配额": row_dict(quota_row),
        "重启策": row_dict(policy_row),
    }
