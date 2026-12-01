import tempfile
import tkinter as tk
import unittest
from pathlib import Path
from unittest.mock import patch
from types import SimpleNamespace

import app


class PlannerFlow(unittest.TestCase):
    def test_insert_edit_reorder_progress_restart_and_share(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(app, 'DATA', Path(tmp)):
            root = tk.Tk()
            try:
                planner = app.App(root)
                root.update()
                self.assertGreater(planner.canvas.winfo_width(), 400)
                p, q = planner.route['points'][:2]
                self.assertTrue(all(not item['images'] for item in planner.route['points']))
                from PIL import Image
                refs = []
                for color in ('orange', 'blue'):
                    sample = Path(tmp) / (color + '.png')
                    Image.new('RGB', (8, 8), color).save(sample)
                    refs.append(planner.lib.add_image(sample))
                scale, left, top = planner.transform()
                x = (p['x']+q['x']) / 2
                y = (p['y']+q['y']) / 2
                def edited(parent, original, library, commit):
                    commit(dict(original,name='洞口测试',note='在此转弯',images=refs))
                planner.set_mode('waypoint')
                with patch.object(app,'edit_point',edited):
                    planner.press(SimpleNamespace(x=left+x*scale,y=top+y*scale))
                self.assertEqual(planner.route['points'][1]['name'],'洞口测试')
                planner.shift(1,2)
                planner.progress('done')
                planner.progress('skip')
                planner.progress('undo')
                route = planner.lib.all()[0]
                self.assertEqual(route['progress'],['done'])
                self.assertEqual(route['points'][2]['images'],refs)
                package = Path(tmp)/'route.zip'
                planner.lib.export_zip(route,package)
                imported = planner.lib.import_zip(package)
                self.assertEqual(imported['progress'],[])
                self.assertNotEqual(route['id'],imported['id'])
                self.assertEqual(imported['points'][2]['note'],'在此转弯')
            finally:
                root.destroy()
