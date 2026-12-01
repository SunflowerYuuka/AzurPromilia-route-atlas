import importlib.util
import tempfile
import tkinter as tk
import unittest
from pathlib import Path
from PIL import Image


class SusuPickerSmoke(unittest.TestCase):
    def setUp(self):
        self.assertIsNotNone(importlib.util.find_spec('susu_ui'), 'missing picker module')
        from susu_ui import choose_points
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        image = Path(tmp.name) / 'map.png'
        Image.new('RGB', (200, 100), 'navy').save(image)
        self.root = tk.Tk()
        self.addCleanup(self.root.destroy)
        self.calls = []
        self.points = [dict(id=i, name=n, category=c, x=x, y=50)
                       for i, n, c, x in [(1, '蓝花', '植物', 30), (2, '蓝矿', '矿物', 100), (3, '绿花', '植物', 170)]]
        self.areas = [dict(id=i, name=f'区域{i}', version='1', image=image, width=200, height=100,
                           points=self.points if i == 1 else []) for i in (1, 2)]
        self.root.withdraw()
        self.navigation = []
        self.actions = []
        self.win = choose_points(self.root, self.areas, lambda *args: self.calls.append(args),
                                 on_navigate=lambda *args: self.navigation.append(args),
                                 on_legacy=lambda: self.actions.append('legacy'),
                                 on_exit=lambda: self.actions.append('exit'))
        self.root.update()

    def category(self, name):
        w = self.win
        if not w.category_popup or not w.category_popup.winfo_exists():
            w.category_button.invoke()
            self.root.update()
        w.category_checks[name].invoke()

    def click(self, x, y):
        for event in ('<ButtonPress-1>', '<ButtonRelease-1>'):
            self.win.canvas.event_generate(event, x=x, y=y)

    def test_left_drag_never_adds_even_after_returning_to_press_position(self):
        w = self.win
        w.modes.select(1)
        self.root.update()
        canvas = w.canvas
        x, y = canvas.winfo_width()//2, canvas.winfo_height()//2
        canvas.event_generate('<ButtonPress-1>', x=x, y=y)
        self.assertEqual(w.chosen, [])
        canvas.event_generate('<B1-Motion>', x=x+30, y=y+12)
        self.assertEqual((w.pan_x, w.pan_y), (30, 12))
        canvas.event_generate('<ButtonRelease-1>', x=x, y=y)
        self.assertEqual(w.chosen, [])
        self.click(x, y)
        self.assertEqual(len(w.chosen), 1)

    def test_filter_pick_map_order_remove_undo_and_submit(self):
        w = self.win
        self.assertTrue(w.create_button.instate(['disabled']))
        self.assertTrue(w.winfo_viewable())
        self.assertIsNone(w.grab_current())
        self.assertEqual(w.results.size(), 0)
        self.category('植物')
        self.assertEqual(w.results.size(), 2)
        w.search.insert(0, '绿')
        self.assertEqual(w.results.size(), 1)
        self.assertIn('绿花', w.results.get(0))
        w.results.selection_set(0)
        w.add_button.invoke()
        w.search.delete(0, 'end')
        self.category('矿物')
        self.assertEqual(w.results.size(), 3)
        # Finish multi-selection and let the window manager settle before map input.
        w.category_button.invoke()
        self.root.update()
        self.assertIsNone(w.category_popup)
        self.assertIsNone(w.grab_current())
        self.assertTrue(w.canvas.winfo_viewable())
        # Click the other two pins on the centered, aspect-fitted map.
        x0, y0, x1, y1 = w.canvas.bbox('basemap')
        for ratio in (.15, .5):
            self.click(round(x0+(x1-x0)*ratio), (y0+y1)//2)
        self.assertEqual(w.route.size(), 3)
        self.assertTrue(w.canvas.find_withtag('route_line'))
        w.route.selection_set(1)
        w.remove_button.invoke()
        self.assertIn('蓝矿', w.route.get(1))
        w.undo_button.invoke()
        self.assertEqual(w.route.size(), 1)
        w.results.selection_set(0)
        w.add_button.invoke()
        w.name.insert(0, '  采花  ')
        w.create_button.invoke()
        self.assertEqual(self.calls, [(self.areas[0], '采花', [self.points[2], self.points[0]])])
        self.assertTrue(w.winfo_exists())

    def test_mixed_route_survives_modes_zoom_pan_and_navigation(self):
        w = self.win
        self.category('植物')
        w.results.selection_set(0)
        w.add_button.invoke()
        self.category('植物')
        self.assertEqual(w.results.size(), 0)
        w.modes.select(1)
        self.root.update()
        left, top, right, bottom = w.canvas.bbox('basemap')
        cx, cy = (left+right)//2, (top+bottom)//2
        w.canvas.event_generate('<MouseWheel>', delta=120, x=cx, y=cy)
        zoomed = w.transform[2]
        self.assertGreater(zoomed, (right-left)/200)
        w.canvas.event_generate('<ButtonPress-3>', x=cx, y=cy)
        w.canvas.event_generate('<B3-Motion>', x=cx+24, y=cy+12)
        for _ in range(2):
            self.click(cx+24, cy+12)
        first, second = w.chosen[1:]
        self.assertEqual(first['type'], 'waypoint')
        self.assertNotEqual(first['id'], second['id'])
        self.assertAlmostEqual(first['x'], 100, delta=1)
        self.assertAlmostEqual(first['y'], 50, delta=1)
        w.modes.select(0)
        self.root.update()
        w.name.insert(0, '  混合路线  ')
        w.navigate_button.invoke()
        self.assertEqual(self.navigation, [(self.areas[0], '混合路线', [self.points[0], first, second])])
        self.assertTrue(w.winfo_viewable())
        w.legacy_button.invoke()
        w.tk.call(w.protocol('WM_DELETE_WINDOW'))
        self.assertEqual(self.actions, ['legacy', 'exit'])

    def test_long_category_popup_scrolls_and_keeps_multiple_checks(self):
        w = self.win
        self.areas[1]['points'] = [dict(id=i, name=f'资源{i}', category=f'类别{i:02}', x=i, y=2)
                                   for i in range(40)]
        w.area_menu.current(1)
        w.area_menu.event_generate('<<ComboboxSelected>>')
        self.root.update()
        self.category('类别00')
        popup = w.category_popup
        first, last = w.category_checks['类别00'], w.category_checks['类别39']
        start = first.winfo_rooty()
        for _ in range(80):
            first.event_generate('<MouseWheel>', delta=-120)
        self.root.update()
        self.assertLess(first.winfo_rooty(), start)
        self.assertLess(last.winfo_rooty(), popup.winfo_rooty()+popup.winfo_height())
        last.invoke()
        self.assertEqual(w.results.size(), 2)
        self.assertIn('已选 2', w.category_text.get())
        popup.focus_force()  # Synthetic key events require the test window to own focus.
        self.root.update()
        popup.event_generate('<Escape>')
        self.root.update()
        self.assertFalse(popup.winfo_exists())
        w.category_button.invoke()
        self.assertTrue(w.category_vars['类别39'].get())

    def test_mark_unmark_hide_and_refresh_catalog_resource(self):
        from susu_ui import choose_points
        self.win.destroy()
        explored = set()

        def update(area, point, value):
            key = area['id'], point['id']
            (explored.add if value else explored.discard)(key)

        w = self.win = choose_points(self.root, self.areas, lambda *_: None,
                                     is_explored=lambda a, p: (a['id'], p['id']) in explored,
                                     on_explored=update)
        self.root.update()
        self.category('植物')
        w.results.selection_set(0)
        w.results.event_generate('<<ListboxSelect>>')
        w.explored_button.invoke()
        self.assertEqual(explored, {(1, 1)})
        self.assertTrue(w.results.get(0).startswith('✓'))
        self.assertTrue(w.canvas.find_withtag('explored_pin'))
        w.explored_button.invoke()
        self.assertEqual(explored, set())
        explored.add((1, 1))
        w.refresh_explored()
        w.hide_button.invoke()
        self.assertEqual(w.visible, [self.points[2]])
        self.assertFalse(w.canvas.find_withtag('explored_pin'))
        w.hide_button.invoke()
        self.assertTrue(w.results.get(0).startswith('✓'))

    def test_switch_areas_keeps_separate_drafts(self):
        w = self.win
        self.category('植物')
        w.results.selection_set(0)
        w.add_button.invoke()
        w.name.insert(0, '采花')
        for index in (1, 0):
            w.area_menu.current(index)
            w.area_menu.event_generate('<<ComboboxSelected>>')
            self.root.update()
            self.assertEqual(w.route.size(), 0 if index else 1)
            self.assertEqual(w.name.get(), '' if index else '采花')


if __name__ == '__main__':
    unittest.main()
