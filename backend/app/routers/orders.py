from __future__ import annotations

from fastapi import APIRouter
from pydantic import BaseModel

from app.db import db, normalize_materialized_readiness
from app.services.common import now_iso, rows
from app.services.readiness import is_ready

router = APIRouter(tags=["启停单"])


class OrderIn(BaseModel):
    pod_id: int
    action: str  # 启动 | 停止
    target_image_id: int | None = None


def _stored_action(action: str) -> str:
    if action in ("启动", "start", "Start"):
        return "启动"
    if action in ("停止", "stop", "Stop"):
        return "停止"
    return action


def _add_event(conn, order_id: int, stored: str, status: str, note: str, ts: str) -> None:
    conn.execute(
        "INSERT INTO events(kind, ref, detail, at) VALUES (?,?,?,?)",
        ("启停单", str(order_id), f"{stored} → {status} {note}", ts),
    )


def _insert_order(
    conn,
    *,
    pod_id: int,
    stored: str,
    target_image_id: int | None,
    status: str,
    note: str,
    ts: str,
    decision_ready_at: str | None = None,
) -> int:
    cur = conn.execute(
        """
        INSERT INTO start_orders(
            pod_id, action, target_image_id, decision_ready_at,
            status, note, created_at
        ) VALUES (?,?,?,?,?,?,?)
        """,
        (pod_id, stored, target_image_id, decision_ready_at, status, note, ts),
    )
    order_id = int(cur.lastrowid)
    _add_event(conn, order_id, stored, status, note, ts)
    return order_id


@router.get("/启停单")
def list_orders():
    with db(write=False) as conn:
        return rows(
            conn.execute(
                """
                SELECT o.*,
                       p.name AS pod_name,
                       ti.name AS target_image_name,
                       ti.tag AS target_image_tag,
                       ti.ready_at AS target_ready_at,
                       pi.name AS pod_image_name,
                       pi.tag AS pod_image_tag
                FROM start_orders o
                LEFT JOIN pods p ON p.id = o.pod_id
                LEFT JOIN images ti ON ti.id = o.target_image_id
                LEFT JOIN images pi ON pi.id = p.image_id
                ORDER BY o.id DESC
                """
            )
        )


@router.post("/启停单")
def create_order(body: OrderIn):
    # One IMMEDIATE transaction is the start/stop write mouth for readiness.
    # All reads, pod/image/quota mutations, order row, and event attachment
    # either commit together or roll back together.
    with db() as conn:
        result = _create_order(conn, body)
    return result


def _create_order(conn, body: OrderIn) -> dict:
    ts = now_iso()
    pod = conn.execute("SELECT * FROM pods WHERE id=?", (body.pod_id,)).fetchone()
    if not pod:
        return {"错误": "舱体不存在"}

    action = (body.action or "").strip()
    stored = _stored_action(action)
    target_image_id = (
        body.target_image_id if body.target_image_id is not None else pod["image_id"]
    )

    target_img = None
    if target_image_id is not None:
        if stored == "启动":
            normalize_materialized_readiness(conn, int(target_image_id))
        target_img = conn.execute(
            "SELECT * FROM images WHERE id=?", (target_image_id,)
        ).fetchone()
        if target_img is None:
            return {"错误": "目标镜像不存在", "target_image_id": target_image_id}
    decision_ready_at = target_img["ready_at"] if target_img is not None else None

    if stored == "启动":
        if target_image_id is None:
            status, note = "失败", "镜像未就绪"
            order_id = _insert_order(
                conn,
                pod_id=body.pod_id,
                stored=stored,
                target_image_id=None,
                status=status,
                note=note,
                ts=ts,
                decision_ready_at=None,
            )
            return {
                "id": order_id,
                "order_id": order_id,
                "status": status,
                "note": note,
                "target_image_id": None,
                "target_ready_at": None,
                "decision_ready_at": None,
            }

        if not is_ready(target_img):
            status, note = "失败", "镜像未就绪"
            order_id = _insert_order(
                conn,
                pod_id=body.pod_id,
                stored=stored,
                target_image_id=int(target_image_id),
                status=status,
                note=note,
                ts=ts,
                decision_ready_at=decision_ready_at,
            )
            return {
                "id": order_id,
                "order_id": order_id,
                "status": status,
                "note": note,
                "target_image_id": int(target_image_id),
                "target_ready_at": target_img["ready_at"],
                "decision_ready_at": decision_ready_at,
            }

        already_running_same_target = (
            pod["run_state"] == "运行中"
            and pod["image_id"] is not None
            and int(pod["image_id"]) == int(target_image_id)
        )
        need_cpu = float(pod["cpu_quota"])
        need_mem = int(pod["mem_quota_mb"])

        if already_running_same_target:
            # Concurrent/idempotent starts must not allocate the same pod twice.
            status, note = "已完成", "启动成功"
        else:
            q = conn.execute("SELECT * FROM quotas WHERE id=1").fetchone()
            if q is None:
                status, note = "失败", "配额未初始化"
            elif (
                float(q["cpu_used"]) + need_cpu > float(q["cpu_limit"])
                or int(q["mem_used_mb"]) + need_mem > int(q["mem_limit_mb"])
            ):
                status, note = "失败", "配额不足"
            else:
                conn.execute(
                    "UPDATE pods SET run_state=?, image_id=? WHERE id=?",
                    ("运行中", int(target_image_id), body.pod_id),
                )
                conn.execute(
                    "UPDATE quotas SET cpu_used=cpu_used+?, mem_used_mb=mem_used_mb+? WHERE id=1",
                    (need_cpu, need_mem),
                )
                status, note = "已完成", "启动成功"

        order_id = _insert_order(
            conn,
            pod_id=body.pod_id,
            stored=stored,
            target_image_id=int(target_image_id),
            status=status,
            note=note,
            ts=ts,
            decision_ready_at=decision_ready_at,
        )
        return {
            "id": order_id,
            "order_id": order_id,
            "status": status,
            "note": note,
            "target_image_id": int(target_image_id),
            "target_ready_at": target_img["ready_at"],
            "decision_ready_at": decision_ready_at,
        }

    if stored == "停止":
        if pod["run_state"] == "运行中":
            conn.execute(
                "UPDATE pods SET run_state=? WHERE id=?",
                ("已停止", body.pod_id),
            )
            conn.execute(
                "UPDATE quotas SET cpu_used=MAX(0, cpu_used-?), mem_used_mb=MAX(0, mem_used_mb-?) WHERE id=1",
                (float(pod["cpu_quota"]), int(pod["mem_quota_mb"])),
            )
        status, note = "已完成", "停止成功"
        order_id = _insert_order(
            conn,
            pod_id=body.pod_id,
            stored=stored,
            target_image_id=target_image_id,
            status=status,
            note=note,
            ts=ts,
            decision_ready_at=decision_ready_at,
        )
        return {
            "id": order_id,
            "order_id": order_id,
            "status": status,
            "note": note,
            "target_image_id": target_image_id,
            "target_ready_at": decision_ready_at,
        }

    status, note = "失败", f"未知动作:{action}"
    order_id = _insert_order(
        conn,
        pod_id=body.pod_id,
        stored=stored,
        target_image_id=target_image_id,
        status=status,
        note=note,
        ts=ts,
        decision_ready_at=decision_ready_at,
    )
    return {
        "id": order_id,
        "order_id": order_id,
        "status": status,
        "note": note,
        "target_image_id": target_image_id,
        "target_ready_at": decision_ready_at,
    }
