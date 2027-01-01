"""Voice-model licensing register and per-build voice identity resolution.

Mission 03 items 25 and 26: publish only with properly licensed models and
authorized voices, and never with unauthorized cloning or paid providers.

The gap this closes is concrete and measurable. ``core.voice`` resolves a
reference recording for Chatterbox, and when none is configured it returns
``None`` -- after which ``chatterbox_reference_fingerprint()`` reports the literal
string ``"default-speaker"``. Two builds made months apart, on different versions
of the model package, therefore record *the same* identity while the underlying
speaker may differ. That is simultaneously a licensing hole (the bundled speaker
is a real person whose sample ships inside the package) and a silent break in the
long-form speaker-consistency claim of items 11 and 12.

So this module does two things. It keeps a register of engines with an explicit
authorization state -- where ``unreviewed`` is a real value and not a soft yes --
and it resolves the *actual* voice identity of a build: engine, installed package
version, catalogue voice where one is named, and a content digest of the reference
recording when the build supplies one.

Blocking policy is deliberately narrow:

* ``unauthorized`` (a paid provider, or an engine absent from the register)
  **blocks** publication -- that is the requirement items 25/26 state outright.
* ``unreviewed`` produces a finding that must be visible to a human, and does not
  block. Flipping it to blocking today would fail every live smoke run, because
  ``narration-live-smoke.yml`` deliberately sets no reference audio; pretending
  the licence was reviewed to get a green check would be the opposite of honest.
"""
from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_PATH = REPO_ROOT / "config" / "voice_licensing.json"
SCHEMA = "voice_licensing_register_v1"
AUTHORIZATION_VALUES = ("authorized", "unreviewed", "unauthorized")
PAID_CLASSES = frozenset({"paid_metered", "paid_subscription"})
_BLOCKING = "unauthorized"


class LicensingError(ValueError):
    """Raised when the register is unusable."""


def _require(condition: bool, message: str) -> None:
    if not condition:
        raise LicensingError(message)


def load_register(path: str | Path | None = None) -> dict[str, Any]:
    target = Path(path) if path else DEFAULT_PATH
    try:
        data = json.loads(target.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise LicensingError(f"voice licensing register is missing: {target}") from exc
    except (OSError, ValueError) as exc:
        raise LicensingError(f"voice licensing register at {target} is unreadable: {exc}") from exc
    _require(isinstance(data, dict) and data.get("schema") == SCHEMA,
             f"{target.name}: unsupported schema {data.get('schema') if isinstance(data, dict) else data!r}")
    engines = data.get("engines")
    _require(isinstance(engines, dict) and engines, f"{target.name}: engines must be a non-empty object")
    for name, record in engines.items():
        label = f"{target.name}: engine {name}"
        _require(isinstance(record, dict), f"{label}: record must be an object")
        _require(record.get("authorization") in AUTHORIZATION_VALUES,
                 f"{label}: authorization must be one of {AUTHORIZATION_VALUES}")
        _require(str(record.get("review_basis") or "").strip(), f"{label}: review_basis is required")
        _require(str(record.get("clone_risk") or "").strip(), f"{label}: clone_risk is required")
    return data


def record_for(engine: str, *, data: dict[str, Any] | None = None) -> dict[str, Any]:
    """The register entry for an engine. Unknown engines are unauthorized, not unknown-safe."""
    resolved = data or load_register()
    key = str(engine or "").strip().lower()
    record = resolved["engines"].get(key)
    if record is None:
        return {"engine": key or "(unset)", "display_name": key or "(unset)",
                "package": None, "pinned_version": None, "cost_class": None,
                "authorization": "unauthorized",
                "review_basis": "engine is not present in the voice licensing register",
                "clone_risk": "unknown", "required_evidence": ["register entry for this engine"]}
    return {**record, "engine": key}


def installed_version(package: str | None) -> str | None:
    """Version actually installed, which is what a build's identity should cite."""
    if not package:
        return None
    try:
        from importlib.metadata import version
        return str(version(package))
    except Exception:
        return None


def reference_digest(path: str | Path | None) -> dict[str, Any]:
    """Content identity of a reference recording; never metadata-only.

    ``core.voice._reference_digest`` documents why metadata caching was wrong here:
    an in-place rewrite keeps (dev, ino, size, mtime) stable and reused a previous
    speaker's cached phrases. The same rule applies to the licensing record.
    """
    if not path:
        return {"reference_kind": "none", "reference_sha256": None, "reference_bytes": None}
    target = Path(str(path)).expanduser()
    if not target.is_file():
        return {"reference_kind": "missing", "reference_sha256": None, "reference_bytes": None,
                "reference_path": str(target)}
    digest = hashlib.sha256(target.read_bytes()).hexdigest()
    return {"reference_kind": "configured", "reference_sha256": digest,
            "reference_bytes": target.stat().st_size, "reference_path": str(target)}


def resolve(engine: str, *, voice: str | None = None,
            reference_path: str | Path | None = None,
            data: dict[str, Any] | None = None) -> dict[str, Any]:
    """Everything that identifies the voice a build is about to use."""
    record = record_for(engine, data=data)
    reference = reference_digest(reference_path)
    installed = installed_version(record.get("package"))
    pinned = record.get("pinned_version")
    identity = {
        "schema": "voice_identity_v1",
        "engine": record["engine"],
        "display_name": record.get("display_name"),
        "package": record.get("package"),
        "pinned_version": pinned,
        "installed_version": installed,
        "version_drift": bool(installed and pinned and installed != pinned),
        "catalogue_voice": str(voice) if voice else None,
        "authorization": record["authorization"],
        "cost_class": record.get("cost_class"),
        "clone_risk": record.get("clone_risk"),
        "identity_verified": (reference["reference_kind"] == "configured"
                              and bool(reference["reference_sha256"])),
        **reference,
    }
    identity["reported_speaker"] = (reference.get("reference_sha256") or "default-speaker"
                                    if record["engine"] == "chatterbox" else identity["catalogue_voice"])
    return identity


def assessment(identity: dict[str, Any], *, data: dict[str, Any] | None = None) -> dict[str, Any]:
    """Turn an identity into a publish/block decision with the reasons attached."""
    engine = identity.get("engine")
    record = record_for(engine, data=data)
    reasons: list[str] = []
    blocking = False
    authorization = record.get("authorization")

    if authorization == "unauthorized":
        blocking = True
        reasons.append(f"engine {engine!r} is not authorized for publication: {record.get('review_basis')}")
    elif authorization == "unreviewed":
        reasons.append(f"licence for engine {engine!r} has not been reviewed in this repository; "
                       f"required evidence: {', '.join(record.get('required_evidence') or ['(none listed)'])}")

    if identity.get("cost_class") in PAID_CLASSES:
        blocking = True
        reasons.append("mission 03 item 26 forbids paid providers; this engine is metered or subscription")

    if engine == "chatterbox" and not identity.get("identity_verified"):
        # The bundled speaker is a real person; publishing without recording which
        # one means the studio cannot answer "whose voice is this" later.
        reasons.append("voice-conditioned synthesis is using the package's bundled speaker; "
                       "the build records no speaker digest, so long-form identity across "
                       "model updates is unverifiable (items 11, 12, 25)")

    if identity.get("version_drift"):
        reasons.append(f"installed {identity.get('package')} is {identity.get('installed_version')} "
                       f"but the register pins {identity.get('pinned_version')}")

    status = "UNAUTHORIZED" if blocking else ("UNVERIFIED" if reasons else "AUTHORIZED")
    return {"status": status, "blocking": blocking, "reasons": reasons,
            "authorization": authorization, "engine": engine}


def channel_reference(channel: dict[str, Any] | None) -> str | None:
    """Read a channel profile's authorized reference recording, if it declares one."""
    if not isinstance(channel, dict):
        return None
    for key in ("voice_reference_audio", "reference_audio", "voice_reference"):
        value = channel.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return None


_SAFE_ID = re.compile(r"[^a-z0-9._-]+")


def register_digest(data: dict[str, Any] | None = None) -> str:
    payload = json.dumps((data or load_register()).get("engines"), sort_keys=True,
                         ensure_ascii=False)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()
