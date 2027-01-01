# AI Studio production acceptance criteria

Record evidence against a commit and the exact input and output artifacts. Use NOT IMPLEMENTED, IMPLEMENTED, UNIT TESTED, INTEGRATION TESTED, E2E VERIFIED, PRODUCTION VERIFIED or BLOCKED. Provider mocks establish offline integration behavior only.

## M1 project slice

- A project persists after reconnecting to SQLite. Its metadata can be edited and read back.
- Legacy videos retain their IDs, metadata and publication state after schema migration. The online backup opens independently.
- A matching render can be attached to one project and appears in its job list. Invalid IDs, cross-format attempts and attempts to silently move another project's job are rejected.
- The current dashboard can create, update and open a project through the project service. Existing pipelines and release behavior continue to work.

## Per-format production certification

1. Run on the reviewed revision with the actual intended provider configuration. Record the input brief and provider/model identities.
2. Preserve research provenance, claim references, asset rights and script/storyboard validation results.
3. Produce a playable MP4 and capture FFprobe output, caption status and QA tied to its hash.
4. Review voice pronunciation, pacing, visual relevance, captions and links against that specific artifact.
5. Exercise an interrupted build and verify recovery from valid checkpoints.
6. If explicitly authorized, upload privately via the guarded workflow and confirm video ID, target channel and visibility through API read-back.
7. Attach logs or reports with secrets redacted. Repeat for Shorts, documentaries and daily news. Report editorial skips separately from rendered videos.

## M2 local workspace slice

- Authenticated clients can create, read and page through real SQLite projects. Missing credentials and an unconfigured server fail closed.
- Competing edits are rejected with a conflict response. Existing M1 briefs survive the revision migration and pre-migration backup.
- A job is visible only through its associated project. API responses omit local filesystem paths and raw checkpoint details.
- The Projects page displays actual attached-job counts and the selected job's stored stages. Refresh rereads saved data. A missing stage history has an explicit empty state.
- Hosted identity, live job events and a standalone frontend still require their own acceptance tests.

## M3 project workspace slice

- A Shorts or documentary request creates a proposed plan and makes no provider calls.
- Approval records the exact brief revision. A subsequent brief edit blocks execution of the prior plan.
- An action from another project cannot read, approve or run the plan. Concurrent execution attempts produce one provider invocation.
- An approved plan can call only the registered script service. A successful result and each transition remain visible after reload. Provider failures make a failed plan without persisting the raw provider exception.
- The operator can cancel before execution. Execution currently runs synchronously and is bound by the existing script service retries. Durable workers, a cooperative interruption mechanism and hosted project memberships remain future work.
- Daily news uses its existing source verification and editorial workflow.

## M4 local Script Studio slice

- Import a completed workspace draft once and retain the exact original script in version 1.
- Edit or reorder a scene or chapter and open the saved version after reload. A stale editor cannot overwrite a newer version.
- Re-run existing editorial checks against the open script. Incomplete drafts can be saved for correction without inheriting old validation metadata.
- Download script JSON, narration text, Markdown and the evidence dossier.
- Record source and claim decisions for the open version. A claim requires linked reviewed sources and an evidence note before it can be marked verified. Reviews do not carry across revisions.
- Scope versions, edits and decisions to their project. The Script Studio does not run production builds or grant upload approval.

## M5 local Asset Studio slice

- The workspace offers explicit still, footage and voice providers and reports missing local dependencies. Network availability is established separately by a real provider request.
- Successful media is validated, hashed and stored with the actual recorded provider, available source terms and optional storyboard linkage. Draft media remains subject to production rights and editorial review.
- Invalid or missing media produces a failed attempt without a completed preview. Provider output paths and raw exception details do not appear in the UI.
- An audition uses the requested neural engine without adopting a robotic fallback. A valid WAV shows a waveform and a downloadable preview.
- OpenVINO uses a local model. The Studio does not start a paid AI-video API or substitute synthetic media for a request for archival footage.

## M6 local timeline preview slice

- Arrange up to 12 project images or video clips. Trim video, attach one narration track with offset and level, and add timed non-overlapping captions.
- Save the timeline and reopen its historical versions without overwriting edits. Reject assets outside the project, trim ranges outside the source and stale saves.
- Render a 720p portrait or landscape draft using FFmpeg. Probe the video and any requested audio stream before publishing the preview file to the workspace.
- Reuse unchanged visual segments when captions or narration change. Reject media that no longer matches its registered checksum.
- Verify the preview and stateful edit flow with browser and FFmpeg tests. This preview does not confer a production approval.

## M7 local preview worker slice

- Timeline requests persist across dashboard and worker processes. Duplicate active requests reuse the same job. Workers claim at most one active preview per project.
- Persist queued, running, completed, failed and cancelled states and stage history. Reclaim a stopped worker's job after lease expiry, with a bounded attempt count.
- Honour queued cancellation immediately and running cancellation at the next render checkpoint. Superseded claims cannot finalize a preview.
- Run the standalone worker against a saved timeline and inspect the actual MP4. Production builds, provider requests and publishing retain their existing paths.

## M8 local Channel Studio slice

- Select a production job belonging to the active project. Use the same source, quality and exact-file review gates as the production release tools.
- Show the metadata before asking for explicit private-upload confirmation. Repeat the gate and compare the reviewed SHA-256 at upload time. Keep private uploads unscheduled and require the expected channel, upload acceptance and privacy read-back before recording success.
- A failed read-back leaves a local receipt and does not mark the job uploaded. Show an existing video's live channel and privacy separately from the last local receipt.
- Compare two equally long date ranges on the authenticated and configured channel. Keep reported zeros distinct from missing rows and unavailable metrics.
- Test with API response fixtures without creating live uploads. Credentialed upload and analytics evidence remain part of production certification.

## M9 local backup slice

- Create a snapshot with the studio database open. Package completed project assets and existing saved Timeline previews along with SHA-256 checksums.
- Verify the SQLite snapshot, foreign key relationships, media catalog and file contents. Reject changed assets, unsupported entries, damaged archives and output paths that already exist.
- Restore to an isolated directory and reopen the project, Timeline edit decisions and asset without touching the live records. Probe a restored MP4 in the media test.
- Keep secrets files, release artifacts, unrelated media and caches outside the archive. Deployment hardening and recovering full production builds require separate evidence.

## M10 project release evidence slice

- Check a project-scoped job against the original build commit, pipeline job ID and the optional known workflow run ID.
- Hash the registered job video and re-run the shared review contract against the matching package. Require real FFmpeg decoding and the existing human and technical review evidence. Emit a JSON receipt with the artifact hash, QA results and recorded provider identities.
- Block live read-back when artifact or review checks fail. When explicitly requested, read the existing YouTube ID, require verified channel ownership, private unscheduled visibility, completed processing and one matching review marker. Do not create or change a YouTube video.
- Test all three delivery modes with real local FFmpeg and use API fixtures for the remote branch. Record live production runs and recovery drills separately under issue #263 before declaring the whole platform production verified.

## Project thumbnail composition

- Compose a full title over a completed project image and export a decodable 1280 × 720 JPEG. A title that cannot fit fails before a file is saved.
- Reopen a saved design and save a new version. Keep the earlier JPEG and record the parent version, source asset ID, checksum and attribution. Reject cross-project sources and modified background bytes.
- Show a reduced-size preview and optional safe-area guide. The exported JPEG excludes the guide. Backups can restore saved versions from the asset catalog.
- The composition uses images already acquired in Asset Studio. YouTube thumbnail selection and upload from this workspace require a subsequent publishing integration.
