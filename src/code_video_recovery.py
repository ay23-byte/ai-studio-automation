"""Retry failed scene production without publishing partial cache files."""
import os
from pathlib import Path
import tempfile
import subprocess

def recover_clip(destination, produce, validate, *, index, attempts=2):
    destination=Path(destination)
    if type(attempts) is not int or not 1<=attempts<=3:
        raise ValueError("Invalid retry budget")
    for attempt in range(1,attempts+1):
        try:
            with tempfile.TemporaryDirectory(dir=destination.parent) as work:
                candidate=Path(work)/"scene.mp4"
                produce(candidate)
                if not validate(candidate):
                    raise RuntimeError("Scene media validation failed")
                os.replace(candidate,destination)
            return destination
        except (OSError, RuntimeError, subprocess.SubprocessError) as exc:
            if attempt==attempts:
                raise RuntimeError(f"Scene {index+1} failed after {attempts} attempts: {type(exc).__name__}") from exc
