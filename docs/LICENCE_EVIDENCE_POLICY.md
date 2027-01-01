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

## Provider preference: source from what a runner can read

The second half of the decision is where material comes from. `core/licence_access.py` holds a
**measured** table of which pages a CI runner can read, taken from
`docs/audit/licence-page-access.txt` (run 47841960172, `ubuntu-latest`). Re-measure it with
`python scripts/check_licence_access.py`; nothing in the table is a preference.

| Provider | Item page | Licence page | What the review needs |
|---|---|---|---|
| Wikimedia Commons | readable | readable (Creative Commons deed) | live evidence, nothing else |
| Coverr | not measured | readable | live licence, item page unproven |
| Pixabay | **HTTP 403** | **HTTP 403** | the captured-record policy above |
| Openverse | **HTTP 403** | readable (CC deed) | item page blocks it; no policy |

`rank()` turns that into the order every sourcing chain now follows:

0. every page readable — live evidence;
1. nothing measured as refused (partly measured or new);
2. a page refused, but a captured-record policy covers it;
3. a page refused and no policy — needs a human.

So `core/images.still_providers()` now tries **Wikimedia Commons first**, then Pixabay (policy),
then Openverse, instead of Pixabay first; and the stock-video pool keeps **Coverr before
Pixabay** because that order is now measured rather than incidental. A provider that fails or
returns nothing still falls through to the next one, so coverage is unchanged.

### What this does not fix

Video is the remaining gap: with no `COVERR_API_KEY`, the only keyless stock-video provider is
Pixabay, so a daily Short's clips still come from a provider whose pages a runner cannot read —
settled by the captured-record policy rather than live evidence. Closing that gap is an operator
action (configure Coverr) or a sourcing change (a readable keyless video provider), not a code
change in this patch. Wikimedia Commons video is already tried before stock footage and covers
the archival cases where it has the right material.

A still from Wikimedia Commons is also a different thing from a stock photo: it is usually a
real photograph of the actual subject, which is better for a news Short's accuracy but must
still pass the same relevance and visual checks.
