"""Private-only publishing adapter around the existing, proven uploader.

This module contains no new OAuth implementation. It reuses ``core.uploader``
and refuses every path that is not private, verified and read back.
"""
from __future__ import annotations

import datetime as dt
import json
from pathlib import Path
from typing import Protocol

from .artifacts import sha256_file, write_json
from .config import CHANNEL_HANDLE, PRIVACY_STATUS, V2Config
from .logging import redact
from .models import QualityReport, UploadResult


class UploaderAdapter(Protocol):
    def verify_channel(self) -> dict: ...
    def upload(self, video: Path, title: str, description: str, tags: list,
               *, privacy_status: str, disable_scheduling: bool, marker: str,
               category_id: str, contains_synthetic: bool | None, expected_sha256: str) -> str: ...
    def reconcile_existing(self, video: Path, title: str, description: str, tags: list,
                           *, marker: str, category_id: str, contains_synthetic: bool | None,
                           expected_sha256: str, expected_existing_id: str) -> str:
        """Confirm an existing ID through the shared content guard; never insert."""
        ...
    def get_video_release_snapshot(self, video_id: str) -> dict: ...
    def find_private_video_by_marker(self, marker: str) -> str | None: ...


class ExistingUploaderAdapter:
    """Lazy wrapper; the protected uploader is imported only when publishing."""

    def verify_channel(self) -> dict:
        from core import uploader  # protected, existing implementation
        return uploader.verify_channel(force=True)

    def upload(self, video: Path, title: str, description: str, tags: list,
               *, privacy_status: str, disable_scheduling: bool, marker: str,
               category_id: str, contains_synthetic: bool | None, expected_sha256: str) -> str:
        from core import uploader
        return uploader.upload(video, title, description, tags, privacy_status=privacy_status,
                               disable_scheduling=disable_scheduling, marker=marker,
                               category_id=category_id, contains_synthetic=contains_synthetic,
                               expected_sha256=expected_sha256)

    def reconcile_existing(self, video: Path, title: str, description: str, tags: list,
                           *, marker: str, category_id: str, contains_synthetic: bool | None,
                           expected_sha256: str, expected_existing_id: str) -> str:
        # Supplying the known ID makes the low-level path refuse an insert if
        # the original marker is missing. It also enforces the content-hash
        # lock and intent used by every other reviewed upload on this storage.
        from core import uploader
        return uploader.upload(video, title, description, tags, privacy_status="private",
                               disable_scheduling=True, marker=marker, category_id=category_id,
                               contains_synthetic=contains_synthetic, expected_sha256=expected_sha256,
                               expected_existing_id=expected_existing_id)

    def get_video_release_snapshot(self, video_id: str) -> dict:
        from core import uploader
        return uploader.get_video_release_snapshot(video_id)

    def find_private_video_by_marker(self, marker: str) -> str | None:
        from core import uploader
        return uploader.find_private_video_by_marker(marker)


class PrivatePublisher:
    def __init__(self, ledger_path: Path, config: V2Config):
        self.ledger_path = Path(ledger_path)
        self.config = config
        self.ledger_path.parent.mkdir(parents=True, exist_ok=True)

    def _load(self) -> list[dict]:
        if not self.ledger_path.exists():
            return []
        try:
            value = json.loads(self.ledger_path.read_text(encoding="utf-8"))
        except (OSError, UnicodeError, ValueError) as exc:
            raise RuntimeError("Upload ledger is unreadable; inspect the channel before retrying.") from exc
        if not isinstance(value, list) or any(not isinstance(item, dict) for item in value):
            raise RuntimeError("Upload ledger is invalid; inspect the channel before retrying.")
        return value

    def publish(self, *, video: Path, metadata: dict, quality: QualityReport,
                version: str = "v1", uploader: UploaderAdapter | None = None,
                content_hash: str = "", review_package: Path | None = None,
                expected_mode: str | None = None) -> UploadResult:
        # A local ledger cannot protect separate machines, but it must serialize
        # processes that share this ledger; otherwise two readers can both insert.
        from filelock import FileLock, Timeout
        from core.upload_guard import ReviewPackageBusy, review_package_lock
        root = Path(review_package) if review_package else Path(video).parent / "shared_review_package"
        try:
            with FileLock(str(self.ledger_path) + ".lock", timeout=0), review_package_lock(root):
                return self._publish_locked(video=video, metadata=metadata, quality=quality, version=version,
                                            uploader=uploader, content_hash=content_hash,
                                            review_package=review_package, expected_mode=expected_mode)
        except (Timeout, ReviewPackageBusy):
            return UploadResult(state="UPLOAD_FAILED", error="Another v2 build or release is already in progress.")
        except RuntimeError as exc:
            return UploadResult(state="UPLOAD_FAILED", error=redact(str(exc))[:1000])

    def _publish_locked(self, *, video: Path, metadata: dict, quality: QualityReport,
                        version: str, uploader: UploaderAdapter | None, content_hash: str,
                        review_package: Path | None, expected_mode: str | None) -> UploadResult:
        if PRIVACY_STATUS != "private":
            raise RuntimeError("v2 privacy constant must remain private")
        if not Path(video).is_file():
            return UploadResult(state="UPLOAD_FAILED", error="video file is missing")
        actual_hash = sha256_file(video)
        if content_hash and content_hash != actual_hash:
            return UploadResult(state="REVIEW_REQUIRED", error="content hash does not match the current video")
        content_hash = actual_hash
        marker = f"PV2-CONTENT:{content_hash}:{version}"
        ledger = self._load()
        if quality.upload_eligibility != "PASS":
            return UploadResult(state="QUALITY_REJECTED", marker=marker, content_hash=content_hash,
                                version=version, error="quality decision is not PASS",
                                evidence=quality.decision())
        if not self.config.upload_enabled:
            return UploadResult(state="SKIPPED", marker=marker, content_hash=content_hash,
                                version=version, error="PV2_UPLOAD is not enabled")

        # A machine QA PASS is not human approval. Use the shared contract even
        # when a caller provides a custom uploader adapter.
        from core import review_contract as contract
        root = Path(review_package) if review_package else Path(video).parent / "shared_review_package"
        try:
            decisions = contract.load_decisions_text((root / contract.DECISIONS_NAME).read_text(encoding="utf-8"))
            review = contract.evaluate_release(root, decisions, expected_sha256=content_hash,
                                               expected_mode=expected_mode)
            if not review.get("allowed"):
                raise ValueError("; ".join(review.get("blocking", [])[:4]))
            reviewed = contract.approved_publish_metadata(contract.read_manifest(root))
            # Refuse an explicitly supplied conflicting field; never replace a
            # reviewed title or description with a later pipeline value.
            for key in ("title", "description", "tags", "category_id", "contains_synthetic"):
                if key in metadata and metadata[key] != reviewed[key]:
                    raise ValueError(f"{key} differs from the reviewed upload metadata")
        except (OSError, ValueError, contract.ContractError) as exc:
            return UploadResult(state="REVIEW_REQUIRED", marker=marker, content_hash=content_hash,
                                version=version, error=f"Exact-file human review required: {exc}"[:1000])
        from core.uploader import description_with_marker, release_metadata_problems
        description = description_with_marker(reviewed["description"],
                                              f"AI-STUDIO-REVIEWED-SHA256:{content_hash}")
        expected_description = description_with_marker(description, marker)
        expected_remote = {"title": reviewed["title"], "description": expected_description,
                           "tags": reviewed["tags"], "categoryId": reviewed["category_id"],
                           "contains_synthetic": reviewed["contains_synthetic"]}
        adapter = uploader or ExistingUploaderAdapter()
        video_id = ""
        reused = False
        try:
            channel = adapter.verify_channel()
            if not isinstance(channel, dict) or not channel.get("verified") or not channel.get("id"):
                raise RuntimeError("authenticated channel could not be verified")
            channel_id = channel["id"]
            handle = str(channel.get("handle") or "").lower().lstrip("@")
            if handle and handle != CHANNEL_HANDLE.lower().lstrip("@"):
                raise RuntimeError("authenticated channel handle does not match the target")
            # A previous attempt may have created a video even when read-back failed.
            previous = next((r for r in reversed(ledger)
                             if r.get("marker") == marker and r.get("video_id")), None)
            if previous:
                video_id = previous["video_id"]
                reused = True
            else:
                video_id = adapter.find_private_video_by_marker(marker) or ""
                reused = bool(video_id)
                if not video_id:
                    # Persist intent before the network call. An interrupted/ambiguous
                    # request must be reconciled manually rather than retried blindly.
                    if any(r.get("marker") == marker and r.get("state") == "UPLOAD_PENDING" for r in ledger):
                        raise RuntimeError("previous upload outcome is unknown; reconcile the marker before retrying")
                    ledger.append({"marker": marker, "state": "UPLOAD_PENDING"})
                    write_json(self.ledger_path, ledger)
                    video_id = adapter.upload(
                        Path(video), reviewed["title"], description, reviewed["tags"],
                        privacy_status="private", disable_scheduling=True, marker=marker,
                        category_id=reviewed["category_id"], contains_synthetic=reviewed["contains_synthetic"],
                        expected_sha256=content_hash)
                    if not video_id:
                        raise RuntimeError("upload did not return a video ID")
                    # Record the ID before read-back so failed verification cannot
                    # cause a second upload on retry.
                    ledger.append({"marker": marker, "state": "UPLOAD_UNVERIFIED", "video_id": video_id})
                    write_json(self.ledger_path, ledger)
            if reused:
                # Do not let ledger/marker reuse bypass the common reviewed-byte
                # lock and an unresolved intent from a different release path.
                # Custom adapters must implement the same no-insert contract;
                # an older adapter without it fails closed.
                reconcile = getattr(adapter, "reconcile_existing", None)
                if not callable(reconcile):
                    raise RuntimeError("Uploader cannot reconcile a known ID through the reviewed-content guard.")
                reconciled = reconcile(
                    Path(video), reviewed["title"], description, reviewed["tags"],
                    marker=marker, category_id=reviewed["category_id"],
                    contains_synthetic=reviewed["contains_synthetic"], expected_sha256=content_hash,
                    expected_existing_id=video_id)
                if str(reconciled or "") != str(video_id):
                    raise RuntimeError("The existing upload could not be reconciled to its known ID.")
            stored = adapter.get_video_release_snapshot(video_id)
            problems = []
            if not stored.get("found"):
                problems.append("YouTube did not return the uploaded video")
            if stored.get("privacy_status") != "private":
                problems.append(f"privacy read-back was {stored.get('privacy_status')!r}")
            if stored.get("publish_at"):
                problems.append("video has a scheduled publish time")
            if stored.get("channel_id") != channel_id:
                problems.append("uploaded video channel is missing or does not match the verified channel")
            if stored.get("upload_status") not in {"uploaded", "processed"}:
                problems.append("YouTube did not confirm that the video was accepted")
            problems.extend(release_metadata_problems(stored, expected_remote))
            if problems:
                raise RuntimeError("; ".join(problems))
            result = UploadResult(
                state="UPLOADED_PRIVATE", video_id=video_id, privacy="private",
                uploaded_at=dt.datetime.now(dt.timezone.utc).isoformat(), marker=marker,
                content_hash=content_hash, version=version, reused_existing_upload=reused,
                evidence={"readback": redact(stored), "channel_handle": CHANNEL_HANDLE})
        except Exception as exc:  # Any upload error must be reported, never hidden.
            video_id = str(getattr(exc, "video_id", None) or video_id or "")
            result = UploadResult(state="UPLOAD_FAILED", video_id=video_id, marker=marker,
                                  content_hash=content_hash, version=version,
                                  error=redact(str(exc))[:1000])
        ledger.append(result.__dict__)
        write_json(self.ledger_path, ledger)
        write_json(self.ledger_path.with_name("last_upload_result.json"), result.__dict__)
        return result
