# Motion graphics integration

MG-002/003/004/010: initial offline admission module `src/motion_asset_import.py` validates reviewer-attested rights receipts, attribution, provider domains, local paths and SHA-256 for Vecteezy, Swishy and Animos video exports. Pinterest references are design notes only. This is not a license verification service or a production renderer. Imported assets remain REVIEW until existing media and editorial checks are satisfied.

MG-001: live Vecteezy API discovery/download pending official API access and license verification. No scraping or purchases.

MG-005/006: Remotion/GSAP fixed-template renderer pending dependency/license review and real render tests. Reuse existing bounded renderer launcher and validated scene schema; no model-generated executable code.

MG-007/008/009/011/012: narration synchronization, production routing, existing Manim/Blender integration, rights manifest propagation, media QA and real Shorts/documentary tests remain outstanding. Do not treat this branch as production certified.

No publishing workflow or existing protection is modified. Existing automatic private release behavior requires separate explicit-approval audit before any production dispatch that could upload.

## Project-scoped Vecteezy footage (zero-cost production path)

The common `core.images.fetch_clip` / `core.footage_sources.fetch_documentary_clip` route
now considers already-authorized Vecteezy video exports in the same relevance, provenance,
media, pixel and semantic screening pipeline as other footage. This reaches the standard
Shorts, News asset preparation, and documentary stock-video paths. It does not replace
the code-graphics/Manim/Blender engines or certify cinematic quality.

Configure `VECTEEZY_PROJECT_MANIFEST` as an absolute path to the project's JSON manifest
and `VECTEEZY_PROJECT_ID` as that project's matching identifier. Files must be local to the
manifest directory, silent HD video exports. Each entry must be an exact downloaded item
with a reviewer-attested, project-specific free-use receipt. Never use this as a general
stockpile or add a template of invented approvals to a production manifest.

Manifest structure (values below are placeholders, not an approved receipt):

```json
{
  "project_id": "your-specific-video-project",
  "assets": [
    {
      "provider": "vecteezy",
      "asset_id": "exact-item-id",
      "path": "authorized-clip.mp4",
      "source_url": "https://www.vecteezy.com/video/EXACT-ITEM",
      "title": "Exact item title",
      "description": "What the actual clip shows",
      "tags": ["subject"],
      "creator": "Recorded contributor",
      "licence": "Vecteezy Free License",
      "license_reference": "Exact downloaded item receipt or permission record",
      "reviewer": "Actual rights reviewer",
      "date_downloaded": "YYYY-MM-DD",
      "sha256": "SHA-256 of downloaded bytes",
      "rights_reviewed": false,
      "free_license_confirmed": false,
      "commercial_use_allowed": false,
      "modification_allowed": false,
      "attribution_required": true,
      "attribution": "Actual required credit, including Vecteezy",
      "project_usage_confirmed": false,
      "editorial_only": false,
      "ai_generated": false
    }
  ]
}
```

Confirm each true/false value against the actual usage and licence; the example fails closed.
The current project storage window is at most 30 days from download; remove unused stock
when the project finishes. Do not commit source clips, raw exports, or receipts to a public
repository. Attribution travels into source metadata, licence registers and the hashed review
manifest. The release gate still requires existing independent review and evidence.
Archives cannot be replaced by this stock provider. Unconfigured/expired/unusable exports
fall back to the other existing providers rather than purchasing anything.

Official documentation: https://www.vecteezy.com/developers and
https://www.vecteezy.com/licensing-agreement. A live API client remains **unimplemented**:
the official free-tier account, current API contract, credentials, and explicit project-specific
rights evidence were not available to verify. No network scrape, download, quota consumption,
or paid calls are performed by this adapter. The tests use local synthetic media, not actual
Vecteezy footage.
