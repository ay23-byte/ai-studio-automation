"""Shared production contract registry (mission §5.3).

Every artifact exchanged between pipeline stages has a versioned JSON
Schema under ``schemas/contracts/``.  :func:`validate_contract` checks a
document against its schema; :func:`migrate_contract` upgrades older
documents to the current version.  Validation uses ``jsonschema`` when
installed (it is a dev/CI dependency) and fails closed with a clear error
otherwise — contracts are never silently unchecked.
"""
from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CONTRACTS_DIR = ROOT / "schemas" / "contracts"

# contract name -> (schema filename, current schema_version)
CONTRACTS: dict[str, tuple[str, int]] = {
    "production_request": ("production-request-v2.schema.json", 2),
    "research_dossier": ("research-dossier-v1.schema.json", 1),
    "source": ("source-v1.schema.json", 1),
    "claim": ("claim-v1.schema.json", 1),
    "script": ("script-v1.schema.json", 1),
    "chapter": ("chapter-v1.schema.json", 1),
    "scene": ("scene-v1.schema.json", 1),
    "character": ("character-v1.schema.json", 1),
    "visual_spec": ("visual-spec-v1.schema.json", 1),
    "animation_spec": ("animation-spec-v1.schema.json", 1),
    "narration": ("narration-v1.schema.json", 1),
    "subtitle_timing": ("subtitle-timing-v1.schema.json", 1),
    "audio_track": ("audio-track-v1.schema.json", 1),
    "timeline": ("timeline-v1.schema.json", 1),
    "render_artifact": ("render-artifact-v1.schema.json", 1),
    "quality_report": ("quality-report-v1.schema.json", 1),
    "publishing_package": ("publishing-package-v1.schema.json", 1),
}

_schemas: dict[str, dict] = {}


def _load_schema(name: str) -> dict:
    if name not in CONTRACTS:
        raise ValueError(f"Unknown contract {name!r}; expected one of {sorted(CONTRACTS)}")
    if name not in _schemas:
        filename, _version = CONTRACTS[name]
        path = CONTRACTS_DIR / filename
        if not path.is_file():
            raise ValueError(f"Contract schema missing: {path}")
        _schemas[name] = json.loads(path.read_text(encoding="utf-8"))
    return _schemas[name]


def contract_versions() -> dict[str, int]:
    """Current schema version for every registered contract."""
    return {name: version for name, (_file, version) in CONTRACTS.items()}


_registry = None


def _schema_store() -> dict:
    """Map every contract $id to its schema so cross-file $refs resolve locally."""
    return {_load_schema(name)["$id"]: _load_schema(name) for name in CONTRACTS}


def _make_validator(schema: dict):
    """Build a Draft 2020-12 validator with local cross-file $ref resolution.

    jsonschema >= 4.18 uses the ``referencing`` registry; older versions use
    ``RefResolver``.  Either way, ``$ref`` targets are loaded from this
    repository's schema files — never from the network.
    """
    import jsonschema
    global _registry
    try:
        from referencing import Registry, Resource
        use_registry = True
    except ImportError:
        use_registry = False
    if use_registry:
        if _registry is None:
            entries = [(uri, Resource.from_contents(s))
                       for uri, s in _schema_store().items()]
            _registry = Registry().with_resources(entries)
        try:
            return jsonschema.Draft202012Validator(schema, registry=_registry)
        except TypeError:  # jsonschema 4.17: no registry kwarg
            pass
    from jsonschema import RefResolver
    return jsonschema.Draft202012Validator(
        schema, resolver=RefResolver.from_schema(schema, store=_schema_store()))


def validate_contract(name: str, data) -> list[str]:
    """Validate a document against its contract schema.

    Returns a list of human-readable violations (empty when valid).
    Raises ValueError for unknown contracts or when jsonschema is missing.
    """
    schema = _load_schema(name)
    try:
        import jsonschema  # noqa: F401  (import check)
    except ImportError as exc:
        raise ValueError("jsonschema is required to validate contracts") from exc
    validator = _make_validator(schema)
    violations = []
    for error in sorted(validator.iter_errors(data), key=lambda e: list(e.path)):
        location = ".".join(str(part) for part in error.path) or "<root>"
        violations.append(f"{location}: {error.message}")
    return violations


def migrate_contract(name: str, data, *, from_version: int) -> dict:
    """Migrate a document to the current contract version.

    Only explicit, lossless migrations are supported.  Anything else raises
    instead of guessing.
    """
    if name not in CONTRACTS:
        raise ValueError(f"Unknown contract {name!r}; expected one of {sorted(CONTRACTS)}")
    _file, current = CONTRACTS[name]
    if from_version == current:
        return data
    if name == "production_request" and from_version == 1:
        from src.studio_request import migrate_v1_job
        return migrate_v1_job(data).to_dict()
    raise ValueError(
        f"No migration path for contract {name!r} from version {from_version} to {current}")
