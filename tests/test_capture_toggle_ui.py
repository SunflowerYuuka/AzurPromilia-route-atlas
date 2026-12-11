import unittest

from headless_fixtures import PickerCase, setUpModule, tearDownModule  # noqa: F401

import susu_ui


class _PickerGeometryCases(PickerCase):
    def test_picker_geometry_comes_from_the_shared_helper(self):
        picker = self.build_picker()          # 默认 screen=(1920, 1080)、fpixels=96
        assert susu_ui.tk.Toplevel.geometry.call_args.args == ('1060x700',)
        assert susu_ui.tk.Toplevel.minsize.call_args.args == (760, 570)
        assert picker.height_guard is False

    def test_picker_keeps_height_guard_from_metrics(self):
        picker = self.build_picker(screen=(1280, 720))
        assert susu_ui.tk.Toplevel.geometry.call_args.args == ('1060x600',)
        assert picker.height_guard is True


class PickerGeometry(_PickerGeometryCases, unittest.TestCase):
    pass