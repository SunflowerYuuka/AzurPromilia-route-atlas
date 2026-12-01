"""Resolve saved stops to the matching installed catalogue, including older routes."""

def symbols_for(route, area):
    if not area or route['map'].get('image') or any(route['map'].get(k) != area[k] for k in ('id', 'version', 'width', 'height')):
        return {}
    by_id = {str(p['id']): p for p in area['points']}
    by_location = {(p['name'], p['x'], p['y']): p for p in area['points']}
    result = {}
    for p in route['points']:
        if p['type'] != 'resource':
            continue
        entry = by_id.get(str(p.get('resource_id'))) or by_location.get((p['name'], p['x'], p['y']))
        if entry:
            result[p['id']] = entry
    return result
