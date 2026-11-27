from __future__ import annotations

from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.config import PROJECT_NAME
from app.routers import align, images, orders, pods, policy, probes, quotas, readiness, settings
from app.seed import seed_if_empty


@asynccontextmanager
async def lifespan(_: FastAPI):
    # Re-run on ASGI startup so fixtures that override PODRIFT_DB after import
    # still get schema/seed data when using TestClient as a context manager.
    seed_if_empty()
    yield


seed_if_empty()

app = FastAPI(title=PROJECT_NAME, lifespan=lifespan)
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])
for mod in (images, pods, orders, probes, quotas, policy, align, readiness, settings):
    app.include_router(mod.router, prefix="/api")


@app.get("/api/健康")
def health_check():
    return {"产品": PROJECT_NAME, "状态": "正常"}
