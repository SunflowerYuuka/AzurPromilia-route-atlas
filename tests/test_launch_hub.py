import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import pytest  # noqa: E402

from headless_fixtures import (AppCase, HubCase, PickerCase,  # noqa: F401
                               RecordingWidget, setUpModule, tearDownModule)

import app
import launch_hub
import settings_ui
import susu_ui


class FakeSettingsWindow:
    """``settings_ui.configure`` 真正返回的 Toplevel：可被 headless 销毁。

    ``destroy()`` 按 Tk 语义投递 ``<Destroy>``：真实 Tk 会先销毁子控件，事件
    沿子控件的 bindtags 冒泡到 Toplevel，因此测试必须能伪造 ``event.widget``。
    """

    def __init__(self):
        self.exists = True
        self.bindings = []
        self.lifts = 0

    def winfo_exists(self):
        return self.exists

    def bind(self, sequence, callback, add=None):
        self.bindings.append((sequence, callback, add))

    def lift(self):
        self.lifts += 1

    def destroy(self):
        self.exists = False
        for sequence, callback, _add in self.bindings:
            if sequence == '<Destroy>':
                callback(SimpleNamespace(widget=self))


def test_module_guard_replaces_the_tk_interpreter_factory():
    """The module guard must be installed for the whole run and refuse to create Tk.

    The guard itself lives in ``headless_fixtures.setUpModule`` (restored by
    ``tearDownModule``) and every verification command installs the same
    blocker before importing pytest, so a normal full-suite collection is not
    poisoned by this module's import. This test only proves the guard is live
    while it runs.
    """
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
        # 两块内容都挂在铺满客户区的 backing 上；容器本身不再是 Toplevel 的直接子控件。
        assert hub.buttons_frame.master is hub.shell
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


class _HubBackingCases(HubCase):
    """Image 1: the hub window itself is paintable, and only it grows.

    The defect is on ``LaunchHub`` (a ``Toplevel``), not on the original
    planner: ``_build`` grids header, buttons and footer straight onto it, but
    nothing makes the window a paintable full-client surface and nobody gives
    the layout column horizontal weight. Enlarging the window therefore shows
    more palette paper instead of more artwork.
    """

    #: Artwork container placed first, gated on its pixel size. ``'backdrop'``
    #: is the kind the original planner uses for its own window artwork.
    BACKING_KINDS = ('backdrop', 'panel')

    def backing(self, hub):
        """Return the full-client artwork container, if the hub registers one.

        Minimal contract: one registered surface whose master is the Toplevel
        itself. No extra heuristic — a hub that grids its blocks straight onto
        the window simply has no such child.
        """
        matches = [widget for widget in self.widgets
                   if widget.master is hub and self.paints.get(widget) in self.BACKING_KINDS]
        self.assertLessEqual(len(matches), 1, 'the hub must paint exactly one backing')
        return matches[0] if matches else None

    def grid_cells(self, container):
        return [(call.kwargs.get('row'), call.kwargs.get('column'), call.kwargs.get('columnspan'))
                for call in container.grid.call_args_list
                if call.kwargs.get('row') is not None]

    def test_hub_has_one_painted_full_client_backing_container(self):
        hub, _ = self.build_hub(screen=(1920, 1080))
        shell = self.backing(hub)
        self.assertIsNotNone(shell, 'the hub never creates a full-client artwork container')
        self.assertIs(shell.master, hub)                 # 覆盖整个客户区，不是内层容器
        # 铺满客户区靠 pack(fill='both', expand=True)，不是 grid 占位。
        self.assertEqual(shell.pack.call_args.kwargs, {'fill': 'both', 'expand': True})
        self.assertEqual(shell.grid.call_count, 0)
        # 横向权重在 backing 的布局列上；纵向富余留给它自己的像素，不拉长控件。
        weighted = {call.args[0]: call.kwargs.get('weight')
                    for call in shell.columnconfigure.call_args_list}
        self.assertTrue(weighted, 'the backing layout column has no horizontal weight')
        self.assertTrue(all(weight > 0 for weight in weighted.values()), weighted)
        self.assertTrue(all(call.kwargs.get('weight') == 0
                            for call in shell.rowconfigure.call_args_list))
        # 三块内容都挂在 backing 上，并各自在自己的容器里 grid。
        self.assertIs(hub.buttons_frame.master, shell)
        for name in ('primary_row', 'transfer_row'):
            self.assertIs(getattr(hub, name).master, hub.buttons_frame)

    def test_hub_backing_is_the_shared_home_glass_not_a_private_texture(self):
        """The backing reuses ``HomeGlass``; it must not load its own artwork."""
        hub, _ = self.build_hub(screen=(1920, 1080))
        self.assertIsNotNone(self.backing(hub))
        self.assertEqual(self.glass_constructor.call_count, 1)   # 同一个玻璃层
        self.assertEqual(self.glass_constructor.call_args.args[0], hub)
        self.assertEqual(self.glass_constructor.call_args.args[1], launch_hub.ASSETS)
        # 仍是默认 contain 取景：Spec 只要求「铺满客户区」，没有要求拉伸裁切。
        self.assertFalse(self.glass_constructor.call_args.kwargs.get('stretch', False))
        self.assertFalse(any(widget.kind == 'Canvas' for widget in self.widgets))

    def test_enlarging_the_hub_height_paints_instead_of_elongating_controls(self):
        """Growth belongs to the backing row; controls keep their own height."""
        hub, _ = self.build_hub(screen=(1920, 1080))
        self.assertIsNotNone(self.backing(hub))
        before = {action.id: self.grid_cells(hub.buttons[action.id])
                  for action in launch_hub.HUB_ACTIONS}
        hub._relayout('wide')
        self.assertEqual({action.id: self.grid_cells(hub.buttons[action.id])
                          for action in launch_hub.HUB_ACTIONS}, before)
        for button in hub.buttons.values():
            for call in button.grid_configure.call_args_list:
                self.assertNotIn('row', call.kwargs)
                self.assertNotIn('column', call.kwargs)
            # 按钮不占多余行：纵向富余只能由 backing 吸收，不能把单个控件拉长。
            self.assertEqual(button.grid.call_args.kwargs.get('rowspan', 1), 1)
            self.assertEqual(button.grid.call_args.kwargs.get('sticky'), 'ew')

    def test_hub_never_configures_the_toplevel_itself(self):
        """Weights and repaints live on the backing, never on the Toplevel."""
        self.build_hub(screen=(1920, 1080))
        launch_hub.tk.Toplevel.rowconfigure.assert_not_called()
        launch_hub.tk.Toplevel.columnconfigure.assert_not_called()
        launch_hub.tk.Toplevel.grid_rowconfigure.assert_not_called()
        launch_hub.tk.Toplevel.grid_columnconfigure.assert_not_called()

    def test_initial_layout_and_resize_path_share_the_same_backing(self):
        """No rebuild on resize: the container and the buttons keep identity."""
        hub, _ = self.build_hub(screen=(1920, 1080))
        shell = self.backing(hub)
        buttons = tuple(hub.buttons.values())
        glass_calls = self.glass.add.call_count
        hub._relayout('compact')
        hub._relayout('wide')
        self.assertIs(self.backing(hub), shell)          # 同一个图形容器
        self.assertEqual(tuple(hub.buttons.values()), buttons)
        self.assertEqual(self.glass.add.call_count, glass_calls)
        self.assertEqual(len(buttons), 8)
        for action in launch_hub.HUB_ACTIONS:
            self.assertEqual(hub.buttons[action.id].options['text'], action.label)


class HubBacking(_HubBackingCases, unittest.TestCase):
    pass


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
        # Task 4：窗口关闭协议改为回面板方法，而不是 App.close。
        planner.root.protocol.assert_called_once_with(
            'WM_DELETE_WINDOW', planner.close_planner)

    def test_screen_root_can_vary_size_and_dpi(self):
        root = self.screen_root(screen=(1024, 768), fpixels=144)
        planner = self.init_app(root=root)
        assert planner.metrics.scale == 1.5          # 144 / 96
        assert planner.metrics.breakpoint == 'compact'
        assert planner.metrics.window == (960, 648)


class AppFixture(_AppFixtureCases, unittest.TestCase):
    pass


def test_main_shows_the_hub_instead_of_the_picker(monkeypatch):
    calls = []

    class Planner:                      # 替代 app.App：只记录启动路由
        def __init__(self, root):
            self.root = root

        def show_hub(self):
            calls.append('show_hub')

        def search_catalog(self):
            calls.append('search_catalog')

    root = Mock()
    monkeypatch.setattr(app.tk, 'Tk', Mock(return_value=root))
    monkeypatch.setattr(app, 'App', Planner)
    monkeypatch.setattr(app.error_log, 'initialize', Mock())
    monkeypatch.setattr(app.error_log, 'install_hooks', Mock())
    monkeypatch.setattr(app.error_log, 'install_tk_hook', Mock())
    assert app.main() == 0              # root.mainloop() 是 Mock，不会阻塞
    assert calls == ['show_hub']
    assert 'search_catalog' not in calls


class _AppSurfaceCases(AppCase):
    def test_show_hub_reuses_the_existing_panel(self):
        existing = Mock()
        planner = self.make_app(hub=existing)
        self.fake_launch_hub()
        planner.show_hub()
        existing.deiconify.assert_called_once()
        existing.lift.assert_called_once()

    def test_show_hub_injects_the_single_version_value(self):
        # Task 4 不得假定 DIAGNOSTIC_VERSION 已是 1.0.0：常量提升属于 Task 8。
        # 这里只断言注入值来自唯一来源（当前源码值），并把「单一来源」证成：
        # 改常量后注入值随之改变，说明 show_hub() 没有第二份硬编码。
        import tracking_diagnostics

        current = tracking_diagnostics.DIAGNOSTIC_VERSION
        planner = self.make_app(hub=None)
        factory = self.fake_launch_hub()
        planner.show_hub()
        assert factory.call_args.kwargs['version'] == current

        planner.hub = None
        factory.reset_mock()
        with patch.object(tracking_diagnostics, 'DIAGNOSTIC_VERSION', '9.9.9'):
            planner.show_hub()
        assert factory.call_args.kwargs['version'] == '9.9.9'

    def test_show_hub_stops_navigation_first(self):
        planner = self.make_app(nav=Mock(), hub=Mock())
        planner.show_hub()
        planner.nav.close.assert_called_once()

    def test_show_catalog_is_a_wrapper_around_search_catalog(self):
        planner = self.make_app(hub=Mock())
        planner.search_catalog = Mock()
        planner.show_catalog()
        planner.hub.withdraw.assert_called_once()
        planner.search_catalog.assert_called_once()

    def test_show_legacy_is_the_only_wrapper_that_hides_the_hub(self):
        planner = self.make_app(hub=Mock())
        planner.show_legacy()
        planner.hub.withdraw.assert_called_once()     # 包装是隐藏 hub 的唯一负责者
        planner.home.withdraw.assert_called_once()
        planner.root.deiconify.assert_called_once()
        planner.root.lift.assert_called_once()

    def test_real_import_error_falls_back_to_the_picker(self):
        planner = self.make_app()
        planner.search_catalog = Mock()
        recorded = []
        with patch.dict(sys.modules, {'launch_hub': None}), \
             patch.object(app.error_log, 'record_error',
                          side_effect=lambda key, exc: recorded.append(key)):
            planner.show_hub()
        planner.search_catalog.assert_called_once()
        assert recorded == ['app.hub']

    def test_empty_catalog_restores_the_existing_hub_instead_of_losing_every_surface(self):
        # P3：choose_points 返回 None（空目录）时，hub→Picker 路径必须把面板放回来，
        # 不能让 root/hub/home 三个表面同时不可见。
        planner = self.make_app(hub=Mock(), home=None)
        self.stack.enter_context(
            patch.object(susu_ui, 'choose_points', Mock(return_value=None)))
        planner.show_catalog()
        assert planner.home is None                     # 确实没有建 Picker
        planner.hub.withdraw.assert_called_once()
        planner.hub.deiconify.assert_called_once()      # 恢复原面板
        planner.hub.lift.assert_called_once()
        planner.hub.refresh.assert_called_once()
        planner.root.deiconify.assert_not_called()      # 面板可见，root 仍隐藏

    def test_empty_catalog_falls_back_to_the_legacy_planner_when_no_hub_exists(self):
        # P3 另一半：没有可恢复的面板时退回原型规划器（root），而不是留下空桌面。
        planner = self.make_app(hub=None, home=None)
        self.stack.enter_context(
            patch.object(susu_ui, 'choose_points', Mock(return_value=None)))
        planner.show_catalog()
        assert planner.home is None
        planner.root.deiconify.assert_called_once()
        planner.root.lift.assert_called_once()
        planner.root.destroy.assert_not_called()

    def test_empty_catalog_never_retries_the_hub_import(self):
        # P6 回归：恢复路径不得再走 show_hub 的延迟导入（否则 ImportError 会递归重试）。
        planner = self.make_app(hub=None, home=None)
        self.stack.enter_context(
            patch.object(susu_ui, 'choose_points', Mock(return_value=None)))
        planner.show_hub = Mock(side_effect=AssertionError('recursive import retry'))
        planner.show_catalog()
        planner.show_hub.assert_not_called()

    def test_real_import_error_marks_the_hub_unavailable_and_stops_retrying(self):
        # P6：真实 ImportError 记一次并置标志；之后显示面板不再重复尝试导入。
        planner = self.make_app(home=None)
        pickers = self.fake_picker()
        recorded = []
        with patch.dict(sys.modules, {'launch_hub': None}), \
             patch.object(app.error_log, 'record_error',
                          side_effect=lambda key, exc: recorded.append(key)):
            planner.show_hub()
            assert planner._hub_unavailable is True
            assert recorded == ['app.hub']
            picker = pickers[0]
            # 面板不可用时 Picker 的关闭/Esc 直接走退出，而不是回到不存在的首页。
            # 绑定方法每次取值都是新对象，所以用相等而不是同一性比较。
            assert picker.on_home == planner.close
            assert picker.on_exit == planner.close
            planner.search_catalog = Mock(return_value=Mock())
            planner.show_hub()
        assert recorded == ['app.hub']

    def test_import_error_with_an_empty_catalog_leaves_a_window_that_can_exit(self):
        # P6 组合回归：ImportError + 空目录 → 退回原型规划器；关闭窗口仍能退出。
        planner = self.make_app(home=None)
        self.stack.enter_context(
            patch.object(susu_ui, 'choose_points', Mock(return_value=None)))
        with patch.dict(sys.modules, {'launch_hub': None}), \
             patch.object(app.error_log, 'record_error', Mock()):
            planner.show_hub()
        planner.root.deiconify.assert_called_once()
        planner.root.lift.assert_called_once()
        planner.close = Mock()
        planner.show_hub = Mock()
        planner.close_planner()                          # 窗口关闭 / Esc
        planner.close.assert_called_once()
        planner.show_hub.assert_not_called()             # 没有可回的面板，不再导入

    def test_legacy_close_exits_when_the_hub_could_not_be_imported(self):
        # P6：没有面板可回时关闭窗口必须退出；否则用户无法关闭唯一可见窗口。
        planner = self.make_app()
        planner._hub_unavailable = True
        planner.close = Mock()
        planner.show_hub = Mock()
        planner.close_planner()
        planner.close.assert_called_once()
        planner.show_hub.assert_not_called()

    def test_dialog_parent_falls_back_through_hud_to_root_and_never_returns_none(self):
        planner = self.make_app(hub=Mock(), home=Mock())
        for win in (planner.hub, planner.home):
            win.winfo_exists.return_value = True
            win.winfo_viewable.return_value = False
        planner.root.winfo_exists.return_value = True
        planner.root.winfo_viewable.return_value = False   # root 已 withdraw，仍必须兜底
        planner.nav = Mock()
        planner.nav.hud.winfo_exists.return_value = True
        planner.nav.hud.winfo_viewable.return_value = True
        assert planner._dialog_parent() is planner.nav.hud
        planner.nav.hud.winfo_viewable.return_value = False
        assert planner._dialog_parent() is planner.root
        planner.nav = None
        assert planner._dialog_parent() is planner.root

    def test_make_app_distinguishes_an_omitted_home_from_an_explicit_none(self):
        default = self.make_app()
        assert default.home is not None            # 未传 home → 便利 Mock
        assert default.hub is None                 # 未传 hub → 真实降级态（从未建面板）
        explicit = self.make_app(hub=None, home=None)
        assert explicit.home is None               # 显式 None 必须原样保留
        assert explicit.hub is None

    def test_dialog_parent_falls_back_to_root_when_hub_and_home_are_none(self):
        # ImportError 降级（hub 从未创建）与 Picker 已销毁：两者都是真的 None。
        # AppCase 用哨兵区分未传与显式 None，因此这里不会悄悄换成 Mock。
        planner = self.make_app(hub=None, home=None)
        assert (planner.hub, planner.home) == (None, None)
        planner.nav = None
        # 若 _dialog_parent 对缺失表面调用 .winfo_exists()，这里会直接 AttributeError
        assert planner._dialog_parent() is planner.root
        planner.root.winfo_viewable.return_value = False
        assert planner._dialog_parent() is planner.root   # withdrawn 的 root 仍是兜底

    def test_closing_the_planner_returns_to_the_hub_without_destroying_it(self):
        planner = self.make_app()
        # 委托回归：close_planner 只调用 show_hub，root 的隐藏由 show_hub 负责。
        planner.show_hub = Mock(side_effect=lambda: planner.root.withdraw())
        planner.close_planner()
        planner.show_hub.assert_called_once()
        planner.root.withdraw.assert_called_once()   # 恰好一次，委托没有重复隐藏
        planner.root.destroy.assert_not_called()

    def test_close_planner_accepts_the_escape_event_argument(self):
        # Esc 与 WM_DELETE_WINDOW 共用同一处理器；Tk 会把事件对象传进来。
        planner = self.make_app()
        planner.show_hub = Mock()
        planner.close_planner(Mock())
        planner.show_hub.assert_called_once()

    def test_show_hub_withdraws_root_after_nav_close(self):
        # nav.close() 的回调可能同步恢复 root（back() 走 deiconify / search_catalog），
        # 因此 show_hub 必须在它之后隐藏 root，否则面板与原型规划器会同时可见。
        order = []
        planner = self.make_app(nav=Mock(), hub=Mock())
        planner.nav.close.side_effect = lambda: (
            order.append('nav.close'), planner.root.deiconify())
        planner.root.withdraw.side_effect = lambda: order.append('root.withdraw')
        planner.show_hub()
        assert order == ['nav.close', 'root.withdraw']

    def test_real_app_init_binds_the_window_close_protocol_to_close_planner(self):
        # 上面只调用 close_planner() 的方法体，证明不了生产接线。这里跑真实
        # App.__init__ 的注册路径（build/select/磁盘由 AppCase.init_app 替换），
        # 断言 root.protocol 收到的 handler 是回面板方法而不是 App.close。
        # root 用 screen_root()：真实 __init__ 需要数值屏幕尺寸/DPI。
        root = self.screen_root()
        planner = self.init_app(root=root)
        root.protocol.assert_called_once_with('WM_DELETE_WINDOW', planner.close_planner)
        handler = root.protocol.call_args.args[1]
        assert handler == planner.close_planner
        assert handler != planner.close

    def test_real_app_init_binds_legacy_escape_to_the_same_close_handler(self):
        # 规格 §12.2 把自定义地图规划器的 Esc 也改为回面板，与关闭窗口同一处理器。
        root = self.screen_root()
        planner = self.init_app(root=root)
        binds = [call for call in root.bind.call_args_list
                 if call.args and call.args[0] == '<Escape>']
        assert len(binds) == 1
        assert binds[0].args[1] == planner.close_planner
        # 且它不是退出路径：Esc 不销毁窗口。
        assert planner.close_planner != planner.close

    def test_search_catalog_passes_on_home_to_the_fresh_picker(self):
        # 生产接线：Picker 关闭/Esc 回面板由 search_catalog() 的 on_home 保证，
        # 与 Task 4 的 on_home 可选参数同任务落地，不把该行为推迟到 Task 6。
        planner = self.make_app(home=None)
        pickers = self.fake_picker()
        planner.search_catalog()
        picker = pickers[0]
        assert picker.options['on_home'] == planner.show_hub
        assert picker.on_home == planner.show_hub
        assert picker.options['on_exit'] == planner.close     # 旧回退参数保留
        planner.root.withdraw.assert_called_once()
        picker.deiconify.assert_called_once()
        picker.lift.assert_called_once()

    def test_home_action_row_is_one_packed_row_after_navigation_bound_to_show_hub(self):
        # 「返回启动面板」必须是动作区里单独一行、pack 在导航行之后、command 绑定 show_hub。
        # 这里用假 surface/button 调 helper，不建控件、不执行 build()；
        # 「不在顶栏容器/顶栏按钮列表」由 Task 7 的真实 build() 用例断言。
        planner = self.make_app()
        actions, nav_row = Mock(), Mock()
        surfaces, created = [], []

        def surface(parent):
            made = Mock()
            surfaces.append((parent, made))
            return made

        def button(parent, **options):
            widget = Mock(master=parent, options=options)
            created.append(widget)
            return widget

        row = planner._home_action_row(actions, surface, button, after=nav_row)
        assert surfaces[-1] == (actions, row)                  # 行建在动作区里
        assert row.pack.call_args.kwargs == {'fill': 'x', 'pady': (5, 1), 'after': nav_row}
        row.grid.assert_not_called()                           # pack 容器不混 grid
        assert [widget.options['text'] for widget in created] == ['返回启动面板']
        assert created[0].options['command'] == planner.show_hub
        assert created[0].master is row
        assert created[0].pack.call_args.kwargs == {'fill': 'x'}
        assert planner.home_button is created[0]               # 属性契约

    def test_import_route_success_switches_to_legacy_and_hides_the_hub(self):
        planner = self.make_app()
        planner.import_route = Mock(return_value=True)
        # 用 side_effect 模拟包装自身的隐藏动作：回调若再调一次 hub.withdraw()，
        # 下面的 assert_called_once 就会变成两次而失败（双调用回归）。
        planner.show_legacy = Mock(side_effect=lambda: planner.hub.withdraw())
        factory = self.fake_launch_hub()
        planner.show_hub()
        factory.call_args.args[1]['import_route']()
        planner.import_route.assert_called_once_with(parent=planner.hub)
        planner.show_legacy.assert_called_once()
        planner.hub.withdraw.assert_called_once()

    def test_import_route_cancel_keeps_the_hub_visible(self):
        planner = self.make_app()
        planner.import_route = Mock(return_value=False)
        planner.show_legacy = Mock()
        factory = self.fake_launch_hub()
        planner.show_hub()
        factory.call_args.args[1]['import_route']()
        planner.show_legacy.assert_not_called()
        planner.hub.withdraw.assert_not_called()

    def test_hub_export_route_forwards_the_selected_route_and_the_hub_as_parent(self):
        # 不 mock export_route 本身：走真实方法体与真实签名 (route, parent)，
        # 只替换对话框 API，证明它收到的是 self.route 且 parent 就是 hub。
        planner = self.make_app()
        planner.route = {'name': '山谷采集练习', 'mode': 'route_following',
                         'points': [], 'map': {'id': '100000', 'version': '1'}}
        factory = self.fake_launch_hub()
        planner.show_hub()
        with patch.object(app.messagebox, 'askokcancel', return_value=False) as ask:
            factory.call_args.args[1]['export_route']()
        ask.assert_called_once()
        assert ask.call_args.args[0] == '分享预览'
        assert '山谷采集练习' in ask.call_args.args[1]      # 摘要用到的 route 就是 self.route
        assert '路线跟随' in ask.call_args.args[1]          # MODE_LABELS[route['mode']] 可解析
        assert ask.call_args.kwargs['parent'] is planner.hub

    def test_existing_dialog_methods_keep_their_parent_signature(self):
        # Task 4 只改调用侧：三个方法已能接收 parent，签名与默认值都不许变。
        import inspect

        assert str(inspect.signature(app.App.export_route)) == '(self, route, parent)'
        assert str(inspect.signature(app.App.import_route)) == '(self, parent=None)'
        assert str(inspect.signature(app.App.configure)) == '(self, parent=None)'

    def test_settings_refresh_runs_after_the_returned_window_is_destroyed(self):
        # P4：configure 在用户关闭前就返回 Toplevel，所以打开时不能刷新；
        # 刷新必须由该窗口真正的 <Destroy> 触发一次。
        planner = self.make_app(hub=Mock())
        planner.hub.winfo_exists.return_value = True
        planner.settings = {'active': 'route-1'}
        planner.route = {'id': 'route-1'}
        planner._refresh_capture_button = Mock()
        planner.refresh = Mock()
        win = FakeSettingsWindow()
        with patch.object(settings_ui, 'configure', return_value=win):
            assert planner.configure(parent=planner.hub) is win
        planner._refresh_capture_button.assert_not_called()   # 打开时不动
        planner.hub.refresh.assert_not_called()
        planner.refresh.assert_not_called()
        win.destroy()
        planner._refresh_capture_button.assert_called_once_with()
        planner.hub.refresh.assert_called_once()
        planner.refresh.assert_not_called()                   # 选择没变
        assert planner._settings_window is None               # 关闭后可再开

    def test_settings_dismissal_refreshes_the_route_only_when_the_real_selection_changed(self):
        # P4：比较真实 route/settings 数据（生产没有 self.active）。
        planner = self.make_app(hub=Mock())
        planner.hub.winfo_exists.return_value = True
        planner.settings = {'active': 'route-1'}
        planner.route = {'id': 'route-1'}
        planner.active = 'stale-and-ignored'
        planner.refresh = Mock()
        win = FakeSettingsWindow()
        with patch.object(settings_ui, 'configure', return_value=win):
            planner.configure(parent=planner.hub)
        planner.route = {'id': 'route-2'}
        planner.settings['active'] = 'route-2'
        win.destroy()
        planner.refresh.assert_called_once_with()

    def test_settings_cancel_without_changes_does_not_refresh_the_route(self):
        # 取消/未改动：仍刷新捕获控件，但不重绘路线。
        planner = self.make_app(hub=Mock())
        planner.hub.winfo_exists.return_value = True
        planner.settings = {'active': 'route-1'}
        planner.route = {'id': 'route-1'}
        planner.active = 'stale-and-ignored'
        planner._refresh_capture_button = Mock()
        planner.refresh = Mock()
        win = FakeSettingsWindow()
        with patch.object(settings_ui, 'configure', return_value=win):
            planner.configure(parent=None)                     # 默认父窗口
        win.destroy()
        planner._refresh_capture_button.assert_called_once_with()
        planner.refresh.assert_not_called()

    def test_settings_destroy_ignores_child_widgets_and_double_delivery(self):
        # <Destroy> 会沿子控件 bindtags 冒泡：event.widget 不是该 Toplevel 时忽略；
        # 同一窗口的重复投递也只刷新一次。
        planner = self.make_app(hub=Mock())
        planner.hub.winfo_exists.return_value = True
        planner._refresh_capture_button = Mock()
        win = FakeSettingsWindow()
        with patch.object(settings_ui, 'configure', return_value=win):
            planner.configure(parent=planner.hub)
        handler = next(callback for sequence, callback, _add in win.bindings
                       if sequence == '<Destroy>')
        handler(SimpleNamespace(widget=object()))             # 子控件销毁
        planner._refresh_capture_button.assert_not_called()
        handler(SimpleNamespace(widget=win))
        planner._refresh_capture_button.assert_called_once_with()
        handler(SimpleNamespace(widget=win))                  # 重复投递
        planner._refresh_capture_button.assert_called_once_with()

    def test_repeated_settings_click_lifts_the_same_window_and_binds_destroy_once(self):
        # 去重：设置窗口已打开时再次点击只 lift，不建第二个窗口、不绑第二个观察者。
        planner = self.make_app(hub=Mock())
        planner.hub.winfo_exists.return_value = True
        planner._refresh_capture_button = Mock()
        win = FakeSettingsWindow()
        with patch.object(settings_ui, 'configure', return_value=win) as factory:
            first = planner.configure(parent=planner.hub)
            second = planner.configure(parent=planner.hub)
        assert first is second is win
        factory.assert_called_once()
        assert win.lifts == 1
        destroys = [callback for sequence, callback, _add in win.bindings
                    if sequence == '<Destroy>']
        assert len(destroys) == 1
        win.destroy()
        planner._refresh_capture_button.assert_called_once_with()

    def test_hub_settings_callback_defers_refresh_to_the_dialog_destroy(self):
        # 接线回归：hub 的 settings 回调只打开对话框，刷新发生在关闭时。
        planner = self.make_app()
        planner._refresh_capture_button = Mock()
        win = FakeSettingsWindow()
        factory = self.fake_launch_hub()
        planner.show_hub()
        with patch.object(settings_ui, 'configure', return_value=win):
            factory.call_args.args[1]['settings']()
            planner._refresh_capture_button.assert_not_called()
            win.destroy()
        planner._refresh_capture_button.assert_called_once_with()
        planner.hub.refresh.assert_called_once()

    def test_hub_exit_calls_the_single_close_path(self):
        planner = self.make_app()
        planner.close = Mock()
        factory = self.fake_launch_hub()
        planner.show_hub()
        factory.call_args.args[1]['exit']()
        planner.close.assert_called_once()


class AppSurfaceState(_AppSurfaceCases, unittest.TestCase):
    pass


class _PickerCloseCases(PickerCase):
    """Task 4 引入 on_home 的控件级验收；Task 6 只在其上增加取景 UI。"""

    def test_on_home_defaults_to_on_exit_when_not_supplied(self):
        picker = self.build_picker()              # 不传 on_home
        assert picker.on_home is picker.on_exit   # 旧调用方关闭语义不变

    def test_picker_close_uses_on_home_when_supplied(self):
        home = Mock()
        picker = self.build_picker(on_home=home)
        assert picker.on_home is home
        assert picker.protocol.call_args.args == ('WM_DELETE_WINDOW', home)


class PickerClose(_PickerCloseCases, unittest.TestCase):
    pass
