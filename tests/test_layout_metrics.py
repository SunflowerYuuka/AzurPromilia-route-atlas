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
