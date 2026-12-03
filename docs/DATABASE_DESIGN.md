# AI Studio database design

The current SQLite store has `videos`, `job_stages`, `topics`, `channel_profiles`, `publish_ledger` and `schema_meta`. Per-job checkpoints and media artifacts also live on disk. Use the existing transaction and online backup functions.

M1 adds `studio_projects` with title, topic, format, language and timestamps. A nullable `videos.project_id` references a project. All historical jobs begin unassigned. A foreign key protects the association and an index supports listing jobs by project. Project edits preserve the job rows. The deployment is still a single trusted local workspace.

Future additions are project memberships, immutable script and edit revisions, asset/provenance records, durable queued jobs, append-only transition events and recorded approvals. Use a storage key and content hash for each artifact. Separate secret references from project metadata. Add PostgreSQL contract tests when a second database adapter exists. Backups for hosted production must cover both metadata and durable media.
