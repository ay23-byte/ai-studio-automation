# Stage 3 — Intelligent documentary visual production

## Goal
Turn the Stage 2 script/storyboard into a typed, evidence-aware visual plan. The engine is deterministic and offline-safe; it does not invent source records, chart values, maps, footage or animation output.

## Routing contract
- Maps: geographically grounded and date-aware.
- Charts: structured, source-linked numeric values only.
- Timelines: dates/events tied to verified claims.
- Documents: actual captured source pages; never fabricated readable text.
- Archival: identifiable dated items with creator/holding institution and item-level rights.
- Scientific/mechanism diagrams: Manim or a clearly labelled explainer graphic.
- Spatial/physical/astronomical scenes: Blender is the preferred route when a 3D scene is justified and affordable on the runner.
- Real places/processes: specific real footage; unrelated stock is not a fallback.
- Interviews: genuine recordings only.
- AI reconstructions: visibly disclosed and never treated as evidence.
- Presenter: brief accent only.

## Stage 3 contract
`core/documentary_visual_production.py` exposes:
- `route_visual_beat(beat, category)`: normalizes a beat into an explicit production route, rationale, evidence requirements and no-silent-fallback policy.
- `validate_visual_production(shot_plan, assets_by_shot, known_claim_ids=...)`: returns a JSON-serializable shot-level report covering narration anchors, claim references, asset coverage, provenance, rights metadata, chart values, reconstruction disclosure and duplicate content hashes.

Missing assets, missing provenance, unsupported claim references, incomplete evidence rights and undisclosed reconstructions block a shot. Missing narration anchors and duplicate media are review findings. The report always states that metadata screening is not proof of visual relevance, authenticity, factual truth or legal rights; it never authorizes release by itself.

## Runtime constraints
No hosted rendering, paid API, mandatory GPU or new secret is introduced. Manim/Blender are routes, not hard dependencies: if the renderer is unavailable, the beat is explicitly unresolved and must be reviewed rather than silently replaced with generic stock. Shorts and Daily News pipelines are outside scope.

## Acceptance
- Offline tests cover every route's critical evidence requirements.
- A documentary shot without an acquired asset fails visual coverage.
- Evidence-sensitive assets without provenance/rights fail closed.
- Duplicate assets are surfaced, not silently counted as unique coverage.
- AI reconstructions require disclosure.
- The existing final visual-semantic screen and human inspection remain mandatory.
