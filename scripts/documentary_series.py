"""Generate an isolated, review-only acceptance workflow from the real renderer."""
import argparse
import json
from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def workflow(branch):
    if not re.fullmatch(r"trial/[a-z0-9-]+", branch):
        raise ValueError("Use a dedicated trial branch")
    source = (ROOT / ".github/workflows/make_longform.yml").read_text(encoding="utf-8")
    settings = json.loads((ROOT / ".github/documentary-production-request.json").read_text(encoding="utf-8"))
    body = source.split("\n  build:\n", 1)[1].split("      - name: Alert on failure", 1)[0]
    body = body[body.index("    runs-on:"):]
    body = re.sub(r"(?m)^ +(?:TELEGRAM_|SLACK_|DISCORD_).*\n", "", body)
    for name in ("topic", "category", "language", "channel_profile", "voice_gender",
                 "visual_mode", "presenter_mode", "semantic_review"):
        value = settings[name]
        if isinstance(value, bool):
            value = str(value).lower()
        if not re.fullmatch(r"[\w .?,()-]+", value):
            raise ValueError(f"Unsupported setting {name}")
        body = body.replace("needs.request.outputs." + name, "'" + value + "'")
    body = body.replace("needs.request.outputs.minutes", "matrix.minutes")
    body = body.replace("needs.request.outputs.acceptance_cycle", "matrix.cycle")
    suffix = "${{ github.run_id }}-${{ matrix.minutes }}m-c${{ matrix.cycle }}"
    body = body.replace("${{ github.run_id }}", suffix)
    body = body.replace("longform-review-${GITHUB_RUN_ID}", "longform-review-" + suffix)
    body = body.replace('      - name: Record the documentary acceptance case',
                        '''      - name: Check final video and independent production score
        run: python -m scripts.documentary_series --check-video
      - name: Record the documentary acceptance case''')
    body += '''
      - name: Require complete evidence and measured duration
        run: python -m scripts.documentary_series --check-ledger ${{ matrix.minutes }} ${{ matrix.cycle }}
'''
    if ("needs.request" in body or "secrets.YT_" in body or "secrets.YOUTUBE_" in body
            or 'FREE_ONLY_MODE: "1"' not in body or "production_acceptance.py verdict" not in body
            or "--check-video" not in body or "scripts/build_with_recovery.py" not in body):
        raise ValueError("Renderer contract changed")
    return f"""name: Documentary production series
on:
  push:
    branches: ['{branch}']
permissions:
  actions: read
  contents: read
jobs:
  build:
    strategy:
      fail-fast: false
      max-parallel: 3
      matrix:
        cycle: [1, 2, 3]
        minutes: [10, 20, 30]
""" + body


def check_video(root):
    from core.review_contract import sha256_file
    report = json.loads((root / "output/run_report.json").read_text(encoding="utf-8"))
    video = report.get("delivery_review", {}).get("video", {})
    mp4 = root / "output" / Path(report["output"]["file"]).name
    if (report["outcome"] != "built" or video.get("status") != "SAMPLED"
            or video.get("video_sha256") != sha256_file(mp4)):
        raise ValueError("Missing or flagged final media. Review the run report.")
    card = root / "build" / f"job_{int(report['job_id'])}" / "production_scorecard.json"
    score = json.loads(card.read_text(encoding="utf-8"))
    if (score.get("certified") is not True or score.get("all_mandatory_gates_pass") is not True
            or score.get("unmeasured_categories") != [] or not 95 <= score["total_earned"] <= 100):
        raise ValueError("Required score or gates missing. Inspect production_scorecard.json.")


def check_ledger(root, minutes, cycle):
    from scripts.production_acceptance import documentary_case_id, load_ledger
    request = json.loads((root / ".github/documentary-production-request.json").read_text(encoding="utf-8"))
    case = documentary_case_id(minutes, request["language"])
    rows = load_ledger(root / "build/acceptance" / f"{case}-cycle{cycle}.jsonl")
    if len(rows) != 1 or (rows[0]["case"], rows[0]["cycle"], rows[0]["verdict"]) != (case, cycle, "PASSED"):
        raise ValueError("Acceptance evidence is incomplete, failed or outside the duration band")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--generate")
    mode.add_argument("--check-video", action="store_true")
    mode.add_argument("--check-ledger", nargs=2, type=int)
    args = parser.parse_args()
    if args.generate:
        print(workflow(args.generate))
    elif args.check_video:
        check_video(ROOT)
    else:
        check_ledger(ROOT, *args.check_ledger)
