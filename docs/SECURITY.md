# Security model and known gaps

This describes what the repository actually enforces today. It is not a certification.
Anything marked **GAP** is unimplemented or unverified and must not be assumed.

## 1. Deployment shape and threat model

The studio is designed as a **single-operator** tool:

- Pipelines run locally or in GitHub Actions; no multi-tenant hosting, user accounts or
  roles exist.
- The Streamlit dashboard (`dashboard.py`) and the FastAPI backend
  (`backend/api/app.py`) are separate, optional entry points.
- Assets and media come from local files, free providers and generated graphics.

Primary threats considered: leaked credentials, accidental public publishing, duplicated
or ambiguous uploads, path traversal through build evidence, and a compromised or
mistaken provider response. Hosted multi-user abuse is **out of scope** and unsupported.

## 2. Authentication and exposure

| Surface | Behaviour | Status |
|---|---|---|
| Streamlit dashboard | **No authentication.** Anyone who can reach the port controls the local DB, review and (if configured) uploads. | Do not bind it to `0.0.0.0` or expose it. Running it behind a tunnel or on a public host is unsupported. |
| FastAPI backend | Bearer token check (`AI_STUDIO_API_TOKEN`); a token shorter than 32 characters makes it answer `503` instead of running unauthenticated. | Fail-closed; covered by tests. Rate limiting is **GAP**. |
| GitHub Actions | Jobs get short-lived `GITHUB_TOKEN` scoped by `permissions:` in each workflow; release workflows use repository secrets. | Least-privilege per workflow; secret presence is not readable from a normal session. |

## 3. Secrets

- `.env`, `.env.*` (except the example), virtualenvs and local state are git-ignored.
- Credentials are read from the environment. Code passes them to subprocesses through
  environment variables (`GIT_CONFIG_*`), never argv, so they do not appear in process
  listings.
- `scripts/persist_state.py` scrubs token-shaped text from git output before printing and
  never writes credentials into the temporary clone.
- Workflows pass keys only as `env:` entries from `secrets.*`.
- **GAP:** no automated secret scanning (for example gitleaks) runs in CI. A committed
  key would be caught only by review or by the protected-file tests, which do not scan
  for secrets.
- **GAP:** no rotation procedure or credential inventory is documented; rotate any key
  that has ever been pasted into a chat, issue or log.

## 4. Publishing and upload safety

Enforced in code and tested:

1. **Private by default.** Release workflows force `PRIVACY=private`; `ALLOW_PUBLIC_PUBLISH`
   must remain `0`. Public publishing is not an automated action.
2. **Human approval bound to exact bytes.** Review decisions are fingerprinted to the
   package, video SHA-256 and metadata. A changed file invalidates the approval.
3. **Intent before network.** `upload_intent.json` is written atomically before the upload
   call; the ledger and database record a video only after a channel check and a private
   privacy read-back.
4. **Marker search before insert.** A retry searches for the reviewed content marker
   (embedded in the description) and reuses the existing private video instead of
   inserting a duplicate. A marker search that fails is fail-closed.
5. **Channel verification.** When `YT_CHANNEL_ID`/`YT_CHANNEL_HANDLE` are configured, an
   upload refuses a mismatch before sending bytes.
6. **Ambiguity is preserved, not retried blindly.** A failed or unverified upload leaves
   the intent and error evidence; the operator must inspect YouTube Studio first.

**GAP:** no encrypted or off-site storage for upload evidence beyond the run artifact
(90-day retention in the release workflow). **GAP:** locks that serialize builds and
packages are local file locks; separate runners are not mutually excluded. The durable
duplicate record is the `automation-state` ledger (last successful save), plus the remote
marker search.

## 5. Filesystem and archive boundaries

- Build evidence resolves against the build directory; symlinked media or sidecars are
  refused, and nested relative paths are recorded so two files with the same basename
  cannot be confused.
- Review packages stage replacements and restore the previous package on ordinary
  failure rather than overwriting it.
- Recovery archives are ZIP **stored** entries with a manifest of sizes and SHA-256,
  bounded to 4000 files / 4 GiB / 1 MiB manifest, and extract into a staging directory
  before publishing. `.env` and anything outside the registered paths are never archived.
- `restore_drill.py` opens the restored database read-only and never touches live state.

**GAP:** archives are not encrypted and there is no key management or off-site copy.
Anyone with the archive has the project database and media.

## 6. Network and provider trust

- Paid providers are disabled by `FREE_ONLY_MODE` unless explicitly enabled.
- Provider responses are treated as untrusted: media is probed/decoded, hashed and
  recorded; an unusable result is replaced by a labelled local card rather than silently
  reported as real footage.
- **GAP:** outbound URL fetching does not implement a documented SSRF allowlist; treat
  configured source URLs as operator-trusted input.
- **GAP:** dependency scanning is not configured (no Dependabot or equivalent); pins in
  `requirements*.txt` and `scripts/ci/media-tools/requirements.txt` are updated manually.

## 7. Auditability limits

- Local SHA-256 evidence detects accidental change by processes that do not rewrite the
  records too. It is **not** a signature: no key signs the artifacts, and there is no
  trusted timestamp.
- The ledger proves what the code recorded, not the remote state of a video. Only an API
  read-back at the time proves privacy; only a human proves review.
- Actions artifacts and run logs are retained per workflow settings and are not permanent
  evidence storage.

## 8. Reporting a problem

There is no formal security contact or disclosure programme in this repository. Open a
private report to the repository owner rather than a public issue, and do not include
credentials or customer data. If a credential may have leaked, rotate it first.
