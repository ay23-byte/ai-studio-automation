"""Environment health check (`python run.py doctor`) – no network, no secrets printed."""
from __future__ import annotations

import os
import shutil
from pathlib import Path

from core import config as cfg


def run_health_check() -> dict:
    from core import ffmpeg_utils, fonts, llm, notify
    checks = []

    def add(name, status, detail, fix="", blocker_class=""):
        row = {"check": name, "status": status, "detail": detail, "fix": fix}
        if blocker_class:
            row["blocker_class"] = blocker_class
        checks.append(row)

    tools = ffmpeg_utils.tools_available()
    add("ffmpeg", "PASS" if tools.get("ffmpeg") else "FAIL",
        shutil.which(ffmpeg_utils.ffmpeg_bin()) or "not found on PATH", "Install FFmpeg and reopen the terminal.")
    add("ffprobe", "PASS" if tools.get("ffprobe") else "FAIL",
        shutil.which(ffmpeg_utils.ffprobe_bin()) or "not found on PATH", "Install FFmpeg (includes ffprobe).")
    if tools.get("ffmpeg"):
        add("ffmpeg subtitles (libass)", "PASS" if ffmpeg_utils.has_filter("subtitles") else "FAIL",
            "available" if ffmpeg_utils.has_filter("subtitles") else "filter missing",
            "Use a full FFmpeg build with libass.")
        add("ffmpeg xfade transitions", "PASS" if ffmpeg_utils.xfade_supported() else "WARN",
            "available" if ffmpeg_utils.xfade_supported() else "missing; hard cuts will be used",
            "Upgrade to FFmpeg 4.3 or newer for crossfades.")

    support = fonts.devanagari_support()
    add("Latin caption font", "PASS" if support.get("latin_font") else "WARN",
        support.get("latin_font") or "no font found", "Restore assets/fonts/ or set SUBTITLE_FONTS_DIR.")
    add("Devanagari caption font", "PASS" if support.get("devanagari_font") else "WARN",
        support.get("devanagari_font") or "no font found; Hindi captions may render as boxes",
        "Restore assets/fonts/NotoSansDevanagari-*.ttf.")
    add("Pillow complex text shaping", "PASS" if support.get("pillow_complex_shaping") else "WARN",
        "libraqm available" if support.get("pillow_complex_shaping")
        else "libraqm missing: Hindi text on thumbnails/slates may not join correctly "
             "(burned-in captions are unaffected)",
        "Install libraqm (apt install libraqm0) for Hindi thumbnails.")

    try:
        from core import db
        integrity = db.integrity_check()
        add("database", "PASS" if integrity == "ok" else "FAIL", f"{db.DB_PATH}: {integrity}",
            "Restore the latest file from db/backups/.")
    except Exception as exc:
        add("database", "FAIL", f"{type(exc).__name__}: {exc}", "Check AI_STUDIO_DB_PATH and file permissions.")

    from core import execution_profiles, service_registry
    try:
        profiles = execution_profiles.requested_profiles()
        services = service_registry.load_registry()
        blocked = sum(bool(service_registry.enablement_blockers(item)) for item in services)
    except (OSError, ValueError, TypeError, KeyError):
        add("service policy", "FAIL", "Invalid service registry or execution profiles",
            "Check config/providers/approved_services.json and STUDIO_EXECUTION_PROFILES.")
    else:
        add("service policy", "WARN" if execution_profiles.paid_providers_reachable(profiles) else "PASS",
            f"Profiles {', '.join(profiles)}. {blocked} of {len(services)} services have blockers.",
            "A requested profile grants no spending permission.")

    providers = llm.provider_status()
    configured = [p["provider"] for p in providers if p["configured"]]
    add("script model", "PASS" if configured else "WARN",
        ("configured: " + ", ".join(configured)) if configured
        else "no text provider configured; only pre-written scripts and the demo can be built",
        "Set GEMINI_API_KEY (free tier) and optionally GROQ_API_KEY / OPENROUTER_API_KEY as fallbacks.")
    if configured and len(configured) == 1:
        add("script model fallback", "WARN", f"only {configured[0]} is configured; an outage stops script generation",
            "Add one free fallback key, e.g. GROQ_API_KEY.")

    add("stock footage key", "PASS" if cfg.PIXABAY_API_KEY else "WARN",
        "PIXABAY_API_KEY set" if cfg.PIXABAY_API_KEY else "PIXABAY_API_KEY missing; relying on public archives and generated images",
        "Create a free Pixabay API key.")
    try:
        from core import gemini as gemini_policy
        bad_models = gemini_policy.invalid_model_ids(cfg.GEMINI_MODEL, cfg.GEMINI_FALLBACK_MODELS)
        chain = gemini_policy.model_chain(cfg.GEMINI_MODEL, cfg.GEMINI_FALLBACK_MODELS, strict=False)
        import os as _os
        overridden = bool(_os.getenv("GEMINI_MODEL", "").strip())
        source = ("GEMINI_MODEL override" if overridden
                  else f"built-in '{gemini_policy.profile_name()}' defaults")
        add("Gemini model configuration", "FAIL" if bad_models else "PASS",
            ("invalid model id(s): " + ", ".join(bad_models)) if bad_models
            else "primary " + chain[0] + (", fallbacks " + ", ".join(chain[1:]) if chain[1:] else ", no fallback model")
            + f" ({source})",
            "Fix GEMINI_MODEL / GEMINI_FALLBACK_MODELS (comma-separated plain model ids).")
        unknown = gemini_policy.unknown_profile()
        if unknown:
            add("Gemini model profile", "WARN",
                f"GEMINI_PROFILE='{unknown}' is not known; the default chain is used",
                "Use GEMINI_PROFILE=default or GEMINI_PROFILE=longform, or leave it unset.")
    except Exception as exc:
        add("Gemini model configuration", "FAIL", f"{type(exc).__name__}: {exc}",
            "Set GEMINI_MODEL to a valid model id.")
    try:
        from core import voice
        narration = voice.provider_status()
        usable = narration["edge"] or narration["espeak-ng"] or narration["chatterbox"]
        add("narration provider", "PASS" if narration["edge"] else ("WARN" if usable else "FAIL"),
            "edge-tts installed" if narration["edge"]
            else ("edge-tts not installed; only the offline fallback voice is available" if usable
                  else "no narration provider installed (edge-tts, espeak-ng)"),
            "pip install edge-tts (included in requirements.txt and requirements-ci.txt).")
        requested = os.getenv("TTS_ENGINE", "chatterbox").strip().lower()
        if requested == "chatterbox" and not narration["chatterbox"]:
            add("selected narration engine", "WARN",
                "Chatterbox is required by the current TTS_ENGINE but is missing. "
                "An installed Edge package cannot satisfy this selection.",
                "Install Chatterbox and its matching torch/torchaudio dependencies, "
                "or select TTS_ENGINE=edge for a local review where allowed.")
    except Exception as exc:
        add("narration provider", "FAIL", f"{type(exc).__name__}: {exc}", "pip install edge-tts.")
    try:
        from core.voice import parse_pronunciation_map
        configured_map = parse_pronunciation_map()
        add("TTS pronunciation map", "PASS",
            f"{len(configured_map)} entries" if configured_map else "unset (no overrides)",
            "Set TTS_PRONUNCIATION_MAP to a JSON object of string->string, e.g. "
            '{"GPU": "G P U"}.')
    except ValueError as exc:
        add("TTS pronunciation map", "FAIL", str(exc),
            "Fix TTS_PRONUNCIATION_MAP JSON (repository variable or .env); narration "
            "refuses to start with an invalid pronunciation map.")
    except Exception as exc:
        add("TTS pronunciation map", "FAIL", f"could not validate: {type(exc).__name__}: {exc}",
            "Fix TTS_PRONUNCIATION_MAP JSON (repository variable or .env); narration "
            "refuses to start with an invalid pronunciation map.")
    add("offline voice fallback", "PASS" if shutil.which("espeak-ng") else "WARN",
        shutil.which("espeak-ng") or "espeak-ng not installed; narration needs Edge TTS to be reachable",
        "Install espeak-ng.")

    youtube = all(str(v or "").strip() for v in (cfg.YT_CLIENT_ID, cfg.YT_CLIENT_SECRET, cfg.YT_REFRESH_TOKEN))
    add("YouTube credentials", "PASS" if youtube else "WARN",
        "client id, secret and refresh token are set" if youtube else "not configured; uploads are disabled",
        "Run get_refresh_tokens.py and set YT_CLIENT_ID / YT_CLIENT_SECRET / YT_REFRESH_TOKEN.")
    target = cfg.YT_CHANNEL_ID or cfg.YT_CHANNEL_HANDLE
    add("YouTube channel lock", "PASS" if target else "WARN",
        f"uploads restricted to {target}" if target else "no YT_CHANNEL_ID/YT_CHANNEL_HANDLE; channel is not verified",
        "Set YT_CHANNEL_ID to the channel's UC… id.")
    public = os.getenv("ALLOW_PUBLIC_PUBLISH", "").strip().lower() in {"1", "true", "yes"}
    add("upload privacy", "WARN" if public else "PASS",
        "ALLOW_PUBLIC_PUBLISH is ON: uploads may be unlisted/public/scheduled" if public
        else "uploads are forced PRIVATE and unscheduled",
        "Unset ALLOW_PUBLIC_PUBLISH unless public release is intended.")

    active = [name for name, on in notify.channels().items() if on]
    add("notifications", "PASS" if active else "WARN",
        ("channels: " + ", ".join(active)) if active else "no channel configured; alerts go to the console and log only",
        "Set TELEGRAM_BOT_TOKEN + TELEGRAM_CHAT_ID, DISCORD_WEBHOOK_URL or SLACK_WEBHOOK_URL.")

    # Optional studio render engines & hardware encoder diagnostics (§22 blocker taxonomy)
    try:
        resolved_enc = ffmpeg_utils.resolve_video_encoder()
        requested_enc = (os.getenv("VIDEO_ENCODER") or "libx264").strip() or "libx264"
        add("video encoder", "PASS",
            f"requested={requested_enc}, resolved={resolved_enc}",
            "Set VIDEO_ENCODER=auto or h264_qsv on Intel Iris Xe hosts (see docs/LOCAL_INTEL_GPU_SETUP.md).")
    except Exception as exc:
        add("video encoder", "WARN", f"{type(exc).__name__}: {exc}",
            "Unset VIDEO_ENCODER to fall back to libx264.", blocker_class="configuration_defect")

    for engine, hint, bclass in (
        ("manim", "Install manim + libcairo2-dev + libpango1.0-dev on a >=16 GB runner.", "dependency_defect"),
        ("blender", "Install Blender on a worker host with sufficient RAM/CPU or GPU.", "infrastructure_limitation"),
        ("docuframe", "Provision the pinned Docuframe CLI to unblock DF-001.", "dependency_defect"),
    ):
        found = shutil.which(engine)
        add(f"animation:{engine}", "PASS" if found else "WARN",
            found or f"{engine} not installed (optional engine; native/Pillow renderers remain active)",
            hint, blocker_class="" if found else bclass)

    node_path = shutil.which("node")
    remotion_cli = Path(__file__).resolve().parents[1] / "motion_graphics" / "node_modules" / "@remotion" / "cli" / "remotion-cli.js"
    remotion_ok = bool(node_path and remotion_cli.is_file())
    add("animation:remotion", "PASS" if remotion_ok else "WARN",
        f"node={node_path}, cli={remotion_cli}" if remotion_ok
        else f"node={'present' if node_path else 'missing'}, node_modules/@remotion/cli={'present' if remotion_cli.is_file() else 'missing'}",
        "Run npm ci inside motion_graphics/ with Chromium provisioned.",
        blocker_class="" if remotion_ok else "dependency_defect")

    # Selected upstream repository integrations (one availability contract).
    try:
        from core.local_capabilities import report as capability_report
        for name, entry in capability_report()["capabilities"].items():
            if entry["enabled"]:
                add(f"capability:{name}", "PASS", entry["reason"], "")
            else:
                add(f"capability:{name}", "WARN", entry["reason"],
                    f"Provision the pinned upstream ({entry['repository']}"
                    + (f" @ {entry['pinned_commit'][:12]}" if entry.get("pinned_commit") else "")
                    + ") or leave the capability disabled; callers fall back fail-closed.",
                    blocker_class="" if entry["cost_class"] == "local" else "")
    except Exception as exc:  # the capability report itself must never fail the health check
        add("capability report", "WARN", f"unavailable: {type(exc).__name__}: {str(exc).splitlines()[0][:120]}",
            "", blocker_class="")


    try:
        import cairosvg  # noqa: F401
        add("animation:cairosvg", "PASS", "cairosvg + native libcairo loaded", "")
    except Exception as exc:
        add("animation:cairosvg", "WARN", f"unavailable: {type(exc).__name__}: {str(exc).splitlines()[0][:120]}",
            "Install system libcairo2 (e.g. apt install libcairo2) to enable SVG rasterization.",
            blocker_class="dependency_defect")

    try:
        from core.animation_registry import capability_summary
        summary = capability_summary()
        by_status = summary["by_status"]
        add("animation registry", "PASS",
            f"{summary['total']} capabilities ({by_status.get('INTEGRATED', 0)} integrated, "
            f"{by_status.get('PARTIAL', 0)} partial, {by_status.get('BLOCKED', 0)} blocked)",
            "")
    except Exception as exc:
        add("animation registry", "WARN", f"{type(exc).__name__}: {exc}",
            "Verify core/animation_registry.py is importable.", blocker_class="internal_code_defect")

    try:
        free_gb = shutil.disk_usage(str(Path(cfg.OUTPUT_DIR).parent)).free / (1024 ** 3)
        add("disk space", "PASS" if free_gb >= 5 else "WARN", f"{free_gb:.1f} GB free",
            "Free at least 5 GB before rendering a documentary.",
            blocker_class="" if free_gb >= 5 else "infrastructure_limitation")
    except OSError:
        pass

    failed = [c for c in checks if c["status"] == "FAIL"]
    warned = [c for c in checks if c["status"] == "WARN"]
    return {"status": "FAIL" if failed else ("WARN" if warned else "PASS"),
            "failed": len(failed), "warnings": len(warned), "checks": checks}


def print_health(report: dict) -> None:
    icons = {"PASS": "OK  ", "WARN": "WARN", "FAIL": "FAIL"}
    for check in report["checks"]:
        print(f"[{icons[check['status']]}] {check['check']}: {check['detail']}")
        if check["status"] != "PASS" and check.get("fix"):
            print(f"         fix: {check['fix']}")
    print(f"\nOverall: {report['status']} ({report['failed']} failed, {report['warnings']} warnings)")
