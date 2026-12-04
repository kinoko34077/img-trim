"""Synthetic-only regression tests; no Windows imports, screenshot, or key injection."""
import ast
from pathlib import Path
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, Mock


def load_worker():
    source = Path(__file__).resolve().parents[1] / "seq_capture.py"
    tree = ast.parse(source.read_text(encoding="utf-8-sig"))
    methods = [
        node for node in ast.walk(tree)
        if isinstance(node, ast.FunctionDef) and node.name in {"capture_worker", "toggle_pause"}
    ]
    assert len(methods) == 2
    fake_mss = MagicMock()
    fake_mss.MSS.return_value.__enter__.return_value = object()
    namespace = {
        "mss": fake_mss,
        "Path": Path,
        "messagebox": Mock(),
        "time": SimpleNamespace(sleep=Mock()),
        "build_sequence_output_path": Mock(return_value=Path("synthetic.png")),
        "save_region_png": Mock(),
        "send_page_key": Mock(),
    }
    exec(compile(ast.Module(body=methods, type_ignores=[]), str(source), "exec"), namespace)
    return namespace


class CaptureBoundaryTests(unittest.TestCase):
    def setUp(self):
        self.ns = load_worker()
        self.app = SimpleNamespace(
            stop_event=threading.Event(), pause_event=threading.Event(),
            pause_generation=0, state_lock=threading.Lock(), target_hwnd=123,
            capture_config=dict(current_page=1, end_page=2, x=0, y=0, w=10,
                                h=10, capture_delay=0, page_delay=0,
                                prefix="page_", out="synthetic", page_key="Right"),
            wait_until_resumed=Mock(return_value=True),
            wait_interruptible=Mock(return_value="ok"),
            resolve_region_values=Mock(return_value=(0, 0, 10, 10)),
            is_target_active=Mock(return_value=True), activate_target=Mock(return_value=True),
            finish_with_error=Mock(), finish_capture=Mock(),
            update_after_capture=Mock(), set_current_page=Mock(),
            root=SimpleNamespace(after=lambda _delay, callback, *args: callback(*args)),
        )

    def run_worker(self):
        self.ns["capture_worker"](self.app)

    def test_missing_target_refuses_capture(self):
        self.app.target_hwnd = 0
        self.run_worker()
        self.ns["save_region_png"].assert_not_called()
        self.ns["send_page_key"].assert_not_called()
        self.app.finish_with_error.assert_called_once()

    def test_foreground_lost_before_capture_refuses(self):
        self.app.is_target_active.return_value = False
        self.run_worker()
        self.ns["save_region_png"].assert_not_called()
        self.ns["send_page_key"].assert_not_called()
        self.app.finish_with_error.assert_called_once()

    def test_activation_failure_refuses_key_and_page_increment(self):
        self.app.is_target_active.side_effect = [True, False, True, True]
        self.app.activate_target.return_value = False
        self.run_worker()
        self.ns["save_region_png"].assert_called_once()
        self.ns["send_page_key"].assert_not_called()
        self.assertEqual(self.app.capture_config["current_page"], 1)
        self.app.finish_with_error.assert_called_once()

    def test_activation_success_but_target_lost_refuses_key(self):
        self.app.is_target_active.side_effect = [True, False, False]
        self.run_worker()
        self.ns["send_page_key"].assert_not_called()
        self.assertEqual(self.app.capture_config["current_page"], 1)
        self.app.finish_with_error.assert_called_once()

    def test_target_restored_preserves_sequence(self):
        self.app.is_target_active.side_effect = [True, False, True, True]
        self.run_worker()
        self.ns["save_region_png"].assert_has_calls([
            unittest.mock.call(Path("synthetic.png"), 0, 0, 10, 10,
                               sct=unittest.mock.ANY, compress_level=1),
            unittest.mock.call(Path("synthetic.png"), 0, 0, 10, 10,
                               sct=unittest.mock.ANY, compress_level=1),
        ])
        self.ns["send_page_key"].assert_called_once_with("Right")
        self.app.activate_target.assert_called_once_with(123)
        self.app.finish_with_error.assert_not_called()
        self.app.finish_capture.assert_called_once()

    def test_stop_during_activation_refuses_key(self):
        self.app.is_target_active.side_effect = [True, False, True, True]
        def activate(_hwnd):
            self.app.stop_event.set()
            return True
        self.app.activate_target.side_effect = activate
        self.run_worker()
        self.ns["send_page_key"].assert_not_called()
        self.assertEqual(self.app.capture_config["current_page"], 1)
        self.app.finish_with_error.assert_not_called()
        self.app.finish_capture.assert_called_once()

    def test_pause_during_activation_refuses_key(self):
        self.app.is_target_active.side_effect = [True, False, True, True]
        self.app.wait_until_resumed.side_effect = [True, False]
        def activate(_hwnd):
            self.app.pause_event.set()
            self.app.pause_generation += 1
            return True
        self.app.activate_target.side_effect = activate
        self.run_worker()
        self.ns["send_page_key"].assert_not_called()
        self.assertEqual(self.app.capture_config["current_page"], 1)
        self.app.finish_with_error.assert_not_called()
        self.app.finish_capture.assert_called_once()

    def test_cancel_before_capture(self):
        for reason in ("stop", "pause", "generation"):
            with self.subTest(reason=reason):
                self.setUp()
                self.app.wait_until_resumed.side_effect = [True, False]
                def build(*args, **kwargs):
                    if reason == "stop":
                        self.app.stop_event.set()
                    elif reason == "pause":
                        self.app.pause_event.set()
                    else:
                        self.app.pause_generation += 1
                    return Path("synthetic.png")
                self.ns["build_sequence_output_path"].side_effect = build
                self.run_worker()
                self.ns["save_region_png"].assert_not_called()
                self.ns["send_page_key"].assert_not_called()
                self.app.finish_with_error.assert_not_called()
                self.app.finish_capture.assert_called_once()

    def test_cancel_before_activation(self):
        for reason in ("stop", "pause", "generation"):
            with self.subTest(reason=reason):
                self.setUp()
                self.app.wait_until_resumed.side_effect = [True, False]
                self.app.is_target_active.side_effect = [True, False, True, True]
                def wait(*args):
                    if reason == "stop":
                        self.app.stop_event.set()
                    elif reason == "pause":
                        self.app.pause_event.set()
                    else:
                        self.app.pause_generation += 1
                    return "ok"
                self.app.wait_interruptible.side_effect = wait
                self.run_worker()
                self.app.activate_target.assert_not_called()
                self.ns["send_page_key"].assert_not_called()
                self.app.finish_with_error.assert_not_called()
                self.app.finish_capture.assert_called_once()

    def test_resume_requires_active_target(self):
        for active, activation, expected in (([False, True], True, True),
                                              ([False, True], False, False),
                                              ([False, False], True, False)):
            with self.subTest(active=active, activation=activation):
                self.setUp()
                app = self.app
                app.running = app.paused = True
                app.pause_event.set()
                app.is_target_active.side_effect = active
                app.activate_target.return_value = activation
                for key, value in dict(current_page="2", end_page="4", region_x="0",
                                       region_y="0", region_w="10", region_h="10",
                                       relative_to_window=False, region_input_mode="corners",
                                       capture_delay="0", page_delay="0", prefix="page_",
                                       filename_digits="4", filename_start="1",
                                       overwrite_existing=False, filename_suffix="_copy",
                                       page_key="Right", output_dir="synthetic").items():
                    setattr(app, key, SimpleNamespace(get=lambda v=value: v))
                app.pause_button = Mock()
                app.status = Mock()
                app.save_settings = Mock()
                before = dict(app.capture_config)
                self.ns["toggle_pause"](app)
                self.assertEqual(app.paused, not expected)
                self.assertEqual(app.pause_event.is_set(), not expected)
                self.assertEqual(app.pause_generation, int(expected))
                if expected:
                    self.assertEqual(app.capture_config["current_page"], 2)
                    app.save_settings.assert_called_once()
                    self.ns["messagebox"].showerror.assert_not_called()
                else:
                    self.assertEqual(app.capture_config, before)
                    app.save_settings.assert_not_called()
                    self.ns["messagebox"].showerror.assert_called_once()

    def test_final_page_does_not_send_key(self):
        self.app.capture_config["end_page"] = 1
        self.run_worker()
        self.ns["save_region_png"].assert_called_once()
        self.ns["send_page_key"].assert_not_called()
        self.app.finish_capture.assert_called_once()


if __name__ == "__main__":
    unittest.main()
