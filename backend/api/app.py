"""Versioned API for the trusted local AI Studio workspace."""

import os
import secrets
from typing import Annotated, Literal

from fastapi import Depends, FastAPI, HTTPException, Path, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, ConfigDict, Field, StringConstraints
from starlette.middleware.trustedhost import TrustedHostMiddleware

from core import projects

Id = Annotated[int, Path(ge=1, le=2**63 - 1)]
Cursor = Annotated[int | None, Query(ge=1, le=2**63 - 1)]
Limit = Annotated[int, Query(ge=1, le=100)]
Title = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
Topic = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000)]
Language = Literal["english", "hindi", "hinglish"]
Format = Literal["shorts", "longform", "news_short"]

app = FastAPI(title="AI Studio Local API", version="1.0")
app.add_middleware(TrustedHostMiddleware, allowed_hosts=["localhost", "127.0.0.1", "[::1]"])
bearer = HTTPBearer(auto_error=False)


class Brief(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: Title
    topic: Topic
    language: Language


class ProjectCreate(Brief):
    format: Format


class ProjectEdit(Brief):
    expected_revision: Annotated[int, Field(strict=True, ge=1, le=2**63 - 1)]


class ProjectOut(ProjectCreate):
    id: int
    revision: int
    created_at: str
    updated_at: str


class ProjectPage(BaseModel):
    items: list[ProjectOut]
    next_cursor: int | None


class JobOut(BaseModel):
    id: int
    title: str | None
    status: str | None
    language: str | None
    quality_status: str | None
    created_at: str | None
    youtube_id: str | None


class StageOut(BaseModel):
    stage: str
    status: str
    attempt: int
    started_at: str | None
    finished_at: str | None
    duration_seconds: float | None


class JobDetail(JobOut):
    stages: list[StageOut]


class JobPage(BaseModel):
    items: list[JobOut]
    next_cursor: int | None


def require_operator(credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)]) -> None:
    token = os.environ.get("AI_STUDIO_API_TOKEN", "")
    if len(token) < 32:
        raise HTTPException(503, "Configure an API token before using the service.")
    if credentials is None or not secrets.compare_digest(credentials.credentials.encode(), token.encode()):
        raise HTTPException(401, "Valid bearer credentials are required.", headers={"WWW-Authenticate": "Bearer"})


@app.exception_handler(HTTPException)
async def http_error(_: Request, exc: HTTPException) -> JSONResponse:
    return JSONResponse({"error": {"code": exc.status_code, "message": exc.detail}}, exc.status_code,
                        headers=exc.headers)


@app.exception_handler(RequestValidationError)
async def invalid_request(_: Request, __: RequestValidationError) -> JSONResponse:
    return JSONResponse({"error": {"code": 422, "message": "Invalid request fields."}}, 422)


@app.exception_handler(projects.ProjectNotFound)
async def not_found(_: Request, exc: projects.ProjectNotFound) -> JSONResponse:
    return JSONResponse({"error": {"code": 404, "message": str(exc)}}, 404)


@app.exception_handler(projects.ProjectConflict)
async def conflict(_: Request, exc: projects.ProjectConflict) -> JSONResponse:
    return JSONResponse({"error": {"code": 409, "message": str(exc)}}, 409)


operator = [Depends(require_operator)]


def _page(rows: list[dict], limit: int) -> dict:
    items = rows[:limit]
    return {"items": items, "next_cursor": items[-1]["id"] if len(rows) > limit else None}


@app.get("/api/v1/projects", response_model=ProjectPage, dependencies=operator)
def list_projects(before: Cursor = None, limit: Limit = 25):
    return _page(projects.list_projects(before=before, limit=limit + 1), limit)


@app.post("/api/v1/projects", response_model=ProjectOut, status_code=201, dependencies=operator)
def create_project(body: ProjectCreate):
    project_id = projects.create_project(body.title, body.topic, body.format, body.language)
    return projects.get_project(project_id)


@app.get("/api/v1/projects/{project_id}", response_model=ProjectOut, dependencies=operator)
def get_project(project_id: Id):
    return projects.get_project(project_id)


@app.patch("/api/v1/projects/{project_id}", response_model=ProjectOut, dependencies=operator)
def edit_project(project_id: Id, body: ProjectEdit):
    return projects.update_project(
        project_id, body.title, body.topic, body.language, expected_revision=body.expected_revision,
    )


@app.get("/api/v1/projects/{project_id}/jobs", response_model=JobPage, dependencies=operator)
def list_jobs(project_id: Id, before: Cursor = None, limit: Limit = 25):
    projects.get_project(project_id)
    return _page(projects.list_project_jobs(project_id, before=before, limit=limit + 1), limit)


@app.get("/api/v1/projects/{project_id}/jobs/{job_id}", response_model=JobDetail, dependencies=operator)
def get_job(project_id: Id, job_id: Id):
    return projects.get_project_job(project_id, job_id)
