# AI Studio master prompt status

This table records the implemented slices on `62bbdd2`, after M10 PR #351. Evidence applies to the named capability. Open pull requests are identified separately.

| Master module | Existing implementation and evidence | Open work |
|---|---|---|
| A Dashboard | IMPLEMENTED. Streamlit projects and job inventory use persisted data. | Unified live operations, actual usage and cost metrics, and the advanced workspace layout. |
| B AI workspace | UNIT TESTED. A versioned project brief can authorize a stored script plan that invokes the script engine. | Durable project-wide orchestration, conversational context and per-stage tools. |
| C Research | INTEGRATION TESTED. Documentary source retrieval, claim audits, and project version evidence review exist. | A unified dossier for all formats, cross-source conflict resolution and numeric claim review. |
| D Script | INTEGRATION TESTED. Script Studio saves revisions, validates, reorders and exports. | Chapter-level regeneration, richer editing controls and provider evidence on current main. |
| E Storyboard | UNIT TESTED. Scene and chapter ordering is revisioned. Asset requests can use a storyboard entry. | Dedicated visual editor, scene replacement and synchronization with a production timeline. |
| F Image | UNIT TESTED. Project asset adapters persist concrete files and available provenance. | Live provider evidence, variations, image-to-image and capability discovery. |
| G Video | INTEGRATION TESTED. Archival and footage adapters, optional OpenVINO and FFmpeg checks exist. | Live generative-video examples, scene-level orchestration and real Wan2.1 documentary integration. |
| H Voice | PRODUCTION VERIFIED for Chatterbox synthesis on the archived Shorts below. Auditions and pronunciation overrides are implemented. | Fresh private-reference run, human pronunciation and pacing review, and chapter-level audio editing. |
| I Editor | INTEGRATION TESTED. Versioned timelines render measured FFmpeg previews with visually scoped assets, narration and captions. | Final multi-track editing and export, advanced audio mix, overlays, and Playwright coverage. |
| J Thumbnail | IMPLEMENTED. The production pipeline has an existing thumbnail compositor and uploader. | [PR #354](https://github.com/ay23-byte/ai-studio-automation/pull/354) adds local editing, version history and export. Guarded thumbnail selection and upload from the workspace remain open. |
| K Brand | IMPLEMENTED. Channel profiles are persisted and visible with production jobs. | Versioned brand media and consistent application across all three engines. |
| L Publishing | PRODUCTION VERIFIED for historical General Shorts and daily news private uploads below. Current project-scoped release checks and evidence CLI have offline coverage. | A fresh exact-artifact approval and read-back on the current implementation for all modes. |
| M Analytics | UNIT TESTED. Channel Studio compares real API response shapes and keeps zero separate from unavailable. | Credentialed analytics run, video breakdowns and report history. |
| N Assets | INTEGRATION TESTED. Project media, hashes, provenance and verified backup and restore exist. | Cross-project reusable collections, indexing and retention policies. |
| O Settings | IMPLEMENTED. GitHub secrets and environment configuration support provider health and model settings. | Unified secret-reference management, limits, cost tracking and error history. |

## Recorded production runs

Both historical short-form packages were downloaded from GitHub Actions and decoded locally using FFmpeg. Both contained playable 1080×1920 H.264 video with stereo AAC. The SHA-256 of each package MP4 matched its package summary. The package technical check was PASS and the package review status was REVIEW_REQUIRED in both cases, with human audio, caption, semantic and asset checks outstanding. The guarded workflow receipts separately reported private uploads, verified privacy and completed processing. These are older workflow results. Neither receipt establishes that human review was completed.

| Format | Recorded result | Limit |
|---|---|---|
| General Shorts | [Run 46003301985](https://github.com/ay23-byte/ai-studio-automation/actions/runs/46003301985), commit `f3fb318`, 26.67 seconds, Chatterbox Hinglish, no fallback. Package MP4 SHA-256 `ec36df08b018d1ac31e2eef0b0d0b84c8bd59fb164eb8b0c7536380db340ffc4`. | Later [run 47024098304](https://github.com/ay23-byte/ai-studio-automation/actions/runs/47024098304) failed to read the private voice repository. [PR #353](https://github.com/ay23-byte/ai-studio-automation/pull/353) diagnoses the failure. Fresh output with the requested private narrator depends on runner access. |
| Daily news | [Run 47008820498](https://github.com/ay23-byte/ai-studio-automation/actions/runs/47008820498), commit `c4b7fb0`, 34.93 seconds, Chatterbox Hinglish, no fallback. Package MP4 SHA-256 `13db56351c8574218d1fc1aeb99a9d5c6b1bcf5e886d75626ae783774fcaedb6`. | The release receipt provides historical read-back. Fresh provider, exact approval and current-release evidence are still required. |
| Documentary | [Run 47120731351](https://github.com/ay23-byte/ai-studio-automation/actions/runs/47120731351) was started from a same-repository review-only pull request. | Verify the completed MP4, provenance, minimum quality, captions, pronunciation, and human decisions. Record a separate authorized private read-back when available. |

## Cross-cutting release blockers

- Exercise production recovery using real inputs. [PR #355](https://github.com/ay23-byte/ai-studio-automation/pull/355) checks output bytes at resume and protects completed jobs. Hosted restart recovery remains unverified.
- Verify a deployment with hosted authentication, roles, project membership checks, request limits, and secure secret references. PostgreSQL and object storage support remain open.
- Track the cross-format production acceptance evidence in [issue #263](https://github.com/ay23-byte/ai-studio-automation/issues/263).
