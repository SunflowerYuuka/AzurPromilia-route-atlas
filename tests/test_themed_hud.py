"""Exercise the navigation HUD with a fake Tk surface; no windows or workers."""
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from PIL import Image

import overlay
from theme import ThemeManager, theme_manager


class Canvas:
    def __init__(self, parent, **options):
        self.items = {}
        self.serial = 0
        self.options = options

    width, height = 240, 160

    def winfo_width(self): return self.width
    def winfo_height(self): return self.height
    def pack(self, **options): pass
    def bind(self, *args, **options): pass
    def configure(self, **options): self.options.update(options)
    def delete(self, tag):
        if tag == 'all':
            self.items.clear()
        else:
            del self.items[tag]

    def coords(self, item, *coords):
        kind, _, options = self.items[item]
        self.items[item] = (kind, coords, options)

    def _add(self, kind, coords, options):
        self.serial += 1
        self.items[self.serial] = (kind, coords, options)
        return self.serial

    def create_text(self, *coords, **options): return self._add('text', coords, options)
    def create_rectangle(self, *coords, **options): return self._add('rectangle', coords, options)
    def create_polygon(self, *coords, **options): return self._add('polygon', coords, options)
    def create_oval(self, *coords, **options): return self._add('oval', coords, options)
    def create_line(self, *coords, **options): return self._add('line', coords, options)
    def create_image(self, *coords, **options): return self._add('image', coords, options)

    def itemconfigure(self, item, **options): self.items[item][2].update(options)
    def tag_lower(self, item, above): pass

    def bbox(self, item):
        _, (x, y), options = self.items[item]
        text = options['text']
        px = abs(options['font'][1])
        width = sum(px if ord(ch) > 127 else (px + 1) // 2 for ch in text) + 2
        left = x - width if options['anchor'] == 'e' else x
        return left, y - px // 2, left + width, y + px // 2 + 1

    def texts(self):
        return {options['text']: item for item, (kind, _, options) in self.items.items() if kind == 'text'}

    def action_shapes(self):
        return {tag: (coords, options) for kind, coords, options in self.items.values() if kind == 'polygon'
                for tag in options.get('tags', ()) if tag.startswith('act:')}


class ThemedHudTest(unittest.TestCase):
    def test_heading_status_matrix(self):
        display = getattr(overlay, 'hud_tracking_display', None)
        self.assertIsNotNone(display, 'HUD needs a shared status/arrow decision')
        for status, enabled, heading, expires, expected in (
            ('已定位', False, 0., 11., ('locked', '已定位', False)),
            ('已定位', True, 0., 11., ('locked', '已定位', True)),
            ('已定位', True, None, 11., ('locked', '已定位 · 朝向未识别', False)),
            ('已定位', True, float('nan'), 11., ('locked', '已定位 · 朝向未识别', False)),
            ('已定位', True, 0., None, ('locked', '已定位 · 朝向未识别', False)),
            ('已定位', True, 0., 10., ('locked', '已定位 · 朝向未识别', False)),
            ('定位中 · 请重新校准', True, 0., 11., ('searching', '定位中 · 请重新校准', False)),
            ('取景已更新 · 正在重新定位', True, 0., 11., ('searching', '取景已更新 · 正在重新定位', False)),
            ('已暂停 · 请切回游戏', True, 0., 11., ('paused', '已暂停 · 请切回游戏', False)),
            ('窗口取景暂无新画面', True, 0., 11., ('paused', '窗口取景暂无新画面', False)),
        ):
            with self.subTest(status=status, enabled=enabled, heading=heading, expires=expires):
                self.assertEqual(display(status, enabled, heading, expires, 10.), expected)

    def navigator(self, **settings):
        root = Mock()
        root._root.return_value = root
        root._azur_theme_manager = None
        self.enterContext(patch('theme.ttk.Style')).return_value.layout.return_value = [('fake', {})]
        self.enterContext(patch.object(ThemeManager, '_apply_styles'))  # Native ttk only.
        self.enterContext(patch.object(overlay, 'tk', SimpleNamespace(
            Canvas=Canvas, Toplevel=lambda *args, **kw: Mock(winfo_viewable=lambda: False),
            Button=Mock())))
        self.enterContext(patch.object(overlay, 'WINDOWS', False))  # Do not register real platform hotkeys.
        self.enterContext(patch.object(overlay, 'threading', SimpleNamespace(Thread=Mock(), Event=Mock())))
        self.enterContext(patch.object(overlay.ImageTk, 'PhotoImage', side_effect=lambda image, master: image))
        route = {'mode': 'target_navigation', 'progress': ['done'], 'points': [
            dict(x=160, y=160, name='previous'), dict(x=200, y=200, name='preview', images=['preview.png'])]}
        nav = overlay.Navigator(root, route, Image.new('RGB', (400, 400)), None, None, Mock(),
                                {'geometry': '240x160+0+0', 'show_character_heading': True, **settings},
                                target=Mock(witness=SimpleNamespace(foreground_epoch=lambda *_: None)))
        nav.position, nav.status = (201, 200), '已定位'
        nav.diagnostic = overlay.TrackingDiagnostic('no_frame', 12, 52)
        return root, nav

    def test_fallback_ignores_unknown_actions_without_overriding_shortcuts(self):
        keys = {'interact': 'Ctrl+F9', 'future_action': 'Ctrl+F9', 'future_other': 'F22'}
        _, nav = self.navigator(keys=keys)
        bindings = dict(call.args for call in nav.hud.bind.call_args_list)
        self.assertNotIn('<F22>', bindings)
        self.assertNotIn('<F9>', bindings)
        self.assertTrue(nav.interactive)
        bindings['<Control-F9>'](None)
        self.assertFalse(nav.interactive, 'the supported shortcut must still dispatch interact')
        self.assertEqual(keys, {'interact': 'Ctrl+F9', 'future_action': 'Ctrl+F9', 'future_other': 'F22'})

    def test_narrow_hud_prefers_status_and_keeps_actions(self):
        _, nav = self.navigator()
        c = nav.canvas
        lights = []
        for status, text in [('已定位', '已定位 · 朝向未识别'), ('定位中', '定位中'), ('已暂停', '已暂停')]:
            with self.subTest(status=status):
                nav.status = status
                nav._draw()
                texts = c.texts()
                self.assertIn(text, texts)
                self.assertIn('退出 ×', texts)
                if status == '已定位':
                    self.assertIn('已到达 · 查看参考图（1）', texts)
                diagnosis = next(label for label in texts if label.startswith('无新帧'))
                _, main_y = c.items[texts[text]][1]
                _, diagnostic_y = c.items[texts[diagnosis]][1]
                self.assertLess(main_y, diagnostic_y)
                lights.append(next(options['fill'] for _, _, options in c.items.values()
                                   if 'hud:status-light' in options.get('tags', ())))
                shapes = c.action_shapes()
                expected = {'act:close', 'act:interact'}
                if status == '已定位':
                    expected.add('act:view')
                self.assertEqual(set(shapes), expected)
                x1, _, x2, _ = c.bbox(texts[text])
                self.assertGreaterEqual(x1, 0)
                self.assertLess(x2, min(shapes['act:close'][0][::2]))
        self.assertEqual(len(set(lights)), 3)

    def test_narrow_hud_keeps_actionable_status_before_diagnostics(self):
        _, nav = self.navigator()
        for status, instruction in (
            ('取景已更新 · 正在重新定位', '正在重新定位'),
            ('已暂停 · 窗口过小或取景越界，请调整窗口或导航设置', '请调整窗口或导航设置'),
            ('小地图取景超出录像画面，请重新设置', '请重新设置'),
        ):
            with self.subTest(status=status):
                nav.status = status
                nav._draw()
                rows = [(coords[1], options['text']) for kind, coords, options in nav.canvas.items.values()
                        if kind == 'text' and 'hud:status' in options.get('tags', ())]
                visible = ''.join(text for _, text in sorted(rows))
                self.assertIn(status.split(' · ')[0].split('，')[0], visible)
                self.assertIn(instruction, visible)
                diagnostics = [coords[1] for kind, coords, options in nav.canvas.items.values()
                               if kind == 'text' and 'hud:diagnostic' in options.get('tags', ())]
                if diagnostics:
                    self.assertLess(max(y for y, _ in rows), min(diagnostics))

    def test_view_shortcut_retains_full_text_without_overlapping_action(self):
        _, nav = self.navigator()
        canvas = nav.canvas
        for width, height in ((240, 160), (360, 300)):
            for key, display in [('F10', 'F10'), ('Ctrl+F10', 'Ctrl+F10'),
                                 ('Ctrl+F' + '0' * 40 + '10', 'Ctrl+F10'), (7, '7')]:
                with self.subTest(width=width, key=key):
                    nav.keys['view'] = key
                    canvas.width, canvas.height = width, height
                    nav._draw()
                    texts = canvas.texts()
                    self.assertIn(display, texts)
                    self.assertEqual(nav.keys['view'], key)
                    label = next(text for text in texts if text.startswith('已到达 · 查看参考图'))
                    self.assertLess(canvas.bbox(texts[label])[2], canvas.bbox(texts[display])[0])
                    self.assertLess(canvas.bbox(texts[display])[2], width)

    def test_lamps_and_status_text_contrast_with_each_theme_header(self):
        def luminance(color):
            channels = [int(color[i:i+2], 16) / 255 for i in (1, 3, 5)]
            linear = [v / 12.92 if v <= .04045 else ((v + .055) / 1.055) ** 2.4 for v in channels]
            return sum(v * w for v, w in zip(linear, (.2126, .7152, .0722)))

        root, nav = self.navigator()
        for theme_id in ('a', 'b', 'c', 'd'):
            manager = theme_manager(root)
            manager.set_theme(theme_id)
            for status in ('已定位', '定位中', '已暂停'):
                with self.subTest(theme=theme_id, status=status):
                    nav.status = status
                    nav._draw()
                    items = {tag: options for _, _, options in nav.canvas.items.values()
                             for tag in options.get('tags', ())}
                    for tag, minimum in (('hud:status-light', 3), ('hud:status', 4.5)):
                        colors = items[tag]['fill'], manager.current.heading
                        lo, hi = sorted(map(luminance, colors))
                        self.assertGreaterEqual((hi + .05) / (lo + .05), minimum)

    def test_live_theme_change_preserves_hud_progress(self):
        root, nav = self.navigator()
        nav._draw()
        cached = nav.cached_map, nav.photo, nav.base.serial
        session, position, steps = nav.session, nav.position, nav.steps
        target = nav._target()[1]
        windows = nav.hud, nav.canvas, nav.background
        for theme_id in ('b', 'c', 'd', 'a'):
            with self.subTest(theme=theme_id):
                previous = nav.canvas.serial
                manager = theme_manager(root)
                manager.set_theme(theme_id)
                self.assertGreater(nav.canvas.serial, previous, 'an already-open HUD must repaint immediately')
                self.assertEqual(nav.canvas.action_shapes()['act:view'][1]['fill'], manager.current.accent)
                self.assertEqual((nav.hud, nav.canvas, nav.background), windows)
                self.assertEqual((nav.cached_map, nav.photo, nav.base.serial), cached)
                self.assertIs(nav.photo, cached[1])
                self.assertIs(nav.position, position)
                self.assertIs(nav.session, session)
                self.assertIs(nav.steps, steps)
                self.assertIs(nav._target()[1], target)
                self.assertEqual((nav.session.index, nav.route['progress']), (1, ['done']))
