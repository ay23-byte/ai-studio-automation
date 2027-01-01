"""Process the local Timeline preview queue."""

import argparse
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--once", action="store_true", help="Process at most one queued preview and exit.")
    args = parser.parse_args()
    from core import preview_queue

    while True:
        job_id = preview_queue.run_one()
        if job_id is not None:
            print(f"Processed preview job #{job_id}.", flush=True)
        if args.once:
            break
        if job_id is None:
            time.sleep(2)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        pass
