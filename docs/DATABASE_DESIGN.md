# AI Studio database design

The current SQLite store has `videos`, `job_stages`, `topics`, `channel_profiles`, `publish_ledger` and `schema_meta`. Per-job checkpoints and media artifacts also live on disk. Use the existing transaction and online backup functions.

M1 adds `studio_projects` with title, topic, format, language and timestamps. A nullable `videos.project_id` references a project. All historical jobs begin unassigned. A foreign key protects the association and an index supports listing jobs by project. Project edits preserve the job rows. The deployment is still a single trusted local workspace.

Future additions are project memberships, immutable script and edit revisions, asset/provenance records, durable queued jobs, append-only transition events and recorded approvals. Use a storage key and content hash for each artifact. Separate secret references from project metadata. Add PostgreSQL contract tests when a second database adapter exists. Backups for hosted production must cover both metadata and durable media.

M2 adds an integer revision to project briefs. Existing briefs start at revision 1. Edits compare the client's expected revision in the same SQLite write that updates the brief. Checkpoint views expose descriptive stage state and timing from the existing job stage store.

M3 adds a saved project plan and an append-only status history. The plan captures the request, project revision, selected operation, topic, format, language and optional runtime. The planner binds all operations and reads to a project ID. Approval, cancellation, claiming and completion each write an event in the same transaction as the state change. A successful draft is stored as JSON in its plan.

M4 adds immutable numbered script revisions under a completed project plan. The original plan result stays intact. An edit is written against the latest revision under a SQLite writer lock so simultaneous edits cannot overwrite each other. Source and claim decisions belong to one revision. Reopening a source for correction resets previously verified claims that rely on it.

M5 adds project asset attempts with optional script revision and storyboard position, requested provider, prompt, status and a bounded media record. Successful files are stored under `build/studio_assets` by asset ID. An asset can be retrieved only by its owning project. Back up the media directory along with SQLite to preserve previews and downloads.

M6 stores numbered edit decisions per project. Visual ordering, clip in points, narration offsets and caption cues use integer 30 fps frame positions. A save compares the submitted base version with the latest version in a write transaction. FFmpeg outputs and reusable visual segments live under `build/timeline_previews`. Asset hashes are verified before export, and the reusable segments are keyed by source SHA-256, trim, dimensions and render settings.

M7 stores background preview jobs and their append-only activity in SQLite. Each claim has a unique lease token and expiry, renewed at FFmpeg checkpoints. A worker must hold the active lease to finalize and install the verified preview. The queue limits automatic recovery to three attempts and leaves terminal attempts visible to the operator.

M9 uses SQLite's online backup API to create a consistent database snapshot. The recovery archive records the snapshot and completed project assets, along with available saved Timeline previews. Each manifest entry records a SHA-256 checksum and byte count. Asset checksums also have to agree with the database's asset records. Verification checks SQLite integrity and foreign keys. Archives are bounded and restored only into a new directory. This format is scoped to the local project workspace rather than external provider configuration or legacy job output paths.
