from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.config import load_local_env

load_local_env()

from app.api.health import router as health_router
from app.api.editing_engine import router as editing_engine_router
from app.api.media import router as media_router
from app.api.quality import router as quality_router
from app.api.render import router as render_router


app = FastAPI(
    title="THEPODPRODUCTION Backend",
    version="0.1.0",
)

# Premiere CEP (file://) and UXP panels run in isolated origins and send JSON
# preflights. The API is bound to loopback by Electron; CORS permits local panel origins.
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["GET", "POST", "DELETE", "OPTIONS"],
    allow_headers=["Content-Type"],
)

app.include_router(health_router)
app.include_router(editing_engine_router)
app.include_router(media_router)
app.include_router(quality_router)
app.include_router(render_router)
