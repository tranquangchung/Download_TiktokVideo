"""HTTP API and web page."""
import secrets
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from . import config
from .downloader import find_url
from .jobs import Job, JobBusyError, JobManager, LimitError
from .media import UserError
from .stats import Stats


@asynccontextmanager
async def lifespan(app: FastAPI):
    app.state.jobs = JobManager()
    app.state.stats = Stats(config.STATS_FILE)
    yield
    app.state.jobs.close()


app = FastAPI(title="Flashdown", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)


class JobRequest(BaseModel):
    url: str = Field(max_length=4000)
    first: bool = False
    admin: str = ""


class AdminRequest(BaseModel):
    key: str


def is_admin(key: str) -> bool:
    return bool(config.ADMIN_KEY) and secrets.compare_digest(key.encode(), config.ADMIN_KEY.encode())


def require_job(job_id: str) -> Job:
    job = app.state.jobs.get(job_id)
    if job is None:
        raise HTTPException(404, "This file has expired. Please download it again.")
    return job


@app.get("/")
def index():
    return FileResponse(config.ROOT / "static" / "index.html")


@app.get("/api/stats")
def get_stats():
    return app.state.stats.as_dict()


@app.post("/api/admin")
def check_admin(body: AdminRequest):
    if not is_admin(body.key):
        raise HTTPException(403, "This admin link is not valid.")
    return {"ok": True}


@app.post("/api/jobs")
def create_job(body: JobRequest, request: Request):
    ip = request.headers.get("cf-connecting-ip") or request.client.host
    try:
        url, platform = find_url(body.url)
        return app.state.jobs.create(url, platform, ip, body.first, is_admin(body.admin)).public()
    except UserError as error:
        raise HTTPException(400, str(error))
    except LimitError as error:
        raise HTTPException(429, str(error))


@app.get("/api/jobs/{job_id}")
def get_job(job_id: str):
    return require_job(job_id).public()


@app.get("/api/jobs/{job_id}/file")
def get_file(job_id: str):
    job = require_job(job_id)
    if job.status != "done":
        raise HTTPException(409, "This video is not ready yet.")
    if app.state.jobs.claim_count(job):
        app.state.stats.add(new_person=job.first)
    return FileResponse(app.state.jobs.file(job), media_type="video/mp4", filename=job.filename)


@app.delete("/api/jobs/{job_id}")
def delete_job(job_id: str):
    try:
        app.state.jobs.delete(job_id)
    except JobBusyError:
        raise HTTPException(409, "This video is still being processed and cannot be deleted yet.")
    return {"ok": True}
