from __future__ import annotations

from typing import Any, Mapping

# Architecture arm selected for this codebase:
#   the materialized images.ready_at stamp is the sole readiness truth.
# Start/stop writes and every read model follow that stamp. Events remain an
# audit attachment; replaying events must never overwrite a flushed ready_at.
READINESS_SOURCE = "materialized_ready_at"
READINESS_SOURCE_LABEL = "镜像轨物化就绪戳"


def ready_at_of(image: Mapping[str, Any] | None) -> str | None:
    if image is None:
        return None
    try:
        value = image["ready_at"]
    except (KeyError, IndexError, TypeError):
        return None
    return value if isinstance(value, str) and value else None


def is_ready(image: Mapping[str, Any] | None) -> bool:
    """The one readiness predicate used by writes and read projections."""
    return ready_at_of(image) is not None


def display_state(image: Mapping[str, Any] | None) -> str:
    if image is None:
        return "镜像缺失"
    if is_ready(image):
        return "已就绪"
    # A stale '已就绪' label without the stamp is dirty derived state. Under
    # the selected arm it cannot make an order acceptable; project it back to
    # the stamp-derived display without treating layer percentage as truth.
    state = image.get("pull_state")
    return "拉取中" if state == "已就绪" else (state or "未知")


def image_view(row: Mapping[str, Any] | None) -> dict[str, Any]:
    if row is None:
        return {}
    item = dict(row)
    ready = is_ready(item)
    item["ready"] = ready
    item["is_ready"] = ready
    item["image_ready"] = ready
    item["就绪"] = ready
    item["readiness"] = "已就绪" if ready else "未就绪"
    item["就绪戳"] = item.get("ready_at")
    item["readiness_source"] = READINESS_SOURCE
    item["就绪真源"] = READINESS_SOURCE_LABEL
    item["pull_state"] = display_state(item)
    if ready:
        total = int(item.get("layers_total") or 0)
        if total:
            item["layers_done"] = total
    return item
