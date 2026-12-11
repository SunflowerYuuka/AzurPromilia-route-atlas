"""Task 1 contracts exercised against real Tk widgets and a local map fixture."""
import tempfile
import tkinter as tk
import unittest
from pathlib import Path
from tkinter import ttk
from types import SimpleNamespace
from unittest.mock import Mock, patch

from PIL import Image

import app
import theme
from routes import Library, ROUTE_FOLLOWING
from susu_ui import choose_points


class ComboboxPopdownThemes(unittest.TestCase):
    def test_recolors_only_already_created_tcl_popdown(self):
        # Tk's lazy listbox exists in Tcl only; avoid starting any Tk windows.
        popdown = '.frame.area.popdown.f.l'
        listbox = {'-background': 'old', '-foreground': 'old', '-selectbackground': 'old',
                   '-selectforeground': 'old', 'curselection': (1,), 'active': 1}
        children = {'.': ('.frame',), '.frame': ('.frame.area', '.frame.search', '.frame.new')}
        classes = {'.frame': 'TFrame', '.frame.area': 'TCombobox',
                   '.frame.search': 'TEntry', '.frame.new': 'TCombobox'}

        def tcl(*args):
            if args[:2] == ('winfo', 'children'):
                return children.get(args[2], ())
            if args[:2] == ('winfo', 'class'):
                return classes[args[2]]
            if args[:2] == ('winfo', 'exists'):
                return int(args[2] == popdown)
            if args[:2] == (popdown, 'configure'):
                listbox.update(zip(args[2::2], args[3::2]))
                return ''
            self.fail(f'unexpected Tcl command: {args}')

        root = Mock()
        root.__str__ = Mock(return_value='.')
        root.tk.call.side_effect = tcl
        root.tk.splitlist.side_effect = tuple
        root.tk.getboolean.side_effect = bool
        with patch.object(theme.ttk, 'Style') as styles, patch.object(theme.ThemeManager, '_style_checkbutton'), \
                patch.object(theme.ThemeManager, '_button_border'):
            styles.return_value.layout.side_effect = lambda name, *args: [(name, {})]
            manager = theme.ThemeManager(root)
            manager.set_theme('b')
        self.assertEqual(listbox, {'-background': '#222f4e', '-foreground': '#e6f0ff',
                                   '-selectbackground': '#78e1ed', '-selectforeground': '#12263b',
                                   'curselection': (1,), 'active': 1})


def write_planner_fixture(base):
    image = base / 'map.png'
    map_info = dict(id='base', version='1', width=1000, height=500)
    Image.new('RGB', (map_info['width'], map_info['height']), 'navy').save(image)
    (base / 'map-source.json').write_text('{"map_id":"base","version":"1"}', encoding='utf-8')
    (base / 'settings.json').write_text('{"theme":"c"}', encoding='utf-8')
    # Settings mark this library initialized, so App will not seed the sample.
    route = dict(id='theme-fixture', name='Theme fixture', map=map_info,
                 mode=ROUTE_FOLLOWING, progress=[], points=[
        dict(id='plant', name='Plant', type='resource', x=140, y=90),
        dict(id='waypoint', name='Waypoint', type='waypoint', x=320, y=210),
    ])
    Library(base, map_info).save(route)
    return image


class PlannerThemeFixture(unittest.TestCase):
    def test_shared_fixture_loads_and_draws_a_route_line_without_tk(self):
        base = Path(self.enterContext(tempfile.TemporaryDirectory()))
        write_planner_fixture(base)
        canvas = Mock(winfo_width=lambda: 1000, winfo_height=lambda: 500)

        def build(planner):
            # Stand in for the UI surface only; App still loads, selects and draws the route.
            planner.canvas = canvas
            planner.list = Mock(curselection=lambda: ())
            planner.source_label = Mock()
            planner.combo = Mock()
            planner.route_buttons = []
            planner.route_mode = Mock(winfo_children=lambda: ())

        with (patch.object(app, 'ASSETS', base), patch.object(app, 'DATA', base),
              patch('susu_data.areas', return_value=[]), patch.object(app, 'theme_manager'),
              patch.object(app, 'tk', SimpleNamespace(StringVar=Mock())),
              patch.object(app.App, 'build', build), patch.object(app.App, '_paint_basemap')):
            root = Mock()
            root.winfo_screenwidth.return_value = 1920
            root.winfo_screenheight.return_value = 1080
            root.winfo_fpixels.return_value = 96
            planner = app.App(root)

        self.assertIsNotNone(planner.route, 'theme fixture must provide an explicit saved route')
        self.assertEqual([route['id'] for route in planner.items], ['theme-fixture'])
        self.assertEqual(planner.route['map'], planner.map_info)
        self.assertGreater(canvas.create_line.call_count, 0)
        line = canvas.create_line.call_args
        self.assertEqual(line.args, (140., 90., 320., 210.))
        self.assertEqual(line.kwargs['tags'], 'route_line')
        self.assertEqual((base / 'settings.json').read_text(encoding='utf-8'), '{"theme":"c"}')


class UIThemes(unittest.TestCase):
    def setUp(self):
        self.root = tk.Tk()
        self.addCleanup(self.root.destroy)

    def test_theme_defaults_and_distinct_styles(self):
        self.assertTrue(callable(getattr(theme, 'theme_for', None)), 'missing palette lookup')
        for value in (None, '', [], {}, 'unknown'):
            self.assertEqual(theme.theme_for(value).id, 'a')
        manager = theme.theme_manager(self.root)
        colors, decorations, names = set(), set(), set()
        for theme_id in 'abcd':
            palette = theme.theme_for(theme_id)
            self.assertEqual(palette.id, theme_id)
            names.add(palette.name)
            decorations.add(palette.decoration)
            manager.set_theme(theme_id)
            colors.add(self.root.cget('background'))
        self.assertEqual((len(colors), len(decorations), len(names)), (4, 4, 4))
        theme.apply_theme(self.root)
        self.assertEqual(manager.current.id, 'd')
        other_root = tk.Tk()
        try:
            self.assertEqual(theme.theme_manager(other_root).current.id, 'a')
        finally:
            other_root.destroy()

    def test_updates_existing_and_new_widgets_without_rebuilding(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        base = Path(directory.name)
        image = write_planner_fixture(base)
        pin = dict(id=11, name='Plant', category='Plants', x=140, y=90)
        area = dict(id='first', name='First', image=image, version='v', width=1000,
                    height=500, points=[pin])
        with patch.object(app, 'ASSETS', base), patch.object(app, 'DATA', base), patch('susu_data.areas', return_value=[area]):
            planner = app.App(self.root)
        self.assertTrue(callable(getattr(theme, 'theme_manager', None)), 'missing live theme manager')
        manager = theme.theme_manager(self.root)
        self.assertEqual(manager.current.id, 'c')
        planner.search_catalog()
        home = planner.home
        self.root.update()
        planner.show_legacy()
        self.root.update()
        planner.list.selection_set(1)
        home._append(pin)
        home.route_name.set('Draft name')
        home.route.selection_set(0)
        home.zoom = 1.5
        home.pan_x = 17
        home._draw()
        widgets = (home.canvas, home.route, planner.canvas, planner.list)
        paths = tuple(str(w) for w in widgets)
        selections = home.route.curselection(), planner.list.curselection()
        positions = home.transform, planner.transform()
        settings = (base / 'settings.json').read_bytes()
        original = tuple(w.cget('background') for w in widgets)
        line, = planner.canvas.find_withtag('route_line')
        route_line = planner.canvas.coords(line), planner.canvas.itemcget(line, 'fill')
        center = planner.canvas.winfo_width() // 2, planner.canvas.winfo_height() // 2
        source_pixel = self.root.tk.call(str(planner.photo), 'get', *center)
        lifecycle = []
        probe = tk.Frame(home)
        manager.bind(probe, lambda t: lifecycle.append(t.id))
        tk.Frame(probe).destroy()  # Must not unregister the parent's callback.
        manager.set_theme('b')
        probe.destroy()
        fresh = choose_points(home, [area], lambda *_: None)
        self.root.update()
        self.assertIs(theme.theme_manager(fresh), manager)
        colors = tuple(w.cget('background') for w in widgets)
        self.assertTrue(all(old != new for old, new in zip(original, colors)))
        self.assertEqual(colors, (fresh.canvas.cget('background'), fresh.route.cget('background')) * 2)
        self.assertEqual(tuple(str(w) for w in (home.canvas, home.route, planner.canvas, planner.list)), paths)
        self.assertEqual((home.route.curselection(), planner.list.curselection()), selections)
        self.assertEqual((home.transform, planner.transform()), positions)
        self.assertEqual(planner.canvas.find_withtag('route_line'), (line,))
        self.assertEqual((planner.canvas.coords(line), planner.canvas.itemcget(line, 'fill')), route_line)
        self.assertEqual(self.root.tk.call(str(planner.photo), 'get', *center), source_pixel)
        self.assertEqual((home.route_name.get(), home.chosen), ('Draft name', [pin]))
        self.assertEqual((base / 'settings.json').read_bytes(), settings)
        for theme_id in 'dacb':
            manager.set_theme(theme_id)
            self.root.update_idletasks()
        self.assertEqual(lifecycle, ['c', 'b'])
        home._categories()
        check = home.category_checks['Plants']
        self.assertIsInstance(check, ttk.Checkbutton)  # Same ✓ indicator as the main form.
        check.invoke()
        self.assertTrue(home.category_vars['Plants'].get())
        self.assertTrue(check.instate(['selected']))

    def test_checkbox_uses_shared_check_indicator_and_keeps_its_variable(self):
        manager = theme.theme_manager(self.root)
        value = tk.BooleanVar(self.root, value=False)
        check = ttk.Checkbutton(self.root, text='Hide visited', variable=value)
        check.pack()
        self.root.update()
        for theme_id in 'abcd':
            with self.subTest(theme=theme_id):
                manager.set_theme(theme_id)
                self.root.update()
                indicator = check.identify(9, check.winfo_height() // 2)
                self.assertTrue(indicator.endswith('.checkmark'), indicator)
                value.set(False)
                self.assertFalse(check.instate(['selected']))
                check.invoke()
                self.assertTrue(check.instate(['selected']))
                self.assertTrue(value.get())
                check.state(['disabled'])
                check.invoke()
                self.assertTrue(check.instate(['selected', 'disabled']))
                self.assertTrue(value.get())
                check.state(['!disabled'])

    def test_button_style_retains_keyboard_and_disabled_state(self):
        self.assertTrue(callable(getattr(theme, 'theme_manager', None)), 'missing themed button styles')
        manager = theme.theme_manager(self.root)
        style = ttk.Style(self.root)
        calls = []
        secondary = ttk.Button(self.root, text='Cancel', command=lambda: calls.append('cancel'))
        primary = ttk.Button(self.root, text='Start', style='Accent.TButton', command=lambda: calls.append('start'))
        secondary.pack()
        primary.pack()
        self.root.update()
        secondary.focus_force()
        self.root.update()

        def border(button):
            return button.identify(button.winfo_width() - 5, button.winfo_height() // 2)

        first_borders = border(secondary), border(primary)
        self.assertTrue(all('border' in name.lower() and name != 'Button.border' for name in first_borders))
        self.assertNotEqual(*first_borders)
        self.assertEqual(secondary.bindtags()[1], 'TButton')
        self.assertEqual(primary.bindtags()[1], 'TButton')
        primary.state(['disabled'])
        manager.set_theme('b')
        self.root.update()
        self.assertNotEqual((border(secondary), border(primary)), first_borders)
        self.assertTrue(secondary.instate(['focus']))
        self.assertEqual(self.root.focus_get(), secondary)
        self.assertNotEqual(style.lookup('Accent.TButton', 'foreground', ('disabled',)),
                            style.lookup('Accent.TButton', 'foreground'))
        secondary.event_generate('<KeyPress-space>')
        secondary.event_generate('<KeyRelease-space>')
        primary.invoke()
        self.assertEqual(calls, ['cancel'])
        self.assertTrue(primary.instate(['disabled']))
        manager.set_theme('a')
        self.root.update_idletasks()
        self.assertEqual((border(secondary), border(primary)), first_borders)
