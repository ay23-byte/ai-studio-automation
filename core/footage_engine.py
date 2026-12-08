"""Multi-source footage engine: search every provider, rank one pool, validate, select.

One scene is served like this:

1. Every enabled provider is searched at the same time, each in its own worker
   and each inside its own time budget. A provider that is slow, rate limited or
   offline costs the scene nothing but its own results.
2. All leads go into one pool. The same item found twice (by two queries, or by
   two providers pointing at one file) is kept once.
3. Leads are filtered by the single licence policy in ``core.footage_licence``
   and by relevance to the scene, then ranked by relevance, technical quality,
   licence clarity and how much of the documentary each provider already supplied.
4. Candidates are downloaded in rank order. A file counts only after ffprobe
   validation; a file whose content was already used in this documentary is
   refused.
5. When nothing qualifies the scene is reported as ``needs_manual_review``.
   Unrelated footage is never substituted.

Search success alone is never treated as working footage.
"""
from __future__ import annotations

import os
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, wait
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from core.footage_licence import PUBLISHABLE_STATES, classify_licence, provenance_gaps
from core.footage_report import ProviderReport, current_report, provider_scope, redact

HASH_PREFIX = "sha256:"


def _number(name: str, default: float) -> float:
    try:
        return float(os.getenv(name, "") or default)
    except ValueError:
        return float(default)


@dataclass
class Provider:
    """One footage source behind the common interface.

    ``search(query)`` returns ``[(media_url, metadata), ...]``. ``status()``
    returns ``(enabled, auth_status, reason)`` without making a request.
    ``after_download(metadata)`` is called once a file from this provider has
    been validated and selected (for example Coverr's required download ping).
    """
    name: str
    search: Callable[[str], list]
    kind: str = "archive"            # archive | stock
    status: Callable[[], tuple] = field(default=lambda: (True, "not_required", ""))
    after_download: Callable[[dict], None] | None = None
    min_relevance: float | None = None


def _picture_problem(path) -> str | None:
    """Why a downloaded file would fail the picture audit (black, blank, clipped), or None.

    ``FOOTAGE_PICTURE_CHECK=0`` switches the check off. It never raises: a file that cannot be
    measured is left to the media validator.
    """
    if os.getenv("FOOTAGE_PICTURE_CHECK", "1").strip().lower() in {"0", "false", "no", "off"}:
        return None
    try:
        from core.visual_consistency import media_picture_problem
        return media_picture_problem(path, window_seconds=_number("LONGFORM_MAX_SHOT_SECONDS", 12) or None)
    except Exception:
        return None


def identity_of(metadata: dict, url: str = "") -> str:
    return f"{metadata.get('provider')}:{metadata.get('asset_id') or url}"


def canonical_url(url: str) -> str:
    """Media URL without scheme, tracking parameters or credentials, for duplicate detection."""
    from urllib.parse import parse_qsl, urlencode, urlsplit
    parts = urlsplit(str(url or ""))
    keep = [(key, value) for key, value in parse_qsl(parts.query)
            if not key.lower().startswith("utm_") and key.lower() not in {"api_key", "key", "token", "wskey"}]
    return f"{parts.netloc.lower()}{parts.path}" + (f"?{urlencode(keep)}" if keep else "")


def provider_usage(used_ids) -> Counter:
    """How many scenes of this documentary each provider already supplied."""
    counts: Counter = Counter()
    for entry in used_ids or ():
        text = str(entry)
        if text.startswith(HASH_PREFIX) or ":" not in text:
            continue
        counts[text.split(":", 1)[0].strip().lower()] += 1
    return counts


def technical_points(metadata: dict) -> float:
    """0..1 from the size the provider declared; unknown sizes get a neutral 0.4."""
    width = int(metadata.get("declared_width") or metadata.get("width") or 0)
    height = int(metadata.get("declared_height") or metadata.get("height") or 0)
    if not width or not height:
        return 0.4
    short = min(width, height)
    if short >= 1080:
        return 1.0
    if short >= 720:
        return 0.8
    if short >= 480:
        return 0.55
    if short >= 360:
        return 0.4
    return 0.2


def rank_score(relevance: float, metadata: dict, usage: Counter, total_selected: int,
               scene_match: float = 0.0) -> dict:
    """Composite rank. Relevance dominates; the other terms only order close candidates.

    ``scene_match`` is how much of the scene description the item's own text covers,
    so of two items matching the search words the one about this scene ranks first.
    """
    technical = technical_points(metadata)
    licence = 1.0 if metadata.get("licence_state") == "eligible" else 0.7
    share = (usage.get(str(metadata.get("provider") or "").strip().lower(), 0) / total_selected
             if total_selected else 0.0)
    diversity_weight = _number("FOOTAGE_DIVERSITY_WEIGHT", 0.25)
    score = (0.55 * relevance + 0.15 * scene_match + 0.18 * technical + 0.05 * licence
             - diversity_weight * share)
    return {"rank_score": round(score, 4), "relevance": round(relevance, 3),
            "scene_match": round(scene_match, 3), "technical": technical,
            "licence_clarity": licence, "provider_share_before": round(share, 3)}


def _search_one(provider: Provider, queries: list[str], report: ProviderReport, budget: float) -> list:
    """Run every query against one provider, inside that provider's time budget."""
    leads, started, errors = [], time.monotonic(), 0
    with provider_scope(provider.name, report):
        for query in queries:
            if time.monotonic() - started > budget:
                report.fail(provider.name, f"search budget of {budget:.0f}s used up; remaining queries skipped",
                            search_status="partial_timeout")
                break
            report.add(provider.name, "searches")
            try:
                found = provider.search(query) or []
                errors = 0
            except Exception as exc:  # one catalogue failing must not stop the others
                errors += 1
                report.fail(provider.name, f"{type(exc).__name__}: {exc}", search_status="error")
                print(f"  footage provider skipped ({provider.name}): {type(exc).__name__}: {redact(exc)}")
                if errors >= 2:
                    break  # failing the same way twice in a row; stop asking for this scene
                continue
            for url, metadata in found:
                if isinstance(url, str) and isinstance(metadata, dict):
                    leads.append((query, url, metadata))
    return leads


def search_all(providers: list[Provider], queries: list[str], report: ProviderReport) -> list:
    """Search all enabled providers concurrently. Returns ``[(provider, query, url, metadata)]``."""
    active = []
    for provider in providers:
        try:
            enabled, auth_status, reason = provider.status()
        except Exception as exc:
            enabled, auth_status, reason = False, "unknown", f"{type(exc).__name__}: {exc}"
        entry = report.provider(provider.name)
        if entry["auth_status"] != "rejected":
            report.set(provider.name, auth_status=auth_status)
        if not enabled:
            report.set(provider.name, enabled=False, disabled_reason=reason,
                       search_status=entry["search_status"] if entry["search_status"] != "not_attempted" else "skipped")
            continue
        report.set(provider.name, enabled=True)
        active.append(provider)
    if not active or not queries:
        return []
    budget = _number("FOOTAGE_PROVIDER_SEARCH_SECONDS", 60)
    workers = int(max(1, min(len(active), _number("FOOTAGE_SEARCH_WORKERS", 8))))
    pool = ThreadPoolExecutor(max_workers=workers, thread_name_prefix="footage-search")
    futures = {pool.submit(_search_one, provider, queries, report, budget): provider for provider in active}
    # A request already in flight when the budget ends is allowed to finish its timeout.
    done, pending = wait(futures, timeout=budget + _number("FOOTAGE_SEARCH_GRACE_SECONDS", 45))
    pool.shutdown(wait=False, cancel_futures=True)
    leads = []
    for future in done:
        provider = futures[future]
        try:
            found = future.result()
        except Exception as exc:
            report.fail(provider.name, f"{type(exc).__name__}: {exc}", search_status="error")
            continue
        entry = report.provider(provider.name)
        if entry["search_status"] in ("not_attempted", "skipped"):
            report.set(provider.name, search_status="ok" if found else "no_results")
        elif found:
            report.set(provider.name, search_status="ok")
        report.add(provider.name, "downloadable_candidates", len(found))
        leads.extend((provider, query, url, metadata) for query, url, metadata in found)
    for future in pending:
        report.fail(futures[future].name, "search did not finish inside the time budget; results ignored",
                    search_status="timeout")
    return leads


def _candidate_frames(path: Path, out_dir: Path) -> list[Path]:
    """Sample the candidate across its length, not just its first frame.

    The first frame of a stock or archival clip is frequently a fade, a slate or a title
    card. Screening only that frame told the visual model the clip was about a black
    rectangle: documentary run 47511275321 recorded repeated "candidate vision mismatch
    (0.00)" rejections for clips whose own records named the right subject. Three frames
    spread through the clip show what a viewer would actually see, in both directions — a
    good clip stops being refused for its opening frame, and a clip that starts on subject
    and then cuts to something else stops being accepted for it.
    """
    import subprocess
    from core.ffmpeg_utils import ffmpeg_bin, ffprobe_bin

    duration = 0.0
    try:
        raw = subprocess.check_output(
            [ffprobe_bin(), "-v", "error", "-show_entries", "format=duration",
             "-of", "default=noprint_wrappers=1:nokey=1", str(path)],
            stderr=subprocess.DEVNULL, text=True, timeout=30).strip()
        duration = max(float(raw), 0.1)
    except Exception:
        duration = 0.0
    offsets = [duration * share for share in (0.15, 0.50, 0.85)] if duration else [0.0]
    frames = []
    for index, offset in enumerate(offsets):
        target = out_dir / f"candidate_{index + 1}.jpg"
        try:
            subprocess.run([ffmpeg_bin(), "-y", "-ss", f"{offset:.3f}", "-i", str(path),
                            "-frames:v", "1", "-q:v", "3", str(target)],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                           check=True, timeout=30)
            if target.is_file() and target.stat().st_size > 1000:
                frames.append(target)
        except Exception:
            continue
    return frames


def _vision_candidate_problem(path: Path, scene_prompt: str) -> str | None:
    """Reject downloaded candidates whose pixels contradict the shot brief."""
    if os.getenv("FOOTAGE_CANDIDATE_VISION_SCREENING", "1").strip().lower() in {"0", "false", "no", "off"}:
        return None
    from core.config import GEMINI_API_KEY
    if not GEMINI_API_KEY:
        # Non-release/offline runs may still build diagnostics. The final
        # autonomous release gate independently requires every shot to have
        # confirmed semantic screening, so this can never authorize upload.
        return None
    import tempfile
    with tempfile.TemporaryDirectory(prefix="footage-vision-") as tmp:
        try:
            frames = _candidate_frames(path, Path(tmp))
            if not frames:
                return "could not extract a representative frame for visual screening"
            from core.visual_semantics import verify_shot_semantics
            result = verify_shot_semantics({
                "narration": scene_prompt, "visual_prompt": scene_prompt,
                "visual_type": "documentary_b_roll",
                "sample_frames": [str(frame) for frame in frames],
            })
            status = str(result.get("status") or "uncertain")
            score = float(result.get("match_score") or 0.0)
            if status != "match" or score < 0.72:
                reason = str(result.get("reason") or result.get("recommendation") or
                             "; ".join(str(item) for item in (result.get("concerns") or [])[:3]) or
                             "visual model did not confirm the shot brief")
                return f"candidate vision {status} ({score:.2f}): {reason[:260]}"
            return None
        except Exception as exc:
            return f"candidate vision screening error: {type(exc).__name__}: {str(exc)[:180]}"


def acquire(queries: list[str], path, used_ids: set, *, scene_prompt: str = "", providers: list[Provider],
            download: Callable, relevance: Callable, min_relevance: float = 0.25,
            report: ProviderReport | None = None, scene_label: str = "",
            prepare: Callable[[dict, float, str], None] | None = None,
            scene_match: Callable | None = None) -> bool:
    """Find, download and validate one clip for one scene. Returns ``True`` when a file was selected."""
    report = report or current_report()
    path = Path(path)
    used_ids = used_ids if used_ids is not None else set()
    label = scene_label or path.stem
    started = time.monotonic()
    leads = search_all(providers, queries, report)

    # One pool, each item once: by provider identity and by the file it points at.
    pool: dict[str, dict] = {}
    by_url: dict[str, str] = {}
    scene_text = " ".join(str(query) for query in queries)
    for provider, query, url, metadata in leads:
        score = max(float(relevance(query, metadata) or 0.0),
                    0.9 * float(relevance(scene_text, metadata) or 0.0) if len(queries) > 1 else 0.0)
        identity = identity_of(metadata, url)
        key = by_url.get(canonical_url(url), identity)
        previous = pool.get(key)
        if previous is None or score > previous["relevance"]:
            pool[key] = {"provider": provider, "query": query, "url": url, "metadata": metadata,
                         "relevance": score, "identity": identity}
        by_url.setdefault(canonical_url(url), key)

    usage = provider_usage(used_ids)
    total_selected = sum(usage.values())
    rejected = Counter()
    ranked = []
    best_scene_match = None
    for candidate in pool.values():
        metadata, provider = candidate["metadata"], candidate["provider"]
        if candidate["identity"] in used_ids:
            rejected["already used in this documentary"] += 1
            continue
        decision = classify_licence(metadata)
        metadata["licence_state"] = decision["state"]
        metadata["licence_reason"] = decision["reason"]
        if decision["state"] not in PUBLISHABLE_STATES:
            rejected[f"licence {decision['state']}"] += 1
            report.reject(provider.name, f"licence {decision['state']}: {decision['reason']}"[:140])
            continue
        gaps = provenance_gaps(metadata, decision)
        if gaps:
            rejected["source record incomplete (" + ", ".join(gaps) + ")"] += 1
            report.reject(provider.name, "source record incomplete: " + ", ".join(gaps))
            continue
        floor = provider.min_relevance if provider.min_relevance is not None else min_relevance
        if candidate["relevance"] < floor:
            rejected["not relevant enough to the scene"] += 1
            continue
        # Search-keyword overlap alone is not enough: broad queries routinely return
        # technically valid but visually unrelated clips (e.g. beach footage for a
        # semiconductor scene). Require a separate match against the full shot brief,
        # measured by the provider's own scorer when it has one: the default
        # ``relevance`` divides by the length of the brief and therefore cannot clear the
        # floor for a long brief (run 47511275321 refused every candidate this way).
        brief_score = float((scene_match or relevance)(scene_prompt, metadata) or 0.0) if scene_prompt else 0.0
        if scene_prompt:
            best_scene_match = brief_score if best_scene_match is None else max(best_scene_match, brief_score)
        min_scene_match = min(1.0, max(0.0, _number("FOOTAGE_MIN_SCENE_MATCH", 0.30)))
        if scene_prompt and brief_score < min_scene_match:
            rejected[f"scene brief match below {min_scene_match:.2f}"] += 1
            continue
        candidate["scene_match"] = round(brief_score, 3)
        candidate["rank"] = rank_score(candidate["relevance"], metadata, usage, total_selected, brief_score)
        ranked.append(candidate)
    ranked.sort(key=lambda item: -item["rank"]["rank_score"])

    attempts = int(max(1, _number("FOOTAGE_MAX_DOWNLOAD_ATTEMPTS", 8)))
    # Vision calls are deliberately bounded: each scene screens at most two
    # downloaded candidates by default. Unscreened candidates are never silently
    # accepted; if neither candidate matches, the scene remains unresolved and
    # the existing release gate blocks the upload.
    vision_enabled = os.getenv("FOOTAGE_CANDIDATE_VISION_SCREENING", "1").strip().lower() not in {"0", "false", "no", "off"}
    vision_limit = int(max(1, _number("FOOTAGE_CANDIDATE_VISION_MAX_PER_SCENE", 4))) if vision_enabled and scene_prompt else attempts
    candidate_limit = min(attempts, vision_limit)
    tried = []
    for candidate in ranked[:candidate_limit]:
        provider, metadata, url = candidate["provider"], candidate["metadata"], candidate["url"]
        metadata["relevance_score"] = round(candidate["relevance"], 3)
        metadata["rank_details"] = candidate["rank"]
        metadata["scene_prompt"] = str(scene_prompt)[:500]
        metadata["matched_query"] = candidate["query"]
        if prepare:
            prepare(metadata, candidate["relevance"], candidate["query"])
        report.add(provider.name, "download_attempts")
        try:
            with provider_scope(provider.name, report):
                ok = bool(download(url, path, metadata))
        except Exception as exc:
            ok = False
            metadata["validation"] = {"ok": False, "status": "download_failed",
                                      "reason": redact(f"{type(exc).__name__}: {exc}")[:300]}
        validation = metadata.get("validation") if isinstance(metadata.get("validation"), dict) else {}
        if not ok:
            status = validation.get("status") or "download_failed"
            if status not in ("download_failed", "no_media_url", "low_score"):
                report.add(provider.name, "invalid_media")
            reason = validation.get("reason") or "download or validation failed"
            report.fail(provider.name, f"{status}: {reason}")
            tried.append({"provider": provider.name, "asset_id": metadata.get("asset_id"),
                          "outcome": status, "reason": reason})
            rejected[f"file rejected ({status})"] += 1
            if status == "underexposed":
                # The file itself is too dark; a later scene must not download it again.
                used_ids.add(candidate["identity"])
            continue
        report.add(provider.name, "download_successes")
        # Search metadata can return visually unrelated clips despite keyword overlap.
        # Screen pixels before accepting; if rejected, continue through ranked candidates.
        vision_problem = _vision_candidate_problem(path, scene_prompt) if scene_prompt else None
        if vision_problem:
            path.unlink(missing_ok=True)
            path.with_suffix(path.suffix + ".source.json").unlink(missing_ok=True)
            report.add(provider.name, "invalid_media")
            report.fail(provider.name, "visual_mismatch: " + vision_problem)
            tried.append({"provider": provider.name, "asset_id": metadata.get("asset_id"),
                          "outcome": "visual_mismatch", "reason": vision_problem})
            rejected["visual candidate did not match the scene brief"] += 1
            continue
        # The finished film is refused for a black, blank or undersized picture, so refuse such
        # a file here, while the next candidate can still be tried.
        picture_problem = _picture_problem(path)
        if picture_problem:
            path.unlink(missing_ok=True)
            path.with_suffix(path.suffix + ".source.json").unlink(missing_ok=True)
            used_ids.add(candidate["identity"])        # do not download it again for a later scene
            report.add(provider.name, "invalid_media")
            report.fail(provider.name, f"unusable_picture: {picture_problem}")
            tried.append({"provider": provider.name, "asset_id": metadata.get("asset_id"),
                          "outcome": "unusable_picture", "reason": picture_problem})
            rejected["picture unusable (too dark or blank)"] += 1
            continue
        digest = str(metadata.get("media_sha256") or "")
        if digest and HASH_PREFIX + digest in used_ids:
            # Same picture under another catalogue entry or another provider.
            path.unlink(missing_ok=True)
            path.with_suffix(path.suffix + ".source.json").unlink(missing_ok=True)
            tried.append({"provider": provider.name, "asset_id": metadata.get("asset_id"),
                          "outcome": "duplicate_content", "reason": "identical file already used in this documentary"})
            rejected["identical file already used"] += 1
            continue
        used_ids.add(candidate["identity"])
        if digest:
            used_ids.add(HASH_PREFIX + digest)
        report.add(provider.name, "eligible_assets")
        report.add(provider.name, "selected_scenes")
        if provider.after_download:
            try:
                provider.after_download(metadata)
            except Exception as exc:
                report.note(f"{provider.name}: post-download step failed: {type(exc).__name__}: {exc}")
        report.scene({
            "scene": label, "status": "selected", "queries": queries[:12],
            "candidates_found": len(pool), "candidates_eligible": len(ranked),
            "search_seconds": round(time.monotonic() - started, 1),
            "reason": (f"best of {len(ranked)} eligible candidate(s) from "
                       f"{len({item['provider'].name for item in ranked})} provider(s)"),
            "selected": {
                "provider": metadata.get("provider"), "asset_id": metadata.get("asset_id"),
                "title": metadata.get("title"), "page_url": metadata.get("page_url"),
                "licence": metadata.get("licence"), "licence_state": metadata.get("licence_state"),
                "relevance_score": metadata.get("relevance_score"), "rank": candidate["rank"],
                "width": metadata.get("width"), "height": metadata.get("height"),
                "duration_seconds": metadata.get("duration_seconds"),
                "media_sha256": digest, "local_path": str(path),
            },
            "rejected_before_selection": tried,
        })
        return True

    if rejected:
        detail = "; ".join(f"{count} {why}" for why, count in rejected.most_common())
        reason = f"{len(pool)} candidate(s) found, none usable: {detail}"
        if best_scene_match is not None:
            reason += f" (best scene brief match {best_scene_match:.2f})"
    elif leads:
        reason = "candidates were found but none could be ranked"
    else:
        reason = "no provider returned a candidate for these queries"
    report.scene({
        "scene": label, "status": "needs_manual_review", "queries": queries[:12],
        "candidates_found": len(pool), "candidates_eligible": len(ranked),
        "search_seconds": round(time.monotonic() - started, 1),
        "best_scene_match": None if best_scene_match is None else round(best_scene_match, 3),
        "reason": reason, "selected": None, "rejected_before_selection": tried,
    })
    print(f"  no usable footage for this scene ({reason}); marked for manual review")
    return False
