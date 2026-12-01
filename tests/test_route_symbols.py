import unittest
from route_symbols import symbols_for


class RouteSymbols(unittest.TestCase):
    def test_match_catalogue_version_and_legacy_points(self):
        meta = dict(id='area', version='v1', width=50, height=50)
        ore = dict(id='ore', name='矿', x=4, y=8, level_hint='下')
        area = dict(meta, points=[ore])
        legacy = dict(id='stop1', name='矿', x=4, y=8, type='resource')
        edited = dict(legacy, id='stop2', name='我的矿点', resource_id='ore')
        route = dict(map=meta, points=[legacy, edited, dict(legacy,id='mine',type='waypoint')])
        self.assertEqual(symbols_for(route, area), {'stop1': ore,'stop2': ore})
        self.assertEqual(symbols_for(route, dict(area,version='v2')), {})
