#!/usr/bin/env python3
"""
AI Studio - Command Line Runner
Usage:
  python run.py shorts  "Inflation kya hai"  --category finance
  python run.py long    "Mutual Fund explained" --category finance --minutes 12
  python run.py review  --id 1        (build the human-review package and dashboard)
  python run.py upload  --id 1 --decisions review_decisions.json
                                      (PRIVATE upload of the reviewed file only)
  python run.py resume  --id 1        (continue a failed/interrupted job from its checkpoints)
  python run.py status  --id 1        (stage-by-stage progress of a job)
  python run.py doctor                (check tools, fonts, providers, database and credentials)
  python run.py list
  python run.py demo    (builds a video without Gemini, using a built-in demo script)
"""
import sys, os, argparse, json, re
from pathlib import Path
from dotenv import load_dotenv

load_dotenv()                        # reads .env if present
sys.path.insert(0, str(Path(__file__).parent))

from core.db import save_video, update_video, list_videos, get_video
from core.script_engine import generate_shorts_script, generate_longform_script, generate_seo
from core.pipeline import build_shorts, build_longform
from core.notify import send


DEMO_SHORT = {
    "title": "Inflation kya hai? Paise ki value kyun ghat jaati hai",
    "hook": "Aapke paise ki value chupchap ghat rahi hai",
    "category": "finance",
    "format": "shorts",
    "scenes": [
        {"say": "Have you noticed that the same one hundred rupees buys less today than it did five years ago?",
         "caption": "Why does the same money buy less today?",
         "label": "Inflation", "image": "a shopping basket that has become smaller while the same stack of coins sits beside it", "keywords": ["grocery"]},
        {"say": "That is inflation: the gradual rise in the prices of goods and services over time.",
         "caption": "Inflation means prices rise over time.",
         "label": "Daam badhte hain", "image": "price tags rising like steps of a staircase in warm light", "keywords": ["market"]},
        {"say": "Simply holding cash may not be enough. You also need to consider whether your savings can keep up with rising prices.",
         "caption": "Can your savings keep up with rising prices?",
         "label": "Bachat vs mehngai", "image": "a small plant standing firm beside a rising wave of water", "keywords": ["wave"]},
        {"say": "This video is for education, not investment advice. Follow for one clear concept every day.",
         "caption": "Educational content only. Follow for more.",
         "label": "", "image": "a glowing lightbulb above a neat stack of coins", "keywords": ["lightbulb"]}
    ]
}

DEMO_LONG = {
    "title": "Share Market kya hai? Beginners ke liye complete guide",
    "description": "Is video mein hum share market ke basic concepts ko aasaan Hinglish mein samjhenge.",
    "tags": ["share market", "stock market", "finance", "hinglish"],
    "hook": "Share market sun ke darta hai? Aaj sab clear ho jaayega.",
    "category": "finance",
    "format": "longform",
    "sections": [
        {"title": "Share Market kya hota hai?",
         "narration": "Socho ek company ka kaam achha chal raha hai. Wo bada hona chahti hai. Lekin uske paas paisa nahi hai. To wo kya karti hai? Wo apna kuch hissa logon ko bechti hai. Isi hisse ko share kehte hain. Jo log ye share khareedta hain, wo us company ke thode se maalik ban jaate hain.",
         "visuals": ["company building animation","people buying shares","stock exchange hall"],
         "image": "a stylized building splitting into many small glowing pieces being handed to different people",
         "keywords": ["building","office"]},
        {"title": "Share ka daam kyun badhta aur ghatta hai?",
         "narration": "Jab bahut log ek share khareedna chahte hain, to uska daam badhta hai. Aur jab log bechna chahte hain, to daam girta hai. Agar company ka kaam achha chal raha ho, company ka profit badh raha ho, to log us share mein dilchaspi dikhate hain. Isi wajah se daam badh sakta hai. Aur agar company ke results kharab ho, to daam gir sakta hai.",
         "visuals": ["seesaw animation","growing plant","falling leaves"],
         "image": "a seesaw with a glowing office building on one side and golden coins on the other",
         "keywords": ["seesaw","balance"]},
        {"title": "Sensex aur Nifty kya hai?",
         "narration": "Imagine karo ek class mein pachaas baache hain. Aap sabke number dekhne ki jagah sirf topper bachchon ke number dekhke puri class ka haal samajh lete ho. Usi tarah Nifty NSE ki pachaas badi companies ka ek group hai. Sensex BSE ki tees badi companies ka group hai. Jab in companies ke share ke daam average mein badhte hain, to index upar jaata hai.",
         "visuals": ["classroom with spotlight","thermometer","city skyline"],
         "image": "a glowing thermometer standing in front of a lit city skyline at night",
         "keywords": ["city skyline","night"]},
        {"title": "Kya share market mein risk hai?",
         "narration": "Haan, share market mein risk hota hai. Paisa badhne ki sambhavna bhi hoti hai, aur paisa kam hone ki bhi. Ye koi guarantee wali jagah nahi hai. Isiliye pehle samjho, phir sochi samjhi jagah par invest karo. Yaad rakho, ye video sirf educational information ke liye hai, investment advice nahi. Kisi bhi financial decision se pehle ek registered advisor se zaroor baat karo.",
         "visuals": ["warning sign","balance scale","advisor meeting"],
         "image": "an amber warning triangle made of light floating above a calm dark lake with no text",
         "keywords": ["lake","warning"]}
    ]
}


def _check_duplicate(kind, title, topic, force):
    """Refuse to rebuild a subject that already exists unless --force is given."""
    from core import dedupe
    duplicate = dedupe.find_duplicate(kind, title, topic=topic)
    if duplicate and not force:
        where = f" (YouTube {duplicate['youtube_id']})" if duplicate.get("youtube_id") else ""
        raise SystemExit(
            f"Duplicate topic: '{topic or title}' matches '{duplicate['match']}'{where} "
            f"[{duplicate['layer']}]. Use --force to build it anyway.")
    return duplicate


def _script_or_alert(label, make):
    """Write the script; when that fails, say why before the run ends.

    No job exists yet at this point, so nothing else records the cause: production build
    43716476390 ended after three minutes with "The run stopped before a job was created".
    """
    try:
        return make()
    except Exception as exc:
        # The annotation is the only failure channel readable from every
        # environment — keep enough of the message to preserve the root
        # cause (run49868650397 lost its repair-failure tail at600 chars).
        send(f"❌ {label} script failed, nothing was built: {type(exc).__name__}: {str(exc)[:2500]}")
        raise


def _record_built(kind, script, topic, job_id):
    from core import dedupe
    try:
        dedupe.Ledger().record(kind, script.get("title", "") or topic, topic=topic,
                               job_id=job_id, status="built")
    except Exception as exc:
        print(f"WARNING: could not update the publish ledger: {exc}")


PROJECT_DETAIL_FIELDS = ("platform", "tone", "editing_software", "audience", "key_facts",
                         "assets", "narrator_style", "brand_colors", "brand_fonts", "cta", "references")


def _project_details(args):
    """Creator-supplied master-prompt project fields from the CLI flags, if any were given."""
    details = {}
    for field in PROJECT_DETAIL_FIELDS:
        value = getattr(args, field, None)
        if value and str(value).strip():
            details[field] = str(value).strip()
    return details or None


def _add_project_args(parser):
    """The master prompt's PROJECT DETAILS fields, as optional flags on every creator mode."""
    parser.add_argument("--platform", default=None, help="Target platform(s), e.g. 'YouTube Shorts', 'TikTok, Reels'")
    parser.add_argument("--tone", default=None, help="Tone in at most two words, e.g. investigative")
    parser.add_argument("--editing-software", default=None, help="Editing software the notes should target, e.g. 'Premiere Pro'")
    parser.add_argument("--audience", default=None, help="Who the audience is and what they already know")
    parser.add_argument("--key-facts", default=None, help="Key facts, sources or quotes to ground the script (research still verifies them)")
    parser.add_argument("--assets", default=None, help="Assets available, e.g. 'stock, archival photos'")
    parser.add_argument("--narrator-style", default=None, help="Narrator style, e.g. 'hushed', 'neutral', 'AI voice'")
    parser.add_argument("--brand-colors", default=None, help="Brand colors as hex codes, e.g. '#FFD400, #0B1220'")
    parser.add_argument("--brand-fonts", default=None, help="Brand headline/body fonts, e.g. 'Archivo, Inter'")
    parser.add_argument("--cta", default=None, help="Call to action, e.g. subscribe, next video, none")
    parser.add_argument("--references", default=None, help="Reference channels or videos (style references only)")


def cmd_shorts(args):
    from core import dedupe
    topic = "" if args.demo else str(args.topic or "")
    force = bool(getattr(args, "force", False)) or args.demo
    if args.demo:
        script = DEMO_SHORT
    else:
        _check_duplicate("shorts", topic, topic, force)
        print(f"Generating Shorts script for: {args.topic}")
        details = _project_details(args)
        script = _script_or_alert("Shorts", lambda: generate_shorts_script(
            args.topic, args.category, language=args.language,
            seconds=getattr(args, "seconds", 60), project_details=details))
        _check_duplicate("shorts", script.get("title", ""), topic, force)
    print(f"Script: {script.get('title')}")
    script = {**script, "voice_gender": args.voice_gender,
              **({"project_details": _project_details(args)} if _project_details(args) else {})}
    vid_id = save_video(script.get("title",""), "shorts", args.language, args.category, script,
                        pipeline="shorts", topic_key=dedupe.topic_key(topic or script.get("title", "")))
    print(f"Building video (job #{vid_id})...")
    try:
        out = build_shorts(script, vid_id, language=args.language, voice_gender=args.voice_gender)
    except Exception as exc:
        try:
            from core.recovery import write_failure_report
            write_failure_report(vid_id, exc, pipeline="shorts")
        except Exception:
            pass
        send(f"❌ Shorts build failed (job #{vid_id}): {str(exc)[:300]}\nResume with: python run.py resume --id {vid_id}")
        raise
    if not args.demo:
        _record_built("shorts", script, topic, vid_id)
    print(f"Done: {out}")
    send(f"✅ Shorts built: {script.get('title')}\n{out}")
    if getattr(args, "upload", False):
        _upload(vid_id)


def cmd_long(args):
    from core import dedupe
    topic = "" if args.demo else str(args.topic or "")
    force = bool(getattr(args, "force", False)) or args.demo
    if args.demo:
        script = DEMO_LONG
    else:
        _check_duplicate("longform", topic, topic, force)
        print(f"Generating long-form script for: {args.topic}")
        details = _project_details(args)
        script = _script_or_alert("Long-form", lambda: generate_longform_script(
            args.topic, args.category, args.minutes - 2, args.minutes, args.language,
            project_details=details))
    print(f"Script: {script.get('title')} ({len(script.get('sections',[]))} sections)")
    script = {**script, "voice_gender": args.voice_gender,
              "subtitle_language": getattr(args, "subtitle_language", None),
              **({"project_details": _project_details(args)} if _project_details(args) else {})}
    vid_id = save_video(script.get("title",""), "longform", args.language, args.category, script,
                        pipeline="longform", topic_key=dedupe.topic_key(topic or script.get("title", "")))
    print(f"Building long-form video (job #{vid_id})...")
    try:
        out = build_longform(script, vid_id, language=args.language, voice_gender=args.voice_gender,
                             subtitle_language=getattr(args, "subtitle_language", None))
    except Exception as exc:
        try:
            from core.recovery import write_failure_report
            write_failure_report(vid_id, exc, pipeline="longform")
        except Exception:
            pass
        send(f"❌ Long-form build failed (job #{vid_id}): {str(exc)[:300]}\nResume with: python run.py resume --id {vid_id}")
        raise
    if not args.demo:
        _record_built("longform", script, topic, vid_id)
    print(f"Done: {out}")
    send(f"✅ Long-form built: {script.get('title')}\n{out}")
    if getattr(args, "upload", False):
        _upload(vid_id)


def cmd_both(args):
    """BOTH mode: the full documentary first, then Shorts cut from its strongest moments.

    Each Short is standalone, carries the documentary moment it came from, and
    closes with a line pointing to the film. Posting order is printed (and saved
    with the content-lab artifact) before anything renders, so a person can
    reorder before the expensive builds start. Publishing stays behind the
    same review gate as every other mode; nothing uploads from here.
    """
    from core import dedupe
    from core.content_lab import convert_longform_to_shorts, save_content_artifact
    from core.production_package import both_markdown, both_plan
    topic = str(args.topic or "")
    force = bool(getattr(args, "force", False))
    _check_duplicate("longform", topic, topic, force)
    print(f"Generating documentary script for: {topic}")
    details = _project_details(args)
    script = _script_or_alert("Long-form", lambda: generate_longform_script(
        topic, args.category, args.minutes - 2, args.minutes, args.language,
        project_details=details))
    print(f"Documentary: {script.get('title')} ({len(script.get('sections', []))} sections)")
    print("Cutting standalone Shorts from its strongest moments...")
    extracted = _script_or_alert("Shorts extraction", lambda: convert_longform_to_shorts(
        script, count=max(3, min(5, int(getattr(args, "shorts", 3) or 3)))))
    plan = both_plan(script, extracted.get("shorts") or [])
    print(both_markdown(plan))
    artifact = {**extracted, "posting_plan": plan}
    path = save_content_artifact(artifact, f"both_{script.get('title') or topic}")
    print(f"Extraction plan saved: {path}")
    doc_script = {**script, "voice_gender": args.voice_gender,
                  "subtitle_language": getattr(args, "subtitle_language", None)}
    vid_id = save_video(doc_script.get("title", ""), "longform", args.language, args.category, doc_script,
                        pipeline="longform", topic_key=dedupe.topic_key(topic or doc_script.get("title", "")))
    print(f"Building documentary (job #{vid_id})...")
    doc_out = build_longform(doc_script, vid_id, language=args.language, voice_gender=args.voice_gender,
                             subtitle_language=getattr(args, "subtitle_language", None))
    _record_built("longform", doc_script, topic, vid_id)
    print(f"Documentary done: {doc_out}")
    outputs = [doc_out]
    for row in plan["shorts"]:
        short = next((item for item in extracted.get("shorts") or []
                      if str(item.get("title") or "") == row["title"]), None)
        if not short or not short.get("scenes"):
            continue
        closing = str(row.get("closing_line") or (short.get("closing_line") or "")).strip()
        scenes = [dict(scene) for scene in short["scenes"] if isinstance(scene, dict)]
        if closing and closing not in {str(scene.get("say") or "") for scene in scenes}:
            first = scenes[0]
            scenes.append({"say": closing, "caption": closing, "label": "",
                           "image": first.get("image") or "", "keywords": first.get("keywords") or [],
                           "sfx": ""})
        short_script = {**short, "scenes": scenes, "format": "shorts",
                        "category": short.get("category") or args.category}
        if details:
            short_script["project_details"] = {**details, "platform": details.get("platform") or "YouTube Shorts"}
        spoken = " ".join(str(scene.get("say") or "") for scene in scenes)
        short_language = "hindi" if re.search(r"[\u0900-\u097F]", spoken) else args.language
        short_id = save_video(short_script.get("title", ""), "shorts", short_language,
                              short_script["category"], short_script, pipeline="shorts",
                              topic_key=dedupe.topic_key(short_script.get("title", "")))
        print(f"Building Short {row['rank']} (job #{short_id}): {short_script.get('title')}")
        out = build_shorts(short_script, short_id, language=short_language,
                           voice_gender=args.voice_gender)
        _record_built("shorts", short_script, short_script.get("title", ""), short_id)
        outputs.append(out)
        print(f"Short done: {out}")
    if getattr(args, "upload", False):
        _upload(vid_id)
    return outputs


def cmd_resume(args):
    """Continue an unfinished job without overwriting an existing render or upload."""
    from filelock import Timeout
    from core import config as cfg
    from core.db import normalize_format
    from core.recovery import finalise, rebuild_guard
    from core.upload_guard import ReviewPackageBusy, job_lock, review_package_lock

    package = cfg.BUILD_DIR / f"job_{args.id}" / "shared_review_package"
    try:
        with job_lock(cfg.BUILD_DIR, args.id), review_package_lock(package):
            row = get_video(args.id)
            if not row:
                raise SystemExit(f"Job #{args.id} not found")
            allowed, reason = rebuild_guard(row)
            if not allowed:
                raise SystemExit(f"Job #{args.id} cannot be resumed: {reason}.")
            script = json.loads(row.get("script_json") or "{}")
            fmt = normalize_format(row.get("format"))
            if fmt not in {"shorts", "news_short", "longform"}:
                raise SystemExit(f"Job #{args.id} has format '{fmt}', which this command cannot resume.")
            language = row.get("language") or "english"
            gender = args.voice_gender or script.get("voice_gender") or "male"
            update_video(args.id, attempts=int(row.get("attempts") or 0) + 1)
            print(f"Resuming job #{args.id} ({fmt}): {row.get('title')}")
            try:
                if fmt in {"shorts", "news_short"}:
                    out = build_shorts(script, args.id, language=language, voice_gender=gender)
                else:
                    out = build_longform(script, args.id, language=language, voice_gender=gender,
                                         subtitle_language=script.get("subtitle_language"))
                finalise(get_video(args.id))
            except (Timeout, ReviewPackageBusy):
                raise
            except Exception as exc:
                try:
                    from core.recovery import write_failure_report
                    write_failure_report(args.id, exc, pipeline=fmt)
                except Exception:
                    pass
                send(f"❌ Resume failed (job #{args.id}): {str(exc)[:300]}")
                raise
    except (Timeout, ReviewPackageBusy) as exc:
        raise SystemExit(f"Job #{args.id} is busy with another local release or resume.") from exc
    print(f"Done: {out}")
    send(f"✅ Resumed job #{args.id} finished: {row.get('title')}\n{out}")


def cmd_status(args):
    from core.config import BUILD_DIR
    from core.jobs import load_checkpoint_summary
    row = get_video(args.id)
    if not row:
        print(f"Job #{args.id} not found"); return
    print(f"Job #{row['id']}  {row.get('format')}  status={row.get('status')}  "
          f"quality={row.get('quality_status') or '-'}  youtube={row.get('youtube_id') or '-'}")
    print(f"Title: {row.get('title')}")
    if row.get("error"):
        print(f"Last error: {row['error']}")
    stages = load_checkpoint_summary(BUILD_DIR / f"job_{args.id}")
    if not stages:
        print("No checkpoint recorded for this job."); return
    print(f"\n{'Stage':<18}{'Status':<10}{'Attempt':>8}{'Seconds':>10}")
    for stage in stages:
        seconds = stage.get("duration_seconds")
        print(f"{stage['stage']:<18}{stage.get('status',''):<10}{stage.get('attempt',1):>8}"
              f"{(f'{seconds:.1f}' if isinstance(seconds, (int, float)) else '-'):>10}")
        if stage.get("error"):
            print(f"    error: {stage['error'][:200]}")


def _upload(job_id):
    """``--upload`` after a build: a fresh video has no human review yet, so the
    review package is prepared and the upload waits for the reviewer's decisions."""
    class _Args:
        id = job_id
    print("\nA new video cannot be uploaded before a person has reviewed it. Preparing the review package.")
    cmd_review(_Args())


def cmd_publish(args: argparse.Namespace) -> int:
    """Evaluate human decisions offline unless a private submission is explicit."""
    from core import review_contract as contract
    from scripts import release_review_package as release

    if (os.getenv("PRIVACY", "private").strip().lower() != "private"
            or os.getenv("PUBLISH_AT_IST", "").strip()
            or not re.fullmatch(r"[0-9a-fA-F]{64}", args.video_sha256)):
        print("Provide the reviewed SHA-256 and use private, unscheduled settings.")
        return 2
    digest = args.video_sha256.lower()
    try:
        decisions = contract.load_decisions_text(Path(args.decisions).read_text(encoding="utf-8"))
        if not args.confirm_private_upload:
            result = contract.evaluate_release(
                args.package_dir, decisions, expected_sha256=digest,
                expected_mode=args.mode, automated=False,
            )
            if not result["allowed"]:
                print("Review blocked. Check the package, MP4 hash and human decisions.")
                return 2
            print("Offline review passed. No upload requested.")
            return 0
    except (OSError, ValueError, contract.ContractError):
        print("Cannot validate the review package or human decisions.")
        return 2

    try:
        result = release.release_package(
            args.package_dir, decisions, digest, confirm_private_upload=True,
            expected_mode=args.mode, requested_privacy="private", publish_at="", automated=False,
        )
    except release.ReleaseBlocked:
        print("Private release blocked. Check the review package and release report.")
        return 2
    except Exception:
        print("Private upload unverified. Reconcile channel and local records before retrying.")
        return 3
    if result.get("outcome") != "uploaded_private_verified":
        print("Read-back incomplete. Reconcile before retrying.")
        return 3
    print("Verified private upload. See release_report.json.")
    return 0


def cmd_upload(args):
    """Private upload through the shared release gate and duplicate checks."""
    from core.publish import publish_job, DuplicateUpload
    from core.release_gate import ReleaseBlocked
    try:
        if getattr(args, "decisions", None):
            from core.db import get_video
            from core.local_review import ReviewUnavailable, record_decisions
            from scripts.apply_review_decisions import DecisionsRejected
            row = get_video(args.id)
            if not row:
                raise LookupError(f"Job #{args.id} was not found.")
            try:
                applied = record_decisions(row, args.decisions)
            except (DecisionsRejected, ReviewUnavailable) as exc:
                raise SystemExit(f"Review decisions refused; nothing was uploaded.\n{exc}")
            print(f"Review decisions recorded (reviewer: {applied.get('reviewer')}).")
        result = publish_job(args.id, dry_run=bool(getattr(args, "dry_run", False)))
    except LookupError as exc:
        print(exc); return
    except (ReleaseBlocked, DuplicateUpload) as exc:
        send(f"⚠️ Upload blocked for job #{args.id}: {str(exc)[:400]}")
        raise SystemExit(str(exc))
    if result.get("status") == "dry_run":
        print(json.dumps({k: result[k] for k in ("metadata", "marker")}, ensure_ascii=False, indent=2))
        print("Dry run: release gate passed; nothing was uploaded.")
    elif result.get("status") == "already_uploaded":
        print(f"Job #{args.id} is already uploaded: {result['url']}")


def cmd_review(args):
    """Build the review package of a finished job. Uploads nothing."""
    from core.db import get_video
    from core.local_review import ReviewUnavailable, build_package
    row = get_video(args.id)
    if not row:
        raise SystemExit(f"Job #{args.id} was not found.")
    try:
        summary = build_package(row)
    except ReviewUnavailable as exc:
        raise SystemExit(str(exc))
    print(f"\nReview package: {summary['package_dir']}")
    print(f"Status: {summary['status']}. Nothing was uploaded.")
    if summary["status"] != "REVIEW_REQUIRED":
        for line in summary.get("errors", []):
            print(f"  BLOCKING: {line}")
        raise SystemExit("This video fails automated QA and cannot be approved. Fix the cause and rebuild.")
    print("\nNext steps:")
    print(f"  1. Open in a browser: {summary['dashboard']}")
    print("  2. Watch the whole video and decide every scene, asset, source and QA report.")
    print("  3. Download review_decisions.json from the dashboard.")
    print(f"  4. python run.py upload --id {args.id} --decisions <path to review_decisions.json>")


def cmd_doctor(args):
    from core.health import run_health_check, print_health
    report = run_health_check()
    print_health(report)
    if report["status"] == "FAIL":
        raise SystemExit(1)


def cmd_list(args):
    rows = list_videos()
    if not rows: print("No videos yet. Run 'python run.py shorts \"your topic\"'"); return
    print(f"\n{'ID':>4}  {'Format':>8}  {'Status':>10}  Title")
    print("-"*70)
    for r in rows:
        yt = f" -> {r['youtube_id']}" if r.get("youtube_id") else ""
        print(f"{r['id']:>4}  {r['format']:>8}  {r['status']:>10}  {r['title'][:45]}{yt}")


def main():
    p = argparse.ArgumentParser(description="AI Studio - YouTube Video Creator")
    sub = p.add_subparsers(dest="cmd")

    ps = sub.add_parser("shorts", help="Create a YouTube Short")
    ps.add_argument("topic", nargs="?", default="Inflation kya hai")
    ps.add_argument("--category", default="finance")
    ps.add_argument("--language", default="english", choices=["english", "hindi", "hinglish"])
    ps.add_argument("--voice-gender", choices=["male", "female"], default="male", help="Narration voice gender")
    ps.add_argument("--seconds", type=int, default=60, help="Target Short length in seconds (15-90)")
    ps.add_argument("--demo", action="store_true", help="Use built-in demo script (no Gemini needed)")
    ps.add_argument("--force", action="store_true", help="Build even if this topic was already produced")
    ps.add_argument("--upload", action="store_true", help="After the build, prepare the review package needed for a private upload")
    _add_project_args(ps)

    pl = sub.add_parser("long", help="Create a long-form video")
    pl.add_argument("topic", nargs="?", default="How the World Works")
    pl.add_argument("--category", default="auto", help="Documentary category; use auto to infer from any topic")
    pl.add_argument("--language", default="english", choices=["english", "hindi", "hinglish"])
    pl.add_argument("--subtitle-language", default=None, choices=["english", "hindi", "hinglish", "source"],
                    help="Burned-in caption language. Documentaries accept english only; the other "
                         "choices are refused unless DOCUMENTARY_SUBTITLE_POLICY=any is set")
    pl.add_argument("--voice-gender", choices=["male", "female"], default="male", help="Narration voice gender")
    pl.add_argument("--minutes", type=int, choices=range(5, 31), default=12, help="Target runtime in minutes (5-30)")
    pl.add_argument("--demo", action="store_true")
    pl.add_argument("--force", action="store_true", help="Build even if this topic was already produced")
    pl.add_argument("--upload", action="store_true", help="After the build, prepare the review package needed for a private upload")
    _add_project_args(pl)

    pb = sub.add_parser("both", help="Create a documentary, then Shorts cut from its strongest moments")
    pb.add_argument("topic", nargs="?", default="How the World Works")
    pb.add_argument("--category", default="auto", help="Documentary category; use auto to infer from any topic")
    pb.add_argument("--language", default="english", choices=["english", "hindi", "hinglish"])
    pb.add_argument("--subtitle-language", default=None, choices=["english", "hindi", "hinglish", "source"],
                    help="Burned-in caption language for the documentary")
    pb.add_argument("--voice-gender", choices=["male", "female"], default="male", help="Narration voice gender")
    pb.add_argument("--minutes", type=int, choices=range(5, 31), default=12, help="Documentary runtime in minutes (5-30)")
    pb.add_argument("--shorts", type=int, default=3, help="Standalone Shorts to cut from the documentary (3-5)")
    pb.add_argument("--force", action="store_true", help="Build even if this topic was already produced")
    pb.add_argument("--upload", action="store_true", help="After the builds, prepare the review package needed for a private upload")
    _add_project_args(pb)

    pu = sub.add_parser("upload", help="Upload a built video to YouTube (private)")
    pu.add_argument("--id", type=int, required=True)
    pu.add_argument("--dry-run", action="store_true", help="Run the release gate and show metadata only")
    pu.add_argument("--decisions", default=None,
                    help="review_decisions.json exported from the job's review dashboard")

    pv = sub.add_parser("review", help="Build the human-review package of a finished job (no upload)")
    pv.add_argument("--id", type=int, required=True)

    pr = sub.add_parser("resume", help="Continue a failed or interrupted job from its checkpoints")
    pr.add_argument("--id", type=int, required=True)
    pr.add_argument("--voice-gender", choices=["male", "female"], help="Override the saved narration voice gender")

    pt = sub.add_parser("status", help="Show stage-by-stage progress of a job")
    pt.add_argument("--id", type=int, required=True)

    sub.add_parser("doctor", help="Check tools, fonts, providers, database and credentials")
    sub.add_parser("list", help="List all videos")

    pd = sub.add_parser("demo", help="Build a demo video without any API keys")
    pd.add_argument("--format", choices=["shorts","long"], default="shorts")

    publish = sub.add_parser("publish", help="Check human approval or explicitly upload privately", allow_abbrev=False)
    publish.add_argument("--mode", choices=("shortform", "longform", "daily_news"), required=True)
    publish.add_argument("--package-dir", required=True)
    publish.add_argument("--decisions", required=True)
    publish.add_argument("--video-sha256", required=True)
    publish.add_argument("--confirm-private-upload", action="store_true")

    args = p.parse_args()
    if args.cmd == "publish":
        raise SystemExit(cmd_publish(args))
    if args.cmd in {"long", "shorts", "both"} and not getattr(args, "demo", False):
        # Fail before expensive research. Resume, saved scripts and news with
        # an attributed template can work without a text provider.
        from core import script_engine, llm
        if not script_engine.GEMINI_API_KEY and not llm.configured_providers():
            reason = ("GEMINI_API_KEY is not set and no script provider is configured. "
                      "For local generation set OLLAMA_BASE_URL and OLLAMA_MODEL, "
                      "or configure an existing text provider. No research or rendering started.")
            send(f"❌ {args.cmd} script failed, nothing was built: {reason}")
            p.error(reason)
    if args.cmd == "shorts": cmd_shorts(args)
    elif args.cmd == "long": cmd_long(args)
    elif args.cmd == "both": cmd_both(args)
    elif args.cmd == "upload": cmd_upload(args)
    elif args.cmd == "review": cmd_review(args)
    elif args.cmd == "resume": cmd_resume(args)
    elif args.cmd == "status": cmd_status(args)
    elif args.cmd == "doctor": cmd_doctor(args)
    elif args.cmd == "list": cmd_list(args)
    elif args.cmd == "demo":
        class A: topic="demo"; category="finance"; language="english"; voice_gender="male"; demo=True
        a = A()
        if args.format == "shorts": a.minutes = None; cmd_shorts(a)
        else: a.minutes = 12; cmd_long(a)
    else:
        p.print_help()

if __name__ == "__main__":
    main()
