"""Verify x_session persistence is opt-in and never triggers real UI here."""

import subprocess
import unittest
from pathlib import Path
from unittest import mock

import x_session
from android_control import ShizukuTimeoutError


class XSessionPersistenceTests(unittest.TestCase):
    def _run(self, save_candidates):
        with mock.patch.object(
            x_session, "launch_x_and_capture", return_value=Path("screen.png")
        ), mock.patch.object(
            x_session,
            "analyze",
            return_value={"qualified": [], "expansion_candidates": []},
        ) as analyze, mock.patch.object(
            x_session.time, "monotonic", side_effect=[0.0, 1.0, 1.0]
        ):
            result = x_session.run_x_session(
                max_duration_seconds=0.5,
                save_candidates=save_candidates,
                strict_evidence=False,
                until_found=False,
            )
        return analyze, result

    def test_default_is_dry_run(self):
        analyze, _ = self._run(save_candidates=False)
        self.assertTrue(analyze.call_args.kwargs["dry_run"])

    def test_save_candidates_enables_persistence(self):
        analyze, _ = self._run(save_candidates=True)
        self.assertFalse(analyze.call_args.kwargs["dry_run"])

    def test_no_candidates_returns_empty_list(self):
        _, result = self._run(save_candidates=False)
        self.assertEqual(result, [])


class XSessionApprovalTests(unittest.TestCase):
    def _run_with_research_failure(self, strict_evidence):
        candidate = {
            "author": "@a",
            "text": "A relevant AI topic.",
            "screen_region": {"top": 100},
        }
        review = {
            "status": "APPROVED_FOR_RESEARCH",
            "reason": "Relevant to the AI niche.",
        }

        with mock.patch.object(
            x_session, "launch_x_and_capture", return_value=Path("screen.png")
        ), mock.patch.object(
            x_session,
            "analyze",
            return_value={
                "qualified": [candidate],
                "expansion_candidates": [],
            },
        ), mock.patch.object(
            x_session, "review_post", return_value=review
        ), mock.patch.object(
            x_session, "research_topic", side_effect=RuntimeError("offline")
        ), mock.patch.object(
            x_session.time, "monotonic", side_effect=[0.0, 1.0]
        ):
            result = x_session.run_x_session(
                max_duration_seconds=0.5,
                review_candidates=True,
                research_candidates=True,
                save_candidates=False,
                strict_evidence=strict_evidence,
            )

        return result

    def test_research_failure_blocks_approval_even_with_explicit_false(self):
        result = self._run_with_research_failure(strict_evidence=False)

        self.assertEqual(result[0]["research_status"], "RESEARCH_ERROR")
        self.assertEqual(result[0]["content_approval_status"], "BLOCKED")
        self.assertEqual(result[0]["content_approval_mode"], "EVIDENCE_VERIFIED")

    def test_research_failure_blocks_strict_approval(self):
        result = self._run_with_research_failure(strict_evidence=True)

        self.assertEqual(result[0]["research_status"], "RESEARCH_ERROR")
        self.assertEqual(result[0]["content_approval_status"], "BLOCKED")
        self.assertEqual(
            result[0]["content_approval_mode"], "EVIDENCE_VERIFIED"
        )


class XSessionContinuationTests(unittest.TestCase):
    def test_preview_expansion_continues_until_post_found(self):
        expansion_candidate = {
            "author": "@expand",
            "text": "An expansion candidate.",
        }
        qualified_candidate = {
            "author": "@qualified",
            "text": "A relevant AI topic.",
            "screen_region": {"top": 200},
        }

        with mock.patch.object(
            x_session, "launch_x_and_capture", return_value=Path("screen1.png")
        ), mock.patch.object(
            x_session,
            "analyze",
            side_effect=[
                {
                    "qualified": [],
                    "expansion_candidates": [expansion_candidate],
                },
                {
                    "qualified": [qualified_candidate],
                    "expansion_candidates": [],
                },
            ],
        ), mock.patch.object(
            x_session, "expand_x_post_and_capture", return_value=None
        ) as expand, mock.patch.object(
            x_session,
            "scroll_x_and_capture",
            return_value=Path("screen2.png"),
        ) as scroll, mock.patch.object(
            x_session.time, "monotonic", side_effect=[0.0, 1.0, 2.0]
        ):
            result = x_session.run_x_session(
                max_duration_seconds=100,
                save_candidates=False,
                strict_evidence=False,
                until_found=False,
            )

        expand.assert_called_once()
        self.assertTrue(expand.call_args.kwargs["dry_run"])
        scroll.assert_called_once()
        self.assertEqual(result, [qualified_candidate])

    def test_until_found_continues_after_duration(self):
        qualified_candidate = {
            "author": "@qualified",
            "text": "A relevant AI topic.",
            "screen_region": {"top": 200},
        }

        with mock.patch.object(
            x_session, "launch_x_and_capture", return_value=Path("screen1.png")
        ), mock.patch.object(
            x_session,
            "analyze",
            side_effect=[
                {"qualified": [], "expansion_candidates": []},
                {
                    "qualified": [qualified_candidate],
                    "expansion_candidates": [],
                },
            ],
        ), mock.patch.object(
            x_session,
            "scroll_x_and_capture",
            return_value=Path("screen2.png"),
        ) as scroll, mock.patch.object(
            x_session.time, "monotonic", side_effect=[0.0, 1.0, 2.0]
        ):
            result = x_session.run_x_session(
                max_duration_seconds=0.5,
                save_candidates=False,
                strict_evidence=False,
                until_found=True,
            )

        scroll.assert_called_once()
        self.assertEqual(result, [qualified_candidate])

    def test_live_expansion_continues_until_qualified_or_cap(self):
        candidate = {
            "author": "@expand",
            "text": "An expansion candidate.",
        }

        with mock.patch.object(
            x_session, "launch_x_and_capture", return_value=Path("screen1.png")
        ), mock.patch.object(
            x_session,
            "analyze",
            side_effect=[
                {"qualified": [], "expansion_candidates": [candidate]},
                {"qualified": [], "expansion_candidates": []},
                {"qualified": [], "expansion_candidates": []},
            ],
        ), mock.patch.object(
            x_session,
            "expand_x_post_and_capture",
            return_value=Path("expanded.png"),
        ) as expand, mock.patch.object(
            x_session,
            "scroll_x_and_capture",
            return_value=Path("screen2.png"),
        ) as scroll, mock.patch.object(
            x_session.time, "monotonic", side_effect=[0.0, 1.0, 2.0]
        ):
            result = x_session.run_x_session(
                max_duration_seconds=100,
                expand_posts=True,
                save_candidates=False,
                strict_evidence=False,
                until_found=False,
                max_screens=2,
            )

        expand.assert_called_once()
        self.assertFalse(expand.call_args.kwargs["dry_run"])
        self.assertEqual(scroll.call_count, 1)
        self.assertEqual(result, [])

    def test_live_expansion_stops_on_qualifying_expanded_post(self):
        candidate = {
            "author": "@expand",
            "text": "An expansion candidate.",
        }
        qualified_candidate = {
            "author": "@qualified",
            "text": "A relevant AI topic.",
            "screen_region": {"top": 200},
        }

        with mock.patch.object(
            x_session, "launch_x_and_capture", return_value=Path("screen1.png")
        ), mock.patch.object(
            x_session,
            "analyze",
            side_effect=[
                {"qualified": [], "expansion_candidates": [candidate]},
                {
                    "qualified": [qualified_candidate],
                    "expansion_candidates": [],
                },
            ],
        ), mock.patch.object(
            x_session,
            "expand_x_post_and_capture",
            return_value=Path("expanded.png"),
        ) as expand, mock.patch.object(
            x_session,
            "scroll_x_and_capture",
            return_value=Path("screen2.png"),
        ) as scroll, mock.patch.object(
            x_session.time, "monotonic", side_effect=[0.0, 1.0]
        ):
            result = x_session.run_x_session(
                max_duration_seconds=100,
                expand_posts=True,
                save_candidates=False,
                strict_evidence=False,
                until_found=False,
            )

        expand.assert_called_once()
        self.assertFalse(expand.call_args.kwargs["dry_run"])
        scroll.assert_not_called()
        self.assertEqual(result, [qualified_candidate])

    def test_scroll_timeout_stops_session(self):
        with mock.patch.object(
            x_session, "launch_x_and_capture", return_value=Path("screen.png")
        ), mock.patch.object(
            x_session,
            "analyze",
            return_value={"qualified": [], "expansion_candidates": []},
        ), mock.patch.object(
            x_session,
            "scroll_x_and_capture",
            side_effect=subprocess.TimeoutExpired(
                cmd="scroll_x_and_capture", timeout=40
            ),
        ) as scroll, mock.patch.object(
            x_session.time, "monotonic", side_effect=[0.0, 1.0, 2.0]
        ):
            result = x_session.run_x_session(
                max_duration_seconds=100,
                save_candidates=False,
                strict_evidence=False,
                until_found=True,
            )

        scroll.assert_called_once()
        self.assertEqual(result, [])

    def test_scroll_rish_timeout_stops_session(self):
        # A genuine Shizuku timeout stops the session cleanly instead of
        # crashing it (regression: dead TimeoutExpired handler).
        with mock.patch.object(
            x_session, "launch_x_and_capture", return_value=Path("screen.png")
        ), mock.patch.object(
            x_session,
            "analyze",
            return_value={"qualified": [], "expansion_candidates": []},
        ), mock.patch.object(
            x_session,
            "scroll_x_and_capture",
            side_effect=ShizukuTimeoutError(
                "Shizuku command timed out after 30s: input swipe"
            ),
        ) as scroll, mock.patch.object(
            x_session.time, "monotonic", side_effect=[0.0, 1.0, 2.0]
        ):
            result = x_session.run_x_session(
                max_duration_seconds=100,
                save_candidates=False,
                strict_evidence=False,
                until_found=True,
            )

        scroll.assert_called_once()
        self.assertEqual(result, [])

    def test_unrelated_runtime_error_is_not_masked_as_timeout(self):
        # A Shizuku or command failure must not be reported as an empty
        # successful session.
        with mock.patch.object(
            x_session, "launch_x_and_capture", return_value=Path("screen.png")
        ), mock.patch.object(
            x_session,
            "analyze",
            return_value={"qualified": [], "expansion_candidates": []},
        ), mock.patch.object(
            x_session,
            "scroll_x_and_capture",
            side_effect=RuntimeError("Shizuku is unavailable"),
        ):
            with self.assertRaises(RuntimeError):
                x_session.run_x_session(
                    max_duration_seconds=100,
                    save_candidates=False,
                    strict_evidence=False,
                    until_found=True,
                )

    def test_safety_screen_cap_stops_until_found(self):
        with mock.patch.object(
            x_session, "launch_x_and_capture", return_value=Path("screen.png")
        ), mock.patch.object(
            x_session,
            "analyze",
            return_value={"qualified": [], "expansion_candidates": []},
        ) as analyze, mock.patch.object(
            x_session,
            "scroll_x_and_capture",
            return_value=Path("screen.png"),
        ), mock.patch.object(
            x_session.time, "monotonic", side_effect=[0.0, 0.1, 0.2]
        ):
            result = x_session.run_x_session(
                max_duration_seconds=0.05,
                save_candidates=False,
                strict_evidence=False,
                until_found=True,
                max_screens=2,
            )

        self.assertEqual(analyze.call_count, 2)
        self.assertEqual(result, [])

    def test_max_expansions_must_be_positive(self):
        with self.assertRaises(ValueError):
            x_session.run_x_session(max_expansions=0)


if __name__ == "__main__":
    unittest.main()
