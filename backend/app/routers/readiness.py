from __future__ import annotations

from fastapi import APIRouter

from app.db import db, normalize_materialized_readiness
from app.services.common import rows
from app.services.readiness import READINESS_SOURCE_LABEL

router = APIRouter(tags=["就绪真源"])


@router.get("/就绪真源")
def readiness_source():
    return {
        "source": "materialized_ready_at",
        "label": READINESS_SOURCE_LABEL,
        "rule": (
            "images.ready_at 是唯一就绪真源；启停写口、舱体镜像列与对读屏均跟此戳。"
            "事件仅作附件，不得通过重放覆盖已刷出的 ready_at。"
        ),
        "track_ready_order_rejection_legal": False,
    }


@router.post("/就绪真源/按戳重放读侧")
def replay_read_models_from_stamp():
    """Rebuild derived labels from the selected source.

    This is not event sourcing. It replays/reprojects read models from the
    materialized stamps and never writes ready_at from the event table.
    """
    with db() as conn:
        normalize_materialized_readiness(conn)
        images = rows(conn.execute("SELECT id, ready_at, pull_state, layers_done, layers_total FROM images ORDER BY id"))
        pods = rows(
            conn.execute(
                """
                SELECT p.id, p.name, p.image_id, p.run_state, i.ready_at
                FROM pods p LEFT JOIN images i ON i.id = p.image_id ORDER BY p.id
                """
            )
        )
    return {
        "ok": True,
        "source": "materialized_ready_at",
        "images": images,
        "pods": pods,
    }
