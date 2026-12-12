import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import pytest

from headless_fixtures import (AppCase, HubCase, RecordingWidget,  # noqa: F401
                               setUpModule, tearDownModule)

import launch_hub


def test_module_guard_replaces_the_tk_interpreter_factory():
    """The module guard must be installed for the whole run and refuse to create Tk."""
    import _tkinter

    import headless_fixtures

    assert _tkinter.create is headless_fixtures._forbidden_create
    with pytest.raises(AssertionError):
        _tkinter.create()


def test_hub_actions_are_fixed_four_plus_four_in_the_confirmed_order():
    actions = launch_hub.hub_actions(has_route=True)
    rows = launch_hub.hub_rows(actions)
    assert [a.id for a in rows['primary_row']] == [
        'susu_planner', 'legacy_planner', 'settings', 'exit']
    assert [a.label for a in rows['primary_row']] == [
        '素素地图·地图规划器', '自定义地图规划器', '设置', '退出']
    assert [a.id for a in rows['transfer_row']] == [
        'import_route', 'export_route', 'import_exploration', 'export_exploration']
    assert [a.label for a in rows['transfer_row']] == [
        '导入ZIP', '导出ZIP', '导入探索进度', '导出探索进度']
    assert all(len(rows[row]) == 4 for row in launch_hub.HUB_ROWS)


def test_export_route_is_the_only_conditional_action():
    actions = {a.id: a for a in launch_hub.hub_actions(has_route=False)}
    assert actions['export_route'].enabled is False
    assert all(a.enabled for key, a in actions.items() if key != 'export_route')


def test_every_action_stays_enabled_once_a_route_is_selected():
    assert all(action.enabled for action in launch_hub.hub_actions(has_route=True))


def test_hub_action_ids_are_unique_and_stay_inside_the_two_rows():
    ids = [action.id for action in launch_hub.HUB_ACTIONS]
    assert len(ids) == len(set(ids)) == 8
    assert {action.row for action in launch_hub.HUB_ACTIONS} == set(launch_hub.HUB_ROWS)


def test_hub_rows_refuses_an_action_from_an_unknown_row():
    stray = launch_hub.HubAction('stray', '野格', 'third_row')
    with pytest.raises(ValueError):
        launch_hub.hub_rows((stray,))


class _HubModelCases(HubCase):
    def test_buttons_live_in_two_fixed_row_containers_with_four_columns_each(self):
        hub, _ = self.build_hub()
        rows = launch_hub.hub_rows(launch_hub.hub_actions(has_route=True))
        assert len(hub.buttons) == 8
        assert hub.buttons_frame.master is hub
        for row_name in launch_hub.HUB_ROWS:
            container = getattr(hub, row_name)
            assert container.master is hub.buttons_frame
            for column, action in enumerate(rows[row_name]):
                button = hub.buttons[action.id]
                assert button.master is container
                assert button.grid.call_args.kwargs['column'] == column

    def test_hub_grids_only_its_inner_containers(self):
        hub, _ = self.build_hub()
        assert hub.buttons_frame.columnconfigure.call_count >= 1
        for row_name in launch_hub.HUB_ROWS:
            container = getattr(hub, row_name)
            assert container.columnconfigure.call_count == 4
        launch_hub.tk.Toplevel.rowconfigure.assert_not_called()
        launch_hub.tk.Toplevel.columnconfigure.assert_not_called()
        launch_hub.tk.Toplevel.grid_rowconfigure.assert_not_called()
        launch_hub.tk.Toplevel.grid_columnconfigure.assert_not_called()

    def test_hub_registers_with_the_theme_manager_at_construction(self):
        hub, _ = self.build_hub()
        assert any(bound is hub for bound, _ in self.theme_callbacks)
        assert callable(hub.refresh_theme)

    def test_theme_switch_updates_the_hub_without_rebuilding_buttons(self):
        hub, _ = self.build_hub()
        before = tuple(hub.buttons.values())
        self.theme_callback_for(hub)(Mock(paper='#123456'))
        hub.configure.assert_any_call(background='#123456')
        assert tuple(hub.buttons.values()) == before
        for button in before:
            button.grid_configure.assert_not_called()

    def test_compact_keeps_four_plus_four_and_never_moves_buttons(self):
        hub, _ = self.build_hub(compact=True)
        rows = launch_hub.hub_rows(launch_hub.hub_actions(has_route=True))
        for row_name in launch_hub.HUB_ROWS:
            assert len(rows[row_name]) == 4
            for action in rows[row_name]:
                assert hub.buttons[action.id].master is getattr(hub, row_name)
        for button in hub.buttons.values():
            for call in button.grid_configure.call_args_list:
                assert 'row' not in call.kwargs and 'column' not in call.kwargs

    def test_compact_relayout_only_tightens_padding(self):
        hub, _ = self.build_hub()
        self.glass.reset_mock()
        hub._relayout('compact')
        for action in launch_hub.HUB_ACTIONS:
            button = hub.buttons[action.id]
            assert button.grid_configure.call_args.kwargs['padx'][0] <= 6
            # 真实 ttk.Button 没有 -wraplength：compact 只收紧内边距，
            # 并用真实存在的 -width 请求逐字标签所需的字符格宽（不换行、不截断）。
            assert button.configure_calls[-2]['padding'] == (2, 3)
            assert button.configure_calls[-1]['width'] == launch_hub.label_cells(action.label)
        assert hub.footer_wraplength == 420
        assert hub.footer_status.configure_calls[-1]['wraplength'] == 420
        assert self.glass.add.call_count == 0          # 不重建、不重绘新表面

    def test_relayout_restores_regular_spacing_and_width(self):
        hub, _ = self.build_hub(compact=True)
        hub._relayout('regular')
        for action in launch_hub.HUB_ACTIONS:
            button = hub.buttons[action.id]
            assert button.grid_configure.call_args.kwargs['padx'] == (8, 8)
            assert button.configure_calls[-2]['padding'] == (8, 6)
            assert button.configure_calls[-1]['width'] == 0     # 0 = 自然宽度，不换行
        assert hub.footer_wraplength == 0
        assert hub.footer_status.configure_calls[-1]['wraplength'] == 0
        assert [hub.buttons[action.id].options['text'] for action in launch_hub.HUB_ACTIONS] == [
            action.label for action in launch_hub.HUB_ACTIONS]

    def test_unknown_breakpoint_falls_back_to_regular_spacing(self):
        hub, _ = self.build_hub(compact=True)
        hub._relayout('narrow')                        # 规格取消的旧档位
        assert hub._breakpoint == 'regular'
        assert hub.footer_wraplength == 0
        for button in hub.buttons.values():
            assert button.configure_calls[-1]['width'] == 0

    def test_compact_labels_stay_verbatim_so_wrapping_never_truncates(self):
        hub, _ = self.build_hub(compact=True)
        for action in launch_hub.HUB_ACTIONS:
            assert hub.buttons[action.id].options['text'] == action.label


    def test_hub_invokes_exactly_one_callback_per_action(self):
        hub, calls = self.build_hub()
        hub._invoke('settings')
        assert calls == ['settings']
        hub._invoke('exit')
        assert calls == ['settings', 'exit']

    def test_callbacks_are_invoked_without_arguments(self):
        hub, _ = self.build_hub()
        recorder = Mock()
        hub.callbacks['settings'] = recorder
        hub._invoke('settings')
        recorder.assert_called_once_with()

    def test_export_route_button_state_follows_the_route(self):
        hub, _ = self.build_hub(has_route=False)
        assert hub.buttons['export_route'].state.call_args.args == (['disabled'],)
        for action_id, button in hub.buttons.items():
            if action_id != 'export_route':
                assert button.state.call_args.args == (['!disabled'],)
        self.state['has_route'] = True
        hub.refresh()
        assert hub.buttons['export_route'].state.call_args.args == (['!disabled'],)

    def test_footer_refresh_shows_route_name_or_the_shared_no_route_text(self):
        hub, _ = self.build_hub(has_route=False)
        assert hub.footer_text.startswith(launch_hub.NO_ROUTE_FOOTER)
        self.state['has_route'] = True
        self.state['route_name'] = '山谷采集练习'
        hub.refresh()
        assert hub.footer_text.startswith('山谷采集练习')

    def test_footer_shows_only_the_injected_version(self):
        hub, _ = self.build_hub()
        assert 'v1.0.0' in hub.footer_text
        for forbidden in ('0.2.6', 'errors-v026', '#'):
            assert forbidden not in hub.footer_text
        assert 'v1.0.0' not in hub.subtitle_text

    def test_launch_hub_source_does_not_import_the_version_module(self):
        import ast

        source = Path(launch_hub.__file__).read_text(encoding='utf-8')
        imported = set()
        for node in ast.walk(ast.parse(source)):
            if isinstance(node, ast.Import):
                imported.update(alias.name.split('.')[0] for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module:
                imported.add(node.module.split('.')[0])
        assert 'tracking_diagnostics' not in imported
        assert 'app' not in imported                   # 面板不反向依赖 App
        assert 'v1.0.0' not in source                  # 版本只来自注入参数
        assert '0.2.6' not in source

    def test_footer_notice_link_opens_the_published_notice(self):
        hub, _ = self.build_hub()
        with patch.object(launch_hub.webbrowser, 'open') as opener:
            hub._open_notice()
        opener.assert_called_once_with(
            'https://github.com/SunflowerYuuka/AzurPromilia-route-atlas'
            '/blob/main/assets/susu/NOTICE.md')

    def test_footer_keeps_a_clickable_notice_link(self):
        hub, _ = self.build_hub()
        assert hub.notice_link.options['text'] == '素材来源与许可说明'
        with patch.object(launch_hub.webbrowser, 'open') as opener:
            hub.notice_link.options['command']()
        opener.assert_called_once()

    def test_hub_close_and_escape_call_exit_once(self):
        hub, calls = self.build_hub()
        hub._close()
        hub._escape()
        assert calls == ['exit', 'exit']

    def test_hub_binds_the_window_close_protocol_to_close(self):
        hub, _ = self.build_hub()
        hub.protocol.assert_called_once_with('WM_DELETE_WINDOW', hub._close)

    def test_default_focus_goes_to_the_first_planner_button(self):
        hub, _ = self.build_hub()
        hub.buttons['susu_planner'].focus_set.assert_called_once_with()

    def test_hub_callback_failure_keeps_the_panel_open_and_reports(self):
        hub, _ = self.build_hub(failing={'settings'})
        with patch.object(launch_hub.error_log, 'show_error') as show:
            hub._invoke('settings')
        show.assert_called_once()
        assert show.call_args.args[1] == 'app.hub'
        assert show.call_args.kwargs['title'] == '启动面板操作失败'
        hub.destroy.assert_not_called()

    def test_height_guard_hides_the_subtitle(self):
        guarded, _ = self.build_hub(height_guard=True)
        assert guarded.subtitle_visible is False
        plain, _ = self.build_hub(height_guard=False)
        assert plain.subtitle_visible is True


class _WidthRejectingButton(RecordingWidget):
    """真实 `ttk.Button` 语义的替身：接受 `padding`，拒绝 `-width`。

    `ttk.Button` 没有 `-wraplength`；某些样式/主题同样可能拒绝 `-width`，
    这时 `TclError` 不能连带丢掉 compact 的内边距收紧。
    """

    def configure(self, **options):
        if 'width' in options:
            raise launch_hub.tk.TclError('unknown option "-width"')
        return super().configure(**options)


class _HubReviewFixCases(HubCase):
    """独立审查四项修复的行为用例：换行回退、面板自身高度保护、DPI 间距。"""

    # ---- 发现 1：ttk.Button 无 -wraplength，compact 用真实 -width 求完整可见 ----
    def test_compact_button_width_requests_the_verbatim_label_cells(self):
        hub, _ = self.build_hub(compact=True)
        for action in launch_hub.HUB_ACTIONS:
            button = hub.buttons[action.id]
            assert button.options['text'] == action.label        # 文本逐字未动
            assert '\n' not in button.options['text']            # 绝不插入换行
            widths = [c['width'] for c in button.configure_calls if 'width' in c]
            assert widths[-1] == launch_hub.label_cells(action.label)

    def test_regular_and_wide_leave_button_width_natural(self):
        for compact in (False, True):
            hub, _ = self.build_hub(compact=compact)
            if compact:
                hub._relayout('regular')
            for button in hub.buttons.values():
                widths = [c['width'] for c in button.configure_calls if 'width' in c]
                assert widths[-1] == 0

    def test_buttons_never_receive_wraplength(self):
        """`wraplength` 只属于 label 类控件；按钮收到它会在真实 Tk 抛 TclError。"""
        hub, _ = self.build_hub(compact=True)
        for button in hub.buttons.values():
            for options in button.configure_calls:
                assert 'wraplength' not in options
        assert not hasattr(hub, 'wraplength')

    def test_label_cells_counts_wide_and_narrow_glyphs(self):
        assert launch_hub.label_cells('设置') == 4                # 两个全宽字 = 4 格
        assert launch_hub.label_cells('导入ZIP') == 7             # 4 全宽 + 3 半宽
        assert launch_hub.label_cells('') == 0

    def test_width_tclerror_fallback_keeps_padding_applied(self):
        """构造期与重排都必须保留 padding，即使控件拒绝 -width。"""
        hub, _ = self.build_hub(compact=True, button_base=_WidthRejectingButton)
        for action in launch_hub.HUB_ACTIONS:
            button = hub.buttons[action.id]
            # 构造期：padding 已配置，width 被拒绝但没有把 padding 一起丢掉
            assert {'padding': (2, 3)} in button.configure_calls
            assert all('width' not in options for options in button.configure_calls)
        hub._relayout('regular')
        for action in launch_hub.HUB_ACTIONS:
            button = hub.buttons[action.id]
            assert {'padding': (8, 6)} in button.configure_calls
            assert button.grid_configure.call_args.kwargs['padx'] == (8, 8)
        # 面板仍然完整可用：八个按钮、逐字标签、页脚照常
        assert len(hub.buttons) == 8
        assert [hub.buttons[a.id].options['text'] for a in launch_hub.HUB_ACTIONS] == [
            a.label for a in launch_hub.HUB_ACTIONS]

    # ---- 发现 2：高度保护来自面板自己的 980x560 放置结果 ----
    def test_height_guard_follows_the_hubs_own_placed_height(self):
        guarded, _ = self.build_hub(height_guard=True)      # 590 逻辑高 < 620
        assert guarded.height_guard is True
        assert guarded.subtitle_visible is False
        assert guarded.subtitle.grid.call_count == 0
        plain, _ = self.build_hub(height_guard=False)       # 700 逻辑高 >= 620
        assert plain.height_guard is False
        assert plain.subtitle_visible is True
        assert plain.subtitle.grid.call_count == 1

    def test_hub_reads_the_replaced_metrics_flag_not_a_local_predicate(self):
        """`_place()` 用共享纯函数替换 `height_guard`，面板只读该字段。"""
        from layout_metrics import height_guard_for

        for guarded in (True, False):
            hub, _ = self.build_hub(height_guard=guarded)
            assert hub.metrics.height_guard is height_guard_for(
                hub.metrics.window[1], hub.metrics.scale)
            assert hub.height_guard is hub.metrics.height_guard

    def test_height_guard_ignores_the_planner_metrics_flag(self):
        """planner metrics 为真、面板自身够高 → 副标题必须仍然可见。"""
        hub, _ = self.build_hub(height_guard=False, planner_height_guard=True)
        # 注入的 planner 标记被 `_place()` 按面板自身放置结果替换，面板不读它。
        assert hub.metrics.height_guard is False
        assert hub.height_guard is False
        assert hub.subtitle_visible is True
        assert hub.subtitle.grid.call_count == 1
        assert hub.subtitle_text == launch_hub.SUBTITLE

    def test_height_guard_uses_the_placed_window_not_the_screen(self):
        """同一块屏幕也可能放下 980x560；用 800x600 屏幕验证按实际高度取阈值。"""
        tiny, _ = self.build_hub(screen=(800, 600))
        assert tiny.metrics.window[1] <= 480                 # 480 / 1.0 < 620
        assert tiny.height_guard is True
        assert tiny.subtitle_visible is False

    def test_1080p_hub_places_1056x594_and_guards(self):
        """1920x1080：980x560 预设按 55% 屏高放大到 1056x594 → 594 < 620 → 受保护。"""
        from layout_metrics import height_guard_for

        hub, _ = self.build_hub(screen=(1920, 1080))
        assert hub.metrics.window == (1056, 594)
        assert hub.metrics.minimum == (720, 480)
        assert hub.height_guard is True
        assert hub.metrics.height_guard is True
        assert hub.metrics.height_guard is height_guard_for(
            hub.metrics.window[1], hub.metrics.scale)      # 共享模块规则，非本地判定
        assert hub.subtitle_visible is False
        assert hub.subtitle.grid.call_count == 0
        assert launch_hub.tk.Toplevel.geometry.call_args.args == ('1056x594+432+243',)
        assert launch_hub.tk.Toplevel.minsize.call_args.args == (720, 480)

    def test_1024x768_hub_places_960x560_and_guards(self):
        """1024x768：面板放到 960x560 → 560 < 620 → 同样受保护。"""
        from layout_metrics import height_guard_for

        hub, _ = self.build_hub(screen=(1024, 768))
        assert hub.metrics.window == (960, 560)
        assert hub.metrics.minimum == (720, 480)
        assert hub.height_guard is True
        assert hub.metrics.height_guard is True
        assert hub.metrics.height_guard is height_guard_for(
            hub.metrics.window[1], hub.metrics.scale)      # 同一共享模块规则
        assert hub.subtitle_visible is False
        assert hub.subtitle.grid.call_count == 0
        assert launch_hub.tk.Toplevel.geometry.call_args.args == ('960x560+32+104',)
        assert launch_hub.tk.Toplevel.minsize.call_args.args == (720, 480)

    def test_launch_hub_does_not_duplicate_the_height_threshold(self):
        """阈值只在 `layout_metrics` 里定义一次；面板源码不出现 620。"""
        source = Path(launch_hub.__file__).read_text(encoding='utf-8')
        assert '620' not in source
        assert 'height_guard_for' in source

    # ---- 发现 3：固定像素必须随 metrics.scale 缩放 ----
    def test_spacing_scales_with_metrics_with_half_up_rounding(self):
        from layout_metrics import round_half_up

        hub, _ = self.build_hub(scale=1.5)
        assert hub.metrics.scale == 1.5
        breakpoint = hub._breakpoint
        pad = round_half_up(launch_hub.PADDING[breakpoint] * 1.5)
        button_pad = tuple(round_half_up(value * 1.5)
                           for value in launch_hub.BUTTON_PADDING[breakpoint])
        for button in hub.buttons.values():
            assert button.grid.call_args.kwargs['padx'] == (pad, pad)
            assert button.grid.call_args.kwargs['pady'] == (pad, pad)
            paddings = [c['padding'] for c in button.configure_calls if 'padding' in c]
            assert paddings[-1] == button_pad
        assert hub.footer_wraplength == round_half_up(
            launch_hub.FOOTER_WRAPLENGTH[breakpoint] * 1.5)

    def test_scaled_spacing_keeps_the_compact_ratio(self):
        compact, _ = self.build_hub(scale=1.0)
        compact._relayout('compact')
        regular, _ = self.build_hub(scale=1.0)
        regular._relayout('regular')
        for action in launch_hub.HUB_ACTIONS:
            tight = compact.buttons[action.id].grid_configure.call_args.kwargs['padx']
            loose = regular.buttons[action.id].grid_configure.call_args.kwargs['padx']
            assert tight[0] < loose[0]                       # compact 仍更紧
        assert compact.footer_wraplength < 10 ** 4


class HubModel(_HubModelCases, unittest.TestCase):
    pass


class HubReviewFix(_HubReviewFixCases, unittest.TestCase):
    pass


class _AppFixtureCases(AppCase):
    """发现 4：`AppCase.init_app` 的默认 root 必须有数值屏幕尺寸/DPI。"""

    def test_init_app_default_root_supplies_numeric_screen_metrics(self):
        planner = self.init_app()        # 不传 root，走默认替身
        assert planner.root.winfo_screenwidth() == 1920
        assert planner.root.winfo_screenheight() == 1080
        assert planner.root.winfo_fpixels('1i') == 96
        # App.__init__ 真的把这组数值送进了 layout_metrics
        assert planner.metrics.window == (1160, 750)
        assert planner.metrics.minimum == (860, 580)
        assert planner.metrics.scale == 1.0
        assert planner.metrics.breakpoint == 'regular'
        assert planner.metrics.height_guard is False
        planner.root.protocol.assert_called_once_with(
            'WM_DELETE_WINDOW', planner.close)

    def test_screen_root_can_vary_size_and_dpi(self):
        root = self.screen_root(screen=(1024, 768), fpixels=144)
        planner = self.init_app(root=root)
        assert planner.metrics.scale == 1.5          # 144 / 96
        assert planner.metrics.breakpoint == 'compact'
        assert planner.metrics.window == (960, 648)


class AppFixture(_AppFixtureCases, unittest.TestCase):
    pass
