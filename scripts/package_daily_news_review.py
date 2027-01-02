"""Package a rendered, script-reviewed daily-news Short for human review.

Translates the news renderer's output and QA reports into the shared review
package.  Rights stay unreviewed until a human opens the actual source terms.
This tool never uploads or publishes.

Exit codes: 0 package written and awaiting human review; 2 package written but
it fails automated QA (it cannot be approved); 1 the package could not be built.
"""
from __future__ import annotations

import argparse
import json
import math
import sys
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from core import review_contract as contract
from core import review_packaging as packaging

CHECKLIST = (
    "Verify the story facts against the evidence packet and the original sources",
    "Check every scene visual against its narration; reject unrelated footage",
    "Listen to the full narration and audio mix",
    "Check caption wording, timing and safe-area placement",
    "Open each asset's source; confirm licence terms, attribution and commercial use",
    "Confirm the AI disclosure and platform policy requirements",
    "Confirm the presenter is genuinely animated and lip-synced, or that its absence is acceptable",
)


def _json(path: Path, default=None):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError):
        return default


def _sub_report(root: Path, name: str, report, *, missing_blocks: bool, label: str) -> None:
    """Carry a renderer QA report into the package without upgrading it."""
    if not isinstance(report, dict):
        packaging.write_qa(root, name, "FAIL" if missing_blocks else "REVIEW",
                           [f"The {label} report was not produced; a human must check this in full."])
        return
    raw = str(report.get("status") or "NOT_RUN").upper()
    if raw in {"PASS", "REVIEW"}:
        status = "REVIEW"  # an automated pass is evidence for the reviewer, never the approval itself
    elif raw == "FAIL" or (raw == "ERROR" and missing_blocks):
        status = "FAIL"
    else:  # NOT_RUN / UNAVAILABLE / ERROR of an advisory check: never a pass
        status = "REVIEW"
    details = [f"Automated {label}: {raw}."]
    for key in ("reason", "summary"):
        if report.get(key):
            details.append(str(report[key])[:400])
    for item in (report.get("issues") or report.get("errors") or report.get("warnings") or [])[:8]:
        details.append(str(item.get("message") if isinstance(item, dict) else item)[:300])
    packaging.write_qa(root, name, status, details, automated_status=raw)


def create_package(script_path: str | Path, render_dir: str | Path,
                   qa_report_path: str | Path, output_dir: str | Path) -> Path:
    root = Path(output_dir).resolve()
    packaging.require_dedicated_output(root, script_path, render_dir, qa_report_path)
    with packaging.package_build_lock(root), packaging.staged_package(root) as stage:
        _create_package_locked(script_path, render_dir, qa_report_path, stage, final_root=root)
    summary = contract.read_json(root / "package_summary.json")
    print(f"Review package created: {root}")
    print(f"Status: {summary['status']}. No YouTube upload or publication was attempted.")
    for line in summary["errors"]:
        print(f"  BLOCKING: {line}")
    return root


def _create_package_locked(script_path: str | Path, render_dir: str | Path,
                           qa_report_path: str | Path, output_dir: str | Path, *, final_root=None) -> Path:
    script_path, render_dir = Path(script_path).resolve(), Path(render_dir).resolve()
    qa_report_path, root = Path(qa_report_path).resolve(), Path(output_dir).resolve()
    script = _json(script_path)
    if not isinstance(script, dict):
        raise ValueError("Approved script JSON is missing or invalid.")
    video = render_dir / "review_short.mp4"
    captions = render_dir / "captions.ass"
    renderer_manifest = _json(render_dir / "production_manifest.json")
    qa = _json(qa_report_path)
    if not video.is_file() or not captions.is_file() or not isinstance(renderer_manifest, dict):
        raise FileNotFoundError("Renderer must produce review_short.mp4, captions.ass and production_manifest.json.")
    if not isinstance(qa, dict):
        raise ValueError("Technical QA report is missing or invalid.")
    source_scenes = script.get("scenes") or []
    shot_rows = renderer_manifest.get("shots") or []
    if (not isinstance(source_scenes, list) or not isinstance(shot_rows, list)
            or not source_scenes or len(source_scenes) != len(shot_rows)):
        raise ValueError("Renderer shot count does not match the approved script scene count.")
    from core.news_short_evidence import NEWS_SCENE_GAP, verify_news_narrations, verify_news_render_outputs, verify_news_visuals
    script_hash = contract.sha256_file(script_path)
    qa_hash = contract.sha256_file(qa_report_path)
    manifest_path = render_dir / "production_manifest.json"
    renderer_hash = contract.sha256_file(manifest_path)
    if renderer_manifest.get("script_sha256") != script_hash or _json(script_path) != script:
        raise ValueError("The approved news script changed or lacks a verified render identity; rebuild it.")
    identities = verify_news_render_outputs(renderer_manifest, render_dir)
    source_assets = verify_news_visuals(source_scenes, renderer_manifest.get("visual_renderer"))
    scene_reports = verify_news_narrations(source_scenes, renderer_manifest, render_dir)
    shot_ids = set()
    expected_start = 0.0
    segments = renderer_manifest["visual_renderer"]["segments"]
    for index, (scene, shot) in enumerate(zip(source_scenes, shot_rows), 1):
        if not isinstance(shot, dict):
            raise ValueError(f"News shot {index} is not an object.")
        shot_id = str(shot.get("shot_id") or "").strip()
        if not shot_id or shot_id in shot_ids:
            raise ValueError(f"News shot {index} has a missing or duplicate ID.")
        shot_ids.add(shot_id)
        if (shot.get("narration") != str(scene.get("say") or "")
                or shot.get("visual_type") != scene.get("asset_type")
                or shot.get("caption") != str(scene.get("caption") or "")
                or shot.get("source_ids") != scene.get("source_ids")
                or (shot.get("ai_disclosure") is True) != (scene.get("ai_disclosure") is True)):
            raise ValueError(f"News shot {index} does not match the rendered script.")
        try:
            duration = float(shot.get("duration_seconds"))
            start = float(shot.get("start_seconds"))
            visual_duration = float(segments[index - 1].get("duration_seconds"))
            declared = float(scene_reports[index - 1].get("assembled_duration_seconds"))
            if (not all(math.isfinite(value) for value in (duration, start, visual_duration, declared))
                    or duration <= 0 or start < 0 or abs(start - expected_start) > 0.002
                    or abs(duration - visual_duration) > 0.002
                    or abs(duration - declared) > max(0.35, duration * 0.01)):
                raise ValueError("invalid narration or visual timing")
            expected_start += visual_duration + NEWS_SCENE_GAP
        except (ValueError, TypeError, OverflowError) as exc:
            raise ValueError(f"News shot {index} timing does not match its narration and visual evidence.") from exc
    if _json(manifest_path) != renderer_manifest or _json(qa_report_path) != qa:
        raise ValueError("News renderer manifest or QA report changed while it was being read.")
    sidecars = [asset.with_suffix(asset.suffix + ".source.json") for asset in source_assets]
    packaging.require_dedicated_output(final_root or root, script_path, render_dir, qa_report_path, *source_assets, *sidecars)
    packaging.require_dedicated_output(root, script_path, render_dir, qa_report_path, *source_assets, *sidecars)
    packaging.reset_package_root(root)

    packaging.copy_into(video, root, "video.mp4")
    packaging.copy_into(captions, root, "captions.ass")
    packaging.copy_into(script_path, root, "evidence/approved_script.json")
    packaging.copy_into(manifest_path, root, "evidence/renderer_manifest.json")
    packaging.copy_into(qa_report_path, root, "evidence/technical_qa.json")
    for filename in ("licenses.csv", "credits.txt"):
        packaging.copy_into(render_dir / filename, root, f"evidence/{filename}")
    copied = ((root / "video.mp4", identities["video_sha256"]),
              (root / "captions.ass", identities["captions_sha256"]),
              (root / "evidence/approved_script.json", script_hash),
              (root / "evidence/renderer_manifest.json", renderer_hash),
              (root / "evidence/technical_qa.json", qa_hash),
              (root / "evidence/licenses.csv", identities["licence_sha256"]),
              (root / "evidence/credits.txt", identities["credits_sha256"]))
    if any(contract.sha256_file(path) != digest for path, digest in copied):
        raise ValueError("News render evidence changed while the package was being created.")
    if scene_reports and "programme_source" in scene_reports[0]:
        master_report = render_dir / "build" / "bulletin" / "narration_synthesis_report.json"
        relative = packaging.copy_into(master_report, root, "evidence/narration/programme.json")
        if contract.sha256_file(root / relative) != scene_reports[0]["programme_source"]["report_sha256"]:
            raise ValueError("Programme narration report changed while packaging.")
    for index, record in enumerate(renderer_manifest["narration_scenes"], 1):
        report_path = render_dir / "build" / f"voice_{index - 1:02d}" / "narration_synthesis_report.json"
        relative = packaging.copy_into(report_path, root, f"evidence/narration/scene_{index:02d}.json")
        if contract.sha256_file(root / relative) != record["report_sha256"]:
            raise ValueError(f"Scene {index} narration report changed while packaging.")

    scenes = []
    for index, (scene, shot, asset) in enumerate(zip(source_scenes, shot_rows, source_assets), 1):
        relative = packaging.copy_into(asset, root, f"assets/scene_{index:02d}{asset.suffix.lower() or '.bin'}")
        if contract.sha256_file(root / relative) != renderer_manifest["visual_renderer"]["segments"][index - 1]["source_sha256"]:
            raise ValueError(f"News scene {index} changed while the package was being created.")
        provenance, rights = packaging.describe_asset(
            packaging.load_sidecar(asset), prompt=str(scene.get("image") or ""))
        scenes.append({
            "scene_id": str(shot.get("shot_id") or f"scene-{index:02d}"),
            "narration": str(shot.get("narration") or scene.get("say") or ""),
            "start_seconds": shot.get("start_seconds", shot.get("start")),
            "duration_seconds": shot.get("duration_seconds", shot.get("duration")),
            "source_ids": scene.get("source_ids") or [],
            "ai_disclosure": scene.get("ai_disclosure") is True,
            "assets": [{"path": relative, "asset_type": packaging.asset_type_of(asset),
                        "provenance": provenance, "rights": rights}],
        })

    verify_news_visuals(source_scenes, renderer_manifest.get("visual_renderer"))
    verify_news_narrations(source_scenes, renderer_manifest, render_dir)
    verify_news_render_outputs(renderer_manifest, render_dir)
    if contract.sha256_file(script_path) != script_hash or contract.sha256_file(manifest_path) != renderer_hash:
        raise ValueError("News script or renderer manifest changed during packaging.")

    qa_identity = {"video_sha256": identities["video_sha256"], "renderer_manifest_sha256": renderer_hash}

    def bound_report(report):
        return report if isinstance(report, dict) and all(report.get(key) == value
                                                          for key, value in qa_identity.items()) else None

    extra_failures = []
    if bound_report(qa) is None:
        extra_failures.append("The news technical QA is not bound to this video and renderer manifest; rerun QA.")
    if str(qa.get("status") or "").upper() not in {"PASS", "REVIEW"}:
        extra_failures.append("The news technical QA FAILED or did not run: " + "; ".join(
            str(item)[:200] for item in (qa.get("errors") or [])[:6]))
    status, details = packaging.technical_report(root, "daily_news", root / "video.mp4", extra_failures)
    packaging.write_qa(root, "technical", status, details, news_qa_status=qa.get("status"), **qa_identity)
    advanced = render_dir / "qa" / "advanced_qa"
    _sub_report(root, "semantic", bound_report(_json(advanced / "semantic_qa_report.json")),
                missing_blocks=False, label="shot-to-narration screening for this render")
    narration_scenes, audio_details, audio_state = [], [], "REVIEW"
    audio_report = bound_report(_json(advanced / "audio_quality_report.json"))
    if audio_report is None:
        audio_state = "FAIL"
        audio_details.append("Audio metering is missing or not bound to this video and renderer manifest; rerun QA.")
    for index, report in enumerate(scene_reports, 1):
        metadata = packaging.narration_from_report(report)
        state, details = packaging.audio_status(advanced, metadata, metering_report=audio_report or {})
        if state == "FAIL":
            audio_state = "FAIL"
        audio_details.extend(f"Scene {index}: {detail}" for detail in details)
        narration_scenes.append({"scene": index, **metadata,
                                 **renderer_manifest["narration_scenes"][index - 1]})
    packaging.write_qa(root, "audio", audio_state, audio_details, **qa_identity)
    caption_report = bound_report(_json(advanced / "caption_qa_report.json"))
    if (caption_report and caption_report.get("status") == "PASS"
            and caption_report.get("caption_text_and_timing_verified") is True
            and caption_report.get("caption_count") == caption_report.get("scene_count") == len(source_scenes)):
        packaging.write_qa(root, "captions", "REVIEW",
                           ["Caption text and timings match the renderer's script and scene timings.",
                            "The structural audit does not measure translation quality or visual readability."],
                           automated_status="PASS", automated_check="rendered_news_caption_text_and_timing_v1",
                           **qa_identity)
    else:
        _sub_report(root, "captions", caption_report, missing_blocks=False, label="caption audit for this render")
    _sub_report(root, "assets", bound_report(_json(advanced / "scene_asset_provenance_report.json")),
                missing_blocks=False, label="asset provenance audit for this render")

    # Never reuse unbound preview files from a previous QA run.
    frames_dir = root / "preview" / "frames"
    contract.extract_preview_frames(root / "video.mp4", frames_dir, count=6)

    sources = []
    for number, item in enumerate(script.get("sources") or script.get("evidence") or [], 1):
        if isinstance(item, dict):
            sources.append({"source_id": str(item.get("source_id") or f"S{number}"),
                            "title": str(item.get("title") or "")[:300],
                            "publisher": str(item.get("publisher") or "")[:200],
                            "url": str(item.get("url") or ""), "tier": item.get("tier")})
    title = str(script.get("title") or script.get("topic") or "Daily news Short").strip()
    try:
        from core.publish import build_metadata
        meta = build_metadata({"title": title, "format": "news_short", "language": script.get("language"),
                               "category": "news"}, script, render_dir)
        publish = packaging.publish_metadata(meta["title"], meta["description"], meta["tags"])
        publish["category_id"] = meta.get("category_id")
        publish["contains_synthetic"] = meta.get("contains_synthetic")
    except Exception as exc:
        publish = packaging.publish_metadata(title, script.get("description") or "", script.get("tags") or [])
        publish["note"] = f"Derived from the script only ({type(exc).__name__})."
    providers = {str(item.get("provider") or "") for item in narration_scenes}
    voices = {str(item.get("voice") or "") for item in narration_scenes}
    narration = {"provider": next(iter(providers)) if len(providers) == 1 else "multiple",
                 "voice": next(iter(voices)) if len(voices) == 1 else "multiple",
                 "fallback_used": any(item.get("fallback_used") for item in narration_scenes),
                 "scene_reports": narration_scenes}
    verify_news_visuals(source_scenes, renderer_manifest.get("visual_renderer"))
    verify_news_narrations(source_scenes, renderer_manifest, render_dir)
    verify_news_render_outputs(renderer_manifest, render_dir)
    if (contract.sha256_file(script_path) != script_hash or contract.sha256_file(manifest_path) != renderer_hash
            or contract.sha256_file(qa_report_path) != qa_hash):
        raise ValueError("News script, renderer manifest or technical QA changed during packaging.")
    manifest = contract.build_manifest(
        root, mode="daily_news", topic=title, title=publish["title"] or title, scenes=scenes,
        research={"sources": sources, "claims": []}, narration=narration,
        script=packaging.script_metadata(script),
        extra={"publish": publish, "evidence_dir": "evidence",
               "presenter": renderer_manifest.get("presenter") or
                   ({"mode": renderer_manifest.get("presenter_mode"),
                     "integration": renderer_manifest.get("avatar_integration")}
                    if renderer_manifest.get("presenter_mode") else None)})
    # Keep a portable, scene-ordered inventory alongside the review package.
    # Only export metadata from the verified sources and copied assets.
    inventory = []
    for i, (scene, segment) in enumerate(zip(manifest["scenes"], segments), 1):
        asset = scene["assets"][0]
        digest = contract.sha256_file(root / asset["path"])
        if digest != segment["source_sha256"]:
            raise ValueError(f"News scene {i} changed before writing its visual manifest")
        inventory.append({"scene": i, "scene_id": scene["scene_id"], "file": asset["path"],
                          "sha256": digest, "sidecar_sha256": segment["sidecar_sha256"],
                          "start_frame": segment["start_frame"], "frame_count": segment["frame_count"],
                          "source_ids": scene["source_ids"], "asset_type": asset["asset_type"],
                          "rights": asset["rights"], "provenance": asset["provenance"]})
    contract.write_json(root / "visual_asset_manifest.json",
                        {**qa_identity, "assets": inventory, "human_review_required": True})
    contract.write_package(root, manifest, checklist_title="Daily news Short: human review required",
                           checklist_items=CHECKLIST)
    return root


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--script", required=True)
    parser.add_argument("--render-dir", required=True)
    parser.add_argument("--qa-report", required=True)
    parser.add_argument("--output-dir", required=True)
    args = parser.parse_args(argv)
    try:
        package = create_package(args.script, args.render_dir, args.qa_report, args.output_dir)
    except (OSError, ValueError) as exc:
        print(f"::error::Could not build the daily-news review package: {exc}")
        return 1
    status = json.loads((package / "package_summary.json").read_text(encoding="utf-8"))["status"]
    return 0 if status == "REVIEW_REQUIRED" else 2


if __name__ == "__main__":
    raise SystemExit(main())
