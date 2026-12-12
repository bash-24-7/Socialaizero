"""Cross-process concurrency tests for publishing_records.json (G2).

Every read-modify-write transaction on the durable publishing records
must be protected by a cross-process lock, writes must be atomic and
durable, lock acquisition must be bounded, and corruption must fail
closed. These tests use real separate processes (no threads-only mocks).

No Android actions and no publishing occur: only the records persistence
layer is exercised, against hermetic temp files.
"""

import fcntl
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

import publishing.meta_business_suite_publisher as publisher

PROJECT_ROOT = Path(__file__).resolve().parent.parent

CHILD_APPEND = """
import sys
from pathlib import Path
import publishing.meta_business_suite_publisher as p
p.PUBLISHING_RECORDS_FILE = Path(sys.argv[1])
p.RECORDS_LOCK_TIMEOUT = float(sys.argv[2])
ok = 0
for i in range(int(sys.argv[3])):
    if p._record_publishing(sys.argv[4] + "_" + str(i), "FAILED",
                            error_code="TEST_APPEND"):
        ok += 1
print(ok)
"""

CHILD_HOLD_LOCK = """
import fcntl, sys, time
from pathlib import Path
lock_path = Path(sys.argv[1])
lock_path.parent.mkdir(parents=True, exist_ok=True)
handle = open(lock_path, "a+")
fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
print("HELD", flush=True)
time.sleep(float(sys.argv[2]))
"""

# New shared persistence layer (records_store) — the API the publisher must
# wire in. These children exercise the real cross-process behaviour.
CHILD_RS_APPEND = """
import json, sys
from pathlib import Path
from publishing import records_store as rs
records_path = Path(sys.argv[1])
for i in range(int(sys.argv[2])):
    with rs.records_lock(records_path, timeout=10.0):
        current = []
        if records_path.is_file():
            current = json.loads(records_path.read_text(encoding="utf-8"))
        current.append({"candidate_id": sys.argv[3] + "_" + str(i)})
        rs.atomic_durable_write_json(records_path, current)
print("OK")
"""

CHILD_RS_HOLD = """
import sys, time
from pathlib import Path
from publishing import records_store as rs
with rs.records_lock(Path(sys.argv[1])):
    print("HELD", flush=True)
    time.sleep(float(sys.argv[2]))
"""

CHILD_RS_TRY = """
import sys
from pathlib import Path
from publishing import records_store as rs
try:
    with rs.records_lock(Path(sys.argv[1]), timeout=float(sys.argv[2])):
        print("ACQUIRED")
except TimeoutError:
    print("TIMEOUT")
"""


def _run_child(code, *args, timeout=60):
    return subprocess.run(
        [sys.executable, "-c", code, *map(str, args)],
        capture_output=True,
        text=True,
        timeout=timeout,
        cwd=PROJECT_ROOT,
    )


class RecordsConcurrencyTests(unittest.TestCase):
    def test_concurrent_processes_do_not_lose_updates(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            records_path = Path(temp_dir) / "publishing_records.json"
            children = [
                subprocess.Popen(
                    [
                        sys.executable, "-c", CHILD_APPEND,
                        str(records_path), "10", "5", f"proc{index}",
                    ],
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    text=True,
                    cwd=PROJECT_ROOT,
                )
                for index in range(6)
            ]
            results = [child.communicate(timeout=90) for child in children]
            for (stdout, stderr), child in zip(results, children):
                self.assertEqual(
                    child.returncode, 0,
                    f"child failed: {stderr[:400]}",
                )
                self.assertEqual(stdout.strip(), "5")
                # ``communicate`` reads the pipes but leaves the TextIOWrapper
                # objects attached to the Popen instance. Close them
                # explicitly so the concurrency suite does not leak file
                # descriptors or emit ResourceWarning noise.
                if child.stdout is not None:
                    child.stdout.close()
                if child.stderr is not None:
                    child.stderr.close()

            records = json.loads(records_path.read_text(encoding="utf-8"))
            ids = {record["candidate_id"] for record in records}
            self.assertEqual(len(records), 30, "lost updates detected")
            self.assertEqual(len(ids), 30)
            for index in range(6):
                for item in range(5):
                    self.assertIn(f"proc{index}_{item}", ids)

    def test_lock_acquisition_is_bounded_and_fails_closed(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            records_path = Path(temp_dir) / "publishing_records.json"
            records_path.write_text("[]", encoding="utf-8")
            lock_path = publisher._records_lock_path_for(records_path)
            holder = subprocess.Popen(
                [
                    sys.executable, "-c", CHILD_HOLD_LOCK,
                    str(lock_path), "8",
                ],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                cwd=PROJECT_ROOT,
            )
            try:
                self.assertEqual(holder.stdout.readline().strip(), "HELD")
                started = time.monotonic()
                result = _run_child(
                    CHILD_APPEND, records_path, "1", "1", "blocked"
                )
                elapsed = time.monotonic() - started
                self.assertEqual(result.returncode, 0)
                # Fail closed: no record written while the lock is held.
                self.assertEqual(result.stdout.strip(), "0")
                self.assertLess(elapsed, 6, "lock acquisition not bounded")
                records = json.loads(
                    records_path.read_text(encoding="utf-8")
                )
                self.assertEqual(records, [])
            finally:
                holder.terminate()
                holder.wait(timeout=10)
                if holder.stdout is not None:
                    holder.stdout.close()
                if holder.stderr is not None:
                    holder.stderr.close()

    def test_lock_is_released_after_transaction(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            records_path = Path(temp_dir) / "publishing_records.json"
            first = _run_child(CHILD_APPEND, records_path, "10", "1", "a")
            self.assertEqual(first.stdout.strip(), "1")
            # Immediately after, another process must acquire without delay.
            started = time.monotonic()
            second = _run_child(CHILD_APPEND, records_path, "10", "1", "b")
            self.assertLess(time.monotonic() - started, 6)
            self.assertEqual(second.stdout.strip(), "1")
            records = json.loads(records_path.read_text(encoding="utf-8"))
            self.assertEqual(len(records), 2)

    def test_corrupt_records_fail_closed_and_are_not_overwritten(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            records_path = Path(temp_dir) / "publishing_records.json"
            corrupt = "{ this is not json"
            records_path.write_text(corrupt, encoding="utf-8")
            result = _run_child(
                CHILD_APPEND, records_path, "10", "1", "corrupt"
            )
            self.assertEqual(result.returncode, 0)
            self.assertEqual(result.stdout.strip(), "0")
            self.assertEqual(
                records_path.read_text(encoding="utf-8"), corrupt,
                "corrupt records must be preserved, not overwritten",
            )

    def test_missing_initialized_records_fail_closed(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            records_path = Path(temp_dir) / "publishing_records.json"
            marker = records_path.with_name(
                records_path.name + ".initialized"
            )
            marker.write_text("initialized\n", encoding="utf-8")
            result = _run_child(
                CHILD_APPEND, records_path, "10", "1", "missing"
            )
            self.assertEqual(result.returncode, 0)
            self.assertEqual(result.stdout.strip(), "0")
            self.assertFalse(records_path.exists())

    def test_write_is_atomic_durable_replace(self):
        # The persistence layer must write via a same-directory temporary
        # file and atomic replace, never truncate the live file in place.
        with tempfile.TemporaryDirectory() as temp_dir:
            records_path = Path(temp_dir) / "publishing_records.json"
            records_path.write_text("[]", encoding="utf-8")
            original_inode = records_path.stat().st_ino
            result = _run_child(
                CHILD_APPEND, records_path, "10", "1", "atomic"
            )
            self.assertEqual(result.stdout.strip(), "1")
            self.assertNotEqual(
                records_path.stat().st_ino, original_inode,
                "records file was edited in place instead of atomic replace",
            )
            self.assertFalse(
                records_path.with_suffix(".json.tmp").exists(),
                "temporary file left behind",
            )


class RecordsStoreApiTests(unittest.TestCase):
    """The shared durability/locking API the publisher must wire in."""

    def test_exact_api_names_and_signatures(self):
        import inspect
        from publishing import records_store as rs

        lock_sig = inspect.signature(rs.records_lock)
        self.assertIn("records_path", lock_sig.parameters)
        self.assertIn("timeout", lock_sig.parameters)
        write_sig = inspect.signature(rs.atomic_durable_write_json)
        self.assertIn("path", write_sig.parameters)
        self.assertIn("data", write_sig.parameters)

    def test_lock_path_matches_publisher_convention(self):
        # Main agent wires records_lock into publisher.py; both must guard
        # the very same lock file or the two locks would be independent.
        from publishing import records_store as rs

        target = Path("/x/output/publishing/publishing_records.json")
        self.assertEqual(
            rs.records_lock_path_for(target),
            publisher._records_lock_path_for(target),
        )

    def test_atomic_durable_write_json_replaces_fsyncs_and_cleans_temp(self):
        from publishing import records_store as rs

        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "records.json"
            path.write_text("[]", encoding="utf-8")
            original_inode = path.stat().st_ino
            with mock.patch("os.fsync") as fsync, mock.patch(
                "os.open", wraps=os.open
            ) as os_open:
                rs.atomic_durable_write_json(
                    path, [{"candidate_id": "cand_x"}]
                )
            self.assertEqual(
                fsync.call_count, 2,
                "must fsync the file and the parent directory",
            )
            self.assertEqual(
                os_open.call_count,
                2,
                "must open the private temporary file and parent directory",
            )
            self.assertNotEqual(
                path.stat().st_ino, original_inode,
                "file was edited in place rather than atomically replaced",
            )
            self.assertEqual(
                json.loads(path.read_text(encoding="utf-8")),
                [{"candidate_id": "cand_x"}],
            )
            self.assertFalse(
                path.with_suffix(".json.tmp").exists(),
                "temporary file left behind",
            )

    def test_private_modes_are_enforced_independently_of_umask(self):
        from publishing import records_store as rs

        with tempfile.TemporaryDirectory() as temp_dir:
            state_dir = Path(temp_dir) / "state"
            path = state_dir / "records.json"
            previous_umask = os.umask(0o022)
            try:
                rs.atomic_durable_write_json(path, [])
                with rs.records_lock(path):
                    lock_path = rs.records_lock_path_for(path)
                    self.assertEqual(lock_path.stat().st_mode & 0o777, 0o600)
            finally:
                os.umask(previous_umask)
            self.assertEqual(state_dir.stat().st_mode & 0o777, 0o700)
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)

    def test_symlink_target_is_rejected_without_modifying_its_target(self):
        from publishing import records_store as rs

        with tempfile.TemporaryDirectory() as temp_dir:
            target = Path(temp_dir) / "real.json"
            target.write_text('{"keep": true}', encoding="utf-8")
            alias = Path(temp_dir) / "alias.json"
            alias.symlink_to(target)
            with self.assertRaises(OSError):
                rs.atomic_durable_write_json(alias, {"replace": True})
            self.assertEqual(
                json.loads(target.read_text(encoding="utf-8")),
                {"keep": True},
            )
            self.assertTrue(alias.is_symlink())

    def test_non_regular_target_is_rejected(self):
        from publishing import records_store as rs

        with tempfile.TemporaryDirectory() as temp_dir:
            target = Path(temp_dir) / "state.json"
            target.mkdir()
            with self.assertRaises(OSError):
                rs.atomic_durable_write_json(target, [])

    def test_records_lock_is_bounded_and_fails_closed(self):
        from publishing import records_store as rs

        with tempfile.TemporaryDirectory() as temp_dir:
            records_path = Path(temp_dir) / "publishing_records.json"
            records_path.write_text("[]", encoding="utf-8")
            holder = subprocess.Popen(
                [sys.executable, "-c", CHILD_RS_HOLD,
                 str(records_path), "8"],
                stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                text=True, cwd=PROJECT_ROOT,
            )
            try:
                self.assertEqual(holder.stdout.readline().strip(), "HELD")
                started = time.monotonic()
                result = _run_child(
                    CHILD_RS_TRY, records_path, "1"
                )
                elapsed = time.monotonic() - started
                self.assertEqual(result.returncode, 0, result.stderr[:400])
                self.assertEqual(result.stdout.strip(), "TIMEOUT")
                self.assertLess(elapsed, 6, "lock acquisition not bounded")
            finally:
                holder.terminate()
                holder.wait(timeout=10)
                if holder.stdout is not None:
                    holder.stdout.close()
                if holder.stderr is not None:
                    holder.stderr.close()

    def test_records_lock_serializes_cross_process_writers(self):
        from publishing import records_store as rs  # noqa: F401 (child import)

        with tempfile.TemporaryDirectory() as temp_dir:
            records_path = Path(temp_dir) / "publishing_records.json"
            children = [
                subprocess.Popen(
                    [sys.executable, "-c", CHILD_RS_APPEND,
                     str(records_path), "5", f"rsproc{index}"],
                    stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                    text=True, cwd=PROJECT_ROOT,
                )
                for index in range(5)
            ]
            for child in children:
                stdout, stderr = child.communicate(timeout=90)
                self.assertEqual(child.returncode, 0, stderr[:400])
                self.assertEqual(stdout.strip(), "OK")

            records = json.loads(records_path.read_text(encoding="utf-8"))
            ids = {record["candidate_id"] for record in records}
            self.assertEqual(len(records), 25, "lost updates detected")
            self.assertEqual(len(ids), 25)

    def test_stale_temp_from_interrupted_write_is_replaced(self):
        from publishing import records_store as rs

        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "publishing_records.json"
            path.write_text('[{"candidate_id": "before"}]', encoding="utf-8")
            stale = path.with_suffix(".json.tmp")
            stale.write_text('{"half": ', encoding="utf-8")
            rs.atomic_durable_write_json(path, [{"candidate_id": "after"}])
            self.assertEqual(
                json.loads(path.read_text(encoding="utf-8")),
                [{"candidate_id": "after"}],
            )
            self.assertFalse(stale.exists())
            self.assertEqual(
                json.dumps(json.loads(path.read_text(encoding="utf-8"))),
                '[{"candidate_id": "after"}]',
            )


if __name__ == "__main__":
    unittest.main()