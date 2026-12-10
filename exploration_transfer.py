"""Pure exploration-progress transfer format.

The document carries only stable area/point identifiers plus a schema and
version.  It never embeds local file paths, user names, routes or UI state, so
the same payload can be exchanged between installations and wired into
``app``/``susu_ui`` without a filesystem dependency.
"""
import json
from dataclasses import dataclass, field

SCHEMA = 'azurpromilia.exploration'
VERSION = 1
MAX_TEXT = 4 * 1024 * 1024
MAX_AREAS = 10_000
MAX_ID = 256


class TransferError(ValueError):
    """A readable failure for a document that cannot be used at all."""


@dataclass(frozen=True)
class TransferItem:
    area: str
    point: str
    reason: str = ''


@dataclass
class Preview:
    """Classification produced before the user confirms an import."""
    new: list = field(default_factory=list)
    existing: list = field(default_factory=list)
    unknown: list = field(default_factory=list)
    invalid: list = field(default_factory=list)

    @property
    def new_count(self):
        return len(self.new)

    @property
    def existing_count(self):
        return len(self.existing)

    @property
    def unknown_count(self):
        return len(self.unknown)

    @property
    def invalid_count(self):
        return len(self.invalid)


@dataclass(frozen=True)
class CommitResult:
    added: int = 0
    existing: int = 0
    unknown: int = 0
    invalid: int = 0


def _identifier_problem(value):
    if not isinstance(value, str):
        return '必须是字符串'
    if not value or len(value) > MAX_ID:
        return '长度无效'
    if any(ord(char) < 32 or ord(char) == 127 for char in value):
        return '包含控制字符'
    if '/' in value or '\\' in value:
        return '不能包含路径分隔符'
    if len(value) >= 2 and value[0].isalpha() and value[1] == ':':
        return '不能是绝对路径'
    return ''


def _identifier(value, field):
    problem = _identifier_problem(value)
    if problem:
        raise TransferError(f'{field}{problem}')
    return value


def _valid_identifier(value):
    return not _identifier_problem(value)


def _label(value):
    # Never echo a path-like or control-character value back in a report.
    return value if _valid_identifier(value) else '<非法标识>'


def build_document(marked):
    """Group ``Exploration.marked`` pairs into a deterministic document."""
    groups = {}
    for area, point in marked:
        area = _identifier(area, '区域标识')
        point = _identifier(point, '点位标识')
        groups.setdefault(area, set()).add(point)
    return {
        'schema': SCHEMA,
        'version': VERSION,
        'areas': [{'area': area, 'points': sorted(points)}
                  for area, points in sorted(groups.items())],
    }


def _envelope(value):
    if not isinstance(value, dict):
        raise TransferError('探索进度必须是 JSON 对象')
    unknown = set(value) - {'schema', 'version', 'areas'}
    if unknown:
        raise TransferError('探索进度文件包含未知字段')
    if value.get('schema') != SCHEMA:
        raise TransferError('不是蓝色星原探索进度文件')
    version = value.get('version')
    if type(version) is not int or version != VERSION:
        raise TransferError('不支持的探索进度版本')
    areas = value.get('areas')
    if not isinstance(areas, list):
        raise TransferError('探索进度的区域列表无效')
    if len(areas) > MAX_AREAS:
        raise TransferError('探索进度的区域数量过多')
    return value


def _unique_pairs(pairs):
    out = {}
    for key, value in pairs:
        if key in out:
            raise TransferError('探索进度字段重复')
        out[key] = value
    return out


def parse_document(text):
    """Parse and validate only the document envelope.

    Per-area entries stay untouched so :func:`preview` can report invalid
    entries instead of rejecting an otherwise usable file.
    """
    if isinstance(text, (bytes, bytearray)):
        try:
            text = bytes(text).decode('utf-8')
        except UnicodeDecodeError as exc:
            raise TransferError('探索进度不是 UTF-8 文本') from exc
    if not isinstance(text, str):
        raise TransferError('探索进度必须是文本')
    if len(text) > MAX_TEXT:
        raise TransferError('探索进度文件过大')
    try:
        document = json.loads(text, object_pairs_hook=_unique_pairs)
    except TransferError:
        raise
    except (ValueError, RecursionError) as exc:
        raise TransferError('探索进度 JSON 格式错误') from exc
    return _envelope(document)


def dumps(document):
    """Serialize a document without local paths or non-finite numbers."""
    _envelope(document)
    return json.dumps(document, ensure_ascii=False, allow_nan=False,
                      separators=(',', ':'))


def _marked_set(marked):
    return {(str(area), str(point)) for area, point in marked}


def _known_map(known_points):
    return {str(area): {str(point) for point in points}
            for area, points in known_points.items()}


def preview_import(marked, known_points, document):
    """Classify a document against local marks and the known point catalogue.

    ``known_points`` is a plain ``{area: {point, ...}}`` mapping, so callers do
    not need to pass a store, a path or any UI object.  Unknown and invalid
    entries are reported and never raised, which lets the caller show a
    preview and then confirm only the points it can actually merge.
    """
    if isinstance(document, (str, bytes, bytearray)):
        document = parse_document(document)
    else:
        document = _envelope(document)
    marked = _marked_set(marked)
    known = _known_map(known_points)
    preview = Preview()
    seen = set()
    for index, entry in enumerate(document['areas'], 1):
        if not isinstance(entry, dict):
            preview.invalid.append(TransferItem('', '', f'第 {index} 个区域条目不是对象'))
            continue
        area = entry.get('area')
        if not _valid_identifier(area):
            preview.invalid.append(TransferItem('', '', f'第 {index} 个区域条目缺少有效区域标识'))
            continue
        points = entry.get('points')
        if not isinstance(points, list):
            preview.invalid.append(TransferItem(area, '', f'区域 {area} 的点位列表无效'))
            continue
        for point in points:
            if not _valid_identifier(point):
                preview.invalid.append(TransferItem(area, _label(point), '点位标识无效'))
                continue
            key = (area, point)
            if key in seen:
                continue
            seen.add(key)
            if area not in known:
                preview.unknown.append(TransferItem(area, point, '未知区域，已跳过'))
            elif point not in known[area]:
                preview.unknown.append(TransferItem(area, point, '未知点位，已跳过'))
            elif key in marked:
                preview.existing.append(TransferItem(area, point))
            else:
                preview.new.append(TransferItem(area, point))
    return preview


def commit_import(store, preview):
    """Merge only ``preview.new`` into an ``Exploration``-like store.

    ``mark_many`` inserts only absent points, so existing marks from any
    source survive untouched.  Unknown, invalid and already marked points are
    skipped; no route or UI object is read or written.
    """
    groups = {}
    for item in preview.new:
        groups.setdefault(item.area, []).append(item.point)
    added = 0
    for area, points in groups.items():
        added += int(store.mark_many(area, points) or 0)
    return CommitResult(added=added, existing=preview.existing_count,
                        unknown=preview.unknown_count,
                        invalid=preview.invalid_count)


def format_report(preview, limit=20):
    """Human-readable preview report; never echoes a path-like identifier."""
    lines = [f'探索进度导入预览：新增 {preview.new_count}，已有 {preview.existing_count}，'
             f'未知 {preview.unknown_count}，非法 {preview.invalid_count}']
    for title, items in (('新增', preview.new), ('已有', preview.existing),
                         ('未知', preview.unknown), ('非法', preview.invalid)):
        if not items:
            continue
        lines.append(f'{title}：')
        for item in items[:limit]:
            label = f'{item.area} / {item.point}'.strip(' /') or '<未知条目>'
            lines.append(f'  {label}' + (f'（{item.reason}）' if item.reason else ''))
        if len(items) > limit:
            lines.append(f'  …另有 {len(items) - limit} 个')
    return '\n'.join(lines)
