"""Topic queue, scheduler, notifications, autonomous news, state persistence and workflow hygiene."""
import json
import os
import re
import shutil
import subprocess
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from email.utils import format_datetime
from pathlib import Path
from unittest.mock import MagicMock, patch

from core import config, dedupe, news_auto, notify, topics

ROOT = Path(__file__).resolve().parents[1]
QUIET_ENV = {"TELEGRAM_BOT_TOKEN": "", "TELEGRAM_CHAT_ID": "", "DISCORD_WEBHOOK_URL": "",
             "SLACK_WEBHOOK_URL": "", "NOTIFY_WEBHOOK_URL": "", "GITHUB_STEP_SUMMARY": "", "YOUTUBE_DATA_API_KEY": ""}


class _StateSandbox(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        for item in (patch.object(config, "STATE_DIR", self.root / "state"),
                     patch.object(config, "LOG_DIR", self.root / "logs"),
                     patch.object(config, "BUILD_DIR", self.root / "build"),
                     patch.object(config, "OUTPUT_DIR", self.root / "output"),
                     patch("core.dedupe.known_titles_from_db", return_value=[]),
                     patch.dict(os.environ, QUIET_ENV)):
            item.start()
            self.addCleanup(item.stop)
        self.addCleanup(self.tmp.cleanup)
        self.queue = self.root / "topics.json"

    def write_queue(self, items):
        self.queue.write_text(json.dumps(items), encoding="utf-8")


class TopicQueueTests(_StateSandbox):
    def test_done_unapproved_and_wrong_format_entries_are_skipped(self):
        self.write_queue([{"title": "A done", "done": True},
                          {"title": "B not approved", "approved": False},
                          {"title": "C documentary", "format": "long"},
                          {"title": "How radar measures distance", "format": "shorts"}])
        _, topic = topics.next_topic("shorts", self.queue)
        self.assertEqual(topic["title"], "How radar measures distance")
        _, long_topic = topics.next_topic("long", self.queue)
        self.assertEqual(long_topic["title"], "C documentary")

    def test_already_produced_subject_is_skipped_and_marked(self):
        dedupe.Ledger().record("shorts", "Compound Interest Kya Hai Aur Yeh Kaise Kaam Karta Hai", status="built")
        self.write_queue([{"title": "Compound Interest Kya Hai? Samjho Asan Bhasha Mein"},
                          {"title": "Why ice floats on water"}])
        _, topic = topics.next_topic("shorts", self.queue)
        self.assertEqual(topic["title"], "Why ice floats on water")
        stored = json.loads(self.queue.read_text(encoding="utf-8"))
        self.assertTrue(stored[0]["skipped"])
        self.assertIn("duplicate", stored[0]["skip_reason"])

    def test_update_is_atomic_and_leaves_no_lock(self):
        self.write_queue([{"title": "One"}, {"title": "Two"}])
        self.assertTrue(topics.update_topic("Two", self.queue, done=True, youtube_id="x"))
        self.assertFalse(topics.update_topic("Missing", self.queue, done=True))
        stored = json.loads(self.queue.read_text(encoding="utf-8"))
        self.assertEqual(stored[1]["youtube_id"], "x")
        self.assertEqual(sorted(p.name for p in self.root.glob("topics.json*")), ["topics.json"])

    def test_stale_lock_is_recovered_and_live_lock_times_out(self):
        self.write_queue([])
        lock = Path(str(self.queue) + ".lock")
        lock.write_text("1")
        with self.assertRaises(TimeoutError):
            with topics.locked(self.queue, timeout=0.3):
                pass
        os.utime(lock, (1, 1))
        with topics.locked(self.queue, timeout=0.3):
            pass
        self.assertFalse(lock.exists())

    def test_invalid_queue_is_reported_not_overwritten(self):
        self.queue.write_text("[{broken", encoding="utf-8")
        with self.assertRaises(RuntimeError):
            topics.load_topics(self.queue)
        self.assertEqual(self.queue.read_text(encoding="utf-8"), "[{broken")

    def test_fresh_topic_comes_from_the_bank_and_never_repeats(self):
        bank = topics.bank_topics()
        self.assertGreaterEqual(len(bank), 30)
        with patch.object(topics, "TOPICS_PATH", self.queue):
            self.write_queue([])
            first = topics.pick_fresh_topic("shorts", use_model=False)
            dedupe.Ledger().record("shorts", first["topic"], status="built")
            second = topics.pick_fresh_topic("shorts", use_model=False)
        self.assertNotEqual(first["topic"], second["topic"])
        self.assertFalse(dedupe.is_same_subject(first["topic"], second["topic"]))

    def test_model_proposals_that_repeat_history_are_rejected(self):
        dedupe.Ledger().record("shorts", "How a transformer changes voltage", status="uploaded")
        answer = json.dumps({"topics": [{"topic": "How does a transformer change voltage", "category": "physics"},
                                        {"topic": "Why hot air balloons rise", "category": "physics"}]})
        with patch.object(topics, "TOPICS_PATH", self.queue), \
                patch("core.script_engine._ask_gemini", return_value=answer):
            self.write_queue([])
            choice = topics.pick_fresh_topic("shorts")
        self.assertEqual(choice["topic"], "Why hot air balloons rise")
        self.assertEqual(choice["source"], "model")


class RunDailyTests(_StateSandbox):
    def _run(self, argv, **mocks):
        import run_daily
        with patch.object(topics, "TOPICS_PATH", self.queue), patch("sys.argv", ["run_daily.py", *argv]):
            run_daily.main()

    def test_prewritten_topic_is_built_recorded_and_marked_done(self):
        import run_daily
        script = {"title": "Why magnets attract iron", "category": "physics",
                  "scenes": [{"say": "x", "caption": "x"}]}
        self.write_queue([script])
        with patch.object(run_daily, "save_video", return_value=41) as save, \
                patch.object(run_daily, "build_shorts", return_value="out.mp4") as build, \
                patch.object(run_daily, "send"):
            self._run(["--format", "shorts"])
        self.assertEqual(save.call_args.args[1], "shorts")
        build.assert_called_once()
        self.assertTrue(json.loads(self.queue.read_text(encoding="utf-8"))[0]["done"])
        self.assertIsNotNone(dedupe.Ledger().find("shorts", "Why magnets attract iron"))

    def test_long_format_is_stored_as_longform(self):
        import run_daily
        self.write_queue([{"title": "The story of the transistor", "format": "long",
                           "sections": [{"title": "a", "narration": "b"}]}])
        with patch.object(run_daily, "save_video", return_value=42) as save, \
                patch.object(run_daily, "build_longform", return_value="out.mp4"), \
                patch.object(run_daily, "send"):
            self._run(["--format", "long"])
        self.assertEqual(save.call_args.args[1], "longform")

    def test_empty_queue_without_a_model_notifies_and_builds_nothing(self):
        import run_daily
        self.write_queue([])
        with patch.object(run_daily, "_has_script_model", return_value=False), \
                patch.object(run_daily, "build_shorts") as build, patch.object(run_daily, "send") as send:
            with self.assertRaisesRegex(ValueError, "No unused topic and no configured script provider"):
                self._run(["--format", "shorts"])
        build.assert_not_called()
        self.assertIn("No unused topics", send.call_args.args[0])

    def test_empty_queue_generates_a_new_topic_instead_of_repeating(self):
        import run_daily
        self.write_queue([])
        def generated(topic, *args, **kwargs):
            return {"title": topic, "scenes": [{"say": "x"}]}
        with patch.object(run_daily, "_has_script_model", return_value=True), \
                patch.object(topics, "propose_topics", return_value=[]), \
                patch.object(run_daily, "generate_shorts_script", side_effect=generated) as write, \
                patch.object(run_daily, "save_video", return_value=43), \
                patch.object(run_daily, "build_shorts", return_value="o.mp4"), patch.object(run_daily, "send"):
            self._run(["--format", "shorts"])
            first_topic = write.call_args.args[0]
            self._run(["--format", "shorts"])
            second_topic = write.call_args.args[0]
        self.assertNotEqual(first_topic, second_topic)

    def test_build_failure_is_counted_and_reported(self):
        import run_daily
        self.write_queue([{"title": "Why rockets need stages", "scenes": [{"say": "x"}]}])
        with patch.object(run_daily, "save_video", return_value=44), \
                patch.object(run_daily, "build_shorts", side_effect=RuntimeError("render failed")), \
                patch.object(run_daily, "send") as send:
            with self.assertRaises(RuntimeError):
                self._run(["--format", "shorts"])
        stored = json.loads(self.queue.read_text(encoding="utf-8"))[0]
        self.assertEqual(stored["attempts"], 1)
        self.assertNotIn("done", stored)
        self.assertIn("Build failed", send.call_args.args[0])


class NotifyTests(_StateSandbox):
    def test_without_channels_the_message_is_still_logged(self):
        with patch("core.notify.requests.post") as post:
            self.assertEqual(notify.send("✅ hello"), {})
        post.assert_not_called()
        line = json.loads((self.root / "logs" / "notifications.jsonl").read_text(encoding="utf-8").splitlines()[-1])
        self.assertEqual((line["message"], line["level"]), ("✅ hello", "info"))

    def test_every_configured_channel_receives_the_message(self):
        ok = MagicMock(status_code=200, headers={})
        env = {"TELEGRAM_BOT_TOKEN": "123:abc", "TELEGRAM_CHAT_ID": "9",
               "DISCORD_WEBHOOK_URL": "https://discord.com/api/webhooks/1/x",
               "SLACK_WEBHOOK_URL": "https://hooks.slack.com/services/a/b/c",
               "NOTIFY_WEBHOOK_URL": "https://example.org/hook"}
        with patch.dict(os.environ, env), patch("core.notify.requests.post", return_value=ok) as post:
            delivered = notify.send("❌ render failed")
        self.assertEqual(delivered, {"telegram": True, "discord": True, "slack": True, "webhook": True})
        self.assertEqual(post.call_count, 4)

    def test_transient_errors_are_retried_and_never_raise(self):
        responses = [MagicMock(status_code=500, headers={}), MagicMock(status_code=200, headers={})]
        env = {"DISCORD_WEBHOOK_URL": "https://discord.com/api/webhooks/1/secret"}
        with patch.dict(os.environ, env), patch("core.notify.time.sleep"), \
                patch("core.notify.requests.post", side_effect=responses) as post:
            self.assertTrue(notify.send("x")["discord"])
        self.assertEqual(post.call_count, 2)
        import requests
        with patch.dict(os.environ, env), patch("core.notify.time.sleep"), \
                patch("core.notify.requests.post", side_effect=requests.ConnectionError("down")):
            self.assertFalse(notify.send("x")["discord"])

    def test_secrets_are_redacted(self):
        self.assertNotIn("123:abcDEF", notify._safe("https://api.telegram.org/bot123:abcDEF/sendMessage"))
        self.assertNotIn("T0/B0/xyz", notify._safe("post to hooks.slack.com/services/T0/B0/xyz failed"))


def _candidate(title, publisher, publisher_url, hours=2, summary=""):
    stamp = format_datetime(datetime.now(timezone.utc) - timedelta(hours=hours))
    link = f"https://news.google.com/rss/articles/{abs(hash((title, publisher)))}"
    return {"id": f"id{abs(hash((title, publisher))) % 10**12}", "title": f"{title} - {publisher}", "url": link,
            "publisher": publisher, "publisher_url": publisher_url, "summary": summary, "published": stamp}


CORROBORATED = [
    _candidate("ISRO successfully tests reusable launch vehicle landing in Karnataka", "Reuters",
               "https://www.reuters.com", 3, "The space agency said the experiment met all 3 objectives."),
    _candidate("ISRO reusable launch vehicle completes autonomous landing test", "The Hindu",
               "https://www.thehindu.com", 4),
]


class NewsAutoTests(_StateSandbox):
    def test_corroborated_story_is_selected(self):
        story, audit = news_auto.select_story(CORROBORATED)
        self.assertIsNotNone(story)
        self.assertEqual({s["publisher"] for s in story["sources"]}, {"Reuters", "The Hindu"})
        self.assertTrue(audit[0]["eligible"])

    def test_single_or_untrusted_sources_are_rejected(self):
        single = [CORROBORATED[0]]
        self.assertIsNone(news_auto.select_story(single)[0])
        untrusted = [_candidate("Miracle battery lasts forever says startup", "Viral Daily", "https://viral.example"),
                     _candidate("Miracle battery lasts forever startup says", "Gossip Hub", "https://gossip.example")]
        self.assertIsNone(news_auto.select_story(untrusted)[0])

    def test_stale_reports_are_rejected(self):
        old = [dict(item, published=format_datetime(datetime.now(timezone.utc) - timedelta(days=5)))
               for item in CORROBORATED]
        self.assertIsNone(news_auto.select_story(old)[0])

    def test_sensitive_stories_are_left_for_humans(self):
        sensitive = [_candidate("Court grants bail to minister accused in land scam", "Reuters", "https://www.reuters.com"),
                     _candidate("Minister accused in land scam gets bail from court", "The Hindu", "https://www.thehindu.com")]
        story, audit = news_auto.select_story(sensitive)
        self.assertIsNone(story)
        self.assertIn("sensitive", audit[0]["reason"])
        # A publisher's own name must not trip the filter.
        self.assertIsNone(news_auto.is_sensitive("Report by The Hindu on rockets", ignore=["The Hindu"]))

    def test_story_already_covered_is_not_selected_again(self):
        story, _ = news_auto.select_story(CORROBORATED)
        dedupe.Ledger().record("news_short", story["headline"], source_refs=story["source_refs"])
        self.assertIsNone(news_auto.select_story(CORROBORATED)[0])

    def test_template_script_is_grounded_and_invented_numbers_are_rejected(self):
        story, _ = news_auto.select_story(CORROBORATED)
        script = news_auto.template_script(story)
        self.assertEqual(news_auto.validate_news_script(script, story), [])
        script["scenes"][2]["say"] = "The mission cost 500 crore rupees according to officials familiar with it."
        problems = " ".join(news_auto.validate_news_script(script, story))
        self.assertIn("500", problems)
        unattributed = news_auto.template_script(story)
        for scene in unattributed["scenes"]:
            scene["say"] = "A rocket landed on a runway today and everyone was very happy about it."
        self.assertTrue(any("attribut" in p or "publisher" in p
                            for p in news_auto.validate_news_script(unattributed, story)))

    def test_grounded_template_is_used_when_all_script_models_fail(self):
        story, _ = news_auto.select_story(CORROBORATED)
        with patch.dict(os.environ, {"NEWS_TEMPLATE_FALLBACK": ""}, clear=False):
            with patch("core.script_engine._ask_gemini", side_effect=RuntimeError("Gemini unavailable")):
                script = news_auto.build_script(story, language="english")
        self.assertEqual(script["language"], "english")
        self.assertEqual(news_auto.validate_news_script(script, story, "english"), [])
        self.assertEqual(len(script["scenes"]), 5)

    def test_news_never_downgrades_the_requested_language(self):
        story, _ = news_auto.select_story(CORROBORATED)
        for language in ("hinglish", "hindi"):
            for setting in ("", "1"):
                with self.subTest(language=language, setting=setting), \
                        patch.dict(os.environ, {"NEWS_TEMPLATE_FALLBACK": setting}), \
                        patch("core.script_engine._ask_gemini", side_effect=RuntimeError("offline")), \
                        patch.object(news_auto, "template_script", wraps=news_auto.template_script) as fallback:
                    with self.assertRaisesRegex(news_auto.NoPublishableStory, language):
                        news_auto.build_script(story, language)
                    fallback.assert_not_called()

    def test_unsupported_news_language_fails_before_generation(self):
        story, _ = news_auto.select_story(CORROBORATED)
        with patch("core.script_engine._ask_gemini", side_effect=RuntimeError("offline")) as model:
            with self.assertRaisesRegex(ValueError, "language"):
                news_auto.build_script(story, "unknown")
            model.assert_not_called()

    def test_long_rss_summary_cannot_overflow_a_fallback_scene(self):
        story, _ = news_auto.select_story(CORROBORATED)
        story["sources"][0]["text_snippet"] = " ".join(
            ["The agency confirmed the test and said the vehicle completed its planned landing sequence."] * 10
        )
        script = news_auto.template_script(story)
        scene_counts = [len(scene["say"].split()) for scene in script["scenes"]]
        self.assertTrue(all(count <= 40 for count in scene_counts), scene_counts)
        self.assertTrue(all(count <= 24 for count in scene_counts), scene_counts)
        self.assertEqual(news_auto.validate_news_script(script, story, "english"), [])

    def test_explicitly_disabled_template_fallback_still_fails_closed(self):
        story, _ = news_auto.select_story(CORROBORATED)
        with patch.dict(os.environ, {"NEWS_TEMPLATE_FALLBACK": "0"}, clear=False):
            with patch("core.script_engine._ask_gemini", side_effect=RuntimeError("Gemini unavailable")):
                with self.assertRaises(news_auto.NoPublishableStory):
                    news_auto.build_script(story, language="english")

    def test_generic_newsroom_filler_is_rejected(self):
        story, _ = news_auto.select_story(CORROBORATED)
        script = news_auto.template_script(story)
        script["scenes"][-1]["say"] = (
            f"This is a developing report based on Reuters and The Hindu. "
            "Follow Engineering Physics for clear, sourced updates."
        )
        problems = " ".join(news_auto.validate_news_script(script, story))
        self.assertIn("generic template filler", problems)

    def test_india_world_mix_targets_underrepresented_region(self):
        self.assertEqual(news_auto._target_region([]), "india")
        history = [{"region": "india"} for _ in range(4)] + [{"region": "world"} for _ in range(2)]
        self.assertEqual(news_auto._target_region(history), "world")
        self.assertEqual(news_auto.classify_story_region("ISRO announces a new mission from Bengaluru"), "india")
        self.assertEqual(news_auto.classify_story_region("European Central Bank announces rate decision"), "world")

    def test_youtube_trend_matches_are_discovery_signals_only(self):
        from core.daily_news_pipeline import apply_youtube_trend_signals
        candidates = [{"title": "India launches new space mission", "id": "candidate-1"}]
        trends = [{"title": "India space mission launch explained", "channel": "News Channel",
                   "url": "https://www.youtube.com/watch?v=abc", "view_count": 120000}]
        enriched = apply_youtube_trend_signals(candidates, trends)
        self.assertGreater(enriched[0]["youtube_trend_score"], 0)
        self.assertEqual(enriched[0]["youtube_trend_matches"][0]["channel"], "News Channel")
        self.assertNotIn("verified", enriched[0])

    def test_youtube_trending_fetch_requires_key_and_uses_news_category(self):
        from core.daily_news_pipeline import fetch_youtube_news_trending
        self.assertFalse(fetch_youtube_news_trending(api_key="")["available"])
        search_response = MagicMock()
        search_response.json.return_value = {"items": [{"id": {"videoId": "abc"}, "snippet": {
            "title": "India news update", "channelTitle": "News", "publishedAt": "2026-11-19T10:00:00Z"}}]}
        stats_response = MagicMock()
        stats_response.json.return_value = {"items": [{"id": "abc", "snippet": {
            "title": "India news update", "channelTitle": "News", "publishedAt": "2026-11-19T10:00:00Z"},
            "statistics": {"viewCount": "12345"}}]}
        with patch("core.daily_news_pipeline.requests.get", side_effect=[search_response, stats_response]) as get:
            result = fetch_youtube_news_trending(api_key="test-key")
        self.assertTrue(result["available"])
        self.assertEqual(result["videos"][0]["view_count"], 12345)
        self.assertEqual(get.call_args_list[0].kwargs["params"]["videoCategoryId"], "25")
        self.assertEqual(get.call_args_list[0].kwargs["params"]["regionCode"], "IN")
        self.assertEqual(get.call_args_list[0].kwargs["params"]["order"], "viewCount")
        self.assertEqual(get.call_args_list[0].kwargs["params"]["publishedAfter"][-1], "Z")

    def test_news_prompt_requires_a_broadcast_story_arc(self):
        self.assertIn("senior output editor", news_auto.NEWS_PROMPT)
        self.assertIn("THE LEAD", news_auto.NEWS_PROMPT)
        self.assertIn("THE CONFIRMATION", news_auto.NEWS_PROMPT)
        self.assertIn("Never manufacture context", news_auto.NEWS_PROMPT)
        self.assertIn("Devanagari", news_auto._LANGUAGE_RULES["hinglish"])
        self.assertIn("Latin script", news_auto._LANGUAGE_RULES["hinglish"])

    def test_ungrounded_model_output_fails_closed(self):
        story, _ = news_auto.select_story(CORROBORATED)
        bad = json.dumps({"title": "Rocket", "scenes": [
            {"say": f"Shocking news number {i}, the rocket cost 900 crore and exploded twice",
             "caption": "c", "label": "l", "image": "i", "keywords": ["k"]} for i in range(4)]})
        with patch("core.script_engine._ask_gemini", return_value=bad), \
                patch.dict(os.environ, {"NEWS_TEMPLATE_FALLBACK": "0"}):
            with self.assertRaises(news_auto.NoPublishableStory):
                news_auto.build_script(story, "english")

    def test_run_without_an_eligible_story_builds_nothing(self):
        with patch("core.pipeline.build_shorts") as build:
            result = news_auto.run(candidates=[CORROBORATED[0]])
        self.assertEqual(result["status"], "no_story")
        build.assert_not_called()
        self.assertTrue((self.root / "output" / "daily_news" / "auto_selection.json").is_file())

    def test_run_builds_records_and_marks_story_seen(self):
        with patch("core.db.save_video", return_value=77), \
                patch("core.pipeline.build_shorts", return_value="news.mp4") as build, \
                patch.dict(os.environ, {"NEWS_TEMPLATE_FALLBACK": "1", "NEWS_LANGUAGE": "english"}), \
                patch("core.script_engine._ask_gemini", side_effect=RuntimeError("no key")):
            result = news_auto.run(candidates=list(CORROBORATED))
            self.assertEqual(result["status"], "built")
            script = build.call_args.args[0]
            self.assertEqual(script["format"], "news_short")
            self.assertEqual(len(script["sources"]), 2)
            verification = json.loads((self.root / "build" / "job_77" / "verification.json").read_text())
            self.assertEqual(verification["status"], "PASS")
            # Second run: same feed items are now seen/covered.
            self.assertEqual(news_auto.run(candidates=list(CORROBORATED))["status"], "no_story")
        self.assertEqual(build.call_count, 1)

    def test_rss_parser_keeps_real_publisher_address(self):
        from core import daily_news_pipeline
        feed = (b'<rss><channel><item><title>Rocket lands - Reuters</title>'
                b'<link>https://news.google.com/rss/articles/abc</link>'
                b'<description>&lt;a href="x"&gt;Rocket lands&lt;/a&gt;&amp;nbsp;Reuters</description>'
                b'<pubDate>Thu, 12 Nov 2026 08:00:00 GMT</pubDate>'
                b'<source url="https://www.reuters.com">Reuters</source></item></channel></rss>')
        response = MagicMock(content=feed)
        with patch("core.daily_news_pipeline.requests.get", return_value=response):
            rows = daily_news_pipeline.collect_feed("https://news.google.com/rss")
        self.assertEqual(rows[0]["publisher_url"], "https://www.reuters.com")
        self.assertNotIn("<", rows[0]["summary"])


@unittest.skipUnless(shutil.which("git"), "git is required")
class PersistStateTests(unittest.TestCase):
    def test_ledgers_merge_without_losing_uploads(self):
        from scripts import persist_state
        ours = {"version": 1, "entries": [{"kind": "shorts", "key": "a", "title": "A", "status": "built",
                                           "updated_at": "2026-01-02"}]}
        theirs = {"version": 1, "entries": [
            {"kind": "shorts", "key": "a", "title": "A", "status": "uploaded", "youtube_id": "yt1",
             "updated_at": "2026-01-01"},
            {"kind": "shorts", "key": "b", "title": "B", "updated_at": "2026-01-01"}]}
        merged = {e["key"]: e for e in persist_state.merge_ledgers(ours, theirs)["entries"]}
        self.assertEqual(set(merged), {"a", "b"})
        self.assertEqual(merged["a"]["youtube_id"], "yt1")  # proof of upload survives

    def test_a_stale_runner_cannot_downgrade_a_recorded_upload(self):
        from scripts import persist_state
        uploaded = {"kind": "shorts", "key": "a", "title": "A", "status": "uploaded",
                    "youtube_id": "yt1", "privacy_status": "private", "updated_at": "2026-01-01"}
        stale = {"kind": "shorts", "key": "a", "title": "A", "status": "built", "updated_at": "2026-01-05"}
        for ours, theirs in ((stale, uploaded), (uploaded, stale)):
            with self.subTest(ours=ours["status"], theirs=theirs["status"]):
                entry = persist_state.merge_ledgers(
                    {"version": 1, "entries": [ours]}, {"version": 1, "entries": [theirs]})["entries"][0]
                self.assertEqual(entry["status"], "uploaded")
                self.assertEqual(entry["youtube_id"], "yt1")
                self.assertEqual(entry["privacy_status"], "private")
        # Merging the same state twice must stay deterministic, or every save would commit.
        once = persist_state.merge_ledgers({"version": 1, "entries": [stale]},
                                           {"version": 1, "entries": [uploaded]})
        twice = persist_state.merge_ledgers({"version": 1, "entries": [uploaded]}, once)
        self.assertEqual(json.dumps(once, sort_keys=True), json.dumps(twice, sort_keys=True))

    def test_seen_caches_are_unioned(self):
        from scripts import persist_state
        merged = persist_state._merge_seen({"ids": ["b", "c"], "updated_at": "2"}, {"ids": ["a", "b"], "updated_at": "1"})
        self.assertEqual(merged["ids"], ["a", "b", "c"])

    def test_state_round_trips_through_a_dedicated_branch(self):
        from scripts import persist_state
        git = lambda *args, cwd: subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True)
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            git("init", "--bare", "-q", "remote.git", cwd=tmp)
            for name in ("a", "b"):
                git("clone", "-q", "remote.git", name, cwd=tmp)
            git("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "--allow-empty", "-m", "init", cwd=tmp / "a")
            git("push", "-q", "origin", "HEAD:refs/heads/main", cwd=tmp / "a")

            def act(repo, state, fn, *args):
                with patch.object(persist_state, "ROOT", tmp / repo), \
                        patch.dict(os.environ, {"AI_STUDIO_STATE_DIR": str(tmp / state)}):
                    return fn(*args)
            (tmp / "sa").mkdir(); (tmp / "sb").mkdir(); (tmp / "sc").mkdir()
            entry = lambda key: {"kind": "shorts", "key": key, "title": key, "updated_at": "2026-01-01"}
            (tmp / "sa" / "publish_ledger.json").write_text(json.dumps({"version": 1, "entries": [entry("k1")]}))
            (tmp / "sa" / "secret.txt").write_text("must never be pushed")
            self.assertTrue(act("a", "sa", persist_state.save))
            self.assertFalse(act("a", "sa", persist_state.save))            # nothing new
            self.assertEqual(act("b", "sb", persist_state.restore), 1)
            (tmp / "sb" / "publish_ledger.json").write_text(
                json.dumps({"version": 1, "entries": [entry("k1"), entry("k2")]}))
            (tmp / "sa" / "publish_ledger.json").write_text(
                json.dumps({"version": 1, "entries": [entry("k1"), entry("k3")]}))
            act("b", "sb", persist_state.save)
            act("a", "sa", persist_state.save)                               # concurrent writers merge
            act("b", "sc", persist_state.restore)
            keys = {e["key"] for e in json.loads((tmp / "sc" / "publish_ledger.json").read_text())["entries"]}
            self.assertEqual(keys, {"k1", "k2", "k3"})
            self.assertFalse((tmp / "sc" / "secret.txt").exists())
            branches = subprocess.run(["git", "branch", "--list"], cwd=tmp / "remote.git",
                                      capture_output=True, text=True).stdout
            self.assertIn("automation-state", branches)


class WorkflowHygieneTests(unittest.TestCase):
    WORKFLOWS = sorted((ROOT / ".github" / "workflows").glob("*.yml"))

    def _run_blocks(self, text):
        """Yield the text of every ``run:`` block scalar (indentation based, no YAML dependency)."""
        lines = text.splitlines()
        index = 0
        while index < len(lines):
            match = re.match(r"^(\s*)(?:- )?run:\s*[|>][+-]?\s*$", lines[index])
            if not match:
                single = re.match(r"^\s*(?:- )?run:\s*(\S.*)$", lines[index])
                if single:
                    yield single.group(1)
                index += 1
                continue
            indent = len(match.group(1))
            block = []
            index += 1
            while index < len(lines) and (not lines[index].strip()
                                          or len(lines[index]) - len(lines[index].lstrip()) > indent):
                block.append(lines[index])
                index += 1
            yield "\n".join(block)

    def test_user_inputs_are_never_interpolated_into_shell(self):
        offenders = []
        for path in self.WORKFLOWS:
            for block in self._run_blocks(path.read_text(encoding="utf-8")):
                if re.search(r"\$\{\{\s*(inputs|github\.event\.(inputs|issue|comment|pull_request|head_commit))\b", block):
                    offenders.append(path.name)
        self.assertEqual(sorted(set(offenders)), [], "Pass inputs through env: instead of ${{ }} in run:")

    def test_no_doubled_backslash_line_continuations(self):
        offenders = [path.name for path in self.WORKFLOWS
                     for block in self._run_blocks(path.read_text(encoding="utf-8"))
                     if re.search(r"\\\\\s*$", block, flags=re.M)]
        self.assertEqual(offenders, [])

    def test_workflows_parse_and_scheduled_ones_are_serialised(self):
        try:
            import yaml
        except ImportError:
            self.skipTest("PyYAML not installed")
        for path in self.WORKFLOWS:
            data = yaml.safe_load(path.read_text(encoding="utf-8"))
            self.assertIn("jobs", data, path.name)
            triggers = data.get(True) or data.get("on") or {}
            if isinstance(triggers, dict) and "schedule" in triggers:
                self.assertIn("concurrency", data, f"{path.name} is scheduled but not serialised")

    def test_automatic_workflows_keep_private_upload_and_build_only_news_boundary(self):
        shorts = (ROOT / ".github" / "workflows" / "make_shorts.yml").read_text(encoding="utf-8")
        self.assertNotIn("YT_REFRESH_TOKEN", shorts)
        self.assertIn("REVIEW_REQUIRED", shorts)
        self.assertNotIn("HEAD:main", shorts)
        self.assertIn("persist_state.py restore", shorts)
        self.assertIn("persist_state.py save", shorts)

        news = (ROOT / ".github" / "workflows" / "daily-news-auto-short.yml").read_text(encoding="utf-8")
        self.assertNotIn("python scripts/run_daily_news_short.py --upload", news)
        self.assertIn('WANT_UPLOAD: "false"', news)
        self.assertIn('UPLOAD_REQUESTED: "false"', news)
        build = news.split("\n  release:", 1)[0]
        release = news.split("\n  release:", 1)[1]
        self.assertNotIn("YT_REFRESH_TOKEN", build)
        self.assertNotIn("YT_CLIENT_SECRET", build)
        self.assertNotIn("YT_REFRESH_TOKEN", release)
        # The build hands the package to the automatic release; it no longer asks a person
        # to review first, and it no longer offers an "upload" input that means "remind me".
        self.assertIn("AUTOMATIC_PRIVATE_RELEASE", release)
        self.assertIn("No human review step is required", release)
        self.assertNotIn("REVIEW_REQUIRED", release)
        self.assertNotIn("inputs.upload", news)
        self.assertIn("persist_state.py restore", news)
        self.assertIn("persist_state.py save", news)


class HealthCheckTests(_StateSandbox):
    def test_report_is_structured_and_never_prints_secret_values(self):
        from core import health
        secret = "sk-test-SECRET-VALUE-123456"
        with patch.dict(os.environ, {"GROQ_API_KEY": secret, "DISCORD_WEBHOOK_URL": "https://discord.com/api/webhooks/1/" + secret}):
            report = health.run_health_check()
        self.assertIn(report["status"], {"PASS", "WARN", "FAIL"})
        names = {check["check"] for check in report["checks"]}
        self.assertTrue({"ffmpeg", "database", "upload privacy", "YouTube channel lock"} <= names)
        self.assertNotIn(secret, json.dumps(report))


class NewsVisualPriorityTests(unittest.TestCase):
    def test_relevant_stock_video_is_selected_before_still_image(self):
        from core import pipeline

        scene = {
            "say": "The space agency confirmed the launch schedule.",
            "caption": "Launch schedule confirmed",
            "label": "Launch update",
            "image": "A launch vehicle at the spaceport before liftoff",
            "keywords": ["space launch", "launch vehicle", "spaceport"],
        }
        state = {"ai_video_failed": False, "image_failures": 0, "image_failure_limit": 2}
        with tempfile.TemporaryDirectory() as tmp:
            with patch.dict(os.environ, {"OPENVINO_LTX_MODEL_DIR": ""}), \
                 patch("core.pipeline.fetch_clip", return_value=True) as footage, \
                 patch("core.pipeline.generate_image") as still, \
                 patch("core.pipeline.generate_ai_video") as ai_video:
                result = pipeline._short_scene_visual(
                    0, scene, [scene], {"category": "news"}, Path(tmp), set(), state
                )

        self.assertEqual(result["type"], "video")
        self.assertEqual(result["provider"], "stock")
        footage.assert_called_once()
        still.assert_not_called()
        ai_video.assert_not_called()


if __name__ == "__main__":
    unittest.main()
