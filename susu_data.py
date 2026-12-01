"""Query the bundled Susu Map snapshot offline. See assets/susu/NOTICE.md."""
import gzip
import json
from pathlib import Path

_ASSETS = Path(__file__).resolve().parent / 'assets' / 'susu'
_FIELDS = ('id', 'name', 'category', 'x', 'y')


def areas() -> list[dict]:
    """Return independent maps with top-left origin, +x right, +y down (image pixels)."""
    with gzip.open(_ASSETS / 'catalog.json.gz', 'rt', encoding='utf-8') as file:
        catalog = json.load(file)
    version = catalog['format']
    if version not in (1, 2):
        raise ValueError('Unsupported local Susu Map catalogue format')
    fields = _FIELDS if version == 1 else _FIELDS + ('icon', 'level_hint')
    for area in catalog['areas']:
        area['image'] = _ASSETS / area['image']
        points = [dict(zip(fields, row, strict=True)) for row in area['points']]
        for point in points:
            filename = point.get('icon')
            point['icon'] = str(_ASSETS / filename) if filename else None
            point.setdefault('level_hint', '')
        area['points'] = points
    return catalog['areas']
