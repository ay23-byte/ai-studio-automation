# AI Studio API specification

Proposed contract for M2. M1 exposes Python service functions from the local dashboard. The routes below are future work.

| Endpoint | Request | Result |
|---|---|---|
| GET /api/v1/projects | Cursor and bounded limit | Project summaries and cursor |
| POST /api/v1/projects | Title, topic, format, language | 201 with project and revision |
| GET /api/v1/projects/{project_id} | Project ID | Project and associated jobs |
| PATCH /api/v1/projects/{project_id} | Editable fields and expected revision | Updated project or 409 on stale revision |
| POST /api/v1/projects/{project_id}/jobs | Operation, validated inputs, idempotency key | 202 with a job ID |
| GET /api/v1/projects/{project_id}/jobs/{job_id} | Project and job IDs | Stage, timestamps, progress and safe output references |
| GET /api/v1/projects/{project_id}/jobs/{job_id}/events | Event cursor | Resumable event stream |
| POST /api/v1/projects/{project_id}/jobs/{job_id}/cancel | Explicit cancellation request | Recorded cancellation request |
| POST /api/v1/projects/{project_id}/jobs/{job_id}/approvals | Decision, reviewed artifact hash and notes | Persisted decision |

Use opaque public identifiers for hosted records. Sessions and roles restrict project access before resource lookup or event streaming. Return a consistent code/message/request-ID error envelope. Return 404 for resources outside the caller's project scope, 422 for invalid input and 429 for enforced limits. Media responses expose authorized identifiers, not filesystem locations. Release stays behind a separate guarded operation.
