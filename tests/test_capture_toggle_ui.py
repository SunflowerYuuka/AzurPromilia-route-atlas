"""Headless tests for capture mode, the picker toggle and picker geometry."""
import _tkinter
import unittest
from unittest.mock import Mock, call, patch

_ORIGINAL_CREATE = None
_MISSING = object()          # 区分「没有传 settings」与「显式传 None」


def _forbidden_create(*args, **kwargs):
    raise AssertionError('these tests must never start a Tk interpreter')


def setUpModule():
    global _ORIGINAL_CREATE
    _ORIGINAL_CREATE = _tkinter.create
    _tkinter.create = _forbidden_create


def tearDownModule():
    _tkinter.create = _ORIGINAL_CREATE


from capture_target import (FIXED, FOREGROUND_COMPAT, CaptureState,
                            capture_button_text, capture_state)  # noqa: E402
from headless_fixtures import PickerCase  # noqa: E402

import app  # noqa: E402
import overlay  # noqa: E402
import susu_ui  # noqa: E402


class _PickerGeometryCases(PickerCase):
    """Task 2 baseline geometry cases; mixin so the class is collected once."""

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


class CaptureStateCases(unittest.TestCase):
    def test_default_preference_is_fixed_unlocked(self):
        state = capture_state({})
        self.assertEqual(state, CaptureState(FIXED, False, ''))
        self.assertEqual(capture_button_text(state), '取景：固定窗口（点击切换）')

    def test_foreground_preference_has_the_matching_label(self):
        state = capture_state({'capture_mode': FOREGROUND_COMPAT})
        self.assertEqual(state, CaptureState(FOREGROUND_COMPAT, False, ''))
        self.assertEqual(capture_button_text(state), '取景：前台兼容（点击切换）')

    def test_rare_kibo_locks_effective_mode_but_preserves_saved_preference(self):
        settings = {'capture_mode': FIXED, 'rare_kibo_enabled': True}
        state = capture_state(settings)
        self.assertEqual(state.mode, FOREGROUND_COMPAT)
        self.assertTrue(state.locked)
        self.assertTrue(state.reason)
        self.assertEqual(settings['capture_mode'], FIXED)
        self.assertEqual(capture_button_text(state), '取景：前台兼容 · 已锁定')

    def test_invalid_preferences_and_non_mapping_values_fall_back_to_fixed(self):
        for settings in ({'capture_mode': 'foreground'}, {'capture_mode': 'bogus'},
                         {'capture_mode': None}, None, [], 'bad'):
            with self.subTest(settings=settings):
                state = capture_state(settings)
                self.assertEqual(state, CaptureState(FIXED, False, ''))


class _DummyWidget:
    def __init__(self):
        self.options = {}
        self.state_calls = []
        self.grid_remove = Mock()
        self.grid = Mock()

    def configure(self, **options):
        self.options.update(options)

    def state(self, states):
        self.state_calls.append(states)


class PickerCaptureToggleCases(unittest.TestCase):
    def make_picker(self, capture, toggle=None):
        from susu_ui import _Picker
        picker = _Picker.__new__(_Picker)
        picker.capture = capture
        picker.on_capture_toggle = toggle
        picker.capture_button = _DummyWidget()
        picker.capture_mode_label = _DummyWidget()
        picker.capture_reason_label = _DummyWidget()
        picker.capture_reason_text = ''
        return picker

    def test_locked_toggle_returns_without_invoking_callback(self):
        callback = Mock()
        picker = self.make_picker(
            lambda: CaptureState(FOREGROUND_COMPAT, True, '受稀有奇波提醒锁定'), callback)
        picker._toggle_capture()
        callback.assert_not_called()
        self.assertEqual(picker.capture_button.state_calls[-1], ['disabled'])

    def test_unlocked_toggle_invokes_callback_once_and_refreshes_returned_state(self):
        from susu_ui import _Picker
        callback = Mock(return_value=CaptureState(FOREGROUND_COMPAT, False, ''))
        picker = self.make_picker(lambda: CaptureState(FIXED, False, ''), callback)
        with patch.object(_Picker, 'refresh_capture', autospec=True) as refresh:
            picker._toggle_capture()
        callback.assert_called_once_with()
        refresh.assert_called_once_with(picker, callback.return_value)

    def test_refresh_hides_empty_reason_and_shows_nonempty_reason(self):
        from susu_ui import _Picker
        picker = self.make_picker(lambda: CaptureState(FIXED, False, ''))
        _Picker.refresh_capture(picker)
        picker.capture_reason_label.grid_remove.assert_called_once_with()
        self.assertEqual(picker.capture_mode_label.options['text'], '取景模式：固定窗口')
        picker.capture = lambda: CaptureState(FOREGROUND_COMPAT, True, '已锁定说明')
        _Picker.refresh_capture(picker)
        self.assertEqual(picker.capture_reason_text, '已锁定说明')
        self.assertEqual(picker.capture_reason_label.options['text'], '已锁定说明')


class _CaptureToggleCases(PickerCase):
    """Task 6 控件契约：真实 `_Picker` 构造路径上的取景按钮/状态区/图例。

    与 `PickerCaptureToggleCases` 的区别是这里不手搓替身：用例一律走
    `PickerCase.build_picker(...)`，由真实 `choose_points`/`_Picker.__init__`
    建出控件，因此「构造时就已按状态建好」「回调-less 时根本不建」这两类
    契约只能在此验证。全部控件是假实例，不创建 Tk。
    """

    def test_picker_without_capture_callback_creates_no_capture_controls(self):
        picker = self.build_picker()            # 两个回调都不传
        assert getattr(picker, 'capture_button', None) is None
        assert getattr(picker, 'capture_mode_label', None) is None
        assert getattr(picker, 'capture_reason_label', None) is None
        assert picker.capture_reason_text == ''
        # 没有控件时刷新/点击都必须是空操作，而不是 AttributeError。
        picker.refresh_capture()
        picker._toggle_capture()

    def test_capture_only_picker_shows_state_and_ignores_clicks(self):
        picker = self.build_picker(
            capture=lambda: CaptureState(FOREGROUND_COMPAT, False, ''))
        # 只给读数回调：按钮仍按状态建出（点击因无 toggle 而按锁定处理）。
        assert picker.capture_button is not None
        assert picker.on_capture_toggle is None
        assert picker.capture_button.configure.call_args.kwargs['text'] == \
               '取景：前台兼容（点击切换）'
        assert picker.capture_mode_label.configure.call_args.kwargs['text'] == \
               '取景模式：前台兼容'
        mode_paints = picker.capture_mode_label.configure.call_count
        picker._toggle_capture()
        # 点击确实重画了一次（不是空转），但文案与状态区都还是同一个读数：
        # 没有 toggle 回调就不得假装切换成功。
        assert picker.capture_mode_label.configure.call_count == mode_paints + 1
        assert picker.capture_button.configure.call_args.kwargs['text'] == \
               '取景：前台兼容（点击切换）'
        assert picker.capture_mode_label.configure.call_args.kwargs['text'] == \
               '取景模式：前台兼容'
        picker.capture_button.state.assert_called_with(['!disabled'])

    def test_unlocked_toggle_on_a_constructed_picker_paints_the_returned_state(self):
        fresh = CaptureState(FOREGROUND_COMPAT, False, '')
        toggle = Mock(return_value=fresh)
        picker = self.build_picker(capture=lambda: CaptureState(FIXED, False, ''),
                                   on_capture_toggle=toggle)
        assert picker.capture_button.configure.call_args.kwargs['text'] == \
               '取景：固定窗口（点击切换）'
        picker._toggle_capture()
        toggle.assert_called_once_with()
        assert picker.capture_button.configure.call_args.kwargs['text'] == \
               '取景：前台兼容（点击切换）'
        assert picker.capture_mode_label.configure.call_args.kwargs['text'] == \
               '取景模式：前台兼容'
        picker.capture_button.state.assert_called_with(['!disabled'])

    def test_locked_picker_is_disabled_from_construction(self):
        toggle = Mock()
        picker = self.build_picker(
            capture=lambda: CaptureState(FOREGROUND_COMPAT, True, '稀有奇波提醒开启时使用前台兼容'),
            on_capture_toggle=toggle)
        # 构造即锁定：禁用必须在 __init__ 里发生，不能只等外部 refresh。
        assert picker.capture_button.state.call_args_list == [call(['disabled'])]
        assert picker.capture_button.configure.call_args.kwargs['text'] == \
               '取景：前台兼容 · 已锁定'
        assert picker.capture_reason_text == '稀有奇波提醒开启时使用前台兼容'
        assert picker.capture_reason_label.configure.call_args.kwargs['text'] == \
               '稀有奇波提醒开启时使用前台兼容'
        # 有理由时 refresh 必须把标签重新 grid 出来（构造时先 grid_remove 过一次）。
        assert picker.capture_reason_label.grid_remove.call_args_list == [call()]
        assert picker.capture_reason_label.grid.call_args == call()
        picker._toggle_capture()
        toggle.assert_not_called()
        # 点击后仍锁定：没有把解锁文案画上去。
        assert picker.capture_button.configure.call_args.kwargs['text'] == \
               '取景：前台兼容 · 已锁定'

    def test_picker_refreshes_capture_on_deiconify(self):
        picker = self.build_picker(
            capture=Mock(return_value=CaptureState(FIXED, False, '')))
        picker.refresh_capture = Mock()
        with patch.object(susu_ui.tk.Toplevel, 'deiconify', return_value=None) as shown:
            picker.deiconify()
        shown.assert_called_once_with()       # 先真正显示窗口，再刷新取景
        picker.refresh_capture.assert_called_once_with()

    def test_theme_switch_repaints_capture_without_changing_the_mode(self):
        toggle = Mock()
        picker = self.build_picker(capture=lambda: CaptureState(FIXED, False, ''),
                                   on_capture_toggle=toggle)
        picker.refresh_capture = Mock()
        # 按 widget 取回调：manager.bind 还会为 root/hub 登记，索引 [-1] 不可靠。
        callback = self.theme_callback_for(picker)
        callback(Mock(paper='#101820'))
        susu_ui.tk.Toplevel.configure.assert_called_once_with(background='#101820')
        picker.refresh_capture.assert_called_once_with()
        toggle.assert_not_called()            # 主题切换不得翻转取景偏好
        assert capture_state({'capture_mode': FIXED}).mode == FIXED

    def test_theme_switch_keeps_the_rendered_capture_mode(self):
        picker = self.build_picker(capture=lambda: CaptureState(FIXED, False, ''))
        callback = self.theme_callback_for(picker)
        callback(Mock(paper='#101820'))
        # 重画后状态区仍是构造时的读数，而不是被主题回调改写成别的模式。
        assert picker.capture_mode_label.configure.call_args.kwargs['text'] == \
               '取景模式：固定窗口'

    def test_height_guard_hides_the_two_legend_rows(self):
        guarded = self.build_picker(screen=(1280, 720))
        assert guarded.height_guard is True
        guarded.legend_high.grid_remove.assert_called_once_with()
        guarded.legend_hint.grid_remove.assert_called_once_with()
        # 隐藏的是 grid 管理的行：容器本身仍以 pack 挂在 map_panel 上。
        assert guarded.legend_hint.master is guarded.legend_frame
        assert guarded.legend_frame.grid.call_args is None

    def test_tall_picker_keeps_both_legend_rows(self):
        tall = self.build_picker(screen=(1920, 1080))
        assert tall.height_guard is False
        tall.legend_high.grid_remove.assert_not_called()
        tall.legend_hint.grid_remove.assert_not_called()
        # 容器用 pack，行用 grid：与 map_panel 的 pack 布局共存且可 grid_remove。
        assert tall.legend_frame.grid.call_args is None
        assert tall.legend_frame.pack.call_args.kwargs == {'fill': 'x', 'pady': (0, 4)}
        assert tall.legend_hint.grid.call_args.kwargs['row'] == 0
        assert tall.legend_high.grid.call_args.kwargs['row'] == 1


class CaptureToggleUI(_CaptureToggleCases, unittest.TestCase):
    pass


class RefreshCaptureControlsCases(unittest.TestCase):
    """`App._refresh_capture_controls()` 的两处 getattr 守卫与状态等价性。

    夹具是裸 `App.__new__`：只补方法真正读取的字段（`settings` 与两个守卫），
    因此「偷偷调用 build() 才创建的属性」会以 `AttributeError` 立即暴露——
    这正是 headless 替身成立的前提。
    """

    def make_planner(self, *, settings=_MISSING):
        import app
        planner = app.App.__new__(app.App)
        if settings is not _MISSING:
            planner.settings = settings
        return planner

    def make_picker(self):
        return Mock()

    def test_missing_legacy_button_is_skipped_not_raised(self):
        picker = self.make_picker()
        planner = self.make_planner(settings={'capture_mode': FIXED, 'rare_kibo_enabled': False})
        planner.home = picker
        assert getattr(planner, 'capture_button', None) is None
        planner._refresh_capture_controls()          # 不得抛 AttributeError
        picker.refresh_capture.assert_called_once_with()

    def test_only_guards_and_settings_are_read(self):
        # 无 root / hub / nav / capture_button：方法只依赖 settings 与两处守卫。
        picker = self.make_picker()
        planner = self.make_planner()                # 连 settings 都没有
        planner.home = picker
        planner._refresh_capture_controls()
        picker.refresh_capture.assert_called_once_with()

    def test_legacy_button_is_updated_when_present(self):
        picker = self.make_picker()
        planner = self.make_planner(settings={'capture_mode': FIXED, 'rare_kibo_enabled': False})
        planner.home = picker
        planner.capture_button = Mock()
        planner._refresh_capture_controls()
        planner.capture_button.configure.assert_called_once_with(
            text='取景：固定窗口（点击切换）')
        planner.capture_button.state.assert_called_once_with(['!disabled'])
        picker.refresh_capture.assert_called_once_with()

    def test_missing_picker_still_updates_the_legacy_button(self):
        # home 为 None：Picker 已销毁；仍须刷新原规划器按钮且不抛 AttributeError。
        planner = self.make_planner(settings={'capture_mode': FOREGROUND_COMPAT})
        planner.home = None
        planner.capture_button = Mock()
        planner._refresh_capture_controls()
        planner.capture_button.configure.assert_called_once_with(
            text='取景：前台兼容（点击切换）')
        assert getattr(planner, 'home', None) is None

    def test_rare_kibo_lock_disables_both_surfaces(self):
        picker = self.make_picker()
        planner = self.make_planner(settings={'capture_mode': FIXED, 'rare_kibo_enabled': True})
        planner.home = picker
        planner.capture_button = Mock()
        planner._refresh_capture_controls()
        planner.capture_button.configure.assert_called_once_with(
            text='取景：前台兼容 · 已锁定')
        planner.capture_button.state.assert_called_once_with(['disabled'])
        picker.refresh_capture.assert_called_once_with()
        # 锁定不改写保存的偏好：App 不写 settings，Picker 自己的读数仍是同一锁。
        assert planner.settings['capture_mode'] == FIXED
        assert capture_state(planner.settings).locked is True

    def test_app_capture_state_agrees_with_the_overlay_decision(self):
        cases = ({}, {'capture_mode': FIXED}, {'capture_mode': FOREGROUND_COMPAT},
                 {'capture_mode': 'bogus'}, {'rare_kibo_enabled': True},
                 {'rare_kibo_enabled': True, 'capture_mode': FIXED}, None, [])
        for settings in cases:
            with self.subTest(settings=settings):
                planner = self.make_planner(settings=settings)
                state = planner._capture_state()
                self.assertEqual(state.mode, overlay.effective_capture_mode(settings))
                self.assertEqual(state, capture_state(settings))


class SearchCatalogCaptureWiring(unittest.TestCase):
    """Task 6 接线回归：`search_catalog()` 必须把取景读数与切换回调交给新 Picker。

    只跑真实方法体并截获 `choose_points`，不建 Tk、不建控件。夹具是裸
    `App.__new__`（与 `test_free_navigation` 同风格）：只补方法真正读取的字段，
    因此任何一处接线写错都会在 `AttributeError` 或断言上暴露，而不是被替身掩盖。
    """

    def make_planner(self, *, settings=None):
        planner = app.App.__new__(app.App)
        planner.root = Mock()
        planner.catalog = []                 # 空目录足够：用例不断言目录内容
        planner.home = None                  # 走「新建 Picker」分支
        planner.settings = {} if settings is None else settings
        planner.status = Mock()
        return planner

    def choose_kwargs(self, planner):
        """调用真实 `search_catalog()`，返回它交给 `choose_points` 的关键字。"""
        home = Mock()
        home.winfo_exists.return_value = True
        with patch.object(susu_ui, 'choose_points', return_value=home) as choose:
            planner.search_catalog()
        return choose.call_args.kwargs

    def test_search_catalog_injects_both_capture_callbacks(self):
        kwargs = self.choose_kwargs(self.make_planner())
        for name in ('capture', 'on_capture_toggle'):
            self.assertIn(name, kwargs)
            self.assertIsNotNone(kwargs[name])

    def test_injected_callbacks_point_to_the_app_methods(self):
        planner = self.make_planner()
        kwargs = self.choose_kwargs(planner)
        # 绑定方法断言 `__self__`/`__func__`：既不是别的对象的同名方法，
        # 也不是 `lambda: ...` 之类绕开 App 状态源的替身。
        self.assertIs(kwargs['capture'].__self__, planner)
        self.assertIs(kwargs['capture'].__func__, app.App._capture_state)
        self.assertIs(kwargs['on_capture_toggle'].__self__, planner)
        self.assertIs(kwargs['on_capture_toggle'].__func__, app.App.toggle_capture_mode)

    def test_injected_capture_callback_reads_the_planner_settings(self):
        planner = self.make_planner(settings={'capture_mode': FOREGROUND_COMPAT})
        capture = self.choose_kwargs(planner)['capture']
        self.assertEqual(capture(), CaptureState(FOREGROUND_COMPAT, False, ''))
        planner.settings['capture_mode'] = FIXED
        self.assertEqual(capture(), CaptureState(FIXED, False, ''))
        # 稀有奇波提醒通过同一条读数生效：Picker 不持有偏好副本。
        planner.settings['rare_kibo_enabled'] = True
        self.assertTrue(capture().locked)

    def test_injected_toggle_callback_writes_the_shared_settings(self):
        planner = self.make_planner()
        kwargs = self.choose_kwargs(planner)
        with patch.object(app.App, 'save_settings') as save:
            state = kwargs['on_capture_toggle']()
        self.assertEqual(planner.settings['capture_mode'], FOREGROUND_COMPAT)
        self.assertEqual(state, CaptureState(FOREGROUND_COMPAT, False, ''))
        save.assert_called_once_with()
        # 切换后 Picker 自己也要重画：走 `_refresh_capture_controls` 的 home 分支。
        planner.home.refresh_capture.assert_called_once_with()

    def test_on_home_is_preserved_alongside_the_new_callbacks(self):
        # Task 4 的基线不能被 Task 6 顶掉：关闭/Esc 仍回面板，旧回退参数仍在。
        planner = self.make_planner()
        kwargs = self.choose_kwargs(planner)
        self.assertEqual(kwargs['on_home'], planner.show_hub)
        self.assertEqual(kwargs['on_exit'], planner.close)
