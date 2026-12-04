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
        if isinstance(node, ast.FunctionDef) and node.name == "capture_worker"
    ]
    assert len(methods) == 1
    fake_mss = MagicMock()
    fake_mss.MSS.return_value.__enter__.return_value = object()
    namespace = {
        "mss": fake_mss,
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
        self.app.is_target_active.side_effect = [True, False]
        def activate(_hwnd):
            self.app.stop_event.set()
            return True
        self.app.activate_target.side_effect = activate
        self.run_worker()
        self.ns["send_page_key"].assert_not_called()
        self.assertEqual(self.app.capture_config["current_page"], 1)

    def test_pause_during_activation_refuses_key(self):
        self.app.is_target_active.side_effect = [True, False]
        self.app.wait_until_resumed.side_effect = [True, False]
        def activate(_hwnd):
            self.app.pause_event.set()
            self.app.pause_generation += 1
            return True
        self.app.activate_target.side_effect = activate
        self.run_worker()
        self.ns["send_page_key"].assert_not_called()
        self.assertEqual(self.app.capture_config["current_page"], 1)

    def test_final_page_does_not_send_key(self):
        self.app.capture_config["end_page"] = 1
        self.run_worker()
        self.ns["save_region_png"].assert_called_once()
        self.ns["send_page_key"].assert_not_called()
        self.app.finish_capture.assert_called_once()


if __name__ == "__main__":
    unittest.main()
