"""Rebuild the offline catalogue from Susu Map's public page data. Requires Pillow.

Run: python tools/build_susu.py. Some proxies require `pip install zstandard`.
See assets/susu/NOTICE.md for source, licence and coordinate conventions.
"""
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from functools import lru_cache
from time import sleep
from urllib.error import HTTPError
from urllib.parse import quote
from hashlib import sha256
from io import BytesIO
from itertools import accumulate
import gzip
import json
import math
from pathlib import Path
from tempfile import NamedTemporaryFile
import re
from urllib.request import Request, urlopen

from PIL import Image, ImageChops

SITE = 'https://lsxy.susudesu.com/'
OUT = Path(__file__).resolve().parents[1] / 'assets' / 'susu'


def fetch(resource):
    with urlopen(Request(SITE + resource, headers={'Accept-Encoding': 'identity'}), timeout=60) as response:
        data = response.read()
    if data.startswith(b'\x28\xb5\x2f\xfd'):
        import zstandard
        with zstandard.ZstdDecompressor().stream_reader(BytesIO(data)) as reader:
            return reader.read()
    return data


def rows(table):
    names = table['$col']
    delta = table.get('$d', ())
    cols = [accumulate(col) if name in delta else col for name, col in zip(names, table['c'], strict=True)]
    return (dict(zip(names, row)) for row in zip(*cols, strict=True))


def project(area, wx, wz):
    w, h = area['mapSize']
    ox, oz = area['mapOffset']
    angle = math.radians(area['mapRotation'] or 0)
    c, s = math.cos(angle), math.sin(angle)
    dx, dz = wx - ox, wz - oz
    scale = w / area['sceneSize'][0]
    # Math.round(value * 100) / 100, as in v3.js.
    return tuple(math.floor(v * 100 + .5) / 100 for v in
                 (w / 2 + scale * (dx*c + dz*s), h / 2 - scale * (-dx*s + dz*c)))


@lru_cache(None)
def icon_resource(logical):
    s = logical.removeprefix('Assets/')
    if not re.search(r'\.[A-Za-z0-9]+$', s):
        s += '.png'
    parts = s.removesuffix('.png').split('/')
    filename = re.sub(r'^(?:tex_icon_|tex_|icon_|img_)+', '', parts[-1]) + '.webp'
    parts = parts[-2:-1] + [filename]
    if any(not re.fullmatch(r'[\w. -]+', k) or k in ('.', '..') for k in parts):
        raise ValueError(f'Unexpected icon resource {logical!r}')
    return 'assets/icon/' + '/'.join(parts)


def icon_layers(node, icon, bg, spot, boxes):
    """Reproduce nodeTplOf + drawNodeStack, respecting explicit empty overrides."""
    active = [l for l in node.get('layers', []) if l.get('on') != 'off']
    sprite_fit = any(l.get('clip') or l.get('circle') for l in active)
    template = False
    layers = []
    for layer in active:
        logical = layer.get('img')
        code = layer.get('code') or ''
        need = None
        if code in ('row:icon', 'lua:icon', 'lua:iconPath'):
            need = 'icon'
        elif code in ('row:iconBg', 'luaBg:icon', 'luaBg:iconPath'):
            need = 'bg'
        elif code.startswith(('fixed:', 'fixedBg:')):
            logical = code.split(':', 1)[1]
        elif layer.get('role') == 'icon' and not code.startswith(('empty', 'lua:', 'column:')):
            need = 'icon'
        template |= bool(need or logical)
        if need:
            logical = (icon if need == 'icon' else bg) or logical
        if not logical:
            continue
        clip = layer.get('clip')
        mask = None
        if clip and not clip[4]:
            if not clip[2]:
                continue
            mask = (icon_resource(clip[2]), clip[1], boxes.get(clip[2]))
        layers.append((icon_resource(logical), layer['rect'], boxes.get(logical) if sprite_fit else None,
                       mask, layer.get('circle'), spot.get(layer.get('rot')) or 0))
    if not template and icon:
        layers.append((icon_resource(icon), [0, 0, 100, 100], None, None, None, 0))
    return layers


def cache_resource(resource):
    file = OUT / resource
    if file.exists():
        with Image.open(file) as im:
            im.load()
        return
    for attempt in range(3):
        try:
            data = fetch(quote(resource))
            break
        except HTTPError as exc:
            if exc.code not in (429, 502, 503, 504) or attempt == 2:
                raise
            sleep(max(2 ** attempt, int(exc.headers.get('Retry-After', 0))))
    with Image.open(BytesIO(data)) as im:
        im.load()
        if im.format != 'WEBP':
            raise ValueError(f'Unexpected image type for {resource}')
    file.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=file.parent, delete=False) as tmp:
        tmp.write(data)
    Path(tmp.name).replace(file)
    sleep(.08)


@lru_cache(64)
def source_image(resource):
    with Image.open(OUT / resource) as im:
        return im.convert('RGBA')


def fitted(resource, width, height, box):
    im = source_image(resource)
    if box:
        bw, bh, x, y, w, h = box
        left, top, w, h = x*width/bw, (bh-y-h)*height/bh, w*width/bw, h*height/bh
    else:
        scale = min(width/im.width, height/im.height)
        w, h = im.width*scale, im.height*scale
        left, top = (width-w)/2, (height-h)/2
    return im.resize((max(1, round(w)), max(1, round(h))), Image.Resampling.LANCZOS), left, top


def render_stack(layers):
    if not layers:
        return None
    if len(layers) == 1:
        url, (x, y, w, h), box, mask, circle, angle = layers[0]
        if not (x or y or box or mask or angle) and w == h:
            return url
    # Center the transparent square on the source point. Use room for rotated layers.
    extent = 0
    for _, rect, _, mask, _, angle in layers:
        x, y, w, h = mask[1] if mask else rect
        radians = math.radians(angle)
        c, s = abs(math.cos(radians)), abs(math.sin(radians))
        extent = max(extent, 2*abs(x)+w*c+h*s, 2*abs(y)+w*s+h*c)
    size = 256
    k = size/extent
    canvas = Image.new('RGBA', (size, size))
    for url, (x, y, w, h), box, mask, circle, angle in layers:
        w, h = w*k, h*k
        im, dx, dy = fitted(url, w, h, box)
        center = (size/2+x*k, size/2-y*k)
        layer = Image.new('RGBA', canvas.size)
        layer.alpha_composite(im, (round(center[0]-w/2+dx), round(center[1]-h/2+dy)))
        if mask:
            if circle:
                ratio, sx, sy, ox, oy, feather = circle
                cx, cy = center[0]+ox*w, center[1]-oy*h
                radius = min(w, h)*ratio/2
                values = bytearray(size*size)
                for py in range(size):
                    for px in range(size):
                        distance = math.hypot((px+.5-cx)/(sx or 1), (py+.5-cy)/(sy or 1))
                        alpha = (1 if distance <= radius else max(0., 1-(distance-radius)/(feather*radius)) if feather else 0)
                        values[py*size+px] = round(255*alpha)
                layer.putalpha(ImageChops.multiply(layer.getchannel('A'), Image.frombytes('L', canvas.size, bytes(values))))
            mask_url, (mx, my, mw, mh), mb = mask
            mi, dx, dy = fitted(mask_url, mw*k, mh*k, mb)
            matte = Image.new('L', canvas.size)
            matte.paste(mi.getchannel('A'), (round(size/2+(mx-mw/2)*k+dx), round(size/2-(my+mh/2)*k+dy)))
            layer.putalpha(ImageChops.multiply(layer.getchannel('A'), matte))
        elif angle:
            layer = layer.rotate(angle, Image.Resampling.BICUBIC, center=center)
        canvas.alpha_composite(layer)
    canvas = canvas.resize((128, 128), Image.Resampling.LANCZOS)
    buffer = BytesIO()
    canvas.save(buffer, format='WEBP', lossless=True)
    data = buffer.getvalue()
    file = 'markers/' + sha256(data).hexdigest()[:20] + '.webp'
    (OUT / file).parent.mkdir(parents=True, exist_ok=True)
    (OUT / file).write_bytes(data)
    return file


def build():
    raw = fetch('data/map.json')
    doc = json.loads(raw)
    if doc['format'] != 'apmap/3':
        raise ValueError(f"Review public projection/format before updating: {doc['format']}")
    digest = sha256(raw).hexdigest()
    areas = doc['map']['areas']
    scene_by_area = {a['id']: a['sceneId'] for a in areas}
    canvas = {s['id']: s['canvas']['id'] for s in doc['map']['scenes'] if s['canvas']}
    entities = list(rows(doc['entities']))
    categories = {c['key']: c['name'] for c in doc['categories']}
    variants = list(rows(doc['variants']))
    nodes = {}
    for category in doc['categories']:
        for family, node in (category.get('node') or {}).items():
            nodes.setdefault(family, node)
    boxes = doc['meta']['spriteBox']
    plans, resources = {}, set()
    seen = set()
    manifest, entries, images = [], {}, {}
    for a in areas:
        am = a.get('areaMap') or {}
        cats = a.get('cats') or {}
        if not a.get('mapSize') or not any(v['d'] for v in cats.values()) or not am.get('exists'):
            continue
        stem = Path(am['physical']).stem.removeprefix('tex_miniMap_')
        if not re.fullmatch(r'\d+(?:_\d+)*', stem):
            raise ValueError(f'Unrecognized public map filename {stem}')
        key, *suffix = stem.split('_')
        resource = f"assets/map/{key}/{'_'.join(suffix) or 'base'}.webp"
        image = fetch(resource)
        with Image.open(BytesIO(image)) as im:
            im.load()
            if im.format != 'WEBP':
                raise ValueError(f'Unexpected basemap format for {resource}')
            width, height = im.size
        imagehash = sha256(image).hexdigest()
        version = f'apmap3-{digest[:12]}-{imagehash[:12]}'
        filename = f"{a['id']}-{imagehash[:12]}.webp"
        images[filename] = image
        entry = dict(id=str(a['id']), name=a['name'], version=version, width=width, height=height,
                     image=filename, points=[])
        entries[a['id']] = (a, entry, Counter())
        manifest.append(dict(area=a['id'], source=SITE+resource, sha256=imagehash,
                             mapSize=a['mapSize'], rotation=a['mapRotation']))
    for family, table in doc['spots'].items():
        for p in rows(table):
            scene = p.get('scene') if p.get('scene') is not None else scene_by_area.get(p.get('area'))
            cid = canvas.get(scene)
            if cid not in entries or p['e'] is None or p['e'] < 0:
                continue
            a, entry, counts = entries[cid]
            x, y = p.get('x'), p.get('y')
            if x is None or y is None:
                if p.get('wx') is None or p.get('wz') is None:
                    continue
                x, y = project(a, p['wx'], p['wz'])
            w, h = a['mapSize']
            if not (0 <= x < w and 0 <= y < h):
                raise ValueError(f"Point outside its own canvas: {p['sid']} ({x}, {y})")
            sid = p['sid']
            if sid in seen:
                raise ValueError(f'Duplicate spot id {sid}')
            seen.add(sid)
            name = entities[p['e']]['name'] or f"#{p['id']}"
            variant = variants[p['v']] if p.get('v') is not None else {}
            entity = entities[p['e']]
            icon, bg = (variant[k] if variant.get(k) is not None else entity[k] for k in ('icon', 'iconBg'))
            families = variant.get('fam') or []
            plan = icon_layers(nodes.get(families[0], {}) if families else {}, icon, bg, p, boxes)
            signature = json.dumps(plan, ensure_ascii=False, separators=(',', ':'))
            if signature not in plans:
                plans[signature] = plan
                resources.update(layer[0] for layer in plan)
                resources.update(layer[3][0] for layer in plan if layer[3])
            lv = doc.get('layers', {}).get(sid, {})
            direction = {1: '上', -1: '下'}.get(lv.get('v'))
            hint = (('双' if lv.get('g', 0) > 72 else '') + direction + '箭头') if direction else ''
            entry['points'].append([sid, name, categories[family], round(x*entry['width']/w, 4),
                                    round(y*entry['height']/h, 4), signature, hint])
            counts[family] += 1
    for a, entry, counts in entries.values():
        if counts != Counter({k: v['d'] for k, v in a['cats'].items()}):
            raise ValueError(f"Point counts differ from public legend for {a['id']}: {counts}")
        print(entry['id'], entry['name'], entry['width'], entry['height'], sum(counts.values()))
    arrow = icon_resource('UI/Atlas/MapNode/tex_icon_mapnode_location.png')
    resources.add(arrow)
    print(f'{len(resources)} unique public assets, {len(plans)} marker recipes', flush=True)
    with ThreadPoolExecutor(max_workers=3) as pool:
        list(pool.map(cache_resource, sorted(resources)))
    rendered = {signature: render_stack(plan) for signature, plan in plans.items()}
    for _, entry, _ in entries.values():
        for point in entry['points']:
            point[5] = rendered[point[5]]
    result = dict(format=2, layer_arrow=arrow, source=SITE+'data/map.json', sha256=digest, maps=manifest,
                  areas=[entry for _, entry, _ in entries.values()])
    payload = json.dumps(result, ensure_ascii=False, separators=(',', ':')).encode()
    OUT.mkdir(exist_ok=True, parents=True)
    for filename, data in images.items():
        (OUT / filename).write_bytes(data)
    with NamedTemporaryFile(dir=OUT, prefix='catalog-', suffix='.tmp', delete=False) as temp:
        temp.write(gzip.compress(payload, mtime=0))
    Path(temp.name).replace(OUT / 'catalog.json.gz')


if __name__ == '__main__':
    build()
