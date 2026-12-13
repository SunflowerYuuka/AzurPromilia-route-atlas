"""Version 1/2 route manifests and a local, file-backed route library.

A shareable custom map explicitly names a library image in map['image'].
A standard map is referenced only by id, version and pixel dimensions.
"""
import hashlib
import io
import json
import math
import os
import re
import stat
import struct
import tempfile
import uuid
import zipfile
import zlib
from pathlib import Path

from PIL import Image, ImageOps


MiB = 1024 * 1024
MAX_FILES = 257
MAX_TOTAL = 64 * MiB
MAX_IMAGE = 16 * MiB
MAX_PIXELS = 16_000_000
MAX_MANIFEST = MiB
ROUTE_FOLLOWING = 'route_following'
TARGET_NAVIGATION = 'target_navigation'
MODE_LABELS = {ROUTE_FOLLOWING: '路线跟随', TARGET_NAVIGATION: '目标导航'}
_IMAGE_NAME = re.compile(r'images/[A-Za-z0-9_-]{1,80}\.(?:png|jpg|jpeg)\Z', re.ASCII)


def _require(ok, message):
    if not ok:
        raise ValueError(message)


def _string(value, field, limit=256, blank=False):
    _require(isinstance(value, str) and len(value) <= limit and (blank or value.strip()), f'{field}无效')
    # Reject isolated surrogates, which cannot be displayed or serialized as UTF-8.
    value.encode('utf-8')
    return value


def _map(value):
    _require(isinstance(value, dict), '缺少地图信息')
    out = {'id': _string(value.get('id'), '地图标识')}
    version = value.get('version')
    _require(type(version) is int or isinstance(version, str) and version.strip() and len(version) <= 128, '地图版本无效')
    out['version'] = version
    for field in ('width', 'height'):
        n = value.get(field)
        _require(type(n) is int and 0 < n <= 1_000_000, '底图尺寸无效')
        out[field] = n
    if 'image' in value:
        out['image'] = _image_name(value['image'])
    return out


def _image_name(name):
    _require(isinstance(name, str) and _IMAGE_NAME.fullmatch(name), '图片条目路径无效')
    return name


def _route(obj, local, *, version=None):
    _require(isinstance(obj, dict), '路线必须是对象')
    mode = obj.get('mode', None if version == 2 else ROUTE_FOLLOWING)
    _require(isinstance(mode, str) and mode in MODE_LABELS, '路线模式缺失或无效')
    # Old clients ignore this field, so v1 must not carry target-navigation semantics.
    _require(version != 1 or mode == ROUTE_FOLLOWING, '路线模式与清单版本不匹配')
    m = _map(obj.get('map'))
    out = {'name': _string(obj.get('name'), '路线名'), 'map': m, 'mode': mode, 'points': []}
    pts = obj.get('points')
    _require(isinstance(pts, list) and len(pts) <= 4096, '点位列表无效或过长')
    ids = set()
    for p in pts:
        _require(isinstance(p, dict), '点位必须是对象')
        pid = _string(p.get('id'), '点位标识')
        _require(pid not in ids, '点位标识重复')
        ids.add(pid)
        kind = p.get('type')
        _require(kind in ('resource', 'waypoint'), '未知点位类型')
        point = dict(id=pid, name=_string(p.get('name'), '点名', blank=True), type=kind,
                     note=_string(p.get('note', ''), '说明', 8192, True))
        for axis, size in [('x', 'width'), ('y', 'height')]:
            n = p.get(axis)
            _require(type(n) in (int, float) and 0 <= n < m[size] and math.isfinite(n), f'点位 {pid} 的 {axis} 坐标越界')
            point[axis] = n
        imgs = p.get('images', [])
        _require(isinstance(imgs, list) and len(imgs) < MAX_FILES, '附图列表过长或无效')
        point['images'] = [_image_name(name) for name in imgs]
        if 'resource_id' in p:
            point['resource_id'] = _string(p['resource_id'], '资源标识')
        out['points'].append(point)
    if local:
        out['id'] = _string(obj.get('id'), '路线标识')
        progress = obj.get('progress', [])
        _require(isinstance(progress, list), '进度必须是列表')
        out['progress'] = progress
    return out


def _refs(route):
    return dict.fromkeys(([route['map']['image']] if 'image' in route['map'] else []) +
                         [name for point in route['points'] for name in point['images']])


def _rename(route, names):
    m = route['map']
    if 'image' in m:
        m['image'] = names[m['image']]
    for point in route['points']:
        point['images'] = [names[n] for n in point['images']]


def _decode_image(data, clean=False):
    _require(len(data) <= MAX_IMAGE, '图片文件过大')
    try:
        with Image.open(io.BytesIO(data), formats=('JPEG', 'PNG')) as im:
            _require(im.width * im.height <= MAX_PIXELS, '图片解码尺寸过大')
            _require(getattr(im, 'n_frames', 1) == 1, '仅支持静态图片')
            fmt = im.format
            size = im.size
            im.verify()
        with Image.open(io.BytesIO(data), formats=('JPEG', 'PNG')) as im:
            im.load()
            if clean:
                im = ImageOps.exif_transpose(im)
                size = im.size
                pixels = im.convert('RGBA' if fmt == 'PNG' else 'RGB')
                pixels.info.clear()
                encoded = io.BytesIO()
                pixels.save(encoded, fmt, **({'quality': 94} if fmt == 'JPEG' else {}))
                data = encoded.getvalue()
                _require(len(data) <= MAX_IMAGE, '规范化后的图片过大')
    except (OSError, SyntaxError, Image.DecompressionBombError, EOFError, struct.error) as exc:
        raise ValueError('图片损坏、尺寸过大或不是静态 PNG/JPEG') from exc
    return data, ('png' if fmt == 'PNG' else 'jpg'), size


def _member(archive, name):
    # Keep the inflater's output window bounded even for inaccurate ZIP headers.
    with archive.open(name) as entry:
        return b''.join(iter(lambda: entry.read(64 * 1024), b''))


def _json(data):
    def unique(pairs):
        out = {}
        for k, v in pairs:
            _require(k not in out, '路线清单字段重复')
            out[k] = v
        return out
    try:
        return json.loads(data.decode('utf-8'), object_pairs_hook=unique)
    except (ValueError, RecursionError) as exc:
        raise ValueError(f'路线清单格式错误：{exc}') from exc


def _encoded(obj):
    data = json.dumps(obj, ensure_ascii=False, allow_nan=False, separators=(',', ':')).encode()
    _require(len(data) <= MAX_MANIFEST, '路线清单过大')
    return data


def _atomic(path, data):
    # Same directory/volume so replacing a saved route is a single operation.
    with tempfile.TemporaryDirectory(dir=path.parent) as stage:
        temp = Path(stage) / 'data'
        temp.write_bytes(data)
        os.replace(temp, path)


def _read_limited(path, limit):
    with path.open('rb') as f:
        data = f.read(limit + 1)
    _require(len(data) <= limit, '文件超过大小限制')
    return data


class Library:
    def __init__(self, root, map_info):
        self.root = Path(root).resolve()
        self.map_info = _map(map_info)
        self.installed_maps = [self.map_info]
        self.routes = self.root / 'routes'
        self.images = self.root / 'images'
        self.archived_routes = self.root / 'archived_routes'
        for d in (self.routes, self.images):
            d.mkdir(parents=True, exist_ok=True)
            _require(d.resolve() == d, '资料目录不能指向库外路径')

    def all(self):
        return [_route(_json(_read_limited(path, MAX_MANIFEST)), local=True)
                for path in sorted(self.routes.glob('*.json'))]

    def save(self, route):
        route = _route(route, local=True)
        for ref in _refs(route):
            self.image_path(ref)
        key = hashlib.sha256(route['id'].encode()).hexdigest()
        _atomic(self.routes / (key + '.json'), _encoded(route))

    def archive_route(self, route_id: str) -> Path:
        """Move one exact active manifest to a new backup without touching its references."""
        key = hashlib.sha256(_string(route_id, '路线标识').encode()).hexdigest()

        def check_path(path, kind):
            info = path.lstat()
            reparse = getattr(info, 'st_file_attributes', 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
            _require(kind(info.st_mode) and not reparse and path.resolve() == path,
                     '路线清单或目录不是库内的普通路径')

        check_path(self.routes, stat.S_ISDIR)
        matches = []
        for path in self.routes.glob('*.json'):
            check_path(path, stat.S_ISREG)
            manifest = _route(_json(_read_limited(path, MAX_MANIFEST)), local=True)
            if manifest['id'] == route_id:
                matches.append(path)
        _require(len(matches) == 1, '找不到唯一的路线清单，未归档任何路线')
        source, = matches

        self.archived_routes.mkdir(exist_ok=True)
        check_path(self.archived_routes, stat.S_ISDIR)
        target = self.archived_routes / f'{key}-{uuid.uuid4().hex}.json'
        _require(not os.path.lexists(target), '路线备份名称已存在，未归档任何路线')
        return source.rename(target)

    def image_path(self, relative):
        path = self.root / _image_name(relative)
        _require(path.resolve() == path and path.is_file(), f'附图缺失或路径无效：{relative}')
        return path

    def _store(self, data, ext):
        name = f'images/{uuid.uuid4().hex}.{ext}'
        _atomic(self.root / name, data)
        return name

    def add_image(self, path):
        data, ext, _ = _decode_image(_read_limited(Path(path), MAX_IMAGE), clean=True)
        return self._store(data, ext)

    def export_zip(self, route, path):
        shared = _route(route, local=False)
        refs = _refs(shared)
        _require(len(refs) < MAX_FILES, '分享包文件数过多')
        names, files = {}, {}
        total = 0
        for i, name in enumerate(refs):
            data, ext, size = _decode_image(_read_limited(self.image_path(name), MAX_IMAGE))
            if name == shared['map'].get('image'):
                _require(size == (shared['map']['width'], shared['map']['height']), '自定义底图尺寸不匹配')
            names[name] = f'images/{i:04}.{ext}'
            files[names[name]] = data
            total += len(data)
            _require(total <= MAX_TOTAL, '分享包解压后总大小超限')
        _rename(shared, names)
        manifest = _encoded({'version': 2, 'route': shared})
        _require(total + len(manifest) <= MAX_TOTAL, '分享包解压后总大小超限')
        path = Path(path)
        # Create the temporary package directly in the target folder so it inherits that
        # folder's access rules; a nested staging directory keeps its own private ones.
        handle, name = tempfile.mkstemp(dir=path.parent, prefix='.route-', suffix='.zip')
        os.close(handle)
        temp = Path(name)
        try:
            with zipfile.ZipFile(temp, 'w') as archive:
                archive.writestr('manifest.json', manifest, compress_type=zipfile.ZIP_DEFLATED)
                for name, data in files.items():
                    archive.writestr(name, data)
            # The archive is closed above, so Windows can replace the target in one step.
            os.replace(temp, path)
        except BaseException:
            try:
                os.unlink(temp)
            except OSError:
                pass
            raise

    def _inspect(self, path):
        with Path(path).open('rb') as stream:
            # Bound central-directory allocation before ZipFile constructs its index.
            stream.seek(0, os.SEEK_END)
            length = stream.tell()
            _require(22 <= length <= MAX_TOTAL + MiB, 'ZIP 损坏或文件过大')
            tail_size = min(length, 65557)
            stream.seek(-tail_size, os.SEEK_END)
            tail = stream.read(tail_size)
            index = tail.rfind(b'PK\x05\x06')
            _require(index >= 0 and len(tail) >= index + 22, 'ZIP 目录损坏')
            _require(index < 20 or tail[index-20:index-16] != b'PK\x06\x07', '不支持 ZIP64 分享包')
            # Restrict comments so the locator immediately before EOCD is in our tail window.
            _require(len(tail) - index <= 1024, 'ZIP 注释过长')
            _, disk, start, n, count, cdsize, offset, comment = struct.unpack_from('<4s4H2LH', tail, index)
            _require(disk == start == 0 and n == count and 0 < count <= MAX_FILES, 'ZIP 分卷或文件数超限')
            _require(cdsize <= 128 * 1024 and offset + cdsize == length - tail_size + index
                     and index + 22 + comment == len(tail), 'ZIP 目录大小或结构无效')
            with zipfile.ZipFile(stream) as archive:
                entries = archive.infolist()
                _require(len(entries) == count, 'ZIP 目录数不一致')
                names = set()
                total = 0
                for item in entries:
                    name = item.orig_filename
                    if name != 'manifest.json':
                        _image_name(name)
                    _require(name.casefold() not in names, 'ZIP 路径重复')
                    names.add(name.casefold())
                    _require(stat.S_IFMT(item.external_attr >> 16) in (0, stat.S_IFREG), 'ZIP 包含非普通文件')
                    _require(item.compress_type in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED) and not item.flag_bits & 1,
                             '不支持该压缩方式或加密包')
                    total += item.file_size
                    _require(item.file_size <= (MAX_MANIFEST if name == 'manifest.json' else MAX_IMAGE)
                             and total <= MAX_TOTAL, 'ZIP 解压后大小超限')
                _require('manifest.json' in archive.namelist(), '缺少路线清单 manifest.json')
                manifest = _json(_member(archive, 'manifest.json'))
                _require(isinstance(manifest, dict) and type(manifest.get('version')) is int and manifest['version'] in (1, 2),
                         '不支持该路线清单版本')
                route = _route(manifest.get('route'), local=False, version=manifest['version'])
                refs = set(_refs(route))
                included = set(archive.namelist()) - {'manifest.json'}
                _require(not refs - included, '缺少引用的附图：' + ', '.join(sorted(refs - included)[:3]))
                _require(not included - refs, 'ZIP 中包含未引用的文件')
                m = route['map']
                if 'image' not in m:
                    _require(any(all(m[k] == installed[k] for k in ('id', 'version', 'width', 'height')) for installed in self.installed_maps),
                             f"请获取匹配的地图包：{m['id']}，版本 {m['version']}（{m['width']} × {m['height']}）")
                files = {}
                for name in sorted(refs):
                    try:
                        data, ext, size = _decode_image(_member(archive, name))
                    except ValueError as exc:
                        raise ValueError(f'{name}：{exc}') from exc
                    _require(name.endswith(('.jpg', '.jpeg') if ext == 'jpg' else '.png'), '图片扩展名与内容不符')
                    if name == m.get('image'):
                        _require(size == (m['width'], m['height']), '自定义底图尺寸不匹配')
                    files[name] = (data, ext)
                return route, files

    def _load(self, path):
        try:
            return self._inspect(path)
        except (zipfile.BadZipFile, EOFError, zlib.error, NotImplementedError, struct.error) as exc:
            raise ValueError(f'ZIP 文件损坏或不受支持：{exc}') from exc

    def preview_zip(self, path):
        route, files = self._load(path)
        m = route['map']
        n = sum(p['type'] == 'resource' for p in route['points'])
        w = len(route['points']) - n
        images = sum(len(p['images']) for p in route['points'])
        map_type = '随包自定义底图' if 'image' in m else '标准地图包'
        return (f"{route['name']}\n{MODE_LABELS[route['mode']]}\n{map_type}：{m['id']} · {m['version']} · {m['width']} × {m['height']}\n"
                f'资源点 {n}，路径点 {w}，附图 {images} 张')

    def import_zip(self, path):
        route, files = self._load(path)
        names = {name: self._store(data, ext) for name, (data, ext) in files.items()}
        _rename(route, names)
        route.update(id=uuid.uuid4().hex, progress=[])
        self.save(route)
        return route
