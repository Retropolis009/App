from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.health import router as health_router
from app.api.editing_engine import router as editing_engine_router
from app.api.media import router as media_router
from app.api.quality import router as quality_router


app = FastAPI(
    title="AI Video Automation Backend",
    version="0.1.0",
)

# UXP runs in an isolated origin and sends JSON preflights. The API is bound to
# loopback by Electron; CORS here permits local UXP panel origins to reach it.
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["GET", "POST", "OPTIONS"],
    allow_headers=["Content-Type"],
)

app.include_router(health_router)
app.include_router(editing_engine_router)
app.include_router(media_router)
app.include_router(quality_router)
