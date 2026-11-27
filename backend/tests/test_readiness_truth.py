from __future__ import annotations

import sqlite3
import time
from concurrent.futures import ThreadPoolExecutor

import pytest

pytest.importorskip("fastapi")
pytest.importorskip("httpx")


@pytest.fixture
def client(tmp_path, monkeypatch):
    db_path = tmp_path / "readiness-truth.db"
    monkeypatch.setenv("PODRIFT_DB", str(db_path))

    from app.seed import seed_if_empty

    seed_if_empty()

    from fastapi.testclient import TestClient
    from app.main import app

    with TestClient(app, raise_server_exceptions=False) as test_client:
        yield test_client


def _connect() -> sqlite3.Connection:
    from app.db import connect

    return connect()


def _image(client, image_id: int) -> dict:
    return next(item for item in client.get("/api/镜像").json() if item["id"] == image_id)


def _pod(client, pod_id: int) -> dict:
    return next(item for item in client.get("/api/舱体").json() if item["id"] == pod_id)


def _align_row(client, pod_id: int) -> dict:
    return next(
        item
        for item in client.get("/api/对读").json()["舱体投影"]
        if item["id"] == pod_id
    )


def test_pull_first_then_start_reuses_one_ready_stamp_everywhere(client):
    for _ in range(2):
        response = client.post("/api/镜像/2/推进拉取")
        assert response.status_code == 200

    advanced = client.post("/api/镜像/2/推进拉取")  # idempotent once ready
    assert advanced.json()["ready"] is True
    stamp = advanced.json()["ready_at"]
    assert stamp

    started = client.post("/api/启停单", json={"pod_id": 2, "action": "启动"})
    assert started.status_code == 200
    body = started.json()
    assert body["status"] == "已完成"
    assert body["target_image_id"] == 2
    assert body["target_ready_at"] == stamp

    image = _image(client, 2)
    pod = _pod(client, 2)
    align = _align_row(client, 2)
    orders = client.get("/api/启停单").json()
    order = next(item for item in orders if item["id"] == body["id"])

    assert image["ready_at"] == stamp
    assert image["pull_state"] == "已就绪"
    assert pod["run_state"] == "运行中"
    assert pod["image_id"] == 2
    assert pod["ready_at"] == stamp
    assert order["target_image_id"] == 2
    assert order["target_ready_at"] == stamp
    assert align["run_state"] == "运行中"
    assert align["current_image_id"] == 2
    assert align["target_image_id"] == 2
    assert align["current_ready_at"] == stamp
    assert align["target_ready_at"] == stamp
    assert align["last_order_status"] == "已完成"

    detail = client.get("/api/镜像/2/就绪戳").json()
    assert detail["ready_at"] == stamp
    assert any(item["id"] == body["id"] for item in detail["target_orders"])


def test_start_first_fails_then_pull_and_retry_succeeds(client):
    first = client.post("/api/启停单", json={"pod_id": 2, "action": "启动"})
    assert first.json()["status"] == "失败"
    assert first.json()["note"] == "镜像未就绪"
    assert first.json()["target_ready_at"] is None

    pod = _pod(client, 2)
    align = _align_row(client, 2)
    assert pod["run_state"] == "已停止"
    assert align["last_order_status"] == "失败"
    assert align["current_image_ready"] is False

    client.post("/api/镜像/2/推进拉取")
    client.post("/api/镜像/2/推进拉取")
    second = client.post("/api/启停单", json={"pod_id": 2, "action": "启动"})
    assert second.json()["status"] == "已完成"

    orders = client.get("/api/启停单").json()
    assert len(orders) == 2
    assert orders[0]["status"] == "已完成"
    assert orders[1]["status"] == "失败"

    align = _align_row(client, 2)
    assert align["last_order_status"] == "已完成"
    assert align["current_image_id"] == align["target_image_id"] == 2
    assert align["current_ready_at"] == align["target_ready_at"]


def test_stamped_track_ready_cannot_be_rejected_under_selected_arm(client):
    stamp = _image(client, 1)["ready_at"]
    assert stamp

    # Corrupt derived fields while leaving the selected truth stamp intact.
    conn = _connect()
    conn.execute("BEGIN IMMEDIATE")
    conn.execute(
        "UPDATE images SET pull_state='拉取中', layers_done=1 WHERE id=1"
    )
    conn.execute("COMMIT")
    conn.close()

    image = _image(client, 1)
    assert image["ready_at"] == stamp
    assert image["ready"] is True
    assert image["pull_state"] == "已就绪"
    assert image["layers_done"] == image["layers_total"]

    source = client.get("/api/就绪真源").json()
    assert source["source"] == "materialized_ready_at"
    assert source["track_ready_order_rejection_legal"] is False

    response = client.post(
        "/api/启停单",
        json={"pod_id": 1, "action": "启动", "target_image_id": 1},
    )
    assert response.json()["status"] == "已完成"
    assert response.json()["target_ready_at"] == stamp


def test_ready_label_without_stamp_is_dirty_and_start_rejects(client):
    conn = _connect()
    conn.execute("BEGIN IMMEDIATE")
    conn.execute(
        "UPDATE images SET pull_state='已就绪', layers_done=layers_total, ready_at=NULL WHERE id=2"
    )
    conn.execute("COMMIT")
    conn.close()

    image = _image(client, 2)
    assert image["ready"] is False
    assert image["pull_state"] == "拉取中"

    # Reading the track repairs the derived label back to the stamp truth.
    conn = _connect()
    raw = conn.execute("SELECT pull_state FROM images WHERE id=2").fetchone()
    conn.close()
    assert raw["pull_state"] == "拉取中"

    rejected = client.post("/api/启停单", json={"pod_id": 2, "action": "启动"})
    assert rejected.json()["status"] == "失败"
    assert rejected.json()["note"] == "镜像未就绪"

    # The dirty full layer count has not secretly created a stamp. Advancing
    # once completes and stamps atomically, after which start is accepted.
    advanced = client.post("/api/镜像/2/推进拉取").json()
    assert advanced["ready"] is True
    accepted = client.post("/api/启停单", json={"pod_id": 2, "action": "启动"})
    assert accepted.json()["status"] == "已完成"


def test_target_image_switch_moves_pod_and_align_to_same_target(client):
    response = client.post(
        "/api/启停单",
        json={"pod_id": 2, "action": "启动", "target_image_id": 1},
    )
    assert response.json()["status"] == "已完成"

    pod = _pod(client, 2)
    align = _align_row(client, 2)
    assert pod["image_id"] == 1
    assert align["current_image_id"] == 1
    assert align["target_image_id"] == 1
    assert "与舱体当前镜像一致" in align["image_cell"]


def test_half_failed_order_rolls_back_pod_quota_order_and_event(client, monkeypatch):
    quota_before = client.get("/api/配额").json()

    import app.routers.orders as orders_router

    def fail_event(*args, **kwargs):
        raise RuntimeError("simulated event-write failure")

    monkeypatch.setattr(orders_router, "_add_event", fail_event)

    response = client.post(
        "/api/启停单",
        json={"pod_id": 1, "action": "启动", "target_image_id": 1},
    )
    assert response.status_code == 500

    conn = _connect()
    pod = conn.execute("SELECT * FROM pods WHERE id=1").fetchone()
    quota = conn.execute("SELECT * FROM quotas WHERE id=1").fetchone()
    order_count = conn.execute("SELECT COUNT(*) AS c FROM start_orders").fetchone()["c"]
    order_events = conn.execute(
        "SELECT COUNT(*) AS c FROM events WHERE kind='启停单'"
    ).fetchone()["c"]
    conn.close()

    assert pod["run_state"] == "已停止"
    assert order_count == 0
    assert order_events == 0
    assert quota["cpu_used"] == quota_before["cpu_used"]
    assert quota["mem_used_mb"] == quota_before["mem_used_mb"]


def test_half_failed_pull_rolls_back_stamp_and_layer_update(client, monkeypatch):
    client.post("/api/镜像/2/推进拉取")  # 2/4 -> 3/4

    import app.routers.images as images_router

    real_now = images_router.now_iso
    calls = 0

    def flaky_now():
        nonlocal calls
        calls += 1
        if calls == 2:  # fail while building the event after UPDATE ran
            raise RuntimeError("simulated half pull failure")
        return real_now()

    monkeypatch.setattr(images_router, "now_iso", flaky_now)
    response = client.post("/api/镜像/2/推进拉取")
    assert response.status_code == 500

    conn = _connect()
    image = conn.execute("SELECT * FROM images WHERE id=2").fetchone()
    pull_events = conn.execute(
        "SELECT COUNT(*) AS c FROM events WHERE kind='镜像' AND ref='2'"
    ).fetchone()["c"]
    conn.close()

    assert image["layers_done"] == 3
    assert image["pull_state"] == "拉取中"
    assert image["ready_at"] is None
    assert pull_events == 1  # only the earlier successful advancement


def test_unbound_pod_failure_response_has_target_stamp_shape(client):
    conn = _connect()
    conn.execute("BEGIN IMMEDIATE")
    cur = conn.execute(
        """
        INSERT INTO pods(name, image_id, run_state, sidecar, cpu_quota, mem_quota_mb)
        VALUES ('ghost', NULL, '已停止', NULL, 0.25, 128)
        """
    )
    pod_id = cur.lastrowid
    conn.execute("COMMIT")
    conn.close()

    response = client.post("/api/启停单", json={"pod_id": pod_id, "action": "启动"})
    body = response.json()
    assert body["status"] == "失败"
    assert body["target_image_id"] is None
    assert body["target_ready_at"] is None
    assert body["decision_ready_at"] is None
    assert body["id"] == body["order_id"]


def test_advance_accepts_query_step_shortcut(client):
    response = client.post("/api/镜像/2/推进拉取?steps=2")
    assert response.status_code == 200
    body = response.json()
    assert body["layers_done"] == 4
    assert body["ready"] is True
    assert body["ready_at"]


def test_order_decision_snapshot_stays_frozen_while_live_stamp_follows_track(client):
    first = client.post("/api/启停单", json={"pod_id": 2, "action": "启动"}).json()
    assert first["order_id"] == first["id"]
    assert first["decision_ready_at"] is None

    client.post("/api/镜像/2/推进拉取?steps=2")

    orders = client.get("/api/启停单").json()
    rejected = next(item for item in orders if item["id"] == first["id"])
    assert rejected["status"] == "失败"
    assert rejected["decision_ready_at"] is None
    # Live read projection intentionally follows the current materialized stamp.
    assert rejected["target_ready_at"] is not None


def test_duplicate_running_start_is_idempotent_for_quota(client):
    client.post("/api/镜像/2/推进拉取?steps=2")
    first = client.post("/api/启停单", json={"pod_id": 2, "action": "启动"})
    assert first.json()["status"] == "已完成"
    quota_after_first = client.get("/api/配额").json()

    second = client.post("/api/启停单", json={"pod_id": 2, "action": "启动"})
    assert second.json()["status"] == "已完成"
    quota_after_second = client.get("/api/配额").json()
    assert quota_after_second["cpu_used"] == quota_after_first["cpu_used"]
    assert quota_after_second["mem_used_mb"] == quota_after_first["mem_used_mb"]

    stopped = client.post("/api/启停单", json={"pod_id": 2, "action": "停止"})
    assert stopped.json()["status"] == "已完成"
    quota_after_stop = client.get("/api/配额").json()
    assert quota_after_stop["cpu_used"] == pytest.approx(1.2)
    assert quota_after_stop["mem_used_mb"] == 768


def test_start_cannot_read_uncommitted_half_ready_stamp(client):
    from app.db import connect
    from app.routers.orders import OrderIn, create_order

    holder = connect()
    holder.execute("BEGIN IMMEDIATE")
    holder.execute(
        """
        UPDATE images
        SET layers_done=layers_total, pull_state='已就绪', ready_at='half-stamp'
        WHERE id=2
        """
    )

    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(create_order, OrderIn(pod_id=2, action="启动"))
        time.sleep(0.5)
        assert not future.done()  # blocked on the writer lock, not reading dirty ready

        holder.execute("ROLLBACK")
        result = future.result(timeout=10)

    holder.close()
    assert result["status"] == "失败"
    assert result["note"] == "镜像未就绪"

    conn = _connect()
    image = conn.execute("SELECT * FROM images WHERE id=2").fetchone()
    pod = conn.execute("SELECT run_state FROM pods WHERE id=2").fetchone()
    conn.close()
    assert image["ready_at"] is None
    assert image["pull_state"] == "拉取中"
    assert pod["run_state"] == "已停止"


def test_concurrent_pull_and_start_have_no_dirty_or_double_readiness(client):
    from app.routers.images import advance_pull
    from app.routers.orders import OrderIn, create_order

    for _ in range(5):
        conn = _connect()
        conn.execute("BEGIN IMMEDIATE")
        conn.execute(
            """
            UPDATE images
            SET layers_done=2, pull_state='拉取中', ready_at=NULL
            WHERE id=2
            """
        )
        conn.execute("UPDATE pods SET run_state='已停止', image_id=2 WHERE id=2")
        conn.execute("DELETE FROM start_orders WHERE pod_id=2")
        conn.execute(
            "UPDATE quotas SET cpu_used=1.2, mem_used_mb=768 WHERE id=1"
        )
        conn.execute("COMMIT")
        conn.close()

        with ThreadPoolExecutor(max_workers=4) as pool:
            futures = [
                pool.submit(advance_pull, 2),
                pool.submit(advance_pull, 2),
                pool.submit(create_order, OrderIn(pod_id=2, action="启动")),
                pool.submit(create_order, OrderIn(pod_id=2, action="启动")),
            ]
            results = [future.result() for future in futures]

        assert all(isinstance(item, dict) for item in results)

        conn = _connect()
        image = conn.execute("SELECT * FROM images WHERE id=2").fetchone()
        pod = conn.execute("SELECT * FROM pods WHERE id=2").fetchone()
        quota = conn.execute("SELECT * FROM quotas WHERE id=1").fetchone()
        orders = conn.execute(
            "SELECT * FROM start_orders WHERE pod_id=2 AND action='启动'"
        ).fetchall()
        conn.close()

        assert image["ready_at"] is not None
        assert image["layers_done"] == image["layers_total"]
        assert image["pull_state"] == "已就绪"

        for order in orders:
            if order["status"] == "已完成":
                assert order["target_image_id"] == 2
                assert image["ready_at"] is not None

        if pod["run_state"] == "运行中":
            assert pod["image_id"] == 2
            assert image["ready_at"] is not None
            # Two concurrent starts of the same pod must allocate at most once.
            assert quota["cpu_used"] == pytest.approx(2.2)
            assert quota["mem_used_mb"] == 1280
        else:
            assert quota["cpu_used"] == pytest.approx(1.2)
            assert quota["mem_used_mb"] == 768
