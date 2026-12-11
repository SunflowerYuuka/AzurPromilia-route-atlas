import unittest

from headless_fixtures import PickerCase, setUpModule, tearDownModule  # noqa: F401

import susu_ui


class _PickerGeometryCases(PickerCase):
    def test_picker_geometry_comes_from_the_shared_helper(self):
        picker = self.build_picker()          # 默认 screen=(1920, 1080)、fpixels=96
        # 1060x700 由 geometry_for 得出，+430+190 是 1920x1080 下的默认居中偏移。
        assert susu_ui.tk.Toplevel.geometry.call_args.args == ('1060x700+430+190',)
        assert susu_ui.tk.Toplevel.minsize.call_args.args == (760, 570)
        assert picker.height_guard is False

    def test_picker_keeps_height_guard_from_metrics(self):
        picker = self.build_picker(screen=(1280, 720))
        assert susu_ui.tk.Toplevel.geometry.call_args.args == ('1060x600+110+60',)
        assert picker.height_guard is True

    def test_picker_clamped_geometry_still_gets_a_centred_offset(self):
        self.build_picker(screen=(1024, 768))
        # 4:3 屏幕把 1060x700 钳到 960x648，偏移仍按可用区居中：(1024-960)//2、(768-648)//2。
        assert susu_ui.tk.Toplevel.geometry.call_args.args == ('960x648+32+60',)


class PickerGeometry(_PickerGeometryCases, unittest.TestCase):
    pass
