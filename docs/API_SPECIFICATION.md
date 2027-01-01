# AI Studio API specification

The local API shares the SQLite project service with the Streamlit dashboard. It accepts a single operator bearer token. Job detail exposes persisted checkpoint status and timestamps.

Install the optional API dependencies with `python -m pip install -r requirements-ci.txt -r requirements-api.txt`. Generate a random operator token, export it as `AI_STUDIO_API_TOKEN`, and run:

```bash
python -m uvicorn backend.api.app:app --host 127.0.0.1 --port 8000
```

Use an `Authorization: Bearer <token>` header. Keep the API on loopback. The service rejects unrecognized hosts and returns 503 if the token is missing or shorter than 32 characters. The dashboard accesses the same service directly and needs no API token. Successful responses use JSON and support OpenAPI at `/docs`.

| Implemented endpoint | Request | Result |
|---|---|---|
| GET /api/v1/projects | Optional `before` ID and `limit` (1–100) | Projects in descending ID order and optional `next_cursor` |
| POST /api/v1/projects | Title, topic, format and language | 201 with the persisted brief and revision |
| GET /api/v1/projects/{project_id} | Project ID | Brief and current revision |
| PATCH /api/v1/projects/{project_id} | Title, topic, language and `expected_revision` | Updated brief or 409 if concurrently edited |
| GET /api/v1/projects/{project_id}/jobs | Optional `before` ID and `limit` (1–100) | Associated jobs and optional `next_cursor` |
| GET /api/v1/projects/{project_id}/jobs/{job_id} | Project and job IDs | Job metadata and stage snapshots |

Project format supports `shorts`, `longform` and `news_short`. Narration language supports `english`, `hindi` and `hinglish`. Validation errors omit submitted values. Application errors use an `error` object with numeric `code` and human-readable `message`. A job outside the given project returns 404. The response omits raw provider errors, script inputs and local file paths.

## Planned contracts

- A hosted API needs account authentication, project memberships, role checks, public IDs, request size/rate limits and request IDs.
- Durable worker operations will introduce job submission, an event stream with cursors, cancellation and approvals.
- Keep media behind authorized artifact references and publishing behind the existing private release gate.
