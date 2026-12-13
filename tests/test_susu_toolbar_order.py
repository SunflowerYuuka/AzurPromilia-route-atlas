"""Guard the 素素地图 toolbar order without creating a Tk interpreter.

The toolbar is built from one ``actions`` literal inside ``_Picker.__init__``;
its list order is the left-to-right order on screen because the builder
enumerates it into consecutive grid columns.  Reading that literal keeps the
regression check deterministic and free of real windows.
"""
import ast
from pathlib import Path
from unittest import TestCase

SOURCE = Path(__file__).resolve().parents[1] / 'susu_ui.py'
TRANSFERS = ('导入ZIP', '导出ZIP', '导入探索进度', '导出探索进度')
ORDER = TRANSFERS + ('自定义地图规划器', '设置')
BINDINGS = {
    '导入ZIP': ('on_import', None),
    '导出ZIP': ('self._export', 'export_button'),
    '导入探索进度': ('self._import_exploration', 'import_exploration_button'),
    '导出探索进度': ('self._export_exploration', 'export_exploration_button'),
    '自定义地图规划器': ('on_legacy or self.destroy', 'legacy_button'),
    '设置': ('on_settings', None),
}


def action_rows():
    """Return (title, callback source, stored attribute) per toolbar control."""
    tree = ast.parse(SOURCE.read_text(encoding='utf-8'))
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign) and any(getattr(target, 'id', None) == 'actions'
                                                for target in node.targets):
            rows = []
            for element in node.value.elts:
                title, callback, attribute, _available = element.elts
                rows.append((ast.literal_eval(title), ast.unparse(callback), ast.literal_eval(attribute)))
            return rows
    raise AssertionError(f'no actions list found in {SOURCE}')


class SusuToolbarOrder(TestCase):
    def test_toolbar_orders_the_four_transfer_actions_first(self):
        self.assertEqual([title for title, _callback, _attribute in action_rows()], list(ORDER))
        self.assertEqual([title for title, _callback, _attribute in action_rows()][:len(TRANSFERS)],
                         list(TRANSFERS))

    def test_each_control_binds_its_own_callback_and_attribute(self):
        self.assertEqual({title: (callback, attribute) for title, callback, attribute in action_rows()},
                         BINDINGS)

    def test_toolbar_has_no_duplicate_or_extra_controls(self):
        titles = [title for title, _callback, _attribute in action_rows()]
        self.assertEqual(len(titles), len(set(titles)))
        self.assertEqual(sorted(titles), sorted(ORDER))
