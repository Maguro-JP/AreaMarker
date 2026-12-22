"""watch の試験: 状態の取得、変化の判定、監視ループとデバウンス。"""

from __future__ import annotations

import os
import tempfile
import threading
import time
import unittest
from pathlib import Path

from areamarker.watch import RetryLater, changed, diff, snapshot, watch_loop


def _touch(path: Path, text: str = "x", bump_seconds: int = 0) -> None:
    path.write_text(text, encoding="utf-8")
    if bump_seconds:
        st = path.stat()
        os.utime(path, ns=(st.st_atime_ns, st.st_mtime_ns + bump_seconds * 1_000_000_000))


class SnapshotTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_snapshot_records_name_kind_and_mtime(self) -> None:
        _touch(self.root / "memo.txt", "hello")
        (self.root / "folder").mkdir()
        snap = snapshot([self.root])
        self.assertEqual(len(snap), 2)
        kind, mtime_ns, size = snap[str(self.root / "memo.txt")]
        self.assertEqual(kind, "document")
        self.assertGreater(mtime_ns, 0)
        self.assertEqual(size, 5)
        self.assertEqual(snap[str(self.root / "folder")][0], "folder")

    def test_snapshot_skips_hidden_and_desktop_ini(self) -> None:
        _touch(self.root / "visible.txt")
        _touch(self.root / ".hidden")
        _touch(self.root / "desktop.ini")
        snap = snapshot([self.root])
        self.assertEqual(list(snap), [str(self.root / "visible.txt")])


class ChangedTest(unittest.TestCase):
    def setUp(self) -> None:
        self.base = {
            "/d/a.txt": ("document", 100, 3),
            "/d/b.png": ("image", 200, 10),
        }

    def test_no_change(self) -> None:
        self.assertFalse(changed(self.base, dict(self.base)))
        self.assertEqual(diff(self.base, dict(self.base)), (set(), set(), set()))

    def test_added(self) -> None:
        new = dict(self.base)
        new["/d/c.zip"] = ("archive", 300, 7)
        self.assertTrue(changed(self.base, new))
        added, removed, modified = diff(self.base, new)
        self.assertEqual(added, {"/d/c.zip"})
        self.assertEqual(removed, set())
        self.assertEqual(modified, set())

    def test_removed(self) -> None:
        new = dict(self.base)
        del new["/d/b.png"]
        self.assertTrue(changed(self.base, new))
        added, removed, modified = diff(self.base, new)
        self.assertEqual(added, set())
        self.assertEqual(removed, {"/d/b.png"})
        self.assertEqual(modified, set())

    def test_rename_is_remove_plus_add(self) -> None:
        new = dict(self.base)
        new["/d/renamed.txt"] = new.pop("/d/a.txt")
        self.assertTrue(changed(self.base, new))
        added, removed, _ = diff(self.base, new)
        self.assertEqual(added, {"/d/renamed.txt"})
        self.assertEqual(removed, {"/d/a.txt"})

    def test_modified_mtime(self) -> None:
        new = dict(self.base)
        new["/d/a.txt"] = ("document", 101, 3)
        self.assertTrue(changed(self.base, new))
        _, _, modified = diff(self.base, new)
        self.assertEqual(modified, {"/d/a.txt"})

    def test_kind_change(self) -> None:
        new = dict(self.base)
        new["/d/a.txt"] = ("other", 100, 3)
        self.assertTrue(changed(self.base, new))


class WatchLoopTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.calls: list[dict] = []
        self.stop = threading.Event()
        self.thread: threading.Thread | None = None

    def tearDown(self) -> None:
        self.stop.set()
        if self.thread is not None:
            self.thread.join(timeout=5)
        self._tmp.cleanup()

    def _start(self, debounce: float = 0.15) -> None:
        self.thread = threading.Thread(
            target=watch_loop,
            kwargs={
                "paths": [self.root],
                "on_change": self.calls.append,
                "interval": 0.02,
                "debounce": debounce,
                "stop_event": self.stop,
            },
            daemon=True,
        )
        self.thread.start()
        time.sleep(0.1)  # 最初の状態を取り終えるまで待つ

    def _wait_calls(self, count: int, timeout: float = 3.0) -> None:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline and len(self.calls) < count:
            time.sleep(0.01)

    def test_detects_add_delete_and_rename(self) -> None:
        self._start()
        target = self.root / "new.txt"
        _touch(target)
        self._wait_calls(1)
        self.assertEqual(len(self.calls), 1)
        self.assertIn(str(target), self.calls[0])

        renamed = self.root / "renamed.txt"
        target.rename(renamed)
        self._wait_calls(2)
        self.assertEqual(len(self.calls), 2)
        self.assertIn(str(renamed), self.calls[1])
        self.assertNotIn(str(target), self.calls[1])

        renamed.unlink()
        self._wait_calls(3)
        self.assertEqual(len(self.calls), 3)
        self.assertNotIn(str(renamed), self.calls[2])

    def test_detects_modification(self) -> None:
        target = self.root / "memo.txt"
        _touch(target, "before")
        self._start()
        _touch(target, "after!", bump_seconds=2)
        self._wait_calls(1)
        self.assertEqual(len(self.calls), 1)
        self.assertIn(str(target), self.calls[0])

    def test_debounce_merges_burst_into_one_call(self) -> None:
        self._start(debounce=0.3)
        for i in range(5):
            _touch(self.root / f"file{i}.txt")
            time.sleep(0.03)
        self._wait_calls(1)
        time.sleep(0.5)  # 追加の知らせが来ないことを確かめる
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(len(self.calls[0]), 5)

    def test_no_change_no_call(self) -> None:
        _touch(self.root / "still.txt")
        self._start()
        time.sleep(0.6)
        self.assertEqual(self.calls, [])

    def _run_script(self, states, **options):
        """observe が states を順に返す（例外なら出す）見張りを、尽きるまで回す。"""
        script = iter(states)

        def observe():
            try:
                state = next(script)
            except StopIteration:
                self.stop.set()
                return last
            if isinstance(state, Exception):
                raise state
            return state

        last = states[-1]
        options.setdefault("on_change", self.calls.append)
        return watch_loop(interval=0.001, debounce=0, stop_event=self.stop,
                          observe=observe, **options)

    def test_read_error_is_reported_and_watching_goes_on(self) -> None:
        error, errors = PermissionError("読めません"), []
        self._run_script([error, {"a": 1}], baseline={}, on_error=errors.append)
        self.assertEqual(errors, [error])
        self.assertEqual(self.calls, [{"a": 1}])

    def test_read_error_at_the_start_does_not_count_as_a_change(self) -> None:
        errors = []
        self._run_script([OSError("読めません"), {"a": 1}, {"a": 2}],
                         on_error=errors.append)
        self.assertEqual(len(errors), 1)
        self.assertEqual(self.calls, [{"a": 2}])

    def test_read_error_is_raised_without_on_error(self) -> None:
        with self.assertRaises(PermissionError):
            self._run_script([PermissionError("読めません"), {}], baseline={})

    def test_retry_later_repeats_the_same_change(self) -> None:
        def on_change(state):
            self.calls.append(state)
            if len(self.calls) == 1:
                raise RetryLater("まだ反映できません")

        # on_error を渡さなくても、見張りは止まらない。
        self._run_script([{"a": 1}] * 20, baseline={}, on_change=on_change)
        self.assertEqual(self.calls, [{"a": 1}] * 2)

    def test_requires_on_change(self) -> None:
        with self.assertRaises(ValueError):
            watch_loop(paths=[self.root], on_change=None, stop_event=self.stop)


if __name__ == "__main__":
    unittest.main()
