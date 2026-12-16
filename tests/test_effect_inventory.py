import queue
import threading
import unittest
from unittest.mock import Mock, patch

from areamarker import cli, livewall, scan, watch


class _ManualTicks:
    def __init__(self):
        self.event = threading.Event()
        self.requests = queue.Queue()
        self.advance = threading.Semaphore(0)

    def is_set(self):
        return self.event.is_set()

    def set(self):
        self.event.set()
        self.advance.release()

    def wait(self, seconds):
        self.requests.put(seconds)
        if not self.advance.acquire(timeout=3):
            return True
        return self.event.is_set()


class EffectInventoryTest(unittest.TestCase):
    def setUp(self):
        self.ticks = _ManualTicks()
        self.names = ["A.txt"]
        self.read_threads = []
        self.owner = threading.get_ident()
        self.user32 = Mock()
        self.user32.IsWindow.return_value = True
        self.user32.GetParent.return_value = 1
        self.user32.SetTimer.return_value = True
        self.fail = False
        self.read_listing = Mock(side_effect=self.listing)
        self.read_snapshot = Mock(side_effect=self.snapshot)
        self.start_patch(scan, "scan_desktop", self.read_listing)
        self.start_patch(watch, "snapshot", self.read_snapshot)
        self.start_patch(cli, "_live_widget_args", Mock(return_value={}))
        self.start_patch(cli, "_positioned_groups", Mock(return_value=None))
        self.session = cli._effect_session({"watch_interval": .2}, None, "jelly", self.ticks)
        self.session.backend = "effect"
        self.session._started_at = 100.0
        self.session.hwnd, self.session.workerw = 2, 1
        self.session._effect_user32 = self.user32
        self.start_patch(self.session, "cover_rect", Mock(return_value=(0, 0, 960, 540)))
        self.session._prepare_effect()
        self.addCleanup(self.session.stop)

    def start_patch(self, obj, key, value):
        p = patch.object(obj, key, value)
        p.start()
        self.addCleanup(p.stop)

    def listing(self):
        self.read_threads.append(threading.get_ident())
        return [scan.Item(name, "document", name) for name in self.names]

    def snapshot(self):
        if self.fail:
            raise OSError("simulated Desktop temporarily unavailable")
        return {name: ("document", 0, 0) for name in self.names}

    def start_worker(self):
        self.session._start_effect_group_worker()
        return self.ticks.requests.get(timeout=2)

    def tick(self):
        self.ticks.advance.release()
        return self.ticks.requests.get(timeout=2)

    def bytes(self):
        return self.session._effect_overlay.tobytes()

    def test_inventory_changes_without_reset_and_idle_does_not_regroup(self):
        initial = self.bytes()
        self.assertEqual(self.start_worker(), 1.0)  # never poll .2s or per frame
        for _ in range(30):
            self.tick()
        self.assertEqual(self.read_snapshot.call_count, 30)
        self.assertEqual(self.read_listing.call_count, 2)  # startup + first snapshot; 29 unchanged
        self.assertEqual(self.read_threads[0], self.owner)
        self.assertNotEqual(self.read_threads[1], self.owner)
        self.session._refresh_effect_groups()
        self.assertEqual(self.bytes(), initial)
        old_effect = self.session._effect

        outputs = []
        frames = []
        with patch("PIL.ImageWin.Dib", side_effect=lambda img: frames.append(img.tobytes()) or Mock()), \
             patch("areamarker.livewall.time.monotonic", side_effect=[101, 102, 103, 104]):
            self.session._draw_effect()
            for names in (["A.txt", "B.txt"], ["A.txt", "renamed.txt"], ["A.txt"]):
                self.names = names
                self.tick()
                self.session._refresh_effect_groups()
                self.session._draw_effect()
                outputs.append(self.bytes())
        self.assertEqual(len(set(outputs)), 3)
        self.assertEqual(len(set(frames)), 4)
        self.assertEqual(outputs[-1], initial)
        self.assertIs(self.session._effect, old_effect)
        self.assertEqual(self.session._started_at, 100)
        self.assertEqual((self.session.hwnd, self.session.workerw), (2, 1))
        self.assertEqual(self.read_listing.call_count, 5)

    def test_worker_failure_recovers_and_latest_only_is_drawn(self):
        self.start_worker()
        self.tick()
        self.session._refresh_effect_groups()
        old = self.bytes()
        self.fail = True
        with self.assertLogs("areamarker.livewall", level="ERROR") as logs:
            self.tick()
            self.tick()
        self.assertEqual(len(logs.output), 1)
        self.session._refresh_effect_groups()
        self.assertEqual(self.bytes(), old)
        self.fail = False
        self.names = ["A.txt", "skip.txt"]
        self.tick()
        self.names = ["A.txt", "last.txt"]
        self.tick()
        with patch.object(livewall, "build_overlay_image", wraps=livewall.build_overlay_image) as draw:
            self.session._refresh_effect_groups()
            draw.assert_called_once()
        items = [item.name for group in self.session.groups for item in group.get("items", [])]
        self.assertEqual(items, ["A.txt", "last.txt"])

    def test_overlay_failure_retries_once_without_a_new_file_change(self):
        self.start_worker()
        self.tick()
        self.session._refresh_effect_groups()
        old = self.bytes()
        self.names = ["A.txt", "B.txt"]
        self.tick()
        draw = livewall.build_overlay_image
        with patch.object(livewall, "build_overlay_image", side_effect=OSError("transient")):
            with self.assertLogs("areamarker.livewall", level="ERROR"):
                self.session._refresh_effect_groups()
        self.assertEqual(self.bytes(), old)
        with patch.object(livewall, "build_overlay_image", wraps=draw) as retry:
            self.session._refresh_effect_groups()
            retry.assert_called_once()
        self.assertNotEqual(self.bytes(), old)
        self.names = ["A.txt", "C.txt"]
        self.tick()
        with patch.object(livewall, "build_overlay_image", side_effect=OSError("persistent")) as error:
            with self.assertLogs("areamarker.livewall", level="ERROR") as logs:
                for _ in range(5):
                    self.session._refresh_effect_groups()
            self.assertEqual(len(logs.output), 1)
            self.assertEqual(error.call_count, 2)

    def test_stop_during_scan_discards_result_without_waiting_for_io(self):
        entered, release = threading.Event(), threading.Event()
        old = self.bytes()
        def blocked():
            entered.set()
            release.wait(3)
            return [{"name": "stop", "color": (200, 50, 60), "items": ["late"]}]
        self.session._effect_group_reader = blocked
        self.addCleanup(release.set)
        self.start_worker()
        self.ticks.advance.release()
        self.assertTrue(entered.wait(1))
        worker = self.session._effect_group_thread
        self.session.stop()
        self.assertTrue(worker.is_alive())  # stop bounded even if the filesystem is blocked
        release.set()
        worker.join(1)
        self.assertFalse(worker.is_alive())
        self.assertIsNone(self.session._effect_pending_groups)
        self.session._refresh_effect_groups()
        self.assertEqual(self.bytes(), old)

    def test_message_loop_drains_only_in_owner_watchdog(self):
        def done(*_args):
            self.ticks.set()
            return False
        self.user32.PeekMessageW.side_effect = done
        with patch.object(livewall, "_user32", return_value=self.user32), \
             patch.object(self.session, "_start_effect_group_worker") as start, \
             patch.object(self.session, "_ensure_attached") as watch_attach, \
             patch.object(self.session, "_refresh_effect_groups") as drain, \
             patch.object(livewall.time, "sleep"):
            self.session.pump_messages()
        start.assert_called_once()
        watch_attach.assert_called_once()
        drain.assert_called_once()
