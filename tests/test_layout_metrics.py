from pathlib import Path
import re
from unittest.mock import Mock

from headless_fixtures import setUpModule, tearDownModule  # noqa: F401  Tk 守卫，见测试骨架

from layout_metrics import (HEIGHT_GUARD_HEIGHT, breakpoint_for, dpi_scale, geometry_for,
                            height_guard_for, metrics_for_screen, apply_window_metrics,
                            resolve_saved_geometry, round_half_up)


def test_4k_at_200_percent_is_regular_with_a_2320x1500_window():
    m = metrics_for_screen(3840, 2160, scale=2.0)
    assert (m.window, m.minimum) == ((2320, 1500), (1720, 1160))
    assert m.breakpoint == 'regular'          # 2320 / 2.0 = 1160
    assert m.height_guard is False           # 1500 / 2.0 = 750 >= 620

def test_4k_at_100_percent_is_wide_at_1680x1050():
    m = metrics_for_screen(3840, 2160, scale=1.0)
    assert (m.window, m.minimum, m.breakpoint) == ((1680, 1050), (860, 580), 'wide')
    assert (m.sidebar, m.hub_columns) == (315, 4)
    assert m.height_guard is False

def test_4k_at_150_percent_takes_the_55_percent_width():
    m = metrics_for_screen(3840, 2160, scale=1.5)
    assert m.window == (2112, 1188)           # 宽度取 screen_w*0.55，不是 1740
    assert m.breakpoint == 'regular'          # 2112 / 1.5 = 1408

def test_1080p_keeps_the_v0263_window():
    m = metrics_for_screen(1920, 1080, scale=1.0)
    assert (m.window, m.minimum) == ((1160, 750), (860, 580))
    assert (m.breakpoint, m.sidebar, m.hub_columns) == ('regular', 315, 4)
    assert m.height_guard is False

def test_other_common_ratios_stay_regular():
    assert metrics_for_screen(1280, 1024).window == (1160, 750)     # 5:4
    assert metrics_for_screen(1600, 1200).window == (1160, 750)     # 4:3
    assert metrics_for_screen(2560, 1440).window == (1408, 792)     # 16:9
    assert metrics_for_screen(2560, 1440).breakpoint == 'regular'

def test_ultrawide_is_wide_and_the_sidebar_is_capped():
    m = metrics_for_screen(3440, 1440, scale=1.0)
    assert (m.window, m.breakpoint) == ((1680, 792), 'wide')
    assert m.sidebar <= 420

def test_1024x768_is_compact_960x648_without_height_guard():
    m = metrics_for_screen(1024, 768, scale=1.0)
    assert (m.window, m.minimum) == ((960, 648), (860, 580))
    assert (m.breakpoint, m.hub_columns) == ('compact', 4)
    assert m.height_guard is False           # 648 >= 620

def test_short_windows_enable_height_guard():
    short = metrics_for_screen(1280, 720, scale=1.0)
    assert short.window == (1160, 600)
    assert short.height_guard is True        # 600 < 620
    tiny = metrics_for_screen(800, 600, scale=1.0)
    assert (tiny.window, tiny.minimum) == ((736, 480), (736, 480))
    assert (tiny.breakpoint, tiny.height_guard) == ('compact', True)

def test_height_guard_for_is_the_single_shared_rule():
    """The threshold lives in one place: the helper both planners and hub call."""
    assert HEIGHT_GUARD_HEIGHT == 620
    assert height_guard_for(619, 1.0) is True
    assert height_guard_for(620, 1.0) is False        # 恰好 620 不触发
    assert height_guard_for(620 * 1.5, 1.5) is False  # 逻辑高 620
    assert height_guard_for(900, 1.5) is True         # 逻辑高 600
    assert height_guard_for(480, 1.0) is True

def test_metrics_for_screen_delegates_its_flag_to_the_helper():
    for screen in ((1280, 720), (1024, 768), (1920, 1080), (800, 600)):
        m = metrics_for_screen(*screen, scale=1.0)
        assert m.height_guard is height_guard_for(m.window[1], m.scale)

def test_half_up_rounding_is_not_bankers_rounding():
    assert round_half_up(409.5) == 410
    assert round_half_up(410.5) == 411
    assert metrics_for_screen(1920, 1080, scale=1.3).sidebar == 410   # 315*1.3=409.5

def test_invalid_scale_falls_back_and_is_clamped():
    assert dpi_scale(float('nan')) == 1.0
    assert dpi_scale(0) == 1.0
    assert dpi_scale(96) == 1.0
    assert dpi_scale(144) == 1.5
    assert dpi_scale(400) == 2.5             # clamp 上界

def test_breakpoints_use_logical_window_width():
    assert breakpoint_for(999, 1.0) == 'compact'
    assert breakpoint_for(1000, 1.0) == 'regular'
    assert breakpoint_for(1499, 1.0) == 'regular'
    assert breakpoint_for(1500, 1.0) == 'wide'
    assert breakpoint_for(1680, 1.0) == 'wide'
    assert breakpoint_for(2320, 2.0) == 'regular'

def test_geometry_for_returns_size_then_minimum_for_each_window():
    planner = geometry_for(1920, 1080, 1.0, base=(1160, 750), minsize=(860, 580))
    picker = geometry_for(1920, 1080, 1.0, base=(1060, 700), minsize=(760, 570))
    hub = geometry_for(1920, 1080, 1.0, base=(980, 560), minsize=(720, 480))
    assert planner == (1160, 750, 860, 580)
    assert picker == (1060, 700, 760, 570)
    assert hub == (1056, 594, 720, 480)
    assert geometry_for(1024, 768, 1.0, base=(1060, 700), minsize=(760, 570)) == \
           (960, 648, 760, 570)              # 4:3 屏幕不溢出

def test_apply_window_metrics_sets_size_then_minimum_only():
    window = Mock()
    apply_window_metrics(window, metrics_for_screen(1920, 1080, scale=1.0))
    assert window.geometry.call_args.args == ('1160x750',)
    assert window.minsize.call_args.args == (860, 580)
    assert (window.geometry.call_count, window.minsize.call_count) == (1, 1)

WORK_AREA = [(0, 0, 1920, 1040)]

def test_saved_geometry_missing_or_unparsable_centers_the_default():
    m = metrics_for_screen(1920, 1080, scale=1.0)
    for saved in (None, '', 'wide', '1160', '1160x750+10', 'x+1+2'):
        assert resolve_saved_geometry(saved, metrics=m, work_areas=WORK_AREA) == \
               (1160, 750, 380, 145)          # (1920-1160)//2, (1040-750)//2

def test_saved_geometry_below_minimum_is_discarded():
    m = metrics_for_screen(1920, 1080, scale=1.0)
    assert resolve_saved_geometry('900x500+10+10', metrics=m, work_areas=WORK_AREA) == \
           (1160, 750, 380, 145)

def test_saved_geometry_fully_offscreen_is_discarded():
    m = metrics_for_screen(1920, 1080, scale=1.0)
    assert resolve_saved_geometry('1200x800+4000+3000', metrics=m, work_areas=WORK_AREA) == \
           (1160, 750, 380, 145)
    outside = [(2560, 0, 1920, 1040)]
    assert resolve_saved_geometry('1200x800+10+10', metrics=m, work_areas=outside) == \
           (1160, 750, 2560 + 380, 145)      # 落回有交集/主可用区并居中

def test_partially_visible_saved_geometry_is_clamped():
    m = metrics_for_screen(1920, 1080, scale=1.0)
    assert resolve_saved_geometry('1400x900+-300+-200', metrics=m, work_areas=WORK_AREA) == \
           (1400, 900, 0, 0)
    assert resolve_saved_geometry('3000x2000+10+10', metrics=m, work_areas=WORK_AREA) == \
           (1920, 1040, 0, 0)                # W/H 夹到可用区


# --- Task 8: 版本边界、构建白名单与面向用户文档（静态断言，不建 Tk） ---

REPO_ROOT = Path(__file__).resolve().parents[1]   # tests/ 的上一级＝仓库根，不依赖 CWD


def test_build_whitelist_and_version_boundaries():
    import error_log
    import tools.build_windows as build
    import tracking_diagnostics

    assert {'launch_hub', 'layout_metrics'} <= set(build.MODULES)
    assert 'capture_target' in build.MODULES
    assert build.VERSION == '1.0.1'
    assert tracking_diagnostics.DIAGNOSTIC_VERSION == '1.0.1'
    # 数据/日志格式版本不是产品版本，必须保持原样。
    assert error_log.VERSION == '0.2.6'
    assert error_log._FILENAME == 'errors-v026.json'


def _section(text, heading):
    """取 `## heading` 这一节的正文，到下一个 `## ` 标题为止；不跨节命中。"""
    start = text.index(heading)
    rest = text[start + len(heading):]
    end = rest.find('\n## ')
    return heading + (rest if end < 0 else rest[:end])


def test_docs_mark_1_0_0_unreleased_and_keep_the_last_download_link():
    """1.0.1 已公开发布，1.0.0 仍为未发布；README 下载入口指向 v1.0.1。"""
    changelog = (REPO_ROOT / 'CHANGELOG.md').read_text(encoding='utf-8')
    tutorial = (REPO_ROOT / 'docs' / 'tutorial.md').read_text(encoding='utf-8')
    readme = (REPO_ROOT / 'README.md').read_text(encoding='utf-8')

    # 1.0.0 仍是历史未发布段：标题保留，且不得在该段内宣称已发布或可下载。
    heading = '## 1.0.0（尚未发布）'
    assert changelog.count(heading) == 1
    old = _section(changelog, heading)          # 只看该段，历史段落不参与
    for phrase in ('启动面板', '导入探索进度', '导出探索进度', '取景', '关闭'):
        assert phrase in old
    assert '尚未发布' in old
    # 只禁明确肯定宣称；`Release` 是流程词（如「不建 Release」），不作负断言。
    for claim in ('已发布', '可下载', '已上传'):
        assert claim not in old

    # 1.0.1 已公告为 GitHub 正式稳定版：允许写已发布，但不得冒充验收结论。
    published = _section(changelog, '## 1.0.1 · 正式稳定版 · 2026-12-13')
    assert '已作为 GitHub 正式稳定版发布' in published
    assert 'fb290b0a9232da6727f1754159cbfae4814912c3' in published
    assert 'AzurPromilia-Route-Atlas-1.0.1-Stable.zip' in published
    assert 'AzurPromilia-Route-Atlas-1.0.1-Stable-SHA256SUMS.txt' in published

    assert tutorial.count('## 关闭与返回') == 1
    assert tutorial.count('## 分辨率与显示') == 1
    assert tutorial.index('## 5. 在游戏中试走') < tutorial.index('## 关闭与返回')
    assert tutorial.index('## 关闭与返回') < tutorial.index('## 分辨率与显示')
    assert tutorial.index('## 分辨率与显示') < tutorial.index('## 设置：调整外观、取景与快捷键')
    close = _section(tutorial, '## 关闭与返回')
    resolution = _section(tutorial, '## 分辨率与显示')
    assert '启动面板' in close and '返回' in close
    for fact in ('1024×768', '4K', '4:3'):
        assert fact in resolution
    assert 'compact' in resolution and 'wide' in resolution

    legend_text = published + close
    assert '图例' in legend_text and '有意' in legend_text
    assert '顺序' in legend_text and '提示' in legend_text and '高处' in legend_text
    for internal in ('legend_frame', 'grid', 'grid_configure', 'pack', 'row=0', 'row=1',
                     '_relayout', '_header_actions'):
        assert internal not in legend_text

    for claim in ('已验证通过', '已通过手动验收', '手动验收已通过', '验收通过',
                  '已完成验收', 'confirmed working', 'verified in-game'):
        for text in (published, close, resolution):
            assert claim not in text

    # README 首屏入口指向已发布的 v1.0.1，历史版本只作里程碑链接保留。
    assert '1.0.1' in readme and '1.0.0' in readme and '尚未发布' in readme
    assert 'releases/download/v1.0.1/AzurPromilia-Route-Atlas-1.0.1-Stable.zip' in readme
    assert 'AzurPromilia-Route-Atlas-1.0.1-Stable-SHA256SUMS.txt' in readme
    assert 'releases/tag/v1.0.1' in readme
    assert 'v0.2.6.3' in readme                 # 历史发布资产仍可追溯
    assert 'releases/tag/v1.0.0' not in readme  # 1.0.0 从未发布
    assert 'releases/download/v1.0.0' not in readme


# --- Task 8 复审回归：紧凑档位只收紧间距，按钮标签单行；只有页脚标签换行 ---

def _sentences(text):
    """按中文/英文句读切句；每句单独判定，避免跨句借用否定词。"""
    return [part for part in re.split(r'[。；！?！\n]', text) if part.strip()]


_NEGATED_WRAP = re.compile(r'(不|绝不|没有|不会|不能|禁止|无)[^，。；：]{0,10}换行')


def _compact_button_wrap_claims(text):
    """Return sentences that claim a compact wrap without saying who wraps.

    真实 ``ttk.Button`` 没有 ``-wraplength``：compact 只缩间距，并用 ``-width``
    请求逐字标签所需的字符格宽，按钮标签永不换行。只有页脚那个真实
    ``ttk.Label`` 才带 ``wraplength``。因此：

    - 「按钮」换行且没有否定 → 违规；
    - 讲了换行但既没提按钮也没提页脚（范围含糊）→ 也违规，避免再写
      「允许标签换行」这类无处落地的说法；
    - 明确写「页脚」换行的句子是真实行为，允许。
    """
    claims = []
    for sentence in _sentences(text):
        if '换行' not in sentence:
            continue
        if _NEGATED_WRAP.search(sentence):     # 不换行 / 绝不换行 / 没有换行选项
            continue
        if '按钮' in sentence:
            claims.append(sentence.strip())    # 按钮换行：与实现相反
        elif '页脚' not in sentence:
            claims.append(sentence.strip())    # 未限定主体的换行宣称
    return claims


_BANNED_WRAP_PHRASES = ('按钮内换行', '允许标签换行', '文字仍逐字完整',
                        '窄窗口只让标签在按钮内换行', '按钮文字会在按钮内换行')


def test_docs_never_claim_compact_button_labels_wrap():
    """README、CHANGELOG 1.0.1 段与教程都只能写按钮标签单行；不得再写按钮内换行。"""
    readme = (REPO_ROOT / 'README.md').read_text(encoding='utf-8')
    changelog = (REPO_ROOT / 'CHANGELOG.md').read_text(encoding='utf-8')
    tutorial = (REPO_ROOT / 'docs' / 'tutorial.md').read_text(encoding='utf-8')
    new = _section(changelog, '## 1.0.1 · 正式稳定版 · 2026-12-13')
    close = _section(tutorial, '## 关闭与返回')

    # 1) 负断言：任何「按钮/按钮内标签会换行」的肯定宣称都不允许。
    #    逐字短语只在 README 与 CHANGELOG 新增段全禁；教程允许写明「不在按钮内
    #    换行」这类否定句，故对教程只用能识别否定的句级判定。
    for text in (readme, new):
        for phrase in _BANNED_WRAP_PHRASES:
            assert phrase not in text
    for text in (readme, new, close):
        assert _compact_button_wrap_claims(text) == []

    # 2) 详细说明保留在更新日志与教程；短首页只做链接和负断言检查。
    assert '(CHANGELOG.md)' in readme and '(docs/tutorial.md)' in readme
    for text in (new, close):
        assert '单行' in text
        assert '不换行' in text
        assert '不截断' in text
        assert '只有页脚' in text
    assert '宽度' in new       # 靠 -width 请求足够宽度
    assert '间距' in new

    # 3) 负断言不能空转：旧文案必须被真正判出。
    assert _compact_button_wrap_claims('窄窗口只让标签在按钮内换行。')
    assert _compact_button_wrap_claims('紧凑宽度只缩小间距并允许标签换行。')
    assert '按钮内换行' in '窄窗口只让标签在按钮内换行。'
    assert _compact_button_wrap_claims('只有页脚那一行提示文字会换行。') == []


def test_changelog_footer_text_does_not_deny_route_status():
    """页脚左侧是路线名或「未选择路线」提示；只约束版本来源，不否认状态文字。"""
    changelog = (REPO_ROOT / 'CHANGELOG.md').read_text(encoding='utf-8')
    new = _section(changelog, '## 1.0.0（尚未发布）')

    assert '页脚只显示产品版本' not in new          # 复审指出的过窄说法
    assert '路线名' in new
    assert '未选择路线' in new
    for forbidden in ('构建号、短哈希或错误日志格式版本` 之外', '页脚只有版本'):
        assert forbidden not in new
    # 版本唯一来源与三类不该出现的版本仍要写明。
    assert '唯一' in new
    for absent in ('构建号', '短哈希', '错误日志格式版本'):
        assert absent in new
