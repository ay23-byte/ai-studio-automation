import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from PIL import Image

import run
from core import daily_news_pipeline as feeds, graphic_scenes, llm, news_auto, script_engine


class ProductionRecovery(unittest.TestCase):
    def test_content_retry_rotates_without_gemini_and_keeps_first_as_backup(self):
        configs = [{"name": "a"}, {"name": "b"}]
        with (patch.object(script_engine, "GEMINI_API_KEY", ""),
              patch.object(llm, "configured_providers", return_value=configs),
              patch.object(llm, "complete", side_effect=["invalid", '{"title":"ok"}']) as complete,
              patch.dict(llm.LAST_FALLBACK, {}),
              patch.object(script_engine.gemini_policy, "record_usage")):
            script_engine._ask_gemini("rewrite", model_offset=1)
        self.assertEqual([c.args[0]["name"] for c in complete.call_args_list], ["b", "a"])

    def test_missing_provider_stops_before_research(self):
        for mode in ("long", "shorts", "both"):
            with (self.subTest(mode=mode), patch.object(sys, "argv", ["run.py", mode, "waves"]),
                  patch.object(script_engine, "GEMINI_API_KEY", ""),
                  patch.object(llm, "configured_providers", return_value=[]),
                  patch.object(script_engine, "research_topic") as research,
                  patch.object(run, "send") as send, patch("sys.stderr"),
                  self.assertRaises(SystemExit) as error):
                run.main()
            self.assertEqual(error.exception.code, 2)
            research.assert_not_called()
            self.assertIn("OLLAMA_BASE_URL", send.call_args.args[0])

    def test_feed_overlap_keeps_first_publisher_priority(self):
        second = threading.Event()

        def read(url):
            if url == "first":
                if not second.wait(3):
                    raise TimeoutError("feeds executed serially")
            else:
                second.set()
            return [{"id": "duplicate", "publisher": url}]

        with patch.object(feeds, "collect_feed", side_effect=read), patch.dict(os.environ, {}, clear=True):
            report = feeds.collect_candidates(["first", "second"])
        self.assertFalse(report["feed_errors"])
        self.assertEqual(report["candidates"][0]["publisher"], "first")

    def test_news_never_cuts_the_only_complete_sentence(self):
        headline = "Industrial growth slowed in November as output increased at a lower rate than in the previous month"
        story = {"headline": headline, "sources": [
            {"title": headline, "text_snippet": "Too long " * 20 + "to read.   Factories   reported slower growth."},
            {"title": headline}]}
        script = news_auto.template_script(story)
        self.assertIn(headline, script["scenes"][0]["say"])
        self.assertIn("Factories reported slower growth.", script["scenes"][1]["say"])
        self.assertNotIn("…", str(script))
        self.assertEqual(news_auto.validate_news_script(script, story), [])
        with self.assertRaises(news_auto.NoPublishableStory):
            news_auto.template_script(dict(story, headline="unfinished " * 25))

    @unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "requires FFmpeg")
    def test_long_graphic_uses_full_slot_and_cleans_frames(self):
        with tempfile.TemporaryDirectory() as temp, patch.object(
                graphic_scenes, "_evidence", return_value=Image.new("RGB", (64, 64))):
            out = graphic_scenes.render_graphic_scene(
                {"visual_type": "evidence", "on_screen_text": "A", "title": "Pressure", "visual_prompt": "Moon"}, 12.5, temp, "slot")
            frames = subprocess.check_output(["ffprobe", "-v", "error", "-select_streams", "v:0",
                "-show_entries", "stream=nb_frames", "-of", "csv=p=0", str(out)])
            self.assertEqual(int(frames), 375)
            meta = json.loads(out.with_suffix(".mp4.source.json").read_text())
            self.assertEqual(meta["title"], "Pressure")
            self.assertFalse(list(Path(temp).rglob("frame_*.png")))

    def test_empty_live_discovery_uses_cached_passages_before_drafting(self):
        from core import documentary_research_engine as engine, documentary_claim_ledger as ledger
        rows = [{"url": f"https://source{i}.example/page", "passages": ["A telescope in orbit."]}
                for i in range(script_engine.DOCUMENTARY_MIN_SOURCES)]
        with (patch.object(script_engine, "research_topic", return_value=[]),
              patch.object(engine, "documentary_reference_leads", return_value=[]),
              patch.object(ledger, "collect_documentary_leads", return_value=[]),
              patch.object(engine, "load_cached_source_rows", return_value=rows),
              patch.object(ledger, "propose_claim_ledger", return_value=None) as propose,
              patch.object(script_engine, "_ask_gemini", side_effect=RuntimeError("no model")) as ask,
              self.assertRaisesRegex(RuntimeError, "no model")):
            script_engine.generate_longform_script("Telescope in orbit", language="english")
        self.assertEqual(propose.call_args.args[0], rows)
        self.assertIn("source0.example", ask.call_args.args[0])

    def test_empty_discovery_rotates_through_empty_round(self):
        from core import documentary_research_engine as engine, documentary_claim_ledger as ledger
        rows = [{"url": f"https://source{i}.example/page", "passages": ["A telescope in orbit."]}
                for i in range(script_engine.DOCUMENTARY_MIN_SOURCES)]
        with (patch.object(script_engine, "research_topic", return_value=[]),
              patch.object(engine, "documentary_reference_leads", return_value=[]),
              patch.object(ledger, "collect_documentary_leads", side_effect=[[], [], rows]) as collect,
              patch.object(engine, "load_cached_source_rows", return_value=[]),
              patch.object(engine, "documentary_source_packet", return_value=rows),
              patch.object(ledger, "propose_claim_ledger", return_value=None) as propose,
              patch.object(script_engine, "_ask_gemini", side_effect=RuntimeError("no model")),
              self.assertRaisesRegex(RuntimeError, "no model")):
            script_engine.generate_longform_script("Telescope in orbit", language="english")
        self.assertEqual(collect.call_count, 3)
        self.assertEqual(propose.call_args.args[0], rows)

    def test_redirected_cache_replay_requires_exact_bytes_and_no_dns(self):
        import hashlib
        from core import documentary_research_engine as engine
        url = "https://example.org/original"
        text = "A telescope in orbit captures light from distant galaxies above the atmosphere. " * 5
        row = dict(status="retrieved", requested_url=url, http_status=200,
                   final_url="https://example.org/destination", title_from_page="Telescope in orbit",
                   text=text, content_sha256=hashlib.sha256(text.encode()).hexdigest())
        with tempfile.TemporaryDirectory() as root, patch.dict(os.environ, {"AI_STUDIO_SOURCE_CACHE_DIR": root}), \
                patch.object(engine.socket, "getaddrinfo", side_effect=OSError("offline")) as dns:
            engine._store_source_page(url, row)
            lead, = engine.load_cached_source_rows("Telescope in orbit")
            self.assertEqual(lead["url"], url)
            self.assertEqual(engine.fetch_source_page(lead["url"])["text"], text)
            dns.assert_not_called()
            engine._store_source_page(url, dict(row, text=text + "edited"))
            with self.assertRaisesRegex(ValueError, "DNS"):
                engine.fetch_source_page(url)
            dns.assert_called_once()

    def test_cache_rejects_unrelated_titles_and_invalid_dates(self):
        from datetime import datetime, timezone
        from core.documentary_research_engine import load_cached_source_rows
        row = dict(status="retrieved", fetched_at=datetime.now(timezone.utc).isoformat(),
                   url="https://example.org/article", title="Sourdough starter",
                   text="Sourdough starter needs flour and water to develop its distinctive flavour over several days. " * 4)
        with tempfile.TemporaryDirectory() as root, patch.dict(os.environ, {"AI_STUDIO_SOURCE_CACHE_DIR": root}):
            for idx, data in enumerate([row, [], dict(row, fetched_at="2026-01-01")]):
                (Path(root) / f"{idx}.json").write_text(json.dumps(data))
            self.assertEqual(load_cached_source_rows("Hubble telescope"), [])

    @unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "requires FFmpeg")
    def test_pregraded_graphics_preserve_content_and_still_reject_black(self):
        from core.editor_shorts import _clip_seg
        from core.source_sanitizer import content_segments
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for idx, color in enumerate(["0x182034", "black"]):
                src = root / f"test{idx}.mp4"
                subprocess.run(["ffmpeg", "-loglevel", "error", "-f", "lavfi", "-i",
                                f"color=c={color}:s=96x160:r=30:d=1", str(src)], check=True)
                if idx:
                    with self.assertRaisesRegex(RuntimeError, "non-black"):
                        _clip_seg(src, idx, 1, root, graphic=True)
                else:
                    result = _clip_seg(src, idx, 1, root, graphic=True)
                    self.assertTrue(content_segments(result)[1])

    @unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "requires FFmpeg")
    def test_editor_tracks_held_graphic_after_reveal(self):
        from core.editor_shorts import _clip_seg
        from core.editing_defect_qa import freeze_intervals
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            frame = graphic_scenes._evidence("A clap travels outward and back", 1, "The echo",
                                             size=(1080, 1920))
            frame.save(root / "hold.png")
            subprocess.run(["ffmpeg", "-loglevel", "error", "-loop", "1", "-i", str(root / "hold.png"),
                            "-t", "2", "-pix_fmt", "yuv420p", str(root / "hold.mp4")], check=True)
            segment = _clip_seg(root / "hold.mp4", 1, 2, root, graphic=True)
            self.assertEqual(freeze_intervals(segment), [])

    def test_throttled_image_host_does_not_block_alternative(self):
        import requests
        from core import downloads, openverse_images
        records = [dict(id=str(i), url=f"https://{host}/{i}", title="Hubble telescope",
                        foreign_landing_url="https://example.org/source", license="cc0")
                   for i, host in enumerate(["first.org", "first.org", "second.org"])]

        def download(url, dest, **kwargs):
            if "first.org" in url:
                response = requests.Response()
                response.status_code = 429
                raise downloads.DownloadError("throttled") from requests.HTTPError(response=response)
            Image.new("RGB", (1280, 720)).save(dest, format="JPEG")

        with tempfile.TemporaryDirectory() as root, patch.object(
                openverse_images, "_search", return_value=records), patch.object(
                downloads, "fetch", side_effect=download) as fetch:
            self.assertTrue(openverse_images.fetch_openverse_image("Hubble telescope", Path(root)/"cover.jpg"))
            self.assertEqual(fetch.call_count, 2)

    def test_local_thumbnails_make_no_remote_image_request(self):
        from core import thumbnail
        with tempfile.TemporaryDirectory() as root, patch.dict(
                os.environ, {"STUDIO_LOCAL_THUMBNAILS": "1"}), patch("core.images.generate_image") as remote:
            paths = thumbnail.generate_topic_variants("A mountain echo", {}, root)
            remote.assert_not_called()
            self.assertEqual(len(paths), 3)
            self.assertTrue(all(Path(path).is_file() for path in paths))
