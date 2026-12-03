import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from core import uploader


class PrivateUploadTests(unittest.TestCase):
    @patch("core.uploader.MediaFileUpload")
    @patch("core.uploader._creds")
    @patch("core.uploader.build")
    @patch("core.uploader._publish_time")
    def test_private_upload_ignores_configured_publish_time(
        self, publish_time, build, creds, media
    ):
        publish_time.return_value = "2030-01-01T12:00:00.000Z"
        request = MagicMock()
        request.next_chunk.side_effect = [(None, {"id": "video123"})]
        youtube = MagicMock()
        youtube.videos.return_value.insert.return_value = request
        youtube.videos.return_value.list.return_value.execute.return_value = {"items": [{
            "status": {"privacyStatus": "private", "uploadStatus": "uploaded"},
            "snippet": {"channelId": "UC_test", "title": "Title", "description": "Description",
                        "tags": ["news"], "categoryId": "27"}}]}
        # Uploads now verify the authenticated channel before any write.
        youtube.channels.return_value.list.return_value.execute.return_value = {
            "items": [{"id": "UC_test", "snippet": {
                "title": "Engineering Physics", "customUrl": "@engineeringphysics-n5g"}}]
        }
        uploader._VERIFIED_CHANNEL.clear()
        build.return_value = youtube

        video_id = uploader.upload(
            Path("review_short.mp4"), "Title", "Description", ["news"],
            privacy_status="private", disable_scheduling=True
        )

        self.assertEqual(video_id, "video123")
        _, kwargs = youtube.videos.return_value.insert.call_args
        self.assertEqual(kwargs["body"]["status"]["privacyStatus"], "private")
        self.assertNotIn("publishAt", kwargs["body"]["status"])
        publish_time.assert_not_called()

    @patch("core.uploader.MediaFileUpload")
    @patch("core.uploader._creds")
    @patch("core.uploader.build")
    @patch("core.uploader.time.sleep")
    def test_upload_request_is_not_success_without_private_readback(self, sleep, build, creds, media):
        youtube = build.return_value
        request = youtube.videos.return_value.insert.return_value
        request.next_chunk.return_value = (None, {"id": "uncertain123"})
        youtube.videos.return_value.list.return_value.execute.return_value = {"items": []}
        youtube.channels.return_value.list.return_value.execute.return_value = {
            "items": [{"id": "UC_test", "snippet": {"title": "Engineering Physics",
                                                        "customUrl": "@engineeringphysics-n5g"}}]}
        uploader._VERIFIED_CHANNEL.clear()
        with self.assertRaises(uploader.UploadVerificationError) as caught:
            uploader.upload(Path("short.mp4"), "Title", "Description", [])
        self.assertEqual(caught.exception.video_id, "uncertain123")
        self.assertEqual(sleep.call_count, 2)
        self.assertEqual(youtube.videos.return_value.insert.call_count, 1)

    def test_channel_verification_cannot_be_disabled_before_upload(self):
        with patch("core.uploader.build") as build, patch("core.uploader._creds"), \
             patch("core.uploader.verify_channel", return_value={"verified": False, "skipped": True}):
            with self.assertRaises(uploader.ChannelMismatchError):
                uploader.upload(Path("video.mp4"), "Title", "Description", [])
        build.return_value.videos.return_value.insert.assert_not_called()

    def test_metadata_or_channel_mismatch_retains_the_remote_video_id(self):
        for change in ("description", "channel", "synthetic"):
            with self.subTest(change=change), patch("core.uploader.MediaFileUpload"), \
                 patch("core.uploader._creds"), patch("core.uploader.build") as build, \
                 patch("core.uploader.verify_channel", return_value={"verified": True, "id": "UC_test"}):
                youtube = build.return_value
                youtube.videos.return_value.insert.return_value.next_chunk.return_value = (None, {"id": "yt-uncertain"})
                snippet = {"channelId": "UC_test", "title": "Title", "description": "Description",
                           "tags": ["news"], "categoryId": "27"}
                status = {"privacyStatus": "private", "uploadStatus": "uploaded", "containsSyntheticMedia": False}
                if change == "description":
                    snippet["description"] = "Changed remotely"
                elif change == "channel":
                    snippet["channelId"] = "UC_other"
                else:
                    status["containsSyntheticMedia"] = True
                youtube.videos.return_value.list.return_value.execute.return_value = {"items": [{
                    "status": status, "snippet": snippet}]}
                with self.assertRaises(uploader.UploadVerificationError) as caught:
                    uploader.upload(Path("video.mp4"), "Title", "Description", ["news"], contains_synthetic=False)
                self.assertEqual(caught.exception.video_id, "yt-uncertain")

    def test_missing_previously_reconciled_marker_cannot_trigger_a_new_insert(self):
        with patch("core.uploader._creds"), patch("core.uploader.build") as build, \
             patch("core.uploader.verify_channel", return_value={"verified": True, "id": "UC_test"}), \
             patch("core.uploader.find_private_video_by_marker", return_value=None):
            with self.assertRaises(uploader.UploadVerificationError) as caught:
                uploader.upload(Path("video.mp4"), "Title", "Description", [], marker="marker",
                                expected_existing_id="previous-id")
        self.assertEqual(caught.exception.video_id, "previous-id")
        build.return_value.videos.return_value.insert.assert_not_called()

    def test_hash_and_retry_markers_are_written_in_full_and_read_back(self):
        with tempfile.TemporaryDirectory() as temp, patch("core.uploader.MediaFileUpload"), \
             patch("core.uploader._creds"), patch("core.uploader.build") as build, \
             patch("core.uploader._cfg.BUILD_DIR", Path(temp) / "build"), \
             patch("core.uploader.verify_channel", return_value={"verified": True, "id": "UC_test"}), \
             patch("core.uploader.find_private_video_by_marker", return_value=None):
            video = Path(temp) / "video.mp4"
            video.write_bytes(b"reviewed bytes")
            digest = hashlib.sha256(video.read_bytes()).hexdigest()
            hash_marker = "AI-STUDIO-REVIEWED-SHA256:" + digest
            description = uploader.description_with_marker("x" * 4700, hash_marker)
            retry_marker = "AI_STUDIO_DEDUPE:shorts:abc"
            youtube = build.return_value
            youtube.videos.return_value.insert.return_value.next_chunk.return_value = (None, {"id": "yt123"})
            def readback(**kwargs):
                body = youtube.videos.return_value.insert.call_args.kwargs["body"]
                return {"items": [{"status": {"privacyStatus": "private", "uploadStatus": "uploaded"},
                                   "snippet": {**body["snippet"], "channelId": "UC_test"}}]}
            youtube.videos.return_value.list.return_value.execute.side_effect = readback
            self.assertEqual(uploader.upload(video, "Title", description, ["news"], marker=retry_marker,
                                             expected_sha256=digest), "yt123")
            stored = youtube.videos.return_value.insert.call_args.kwargs["body"]["snippet"]["description"]
            self.assertIn(hash_marker, stored.splitlines())
            self.assertIn(retry_marker, stored.splitlines())
            self.assertLessEqual(len(stored.encode("utf-8")), 5000)
            with self.assertRaisesRegex(ValueError, "exceed"):
                uploader.upload(video, "Title", "x" * 5000, [], marker=retry_marker)

    def test_reviewed_content_guard_blocks_an_ambiguous_retry_across_markers(self):
        from core.upload_guard import UploadReconciliationRequired

        with tempfile.TemporaryDirectory() as temp, \
             patch("core.uploader._cfg.BUILD_DIR", Path(temp) / "build"), \
             patch("core.uploader.find_private_video_by_marker", return_value=None), \
             patch("core.uploader._upload_private", side_effect=RuntimeError("connection lost")) as insert:
            video = Path(temp) / "review.mp4"
            video.write_bytes(b"reviewed content")
            digest = hashlib.sha256(video.read_bytes()).hexdigest()
            with self.assertRaisesRegex(RuntimeError, "connection lost"):
                uploader.upload(video, "Title", "Description", [], marker="job-one", expected_sha256=digest)
            record = json.loads((Path(temp) / "build" / ".content-upload" / digest / "upload_intent.json").read_text())
            self.assertEqual(record["status"], "unknown")
            with self.assertRaisesRegex(UploadReconciliationRequired, "unresolved"):
                uploader.upload(video, "Title", "Description", [], marker="job-two", expected_sha256=digest)
            self.assertEqual(insert.call_count, 1)

    def test_reviewed_content_guard_reuses_known_id_and_refuses_a_different_marker(self):
        with tempfile.TemporaryDirectory() as temp, patch("core.uploader.MediaFileUpload"), \
             patch("core.uploader._creds"), patch("core.uploader.build") as build, \
             patch("core.uploader._cfg.BUILD_DIR", Path(temp) / "build"), \
             patch("core.uploader.verify_channel", return_value={"verified": True, "id": "UC_test"}):
            video = Path(temp) / "review.mp4"
            video.write_bytes(b"reviewed content")
            digest = hashlib.sha256(video.read_bytes()).hexdigest()
            identity = "AI-STUDIO-REVIEWED-SHA256:" + digest
            remote = {"created": False}
            youtube = build.return_value

            def find(marker):
                return "video-123" if remote["created"] and marker in {identity, "job-one"} else None

            def inserted(**_kwargs):
                remote["created"] = True
                return None, {"id": "video-123"}

            def readback(**_kwargs):
                body = youtube.videos.return_value.insert.call_args.kwargs["body"]
                return {"items": [{"status": {"privacyStatus": "private", "uploadStatus": "uploaded"},
                                   "snippet": {**body["snippet"], "channelId": "UC_test"}}]}

            youtube.videos.return_value.insert.return_value.next_chunk.side_effect = inserted
            youtube.videos.return_value.list.return_value.execute.side_effect = readback
            with patch("core.uploader.find_private_video_by_marker", side_effect=find):
                for _ in range(2):
                    self.assertEqual(uploader.upload(video, "Title", "Description", [], marker="job-one",
                                                     expected_sha256=digest), "video-123")
                with self.assertRaises(uploader.UploadVerificationError):
                    uploader.upload(video, "Title", "Description", [], marker="job-two", expected_sha256=digest)
            self.assertEqual(youtube.videos.return_value.insert.call_count, 1)

    def test_reviewed_content_lock_serializes_different_entry_points(self):
        from filelock import FileLock

        with tempfile.TemporaryDirectory() as temp, \
             patch("core.uploader._cfg.BUILD_DIR", Path(temp) / "build"), \
             patch("core.uploader._upload_private") as insert:
            video = Path(temp) / "review.mp4"
            video.write_bytes(b"reviewed content")
            digest = hashlib.sha256(video.read_bytes()).hexdigest()
            directory = Path(temp) / "build" / ".content-upload" / digest
            directory.mkdir(parents=True)
            with FileLock(str(directory / "upload.lock"), timeout=0):
                with self.assertRaisesRegex(RuntimeError, "already in progress"):
                    uploader.upload(video, "Title", "Description", [], marker="job-two", expected_sha256=digest)
            insert.assert_not_called()

    def test_marker_append_preserves_reviewed_description_whitespace(self):
        marker = "AI-STUDIO-REVIEWED-SHA256:" + "a" * 64
        for original in ("", "  leading and trailing  ", "line one\n\n", "\n  whitespace\n"):
            with self.subTest(original=original):
                result = uploader.description_with_marker(original, marker)
                self.assertEqual(result, original + "\n\n" + marker if original else marker)
                self.assertEqual(uploader.description_with_marker(result, marker), result)

    def test_marker_search_requires_an_exact_line_not_a_substring(self):
        youtube = MagicMock()
        marker = "AI_STUDIO_SOURCE_RUN_ID:123"
        for description in (marker + "4", "prefix " + marker, marker + " suffix"):
            with self.subTest(description=description):
                youtube.videos.return_value.list.return_value.execute.return_value = {"items": [{
                    "id": "different", "snippet": {"description": description},
                    "status": {"privacyStatus": "private"}}]}
                self.assertIsNone(uploader._marker_match(youtube, ["different"], marker))

    def test_existing_public_playlist_never_receives_a_private_video(self):
        with patch("core.uploader._creds"), patch("core.uploader.build") as build:
            yt = build.return_value
            yt.playlists.return_value.list.return_value.execute.return_value = {"items": [{
                "id": "public-list", "snippet": {"title": "Science"},
                "status": {"privacyStatus": "public"}}]}
            with self.assertRaisesRegex(RuntimeError, "not private"):
                uploader.add_to_playlist("private-video", "Science")
            yt.playlistItems.return_value.insert.assert_not_called()

    @patch("core.uploader._creds")
    @patch("core.uploader.build")
    def test_existing_private_upload_is_found_by_source_marker(self, build, creds):
        marker = "AI_STUDIO_SOURCE_RUN_ID:12345"
        youtube = MagicMock()
        youtube.search.return_value.list.return_value.execute.return_value = {"items": [{"id": {"videoId": "existing123"}}]}
        youtube.videos.return_value.list.return_value.execute.return_value = {"items": [{"snippet": {"description": marker}, "status": {"privacyStatus": "private"}}]}
        build.return_value = youtube
        self.assertEqual(uploader.find_private_video_by_marker(marker), "existing123")

    @patch("core.uploader._creds")
    @patch("core.uploader.build")
    def test_existing_non_private_marker_blocks_duplicate_upload(self, build, creds):
        marker = "AI_STUDIO_SOURCE_RUN_ID:12345"
        youtube = MagicMock()
        youtube.search.return_value.list.return_value.execute.return_value = {"items": [{"id": {"videoId": "existing123"}}]}
        youtube.videos.return_value.list.return_value.execute.return_value = {"items": [{"snippet": {"description": marker}, "status": {"privacyStatus": "public"}}]}
        build.return_value = youtube
        with self.assertRaisesRegex(RuntimeError, "not private"):
            uploader.find_private_video_by_marker(marker)

    @patch("core.uploader._creds")
    @patch("core.uploader.build")
    def test_upload_marker_search_error_fails_closed(self, build, creds):
        youtube = MagicMock()
        youtube.search.return_value.list.return_value.execute.side_effect = RuntimeError("API unavailable")
        build.return_value = youtube
        with self.assertRaisesRegex(RuntimeError, "API unavailable"):
            uploader.find_private_video_by_marker("AI_STUDIO_SOURCE_RUN_ID:12345")


if __name__ == "__main__":
    unittest.main()
