import os
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from areamarker import cli, watch


class WatchLoopTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.desk = Path(tmp.name)
        (self.desk / "memo.txt").write_text("a", encoding="utf-8")

    def _run(self, on_change, **kw):
        stop = threading.Event()
        t = threading.Thread(target=watch.watch_loop, kwargs=dict(
            paths=[str(self.desk)], on_change=on_change, interval=0.02,
            debounce=0.05, stop_event=stop, **kw), daemon=True)
        t.start()
        return stop, t

    def test_own_output_does_not_retrigger(self):  # issue 19
        out = self.desk / "wall.png"
        calls = []

        def on_change(_):
            calls.append(1)
            out.write_bytes(os.urandom(16 + len(calls)))

        stop, t = self._run(on_change, ignore=[out])
        time.sleep(0.1)
        (self.desk / "memo.txt").write_text("changed", encoding="utf-8")
        time.sleep(0.6)
        stop.set(); t.join(2)
        self.assertEqual(len(calls), 1)

    def test_error_keeps_watching(self):  # issue 20
        calls, errors = [], []

        def on_change(_):
            calls.append(1)
            if len(calls) == 1:
                raise PermissionError("locked")

        stop, t = self._run(on_change, on_error=errors.append)
        for text in ("one", "two"):
            time.sleep(0.15)
            (self.desk / "memo.txt").write_text(text, encoding="utf-8")
            time.sleep(0.25)
        stop.set(); t.join(2)
        self.assertEqual(len(calls), 2)
        self.assertEqual(len(errors), 1)
        self.assertTrue(t is not None)


class TrayControllerTest(unittest.TestCase):
    def test_static_start_applies_immediately(self):  # issue 18
        applied = threading.Event()
        with patch.object(cli, "load_config", return_value={}), \
             patch.object(cli, "build_wallpaper", return_value=Path("w.png")), \
             patch.object(cli, "_animated_apply", side_effect=lambda *a: applied.set()), \
             patch("areamarker.watch.watch_loop", lambda stop_event, **_: stop_event.wait(3)):
            c = cli._TrayController()
            c.toggle_watch()
            self.addCleanup(c.quit)
            self.assertTrue(applied.wait(1))

    def test_failed_stop_is_retried_on_next_settings_close(self):  # issue 22
        old = {"animated_effect": "bubble"}
        new = {"animated_effect": "jelly"}
        with patch.object(cli, "load_config", side_effect=[old, new, new]), \
             patch("areamarker.settings.open_settings"):
            c = cli._TrayController()
            with patch.object(c, "_stop_all", side_effect=RuntimeError("停止中")), \
                 patch.object(type(c), "watching", True), \
                 patch.object(c, "_start_current") as start:
                with self.assertRaises(RuntimeError):
                    c.open_settings()
                start.assert_not_called()
            with patch.object(c, "_stop_all"), \
                 patch.object(type(c), "watching", False), \
                 patch.object(c, "_start_current") as start:
                c.open_settings()
                start.assert_called_once()

    def test_slow_effect_start_is_not_aborted(self):  # issue 21
        from areamarker.livewall import LiveResult
        pumped = threading.Event()

        class Session:
            def start(self):
                time.sleep(1.3)
                return LiveResult(True, "ok")

            def pump_messages(self):
                pumped.set()

            def stop(self):
                pass

        with patch.object(cli, "load_config", return_value={"animated_effect": "bubble"}), \
             patch.object(cli, "_effect_session", return_value=Session()):
            c = cli._TrayController()
            c._start_effect()
            self.assertTrue(pumped.wait(3))
            c.quit()


    def test_slow_failed_effect_start_is_logged(self):
        from areamarker.livewall import LiveResult

        class Session:
            def start(self):
                time.sleep(1.2)
                return LiveResult(False, "WorkerW not found")

            def pump_messages(self):
                raise AssertionError("must not pump")

            def stop(self):
                pass

        with patch.object(cli, "load_config", return_value={"animated_effect": "bubble"}), \
             patch.object(cli, "_effect_session", return_value=Session()), \
             self.assertLogs("areamarker.cli", "WARNING") as logs:
            c = cli._TrayController()
            c._start_effect()
            c._effect_thread.join(3)
        self.assertIn("WorkerW not found", "\n".join(logs.output))

    def test_toggle_clears_pending_restart(self):
        with patch.object(cli, "load_config", return_value={}), \
             patch("areamarker.settings.open_settings"):
            c = cli._TrayController()
            c._pending_restart = True
            with patch.object(c, "_stop_all"), patch.object(type(c), "watching", True):
                c.toggle_watch()
            with patch.object(c, "_start_current") as start:
                c.open_settings()
                start.assert_not_called()

    def test_video_frame_is_an_own_output(self):
        names = [p.name for p in cli._own_outputs({"output": "x/wall.png"})]
        self.assertIn("wall-videoframe.png", names)


if __name__ == "__main__":
    unittest.main()
