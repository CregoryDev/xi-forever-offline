"""Simulate a display change between PLAY and the client launch after the world becomes ready."""
import ast
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

kit = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(kit))
import launcher_core as core


class LaunchDisplay(unittest.TestCase):
    def setUp(self):
        src = kit / "launcher_gui.pyw"
        app = next(n for n in ast.parse(src.read_text(encoding="utf-8-sig")).body
                   if isinstance(n, ast.ClassDef) and n.name == "App")
        method = next(n for n in app.body if isinstance(n, ast.FunctionDef) and n.name == "start_game")
        context = {"core": core}
        exec(compile(ast.Module([method], []), str(src), "exec"), context)
        self.start = context["start_game"]
        choices = core.graphics_choices(dict(window_mode=0, screen_w="", screen_h="", menu_w="", menu_h=""))
        self.app = SimpleNamespace(cfg={}, play_vana=Mock(return_value=False), native_client=False, ashita=True,
                                   launch_ashita=Mock(), graphics=core.display_graphics(choices, (3840, 2160)),
                                   play_display_choices=choices)

    def test_undock_during_world_load(self):
        with patch.object(core, "IS_LINUX", True), patch.object(core, "borderless_size", return_value=(1280, 800)) as size:
            self.start(self.app)
        size.assert_called_once_with((3840, 2160), fullscreen=True)
        self.assertEqual([self.app.graphics[k] for k in ("screen_w", "screen_h", "menu_w", "menu_h")], [1280, 800]*2)
        self.assertEqual(self.app.play_display_choices["screen_w"], "")
        self.app.launch_ashita.assert_called_once()

    def test_explicit_dimensions_are_never_replaced(self):
        self.app.play_display_choices = self.app.graphics.copy()
        with patch.object(core, "IS_LINUX", True), patch.object(core, "borderless_size") as size:
            self.start(self.app)
        size.assert_not_called()
        self.assertEqual(self.app.graphics["screen_w"], 3840)

    def test_borderless_with_independent_menu(self):
        self.app.play_display_choices.update(window_mode=3, menu_w=1024, menu_h=768)
        with patch.object(core, "IS_LINUX", True), patch.object(core, "borderless_size", return_value=(1280, 800)) as size:
            self.start(self.app)
        size.assert_called_once_with((3840, 2160), fullscreen=False)
        self.assertEqual(self.app.graphics["menu_w"], 1024)


if __name__ == "__main__":
    unittest.main()
