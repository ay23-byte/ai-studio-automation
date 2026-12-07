# Licence evidence policy: hashed provider records

Decision (owner, 2026-12): **an unattended release may accept licence evidence that the
build captured and hashed, for providers whose licence pages refuse CI runners.**
Implemented in `core/licence_evidence.py`; recorded here because it narrows what the rights
gate demands, and a future reader must be able to see exactly how far it goes.

## What problem this solves

The rendered release review confirms each source asset's licence by reading its rights page
at review time. Pixabay answers **HTTP 403** to GitHub runners — measured on run
`47817243073`: every photo page, the video page and `pixabay.com/service/license-summary/`
(`docs/audit/diag-review-fix-47817243073.txt`). The build itself fetched those same items
from `pixabay.com/api/` hours earlier without trouble, because the API is open to runners
and only the website is blocked. Without a substitute, no Pixabay-sourced Short can ever be
certified unattended.

## What is accepted, and only this

For a provider in `core/licence_evidence.PROVIDERS` (currently **Pixabay only**), the build
records a small provider record for each source asset and stores it in the manifest under
`rights.captured_evidence`:

| Field | Meaning |
|---|---|
| `provider`, `licence`, `terms_url` | must equal the policy's values exactly |
| `page_url` | the item's public page from the provider's API; must not be a search page |
| `asset_id`, `creator` | what the provider's API returned, when it returned them |
| `date_accessed` | the build's access date (ISO) |
| `policy` | `provider-api-record/1` |
| `record_sha256` | SHA-256 of the record's own canonical JSON |

The review accepts that record **only when the live page cannot be read** and every check
passes: policy match, exact licence label and licence URL, a real item page, an access date,
an intact `record_sha256`, and a manifest whose fingerprint still matches — the manifest
identity check refuses an edited package before any of this is consulted, so a captured
record cannot be edited after the build.

Every URL settled this way is written to the review receipt as `captured_rights_pages`
(provider, licence, capture date, record digest) and to the release report's *automated
review* check. A live, readable page always takes precedence and nothing is marked captured.

## What it does not do

- It does not make an asset pass whose licence is clearly unusable: `rights_evidence_problems`
  and `core/asset_licensing.licence_is_usable` still run on the recorded licence.
- It does not make `facts` pass. Claims still need a verbatim quote from a publisher page the
  review can read.
- It does not certify anything by itself. The package's `qa/*.json` must still reach a
  definitive `PASS`, which for `daily_news` means the rendered clip review passes too.
- It cannot detect a provider changing its terms after the build. The record is a statement
  captured at build time, not a live reading of the licence page, and the receipt says so.
- It cannot be extended silently: adding a provider means adding an entry with a written
  rationale, and that is a rights decision reviewed like any other.

## Removing it

Delete the provider's entry from `PROVIDERS`. Packages then stop carrying records for it,
and its rights pages become unverifiable again, which keeps its assets unpassed and the
release refused. No other change is needed.
