"""Local project recovery archives with bounded, verified extraction."""

import hashlib
import json
import os
import re
import shutil
import sqlite3
import tempfile
import zipfile
from contextlib import closing
from pathlib import Path

_DB_FILE = "db/studio.sqlite"
_MEDIA_NAME = re.compile(
    r"build/(?:studio_assets/[0-9a-f]{32}\.(?:png|jpg|webp|mp4|wav)|"
    r"timeline_previews/[1-9][0-9]*/draft-[1-9][0-9]*\.mp4)"
)
_DIGEST = re.compile(r"[0-9a-f]{64}")
_MAX_FILES = 2000
_MAX_BYTES = 4 * 1024**3
_MAX_MANIFEST = 1024 * 1024


def _catalog(database: Path) -> tuple[dict[str, str], set[str]]:
    """Verify SQLite and read the project media relationships from the snapshot."""
    with closing(sqlite3.connect(database.resolve().as_uri() + "?mode=ro&immutable=1", uri=True)) as conn:
        if conn.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
            raise ValueError("The SQLite snapshot failed its integrity check.")
        if conn.execute("PRAGMA foreign_key_check").fetchone():
            raise ValueError("The SQLite snapshot has broken relationships.")
        version = conn.execute("SELECT value FROM schema_meta WHERE key='schema_version'").fetchone()
        if version is None or int(version[0]) < 9:
            raise ValueError("This workspace schema is unsupported.")
        assets = {}
        for asset_id, raw in conn.execute("SELECT id, metadata_json FROM project_assets WHERE status='completed'"):
            metadata = json.loads(raw or "{}")
            if not isinstance(metadata, dict):
                raise ValueError("A completed asset is missing valid recovery metadata.")
            name = f'build/studio_assets/{asset_id}.{metadata.get("extension", "")}'
            digest = metadata.get("sha256")
            if not _MEDIA_NAME.fullmatch(name) or not isinstance(digest, str) or not _DIGEST.fullmatch(digest):
                raise ValueError("A completed asset is missing valid recovery metadata.")
            assets[name] = digest
        previews = {f"build/timeline_previews/{project}/draft-{version_id}.mp4" for project, version_id in
                    conn.execute("SELECT project_id, id FROM timeline_versions")}
    return assets, previews


def _copy(source, destination, limit: int) -> tuple[int, str]:
    count = 0
    digest = hashlib.sha256()
    while chunk := source.read(1024 * 1024):
        count += len(chunk)
        if count > limit:
            raise ValueError("The archive exceeds its declared size or backup limit.")
        digest.update(chunk)
        destination.write(chunk)
    return count, digest.hexdigest()


def create_archive(destination: Path) -> dict:
    from core import config, db

    destination = destination.absolute()
    if os.path.lexists(destination):
        raise FileExistsError("Choose a new backup file.")
    root = config.BUILD_DIR.resolve()
    with tempfile.TemporaryDirectory(dir=destination.parent) as work:
        directory = Path(work)
        database = directory / "studio.sqlite"
        db.snapshot_database(database)
        assets, preview_names = _catalog(database)
        previews = {name for name in preview_names if (root / name.removeprefix("build/")).is_file()}
        sources = {_DB_FILE: database, **{name: root / name.removeprefix("build/") for name in assets.keys() | previews}}
        if len(sources) > _MAX_FILES:
            raise ValueError("The workspace has too many files for one recovery archive.")
        archive_path = directory / "workspace.zip"
        records, remaining = {}, _MAX_BYTES
        archive_path.touch(mode=0o600, exist_ok=False)
        with zipfile.ZipFile(archive_path, "w", compression=zipfile.ZIP_STORED) as archive:
            for name, path in sorted(sources.items()):
                if name != _DB_FILE and (path.resolve() != path or not path.is_file()):
                    raise ValueError(f"Missing or unsafe workspace media: {name}")
                with path.open("rb") as source, archive.open(name, "w", force_zip64=True) as output:
                    size, digest = _copy(source, output, remaining)
                if name in assets and assets[name] != digest:
                    raise ValueError(f"Workspace asset checksum changed: {name}")
                remaining -= size
                records[name] = {"bytes": size, "sha256": digest}
            archive.writestr("manifest.json", json.dumps({"version": 1, "files": records}, sort_keys=True))
        # A same-directory hard link publishes the complete file without replacing an existing path.
        os.link(archive_path, destination)
    return {"files": len(records), "bytes": _MAX_BYTES - remaining}


def _extract_verified(archive_path: Path, staging: Path) -> dict:
    if archive_path.stat().st_size > _MAX_BYTES + _MAX_MANIFEST * 2:
        raise ValueError("The backup archive exceeds the size limit.")
    with zipfile.ZipFile(archive_path) as archive:
        entries = archive.infolist()
        names = {entry.filename for entry in entries}
        if (not 2 <= len(entries) <= _MAX_FILES + 1 or len(names) != len(entries)
                or "manifest.json" not in names or _DB_FILE not in names):
            raise ValueError("Invalid or duplicated recovery archive entries.")
        if (any(entry.compress_type != zipfile.ZIP_STORED or entry.flag_bits & 1 for entry in entries)
                or archive.getinfo("manifest.json").file_size > _MAX_MANIFEST
                or sum(entry.file_size for entry in entries) > _MAX_BYTES + _MAX_MANIFEST):
            raise ValueError("Unsupported archive compression, encryption or size.")
        manifest = json.loads(archive.read("manifest.json"))
        records = manifest.get("files") if isinstance(manifest, dict) and manifest.get("version") == 1 else None
        if not isinstance(records, dict) or set(records) != names - {"manifest.json"}:
            raise ValueError("The manifest does not match the recovery archive.")
        for name, record in records.items():
            if name != _DB_FILE and not _MEDIA_NAME.fullmatch(name):
                raise ValueError("The archive contains an unsupported workspace path.")
            size = archive.getinfo(name).file_size
            if (not isinstance(record, dict) or record.get("bytes") != size
                    or not isinstance(record.get("sha256"), str) or not _DIGEST.fullmatch(record["sha256"])):
                raise ValueError("Invalid file size or checksum in the recovery manifest.")
        total = sum(record["bytes"] for record in records.values())
        if total > _MAX_BYTES:
            raise ValueError("The recovery archive exceeds the size limit.")
        for name, record in records.items():
            path = staging / name
            path.parent.mkdir(parents=True, exist_ok=True)
            with archive.open(name) as source, path.open("xb") as output:
                size, digest = _copy(source, output, record["bytes"])
            if size != record["bytes"] or digest != record["sha256"]:
                raise ValueError("A recovery file failed its checksum.")
    assets, previews = _catalog(staging / _DB_FILE)
    media = set(records) - {_DB_FILE}
    if not assets.keys() <= media or not media <= assets.keys() | previews:
        raise ValueError("The database and archived media do not match.")
    if any(records[name]["sha256"] != digest for name, digest in assets.items()):
        raise ValueError("Archived asset checksums do not match the database.")
    return {"files": len(records), "bytes": total, "assets": len(assets), "previews": len(media - assets.keys())}


def verify_archive(archive: Path) -> dict:
    with tempfile.TemporaryDirectory() as directory:
        return _extract_verified(archive, Path(directory))


def restore_archive(archive: Path, destination: Path) -> dict:
    destination = destination.absolute()
    if os.path.lexists(destination):
        raise FileExistsError("Restore requires a new directory.")
    with tempfile.TemporaryDirectory(dir=destination.parent) as directory:
        staging = Path(directory)
        result = _extract_verified(archive, staging)
        destination.mkdir(mode=0o700)
        try:
            for section in staging.iterdir():
                section.rename(destination / section.name)
        except OSError:
            shutil.rmtree(destination)
            raise
    return result
