"""Responsive reflow: the panels and both planners only re-grid, never rebuild.

Everything here runs headless: the shared ``headless_fixtures`` module replaces
``_tkinter.create`` with a hard blocker in ``setUpModule``, so a stray
``tk.Tk()``/``tk.Tcl()`` fails the whole module instead of opening a window.
"""
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from headless_fixtures import (HubCase, LegacyCase, PickerCase,
                               setUpModule, tearDownModule)  # noqa: F401

import app
import launch_hub
import susu_ui
import theme


class _ReflowCases(PickerCase, LegacyCase, HubCase):
    # ------------------------------------------------------------------
    # Task 9, Legacy (Image 2). Replacement for the rejected
    # `pack_propagate` assumption: the defect is the render policy, not Tk
    # propagation. `home_backdrop` contains (contain plus cloned one-pixel
    # edge strips), so a non-matching source leaves flat swatch bands at the
    # client's far edges; the original planner opts into `stretch`.
    # ------------------------------------------------------------------
    def test_legacy_backdrop_stretches_the_art_to_every_client_edge(self):
        """Image 2: horizontal *and* vertical resize must keep real art at the edges.

        32x64 source, wide/tall clients. Expected pixels are PIL's own resize
        result at several positions, so this cannot be passed by a stretched
        one-pixel swatch; the default contain fit is asserted to differ.
        """
        from PIL import Image
        source = Image.new('RGB', (32, 64))
        source.putdata([(x * 8, y * 4, (11 * x + 7 * y) % 256)
                        for y in range(64) for x in range(32)])
        for size in ((1058, 626), (960, 648), (1680, 1050), (860, 900)):
            with self.subTest(size=size):
                w, h = size
                stretched = theme.home_backdrop(source, size, stretch=True)
                self.assertEqual(stretched.size, size)
                expected = source.resize(size, Image.Resampling.LANCZOS)
                for point in ((0, 0), (w - 1, 0), (0, h - 1), (w - 1, h - 1), (w // 2, h // 2)):
                    self.assertEqual(stretched.getpixel(point), expected.getpixel(point), point)
                # The default contain fit fills both side bands from one column.
                contained = theme.home_backdrop(source, size)
                self.assertNotEqual(stretched.tobytes(), contained.tobytes())
                self.assertNotEqual(stretched.getpixel((w - 1, 0)),
                                    stretched.getpixel((w - 1, h - 1)))
                self.assertNotEqual(stretched.getpixel((0, 0)),
                                    stretched.getpixel((w - 1, 0)))

    def test_legacy_build_requests_the_stretch_policy(self):
        """`App.build()` itself opts in; the default stays contain."""
        self.build_planner()                     # real App.build(), fake widgets
        kwargs = self.glass_constructor.call_args.kwargs
        self.assertTrue(kwargs.get('stretch', False),
                        'App.build() must request the stretch paint policy')

    def test_hub_and_susu_build_with_the_default_contain_policy(self):
        """Hub/Susu framing was approved as-is; neither may opt in."""
        self.build_picker()
        self.assertFalse(self.glass_constructor.call_args.kwargs.get('stretch', False))
        self.build_hub()
        self.assertFalse(self.glass_constructor.call_args.kwargs.get('stretch', False))

    # ------------------------------------------------------------------
    # Task 9, SuSu (Image 1): the map column is chrome over the window art.
    # Layout, toolbar order and the height guard keep their existing cases.
    # ------------------------------------------------------------------
    def test_susu_map_column_and_its_two_legend_rows_are_scoped_chrome(self):
        """Only the map column uses the dedicated kind; ``match`` stays global.

        The toolbar row is ordinary chrome: its title is a ``label`` badge and
        its six controls are ``toolbar_button``. None of them may pick up the
        scoped kind, so the toolbar keeps the surfaces it had before.
        """
        picker = self.build_picker()
        chrome = (picker._map_panel, picker._map_heading,
                  picker.legend_frame, picker.legend_hint, picker.legend_high)
        for widget in chrome:
            self.assertEqual(self.paints[widget], susu_ui.MAP_CHROME_KIND, widget)
        self.assertEqual(susu_ui.MAP_CHROME_KIND, 'map_chrome')
        self.assertEqual(picker._map_panel.options.get('padding'), 0)
        toolbar_kinds = {self.paints[widget] for widget in self.widgets
                         if widget in self.paints and widget.master is picker.toolbar_frame}
        self.assertEqual(toolbar_kinds, {'label', 'toolbar_button'})
        self.assertNotIn(susu_ui.MAP_CHROME_KIND, toolbar_kinds)
        self.assertEqual(self.paints[picker.toolbar_frame], 'match')

    def test_susu_other_kinds_keep_their_own_fills(self):
        """Only the map column changed; every other surface keeps its kind."""
        picker = self.build_picker()
        self.assertEqual(self.paints[picker.footer_label], 'label')
        self.assertEqual(self.paints[picker.area_menu.master], 'field')
        self.assertEqual(self.paints[picker.toolbar_frame], 'match')
        self.assertEqual(self.paints[picker.navigate_button], 'button')
        self.assertEqual(self.paints[picker.hide_button], 'checkbutton')
        self.assertNotIn('transparent', {kind for kind in self.paints.values()})

    def test_compact_moves_only_the_legacy_header_actions_container(self):
        # 真实 build()：只有真控件才有 `.master`，`legacy()` 的 Mock 没有。
        planner = self.build_planner()
        planner._relayout('compact')
        kwargs = planner.header_actions_frame.grid_configure.call_args.kwargs
        assert (kwargs['row'], kwargs['column'], kwargs['columnspan']) == (1, 0, 2)
        assert kwargs['sticky'] == 'ew'
        # 6 项落在 3 列：前 3 项仍在 row 0，后 3 项折到 row 1（既有按钮重排，不是换父控件）。
        rows = [button.grid_configure.call_args.kwargs['row']
                for button in planner._header_actions]
        assert rows == [0, 0, 0, 1, 1, 1]
        columns = [button.grid_configure.call_args.kwargs['column']
                   for button in planner._header_actions]
        assert len(columns) == len(set(columns))     # 同列互斥，折行不重叠
        for button in planner._header_actions:       # 折行不是隐藏、也不是换父控件
            assert button.master is planner.header_actions_frame
            button.grid_remove.assert_not_called()

    def test_build_puts_the_six_header_buttons_inside_one_container(self):
        """真实 App.build()：只替换控件构造器与外部协作者，不创建 Tk。"""
        planner = self.build_planner()
        frame = planner.header_actions_frame
        assert len(planner._header_actions) == 6
        assert all(button.master is frame for button in planner._header_actions)
        assert (frame.grid.call_args.kwargs['row'],
                frame.grid.call_args.kwargs['column']) == (0, 1)
        # 「返回启动面板」只进右侧动作区，不进顶栏：容器 children 与 _header_actions 都不得含它
        assert planner.home_button not in frame.children.values()
        assert planner.home_button not in planner._header_actions

    def test_compact_moves_the_real_container_and_regular_and_wide_restore_it(self):
        planner = self.build_planner()               # 真实 build() 产出的容器
        frame = planner.header_actions_frame
        planner._relayout('compact')
        compact = frame.grid_configure.call_args.kwargs
        assert (compact['row'], compact['column'], compact['columnspan']) == (1, 0, 2)
        assert compact['sticky'] == 'ew'
        planner._relayout('regular')
        regular = frame.grid_configure.call_args.kwargs
        assert (regular['row'], regular['column'], regular['columnspan']) == (0, 1, 1)
        planner._relayout('wide')
        wide = frame.grid_configure.call_args.kwargs
        assert (wide['row'], wide['column']) == (0, 1)
        # 重排重建了位置：六个按钮回到单行，但都还是同一个容器里的同一批控件。
        assert [button.grid_configure.call_args.kwargs['row']
                for button in planner._header_actions] == [0] * 6
        assert all(button.master is frame for button in planner._header_actions)

    def test_reflow_never_switches_the_paned_orientation(self):
        planner = self.legacy()
        for level in ('compact', 'regular', 'wide'):
            planner._relayout(level)
        planner.main.configure.assert_not_called()   # 三档都保持水平 Panedwindow
        assert planner.main.sash_place.call_count == 3

    # 列位与属性名的唯一事实来源（工作区已调整的 `susu_ui.py:144-151`）：
    #   导入ZIP col1 / **导出ZIP → export_button col2** / **导入探索进度 →
    #   import_exploration_button col3** / **导出探索进度 → export_exploration_button col4** /
    #   原规划器 col5 / 设置 col6。实现者必须保留该顺序，不得回滚到旧顺序。
    # compact「每行 3 个」时 col1-3 落在 row 0、col4-6 落在 row 1，
    # 因此 export_button 与 import_exploration_button 在 compact 下是 row 0；
    # export_exploration_button 是 row 1；不能拿 export_button 断言折行。
    def test_compact_folds_the_susu_toolbar_into_two_rows(self):
        picker = self.build_picker(width=960)
        picker._relayout('compact')
        assert picker.export_button.grid_configure.call_args.kwargs['row'] == 0
        assert picker.import_exploration_button.grid_configure.call_args.kwargs['row'] == 0
        assert picker.export_exploration_button.grid_configure.call_args.kwargs['row'] == 1
        picker.export_button.grid_remove.assert_not_called()   # 折行不是隐藏
        picker.import_exploration_button.grid_remove.assert_not_called()

    def test_regular_restores_single_row_toolbars(self):
        picker = self.build_picker(width=1160)
        picker._relayout('compact')
        picker._relayout('regular')
        assert picker.export_button.grid_configure.call_args.kwargs['row'] == 0
        assert picker.export_exploration_button.grid_configure.call_args.kwargs['row'] == 0
        assert picker.import_exploration_button.grid_configure.call_args.kwargs['row'] == 0

    def test_button_attribute_contract_survives_every_breakpoint(self):
        # 真实构造记录：三个契约按钮必须由工具栏工厂真正创建、彼此不同、文本保持契约，
        # 且每档都留在同一个工具栏容器里；不能写成 `x is x` 的恒真断言。
        picker = self.build_picker()
        names = ('export_button', 'export_exploration_button', 'import_exploration_button')
        before = tuple(getattr(picker, name) for name in names)
        assert len({id(button) for button in before}) == 3        # 三个不同对象
        assert all(button in self.widgets for button in before)   # 确实走工厂构造
        assert [button.options['text'] for button in before] == [
            '导出ZIP', '导出探索进度', '导入探索进度']
        toolbar_before = before[0].master                          # 共享同一个工具栏
        assert all(button.master is toolbar_before for button in before)
        for level in ('compact', 'regular', 'wide'):
            picker._relayout(level)
            assert tuple(getattr(picker, name) for name in names) == before
            assert all(button.master is toolbar_before for button in before)  # 未换父容器
            assert all(button.grid_remove.call_count == 0 for button in before)

    def test_reflow_preserves_the_picker_state(self):
        picker = self.build_picker()
        modes_before = picker.modes                    # 同一个 Notebook 对象
        picker.chosen[:] = [{'id': 'a'}, {'id': 'b'}]
        picker.route_name.set('山谷采集练习')
        picker.search_text.set('矿')
        picker.zoom, picker.pan_x, picker.pan_y = 2.0, 20, -10
        picker.explored_ids = {'a', 'b'}
        before = (list(picker.chosen), picker.route_name.get(), picker.search_text.get(),
                  picker.zoom, picker.pan_x, picker.pan_y, set(picker.explored_ids))
        picker._relayout('compact')
        after = (list(picker.chosen), picker.route_name.get(), picker.search_text.get(),
                 picker.zoom, picker.pan_x, picker.pan_y, set(picker.explored_ids))
        assert after == before
        assert picker.route_name.get() == '山谷采集练习'   # FakeVar 真实存取，不是 Mock 自证
        assert picker.search_text.get() == '矿'
        # 标签页用“未重建”证明：同一个对象、既没被销毁也没被重新选中。
        assert picker.modes is modes_before
        picker.modes.destroy.assert_not_called()
        picker.modes.select.assert_not_called()

    def test_reflow_preserves_the_legacy_state_without_reopening_the_map(self):
        planner = self.legacy()
        before = (planner.route['progress'][:], planner.mode, planner.zoom, list(planner.pan))
        with patch.object(app.Image, 'open') as opener:
            planner._relayout('compact')
            planner._relayout('regular')
        opener.assert_not_called()
        assert (planner.route['progress'], planner.mode, planner.zoom, planner.pan) == before

    def test_ultrawide_side_panel_is_capped(self):
        # 必须喂一个超过 420 的 sidebar，否则 `min(sidebar, 420)` 永远等于 315，
        # 夹紧逻辑删掉也照样通过（原用例就是这个假阳性）。
        planner = self.legacy()
        planner.metrics.sidebar = 480
        planner._relayout('wide')
        index, x, y = planner.main.sash_place.call_args.args
        assert (index, y) == (0, 0)
        assert x == 420                   # 真实触发上限，而不是 <= 420 的宽区间
        planner.metrics.sidebar = 315
        planner._relayout('regular')
        index, x, y = planner.main.sash_place.call_args.args
        assert x == 315                   # 未超限时不改写用户侧栏宽度

    def test_reflow_is_debounced(self):
        picker = self.build_picker(width=960)
        picker.after = Mock()
        picker._on_configure(Mock(widget=picker, width=960))
        picker._on_configure(Mock(widget=picker, width=961))
        picker.after.assert_called_once()
        callback = picker.after.call_args.args[1]
        callback()
        assert picker._breakpoint == 'compact'

    # ------------------------------------------------------------------
    # Task 7 review findings. Each case below fails on the reviewed diff.
    # ------------------------------------------------------------------
    def test_build_binds_the_root_configure_and_applies_the_initial_breakpoint(self):
        """P1: 真实 build() 必须绑定根 <Configure> 并按初始档位重排一次。

        `metrics` 来自 1920×1080（regular 预设），而窗口实际只有 960 逻辑宽，
        因此初始档位是 compact：容器应已下移、工具栏应已折行。没有初始
        `_relayout` 时，窗口打开到第一次跨档位拖动前都是 regular 排布。
        """
        planner = self.build_planner(width=960)
        sequence, callback = planner.root.bind.call_args.args
        assert sequence == '<Configure>'
        assert callback.__self__ is planner and callback.__name__ == '_on_configure'
        assert planner._breakpoint == 'compact'
        initial = planner.header_actions_frame.grid_configure.call_args.kwargs
        assert (initial['row'], initial['column'], initial['columnspan']) == (1, 0, 2)
        assert planner.fit_button.grid_configure.call_args.kwargs['row'] == 1

    def test_regular_build_leaves_the_header_on_the_first_line(self):
        planner = self.build_planner(width=1160)
        assert planner._breakpoint == 'regular'
        initial = planner.header_actions_frame.grid_configure.call_args.kwargs
        assert (initial['row'], initial['column']) == (0, 1)
        assert planner.fit_button.grid_configure.call_args.kwargs['row'] == 0

    def test_the_latest_pending_breakpoint_wins(self):
        """P3: 待执行任务换成新档位时必须取消旧任务，否则会重排成旧档位。"""
        picker = self.build_picker(width=1160)
        picker.after = Mock(side_effect=['job-compact', 'job-wide'])
        picker.after_cancel = Mock()
        picker._on_configure(Mock(widget=picker, width=960))     # → compact
        picker._on_configure(Mock(widget=picker, width=1600))    # → wide（更新）
        picker.after_cancel.assert_called_once_with('job-compact')
        assert picker.after.call_count == 2
        latest = picker.after.call_args.args[1]
        latest()                                                 # 只执行最新任务
        assert picker._breakpoint == 'wide'

    def test_a_more_recent_job_replaces_the_pending_one_only_once(self):
        """同一新档位内的连续事件仍合并成一个待执行任务（去抖不变）。"""
        picker = self.build_picker(width=1160)
        picker.after = Mock(side_effect=['job-1'])
        picker.after_cancel = Mock()
        picker._on_configure(Mock(widget=picker, width=960))
        picker._on_configure(Mock(widget=picker, width=970))
        picker.after.assert_called_once()
        picker.after_cancel.assert_not_called()

    def test_descendant_configure_events_are_ignored(self):
        """根/顶层窗口收到的子控件 <Configure> 不得触发重排。

        Tk 把顶层窗口路径放进每个子控件的 bindtags，所以顶层 `<Configure>`
        回调会收到所有后代事件；这些事件的 `width` 是子控件宽度，用来判定
        档位会误判并抖动。
        """
        picker = self.build_picker(width=1160)
        picker.after = Mock()
        picker._on_configure(Mock(widget=Mock(), width=960))
        picker.after.assert_not_called()
        planner = self.build_planner(width=1160)
        planner._on_configure(Mock(widget=Mock(), width=960))
        planner.root.after.assert_not_called()

    def test_picker_sidebar_writes_its_grid_minsize(self):
        """P2: 侧栏夹紧必须真的写到面板容器的列 minsize 上。"""
        picker = self.build_picker(width=1600)
        panel = picker._panel
        assert panel is picker.toolbar_frame.master       # 真实 grid 容器，不是替身
        picker._relayout('wide')
        index, = panel.columnconfigure.call_args.args
        assert (index, panel.columnconfigure.call_args.kwargs['minsize']) == (1, 420)
        picker._relayout('regular')
        index, = panel.columnconfigure.call_args.args
        assert (index, panel.columnconfigure.call_args.kwargs['minsize']) == (1, 315)

    def test_picker_compact_sidebar_moves_below_the_map(self):
        picker = self.build_picker(width=960)
        picker._relayout('compact')
        panel = picker._panel
        index, = panel.columnconfigure.call_args.args
        assert (index, panel.columnconfigure.call_args.kwargs['minsize']) == (1, 0)
        side = picker._side_panel.grid_configure.call_args.kwargs
        assert (side['row'], side['column'], side['columnspan']) == (2, 0, 2)
        picker._relayout('regular')
        side = picker._side_panel.grid_configure.call_args.kwargs
        assert (side['row'], side['column'], side['columnspan']) == (1, 1, 1)

    def test_sidebar_clamp_keeps_its_bounds(self):
        import susu_ui
        assert susu_ui.clamp_sidebar(200) == 240
        assert susu_ui.clamp_sidebar(480) == 420
        assert susu_ui.clamp_sidebar(315) == 315
        assert susu_ui.clamp_sidebar('nonsense') == 315

    def test_shrinking_resets_the_planner_toolbar_column_weights(self):
        """P4: regular→compact 后，多出来的列权重必须归零，否则地图区被拉宽。"""
        planner = self.build_planner(width=1160)
        frame = planner.toolbar_frame
        planner._relayout('regular')
        planner._relayout('compact')
        weights = {call.args[0]: call.kwargs['weight']
                   for call in frame.columnconfigure.call_args_list[-5:]}
        assert weights == {0: 1, 1: 1, 2: 1, 3: 0, 4: 0}

    def test_shrinking_resets_the_picker_toolbar_column_weights(self):
        picker = self.build_picker(width=1160)
        frame = picker.toolbar_frame
        picker._relayout('regular')
        picker._relayout('compact')
        weights = {call.args[0]: call.kwargs['weight']
                   for call in frame.columnconfigure.call_args_list[-6:]}
        assert weights == {1: 1, 2: 1, 3: 1, 4: 0, 5: 0, 6: 0}

    def test_build_keeps_the_original_right_to_left_header_order(self):
        """P5: 原顶栏是 `pack(side='right')`，视觉顺序为「查找资源 … 设置」。

        改成单个 grid 容器后必须保住这个观感：创建顺序（_header_actions）
        仍是 设置/导出/导入/查找资源，但列号要反过来。
        """
        planner = self.build_planner()
        columns = {button.options['text']: button.grid.call_args.kwargs['column']
                   for button in planner._header_actions}
        assert columns == {'设置': 5, '导出探索进度': 4, '导入探索进度': 3,
                           '导出 ZIP': 2, '导入 ZIP': 1, '素素地图 · 查找资源': 0}
        assert [button.options['text'] for button in planner._header_actions][0] == '设置'

    def test_wide_picker_canvas_gets_its_own_size(self):
        """P7: 画布尺寸是每档都更新的页脚/画布专用项，wide 不能停在 compact 尺寸。"""
        picker = self.build_picker(width=1600)
        picker._relayout('wide')
        assert picker.canvas.configure.call_args.kwargs == {'width': 320, 'height': 240}
        picker._relayout('regular')
        assert picker.canvas.configure.call_args.kwargs == {'width': 240, 'height': 180}
        picker._relayout('compact')
        assert picker.canvas.configure.call_args.kwargs == {'width': 240, 'height': 180}

    def test_every_toolbar_control_is_registered_with_the_grid_manager(self):
        """P6 的 headless 契约：六个控件都已通过 `grid_configure` 进入 grid 管理器。

        真实 Tk 里对未管理控件调用 `grid_configure` 就是登记它（`grid` 只是
        `grid_configure` 的别名），所以这里不需要真实几何管理器，也不能据此
        断言 `winfo_manager()`；只断言每个控件都被 `grid_configure` 覆盖、
        且从未改用 `pack`。
        """
        picker = self.build_picker(width=1160)
        controls = picker._toolbar_controls[1:]
        assert len(controls) == 6
        for control in controls:
            control.grid_configure.assert_called()
            control.pack.assert_not_called()

    def test_sash_clamp_survives_a_panedwindow_that_rejects_sash_place(self):
        """The clamp must not break the window on a widget without ``sash place``.

        ``ttk.Panedwindow`` inherits ``sash_place`` from the classic class, but
        Tk's ``ttk::panedwindow`` widget command only implements ``sashpos`` and
        ``identify``; a real window therefore answers ``sash place`` with a
        ``TclError``. The clamp falls back to ``sashpos`` instead of letting a
        resize kill the planner.
        """
        import tkinter as tk
        planner = self.legacy()
        planner.metrics.sidebar = 480            # 超上限，夹紧值才可断言
        planner.main.sash_place.side_effect = tk.TclError('bad option "sash"')
        planner._relayout('wide')
        assert planner.main.sashpos.call_args.args == (0, 420)
        planner.main.configure.assert_not_called()

    def test_the_reflow_hooks_are_additive_and_keep_the_theme_hook(self):
        """Blocker A: 重排的 <Configure> 必须用 ``add='+'`` 追加绑定。

        `theme.py:575` 把 HomeGlass 的重绘调度挂在同一个根 `<Configure>` 上
        并用了 `add='+'`；tkinter 的 `bind` 在 `add` 为假时会**替换**整条序列
        （`Lib/tkinter/__init__.py`：`add and '+' or ''`），于是不带 `add='+'`
        的重排绑定会悄悄掐掉主题重绘。仓库既有绑定（`app.py:1451`）也是 `add='+'`。
        """
        planner = self.build_planner()
        assert planner.root.bind.call_args.kwargs.get('add') == '+'
        picker = self.build_picker()
        assert picker.bind.call_args.kwargs.get('add') == '+'

    def test_picker_applies_its_initial_breakpoint_at_construction(self):
        """Blocker B: Picker 也必须在构造时按初始档位重排一次。

        1024×768 屏幕 → 窗口 960×648、档位 compact。只设置 `_breakpoint` 并折行
        还不够：侧栏仍停在地图右侧（构造期的 `grid(row=1, column=1)`），页脚仍在
        row 2，画布未定尺寸。而第一次真实 `<Configure>` 判定 compact 与
        `_breakpoint` 相同 → 直接 return，连 `after` 都不排，于是整个会话都停在
        regular 两栏布局，违背规格 §6.2「compact … 地图优先」。
        """
        picker = self.build_picker(screen=(1024, 768))
        assert picker._breakpoint == 'compact'
        side = picker._side_panel.grid_configure.call_args.kwargs
        assert (side['row'], side['column'], side['columnspan']) == (2, 0, 2)
        panel = picker._panel
        index, = panel.columnconfigure.call_args.args
        assert (index, panel.columnconfigure.call_args.kwargs['minsize']) == (1, 0)
        assert picker.footer_frame.grid_configure.call_args.kwargs['row'] == 3
        assert picker.canvas.configure.call_args.kwargs == {'width': 240, 'height': 180}
        # 构造完成即已排好，不需要再来一次跨档位拖动。
        picker.canvas.destroy.assert_not_called()

    def test_wide_picker_is_sized_at_construction(self):
        """同一处初始重排也要覆盖 wide：构造期画布就该是 320×240。"""
        picker = self.build_picker(screen=(3840, 2160))
        assert picker._breakpoint == 'wide'
        assert picker.canvas.configure.call_args.kwargs == {'width': 320, 'height': 240}
        index, = picker._panel.columnconfigure.call_args.args
        assert (index, picker._panel.columnconfigure.call_args.kwargs['minsize']) == (1, 420)

    def test_returning_to_the_current_breakpoint_drops_the_pending_job(self):
        """A→B→A：回到当前档位时必须取消挂起的 B 任务。

        当前档位 regular、已为 compact 排了一个任务；随后窗口又被拖回 regular
        宽度。事件判定 regular == 当前档位，若只 `return`，那个 compact 任务会在
        120 ms 后照常执行，把窗口重排成 compact 却停在 regular 宽度上。
        """
        picker = self.build_picker(width=1160)
        picker.after = Mock(side_effect=['job-compact'])
        picker.after_cancel = Mock()
        picker._on_configure(Mock(widget=picker, width=960))     # 排 compact
        picker._on_configure(Mock(widget=picker, width=1160))    # 回到 regular
        picker.after_cancel.assert_called_once_with('job-compact')
        assert picker._reflow_job is None
        assert picker._reflow_level is None
        assert picker._breakpoint == 'regular'                   # 从未离开当前档位
        assert picker.after.call_count == 1                      # 没有排新任务

        planner = self.build_planner(width=1160)
        planner.root.after = Mock(side_effect=['root-job'])
        planner.root.after_cancel = Mock()
        planner._on_configure(Mock(widget=planner.root, width=960))
        planner._on_configure(Mock(widget=planner.root, width=1160))
        planner.root.after_cancel.assert_called_once_with('root-job')
        assert planner._reflow_job is None
        assert planner.root.after.call_count == 1

    def test_a_pending_job_survives_an_unrelated_same_level_event(self):
        """同档位但仍有待执行任务时，不该被无关事件误取消。"""
        picker = self.build_picker(width=1160)
        picker.after = Mock(side_effect=['job-compact'])
        picker.after_cancel = Mock()
        picker._on_configure(Mock(widget=picker, width=960))     # 排 compact
        picker._on_configure(Mock(widget=picker, width=970))     # 仍是 compact 目标
        picker.after_cancel.assert_not_called()
        assert picker._reflow_level == 'compact'

    def test_compact_hub_keeps_four_plus_four_without_moving_buttons(self):
        import launch_hub
        hub, _ = self.build_hub(compact=True)
        rows = launch_hub.hub_rows(launch_hub.hub_actions(has_route=True))
        for row_name in launch_hub.HUB_ROWS:
            assert len(rows[row_name]) == 4
            for action in rows[row_name]:
                assert hub.buttons[action.id].master is getattr(hub, row_name)
        hub._relayout('compact')
        for button in hub.buttons.values():
            for call in button.grid_configure.call_args_list:
                assert 'row' not in call.kwargs and 'column' not in call.kwargs

    def test_hub_grids_only_its_inner_containers(self):
        hub, _ = self.build_hub()
        hub.buttons_frame.columnconfigure.assert_called()
        assert hub.buttons['susu_planner'].master is hub.primary_row
        assert hub.buttons['import_route'].master is hub.transfer_row
        # HubCase 在真实 Toplevel 上 patch 了这四个方法：直接配置 Toplevel 会留痕
        import launch_hub
        launch_hub.tk.Toplevel.rowconfigure.assert_not_called()
        launch_hub.tk.Toplevel.columnconfigure.assert_not_called()
        launch_hub.tk.Toplevel.grid_rowconfigure.assert_not_called()
        launch_hub.tk.Toplevel.grid_columnconfigure.assert_not_called()

    def test_hub_theme_switch_does_not_reflow_or_rebuild_buttons(self):
        hub, _ = self.build_hub()
        before = tuple(hub.buttons.values())
        self.theme_callback_for(hub)(Mock(paper='#334455'))
        hub.configure.assert_any_call(background='#334455')
        assert tuple(hub.buttons.values()) == before
        for button in before:
            button.grid_configure.assert_not_called()

    # ------------------------------------------------------------------
    # B2: the hub had `_relayout` but no runtime Configure binding, and it
    # copied the planner `metrics.breakpoint` instead of classifying its own
    # placed width. Both are fixed here; each case below fails on that diff.
    # ------------------------------------------------------------------
    def test_hub_initial_breakpoint_comes_from_its_own_placed_width(self):
        """1280x720: planner metrics say regular, the hub's 980 wide says compact.

        `metrics_for_screen(1280, 720)` sizes the *planners'* 1160x750 window →
        regular. The hub opens its own 980x560 preset, which is 980 wide →
        compact. Copying `metrics.breakpoint` therefore opens the panel on
        regular spacing that compact alone would tighten.
        """
        hub, _ = self.build_hub(screen=(1280, 720))
        assert hub.metrics.window[0] == 980                 # 自己的预设宽度
        assert hub.metrics.breakpoint == 'regular'          # 注入的 planner 判定
        assert hub._breakpoint == 'compact'                 # 面板按自身宽度判定
        assert hub.footer_wraplength == launch_hub.FOOTER_WRAPLENGTH['compact']

    def test_hub_opens_on_compact_spacing_without_any_configure_event(self):
        """The initial pass must already be compact: no drag is required.

        If construction only recorded `_breakpoint` without spending it, the
        first real `<Configure>` classifies compact == current and returns
        without scheduling anything, so the panel stays on regular spacing for
        the whole session.
        """
        hub, _ = self.build_hub(screen=(1280, 720))
        assert hub._breakpoint == 'compact'
        pad = launch_hub.PADDING['compact']
        for action in launch_hub.HUB_ACTIONS:
            button = hub.buttons[action.id]
            assert button.grid.call_args.kwargs['padx'] == (pad, pad)
            paddings = [call['padding'] for call in button.configure_calls if 'padding' in call]
            widths = [call['width'] for call in button.configure_calls if 'width' in call]
            assert paddings[-1] == launch_hub.BUTTON_PADDING['compact']
            assert widths[-1] == launch_hub.label_cells(action.label)
        assert hub.footer_wraplength == 420
        assert hub.buttons_frame.grid.call_args.kwargs['padx'] == launch_hub.BUTTONS_INSET[0]

    def test_hub_wide_and_regular_screens_keep_four_plus_four(self):
        """The 4+4 grouping is breakpoint-independent; only spacing moves."""
        for screen, level in (((1920, 1080), 'regular'), ((3840, 2160), 'wide')):
            hub, _ = self.build_hub(screen=screen)
            assert hub._breakpoint == level
            for row_name in launch_hub.HUB_ROWS:
                assert len(getattr(hub, row_name).children) == 4

    def test_hub_configure_binding_is_additive(self):
        """`add='+'`: theme.py:679 hangs the HomeGlass repaint on the same event."""
        self.build_hub()
        configure = [call for call in launch_hub.tk.Toplevel.bind.call_args_list
                     if call.args and call.args[0] == '<Configure>']
        assert len(configure) == 1
        assert configure[0].args[1].__name__ == '_on_configure'
        assert configure[0].kwargs.get('add') == '+'

    def test_hub_resizes_into_compact_on_a_configure_event(self):
        """A real resize narrows the window and the debounced job re-tightens."""
        hub, _ = self.build_hub(screen=(1920, 1080))        # regular
        assert hub._breakpoint == 'regular'
        hub.after = Mock(side_effect=['hub-job'])
        hub._on_configure(Mock(widget=hub, width=960))      # 960 逻辑宽 → compact
        hub.after.assert_called_once()
        job = hub.after.call_args.args[1]
        assert hub._breakpoint == 'regular'                 # 去抖：尚未执行
        job()
        assert hub._breakpoint == 'compact'
        pad = launch_hub.PADDING['compact']
        for action in launch_hub.HUB_ACTIONS:
            button = hub.buttons[action.id]
            assert button.grid_configure.call_args.kwargs['padx'] == (pad, pad)
            assert button.configure_calls[-1]['width'] == launch_hub.label_cells(action.label)
        assert hub.footer_status.configure_calls[-1]['wraplength'] == 420
        # 4+4 与按钮位置不受重排影响
        for row_name in launch_hub.HUB_ROWS:
            for action in launch_hub.hub_rows(launch_hub.HUB_ACTIONS)[row_name]:
                assert hub.buttons[action.id].master is getattr(hub, row_name)

    def test_hub_debounce_keeps_only_the_latest_breakpoint(self):
        """compact then wide before the job runs → the panel lands on wide."""
        hub, _ = self.build_hub(screen=(1920, 1080))
        hub.after = Mock(side_effect=['job-compact', 'job-wide'])
        hub.after_cancel = Mock()
        hub._on_configure(Mock(widget=hub, width=960))       # → compact
        hub._on_configure(Mock(widget=hub, width=1600))      # → wide（替换）
        hub.after_cancel.assert_called_once_with('job-compact')
        hub.after.call_args.args[1]()
        assert hub._breakpoint == 'wide'

    def test_hub_same_level_events_stay_coalesced(self):
        """Two events inside one new level still queue exactly one job."""
        hub, _ = self.build_hub(screen=(1920, 1080))
        hub.after = Mock(side_effect=['job-1'])
        hub.after_cancel = Mock()
        hub._on_configure(Mock(widget=hub, width=960))
        hub._on_configure(Mock(widget=hub, width=970))
        hub.after.assert_called_once()
        hub.after_cancel.assert_not_called()

    def test_hub_descendant_configure_events_are_ignored(self):
        """Tk puts the Toplevel path on every child: only its own event counts."""
        hub, _ = self.build_hub(screen=(1920, 1080))
        hub.after = Mock()
        hub._on_configure(Mock(widget=Mock(), width=960))
        hub._on_configure(Mock(widget=hub.buttons['exit'], width=960))
        hub.after.assert_not_called()
        assert hub._breakpoint == 'regular'                  # 后代事件不串档

    def test_hub_returning_to_the_current_breakpoint_drops_the_pending_job(self):
        """A→B→A: the window never left regular, so the queued compact job dies."""
        hub, _ = self.build_hub(screen=(1920, 1080))
        hub.after = Mock(side_effect=['job-compact'])
        hub.after_cancel = Mock()
        hub._on_configure(Mock(widget=hub, width=960))       # 排 compact
        hub._on_configure(Mock(widget=hub, width=1160))      # 回到 regular
        hub.after_cancel.assert_called_once_with('job-compact')
        assert hub._reflow_job is None
        assert hub._reflow_level is None
        assert hub._breakpoint == 'regular'
        assert hub.after.call_count == 1

    def test_hub_reflow_target_uses_the_event_width_not_the_planner_metrics(self):
        """Every classified width goes through the shared `breakpoint_for`."""
        hub, _ = self.build_hub(screen=(1920, 1080))
        for width, level in ((999, 'compact'), (1000, 'regular'),
                             (1499, 'regular'), (1500, 'wide')):
            assert hub._breakpoint_for_window(width) == level
        # 未知/非数值宽度回落到面板自己的放置宽度，而不是 planner 判定
        assert hub._breakpoint_for_window('nonsense') == 'regular'
        assert hub._breakpoint_for_window(0) == 'regular'
        assert hub._breakpoint_for_window(None) == 'regular'  # winfo_width 未映射

    def test_hub_stale_pending_job_never_outlives_a_relayout(self):
        """Running the job clears both fields, so a later event can queue again."""
        hub, _ = self.build_hub(screen=(1920, 1080))
        hub.after = Mock(side_effect=['job-compact', 'job-wide'])
        hub._on_configure(Mock(widget=hub, width=960))
        hub.after.call_args.args[1]()
        assert (hub._reflow_job, hub._reflow_level) == (None, None)
        hub._on_configure(Mock(widget=hub, width=1600))      # 现在可以再排 wide
        assert hub._reflow_level == 'wide'


class PlannerReflow(_ReflowCases, unittest.TestCase):
    pass


class _PlannerHeaderExplorationCases(LegacyCase):
    """Image 3: 导入/导出探索进度 in the legacy header row.

    Order authority: the picker toolbar puts ``导入探索进度`` before
    ``导出探索进度``; the header must match that pairing while keeping every
    other header control in its current left-to-right sequence.
    """

    #: Visual order, re-derived from the existing grid contract (column =
    #: ``len(actions) - 1 - index``): exploration import/export go between the
    #: ZIP export and the rightmost 设置 button, and the rightmost stays at the
    #: highest column so its position is unchanged.
    ORDER = ('素素地图 · 查找资源', '导入 ZIP', '导出 ZIP',
             '导入探索进度', '导出探索进度', '设置')
    #: name → (header label, header attribute, sidebar attribute)
    CONTROL = {
        'import_exploration': ('导入探索进度', 'import_exploration_header_button',
                               'import_exploration_button'),
        'export_exploration': ('导出探索进度', 'export_exploration_header_button',
                               'export_exploration_button'),
    }

    def header_columns(self, planner):
        return {button.options['text']: button.grid.call_args.kwargs['column']
                for button in planner._header_actions}

    def header_control(self, planner, title):
        found = [button for button in planner._header_actions
                 if button.options['text'] == title]
        self.assertEqual(len(found), 1, title)
        return found[0]

    def test_header_holds_six_actions_with_exploration_between_zip_and_settings(self):
        planner = self.build_planner()
        frame = planner.header_actions_frame
        self.assertEqual(len(planner._header_actions), 6)
        self.assertTrue(all(button.master is frame for button in planner._header_actions))
        columns = self.header_columns(planner)
        self.assertEqual(sorted(columns, key=columns.get), list(self.ORDER))
        # 右侧设置按钮位置不变：仍是容器内最高列。
        self.assertEqual(columns['设置'], max(columns.values()))
        # 与 Picker 工具栏一致：导入探索进度 在 导出探索进度 之前。
        self.assertLess(columns['导入探索进度'], columns['导出探索进度'])
        # 顶栏仍只用一个容器，且 compact 时整块下移。
        self.assertEqual((frame.grid.call_args.kwargs['row'],
                          frame.grid.call_args.kwargs['column']), (0, 1))

    def test_header_exploration_buttons_bind_the_app_methods_with_window_ownership(self):
        import functools

        planner = self.build_planner()
        for action_id, (label, attribute, _sidebar) in self.CONTROL.items():
            with self.subTest(action=action_id):
                button = self.header_control(planner, label)
                self.assertIs(getattr(planner, attribute), button)   # 独立的顶栏引用
                # 对话框归属本窗口：绑的是以 root 为 parent 的 partial，而不是裸方法
                # （裸方法会回落到 _dialog_parent）。不比较 Mock 的身份。
                command = button.options['command']
                self.assertIsInstance(command, functools.partial)
                # 绑定方法每次取值都是新对象：按相等性比较，不按同一性。
                self.assertEqual(command.func, getattr(planner, action_id))
                self.assertEqual(command.args, ())
                self.assertEqual(command.keywords, {'parent': planner.root})

    def test_sidebar_equivalents_are_preserved_and_share_the_same_handlers(self):
        planner = self.build_planner()
        # 侧栏行保留原属性名，且仍直接绑 App 的同一方法（绑定方法比较相等性）。
        self.assertEqual(planner.import_exploration_button.options['command'],
                         planner.import_exploration)
        self.assertEqual(planner.export_exploration_button.options['command'],
                         planner.export_exploration)
        # 顶栏使用独立引用：不覆盖侧栏属性，侧栏按钮也没有被搬进顶栏容器。
        for _action_id, (label, attribute, sidebar) in self.CONTROL.items():
            header = getattr(planner, attribute)
            self.assertIsNot(header, getattr(planner, sidebar))
            self.assertIs(header.master, planner.header_actions_frame)
            self.assertIsNot(getattr(planner, sidebar).master,
                             planner.header_actions_frame)
        # 创建顺序（_header_actions）仍是「设置」在前，视觉列号由列号反写决定。
        self.assertEqual([button.options['text'] for button in planner._header_actions],
                         ['设置', '导出探索进度', '导入探索进度', '导出 ZIP', '导入 ZIP',
                          '素素地图 · 查找资源'])

    def test_compact_wraps_six_header_actions_without_clipping_or_overlap(self):
        from headless_fixtures import CELL_PX, requested_cells

        planner = self.build_planner(width=960)                  # 真实 build() → compact
        self.assertEqual(planner._breakpoint, 'compact')
        frame = planner.header_actions_frame
        # 不被截断：标签逐字、不换行；紧凑档不得把标签的 -width 改小（改小 = 截断）。
        widths = []
        for button in planner._header_actions:
            with self.subTest(label=button.options['text']):
                self.assertNotIn('\n', button.options['text'])
                shrunken = [call.kwargs['width'] for call in button.configure.call_args_list
                            if 'width' in call.kwargs and call.kwargs['width'] < 0]
                self.assertEqual(shrunken, [], 'compact must not shrink a header label')
                widths.append(requested_cells(button) * CELL_PX)
        # 折行判据：六项自然宽度之和超过 compact 一行可用宽度（窗口 960 逻辑宽，
        # 扣掉侧栏与每项内边距），所以六项不可能同处一行而不被截断。
        budget = 960 - susu_ui.SIDEBAR['compact'] - len(widths) * 2 * CELL_PX
        self.assertGreater(sum(widths), budget,
                           'six verbatim labels cannot share one compact row')
        # 紧凑 3x2：前 3 项（index 0..2，即设置/导出探索/导入探索）留在首行，
        # 后 3 项折到第二行；六项列号彼此唯一，因此不会重叠。
        rows = [button.grid_configure.call_args.kwargs['row']
                for button in planner._header_actions]
        self.assertEqual(rows, [0, 0, 0, 1, 1, 1])
        columns = [button.grid_configure.call_args.kwargs['column']
                   for button in planner._header_actions]
        self.assertEqual(len(columns), len(set(columns)))
        self.assertEqual(frame.grid_configure.call_args.kwargs['sticky'], 'ew')
        self.assertEqual(frame.grid_configure.call_args.kwargs['columnspan'], 2)
        # 六项仍在一个容器里，折行不是隐藏、也不是换父控件。
        for button in planner._header_actions:
            self.assertIs(button.master, frame)
            button.grid_remove.assert_not_called()

    def test_regular_and_wide_keep_the_header_on_one_row_without_rebuilding(self):
        for width, level in ((1160, 'regular'), (1680, 'wide')):
            with self.subTest(width=width):
                planner = self.build_planner(width=width)
                self.assertEqual(planner._breakpoint, level)
                frame = planner.header_actions_frame
                before = tuple(planner._header_actions)
                # regular/wide：重排后仍是单行，列号与构造期一致。
                for level_ in ('compact', 'regular', 'wide'):
                    planner._relayout(level_)
                self.assertEqual(tuple(planner._header_actions), before)   # 不重建
                self.assertEqual(frame.grid_configure.call_args.kwargs['row'], 0)
                self.assertEqual(frame.grid_configure.call_args.kwargs['column'], 1)
                self.assertEqual([button.grid_configure.call_args.kwargs['row']
                                  for button in planner._header_actions], [0] * 6)
                self.assertEqual([button.grid.call_args.kwargs['column']
                                  for button in planner._header_actions],
                                 [5, 4, 3, 2, 1, 0])                       # 位置不变

    def test_header_exploration_buttons_sit_in_the_header_only(self):
        planner = self.build_planner()
        self.assertNotIn(planner.import_exploration_header_button, planner.route_buttons)
        self.assertNotIn(planner.export_exploration_header_button, planner.route_buttons)
        for button in (planner.import_exploration_header_button,
                       planner.export_exploration_header_button):
            self.assertIs(button.master, planner.header_actions_frame)
            self.assertNotIn(button, planner._toolbar_controls)     # 不在 map 工具栏里
        self.assertEqual(len(planner.route_buttons), len(set(planner.route_buttons)))


class PlannerHeaderExploration(_PlannerHeaderExplorationCases, unittest.TestCase):
    pass