from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Query
from pydantic import BaseModel

from app.db import db, normalize_materialized_readiness
from app.services.common import now_iso, rows
from app.services.readiness import (
    READINESS_SOURCE_LABEL,
    image_view,
    is_ready,
)

router = APIRouter(tags=["镜像轨"])


class AdvanceIn(BaseModel):
    steps: int | None = None
    layers_done: int | None = None
    done: int | None = None


@router.get("/镜像")
def list_images():
    with db() as conn:
        # Repair derived labels only. ready_at is never recomputed here.
        normalize_materialized_readiness(conn)
        image_rows = rows(conn.execute("SELECT * FROM images ORDER BY id"))
    return [image_view(row) for row in image_rows]


@router.get("/镜像/{image_id}")
def get_image(image_id: int):
    with db() as conn:
        normalize_materialized_readiness(conn, image_id)
        img = conn.execute("SELECT * FROM images WHERE id=?", (image_id,)).fetchone()
        if not img:
            return {"错误": "镜像不存在"}
        return image_view(img)


@router.get("/镜像/{image_id}/就绪戳")
def readiness_stamp(image_id: int):
    with db(write=False) as conn:
        img = conn.execute("SELECT * FROM images WHERE id=?", (image_id,)).fetchone()
        if not img:
            return {"错误": "镜像不存在"}

        orders = rows(
            conn.execute(
                """
                SELECT o.id, o.pod_id, o.action, o.target_image_id, o.status, o.note,
                       o.created_at, p.name AS pod_name
                FROM start_orders o
                LEFT JOIN pods p ON p.id = o.pod_id
                WHERE o.target_image_id = ?
                ORDER BY o.id DESC
                """,
                (image_id,),
            )
        )
        pods = rows(
            conn.execute(
                "SELECT id, name, image_id, run_state FROM pods WHERE image_id=? ORDER BY id",
                (image_id,),
            )
        )
        events = rows(
            conn.execute(
                """
                SELECT id, kind, ref, detail, at
                FROM events
                WHERE kind = '镜像' AND ref = ?
                ORDER BY id DESC
                LIMIT 30
                """,
                (str(image_id),),
            )
        )

    view = image_view(img)
    return {
        "就绪真源": READINESS_SOURCE_LABEL,
        "image": view,
        "ready": view["ready"],
        "ready_at": view["ready_at"],
        "stamp": view["ready_at"],
        "target_orders": orders,
        "current_pods": pods,
        "event_attachments": events,
        "rule": "ready_at 已落成时，启动不得再以镜像未就绪为由拒绝；事件仅作附件。",
    }


@router.post("/镜像/{image_id}/推进拉取")
def advance_pull(
    image_id: int,
    steps: Annotated[int | None, Query(description="一次推进的层数")] = None,
    layers_done_query: Annotated[int | None, Query(alias="layers_done")] = None,
    done_query: Annotated[int | None, Query(alias="done")] = None,
    body: AdvanceIn | None = None,
):
    # BEGIN IMMEDIATE serializes a pull completion against start/stop writes.
    # The layer update, ready stamp/state, and audit event commit as one ticket;
    # any exception rolls the whole ticket back.
    with db() as conn:
        img = conn.execute("SELECT * FROM images WHERE id=?", (image_id,)).fetchone()
        if not img:
            return {"错误": "镜像不存在"}

        total = int(img["layers_total"])
        current_done = int(img["layers_done"])
        requested_done = (
            body.layers_done if body is not None and body.layers_done is not None
            else layers_done_query if layers_done_query is not None
            else body.done if body is not None and body.done is not None
            else done_query
        )
        requested_steps = (
            body.steps if body is not None and body.steps is not None else steps
        )
        if requested_done is not None:
            requested = max(0, min(int(requested_done), total))
            done = max(current_done, requested)  # layer progress is monotonic
        else:
            step_count = 1 if requested_steps is None else max(0, int(requested_steps))
            done = min(current_done + step_count, total)
        already_ready = is_ready(img)

        if already_ready:
            # The stamp is truth and immutable through repeated progress calls.
            ready = True
            done = total
            ready_at = img["ready_at"]
            state = "已就绪"
        else:
            ready = done >= total
            ready_at = now_iso() if ready else None
            state = "已就绪" if ready else "拉取中"

        conn.execute(
            "UPDATE images SET layers_done=?, pull_state=?, ready_at=? WHERE id=?",
            (done, state, ready_at, image_id),
        )
        conn.execute(
            "INSERT INTO events(kind, ref, detail, at) VALUES (?,?,?,?)",
            (
                "镜像",
                str(image_id),
                f"拉取推进到 {done}/{total}" + ("；就绪戳已落成" if ready_at else ""),
                now_iso(),
            ),
        )
        result = {
            "ok": True,
            "layers_done": done,
            "layers_total": total,
            "ready": ready,
            "ready_at": ready_at,
            "readiness_source": "materialized_ready_at",
        }
    return result
