"""Integration tests for the automation runner (main-agent owned)."""

import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import automation_runner as runner


class RunnerTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.topic_state = self.root / "topic_state.json"
        self.selection = {
            "status": "SELECTED",
            "topic": "Quantum hardware advances",
            "niche": "AI & Machine Learning",
            "search_query": '"quantum hardware" OR "AI" -filter:retweets',
            "provenance": {"source": "stored research"},
            "reasoning": ["relevant", "fresh"],
            "scores": {"total": 0.9},
        }

    def test_generated_queries_are_concise_keyword_phrases(self):
        cases = {
            "OpenAI announces a major new AI model":
                ("openai", "model"),
            "Google introduces new Gemini capabilities":
                ("google", "gemini"),
            "NVIDIA unveils its next-generation AI chips":
                ("nvidia", "chips"),
            "TSMC begins volume production of 2 nanometer chips":
                ("tsmc", "nanometer"),
        }
        for topic, expected_tokens in cases.items():
            selection = {
                "status": "SELECTED", "topic": topic,
                "niche": "Technology News",
                "search_query": f'"{topic}" -filter:retweets',
            }
            query = runner.build_topic_config(selection)["primary_query"]
            words = query.split()
            self.assertGreaterEqual(len(words), 2, query)
            self.assertLessEqual(len(words), 5, query)
            self.assertLessEqual(len(query), 45, query)
            self.assertNotIn('"', query)
            self.assertNotIn("-filter:retweets", query)
            for token in expected_tokens:
                self.assertIn(token, query.lower())

    def test_generated_query_respects_100_char_limit(self):
        long_selection = {
            "status": "SELECTED",
            "topic": "TracePurge v1.0 securely overwrites temporary files and clears shell history records",
            "niche": "Cybersecurity",
            "search_query": (
                '"The 10 most powerful AI tools in the world, all right here: '
                '- Claude (excels at analysis and coding)" OR "new AI model released" -filter:retweets'
            ),
        }
        config = runner.build_topic_config(long_selection)
        self.assertLessEqual(len(config["primary_query"]), 100)
        self.assertIn("tracepurge", config["primary_query"].lower())
        self.assertNotIn("-filter:retweets", config["primary_query"])

    def test_no_eligible_topic_skips_collection(self):
        with mock.patch.object(
            runner.topic_discovery, "select_topic",
            return_value={"status": "NO_ELIGIBLE_TOPIC"},
        ), mock.patch.object(runner, "run_collection") as collect:
            result = runner.run_automated_session(
                topic_state_path=self.topic_state
            )
        self.assertEqual(result["status"], "NO_ELIGIBLE_TOPIC")
        collect.assert_not_called()

    def test_selected_topic_generates_query_and_collection_config(self):
        collect = mock.Mock(return_value=([], {"screens_inspected": 1}))
        with mock.patch.object(
            runner.topic_discovery, "select_topic",
            return_value=self.selection,
        ), mock.patch.object(runner, "run_collection", collect):
            result = runner.run_automated_session(
                topic_state_path=self.topic_state
            )
        # Empty collection is not "COMPLETED" anymore: the session reports
        # NO_ELIGIBLE_TOPIC when no candidate is eligible (audit repair).
        self.assertEqual(result["status"], "NO_ELIGIBLE_TOPIC")
        topics = collect.call_args.kwargs["topics"]
        self.assertEqual(len(topics), 1)
        self.assertIn("quantum", topics[0]["primary_query"])
        self.assertIn("quantum", topics[0]["terms"])
        self.assertEqual(collect.call_args.kwargs["min_target_candidates"], 1)
        self.assertEqual(result["selection"]["topic"],
                         "Quantum hardware advances")

    def test_collection_target_can_be_explicitly_overridden(self):
        collect = mock.Mock(return_value=([], {"screens_inspected": 1}))
        with mock.patch.object(
            runner.topic_discovery, "select_topic", return_value=self.selection
        ), mock.patch.object(runner, "run_collection", collect):
            runner.run_automated_session(
                topic_state_path=self.topic_state,
                collection_kwargs={"min_target_candidates": 3},
            )
        self.assertEqual(collect.call_args.kwargs["min_target_candidates"], 3)

    def test_stitch_unverified_candidate_is_marked_ineligible(self):
        candidates = [{
            "candidate_id": "cand_1",
            "capture_status": "CAPTURE_COMPLETE_MULTISCREEN",
            "stitch_status": "STITCH_UNVERIFIED",
        }]
        with mock.patch.object(
            runner.topic_discovery, "select_topic",
            return_value=self.selection,
        ), mock.patch.object(
            runner, "run_collection",
            return_value=(candidates, {"screens_inspected": 1}),
        ):
            result = runner.run_automated_session(
                topic_state_path=self.topic_state
            )
        self.assertFalse(result["eligible_candidate_ids"])
        self.assertEqual(
            result["candidates"][0]["gate_reason"], "CAPTURE_INCOMPLETE"
        )

    def test_publishing_decision_respects_dry_run(self):
        self.assertFalse(runner.publishing_decision(
            {"eligible": True, "candidate_id": "cand_1"},
            env={
                "PUBLISHING_ENABLED": "1",
                "PUBLISHING_DRY_RUN": "1",
                "SOCIALAI_LIVE_PUBLISHING_AUTHORIZED": "1",
            },
        ))
        self.assertTrue(runner.publishing_decision(
            {"eligible": True, "candidate_id": "cand_1"},
            env={"PUBLISHING_ENABLED": "1", "PUBLISHING_DRY_RUN": "0", "SOCIALAI_LIVE_PUBLISHING_AUTHORIZED": "1"},
        ))
        self.assertFalse(runner.publishing_decision(
            {"eligible": False, "candidate_id": "cand_1"},
            env={"PUBLISHING_ENABLED": "1", "PUBLISHING_DRY_RUN": "0", "SOCIALAI_LIVE_PUBLISHING_AUTHORIZED": "1"},
        ))

    def test_two_scheduled_triggers_never_authorize_live_publish(self):
        import automation_scheduler as sched
        env = {
            "SOCIALAI_SCHEDULE_STATE_PATH": str(self.root / "sched.json"),
            "PUBLISHING_ENABLED": "1",
            "PUBLISHING_DRY_RUN": "1",
            "SOCIALAI_LIVE_PUBLISHING_AUTHORIZED": "1",
        }
        plan = sched.plan_day(day="2026-11-23", env=env)
        self.assertEqual(len(plan["windows"]), 2)
        self.assertNotEqual(
            plan["windows"][0]["scheduled_at"],
            plan["windows"][1]["scheduled_at"],
        )
        self.assertFalse(sched.should_publish(
            {"eligible": True, "candidate_id": "cand_1"}, env=env
        ))

    def test_scheduled_session_claims_and_records_one_run(self):
        import automation_scheduler as sched
        env = {
            "SOCIALAI_SCHEDULE_STATE_PATH": str(self.root / "sched.json"),
            "PUBLISHING_ENABLED": "1",
            "PUBLISHING_DRY_RUN": "1",
            "SOCIALAI_LIVE_PUBLISHING_AUTHORIZED": "1",
        }
        with mock.patch.object(
            runner.topic_discovery, "select_topic",
            return_value=self.selection,
        ), mock.patch.object(
            runner, "run_collection", return_value=([], {})
        ):
            first = runner.run_scheduled_session(
                day="2026-11-23", now=None, env=env,
                topic_state_path=self.topic_state,
            )
            second = runner.run_scheduled_session(
                day="2026-11-23", now=None, env=env,
                topic_state_path=self.topic_state,
            )
        self.assertTrue(first["claimed"])
        self.assertTrue(second["claimed"])
        state = json.loads((self.root / "sched.json").read_text())
        self.assertEqual(len(state["runs"]), 2)
        self.assertFalse(first["session"]["publishing_allowed"])

    def test_cli_entry_point_exists(self):
        import subprocess
        import sys
        proc = subprocess.run(
            [sys.executable, "automation_runner.py", "--help"],
            cwd=Path(__file__).resolve().parent.parent,
            capture_output=True, text=True, timeout=30,
        )
        self.assertEqual(proc.returncode, 0)
        self.assertIn("--once", proc.stdout)

    def test_persistent_result_survives_restart(self):
        path = self.root / "run_history.json"
        with mock.patch.object(
            runner.topic_discovery, "select_topic",
            return_value=self.selection,
        ), mock.patch.object(
            runner, "run_collection",
            return_value=([], {"screens_inspected": 1}),
        ):
            runner.run_automated_session(
                topic_state_path=self.topic_state, result_path=path
            )
            runner.run_automated_session(
                topic_state_path=self.topic_state, result_path=path
            )
        data = json.loads(path.read_text())
        self.assertEqual(len(data["runs"]), 2)
        self.assertEqual(
            data["runs"][0]["selection"]["topic"],
            data["runs"][1]["selection"]["topic"],
        )


if __name__ == "__main__":
    unittest.main()
