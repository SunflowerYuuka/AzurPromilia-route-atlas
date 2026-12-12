# 启动面板、双规划器探索数据与响应式布局 · 实施计划

> **For agentic workers:** REQUIRED SUB-SKILL: 使用 `superpowers:subagent-driven-development` 按任务分发实现（用户已指定；**禁止** `subagent-fork`）。步骤用 `- [ ]` 跟踪。
>
> **已批准决策（规格第 12 节）：** 用户已书面确认启动面板的两排分组、逐字标签与左右次序，以及产品版本 `1.0.0`；并已明确决定下列三项，**阻断项清零**：
> 1. **1A 独立小窗口**：隐藏 `root`，用独立 `tk.Toplevel` 弹出启动面板（规格 12.1）。
> 2. **2A 关闭返回面板**：素素地图·地图规划器与自定义地图规划器关闭/Esc 都返回启动面板，不退出应用（规格 12.2）。
> 3. **3A 无路线禁用导出**：`导出ZIP` 无路线时禁用按钮 + 脚注提示，不自动切到自定义地图规划器（规格 12.3）。
>
> 规格 12.4–12.10 按规格当前选择执行；不得在实现中临时改默认。
>
> **测试红线：** 本规格不新增创建 Tk 的测试；新测试模块必须拦截 `_tkinter.create`。`tests/test_home_flow.py` 与 `tests/test_susu_ui.py` 保持原样（不新增、不扩展、不改写）。真实窗口/视觉/4K 结论只来自用户本人执行的规格 11.2 手动矩阵；headless 测试不得声称验证了 GUI。
>
> **发布边界：** 版本号改为 `1.0.0` **不等于发布**。本计划不执行打 tag、建 Release、生成/上传 ZIP、生成 SHA-256 清单、构建安装器、更新 README 下载链接；文档不得声称 `1.0.0` 已发布、可下载或已上传（负断言只针对这类肯定宣称，`Release` 作为流程词不列入）。README 首屏下载入口继续指向最后一个真实发布资产（`v0.2.6.3`）。

**Goal:** 启动后先显示「上排 4 + 下排 4」的启动面板；两个规划器都能导入/导出探索进度；素素 Picker 获得与自定义地图规划器一致的取景切换；三个主窗口按自身客户区宽度分 compact/regular/wide 三档重排；产品应用版本改为 `1.0.0`，但不发布。

**Architecture:** 隐藏的 `root` 仍是唯一 `App` 状态与服务入口；新增 `launch_hub.py`（面板，版本由 `App` 注入）、`layout_metrics.py`（纯尺寸/档位/高度保护计算），取景状态纯函数放进现有 `capture_target.py`。可见表面由 `hub | picker | legacy | navigation` 单一状态机管理；探索与取景逻辑集中在 `App`，Picker 只经回调读取状态。`launch_hub` **不在 `app.py` 模块级导入**，由 `App.show_hub()` 延迟导入并注入版本，真实 `ImportError` 时回退 `search_catalog()`。

**Tech Stack:** Python 3.14 / Tkinter 8.6（Windows x64）、ttk、Pillow、SQLite；unittest + pytest。

**Spec:** `docs/superpowers/specs/2026-12-11-launch-hub-responsive-planner.md`（521 行 / 56,597 字节，SHA-256 `3AE4C5E00EC0642457A703E53ED66891DE922302C0A39A17C6AD9E92E58EC9A1`，权威；行数按换行符计，末行已换行，编辑器会多显示一个空行）。两者冲突时以规格为准，先改规格再改计划。

**基线：** `main` @ `34ad5f0`（v0.2.6.3 发布提交）。工作区已有未提交的按钮次序改动（`susu_ui.py` 的工具栏顺序与相关测试）；实现者**必须保留**这些改动，不得回滚，并把触及旧工具栏顺序的测试同步到新顺序。

**用户已确认（写入规格，不再开放）：** 上排为「素素地图·地图规划器」「自定义地图规划器」「设置」「退出」；下排为「导入ZIP」「导出ZIP」「导入探索进度」「导出探索进度」；两排各 4、分组与左右次序固定；应用版本 `1.0.0`。

---

## Global Constraints

1. 仅 Windows x64；不引入新第三方依赖。
2. **启动面板固定两排分组**：`primary_row` 与 `transfer_row` 是两个独立容器，各固定 4 个按钮；所有档位保持 4+4，不得跨行/跨组移动，不得改成单一 8 格网格后重排。
3. **档位只看窗口自身客户区逻辑宽度** `window.winfo_width() / scale`；不看屏幕宽度。阈值：`<1000 compact`、`1000–1499 regular`、`≥1500 wide`；**取消 `narrow` 档**。
4. 取整统一 `round_half_up(x) = int(x + 0.5)`，只在最后一步取整；禁止内置 `round()`。
5. **高度保护单一来源**：阈值 `HEIGHT_GUARD_HEIGHT = 620` 与判定 `height_guard_for(window_height, scale) = (window_height / scale) < HEIGHT_GUARD_HEIGHT` 只在 `layout_metrics.py` 定义一次；`metrics_for_screen` 调用它，UI 只读 `metrics.height_guard`，窗口代码不重复判断、不另写 620。启动面板用自己的 980×560 预设，故在 `_place()` 用 `replace` 生成自己的 metrics 并用同一函数覆盖 `height_guard`，随后同样只读字段。
6. **版本边界**：`tracking_diagnostics.DIAGNOSTIC_VERSION='1.0.0'`、`tools/build_windows.VERSION='1.0.0'`、启动面板页脚 `v1.0.0`（由 `App` 注入唯一值）；`launch_hub.py` 不导入版本模块、不硬编码第二份。`error_log.VERSION='0.2.6'` 与 `errors-v026.json` **不变**；探索 JSON v1、报告 schema 2 不变。
7. **不发布**：不打 tag、不建 Release、不生成/上传 ZIP/SHA-256、不构建安装器、不改 README 下载链接；文档写 `1.0.0` 时必须明确「1.0.0 尚未发布」。
8. 不改定位/捕获算法、路线 ZIP 格式、探索 JSON schema、`exploration.sqlite` 结构、`overlay.py`；**v1 不改 `theme.py`**（规格 6.5 第 4 项），字号继续用 pt 随 DPI 缩放。
9. 稀有奇波开启时取景锁定为前台兼容，且**不覆盖**已保存偏好；`overlay.effective_capture_mode` 仍是导航时唯一裁决。
10. `launch_hub` 不得出现在 `app.py` 模块级 import 区；`App.show_hub()` 内 `from launch_hub import LaunchHub`，捕获真实 `ImportError` 后 `error_log.record_error('app.hub', exc)` 并回退 `self.search_catalog()`。
11. **不新增创建 Tk 的测试**；新测试模块必须拦截 `_tkinter.create`。`tests/test_home_flow.py`、`tests/test_susu_ui.py` 不改。
12. `tools/build_windows.py` 的 `MODULES` 必须含 `launch_hub`、`layout_metrics`（`capture_target` 已在）。
13. 工作区既有按钮次序改动必须保留；触及旧工具栏顺序的测试同步更新，不因计划基线回滚。
14. 每个任务一次提交；提交前必须看到该任务的失败→通过证据（TDD）；测试步骤不接受空壳断言。

## Review Focus

1. **表面互斥与关闭路径**（Task 4）：同一时刻最多一个主表面可见；关闭 Picker/原规划器只隐藏并回面板；
   关闭面板才退出；不得留下不可见进程或双窗；导航中调用 `show_hub()` 先停导航。
2. **探索导入的取消/损坏/未知点**（Task 5）：取消、解析失败、无新增都零写入；只合并已知新点；
   失败时数据库不变，错误脱敏；导入后两个规划器与面板脚注都刷新。
3. **稀有奇波锁定与刷新时机**（Task 6）：两个入口文案一致、按钮禁用、点击不改偏好；关闭稀有奇波后
   恢复原选择；构造/`deiconify`/设置关闭/主题切换/导航返回都刷新，且主题切换不改取景状态。
4. **compact 折行与状态保持**（Task 7）：1024×768 → 960×648 → compact；工具栏折成两行、按钮全部可见，
   不默认收进「更多」；属性契约不丢；跨档位重排不丢草稿、选中点、Notebook 标签、zoom/pan、探索勾选。
5. **启动兼容与降级**（Task 4）：`main()` 改走 `show_hub()` 后，`test_diagnostic_migration` 的 fake `Planner`、`search_catalog()` 语义、探索按钮属性必须同步；真实 `ImportError` 必须回退 `search_catalog()`；`_dialog_parent()` 在启动瞬间/导航中也不得返回 `None`。
6. **两排分组与页脚版本**（Task 3/7）：八个按钮永远是上排 4 + 下排 4，compact 只缩间距；标签逐字、回调一次；页脚只显示 `v1.0.0`，不出现构建号、短哈希或 `0.2.6`。

---

## File Structure

| 文件 | 责任 | 任务 |
|---|---|---|
| `layout_metrics.py`（新） | `LayoutMetrics`（含 `height_guard`）、`round_half_up`、`dpi_scale`、`breakpoint_for`、`geometry_for`、`metrics_for_screen`、`apply_window_metrics`、`resolve_saved_geometry`（6.1 解析规则的实现） | 1, 2 |
| `launch_hub.py`（新） | `HUB_ACTIONS`、`HUB_ROWS`、`HubAction`、`hub_actions`、`hub_rows`、`LaunchHub(..., version=...)`；`buttons_frame` 内两个固定行容器 | 3, 7 |
| `capture_target.py` | `CaptureState`、`capture_state`、`capture_button_text`（纯函数） | 6 |
| `app.py` | `show_hub()`（延迟导入并注入版本）、`show_catalog()`、`show_legacy()`、`close_planner()`、`_dialog_parent()`、`_refresh_data_surfaces()`、`_refresh_capture_controls()`、`export/import_exploration(parent=None)`、`build()` 的「返回启动面板」与「探索数据」行、启动改 `show_hub()` | 2, 4, 5, 6, 7 |
| `susu_ui.py` | `choose_points(..., capture, on_capture_toggle, on_home)`、`_Picker.refresh_capture()`、取景控件、compact 折行、`height_guard` 隐藏图例；**保留工作区既有工具栏顺序改动** | 2, 4, 6, 7 |
| `tracking_diagnostics.py` | `DIAGNOSTIC_VERSION = '1.0.0'` | 8 |
| `tools/build_windows.py` | `VERSION = '1.0.0'`；`MODULES` 追加 `launch_hub`、`layout_metrics` | 8 |
| `CHANGELOG.md` / `docs/tutorial.md` / `README.md` | `1.0.0`（明确「尚未发布」）行为变更、关闭与返回、分辨率限制；README 下载链接继续指向 `v0.2.6.3`，**不执行发布** | 8 |
| `tests/headless_fixtures.py`（新，测试辅助） | Tk 守卫（`setUpModule`/`tearDownModule`）、`HeadlessCase`、`PickerCase.build_picker`、`HubCase.build_hub`、`AppCase.make_app`/`fake_launch_hub`、`LegacyCase.legacy`/`build_planner` 与 `factories`；文件名不以 `test_` 开头，pytest 不收集 | 1, 2, 3, 7 |
| `tests/test_layout_metrics.py`（新） | 度量矩阵、half-up、几何、saved geometry、height_guard、`hub_columns` 恒为 4 | 1, 2 |
| `tests/test_launch_hub.py`（新） | 固定 4+4 分组/逐字标签/顺序/回调/4 列落位/compact 仍 4+4、页脚 `v1.0.0`、主题初始化与切换、App 表面状态机与降级 | 3, 4 |
| `tests/test_planner_reflow.py`（新，mock 控件） | 跨档位重排与状态保持；面板 compact 仍 4+4；主题切换不重排/不重建 | 7 |
| `tests/test_capture_toggle_ui.py`（新，mock 控件） | 取景状态、文案、禁用、刷新时机；Picker 几何用例在 Task 2 先建 | 2, 6 |
| `tests/test_exploration_ui.py`（改） | `parent`、零写入、导入后刷新、按钮属性/顺序；Task 2 同步其假 `Toplevel` 的 `winfo_fpixels` | 2, 5 |
| `tests/test_free_navigation.py`（改） | 仅假 `Toplevel` shim 增补 `winfo_fpixels`（它被 `test_exploration_ui.py` 复用） | 2 |
| `tests/test_round_planner_wiring.py`（改） | 保留既有按钮顺序改动；仅假 `Toplevel` shim 增补 `winfo_fpixels` | 2 |
| `tests/test_susu_home_actions.py` / `tests/test_susu_toolbar_order.py` | 保留工作区既有按钮顺序改动，计划不要求回滚 | — |
| `tests/test_diagnostic_migration.py`（改） | 启动 fake 改为 `show_hub` | 4 |
| `tests/test_loftr_release.py` / `tests/test_tracking_diagnostics.py` / `tests/test_experimental_review_regressions.py`（改） | 版本断言同步为 `1.0.0`；`V025_MODULES` 追加 `launch_hub`、`layout_metrics`（与 `build.MODULES` 由 `assertCountEqual` 全等约束）；`test_error_log.py` 的 `0.2.6` **不改** | 8 |
| `tests/test_susu_ui.py` | **不改**（既有 Tk 用例保持原样；新增覆盖放 `test_capture_toggle_ui.py`） | — |
| `tests/test_home_flow.py` | **不改**（规格 12.9） | — |

依赖顺序（串行点已标注）：1 → 2 → 3 → **4 → 5（必须串行，不得并行）**；4 → 6；5、6 → 7；7 → 8。

- **Task 4 必须先于 Task 5 落地，二者不得并行。** Task 5 的
  `App.export_exploration(parent=None)` / `import_exploration(parent=None)` 默认值写成
  `parent = parent or self._dialog_parent()`，而 `_dialog_parent()` 由 Task 4 建立。
  若在 Task 4 之前实现 Task 5，默认路径只能退回隐藏的 `self.root`，既违反规格 3.1 第 4 条，
  也让 Task 5 的 `parent` 用例没有对象可断言。因此 Task 5 一律视为
  「在 Task 4 已合入的 `App` 上修改」，其 Step 2 的失败原因不是「`_dialog_parent` 不存在」。
- **`hub` 可能为 `None`，两处都必须显式守卫。** Task 4 的 `_dialog_parent()` 与 Task 5 的
  `_refresh_data_surfaces()` 都要先取 `hub = getattr(self, 'hub', None)`，只有
  `if hub is not None:` 才访问它。三种真实场景会给出 `None`：`show_hub()` 的
  `ImportError` 降级（从未建过面板）、面板被销毁后再触发的探索导入、headless 替身。
  两处各有独立用例，不得靠 `Mock()` 默认值掩盖。
- Task 1 负责创建 `tests/headless_fixtures.py`（Tk 守卫），Task 2 在其中追加
  `HeadlessCase`/`PickerCase`，Task 3 追加 `HubCase`/`AppCase`，Task 7 追加 `LegacyCase`；
  Task 5/6 的测试文件只从该模块导入，因此都排在 Task 2 之后。

## 必须保留的测试契约

| 契约 | 位置 | 约束 |
|---|---|---|
| `planner.search_catalog()` 后 `planner.home` 可见 | `tests/test_home_flow.py` | 保留方法语义，只改为不在启动时自动调用；`show_catalog()` 是它的包装 |
| `export_exploration_button` / `import_exploration_button` 属性 | `tests/test_exploration_ui.py:105-197`、`susu_ui.py:148-151` | Picker 属性名与组件类型不变；原规划器新增按钮沿用同名属性，compact 折行只改 `grid` |
| `export_button` / `import_button` / 顶栏按钮文本 | `tests/test_exploration_ui.py`、`test_home_flow` | 文本不变，位置可变 |
| fake `Planner` 只需 `search_catalog` | `tests/test_diagnostic_migration.py:28-47` | Task 4 同步加 `show_hub` 并断言调用 |
| `choose_points` 既有位置参数 | `susu_ui.py:26-41` | 新参数全部为关键字参数且有默认值 |
| 禁止 Tk 的测试 | 多个模块 | 模块级 `_tkinter.create` 抛错守卫，不引入新环境变量 |
| 真实 Tk 冒烟 | `tests/test_home_flow.py` | 不新增、不扩展、不修改（规格 12.9） |

---

### Task 1: 布局度量、高度保护与记住几何解析

**Files:**
- Create: `layout_metrics.py`
- Create: `tests/headless_fixtures.py`（本任务只放 Tk 守卫 `setUpModule`/`tearDownModule`；
  控件 Base 与工厂在 Task 2/3/7 追加）
- Test: `tests/test_layout_metrics.py`

**Interfaces:**
- Produces:

```python
@dataclass(frozen=True)
class LayoutMetrics:
    scale: float             # clamp 到 [1.0, 2.5]
    breakpoint: str          # 'compact' | 'regular' | 'wide'
    window: tuple[int, int]
    minimum: tuple[int, int]
    sidebar: int
    hub_columns: int          # 恒为 4：每排按钮数，不随档位变化
    content_max: int
    height_guard: bool       # height_guard_for(window[1], scale)，阈值只此一处

def round_half_up(value: float) -> int: ...
def dpi_scale(fpixels_per_inch: float) -> float: ...
HEIGHT_GUARD_HEIGHT = 620
def height_guard_for(window_height: float, scale: float = 1.0) -> bool: ...
def breakpoint_for(window_width: int, scale: float) -> str: ...
def geometry_for(screen_w: int, screen_h: int, scale: float, *,
                 base: tuple[int, int], minsize: tuple[int, int],
                 maxsize: tuple[int, int] = (1680, 1050)) -> tuple[int, int, int, int]: ...
def metrics_for_screen(screen_w: int, screen_h: int, *, scale: float = 1.0) -> LayoutMetrics: ...
def apply_window_metrics(window, metrics: LayoutMetrics) -> None: ...
def resolve_saved_geometry(saved, *, metrics: LayoutMetrics,
                           work_areas) -> tuple[int, int, int, int]: ...
```

`geometry_for` 返回 **`(window_w, window_h, min_w, min_h)` 四元组**（规格 6.1、7），不是嵌套二元组。
`resolve_saved_geometry` 是规格 6.1「记住几何的解析规则」的实现，规格 §7.1 已把它登记为
**测试支撑内部函数（非公开 API）**；返回 `(w, h, x, y)`，任何情况下都保证在可用区内且不小于 `minimum`。

固定算法（逐条照做，不得改阈值）：

```
scale    = clamp(scale, 1.0, 2.5)；非有限值或 <= 0 视为 1.0
avail_w  = max(640, screen_w - 64);  avail_h  = max(480, screen_h - 120)
min_w    = min(round_half_up(860  * scale), avail_w)
min_h    = min(round_half_up(580  * scale), avail_h)
want_w   = max(round_half_up(1160 * scale), round_half_up(screen_w * 0.55))
want_h   = max(round_half_up(750  * scale), round_half_up(screen_h * 0.55))
max_w    = min(round_half_up(1680 * scale), avail_w)
max_h    = min(round_half_up(1050 * scale), avail_h)
window   = (clamp(want_w, min_w, max(min_w, max_w)),
            clamp(want_h, min_h, max(min_h, max_h)))
minimum  = (min_w, min_h)
sidebar  = clamp(max(round_half_up(315 * scale), round_half_up(280 * scale)),
                 round_half_up(240 * scale),
                 min(round_half_up(420 * scale), window[0] // 3))
hub_columns  = 4
content_max  = round_half_up(1120 * scale)
height_guard = height_guard_for(window[1], scale)   # 共享纯函数，阈值只定义一次
```

- **高度保护单一来源：** 常量 `HEIGHT_GUARD_HEIGHT = 620` 与判定
  `height_guard_for(window_height, scale) = (window_height / scale) < HEIGHT_GUARD_HEIGHT`
  只在本模块定义一次（`scale` 走同一 `clamp`）；`metrics_for_screen` 必须调用它，
  不得内联 `(window[1] / scale) < 620`。窗口代码只读 `metrics.height_guard`。

- 上式 `window` 的第二行即 `clamp(want_h, min_h, max(min_h, max_h))`，不得写成 `max(min_w, max_h)` 或任何混入 `min_w` 的变体。
- `breakpoint` 在 `window` 之后由 `breakpoint_for(window[0], scale)` 得出。
- `geometry_for` 用同一公式，只把 `1160×750/860×580/1680×1050` 替换为传入的 `base/minsize/maxsize`：
  Picker `base=1060×700`、`minsize=760×570`；面板 `base=980×560`、`minsize=720×480`；
  两者 `maxsize=1680×1050`。
- `breakpoint_for(window_width, scale)`：`logical = window_width / scale`；`<1000 compact`，
  `<1500 regular`，否则 `wide`。
- `dpi_scale(fpixels)`：`fpixels / 96`，clamp 到 `[1.0, 2.5]`；非有限或 `<= 0` 返回 `1.0`。
- `apply_window_metrics` 只调用 `window.geometry(f'{w}x{h}')` 与 `window.minsize(*minimum)`；
  不读 Tk 屏幕信息、不 import tkinter。
- `clamp(v, lo, hi)` 在 `lo > hi` 时返回 `hi`。
- `resolve_saved_geometry`：解析 `WxH±X±Y`（与 `overlay._parse_geometry`（`overlay.py:1362`）同类规则）；
  格式非法、`W` 或 `H` 小于 `minimum`、或矩形与所有 `work_areas` **完全无交集** →
  返回默认居中 `(metrics.window[0], metrics.window[1], x, y)`；仅部分越界 →
  `W/H` 夹到 `[minimum, 可用区尺寸]`，`x/y` 夹进可用区。可用区取交集最大者；
  无交集时用第一个 `work_areas` 元素。
- `work_areas` 为 `(x, y, w, h)` 序列；`saved` 为 `None` 时走默认居中分支。

- [ ] **Step 1: 写失败测试**（模块级 `_tkinter.create` 守卫，见文末「测试骨架」；全部为可执行断言。
本文件是纯函数断言，直接从 `headless_fixtures` 导入守卫即可，不使用 Base 类）

```python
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
```

- [ ] **Step 2: 运行并确认失败**

Run: `python -B -m pytest tests/test_layout_metrics.py -q`
Expected: FAIL（`ModuleNotFoundError: layout_metrics`）。

- [ ] **Step 3: 实现 `layout_metrics.py`**

只依赖 `dataclasses`/`math`；禁止 import tkinter、禁止读取屏幕。

- [ ] **Step 4: 运行并确认通过**

Run: `python -B -m pytest tests/test_layout_metrics.py -q`
Expected: 全部 PASS。

- [ ] **Step 5: 提交**

```bash
git add layout_metrics.py tests/headless_fixtures.py tests/test_layout_metrics.py
git commit -m "feat: add responsive layout metrics and height guard"
```

---

### Task 2: 三个窗口接入度量与高度保护

**Files:**
- Modify: `app.py:54-59`
- Modify: `susu_ui.py:106-109`（`_Picker.__init__`）
- Modify: `tests/headless_fixtures.py`（追加 `Widget`、`HeadlessCase`、`PickerCase.build_picker`；
  Task 3 追加 `HubCase`/`AppCase`，Task 7 追加 `LegacyCase`）
- Modify: `tests/test_exploration_ui.py:47-51`、`tests/test_free_navigation.py:78-82`、
  `tests/test_round_planner_wiring.py:139-141`（三处假 `Toplevel` shim 同步增补 `winfo_fpixels`）
- Create: `tests/test_capture_toggle_ui.py`（本任务先建此文件：`_PickerGeometryCases` + 几何用例；
  Task 6 在同一文件追加取景用例）
- Test: `tests/test_layout_metrics.py`

**Interfaces:**
- Consumes: Task 1 的 `metrics_for_screen`、`geometry_for`、`apply_window_metrics`、`resolve_saved_geometry`。
- Produces: `App.metrics`、`_Picker.metrics`、`_Picker.height_guard`（`bool`，从 `metrics.height_guard` 读取）。

规则：

- `App.__init__`：`self.metrics = metrics_for_screen(root.winfo_screenwidth(),
  root.winfo_screenheight(), scale=dpi_scale(root.winfo_fpixels('1i')))`，
  再 `apply_window_metrics(root, self.metrics)`；删除 `geometry('1160x750')` 与 `minsize(860,580)`。
- `_Picker.__init__`：`self.metrics = metrics_for_screen(self.winfo_screenwidth(),
  self.winfo_screenheight(), scale=dpi_scale(self.winfo_fpixels('1i')))`，
  `w, h, min_w, min_h = geometry_for(..., base=(1060, 700), minsize=(760, 570), maxsize=(1680, 1050))`，
  然后 `self.geometry(f'{w}x{h}')`、`self.minsize(min_w, min_h)`；删除 `available_width/height`。
  `self.height_guard = self.metrics.height_guard`，供 Task 6 隐藏图例。
- **既有假 `Toplevel` shim 必须同步**：`_Picker.__init__` 新增读取 `winfo_fpixels('1i')` 后，
  三个既有 headless 用例在真实 `susu_ui.tk.Toplevel` 类上 patch 的方法清单必须加上
  `winfo_fpixels`，否则会落到真实方法并因缺少 `self.tk` 而报错。三处都要把
  `('__init__', ..., 'winfo_screenwidth', 'winfo_screenheight', 'destroy')` 改为
  `(..., 'winfo_screenwidth', 'winfo_screenheight', 'winfo_fpixels', 'destroy')`，并把
  返回值改为 `96 if name == 'winfo_fpixels' else (1200 if 'screen' in name else None)`
  （`96 / 96 = 1.0`，几何断言与宿主 DPI 无关）：
  - `tests/test_exploration_ui.py:47-51`（`_PickerExplorationMixin.build`）
  - `tests/test_free_navigation.py:78-82`（`PickerFreeNavigation.build`；被上一个文件复用）
  - `tests/test_round_planner_wiring.py:139-141`（`test_susu_home_keeps_art_behind_tabs...`）
  断言：三个文件既有用例保持全绿；Task 2 的 `test_picker_geometry_comes_from_the_shared_helper`
  在 `PickerCase.build_picker`（`winfo_fpixels=96`）下断言 `'1060x700'` 与 `(760, 570)`，
  即证明 DPI 走的是被替换的 96 而不是宿主值。
- 面板几何在 Task 3 用 `base=(980,560)`、`minsize=(720,480)` 走同一 helper。
- 记住几何：本规格不新增持久化键（规格 9.1、12.5），三个窗口首次几何一律取 `geometry_for` 结果
  并居中；`resolve_saved_geometry` 的调用点传入 `saved=None`（默认居中分支即生产路径），
  为将来 `hub_geometry` 键预留同一校验入口。不得把 `settings['geometry']`（导航 HUD 位置键，
  `app.py:765`、`app.py:1061`）用于主窗口。
- 原规划器高度保护只收紧纵向 padding（规格 6.2），不改按钮可点击性。

- [ ] **Step 1: 写失败测试**

`tests/test_capture_toggle_ui.py` 顶部只做导入与守卫（`setUpModule`/`tearDownModule`
从 `headless_fixtures` 导入即生效），用例全部放进继承 `PickerCase` 的 mixin：

```python
import unittest

from headless_fixtures import PickerCase, setUpModule, tearDownModule  # noqa: F401

import susu_ui


class _PickerGeometryCases(PickerCase):
    def test_picker_geometry_comes_from_the_shared_helper(self):
        picker = self.build_picker()          # 默认 screen=(1920, 1080)、fpixels=96
        assert susu_ui.tk.Toplevel.geometry.call_args.args == ('1060x700',)
        assert susu_ui.tk.Toplevel.minsize.call_args.args == (760, 570)
        assert picker.height_guard is False

    def test_picker_keeps_height_guard_from_metrics(self):
        picker = self.build_picker(screen=(1280, 720))
        assert susu_ui.tk.Toplevel.geometry.call_args.args == ('1060x600',)
        assert picker.height_guard is True


class PickerGeometry(_PickerGeometryCases, unittest.TestCase):
    pass
```

（`PickerCase.build_picker` 见文末「测试骨架」。它只在 `capture`/`on_capture_toggle`
非 `None` 时才把这两个关键字传给 `choose_points`，因此本任务——Task 6 尚未给
`choose_points` 增加这两个参数——也能构建 Picker。）

- [ ] **Step 2: 运行并确认失败**

Run: `python -B -m pytest tests/test_capture_toggle_ui.py -q`
Expected: FAIL（`_Picker` 仍用 `available_width`，无 `height_guard`）。

- [ ] **Step 3: 接入**

按上述规则改 `App.__init__` 与 `_Picker.__init__`；`App` 的 `_install` 逻辑直接写在 `__init__`，
不新增公开方法（规格 7 的接口表不含该步骤）。

- [ ] **Step 4: 运行定向测试**

Run: `python -B -m pytest tests/test_layout_metrics.py tests/test_capture_toggle_ui.py -q`
Expected: PASS。

- [ ] **Step 5: 提交**

```bash
git add app.py susu_ui.py tests/headless_fixtures.py tests/test_capture_toggle_ui.py \
        tests/test_exploration_ui.py tests/test_free_navigation.py tests/test_round_planner_wiring.py
git commit -m "feat: size planner windows from layout metrics"
```

---

### Task 3: 启动面板（固定 4+4 分组、逐字标签、版本页脚）

**Files:**
- Create: `launch_hub.py`
- Modify: `tests/headless_fixtures.py`（追加 `HubCase`（含 `setUp` 的 `state`）与 `AppCase`（`make_app`/`fake_launch_hub`）；本任务之前该文件只有 Task 1 的 Tk 守卫与 Task 2 的 `Widget`/`HeadlessCase`/`PickerCase`）
- Test: `tests/test_launch_hub.py`

**Interfaces:**
- Produces:

```python
@dataclass(frozen=True)
class HubAction:
    id: str
    label: str
    row: str          # 'primary_row' | 'transfer_row'
    enabled: bool = True

HUB_ROWS = ('primary_row', 'transfer_row')
HUB_ACTIONS = (
    HubAction('susu_planner', '素素地图·地图规划器', 'primary_row'),
    HubAction('legacy_planner', '自定义地图规划器', 'primary_row'),
    HubAction('settings', '设置', 'primary_row'),
    HubAction('exit', '退出', 'primary_row'),
    HubAction('import_route', '导入ZIP', 'transfer_row'),
    HubAction('export_route', '导出ZIP', 'transfer_row'),
    HubAction('import_exploration', '导入探索进度', 'transfer_row'),
    HubAction('export_exploration', '导出探索进度', 'transfer_row'),
)

def hub_actions(*, has_route: bool) -> tuple[HubAction, ...]: ...
def hub_rows(actions) -> dict[str, tuple[HubAction, ...]]: ...
def label_cells(text: str) -> int: ...             # 逐字标签在按钮 -width 里需要的字符格宽
NO_ROUTE_FOOTER = '未选择路线；进入自定义地图规划器选择路线后再导出'

class LaunchHub(tk.Toplevel):
    # callbacks: Mapping[str, Callable[[], None]]；state: Callable[[], tuple[tuple[HubAction, ...], str]]
    # （第二个元素是当前路线名，未选择时为 ''）
    def __init__(self, parent, callbacks, state, *, metrics, version): ...
    def _invoke(self, action_id: str) -> None: ...     # 只调用对应回调一次
    def _close(self) -> None: ...                      # WM_DELETE_WINDOW → callbacks['exit']
    def _escape(self) -> None: ...                     # <Escape> → callbacks['exit']
    def _open_notice(self) -> None: ...                # 页脚来源链接 → webbrowser.open
    def refresh(self) -> None: ...                     # 下排第 2 项状态 + 脚注
    def refresh_footer(self) -> None: ...
    def refresh_theme(self, theme=None) -> None: ...   # 复用 theme_manager，不重建按钮
    def _relayout(self, breakpoint: str) -> None: ...  # compact 只调间距，不改分组
    buttons: dict[str, ttk.Button]                     # 按 action id 索引
    buttons_frame: ttk.Frame                           # 两排的唯一内部容器
    primary_row: ttk.Frame                             # 固定 4 个按钮
    transfer_row: ttk.Frame                            # 固定 4 个按钮
    subtitle_visible: bool                             # height_guard 为真时为 False
    subtitle_text: str                                 # 纯属性，便于无 Tk 断言
    footer_text: str                                   # 左：路线名或 NO_ROUTE_FOOTER；右：v1.0.0
```

规则：

- `hub_actions()` 永远返回 8 项，顺序固定；按 `row` 分成 `primary_row` / `transfer_row` 各 4 项，`hub_rows()` 不得重排、合并或跨组。仅 `export_route` 随 `has_route` 变化；无路线时禁用，脚注显示模块常量 `NO_ROUTE_FOOTER = '未选择路线；进入自定义地图规划器选择路线后再导出'`（测试必须引用该常量，不得另写字符串）。
- **回调签名（规格 2.2/3.1）：** `callbacks` 的每个值都是**零参数** `Callable[[], None]`。`LaunchHub` 自己不接收也不传递 `parent`、不接收 `route`、不判断 `self.route` 是否为空（可用性由 `hub_actions(has_route=...)` 决定）。`import_route`/`settings` 需要的 `parent=hub` 与 `export_route` 需要的 `self.route`，全部由 `App.show_hub()` 在闭包里绑定（见 Task 4 回调映射表）。Hub 侧只出现 `self.callbacks['export_route']()` 这类零参数调用。
- **版本注入：** `version` 由 `App` 注入，页脚右侧只显示 `v{version}`（测试断言 `v1.0.0`）；副标题不显示版本；页脚**不得**显示构建号、短哈希、错误日志格式版本 `0.2.6`、`errors-v026` 或诊断/报告 schema 号。`launch_hub.py` 不 import `tracking_diagnostics`、不 import `app`、不硬编码第二份版本。
- **页脚：** 左侧显示当前状态（路线名或 `NO_ROUTE_FOOTER`），右侧显示 `v{version}` 与「素材来源与许可说明」链接（`webbrowser.open` 到 `https://github.com/SunflowerYuuka/AzurPromilia-route-atlas/blob/main/assets/susu/NOTICE.md`）；不重复 CHANGELOG 全文。
- 使用 `theme_manager` / `HomeGlass` / `planner_surface`；`height_guard` 为真时隐藏副标题。
- **面板自己的 metrics 与高度保护（消歧）：** `LaunchHub` 用 `base=980×560` 预设，
  `_place(metrics)` 在 `geometry_for` + `resolve_saved_geometry` 之后用
  `replace(metrics, window=(w, h), minimum=(min_w, min_h), height_guard=height_guard_for(h, metrics.scale))`
  返回**面板自己的** `LayoutMetrics`；构造时 `self.metrics = self._place(metrics)`，
  随后 `self.height_guard = self.metrics.height_guard`、`self.subtitle_visible = not self.height_guard`。
  面板代码**只读字段**：不得内联 `(h / scale) < 620`，不得定义第二份阈值常量
  （`HEIGHT_GUARD_HEIGHT` 只存在于 `layout_metrics.py`）。
- **主题同步：** 构造时 `theme_manager(self).bind(self, self.refresh_theme)` 并应用当前主题；`refresh_theme(theme)` 更新 `self.configure(background=theme.paper)`、`HomeGlass` 表面与按钮/行容器样式，**不重建按钮、不新增主题系统**；主题切换后由 `theme_manager` 回调触发。
- 回调异常：`error_log.show_error(self, 'app.hub', exc, title='启动面板操作失败')`，面板不关闭。
- `WM_DELETE_WINDOW` 与 `<Escape>` 都调用 `callbacks['exit']`；默认焦点 `susu_planner`；Tab 顺序为上排 1→4、下排 1→4。
- **两排固定容器：** `self.buttons_frame = ttk.Frame(self)`；`self.primary_row = ttk.Frame(buttons_frame)`、`self.transfer_row = ttk.Frame(buttons_frame)`；`buttons_frame.grid(...)` 放进 Toplevel，`primary_row.grid(row=0, column=0, sticky='ew')`、`transfer_row.grid(row=1, column=0, sticky='ew', pady=(8, 0))`；每个行容器固定 `grid` 4 列，按钮 `grid(row=0, column=0..3, sticky='ew')`。行列权重只调用 `buttons_frame` 与两个行容器的 `columnconfigure`/`rowconfigure`；**不得在 Toplevel 自身调用** `rowconfigure`/`columnconfigure`/`grid_rowconfigure`/`grid_columnconfigure`。
- **compact 不重排分组：** `_relayout('compact')` 只缩小 `padx/pady`、按钮内边距，并把按钮的 `-width` 请求调到逐字标签所需的字符格宽（`label_cells`；真实 `ttk.Button` 没有 `-wraplength`，标签**不换行也不截断**），页脚 `ttk.Label` 的 `wraplength` 按档位单独缩放；**不得**改按钮的 `row`/`column`，不得把上排按钮移到下排或改成 2 列 × 4 行。regular/wide 恢复常规间距（`-width` 回到 `0`＝自然宽度）。
- `refresh()` 重算 `hub_actions(has_route=...)`，更新按钮 `text` 与 `state(['disabled']/['!disabled'])`、`footer_text`；`refresh_footer()` 只更新页脚（导入后由 `App._refresh_data_surfaces()` 调用）。

- [ ] **Step 1: 写失败测试**（`HubCase` 假 `tk/ttk` 工厂，不建 Tk）

纯函数断言留在模块级（不需要 fixture）；凡是用到 `self.build_hub`/`self.state` 的一律放进 `_HubModelCases(HubCase)`：

```python
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from headless_fixtures import HubCase, setUpModule, tearDownModule  # noqa: F401

import launch_hub


def test_hub_actions_are_fixed_four_plus_four_in_the_confirmed_order():
    actions = launch_hub.hub_actions(has_route=True)
    rows = launch_hub.hub_rows(actions)
    assert [a.id for a in rows['primary_row']] == [
        'susu_planner', 'legacy_planner', 'settings', 'exit']
    assert [a.label for a in rows['primary_row']] == [
        '素素地图·地图规划器', '自定义地图规划器', '设置', '退出']
    assert [a.id for a in rows['transfer_row']] == [
        'import_route', 'export_route', 'import_exploration', 'export_exploration']
    assert [a.label for a in rows['transfer_row']] == [
        '导入ZIP', '导出ZIP', '导入探索进度', '导出探索进度']
    assert all(len(rows[row]) == 4 for row in launch_hub.HUB_ROWS)


def test_export_route_is_the_only_conditional_action():
    actions = {a.id: a for a in launch_hub.hub_actions(has_route=False)}
    assert actions['export_route'].enabled is False
    assert all(a.enabled for key, a in actions.items() if key != 'export_route')


class _HubModelCases(HubCase):
    def test_buttons_live_in_two_fixed_row_containers_with_four_columns_each(self):
        hub, _ = self.build_hub()
        rows = launch_hub.hub_rows(launch_hub.hub_actions(has_route=True))
        assert len(hub.buttons) == 8
        assert hub.buttons_frame.master is hub
        for row_name in launch_hub.HUB_ROWS:
            container = getattr(hub, row_name)
            assert container.master is hub.buttons_frame
            for column, action in enumerate(rows[row_name]):
                button = hub.buttons[action.id]
                assert button.master is container
                assert button.grid.call_args.kwargs['column'] == column

    def test_hub_registers_with_the_theme_manager_at_construction(self):
        hub, _ = self.build_hub()
        assert any(bound is hub for bound, _ in self.theme_callbacks)
        assert callable(hub.refresh_theme)

    def test_theme_switch_updates_the_hub_without_rebuilding_buttons(self):
        hub, _ = self.build_hub()
        before = tuple(hub.buttons.values())
        self.theme_callback_for(hub)(Mock(paper='#123456'))
        hub.configure.assert_any_call(background='#123456')
        assert tuple(hub.buttons.values()) == before

    def test_compact_keeps_four_plus_four_and_never_moves_buttons(self):
        hub, _ = self.build_hub(compact=True)
        rows = launch_hub.hub_rows(launch_hub.hub_actions(has_route=True))
        for row_name in launch_hub.HUB_ROWS:
            assert len(rows[row_name]) == 4
            for action in rows[row_name]:
                assert hub.buttons[action.id].master is getattr(hub, row_name)
        for button in hub.buttons.values():
            for call in button.grid_configure.call_args_list:
                assert 'row' not in call.kwargs and 'column' not in call.kwargs

    def test_hub_invokes_exactly_one_callback_per_action(self):
        hub, calls = self.build_hub()
        hub._invoke('settings')
        assert calls == ['settings']
        hub._invoke('exit')
        assert calls == ['settings', 'exit']

    def test_footer_refresh_shows_route_name_or_the_shared_no_route_text(self):
        hub, _ = self.build_hub(has_route=False)
        assert hub.footer_text.startswith(launch_hub.NO_ROUTE_FOOTER)
        self.state['has_route'] = True
        self.state['route_name'] = '山谷采集练习'
        hub.refresh()
        assert hub.footer_text.startswith('山谷采集练习')

    def test_footer_shows_only_the_injected_version(self):
        hub, _ = self.build_hub()
        assert 'v1.0.0' in hub.footer_text
        for forbidden in ('0.2.6', 'errors-v026', '#'):
            assert forbidden not in hub.footer_text
        assert 'v1.0.0' not in hub.subtitle_text

    def test_launch_hub_source_does_not_import_the_version_module(self):
        source = Path(launch_hub.__file__).read_text(encoding='utf-8')
        assert 'tracking_diagnostics' not in source

    def test_footer_notice_link_opens_the_published_notice(self):
        hub, _ = self.build_hub()
        with patch.object(launch_hub.webbrowser, 'open') as opener:
            hub._open_notice()
        opener.assert_called_once_with(
            'https://github.com/SunflowerYuuka/AzurPromilia-route-atlas'
            '/blob/main/assets/susu/NOTICE.md')

    def test_hub_close_and_escape_call_exit_once(self):
        hub, calls = self.build_hub()
        hub._close()
        hub._escape()
        assert calls == ['exit', 'exit']

    def test_hub_callback_failure_keeps_the_panel_open_and_reports(self):
        hub, _ = self.build_hub(failing={'settings'})
        with patch.object(launch_hub.error_log, 'show_error') as show:
            hub._invoke('settings')
        show.assert_called_once()
        hub.destroy.assert_not_called()

    def test_height_guard_hides_the_subtitle(self):
        # `height_guard=True/False` 在 HubCase 里是**屏幕高度**开关，不是 metrics 字段：
        # 面板 `_place()` 用共享 `height_guard_for` 按自己放置后的高度重算。
        guarded, _ = self.build_hub(height_guard=True)   # 1073 高屏幕 -> 面板高 590 < 620
        assert guarded.height_guard is True
        assert guarded.subtitle_visible is False
        assert guarded.subtitle.grid.call_count == 0
        plain, _ = self.build_hub(height_guard=False)    # 1273 高屏幕 -> 面板高 700 >= 620
        assert plain.height_guard is False
        assert plain.subtitle_visible is True
        assert plain.subtitle.grid.call_count == 1

    def test_1080p_hub_places_1056x594_and_guards(self):
        """真实屏幕驱动：1920x1080 上面板自己放到 1056x594，故副标题隐藏。"""
        from layout_metrics import height_guard_for
        hub, _ = self.build_hub(screen=(1920, 1080))     # 默认屏幕，不传 height_guard
        assert hub.metrics.window == (1056, 594)
        assert hub.metrics.minimum == (720, 480)
        assert hub.height_guard is True
        assert hub.metrics.height_guard is True
        assert hub.metrics.height_guard is height_guard_for(
            hub.metrics.window[1], hub.metrics.scale)    # 共享模块规则，非本地判定
        assert hub.subtitle_visible is False
        assert hub.subtitle.grid.call_count == 0
        assert launch_hub.tk.Toplevel.geometry.call_args.args == ('1056x594+432+243',)
        assert launch_hub.tk.Toplevel.minsize.call_args.args == (720, 480)

    def test_1024x768_hub_places_960x560_and_guards(self):
        """1024x768 上面板放到 960x560：仍低于 620，副标题同样隐藏。"""
        from layout_metrics import height_guard_for
        hub, _ = self.build_hub(screen=(1024, 768))
        assert hub.metrics.window == (960, 560)
        assert hub.metrics.minimum == (720, 480)
        assert hub.height_guard is True
        assert hub.metrics.height_guard is True
        assert hub.metrics.height_guard is height_guard_for(
            hub.metrics.window[1], hub.metrics.scale)    # 同一共享模块规则
        assert hub.subtitle_visible is False
        assert hub.subtitle.grid.call_count == 0
        assert launch_hub.tk.Toplevel.geometry.call_args.args == ('960x560+32+104',)
        assert launch_hub.tk.Toplevel.minsize.call_args.args == (720, 480)

    def test_hub_reads_the_replaced_metrics_flag_not_a_local_predicate(self):
        from layout_metrics import height_guard_for
        for guarded in (True, False):
            hub, _ = self.build_hub(height_guard=guarded)
            assert hub.metrics.height_guard is height_guard_for(
                hub.metrics.window[1], hub.metrics.scale)
            assert hub.height_guard is hub.metrics.height_guard

    def test_height_guard_ignores_the_planner_metrics_flag(self):
        """注入 planner metrics.height_guard=True，面板按自身几何仍不保护。"""
        hub, _ = self.build_hub(height_guard=False, planner_height_guard=True)
        assert hub.metrics.height_guard is False
        assert hub.height_guard is False
        assert hub.subtitle_visible is True

    def test_launch_hub_does_not_duplicate_the_height_threshold(self):
        source = Path(launch_hub.__file__).read_text(encoding='utf-8')
        assert '620' not in source
        assert 'height_guard_for' in source


class HubModel(_HubModelCases, unittest.TestCase):
    pass
```

- [ ] **Step 2: 运行并确认失败**

Run: `python -B -m pytest tests/test_launch_hub.py -q`
Expected: FAIL（`ModuleNotFoundError: launch_hub`）。

- [ ] **Step 3: 实现**

`LaunchHub` 用 `self.buttons_frame = ttk.Frame(self)` 承载两个行容器，`primary_row` 与 `transfer_row` 各固定 4 个按钮（顺序见 `HUB_ACTIONS`）；按钮存 `self.buttons[action.id]`。行列权重只配置 `buttons_frame` 与两个行容器；`_invoke` 只查 `self.callbacks[action_id]` 并捕获异常；`refresh()` 重算 `hub_actions(has_route=...)`，更新文本/禁用态与 `footer_text`（左侧状态 + 右侧 `v{version}`）；`_relayout('compact')` 只改 padx/pady、按钮 `padding` 与按钮 `-width` 请求（页脚 label 的 `wraplength` 随之缩放；按钮绝不收 `wraplength`），不碰 row/column。`version` 由构造参数注入，页脚不硬编码。`__init__` 通过 `theme_manager(self).bind(self, self.refresh_theme)` 注册主题回调；`refresh_theme(theme)` 只更新背景/玻璃/按钮样式，不重建按钮。

- [ ] **Step 4: 运行并确认通过**

Run: `python -B -m pytest tests/test_launch_hub.py -q`
Expected: 全部 PASS。

- [ ] **Step 5: 提交**

```bash
git add launch_hub.py tests/headless_fixtures.py tests/test_launch_hub.py
git commit -m "feat: add the eight-button launch hub"
```

---

### Task 4: 表面状态机、启动路由、关闭语义与真实 ImportError 降级

**Files:**
- Modify: `app.py:110, 112-227, 610-624, 701-703, 1131-1175`（`110` 是
  `root.protocol('WM_DELETE_WINDOW', self.close)` 的绑定点，必须改为回面板方法；
  `112-227` 只加「返回启动面板」按钮所在的动作区）
- Modify: `susu_ui.py:26-41, 84-109`（`choose_points` 与 `_Picker.__init__` 增加关键字
  可选参数 `on_home`；关闭按钮与 Esc 改用 `self.on_home`，缺省回退 `on_exit`）
- Modify: `tests/test_diagnostic_migration.py:18-47`
- Test: `tests/test_launch_hub.py`

**Interfaces:**
- Consumes: Task 3 的 `LaunchHub`、`hub_actions`。
- Produces:

```python
SURFACES = ('hub', 'picker', 'legacy', 'navigation')

App.__init__                        # app.py:110：root.protocol('WM_DELETE_WINDOW', self.close_planner)
App.show_hub(self) -> None          # 延迟导入 LaunchHub；单例复用；先停导航、隐藏 home；注入版本
App.show_catalog(self) -> None      # = hub.withdraw() + search_catalog()（隐藏 hub 的唯一负责者）
App.show_legacy(self) -> None       # = hub.withdraw() + home.withdraw() + root.deiconify()/lift()（同上）
App.search_catalog(self) -> None    # 保留实现与语义；新建 Picker 时传 on_home=self.show_hub
App.close_planner(self) -> None     # root.withdraw() + show_hub()；root 的 WM_DELETE_WINDOW 处理器
App._dialog_parent(self)            # hub -> home -> 可见 root -> nav.hud -> root（兜底），永不 None
App.import_route(parent=None) / App.configure(parent=None)   # 现状签名，本任务不改
App.export_route(route, parent)                              # 现状签名，本任务不改
# build() 内的局部 helper（不是模块级常量，也不是 App 方法）：
#   surface = partial(planner_surface, glass)
#   -> surface(parent) 等价于 planner_surface(glass, parent)
App._home_action_row(self, parent, surface, button, *, after)  # build() 内只建「返回启动面板」一行
App.home_button                                                # 该行唯一按钮，command=self.show_hub
choose_points(..., on_home=None)     # 本任务以关键字可选参数引入；默认回退 on_exit
_Picker.on_home                      # on_home is None 时就是 on_exit 本身
```

  **三个对话框方法的签名已存在，Task 4 不得改动**（`app.py:986`、`app.py:1007`、`app.py:1028`）：

  ```python
  def export_route(self, route, parent):        # parent 已是必填位置参数
  def import_route(self, parent=None):
  def configure(self, parent=None):
  ```

  本任务只改**调用侧**：hub 回调把 `hub` 作为 `parent` 传入，不新增参数、不改默认值、
  不改成 keyword-only、不删除 `parent`。`import_route` / `configure` 在方法体内已经
  各自使用传入的 `parent`（`app.py:1008`、`app.py:1048`），因此是**纯 parent 转发**；
  `export_route` 同样把 `parent` 用于 `messagebox`/`filedialog`（`app.py:991-993`）。

状态机（规格 3.1）：

| 当前 | 事件 | 目标 | 动作 |
|---|---|---|---|
| hub | `susu_planner` | picker | `show_catalog()`（包装内已 `hub.withdraw()`，调用方不再重复） |
| hub | `legacy_planner` | legacy | `show_legacy()`（包装内已 `hub.withdraw()` 与 `root.deiconify()`/`lift()`） |
| hub | `import_route` 成功 | legacy | `show_legacy()`；失败/取消保持面板 |
| picker | 原规划器 | legacy | `home.withdraw()`；`root.deiconify()`；保留草稿 |
| picker | 关闭/Esc | hub | `home.withdraw()`（不销毁）；`show_hub()` |
| legacy | 关闭窗口/「返回启动面板」 | hub | `root.withdraw()`（不销毁）；`show_hub()` |
| navigation | 停止 | 来源规划器 | 沿用现有 `return_home` 行为 |
| hub | 面板关闭/Esc | 退出 | `App.close()`（唯一退出路径；root 的 `WM_DELETE_WINDOW` 不绑定它） |

- **单一负责者（避免双调用）：** `hub.withdraw()` 只出现在 `show_catalog()` / `show_legacy()` 两个包装内部；状态机、hub 回调等调用方只调用包装，**不得**再写 `self.hub.withdraw()`。规格 3.1 的 `hub.withdraw()` 动作与规格 2.2 导入成功要求的「隐藏面板并切到自定义地图规划器」都由包装一次完成，测试按「恰好一次」断言。
- `show_hub()` 的 8 个回调分别对应规格 2.2 表格：`import_route` 成功后必须 `show_legacy()`，
  失败/取消不切窗；`settings` 回调返回后调用 `hub.refresh()` 与 `self._refresh_capture_controls()`，
  若 `active` 变化再 `self.refresh()`；`exit` 调 `self.close()`。
- **回调到现有方法的映射（逐字对应规格 2.2 第 3/4/7 行，全部不改被调方法签名）：**

  | 动作 | 回调实现 | 说明 |
  |---|---|---|
  | `import_route` | `self.import_route(parent=hub)` | 仅转发 parent；返回值决定是否 `show_legacy()` |
  | `export_route` | `self.export_route(self.route, hub)` | `route` 取 `self.route`，`parent` 取 `hub`；两个都是位置参数，方法体不改 |
  | `settings` | `self.configure(parent=hub)` | 仅转发 parent；设置窗口由 `configure` 自己用该 parent 创建 |

  三个方法**已能接收 parent，本任务零改动**；若实现时发现需要改签名，说明理解错了规格，必须停下来先改规格。`export_route` 在 `self.route is None` 时按钮已禁用，回调不得自己再判空后传 `None` 给必填的 `parent`。

- **版本注入（规格 1.2/2.3）：** `show_hub()` 构造面板时传 `version=tracking_diagnostics.DIAGNOSTIC_VERSION`（在 `show_hub()` 内 `from tracking_diagnostics import DIAGNOSTIC_VERSION`），`launch_hub.py` 不导入版本模块、不硬编码。`tracking_diagnostics.DIAGNOSTIC_VERSION` 的修改在 Task 8，本任务只消费。
  - **本任务不得假定版本已是 `1.0.0`**：Task 4 的注入用例断言「注入值 == 当前源码值」并证明单一来源（改常量→注入值随之改变，见 `test_show_hub_injects_the_single_version_value`）。`v1.0.0` 的断言放在 Task 8（`test_build_whitelist_and_version_boundaries` 的 `tracking_diagnostics.DIAGNOSTIC_VERSION == '1.0.0'`）。保守起见不为让 Task 4 断言 `1.0.0` 而把版本常量前置（那会提前改用户可见版本）。
  - 页脚显示「注入值前面加 `v`」；Task 8 跑完常量后自然成为 `v1.0.0`，Task 3 的面板用例用注入 `'1.0.0'` 的假值断言页脚，不依赖真实常量。

- `main()`：`root.withdraw()` → `App(root)` → `planner.show_hub()`（替换 `search_catalog()`）。
- 降级：`show_hub()` 内 `try: from launch_hub import LaunchHub`，`except ImportError as exc:`
  `error_log.record_error('app.hub', exc)` 后 `self.search_catalog()`。**不得**在模块级 import
  `launch_hub`，也不得用 mock 假导入代替测试。
- `error_parent()`（`app.py:1148-1153`）改为优先委托 `planner._dialog_parent()`。
- `_dialog_parent()` 顺序：`hub`、`home`、`root` 中第一个 `winfo_exists() and winfo_viewable()`；
  都不可见时返回仍存活且可见的 `self.nav.hud`；再不可用返回 `self.root`（即使 withdrawn）。
- **关闭规划器回 Hub 的真实生产接线（用户已确认 2A，硬性）：** `App.__init__`
  （`app.py:110`）现有 `root.protocol('WM_DELETE_WINDOW', self.close)` 必须改为
  `root.protocol('WM_DELETE_WINDOW', self.close_planner)`。`App.close()` 只保留为
  hub 的 `exit` 回调与 `main()` 收尾使用的「唯一退出路径」，**不得**再作为 root 的
  `WM_DELETE_WINDOW` 处理器。本计划统一用 `close_planner` 这个名字；若实现改名为
  等价回面板方法，必须同步 Interfaces 与本段用例名，断言仍是「该回面板方法，且不是
  `App.close`」。`close_planner()` 只做 `self.root.withdraw()` + `self.show_hub()`，
  不 `destroy` root。若实现把该绑定移入 `build()`，绑定值仍必须是 `close_planner`
  或等价的回面板方法，且 Step 1 的注册路径用例必须跑真实 `build()`（见
  `LegacyCase.build_planner` 的补丁集），不能用 patch 掉 `build` 的 init 用例假装覆盖。
- **Picker 关闭回面板与 Task 4 同任务落地：** `search_catalog()` 新建 Picker 时，
  在现有 `on_exit=self.close` 之外必须传 `on_home=self.show_hub` 给 `choose_points`。
  `susu_ui.choose_points` 与 `_Picker.__init__` 在**本任务**以关键字可选参数
  `on_home=None` 引入；`_Picker` 保存 `self.on_exit = on_exit` 与
  `self.on_home = on_exit if on_home is None else on_home`，关闭按钮与 Esc 一律调用
  `self.on_home`。因此 Task 4 落地后 Picker 的关闭/Esc 已真实回到启动面板，不依赖
  Task 6；`show_hub()` 在显示面板前负责隐藏仍存活的 `home`（对应状态机的
  `home.withdraw()`，调用方不再重复）。Task 6 只新增 `capture`/`on_capture_toggle`
  取景 UI 参数，**不得**改写 `on_home` 的默认值、删除该参数或把关闭改回 `on_exit`。
- `App.close()` 前先停导航；`close_planner` 与 Picker 关闭都不销毁窗口。
- **`build()` 内的统一 `surface` helper（消歧，实现必须逐字照做）：** `app.py:24` 只把
  `planner_surface` 导入模块级名字，`build()` 里**没有** `surface` 变量。Task 4 与 Task 5 的
  两个建行 helper 都接收同一个 `surface`，因此必须在 `build()` 开头、
  `glass = HomeGlass(self.root, ASSETS)`（`app.py:114`）之后、任何 `planner_surface(...)`
  调用之前定义它：

  ```python
  # app.py 顶部 try 块内新增：from functools import partial
  # build() 内，glass 建好之后、首次 planner_surface(...) 之前：
  surface = partial(planner_surface, glass)   # 等价于 lambda parent: planner_surface(glass, parent)
  ```

  - 必须是 `build()` **内部**的局部名。`build_planner()` 用
    `patch.object(app, 'planner_surface', ...)` 替换模块级名字，`partial` 在 `build()` 执行时
    才绑定该名字，因此补丁仍然生效；若写成模块级常量则补丁失效，会去画真实玻璃面板。
  - 既有 `planner_surface(glass, ...)` 调用（`app.py:129/131/139/151-220`）**本次不改**；
    只有新增的两个建行 helper 统一用 `surface(parent)` 取容器，不再各自推导。
  - 两个 helper 的参数顺序统一为 `(self, parent, surface, button, *, after|before)`：
    **`surface` 永远在 `button` 之前**，不允许两处次序相反。
  - 漏写这一行会让 `build()` 抛 `NameError`，而 `_home_action_row` 若用假 `surface` 单独测试
    仍会全绿——所以 Task 7 必须保留真实 `build_planner()` 用例作为该行的验收。

- **原规划器「返回启动面板」按钮的落点（规格 3.1/3.2，硬性）：** 放在**右侧动作区**（`app.py:206`
  的 `actions` 容器，pack 布局），单独一行、接在 `nav_row` 之后：

  ```python
  # build() 内，nav_row.pack(...) 之后（surface 已在 build 开头定义）：
  self._home_action_row(actions, surface, button, after=nav_row)

  def _home_action_row(self, parent, surface, button, *, after):
      row = surface(parent)
      row.pack(fill='x', pady=(5, 1), after=after)     # after= 明确锚在导航行之后
      self.home_button = button(row, text='返回启动面板', command=self.show_hub)
      self.home_button.pack(fill='x')
      return row
  ```

  - **不进顶栏**：不加进 `self.header_actions_frame`、也不追加到 `self._header_actions`；
    顶栏仍是四个按钮（Task 7 的 `len(planner._header_actions) == 4` 因此仍成立）。
  - 布局管理器是 **pack**（`actions` 是 pack 容器，`app.py:207/216-226`），不得对
    `actions`、`row` 或按钮调用 `grid`/`grid_configure`。
  - 点击走 `self.show_hub()`；`close_planner`（窗口关闭）与它共用同一回面板路径，
    都不是 `App.close()`。
  - 该行**排在「开始游戏导航」之后**；Task 5 的「探索数据」行插在导航行之前，
    两者互不覆盖。

- [ ] **Step 1: 写失败测试**

`main()` 的替身写成**模块级 `def test_...()`**，由 pytest 直接收集，因此可以使用 pytest
内建的 `monkeypatch` fixture（fixture 只注入函数式用例；`unittest.TestCase` 方法拿不到）。
其余用例全部进 `_AppSurfaceCases(AppCase)`，统一用 `unittest.mock.patch`／`self.stack`
显式打补丁，不声明 fixture。两条路线不要混用：模块级用例不碰 `self`，类内用例不碰
`monkeypatch`。`planner` 一律由 `self.make_app(...)` 产出，绝不直接 `app.App.__new__`：

```python
import sys
import unittest
from unittest.mock import Mock, patch

from headless_fixtures import AppCase, HubCase, PickerCase, setUpModule, tearDownModule  # noqa: F401

import app


def test_main_shows_the_hub_instead_of_the_picker(monkeypatch):
    calls = []

    class Planner:                      # 替代 app.App：只记录启动路由
        def __init__(self, root):
            self.root = root

        def show_hub(self):
            calls.append('show_hub')

        def search_catalog(self):
            calls.append('search_catalog')

    root = Mock()
    monkeypatch.setattr(app.tk, 'Tk', Mock(return_value=root))
    monkeypatch.setattr(app, 'App', Planner)
    monkeypatch.setattr(app.error_log, 'initialize', Mock())
    monkeypatch.setattr(app.error_log, 'install_hooks', Mock())
    monkeypatch.setattr(app.error_log, 'install_tk_hook', Mock())
    assert app.main() == 0              # root.mainloop() 是 Mock，不会阻塞
    assert calls == ['show_hub']
    assert 'search_catalog' not in calls


class _AppSurfaceCases(AppCase):
    def test_show_hub_reuses_the_existing_panel(self):
        existing = Mock()
        planner = self.make_app(hub=existing)
        self.fake_launch_hub()
        planner.show_hub()
        existing.deiconify.assert_called_once()
        existing.lift.assert_called_once()

    def test_show_hub_injects_the_single_version_value(self):
        # Task 4 不得假定 DIAGNOSTIC_VERSION 已是 1.0.0：常量提升属于 Task 8。
        # 这里只断言注入值来自唯一来源（当前源码值），并把「单一来源」证成：
        # 改常量后注入值随之改变，说明 show_hub() 没有第二份硬编码。
        import tracking_diagnostics

        current = tracking_diagnostics.DIAGNOSTIC_VERSION
        planner = self.make_app(hub=None)
        factory = self.fake_launch_hub()
        planner.show_hub()
        assert factory.call_args.kwargs['version'] == current

        planner.hub = None
        factory.reset_mock()
        with patch.object(tracking_diagnostics, 'DIAGNOSTIC_VERSION', '9.9.9'):
            planner.show_hub()
        assert factory.call_args.kwargs['version'] == '9.9.9'

    def test_show_hub_stops_navigation_first(self):
        planner = self.make_app(nav=Mock(), hub=Mock())
        planner.show_hub()
        planner.nav.close.assert_called_once()

    def test_show_catalog_is_a_wrapper_around_search_catalog(self):
        planner = self.make_app(hub=Mock())
        planner.search_catalog = Mock()
        planner.show_catalog()
        planner.hub.withdraw.assert_called_once()
        planner.search_catalog.assert_called_once()

    def test_show_legacy_is_the_only_wrapper_that_hides_the_hub(self):
        planner = self.make_app(hub=Mock())
        planner.show_legacy()
        planner.hub.withdraw.assert_called_once()     # 包装是隐藏 hub 的唯一负责者
        planner.home.withdraw.assert_called_once()
        planner.root.deiconify.assert_called_once()
        planner.root.lift.assert_called_once()

    def test_real_import_error_falls_back_to_the_picker(self):
        planner = self.make_app()
        planner.search_catalog = Mock()
        recorded = []
        with patch.dict(sys.modules, {'launch_hub': None}), \
             patch.object(app.error_log, 'record_error',
                          side_effect=lambda key, exc: recorded.append(key)):
            planner.show_hub()
        planner.search_catalog.assert_called_once()
        assert recorded == ['app.hub']

    def test_dialog_parent_falls_back_through_hud_to_root_and_never_returns_none(self):
        planner = self.make_app(hub=Mock(), home=Mock())
        for win in (planner.hub, planner.home):
            win.winfo_exists.return_value = True
            win.winfo_viewable.return_value = False
        planner.root.winfo_exists.return_value = True
        planner.root.winfo_viewable.return_value = False   # root 已 withdraw，仍必须兜底
        planner.nav = Mock()
        planner.nav.hud.winfo_exists.return_value = True
        planner.nav.hud.winfo_viewable.return_value = True
        assert planner._dialog_parent() is planner.nav.hud
        planner.nav.hud.winfo_viewable.return_value = False
        assert planner._dialog_parent() is planner.root
        planner.nav = None
        assert planner._dialog_parent() is planner.root

    def test_make_app_distinguishes_an_omitted_home_from_an_explicit_none(self):
        default = self.make_app()
        assert default.home is not None            # 未传 home → 便利 Mock
        assert default.hub is None                 # 未传 hub → 真实降级态（从未建面板）
        explicit = self.make_app(hub=None, home=None)
        assert explicit.home is None               # 显式 None 必须原样保留
        assert explicit.hub is None

    def test_dialog_parent_falls_back_to_root_when_hub_and_home_are_none(self):
        # ImportError 降级（hub 从未创建）与 Picker 已销毁：两者都是真的 None。
        # AppCase 用哨兵区分未传与显式 None，因此这里不会悄悄换成 Mock。
        planner = self.make_app(hub=None, home=None)
        assert (planner.hub, planner.home) == (None, None)
        planner.nav = None
        # 若 _dialog_parent 对缺失表面调用 .winfo_exists()，这里会直接 AttributeError
        assert planner._dialog_parent() is planner.root
        planner.root.winfo_viewable.return_value = False
        assert planner._dialog_parent() is planner.root   # withdrawn 的 root 仍是兜底

    def test_closing_the_planner_returns_to_the_hub_without_destroying_it(self):
        planner = self.make_app()
        planner.show_hub = Mock()
        planner.close_planner()
        planner.root.withdraw.assert_called_once()
        planner.show_hub.assert_called_once()
        planner.root.destroy.assert_not_called()

    def test_real_app_init_binds_the_window_close_protocol_to_close_planner(self):
        # 上面只调用 close_planner() 的方法体，证明不了生产接线。这里跑真实
        # App.__init__ 的注册路径（build/select/磁盘由 AppCase.init_app 替换），
        # 断言 root.protocol 收到的 handler 是回面板方法而不是 App.close。
        root = Mock()
        planner = self.init_app(root=root)
        root.protocol.assert_called_once_with('WM_DELETE_WINDOW', planner.close_planner)
        handler = root.protocol.call_args.args[1]
        assert handler == planner.close_planner
        assert handler != planner.close

    def test_search_catalog_passes_on_home_to_the_fresh_picker(self):
        # 生产接线：Picker 关闭/Esc 回面板由 search_catalog() 的 on_home 保证，
        # 与 Task 4 的 on_home 可选参数同任务落地，不把该行为推迟到 Task 6。
        planner = self.make_app(home=None)
        pickers = self.fake_picker()
        planner.search_catalog()
        picker = pickers[0]
        assert picker.options['on_home'] == planner.show_hub
        assert picker.on_home == planner.show_hub
        assert picker.options['on_exit'] == planner.close     # 旧回退参数保留
        planner.root.withdraw.assert_called_once()
        picker.deiconify.assert_called_once()
        picker.lift.assert_called_once()

    def test_home_action_row_is_one_packed_row_after_navigation_bound_to_show_hub(self):
        # 「返回启动面板」必须是动作区里单独一行、pack 在导航行之后、command 绑定 show_hub。
        # 这里用假 surface/button 调 helper，不建控件、不执行 build()；
        # 「不在顶栏容器/顶栏按钮列表」由 Task 7 的真实 build() 用例断言。
        planner = self.make_app()
        actions, nav_row = Mock(), Mock()
        surfaces, created = [], []

        def surface(parent):
            made = Mock()
            surfaces.append((parent, made))
            return made

        def button(parent, **options):
            widget = Mock(master=parent, options=options)
            created.append(widget)
            return widget

        row = planner._home_action_row(actions, surface, button, after=nav_row)
        assert surfaces[-1] == (actions, row)                  # 行建在动作区里
        assert row.pack.call_args.kwargs == {'fill': 'x', 'pady': (5, 1), 'after': nav_row}
        row.grid.assert_not_called()                           # pack 容器不混 grid
        assert [widget.options['text'] for widget in created] == ['返回启动面板']
        assert created[0].options['command'] == planner.show_hub
        assert created[0].master is row
        assert created[0].pack.call_args.kwargs == {'fill': 'x'}
        assert planner.home_button is created[0]               # 属性契约

    def test_import_route_success_switches_to_legacy_and_hides_the_hub(self):
        planner = self.make_app()
        planner.import_route = Mock(return_value=True)
        # 用 side_effect 模拟包装自身的隐藏动作：回调若再调一次 hub.withdraw()，
        # 下面的 assert_called_once 就会变成两次而失败（双调用回归）。
        planner.show_legacy = Mock(side_effect=lambda: planner.hub.withdraw())
        factory = self.fake_launch_hub()
        planner.show_hub()
        factory.call_args.args[1]['import_route']()
        planner.import_route.assert_called_once_with(parent=planner.hub)
        planner.show_legacy.assert_called_once()
        planner.hub.withdraw.assert_called_once()

    def test_import_route_cancel_keeps_the_hub_visible(self):
        planner = self.make_app()
        planner.import_route = Mock(return_value=False)
        planner.show_legacy = Mock()
        factory = self.fake_launch_hub()
        planner.show_hub()
        factory.call_args.args[1]['import_route']()
        planner.show_legacy.assert_not_called()
        planner.hub.withdraw.assert_not_called()

    def test_hub_export_route_forwards_the_selected_route_and_the_hub_as_parent(self):
        # 不 mock export_route 本身：走真实方法体与真实签名 (route, parent)，
        # 只替换对话框 API，证明它收到的是 self.route 且 parent 就是 hub。
        planner = self.make_app()
        planner.route = {'name': '山谷采集练习', 'mode': 'route_following',
                         'points': [], 'map': {'id': '100000', 'version': '1'}}
        factory = self.fake_launch_hub()
        planner.show_hub()
        with patch.object(app.messagebox, 'askokcancel', return_value=False) as ask:
            factory.call_args.args[1]['export_route']()
        ask.assert_called_once()
        assert ask.call_args.args[0] == '分享预览'
        assert '山谷采集练习' in ask.call_args.args[1]      # 摘要用到的 route 就是 self.route
        assert '路线跟随' in ask.call_args.args[1]          # MODE_LABELS[route['mode']] 可解析
        assert ask.call_args.kwargs['parent'] is planner.hub

    def test_existing_dialog_methods_keep_their_parent_signature(self):
        # Task 4 只改调用侧：三个方法已能接收 parent，签名与默认值都不许变。
        import inspect

        assert str(inspect.signature(app.App.export_route)) == '(self, route, parent)'
        assert str(inspect.signature(app.App.import_route)) == '(self, parent=None)'
        assert str(inspect.signature(app.App.configure)) == '(self, parent=None)'

    def test_settings_close_refreshes_route_state_and_capture_controls(self):
        planner = self.make_app()
        planner.active = object()
        planner.configure = Mock(
            side_effect=lambda parent=None: setattr(planner, 'active', object()))
        planner._refresh_capture_controls = Mock()
        planner.refresh = Mock()
        factory = self.fake_launch_hub()
        planner.show_hub()
        factory.call_args.args[1]['settings']()
        planner.configure.assert_called_once_with(parent=planner.hub)
        planner._refresh_capture_controls.assert_called_once()
        planner.hub.refresh.assert_called_once()
        planner.refresh.assert_called_once()          # active 变化才刷新路线

    def test_settings_close_without_active_change_skips_route_refresh(self):
        planner = self.make_app()
        planner.active = object()
        planner.configure = Mock()
        planner._refresh_capture_controls = Mock()
        planner.refresh = Mock()
        factory = self.fake_launch_hub()
        planner.show_hub()
        factory.call_args.args[1]['settings']()
        planner.refresh.assert_not_called()

    def test_hub_exit_calls_the_single_close_path(self):
        planner = self.make_app()
        planner.close = Mock()
        factory = self.fake_launch_hub()
        planner.show_hub()
        factory.call_args.args[1]['exit']()
        planner.close.assert_called_once()


class AppSurfaceState(_AppSurfaceCases, unittest.TestCase):
    pass


class _PickerCloseCases(PickerCase):
    """Task 4 引入 on_home 的控件级验收；Task 6 只在其上增加取景 UI。"""

    def test_on_home_defaults_to_on_exit_when_not_supplied(self):
        picker = self.build_picker()              # 不传 on_home
        assert picker.on_home is picker.on_exit   # 旧调用方关闭语义不变

    def test_picker_close_uses_on_home_when_supplied(self):
        home = Mock()
        picker = self.build_picker(on_home=home)
        assert picker.on_home is home
        assert picker.protocol.call_args.args == ('WM_DELETE_WINDOW', home)


class PickerClose(_PickerCloseCases, unittest.TestCase):
    pass
```

（`test_main_shows_the_hub_instead_of_the_picker` 需要真实改 fake Planner，不是注释占位：
测试里定义 `class Planner` 实现 `show_hub`/`search_catalog` 记录调用，断言 `calls == ['show_hub']`。
`test_real_app_init_binds_the_window_close_protocol_to_close_planner` 由 `AppCase.init_app` 跑真实
`App.__init__`；`test_search_catalog_passes_on_home_to_the_fresh_picker` 由 `AppCase.fake_picker`
截获 `susu_ui.choose_points` 的实参；`_PickerCloseCases` 用 `PickerCase.build_picker(on_home=...)`
覆盖 `_Picker` 自身的关闭注册。只直接调用 `close_planner()` 的用例**不能**替代其中任何一条。）

- [ ] **Step 2: 运行并确认失败**

Run: `python -B -m pytest tests/test_launch_hub.py tests/test_diagnostic_migration.py -q`
Expected: FAIL（`App.show_hub` 不存在；`app.py:110` 仍绑定 `App.close`；`choose_points`/
`_Picker` 尚无 `on_home`，`search_catalog()` 也没传它）。

- [ ] **Step 3: 实现**

按上述接口与状态机实现；`show_hub()` 回调表用 `functools.partial`/闭包绑定 `self` 与 `hub`；
`LaunchHub(parent, callbacks, state, metrics=..., version=DIAGNOSTIC_VERSION)` 的 `callbacks` 是 `Mapping[str, Callable[[], None]]`。
关闭接线按以下顺序落地，全部属于本任务：

1. `App.__init__`（`app.py:110`，`build()` 之后）把
   `root.protocol('WM_DELETE_WINDOW', self.close)` 改为
   `root.protocol('WM_DELETE_WINDOW', self.close_planner)`；`App.close()` 只留给 hub 的
   `exit` 回调与 `main()` 收尾。
2. `App.close_planner()` 实现为 `self.root.withdraw()` + `self.show_hub()`，不 `destroy` root。
3. `App.search_catalog()` 新建 Picker 的 `choose_points(...)` 调用增加
   `on_home=self.show_hub`（保留现有 `on_exit=self.close`）。
4. `susu_ui.choose_points` 与 `_Picker.__init__` 增加关键字可选参数 `on_home=None`；
   `_Picker` 保存 `self.on_exit = on_exit`、`self.on_home = on_exit if on_home is None else on_home`，
   关闭按钮与 Esc 调 `self.on_home`。不得把 `on_home` 做成位置参数或必填参数。

- [ ] **Step 4: 重跑定向 + 兼容性回归**

Run: `python -B -m pytest tests/test_launch_hub.py tests/test_diagnostic_migration.py tests/test_exploration_ui.py -q`
Expected: PASS；`test_diagnostic_migration` 的 fake 已同步为 `show_hub`。

- [ ] **Step 5: 提交**

```bash
git add app.py susu_ui.py tests/test_launch_hub.py tests/test_diagnostic_migration.py
git commit -m "feat: route startup and window closing through the launch hub"
```

---

### Task 5: 双规划器探索数据导入/导出

**Files:**
- Modify: `app.py:550-608`（`export_exploration` / `import_exploration` / 导入后刷新）
- Modify: `app.py:112-227`（`build()` 的「探索数据」行；复用 Task 4 已定义的
  `surface = partial(planner_surface, glass)`，本任务不得再定义第二个 `surface`）
- Modify: `app.py:610-624`（注入 Picker 回调时绑定 `parent`）
- Test: `tests/test_exploration_ui.py`

**Interfaces:**
- Produces:

```python
App.export_exploration(self, parent=None) -> bool
App.import_exploration(self, parent=None) -> bool
App.export_exploration_button / App.import_exploration_button   # 属性契约，不得改名
App._refresh_data_surfaces(self) -> None    # 本任务产出；Task 4 不定义、不调用它
App._exploration_action_row(self, parent, surface, button, *, before) -> tk.Widget
# surface 与 Task 4 的 _home_action_row 是同一个 build() 局部 helper：
#   surface = partial(planner_surface, glass)；surface(parent) == planner_surface(glass, parent)
```

- `parent = parent or self._dialog_parent()`；所有 `filedialog`/`messagebox`/`show_error`
  使用该 `parent`，不落回隐藏的 root。`parent` 保持**可选、默认 `None`**：不得改成必填、
  不得改成 keyword-only，也不得在回调侧再包一层 `parent or self.root`（那会绕过 Task 4 的
  `_dialog_parent()` 顺序）。
- **三处调用点的 parent 归属（消歧，规格 2.2、4.1、4.2）：**

  | 调用点 | 实际传参 | 得到的父窗口 |
  |---|---|---|
  | 原规划器右侧「探索数据」两个按钮 | `self.export_exploration()` / `self.import_exploration()`（**都不传**） | 走默认 `self._dialog_parent()`，锚定当前可见表面 |
  | 素素 Picker 的两个既有回调 | `lambda: self.export_exploration(parent=self.home)`（导入同理） | 显式锚定 Picker；不依赖 `_dialog_parent()` 去猜 |
  | 启动面板第 5/6 项 | `self.export_exploration(parent=hub)` / `self.import_exploration(parent=hub)`（在 Task 4 的 `show_hub` 闭包里） | 锚定面板；**这两个 hub 回调不在 Task 5 创建**，Task 5 只负责让方法接受 `parent` |

  同一个 `App.export_exploration` 被三处复用，只有入参不同；任务边界是：
  **Task 4 建 hub 回调并传 `hub`，Task 5 让方法接受 `parent` 并给 Picker 绑定 `self.home`，
  原规划器按钮保持无参调用。** 任何一处写成 `parent=self.root`、或在 Picker 侧省略
  `parent=self.home`，都会让对话框挂到隐藏窗口，属实现错误。
- 数据契约不变：`exploration_transfer` 的 `SCHEMA/VERSION/build_document/parse_document/
  preview_import/commit_import/format_report` 均不改；只合并 `preview.new`。
- 成功后统一 `self._refresh_data_surfaces()`：`self.home.refresh_explored()`（Picker 重读
  `is_explored`，勾选图标与计数不重建窗口就更新）、`self.draw()`、`self.refresh()`、
  `hub.refresh_footer()`（hub 存在时）。
- 失败（取消/解析失败/无新增）零写入，`show_error` 不含绝对路径。
- 原规划器右侧动作区新增一行「探索数据」：`导出探索进度`、`导入探索进度`，
  紧邻「开始游戏导航」之前（排在「整条路线标记未探索」之后）；导航行之后另有一行
  「返回启动面板」，由 Task 4 的 `_home_action_row(after=nav_row)` 创建。始终可用；
  不新增顶部工具栏按钮。
- `_exploration_action_row` 由 `build()` 在 `self.unmark_route_button.pack(...)`（`app.py:219`）
  之后调用一次，创建 `row = surface(parent)` 并把两个按钮的引用存到
  `self.export_exploration_button` / `self.import_exploration_button`。
- **布局管理器（消歧）：`actions` 是 pack 容器**（`app.py:207` 的 `actions.pack(...)`、
  `216-226` 的逐行 `pack`），**新行只能用 pack**：`row.pack(fill='x', pady=1, before=before)`，
  两个按钮 `pack(side='left', fill='x', expand=True)`。禁止对 `actions`、`row` 或两个按钮
  调用 `grid`/`grid_configure`，也不得把既有行改成 grid。
- **顺序锚点（消歧）：** `build()` 先把 `nav_row` 建好并 `nav_row.pack(...)`，再把 `nav_row`
  作为 `before=` 传给 `_exploration_action_row`；Tk 的 `pack(before=...)` 把新行插到导航行之前。
  最终 pack 顺序为「整条路线标记未探索」→「探索数据」→「开始游戏导航」→「返回启动面板」；
  探索行与导航行相邻，返回启动面板行紧随导航行之后，不依赖 `grid_size()`。
- `build()` 把**同一个** `surface = partial(planner_surface, glass)` 传给
  `_exploration_action_row` 与 Task 4 的 `_home_action_row`（定义位置见 Task 4 的
  「`build()` 内的统一 `surface` helper」；本任务不得再定义第二个 `surface`，也不得写成
  `lambda p: planner_surface(glass, p)` 的另一份副本），并把 `button=button`（`build()` 内的
  局部按钮工厂）一并传入；测试因此可用假 `surface`/`button` 调用该方法而不建任何 Tk 控件。
- `search_catalog()` 注入探索回调时绑定 `parent=self.home`；面板绑 `parent=hub`。

- [ ] **Step 1: 写失败测试**

测试文件顶部必须 `import exploration_transfer`。`app.py` 在方法内部 `import exploration_transfer`，
模块命名空间**没有** `app.exploration_transfer`，所以补丁目标只能是测试导入的同名模块。
`Path` 在 `app.py` 模块级导入，`patch.object(app.Path, 'read_text')` 有效；成功与预览路径还必须替换
`app.messagebox.askokcancel` 与 `app.messagebox.showinfo`，否则会真的创建 Tk 对话框。
**零写入用例必须跑真实 `commit_import`**：用隔离的 `_FakeExploration`（只实现 `marked` 与真实插入
语义的 `mark_many`），断言取消/解析失败/无新增之后 `marked` 集合与 `writes` 记录**逐项未变**；
只 patch `commit_import` 再断言「未被调用」是空断言（mock 漏调用也能通过），不得使用。
**注意分支覆盖**：`App.import_exploration` 在 `preview.new` 为空时**提前返回**
（`app.py:591` 的 `if not preview.new or not messagebox.askokcancel(...)`），因此「无新增」用例
根本走不到 `commit_import`。层内零写入必须另有一条**直接调用**
`exploration_transfer.commit_import(store, preview)` 的用例，断言 `store.writes == []`，
见下面的 `test_commit_import_itself_skips_an_empty_preview`；两条用例分别锁住「App 提前返回」
与「commit_import 层内不写」。
本文件不建控件，故用例放在**普通 mixin** `_ExplorationTransferCases`（不继承
`unittest.TestCase`）里，由最后一层 `ExplorationTransfer` 收集；mixin 只提供
`self.import_planner()` 与 `self.explorer` 两个工厂。所有用例都用**合法文档**驱动，确保进入
目标分支（用户取消、0 新增），而不是因读取不存在的路径抛 `OSError` 后“碰巧”返回 `False`：

```python
import unittest
from contextlib import ExitStack
from unittest.mock import Mock, patch

import app
import exploration_transfer
import susu_ui

# 本文件已有自己的模块级守卫（tests/test_exploration_ui.py:18-32），不改守卫、不重复导入。

VALID_DOCUMENT = ('{"schema": "azurpromilia.exploration", "version": 1, '
                  '"areas": [{"area": "a", "points": ["p1"]}]}')


class _FakeExploration:
    """隔离的 Explorer 替身：`mark_many` 与真实库一样只插入缺失点位。"""

    def __init__(self, marked=()):
        self.marked = set(marked)
        self.writes = []

    def mark_many(self, area, points):
        added = 0
        for point in points:
            key = (str(area), str(point))
            self.writes.append(key)
            if key not in self.marked:
                self.marked.add(key)
                added += 1
        return added


class _ExplorationTransferCases:
    """App.__new__ 替身；无控件、无 Tk，只替换对话框与文件读取。"""

    def import_planner(self, marked=()):
        """不预置任何对话框替换：askopenfilename 由各用例在自己的 with 内替换，
        chooser.assert_called_once() 即证明调用落在替换函数上、没有真的弹窗。"""
        planner = app.App.__new__(app.App)
        planner.root = Mock(); planner.hub = None
        planner.home = Mock(winfo_exists=Mock(return_value=True),
                            winfo_viewable=Mock(return_value=True))
        self.explorer = _FakeExploration(marked)
        planner.exploration = self.explorer
        planner.catalog = [{'id': 'a', 'points': [{'id': 'p1'}]}]
        planner.draw = Mock(); planner.refresh = Mock()
        planner.status = Mock()
        return planner

    def test_export_uses_the_visible_surface_as_dialog_parent(self):
        planner = self.import_planner()
        with patch.object(app.filedialog, 'asksaveasfilename', return_value='') as chooser:
            assert planner.export_exploration() is False
        assert chooser.call_args.kwargs['parent'] is planner.home

    def test_cancelled_import_writes_nothing(self):
        planner = self.import_planner()          # marked 起始为空集
        with patch.object(app.filedialog, 'askopenfilename',
                          return_value='C:/tmp/x.json') as chooser, \
             patch.object(app.Path, 'read_text', return_value=VALID_DOCUMENT), \
             patch.object(app.messagebox, 'askokcancel', return_value=False) as ask:
            assert planner.import_exploration() is False
        chooser.assert_called_once()             # 走的是替换函数，没有真的弹出选择器
        ask.assert_called_once()                 # 确实问过，用户点了取消
        assert planner.exploration.writes == []  # 真实 commit_import 未触及替身
        assert planner.exploration.marked == set()

    def test_corrupt_document_reports_an_error_and_keeps_the_database(self):
        planner = self.import_planner()
        with patch.object(app.filedialog, 'askopenfilename',
                          return_value='C:/tmp/x.json') as chooser, \
             patch.object(app.Path, 'read_text', return_value='{not json'), \
             patch.object(app.error_log, 'show_error') as show:
            assert planner.import_exploration() is False
        chooser.assert_called_once()
        show.assert_called_once()
        assert planner.exploration.writes == []
        assert planner.exploration.marked == set()

    def test_import_without_new_points_does_not_ask_and_does_not_write(self):
        planner = self.import_planner(marked={('a', 'p1')})   # 该点已标记
        with patch.object(app.filedialog, 'askopenfilename',
                          return_value='C:/tmp/x.json') as chooser, \
             patch.object(app.Path, 'read_text', return_value=VALID_DOCUMENT), \
             patch.object(app.messagebox, 'askokcancel') as ask:
            assert planner.import_exploration() is False
        chooser.assert_called_once()
        ask.assert_not_called()                  # preview.new 为空，不问也不写
        assert planner.exploration.writes == []
        assert planner.exploration.marked == {('a', 'p1')}

    def test_commit_import_itself_skips_an_empty_preview(self):
        """`App.import_exploration` 对空 `new` 在 app.py:591 提前返回，
        所以“层内零写入”必须直接对 `commit_import` 断言。"""
        planner = self.import_planner(marked={('a', 'p1')})
        preview = exploration_transfer.preview_import(
            planner.exploration.marked, {'a': {'p1'}}, VALID_DOCUMENT)
        assert (preview.new, preview.existing_count) == ([], 1)
        result = exploration_transfer.commit_import(planner.exploration, preview)
        assert result.added == 0
        assert planner.exploration.writes == []          # 未调用 mark_many
        assert planner.exploration.marked == {('a', 'p1')}   # 既有标记原样保留

    def test_import_refreshes_both_planners_and_the_hub_footer(self):
        planner = self.import_planner()
        planner.hub = Mock()                     # 只有这条用例需要面板页脚
        with patch.object(app.filedialog, 'askopenfilename',
                          return_value='C:/tmp/x.json') as chooser, \
             patch.object(app.messagebox, 'askokcancel', return_value=True), \
             patch.object(app.messagebox, 'showinfo') as info:
            assert planner.import_exploration() is True
        chooser.assert_called_once()
        info.assert_called_once()                # 成功提示也必须用替换函数，不得真弹窗
        assert planner.exploration.writes == [('a', 'p1')]   # 真实 commit_import 写入
        assert planner.exploration.marked == {('a', 'p1')}
        planner.home.refresh_explored.assert_called_once()
        planner.draw.assert_called_once()
        planner.refresh.assert_called_once()
        planner.hub.refresh_footer.assert_called_once()

    def test_import_without_a_hub_still_refreshes_both_planners(self):
        # hub 为 None 的真实路径：ImportError 降级从未建过面板
        planner = self.import_planner()
        assert planner.hub is None
        with patch.object(app.filedialog, 'askopenfilename',
                          return_value='C:/tmp/x.json'), \
             patch.object(app.messagebox, 'askokcancel', return_value=True), \
             patch.object(app.messagebox, 'showinfo'):
            assert planner.import_exploration() is True
        # 守卫生效：不抛 AttributeError，两个规划器照常刷新
        planner.home.refresh_explored.assert_called_once()
        planner.draw.assert_called_once()
        planner.refresh.assert_called_once()

    def test_refresh_data_surfaces_tolerates_a_missing_picker(self):
        # home 为 None 的真实路径：Picker 已销毁/从未创建；不得抛 AttributeError
        planner = self.import_planner()
        planner.home = None
        planner.hub = Mock()
        planner._refresh_data_surfaces()         # 必须用 getattr(..., None) 守卫
        planner.draw.assert_called_once()        # 其它表面照常刷新
        planner.refresh.assert_called_once()
        planner.hub.refresh_footer.assert_called_once()

    def test_legacy_exploration_row_packs_before_the_navigation_row(self):
        planner = app.App.__new__(app.App)
        planner.export_exploration = Mock(); planner.import_exploration = Mock()
        parent, nav_row = Mock(), Mock()         # nav_row 由 build() 建好并先 pack
        rows, created = [], []

        def surface(p):
            row = Mock(); rows.append((p, row)); return row

        def button(p, **options):
            widget = Mock(text=options['text'], options=options)
            created.append((p, widget)); return widget

        row = planner._exploration_action_row(parent, surface, button, before=nav_row)
        assert row is rows[0][1] and rows[0][0] is parent
        # 新行用 pack 插到导航行之前：不读 grid_size()、不调用 grid
        assert row.pack.call_args.kwargs['before'] is nav_row
        assert row.pack.call_args.kwargs['fill'] == 'x'
        row.grid.assert_not_called()
        assert [w.text for _, w in created] == ['导出探索进度', '导入探索进度']
        assert all(p is row for p, _ in created)  # 两个按钮都挂在新建的 row 上
        assert planner.export_exploration_button is created[0][1]
        assert planner.import_exploration_button is created[1][1]
        assert created[0][1].options['command'] is planner.export_exploration
        assert created[1][1].options['command'] is planner.import_exploration
        created[0][1].options['command']()       # 真实按钮的 command 必须路由到 App 方法
        created[1][1].options['command']()
        planner.export_exploration.assert_called_once_with()
        planner.import_exploration.assert_called_once_with()
        for _, widget in created:
            assert widget.pack.call_args.kwargs['side'] == 'left'
            assert widget.pack.call_args.kwargs['expand'] is True
            widget.grid.assert_not_called()      # actions 是 pack 容器，按钮不得用 grid

    def test_build_packs_the_exploration_row_between_unmark_and_navigation(self):
        """build() 先 `pack` 好 `nav_row`，再把 `nav_row` 作为 `before=` 交给
        `_exploration_action_row`；最终 pack 顺序由 `pack_slaves()` 断言。"""
        created = []

        class PackWidget(Mock):
            """按 Tk 语义维护 pack 顺序；不创建解释器、不实现真实几何管理。"""

            def __init__(self, kind=None, parent=None, **options):
                super().__init__()
                self.kind, self.master, self.options = kind, parent, options
                self._packed = []
                created.append(self)

            def _get_child_mock(self, **kwargs):
                return Mock(**kwargs)

            def pack_slaves(self):
                return list(self._packed)

            def pack(self, **options):
                self.pack_options = options
                before = options.get('before')
                # 顺序锚点：插入时 nav_row 必须已经在容器里（build 先 pack nav_row）
                self.before_was_already_packed = (
                    before is not None and before in self.master._packed)
                if before is None:
                    self.master._packed.append(self)
                else:
                    self.master._packed.insert(self.master._packed.index(before), self)

            def pack_info(self):
                return {'in': self.master, **self.pack_options}

        def factory(kind):
            class Native(PackWidget):
                def __init__(self, parent=None, **options):
                    super().__init__(kind, parent, **options)
                    self.winfo_children = lambda: [w for w in created if w.master is self]
                    if kind == 'Canvas':
                        self.find_withtag.return_value = ()
                    elif kind == 'Panedwindow':
                        self.cget.return_value = 'Fixture.TPanedwindow'
            return Native

        manager = Mock()
        with ExitStack() as stack:
            for module, names in ((app.tk, 'Frame Label Canvas Listbox'),
                                  (app.ttk, 'Frame Label Combobox Panedwindow '
                                            'Button Checkbutton')):
                for name in names.split():
                    stack.enter_context(patch.object(module, name, factory(name)))
            stack.enter_context(patch.object(app, 'HomeGlass',
                                             return_value=Mock()))
            stack.enter_context(patch.object(app, 'theme_manager',
                                             Mock(return_value=manager)))
            stack.enter_context(patch.object(app, 'RouteModeControl'))
            stack.enter_context(patch.object(susu_ui, 'RouteModeControl'))
            planner = app.App.__new__(app.App)
            planner.root, planner.filter = Mock(), Mock()
            planner.subtitle, planner.status = Mock(), Mock()
            planner.navigate, planner.settings = Mock(), {'capture_mode': 'fixed'}
            planner.metrics = Mock(window=(1160, 750), minimum=(860, 580),
                                   sidebar=315, breakpoint='regular', scale=1.0,
                                   height_guard=False)
            planner.build()

        actions = next(w for w in created
                       if any(child.options.get('text') == '整条路线标记未探索'
                              for child in w.pack_slaves()))
        slaves = actions.pack_slaves()
        unmark = next(w for w in slaves
                      if w.options.get('text') == '整条路线标记未探索')
        exploration_row = next(w for w in slaves
                               if any(c.options.get('text') == '导出探索进度'
                                      for c in w.pack_slaves()))
        nav_row = next(w for w in slaves
                       if any(c.options.get('text') == '开始游戏导航'
                              for c in w.pack_slaves()))
        home_row = next(w for w in slaves
                        if any(c.options.get('text') == '返回启动面板'
                               for c in w.pack_slaves()))
        assert slaves.index(unmark) < slaves.index(exploration_row)
        assert slaves.index(exploration_row) + 1 == slaves.index(nav_row)   # 紧邻导航行之前
        assert slaves.index(nav_row) < slaves.index(home_row)               # 返回启动面板紧随其后
        assert exploration_row.pack_info()['before'] is nav_row
        assert exploration_row.before_was_already_packed is True
        assert home_row.pack_info()['after'] is nav_row
        assert exploration_row.grid_configure.call_args is None     # actions 只允许 pack
        assert planner.export_exploration_button.options['text'] == '导出探索进度'
        assert planner.import_exploration_button.options['text'] == '导入探索进度'


class ExplorationTransfer(_ExplorationTransferCases, unittest.TestCase):
    pass
```

（`_ExplorationTransferCases` 是普通 mixin，**不**继承 `unittest.TestCase`，所以不会被重复收集；
`unittest.TestCase` 只出现在 `ExplorationTransfer` 这一层。`self.import_planner` 只定义一次。）

- [ ] **Step 2: 运行并确认失败**

Run: `python -B -m pytest tests/test_exploration_ui.py -q`
Expected: FAIL（`export_exploration` 不接受 `parent`）。

- [ ] **Step 3: 实现**

两个方法加 `parent` 参数并替换所有 `self.root`；导入成功处改调 `_refresh_data_surfaces()`；
`build()` 在「整条路线标记未探索」之后插入 `_exploration_action_row`；`search_catalog()` 注入
`on_export_exploration=lambda: self.export_exploration(self.home)`（导入同理）。

- [ ] **Step 4: 重跑定向 + 现有探索套件**

Run: `python -B -m pytest tests/test_exploration_ui.py tests/test_exploration_transfer.py tests/test_route_marks.py -q`
Expected: PASS。

- [ ] **Step 5: 提交**

```bash
git add app.py tests/test_exploration_ui.py
git commit -m "feat: share exploration transfer between both planners"
```

---

### Task 6: 素素 Picker 取景切换（含主题切换刷新）

**Files:**
- Modify: `capture_target.py`（新增纯状态）
- Modify: `susu_ui.py:26-41, 84-109, 137-157`（`on_home` 已在 Task 4 引入并保持不变；
  本任务只新增 `capture`/`on_capture_toggle` 与取景控件）
- Modify: `app.py:238-265, 1040-1057`
- Test: `tests/test_capture_toggle_ui.py`

**Interfaces:**
- Produces:

```python
@dataclass(frozen=True)
class CaptureState:
    mode: str      # FIXED | FOREGROUND_COMPAT
    locked: bool
    reason: str    # 锁定时的人类可读原因，否则 ''

def capture_state(settings) -> CaptureState: ...
def capture_button_text(state: CaptureState) -> str: ...

choose_points(..., capture=None, on_capture_toggle=None)   # on_home 已在 Task 4 引入
_Picker.refresh_capture(self) -> None
_Picker.on_home            # Task 4 已保存；本任务不得改回 on_exit 或删除该回退
App._refresh_capture_controls(self) -> None
```

Status 区控件契约：`_Picker.capture_mode_label`（`ttk.Label`，文案 `取景模式：固定窗口` /
`取景模式：前台兼容`）、`_Picker.capture_reason_label`（muted 说明，无理由时 `grid_remove()`）、
`_Picker.capture_button`（`ttk.Button`，`capture`/`on_capture_toggle` 均为 `None` 时不创建）、
`_Picker.capture_reason_text`（`str`，无理由时为 `''`）、`_Picker.legend_frame`（图例容器，
`pack` 进 `map_panel`）、`_Picker.legend_high` 与 `_Picker.legend_hint`（两行图例控件，
**在 `legend_frame` 内用 `grid`**，`height_guard` 时 `grid_remove()`）、
`_Picker._toggle_capture()`（点击处理：`locked` 时**提前返回**，不调用 `on_capture_toggle`；
否则调用一次并把返回的新 `CaptureState` 交给 `refresh_capture(state)`）。
`_Picker.metrics` / `_Picker.height_guard` 由 Task 2 提供。

- **布局管理器（消歧，照现有 `susu_ui.py` 层级）：**
  - `panel` 只用 `grid`：`map_panel.grid(row=1, column=0, sticky='nsew')`、
    `side.grid(row=1, column=1, sticky='nsew')`。**不得把 `map_panel` 改成 `pack`**——
    同一父容器内混用 `pack`/`grid` 会抛 `TclError`，Task 2 的列宽配置也依赖现有 grid 结构。
  - `map_panel` 内部只用 `pack`：`top`、区域选择、新增的 `legend_frame`、`canvas` 依次
    `pack(fill='x'...)` / `canvas.pack(fill='both', expand=True)`。
  - 新增 `self.legend_frame = ttk.Frame(map_panel)`（**不用 `planner_surface`**：该容器只承担
    分组与 pack 定位，不画面板底；用 `planner_surface` 会额外套一层 `padding=10` 的玻璃面板，
    改变 `map_panel` 的垂直间距），紧随区域选择之后 `legend_frame.pack(fill='x', pady=(0, 4))`，
    替代原来两条独立 `label(...)` 的直接 pack。
  - **只有 `legend_frame` 内部用 `grid`**：`legend_hint.grid(row=0, column=0, sticky='w')`、
    `legend_high.grid(row=1, column=0, sticky='w')`（行序按 spec 固定：提示行 `row=0` 在上、
    高处行 `row=1` 在下，与规格 §6.2 逐项相同；**这是相对现状的有意调整，不是“与现状一致”**——
    现状两条 label 是直接 `pack`，本次改为 `legend_frame` 内的 `grid`）；因此 `height_guard`
    用 `grid_remove()` 是合法的（对 pack 管理的控件调用 `grid_remove()` 才是错的）。

- 合法取值只有 `capture_target.FIXED == 'fixed'` 与
  `capture_target.FOREGROUND_COMPAT == 'foreground_compat'`（`CAPTURE_MODES`）；
  其它值（含 `'foreground'`、`'bogus'`、`None`、非 dict）一律回落 `FIXED`。
- 文案（与原规划器逐字一致）：

| 条件 | 文案 |
|---|---|
| `locked` | `取景：前台兼容 · 已锁定` |
| 偏好前台兼容 | `取景：前台兼容（点击切换）` |
| 偏好固定窗口 | `取景：固定窗口（点击切换）` |

状态区（按钮下方一行）只反映**生效**的取景模式，锁定与否都一样：

| 生效模式 | `capture_mode_label` 文案 |
|---|---|
| `FOREGROUND_COMPAT`（含稀有奇波锁定） | `取景模式：前台兼容` |
| `FIXED` | `取景模式：固定窗口` |

- `capture_state` 与 `overlay.effective_capture_mode` 判定一致；`rare_kibo_enabled is True` →
  `FOREGROUND_COMPAT` + `locked=True`，`reason='稀有奇波提醒开启时使用前台兼容'`，
  **不写回** `capture_mode`。
- **刷新时机**（规格 5.2/5.3）：Picker 构造、`deiconify`、设置对话框关闭（保存或取消）、
  **主题切换**、从导航返回时调用 `refresh_capture()`；主题切换不得改变 `capture_mode` 与稀有奇波开关。
- `on_capture_toggle()` 返回新 `CaptureState`；Picker 只刷新按钮与状态区文案，不写 `settings.json`。
- `locked` 时按钮 `state(['disabled'])`，下方 muted 文案显示 `reason`；点击不调用 toggle。
- `App._refresh_capture_controls()` 刷新原规划器取景按钮，并在 `self.home` 存在时调用
  `self.home.refresh_capture()`；**两处都必须先 `getattr(..., None)` 守卫**：`button =
  getattr(self, 'capture_button', None)`、`home = getattr(self, 'home', None)`，仅当非 `None`
  时才操作。`hub`/`home`/`capture_button` 缺失时各自跳过，不得抛 `AttributeError`。
  headless `App.__new__` 替身没有 `capture_button`，这条守卫就是该用例成立的前提；
  `_refresh_capture_controls()` 只依赖 `self.settings` 与这两个守卫，不得调用 `build()` 才创建的其它属性。
- **关闭回调（Task 4 已落地，本任务只保持不回退）：** `__init__` 的
  `self.on_exit = on_exit` / `self.on_home = on_exit if on_home is None else on_home`
  与「关闭按钮和 Esc 一律调用 `self.on_home`」已在 Task 4 完成，并由
  `test_on_home_defaults_to_on_exit_when_not_supplied`、`test_picker_close_uses_on_home_when_supplied`
  验收。Task 6 **不得**把关闭改回 `on_exit`、删除 `on_home` 参数或改写其默认值；
  新增 `capture`/`on_capture_toggle` 时必须保持 `on_home=None` 为关键字可选参数，
  保证 `App.search_catalog()` 传入的 `on_home=self.show_hub` 继续生效。
- `height_guard` 为真时隐藏两行图例。
- 主题回调：把 `_Picker.__init__` 现有 `manager.bind(self, lambda t: self.configure(background=t.paper))`
  改为同时调用 `self.refresh_capture()`。

- [ ] **Step 1: 写失败测试**（纯函数留在模块级；控件用例进 `_CaptureToggleCases(PickerCase)`）

```python
import unittest
from unittest.mock import Mock

from headless_fixtures import PickerCase, setUpModule, tearDownModule  # noqa: F401

import app
import overlay
import susu_ui
from capture_target import FIXED, FOREGROUND_COMPAT, CaptureState, capture_button_text, capture_state


def test_locked_state_wins_and_does_not_change_the_preference():
    state = capture_state({'capture_mode': 'fixed', 'rare_kibo_enabled': True})
    assert (state.mode, state.locked) == (FOREGROUND_COMPAT, True)
    assert capture_button_text(state) == '取景：前台兼容 · 已锁定'
    assert state.reason == '稀有奇波提醒开启时使用前台兼容'


def test_unlocking_restores_the_saved_preference():
    settings = {'capture_mode': FOREGROUND_COMPAT, 'rare_kibo_enabled': False}
    assert capture_state(settings).locked is False
    assert capture_state(settings).mode == FOREGROUND_COMPAT
    assert capture_state({'capture_mode': 'fixed'}).mode == FIXED


def test_only_the_two_capture_modes_are_legal():
    assert capture_state({'capture_mode': 'foreground'}).mode == FIXED
    assert capture_state({'capture_mode': 'bogus'}).mode == FIXED
    assert capture_state({'capture_mode': None}).mode == FIXED
    assert capture_state(None).mode == FIXED
    assert capture_state([]).mode == FIXED            # 非 dict
    assert capture_state({'capture_mode': FOREGROUND_COMPAT}).mode == FOREGROUND_COMPAT


def test_capture_state_matches_the_overlay_decision():
    cases = ({}, {'capture_mode': 'fixed'}, {'capture_mode': FOREGROUND_COMPAT},
             {'capture_mode': 'bogus'}, {'rare_kibo_enabled': True},
             {'rare_kibo_enabled': True, 'capture_mode': 'fixed'},
             None, [])
    for settings in cases:
        expected = overlay.effective_capture_mode(settings)
        assert capture_state(settings).mode == expected


class _CaptureToggleCases(PickerCase):
    def test_picker_without_capture_callback_hides_the_control(self):
        picker = self.build_picker()
        assert getattr(picker, 'capture_button', None) is None

    def test_locked_picker_button_is_disabled_and_never_calls_toggle(self):
        picker = self.build_picker(capture=lambda: CaptureState(FOREGROUND_COMPAT, True, 'r'),
                                   on_capture_toggle=Mock())
        picker.capture_button.state.assert_called_with(['disabled'])
        picker.capture_mode_label.configure.assert_called_with(text='取景模式：前台兼容')
        picker._toggle_capture()
        picker.on_capture_toggle.assert_not_called()
        assert picker.capture_reason_text == 'r'

    def test_picker_status_area_names_the_effective_capture_mode(self):
        fixed = self.build_picker(capture=lambda: CaptureState(FIXED, False, ''))
        assert fixed.capture_mode_label.configure.call_args.kwargs['text'] == '取景模式：固定窗口'
        compat = self.build_picker(capture=lambda: CaptureState(FOREGROUND_COMPAT, False, ''))
        assert compat.capture_mode_label.configure.call_args.kwargs['text'] == '取景模式：前台兼容'

    def test_fixed_preference_keeps_the_switch_copy(self):
        picker = self.build_picker(capture=lambda: CaptureState(FIXED, False, ''))
        assert picker.capture_button.configure.call_args.kwargs['text'] == \
               '取景：固定窗口（点击切换）'

    def test_toggle_uses_the_returned_state_and_never_writes_settings(self):
        fresh = CaptureState(FOREGROUND_COMPAT, False, '')
        picker = self.build_picker(capture=lambda: CaptureState(FIXED, False, ''),
                                   on_capture_toggle=Mock(return_value=fresh))
        picker.capture_mode_label.configure.assert_called_with(text='取景模式：固定窗口')
        picker._toggle_capture()
        assert picker.capture_button.configure.call_args.kwargs['text'] == '取景：前台兼容（点击切换）'
        picker.capture_button.state.assert_called_with(['!disabled'])
        picker.capture_mode_label.configure.assert_called_with(text='取景模式：前台兼容')
        picker.on_capture_toggle.assert_called_once_with()

    def test_picker_refreshes_capture_on_deiconify(self):
        picker = self.build_picker(capture=Mock(return_value=CaptureState(FIXED, False, '')))
        picker.refresh_capture = Mock()
        picker.deiconify()
        picker.refresh_capture.assert_called_once()

    def test_settings_close_tolerates_a_missing_legacy_capture_button(self):
        # headless App.__new__ 替身没有 capture_button：getattr 守卫必须跳过而非抛错
        picker = self.build_picker(capture=lambda: CaptureState(FIXED, False, ''))
        picker.refresh_capture = Mock()
        planner = app.App.__new__(app.App)
        planner.root = Mock()
        planner.hub, planner.home, planner.nav = None, picker, None
        planner.settings = {'capture_mode': 'fixed', 'rare_kibo_enabled': False}
        assert getattr(planner, 'capture_button', None) is None
        planner._refresh_capture_controls()          # 不得抛 AttributeError
        picker.refresh_capture.assert_called_once()

    def test_refresh_capture_controls_updates_the_legacy_button_when_present(self):
        picker = self.build_picker(capture=lambda: CaptureState(FIXED, False, ''))
        picker.refresh_capture = Mock()
        planner = app.App.__new__(app.App)
        planner.root = Mock()
        planner.hub, planner.home, planner.nav = None, picker, None
        planner.settings = {'capture_mode': 'fixed', 'rare_kibo_enabled': False}
        planner.capture_button = Mock()
        planner._refresh_capture_controls()
        planner.capture_button.configure.assert_called_once_with(
            text='取景：固定窗口（点击切换）')
        picker.refresh_capture.assert_called_once()

    def test_refresh_capture_controls_tolerates_a_missing_picker(self):
        # home 为 None：Picker 已销毁；仍须刷新原规划器按钮且不抛 AttributeError
        planner = app.App.__new__(app.App)
        planner.root = Mock()
        planner.hub, planner.home, planner.nav = None, None, None
        planner.settings = {'capture_mode': 'fixed', 'rare_kibo_enabled': False}
        planner.capture_button = Mock()
        planner._refresh_capture_controls()      # 必须用 getattr(..., None) 守卫
        planner.capture_button.configure.assert_called_once_with(
            text='取景：固定窗口（点击切换）')

    def test_theme_switch_refreshes_capture_without_changing_state(self):
        toggle = Mock()
        picker = self.build_picker(capture=lambda: CaptureState(FIXED, False, ''),
                                   on_capture_toggle=toggle)
        picker.refresh_capture = Mock()
        # 按 widget 取回调：manager.bind 还会为 root/hub 登记，索引 [-1] 不可靠
        self.theme_callback_for(picker)(Mock())
        picker.refresh_capture.assert_called_once()
        toggle.assert_not_called()                # 主题切换不得翻转取景偏好
        assert capture_state({'capture_mode': 'fixed'}).mode == FIXED

    def test_height_guard_hides_the_two_legend_rows(self):
        guarded = self.build_picker(screen=(800, 600))
        guarded.legend_high.grid_remove.assert_called_once()
        guarded.legend_hint.grid_remove.assert_called_once()

    def test_tall_picker_keeps_both_legend_rows(self):
        tall = self.build_picker(screen=(1920, 1080))
        tall.legend_high.grid_remove.assert_not_called()
        tall.legend_hint.grid_remove.assert_not_called()
        # 容器用 pack，行用 grid：与 map_panel 的 pack 布局共存且可 grid_remove
        assert tall.legend_frame.grid.call_args is None
        assert tall.legend_frame.pack.call_args.kwargs == {'fill': 'x', 'pady': (0, 4)}
        assert tall.legend_hint.grid.call_args.kwargs['row'] == 0
        assert tall.legend_high.grid.call_args.kwargs['row'] == 1


class CaptureToggleUI(_CaptureToggleCases, unittest.TestCase):
    pass
```

（`build_picker`/`theme_callback_for` 见文末「测试骨架」：`HeadlessCase.setUp` 把
`manager.bind` 的 `(widget, callback)` 依次记入 `theme_callbacks`，用例按 widget 取回调，
因此主题回调用例不依赖 `theme_manager` 的返回对象内部结构，也不依赖 bind 的调用顺序。）

- [ ] **Step 2: 运行并确认失败**

Run: `python -B -m pytest tests/test_capture_toggle_ui.py -q`
Expected: FAIL（`CaptureState` 不存在）。

- [ ] **Step 3: 实现**

- `capture_target.py` 增加纯函数（不 import tkinter）。
- `App._capture_button_text/_refresh_capture_button/toggle_capture_mode` 改调纯函数；
  新增 `_refresh_capture_controls()`；设置对话框 `<Destroy>` 钩子改调它（`app.py:1050-1057`）。
- Picker 在「创建路线/开始导航」行上方放取景按钮 + reason 标签；`refresh_capture()` 更新
  按钮 `configure(text=...)`／`state([...])`、`capture_mode_label.configure(text=取景模式：…)`，
  以及 reason 标签与 `capture_reason_text`（无理由时 `grid_remove()`）；
  `deiconify` 覆写为先 `super().deiconify()` 再刷新；
  `on_home` 的保存与关闭/Esc 调用已在 Task 4 完成，本任务**不改**这段关闭语义；
  图例两行保存为 `self.legend_high`/`self.legend_hint`，`height_guard` 时 `grid_remove()`。

- [ ] **Step 4: 重跑定向**

Run: `python -B -m pytest tests/test_capture_toggle_ui.py tests/test_navigation_mode.py tests/test_settings_experiments.py -q`
Expected: PASS（`tests/test_susu_ui.py` 的既有 Tk 用例保持不动，不纳入 headless 运行）。

- [ ] **Step 5: 提交**

```bash
git add capture_target.py susu_ui.py app.py tests/test_capture_toggle_ui.py
git commit -m "feat: share capture-mode toggle with the Susu picker"
```

---

### Task 7: 响应式重排（compact 折行、状态保持、去抖）

**Files:**
- Modify: `app.py:129-160, 206-227`
- Modify: `susu_ui.py:137-157, 243-284`
- Modify: `launch_hub.py`
- Modify: `tests/headless_fixtures.py`（`LegacyCase` 追加 `build_planner()`：真实 `App.build()` 的
  headless 构造，明确列出被替换的 Tk/ttk 控件工厂、`RouteModeControl`、`HomeGlass`、
  `theme_manager`、`Image` 与 `StringVar`/`BooleanVar`；`legacy()` 保持为纯属性替身）
- Test: `tests/test_planner_reflow.py`

**Fixture 清单（Task 7 需要的，全部来自 `tests/headless_fixtures.py`）：**

| 名称 | 提供者 | 用途 |
|---|---|---|
| `legacy()` | `LegacyCase` | 纯属性替身：`main`/`_header_actions`/`header_actions_frame`/`route` 等，不执行 `build()` |
| `build_planner(*, metrics=None)` | `LegacyCase`（本任务追加） | 跑**真实** `App.build()`；只替换控件构造器与外部协作者，不创建 Tk |
| `build_picker(...)` | `PickerCase` | Picker 折行与状态保持用例 |
| `build_hub(...)` | `HubCase` | 面板固定 4+4、compact 仍 4+4 与 `buttons_frame` 用例 |

`build_planner()` 的假工厂边界（实现时必须与此一致）：

- `app.tk`：`Frame Label Canvas Listbox` → `Widget` 型厂；`StringVar`/`BooleanVar` → `FakeVar`。
- `app.ttk`：`Frame Label Combobox Panedwindow Button Checkbutton` → `Widget` 型厂。
- `app.RouteModeControl` 与 `susu_ui.RouteModeControl` → `Mock`；`app.HomeGlass` → `self.glass`；
  `app.theme_manager` → `self.manager`；**`app.planner_surface` → `Mock`**（`app.py:24` 把
  `planner_surface` 导入成模块级名字，`build()` 里所有面板/字段都由它生成；不 patch 会去画
  真实的玻璃面板并读写 `Image`，属于漏 patch 的协作者）；`app.Image` → `Mock`（不得读磁盘底图）。
- **`build()` 的 `surface = partial(planner_surface, glass)` 依赖上面这条 patch**：`partial`
  在 `build()` 执行期才读取模块级 `planner_surface`，所以补丁生效；`surface(parent)` 返回
  `Mock`（不是 `Widget`），两个建行 helper 对它调用 `pack`/`grid` 都只记录在 Mock 上。
  **不要**把 `surface` 改成模块级常量或提前绑定，否则补丁拦不住，`build_planner()` 会去画真实面板。
- 预先赋值的属性：`root`（`winfo_width=1160`）、`filter`、`subtitle`、`status`、`navigate`、
  `settings={'capture_mode': 'fixed', 'rare_kibo_enabled': False}`、`metrics`（默认 1160×750
  regular），然后调用 `planner.build()`。
- 断言对象是 `Widget` 型厂留下的记录（`master`/`options`/`grid`/`grid_configure`），
  不需要真实 Tk 几何管理器；`build()` 内任何新控件种类都必须加入上面的工厂清单。

**Interfaces:**
- Consumes: `LayoutMetrics`、`breakpoint_for`。
- Produces: `App._relayout(breakpoint)`、`_Picker._relayout(breakpoint)`、`LaunchHub._relayout(breakpoint)`；
  `_Picker._on_configure(event)`（去抖后写 `_Picker._breakpoint`，仅档位变化才重排）；
  以及**内部测试钩子（非公开 API，见规格 §7.1）**：
  - `App.main`：`build()` 把现有局部 `main` 原样存为属性；**三档都不改 `orient`**。
  - `App.header_actions_frame`：顶栏四个按钮的单一 `ttk.Frame` 容器；compact 只对该容器
    `grid_configure(row=1, column=0, columnspan=2, sticky='ew')`。
  - `App._header_actions`：顶栏四个按钮的引用列表，按创建顺序；只作属性契约与断言，
    不承担重排。
  - `LaunchHub.buttons_frame`：面板两排按钮的单一 `ttk.Frame` 容器；`primary_row`/`transfer_row` 各固定 4 列；行列配置只作用于这些 Frame。
  下划线/内部属性不得当作对外契约。

规则（规格 6.2/6.4）：

| 档位 | 窗口逻辑宽 | Picker | 原规划器 | 面板 |
|---|---|---|---|---|
| compact | <1000 | 侧栏按公式 245–315（960 宽时 315；下限 240）；工具栏**折成两行**；地图优先 | 水平 `Panedwindow`（**不切 `orient`**），侧栏按公式 245–315（960 宽时 315）；工具栏两行 | 两排各 4 列（固定分组；只缩间距，标签逐字完整） |
| regular | 1000–1499 | 侧栏 315；单行工具栏 | 水平 `Panedwindow`，左 3 : 右 1 | 两排各 4 列 |
| wide | ≥1500 | 侧栏 ≤420；多余宽度给地图 | 同 regular，侧栏夹紧 420 | 两排各 4 列 |

- **compact 折行而非菜单**：控件仍实例化并保留属性引用（`export_button`、
  `import_exploration_button` 等），只改 `grid` 行列与 `padx`；`invoke()` 语义不变。
  「更多」菜单只是折行仍溢出时的备选，不是默认实现（规格 12.6）。
- **状态保持（规格 6.4）**：Picker 的 `chosen` 顺序、`route_name`、`search_text`、当前 Notebook 标签、
  `zoom/pan`、已探索集合；原规划器的选中路线下标、`mode`、`zoom/pan`、`route['progress']`。
  重排只调用 `grid_configure`、`sash_place` 这类几何调用，**不调用 `configure(orient=...)`**，
  不得销毁或重建这些控件与数据。
- **顶栏容器（规格 6.4）**：原规划器顶栏由 `pack` 改 `grid`，标题区列 0；四个按钮统一放进
  `self.header_actions_frame = ttk.Frame(header)` 再放到列 1。**三档都必须写死容器自己的
  `grid_configure` 参数，不能只处理 compact**：

  | 档位 | `header_actions_frame.grid_configure(...)` |
  |---|---|
  | compact | `row=1, column=0, columnspan=2, sticky='ew'` |
  | regular | `row=0, column=1, columnspan=1, sticky='w'` |
  | wide | `row=0, column=1, columnspan=1, sticky='w'` |

  四个按钮在容器内保持原 `grid` 行列，**不得逐个按钮调用 `grid_configure(row=1, columnspan=2)`**。
  `self._header_actions` 只保存四个按钮引用供断言，不承担重排。
  compact→regular/wide 必须**恢复**到首行首列：窗口拉宽后按钮区不能停在第二行。
- **分栏方向固定（规格 6.4）**：原规划器 compact/regular/wide 三档都保持水平 `Panedwindow`，
  只调用 `main.sash_place(0, min(metrics.sidebar, 420), 0)` 夹紧 sash；**任何档位都不调用
  `main.configure(orient=...)`**，compact 不改垂直分栏。
- **面板固定分组（规格 2.3/6.4）**：`LaunchHub` 的两排按钮挂在 `self.buttons_frame`；`primary_row` 与 `transfer_row` 各固定 4 个按钮。行列权重只调用 `buttons_frame`/两个行容器的 `columnconfigure`/`rowconfigure`，**不对 Toplevel 自身调用** `rowconfigure`/`columnconfigure`/`grid_*configure`。compact 只调 `padx/pady`、按钮内边距与按钮 `-width` 请求（逐字标签所需的字符格宽；按钮没有 `-wraplength`，绝不插入换行），**不得**改 button 的 `row`/`column`，不得跨行或改成 2 列 × 4 行。
- 只在档位变化时重排；同一档位只更新页脚 `wraplength`（label 专属选项）与画布尺寸；`after(120, ...)` 去抖。
- Picker 预先构建「右侧栏」与「底部栏」两个位置，重排时 `grid_configure` 到不同行列。
- 原规划器 `Panedwindow` 在超宽时把 sash 夹到 `min(metrics.sidebar, 420)`；不持久化 sash。
- 重排不得重复 `Image.open` 底图；主题切换与档位切换互不影响。

- [ ] **Step 1: 写失败测试**（全部 headless：Picker 用 `PickerCase`，Legacy 用 `LegacyCase`，面板用 `HubCase`）

```python
import unittest
from unittest.mock import Mock, patch

from headless_fixtures import (HubCase, LegacyCase, PickerCase,
                               setUpModule, tearDownModule)  # noqa: F401

import app


class _ReflowCases(PickerCase, LegacyCase, HubCase):
    def test_compact_moves_only_the_legacy_header_actions_container(self):
        planner = self.legacy()
        planner._relayout('compact')
        kwargs = planner.header_actions_frame.grid_configure.call_args.kwargs
        assert (kwargs['row'], kwargs['column'], kwargs['columnspan']) == (1, 0, 2)
        assert kwargs['sticky'] == 'ew'
        for button in planner._header_actions:       # 按钮自身不被逐个移动
            button.grid_configure.assert_not_called()

    def test_build_puts_the_four_header_buttons_inside_one_container(self):
        """真实 App.build()：只替换控件构造器与外部协作者，不创建 Tk。"""
        planner = self.build_planner()
        frame = planner.header_actions_frame
        assert len(planner._header_actions) == 4
        assert all(button.master is frame for button in planner._header_actions)
        assert (frame.grid.call_args.kwargs['row'],
                frame.grid.call_args.kwargs['column']) == (0, 1)
        # 「返回启动面板」只进右侧动作区，不进顶栏：容器 children 与 _header_actions 都不得含它
        assert planner.home_button not in frame.children.values()
        assert planner.home_button not in planner._header_actions

    def test_compact_moves_the_real_container_and_regular_and_wide_restore_it(self):
        planner = self.build_planner()               # 真实 build() 产出的容器
        frame = planner.header_actions_frame
        planner._relayout('compact')
        compact = frame.grid_configure.call_args.kwargs
        assert (compact['row'], compact['column'], compact['columnspan']) == (1, 0, 2)
        assert compact['sticky'] == 'ew'
        planner._relayout('regular')
        regular = frame.grid_configure.call_args.kwargs
        assert (regular['row'], regular['column'], regular['columnspan']) == (0, 1, 1)
        planner._relayout('wide')
        wide = frame.grid_configure.call_args.kwargs
        assert (wide['row'], wide['column']) == (0, 1)
        for button in planner._header_actions:       # 四个按钮始终不被单独重排
            button.grid_configure.assert_not_called()

    def test_reflow_never_switches_the_paned_orientation(self):
        planner = self.legacy()
        for level in ('compact', 'regular', 'wide'):
            planner._relayout(level)
        planner.main.configure.assert_not_called()   # 三档都保持水平 Panedwindow
        assert planner.main.sash_place.call_count == 3

    # 列位与属性名的唯一事实来源（工作区已调整的 `susu_ui.py:144-151`）：
    #   导入ZIP col1 / **导出ZIP → export_button col2** / **导入探索进度 →
    #   import_exploration_button col3** / **导出探索进度 → export_exploration_button col4** /
    #   原规划器 col5 / 设置 col6。实现者必须保留该顺序，不得回滚到旧顺序。
    # compact「每行 3 个」时 col1-3 落在 row 0、col4-6 落在 row 1，
    # 因此 export_button 与 import_exploration_button 在 compact 下是 row 0；
    # export_exploration_button 是 row 1；不能拿 export_button 断言折行。
    def test_compact_folds_the_susu_toolbar_into_two_rows(self):
        picker = self.build_picker(width=960)
        picker._relayout('compact')
        assert picker.export_button.grid_configure.call_args.kwargs['row'] == 0
        assert picker.import_exploration_button.grid_configure.call_args.kwargs['row'] == 0
        assert picker.export_exploration_button.grid_configure.call_args.kwargs['row'] == 1
        picker.export_button.grid_remove.assert_not_called()   # 折行不是隐藏
        picker.import_exploration_button.grid_remove.assert_not_called()

    def test_regular_restores_single_row_toolbars(self):
        picker = self.build_picker(width=1160)
        picker._relayout('compact')
        picker._relayout('regular')
        assert picker.export_button.grid_configure.call_args.kwargs['row'] == 0
        assert picker.export_exploration_button.grid_configure.call_args.kwargs['row'] == 0
        assert picker.import_exploration_button.grid_configure.call_args.kwargs['row'] == 0

    def test_button_attribute_contract_survives_every_breakpoint(self):
        # 真实构造记录：三个契约按钮必须由工具栏工厂真正创建、彼此不同、文本保持契约，
        # 且每档都留在同一个工具栏容器里；不能写成 `x is x` 的恒真断言。
        picker = self.build_picker()
        names = ('export_button', 'export_exploration_button', 'import_exploration_button')
        before = tuple(getattr(picker, name) for name in names)
        assert len({id(button) for button in before}) == 3        # 三个不同对象
        assert all(button in self.widgets for button in before)   # 确实走工厂构造
        assert [button.options['text'] for button in before] == [
            '导出ZIP', '导出探索进度', '导入探索进度']
        toolbar_before = before[0].master                          # 共享同一个工具栏
        assert all(button.master is toolbar_before for button in before)
        for level in ('compact', 'regular', 'wide'):
            picker._relayout(level)
            assert tuple(getattr(picker, name) for name in names) == before
            assert all(button.master is toolbar_before for button in before)  # 未换父容器
            assert all(button.grid_remove.call_count == 0 for button in before)

    def test_reflow_preserves_the_picker_state(self):
        picker = self.build_picker()
        modes_before = picker.modes                    # 同一个 Notebook 对象
        picker.chosen[:] = [{'id': 'a'}, {'id': 'b'}]
        picker.route_name.set('山谷采集练习')
        picker.search_text.set('矿')
        picker.zoom, picker.pan_x, picker.pan_y = 2.0, 20, -10
        picker.explored_ids = {'a', 'b'}
        before = (list(picker.chosen), picker.route_name.get(), picker.search_text.get(),
                  picker.zoom, picker.pan_x, picker.pan_y, set(picker.explored_ids))
        picker._relayout('compact')
        after = (list(picker.chosen), picker.route_name.get(), picker.search_text.get(),
                 picker.zoom, picker.pan_x, picker.pan_y, set(picker.explored_ids))
        assert after == before
        assert picker.route_name.get() == '山谷采集练习'   # FakeVar 真实存取，不是 Mock 自证
        assert picker.search_text.get() == '矿'
        # 标签页用“未重建”证明：同一个对象、既没被销毁也没被重新选中。
        assert picker.modes is modes_before
        picker.modes.destroy.assert_not_called()
        picker.modes.select.assert_not_called()

    def test_reflow_preserves_the_legacy_state_without_reopening_the_map(self):
        planner = self.legacy()
        before = (planner.route['progress'][:], planner.mode, planner.zoom, list(planner.pan))
        with patch.object(app.Image, 'open') as opener:
            planner._relayout('compact')
            planner._relayout('regular')
        opener.assert_not_called()
        assert (planner.route['progress'], planner.mode, planner.zoom, planner.pan) == before

    def test_ultrawide_side_panel_is_capped(self):
        # 必须喂一个超过 420 的 sidebar，否则 `min(sidebar, 420)` 永远等于 315，
        # 夹紧逻辑删掉也照样通过（原用例就是这个假阳性）。
        planner = self.legacy()
        planner.metrics.sidebar = 480
        planner._relayout('wide')
        index, x, y = planner.main.sash_place.call_args.args
        assert (index, y) == (0, 0)
        assert x == 420                   # 真实触发上限，而不是 <= 420 的宽区间
        planner.metrics.sidebar = 315
        planner._relayout('regular')
        index, x, y = planner.main.sash_place.call_args.args
        assert x == 315                   # 未超限时不改写用户侧栏宽度

    def test_reflow_is_debounced(self):
        picker = self.build_picker(width=960)
        picker.after = Mock()
        picker._on_configure(Mock(width=960))
        picker._on_configure(Mock(width=961))
        picker.after.assert_called_once()
        callback = picker.after.call_args.args[1]
        callback()
        assert picker._breakpoint == 'compact'

    def test_compact_hub_keeps_four_plus_four_without_moving_buttons(self):
        import launch_hub
        hub, _ = self.build_hub(compact=True)
        rows = launch_hub.hub_rows(launch_hub.hub_actions(has_route=True))
        for row_name in launch_hub.HUB_ROWS:
            assert len(rows[row_name]) == 4
            for action in rows[row_name]:
                assert hub.buttons[action.id].master is getattr(hub, row_name)
        hub._relayout('compact')
        for button in hub.buttons.values():
            for call in button.grid_configure.call_args_list:
                assert 'row' not in call.kwargs and 'column' not in call.kwargs

    def test_hub_grids_only_its_inner_containers(self):
        hub, _ = self.build_hub()
        hub.buttons_frame.columnconfigure.assert_called()
        assert hub.buttons['susu_planner'].master is hub.primary_row
        assert hub.buttons['import_route'].master is hub.transfer_row
        # HubCase 在真实 Toplevel 上 patch 了这四个方法：直接配置 Toplevel 会留痕
        import launch_hub
        launch_hub.tk.Toplevel.rowconfigure.assert_not_called()
        launch_hub.tk.Toplevel.columnconfigure.assert_not_called()
        launch_hub.tk.Toplevel.grid_rowconfigure.assert_not_called()
        launch_hub.tk.Toplevel.grid_columnconfigure.assert_not_called()

    def test_hub_theme_switch_does_not_reflow_or_rebuild_buttons(self):
        hub, _ = self.build_hub()
        before = tuple(hub.buttons.values())
        self.theme_callback_for(hub)(Mock(paper='#334455'))
        hub.configure.assert_any_call(background='#334455')
        assert tuple(hub.buttons.values()) == before
        for button in before:
            button.grid_configure.assert_not_called()


class PlannerReflow(_ReflowCases, unittest.TestCase):
    pass
```

（MRO：`_ReflowCases → PickerCase → LegacyCase → HubCase → HeadlessCase → object`；
`HeadlessCase.setUp` 只执行一次，`PickerCase.build_picker`、`LegacyCase.legacy`、
`HubCase.build_hub` 都取自同一次 `setUp` 建立的 `ExitStack`。）

- [ ] **Step 2: 运行并确认失败**

Run: `python -B -m pytest tests/test_planner_reflow.py -q`
Expected: FAIL（`_relayout` 不存在）。

- [ ] **Step 3: 实现重排**

原规划器顶栏由 `pack` 改 `grid`（标题列 0、按钮区列 1），四个按钮统一放进
`self.header_actions_frame`；compact 只把该容器移到第 1 行 `columnspan=2`、`sticky='ew'`，不逐个移动按钮。`main` 三档都保持水平 `Panedwindow`，只 `sash_place(0, min(metrics.sidebar, 420), 0)`，不调用 `configure(orient=...)`。Picker 工具栏 `_apply_toolbar_layout(width)`（compact 每行 3 个、regular/wide 单行；保留工作区既有的六按钮顺序）；面板 `_relayout(breakpoint)` 在 compact 只调 `padx/pady`、按钮内边距与按钮 `-width` 请求（`label_cells` 字符格宽；页脚 label 的 `wraplength` 随之缩放，按钮绝不收 `wraplength`），**不重排 4+4 分组**；行列配置只作用于 `buttons_frame` 与两个行容器。Picker 在 `<Configure>` 后只在 `breakpoint_for` 变化时重排（缓存 `self._breakpoint`），用 `after(120, ...)` 去抖。

- [ ] **Step 4: 重跑定向**

Run: `python -B -m pytest tests/test_planner_reflow.py tests/test_layout_metrics.py -q`
Expected: PASS。

- [ ] **Step 5: 提交**

```bash
git add app.py susu_ui.py launch_hub.py tests/headless_fixtures.py tests/test_planner_reflow.py
git commit -m "feat: reflow the hub and planners for compact and 4K screens"
```

---

### Task 8: 版本 1.0.0、构建白名单、文档与全量 headless 验收

**Files:**
- Modify: `tracking_diagnostics.py`（`DIAGNOSTIC_VERSION = '1.0.0'`）
- Modify: `tools/build_windows.py`（`VERSION = '1.0.0'`；`MODULES` 追加 `launch_hub`、`layout_metrics`）
- Modify: `CHANGELOG.md`、`docs/tutorial.md`、`README.md`
- Modify: `tests/test_loftr_release.py`（`LOCAL_VERSION` 与 `V025_MODULES`）、`tests/test_tracking_diagnostics.py`、`tests/test_experimental_review_regressions.py`
- Test: `tests/test_layout_metrics.py`（版本/白名单/文档静态断言）

**范围说明（规格 1.2、7、9.7、9.8）：** 本任务把产品应用版本、构建版本与面向用户文档更新为 `1.0.0`，并补齐构建白名单；**发布不在本任务内**。`error_log.VERSION='0.2.6'`、`errors-v026.json`、探索 JSON v1、报告 schema 2 均保持不变。README 首屏下载链接继续指向 `v0.2.6.3`，不得改成 `1.0.0` 或声称可下载。测试侧同样有同步义务：`tests/test_loftr_release.py` 的 `V025_MODULES` 是 `tools/build_windows.MODULES` 的白名单副本，既有用例 `test_v0261_dry_run_runtime_inventory` 用 `assertCountEqual(release.MODULES, V025_MODULES)` 断言两者**全等**（顺序无关，但不得多一项、不得少一项），因此追加 `launch_hub`、`layout_metrics` 时必须同时写进该元组。

- [ ] **Step 1: 写失败断言**

```python
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]   # tests/ 的上一级＝仓库根，不依赖 CWD


def test_build_whitelist_and_version_boundaries():
    import error_log
    import tools.build_windows as build
    import tracking_diagnostics

    assert {'launch_hub', 'layout_metrics'} <= set(build.MODULES)
    assert 'capture_target' in build.MODULES
    assert build.VERSION == '1.0.0'
    assert tracking_diagnostics.DIAGNOSTIC_VERSION == '1.0.0'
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
    """文档写 1.0.0，但不得声称已发布；README 下载入口仍是 v0.2.6.3。"""
    changelog = (REPO_ROOT / 'CHANGELOG.md').read_text(encoding='utf-8')
    tutorial = (REPO_ROOT / 'docs' / 'tutorial.md').read_text(encoding='utf-8')
    readme = (REPO_ROOT / 'README.md').read_text(encoding='utf-8')

    heading = '## 1.0.0（尚未发布）'
    assert changelog.count(heading) == 1
    new = _section(changelog, heading)          # 只看新增段，历史段落不参与
    for phrase in ('启动面板', '导入探索进度', '导出探索进度', '取景', '关闭'):
        assert phrase in new
    assert '尚未发布' in new
    # 只禁明确肯定宣称；`Release` 是流程词（如「不建 Release」），不作负断言。
    for claim in ('已发布', '可下载', '已上传', '下载 v1.0.0'):
        assert claim not in new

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

    legend_text = new + close
    assert '图例' in legend_text and '有意' in legend_text
    assert '顺序' in legend_text and '提示' in legend_text and '高处' in legend_text
    for internal in ('legend_frame', 'grid', 'grid_configure', 'pack', 'row=0', 'row=1',
                     '_relayout', '_header_actions'):
        assert internal not in legend_text

    for claim in ('已验证通过', '已通过手动验收', '手动验收已通过', '验收通过',
                  '已完成验收', 'confirmed working', 'verified in-game'):
        for text in (new, close, resolution):
            assert claim not in text

    assert '1.0.0' in readme and '尚未发布' in readme
    assert 'v0.2.6.3' in readme                 # 最后一个真实发布资产，保持不动
    assert 'releases/tag/v1.0.0' not in readme  # 不得指向尚未发布的 1.0.0
```

- [ ] **Step 2: 运行并确认失败**

Run: `python -B -m pytest tests/test_layout_metrics.py -q`
Expected: FAIL（`MODULES` 缺少 `launch_hub`、`layout_metrics`；`VERSION` 仍非 `1.0.0`；文档尚无 `1.0.0（尚未发布）` 段；`test_loftr_release.py` 的 `V025_MODULES` 尚未同步）。

- [ ] **Step 3: 改版本常量、白名单与文档**

- `tracking_diagnostics.DIAGNOSTIC_VERSION = '1.0.0'`；`tools/build_windows.VERSION = '1.0.0'`；`MODULES` 追加 `launch_hub`、`layout_metrics`（`capture_target` 已存在）。
- `tests/test_loftr_release.py` 的 `LOCAL_VERSION`、`tests/test_tracking_diagnostics.py` 与 `tests/test_experimental_review_regressions.py` 的会话/报告版本断言同步为 `1.0.0`；同一文件的 `V025_MODULES` 元组追加 `'launch_hub'`、`'layout_metrics'`——`test_v0261_dry_run_runtime_inventory` 的 `assertCountEqual(release.MODULES, V025_MODULES)` 是全等契约（顺序无关，但不得多一项、不得少一项），只改 `build.MODULES` 而漏改该元组会让这条既有用例失败；`tests/test_error_log.py` 的 `0.2.6` 与 `errors-v026.json` 断言保持原样；`build.VERSION == DIAGNOSTIC_VERSION` 的既有断言保留。
- CHANGELOG 新增 `## 1.0.0（尚未发布）` 段：启动先出现面板、关闭规划器返回面板、两种入口都能导入/导出探索、取景按钮进入素素页、4K/4:3/超宽支持与限制；保留既有素材授权声明与素素 CC-BY-NC 边界；**不得**写「已发布」「可下载」「已上传」「下载 v1.0.0」等肯定宣称；`Release` 是流程词（例如「不建 Release」「不建 GitHub Release」），在否定句里正常使用不算违规，负断言只取肯定宣称、不取裸词。
- `docs/tutorial.md` **新增**两个二级小节，标题逐字为 `## 关闭与返回` 与 `## 分辨率与显示`，插在现有 `## 5. 在游戏中试走` 之后、`## 设置：调整外观、取景与快捷键` 之前。教程已有章节与历史版本号保持原样，不改写成 `1.0.0`。
- README 写明当前产品版本 `1.0.0` 且「1.0.0 尚未发布」；首屏下载链接继续指向 `v0.2.6.3`，不得新增 `releases/tag/v1.0.0` 或声称可下载。
- 文档把图例改动写成**面向用户的有意顺序调整**：提示行在上、高处行在下；不得写「与现状一致」「仅内部重构」，不得出现 `legend_frame`、`grid`、`grid_configure`、`pack`、`row=0` 等实现标识符。
- 分辨率段写明 `1024×768` 为 compact、`4K`@100% 为 wide、`4:3` 与超宽档行为；视觉结论只引用手动矩阵结果。

- [ ] **Step 4: 全量 headless 验证（实际守卫）**

Run: `python -B -m pytest -q tests/test_layout_metrics.py tests/test_planner_reflow.py tests/test_launch_hub.py tests/test_capture_toggle_ui.py tests/test_exploration_ui.py tests/test_exploration_transfer.py tests/test_route_marks.py tests/test_diagnostic_migration.py tests/test_loftr_release.py tests/test_tracking_diagnostics.py tests/test_experimental_review_regressions.py tests/test_error_log.py`
Expected: 0 failed；记录 passed/skipped 与输出摘要。
说明：`tests/test_home_flow.py` 与 `tests/test_susu_ui.py` 的既有 Tk 用例**不在**本命令内，
也不得为它们新增用例或以 headless 结果声称已覆盖；本轮禁止创建窗口。

- [ ] **Step 5: 手动 GUI 验收矩阵（规格 11.2；只能由用户执行）**

> **执行人限制（硬性）：** 本步骤的每一项都必须由**用户本人在真实 Windows 桌面上逐项操作**并留证。子代理/自动化代理**不得启动 GUI、不得打开 EXE、不得代跑截图**，也**不得勾选**本步骤的任何复选框；这些勾选只能由用户本人根据实际观察填写。未执行即视为未验收，不得用 headless 结果或静态推断替代。

逐项记录：3840×2160@150%（2112×1188 regular）、3840×2160@100%（1680×1050 **wide**）、1920×1080（1160×750 regular）、2560×1080（1408×750 regular）、1280×1024（1160×750）、1024×768（960×648 compact）、窗口拖拽跨档、稀有奇波开/关、导航返回、关闭规划器与面板。每项留截图或文字证据；未通过项不得声称完成。

- [ ] 3840×2160 @150%：窗口 2112×1188、regular；面板上排 4 + 下排 4、八按钮文字完整；页脚 `v1.0.0`。
- [ ] 3840×2160 @100%：窗口 1680×1050、**wide**；面板两排各 4；侧栏 ≤420。
- [ ] 1920×1080 @100%：1160×750、regular；与 v0.2.6.3 观感比对。
- [ ] 2560×1080 @100%：1408×750、regular；侧栏不拉长。
- [ ] 1280×1024 @100%：1160×750、regular；无横向滚动。
- [ ] 1024×768 @100%：960×648、**compact**；面板仍上排 4 + 下排 4、标签逐字完整（按钮不换行、不截断，靠 `-width` 容纳）、工具栏两行、无裁切。
- [ ] 窗口拖拽跨档：只重排一次；面板始终 4+4，不跨行重排；草稿/选中点/探索勾选不丢。
- [ ] 稀有奇波开/关：两个规划器取景按钮同步禁用/恢复；导航实际模式为前台兼容。
- [ ] 导航返回与关闭路径：HUD→来源规划器→面板→退出；关闭任一规划器返回面板（2A）。
- [ ] **文档口径（逐字核对，缺证据即未完成）**：`CHANGELOG.md` 含 `## 1.0.0（尚未发布）`；`docs/tutorial.md` 含「关闭与返回」「分辨率与显示」；README 写明 `1.0.0` 尚未发布且下载链接仍指向 `v0.2.6.3`；图例改动写成「提示行在上、高处行在下」的有意调整，且不出现实现标识符；不得出现「已发布」「可下载」「已上传」「下载 v1.0.0」「已验证通过」等肯定宣称（`Release` 只在「不建 Release」这类否定句中出现，不算违规）。证据：粘贴三段原文到验收记录。

- [ ] **Step 6: 提交**

```bash
git add tracking_diagnostics.py tools/build_windows.py CHANGELOG.md docs/tutorial.md README.md \
        tests/test_layout_metrics.py tests/test_loftr_release.py tests/test_tracking_diagnostics.py \
        tests/test_experimental_review_regressions.py
git commit -m "release: prepare the 1.0.0 version boundary without publishing"
```

- [ ] **Step 7: 发布相关（不在本计划执行）**

打 tag、建 GitHub Release、生成/上传 ZIP 与 SHA-256 清单、构建安装器、修改 README 下载链接，均须用户另行书面授权；本计划**不执行**，也不得在文档或提交说明中声称 `1.0.0` 已发布。README 首屏继续指向 `v0.2.6.3`。

---

## 已批准决策（规格第 12 节）

规格第 12 节第 1–3 项已由用户明确决定，**阻断项清零**；第 4–10 项按规格当前选择执行，实现中不得临时改默认。本表是复述，不新增或放宽门槛；两者不一致时以规格为准。

| # | 决策 | 结论 |
|---|---|---|
| 1 | 面板承载方式 | **已决 1A**：隐藏 `root` + 独立 `tk.Toplevel` 小窗口 |
| 2 | 规划器关闭语义 | **已决 2A**：关闭/Esc 返回启动面板，不退出应用 |
| 3 | 无路线时「导出ZIP」 | **已决 3A**：禁用 + 脚注提示，不自动切到自定义地图规划器 |
| 4 | 面板几何 | 不持久化，按屏幕居中 |
| 5 | compact 工具栏 | 折成两行、按钮全部可见；「更多」仅备选 |
| 6 | 运行时 DPI 迁移 | 仅启动/手动刷新时重算 |
| 7 | 探索数据入口 | 自定义地图规划器右侧动作区 |
| 8 | 真实 Tk 测试 | 不新增；`test_home_flow.py` 仅保留现状 |
| 9 | 4K@100% 字号 | 本轮不改 `theme.py`；如不可读另开书面批准 |
| 10 | 版本显示与发布 | 页脚 `v1.0.0`；发布须另行书面授权 |

执行方式：`subagent-driven-development` 按任务分发实现（用户已指定；禁止 `subagent-fork`）。本计划是唯一实施依据；打 tag、建 Release、上传 ZIP/SHA-256、构建安装器、修改 README 下载链接均不在本计划执行。

---

## 测试骨架：Tk 守卫、Base 类与全部工厂

四个新增测试文件（`test_layout_metrics.py`、`test_launch_hub.py`、
`test_capture_toggle_ui.py`、`test_planner_reflow.py`）**不自带重复的 `setUp` 与工厂**：
它们从 `tests/headless_fixtures.py` 导入守卫、Base 与工厂。该模块名不以 `test_` 开头，
pytest 不会把它当测试文件收集；它**不创建 Tk**，只做属性替换。
`tests/test_free_navigation.py` 的既有 `Widget`/`factories` 模式被原样沿用，
但本规格的 Base 独立成模块，避免四个文件各抄一份。

### `tests/headless_fixtures.py`（新增；唯一的 Base 与工厂定义处）

```python
"""Headless fixture base and widget factories. Never creates a Tk interpreter."""
import _tkinter
from contextlib import ExitStack
from unittest.mock import Mock, patch

import susu_ui

_ORIGINAL_CREATE = None


def _forbidden_create(*args, **kwargs):
    raise AssertionError('these tests must never start a Tk interpreter')


def setUpModule():
    global _ORIGINAL_CREATE
    _ORIGINAL_CREATE = _tkinter.create
    _tkinter.create = _forbidden_create


def tearDownModule():
    _tkinter.create = _ORIGINAL_CREATE


class Widget(Mock):
    """记录真实构造器的控件种类、父控件与选项。

    只用于断言 `options`/`grid`/`grid_configure`/`grid_remove` 等调用；
    **不实现** `winfo_manager()`——假控件没有真实几何管理器，据此断言会恒真/恒假。
    """

    def __init__(self, kind=None, parent=None, **options):
        super().__init__()
        self.kind, self.master, self.options = kind, parent, options
        self.winfo_children = lambda: []          # 工厂会在 Native.__init__ 里覆盖

    @property
    def children(self):
        """Tk 语义 `{控件名: 子控件}`，按 `master` 关系现算。

        不能留成 Mock 的自动属性：`x in frame.children` 会对 Mock 迭代并抛 TypeError。
        """
        return {str(id(w)): w for w in self.winfo_children()}

    def _get_child_mock(self, **kwargs):
        return Mock(**kwargs)


class RecordingWidget(Widget):
    """Widget whose `configure` keeps `options` current instead of going stale.

    按钮与标签的文本会随状态/主题变化；用 `options` 快照而不是 Mock 调用记录，
    才能断言「下排第 2 项仍然是逐字标签」「页脚仍然是注入版本」。其余几何方法
    `grid`/`grid_configure`/`state`/`focus_set` 仍是 Mock，可断言调用。
    """

    def __init__(self, kind=None, parent=None, **options):
        super().__init__(kind, parent, **options)
        self.configure_calls = []

    def configure(self, **options):
        self.options.update(options)
        self.configure_calls.append(options)
        return None


class FakeVar:
    """有真实存取的 StringVar/BooleanVar 替身；Mock 的 get() 恒返回 Mock，断言会假阳性。

    `trace_add` 必须存在：设置页/主题代码会用它登记变更回调。这里只记录
    `(trace_id, mode, callback)` 并返回 id，不真正回调，避免测试依赖 Tk 的
    事件时序；`get()`/`set()` 仍是真实存取，断言不会同义反复。
    """

    _trace_seq = 0

    def __init__(self, value=None, **_options):
        self._value = value
        self.traces = []          # [(trace_id, mode, callback)]，测试可直接读取

    def get(self):
        return self._value

    def set(self, value):
        self._value = value

    def trace_add(self, mode, callback):
        FakeVar._trace_seq += 1
        trace_id = 'trace%d' % FakeVar._trace_seq
        self.traces.append((trace_id, mode, callback))
        return trace_id

    def trace_remove(self, mode, trace_id):
        self.traces = [item for item in self.traces if item[0] != trace_id]


class FakePicker:
    """`susu_ui.choose_points` 的替身：记录构造关键字与关闭回调，不建任何 Tk 控件。

    `on_home` 的缺省回退与生产 `_Picker.__init__` 一致（`on_home=None` → `on_exit`），
    因此 `search_catalog()` 是否真的传了 `on_home=self.show_hub` 可直接断言。
    """

    def __init__(self, **options):
        self.options = options
        self.on_exit = options.get('on_exit')
        self.on_home = self.on_exit if options.get('on_home') is None else options['on_home']
        self.withdraw = Mock()
        self.deiconify = Mock()
        self.lift = Mock()
        self.destroy = Mock()

    def winfo_exists(self):
        return True


class HeadlessCase:
    """全部假控件用例的 Base：ExitStack、控件注册表、glass 与 theme manager。"""

    def setUp(self):
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.widgets = []
        self.paints = {}
        self.theme_callbacks = []
        self.glass = Mock()
        self.glass.add.side_effect = (
            lambda widget, kind='panel': self.paints.__setitem__(widget, kind))
        self.manager = Mock()
        self.manager.home_notebook_style.return_value = 'Home.TNotebook'
        self.manager.bind.side_effect = (
            lambda widget, callback: self.theme_callbacks.append((widget, callback)))

    def theme_callback_for(self, widget):
        """按 widget 匹配主题回调：`bind` 会为多个控件登记，按下标取会串号。"""
        for bound, callback in self.theme_callbacks:
            if bound is widget:
                return callback
        raise AssertionError('no theme callback bound to %r' % (widget,))

    def factories(self, module, names, *, base=Widget):
        widgets = self.widgets

        def factory(kind):
            class Native(base):
                def __init__(self, parent=None, **options):
                    super().__init__(kind, parent, **options)
                    self.winfo_children = lambda: [w for w in widgets if w.master is self]
                    if kind == 'Canvas':
                        self.find_withtag.return_value = ()
                    widgets.append(self)
            return Native

        for name in names.split():
            self.stack.enter_context(patch.object(module, name, factory(name)))
```

同一文件继续定义四个工厂 Base（每个只加自己那组工厂，`setUp` 只写一次）：

```python
class PickerCase(HeadlessCase):
    """`test_capture_toggle_ui.py` / `test_launch_hub.py` / `test_planner_reflow.py` 的 Picker 工厂。"""

    def build_picker(self, *, capture=None, on_capture_toggle=None, on_home=None,
                     screen=(1920, 1080), width=None):
        self.factories(susu_ui.tk, 'Canvas Listbox')
        self.factories(susu_ui.ttk,
                       'Frame Label Combobox Button Notebook Entry Scrollbar Checkbutton')
        self.stack.enter_context(patch.object(susu_ui.tk, 'StringVar', FakeVar))
        self.stack.enter_context(patch.object(susu_ui.tk, 'BooleanVar', FakeVar))
        for name in ('__init__', 'configure', 'title', 'protocol', 'bind',
                     'geometry', 'minsize', 'deiconify', 'winfo_exists',
                     'winfo_viewable', 'destroy'):
            self.stack.enter_context(
                patch.object(susu_ui.tk.Toplevel, name, return_value=None))
        self.stack.enter_context(
            patch.object(susu_ui.tk.Toplevel, 'winfo_screenwidth', return_value=screen[0]))
        self.stack.enter_context(
            patch.object(susu_ui.tk.Toplevel, 'winfo_screenheight', return_value=screen[1]))
        self.stack.enter_context(
            patch.object(susu_ui.tk.Toplevel, 'winfo_fpixels', return_value=96))
        self.stack.enter_context(patch.object(susu_ui, 'RouteModeControl'))
        self.stack.enter_context(patch.object(susu_ui, 'MarkerRenderer'))
        self.stack.enter_context(patch.object(susu_ui._Picker, '_switch'))
        self.stack.enter_context(patch.object(susu_ui, 'HomeGlass', return_value=self.glass))
        self.stack.enter_context(
            patch.object(susu_ui, 'theme_manager', return_value=self.manager))
        area = {'id': 'area-1', 'name': '区域一', 'version': '1', 'width': 100,
                'height': 50, 'image': 'map.png', 'points': []}
        kwargs = dict(on_navigate=Mock(), on_legacy=Mock(), on_exit=Mock(),
                      is_explored=lambda a, p: False, on_explored=Mock(),
                      on_mark_route=Mock(), on_unmark_route=Mock(),
                      on_import=Mock(), on_export=Mock(), on_settings=Mock(),
                      include_mode=True, on_free_navigate=Mock())
        # Task 2 先于 Task 4/6 落地：只在真正传入时才加这些关键字，
        # 否则 choose_points 在参数引入之前会因未知参数而失败。
        if on_home is not None:
            kwargs['on_home'] = on_home
        if capture is not None:
            kwargs['capture'] = capture
        if on_capture_toggle is not None:
            kwargs['on_capture_toggle'] = on_capture_toggle
        picker = susu_ui.choose_points(Mock(), [area], Mock(), **kwargs)
        if width is not None:
            picker.winfo_width = Mock(return_value=width)
        return picker
```

```python
class HubCase(HeadlessCase):
    """`launch_hub.LaunchHub` 的假控件工厂：不建 Tk，Toplevel 只留调用记录。

    真实 `tk.Toplevel` 的方法全部 patch 成 `return_value=None`，因此
    `Toplevel.rowconfigure`/`columnconfigure` 等仍可被断言「从未调用」——
    假控件工厂不补这些方法，面板误调 Toplevel 会立刻留痕。
    """

    def setUp(self):
        super().setUp()
        self.state = {'has_route': True, 'route_name': '山谷采集练习'}
        self.calls = []
        self.failing = set()

    #: Screen heights (logical px) that make the hub's own 980x560 placement land
    #: under / at the shared 620 px height guard. `_place()` derives the flag with
    #: the shared `height_guard_for` for its own window height, so a guard state is
    #: chosen by the screen, not by the planner metrics field.
    GUARDED_SCREEN_HEIGHT = 1073      # 0.55 * 1073 -> 590 logical px, < 620
    UNGUARDED_SCREEN_HEIGHT = 1273    # 0.55 * 1273 -> 700 logical px, >= 620

    def build_hub(self, *, has_route=True, route_name=None, compact=False,
                  height_guard=None, failing=(), version='1.0.0',
                  screen=(1920, 1080), scale=1.0, button_base=None,
                  planner_height_guard=None):
        """构造假控件面板；档位与 DPI 由参数注入，不建 Tk。

        `height_guard=True/False` 只改屏幕高度：面板的 `_place()` 用共享纯函数
        `height_guard_for` 按自己 980x560 放置后的高度重算并替换 metrics 的
        `height_guard`，面板随后只读该字段（不读 planner metrics 的原值——那正是
        被审查指出的串档）。`None` 表示按给定 screen 原样。

        `planner_height_guard` 只写进注入的 metrics 字段，用来证明面板**不**读它；
        `button_base` 换成自定义按钮替身（例如让 `width` 抛 `TclError`）。
        """
        self.state['has_route'] = has_route
        if route_name is not None:
            self.state['route_name'] = route_name
        self.failing = set(failing)
        if height_guard is not None:
            logical = (self.GUARDED_SCREEN_HEIGHT if height_guard
                       else self.UNGUARDED_SCREEN_HEIGHT)
            screen = (screen[0], round(logical * scale))
        # 面板按钮/标签的文本会随状态变化，用 RecordingWidget 让 options 保持最新，
        # 才能断言「逐字标签」「页脚只有注入版本」；几何方法仍是 Mock。
        self.factories(launch_hub.ttk, 'Frame Label Button',
                       base=button_base or RecordingWidget)
        for name in ('__init__', 'title', 'protocol', 'bind', 'geometry', 'minsize',
                     'configure', 'deiconify', 'lift', 'winfo_exists',
                     'winfo_viewable', 'destroy', 'rowconfigure', 'columnconfigure',
                     'grid_rowconfigure', 'grid_columnconfigure'):
            self.stack.enter_context(
                patch.object(launch_hub.tk.Toplevel, name, return_value=None))
        self.stack.enter_context(
            patch.object(launch_hub.tk.Toplevel, 'winfo_screenwidth', return_value=screen[0]))
        self.stack.enter_context(
            patch.object(launch_hub.tk.Toplevel, 'winfo_screenheight', return_value=screen[1]))
        self.stack.enter_context(
            patch.object(launch_hub.tk.Toplevel, 'winfo_fpixels', return_value=96))
        self.stack.enter_context(patch.object(launch_hub, 'HomeGlass', return_value=self.glass))
        self.stack.enter_context(
            patch.object(launch_hub, 'theme_manager', return_value=self.manager))
        metrics = metrics_for_screen(*screen, scale=scale)
        if compact:
            metrics = replace(metrics, breakpoint='compact')
        if planner_height_guard is not None:
            metrics = replace(metrics, height_guard=planner_height_guard)
        callbacks = {action.id: self._callback(action.id)
                     for action in launch_hub.HUB_ACTIONS}
        hub = launch_hub.LaunchHub(Mock(), callbacks, self._state,
                                   metrics=metrics, version=version)
        self.hub = hub
        return hub, self.calls

    def _state(self):
        return (launch_hub.hub_actions(has_route=self.state['has_route']),
                self.state['route_name'])

    def _callback(self, action_id):
        def run():
            if action_id in self.failing:
                raise RuntimeError(f'{action_id} failed')
            self.calls.append(action_id)
        return run
```

> **`height_guard` 语义（与最终实现一致）：** `build_hub(height_guard=...)` **不写入**
> `metrics.height_guard`；它按 `GUARDED_SCREEN_HEIGHT`/`UNGUARDED_SCREEN_HEIGHT`
> 选屏幕高度，面板 `_place()` 再用共享 `height_guard_for` 按自己放置后的高度重算。
> 因此 `height_guard=False` 的含义是「屏幕足够高、面板自身不触发保护」，而不是
> 「注入一个 false 字段」。真实 screen 直接给出时以面板几何为准：
> 1920×1080 → 面板 `(1056, 594)`、`height_guard=True`；1024×768 → `(960, 560)`、
> `height_guard=True`（两者都在 620 以下）。`planner_height_guard=` 只用于反向证明
> 「面板不读 planner metrics 的字段」。
>
> 上述工厂与 `tests/headless_fixtures.py` 的 `HubCase` 逐字一致（`RecordingWidget`
> 也定义在同文件；`factories` 支持 `base=` 参数，供 `_WidthRejectingButton` 使用）。

`LaunchHub` 在 `__init__` 中**只允许**调用上面 patch 列表里的基类方法（含 `configure` 与
`winfo_screen*`/`winfo_fpixels`）；以后新增任何 `Toplevel` 调用（如 `transient`、`resizable`）
必须同时加入该列表，否则会落到未初始化的真实 Tk 对象上并报 `AttributeError`。
由于 `__init__` 被替换，实例没有 `self.tk`/`self._w`，所以方法调用清单就是安全边界。

```python
_UNSET = object()


class AppCase(HeadlessCase):
    """`test_launch_hub.py` / `test_planner_reflow.py` 的 App 替身。

    `hub` / `home` 用哨兵 `_UNSET` 区分「调用方没传」与「显式传 None」：

    - 未传 `home` → 便利构造的 `Mock()`（多数表面用例需要一个可见 Picker）；
    - 显式 `home=None` → 真的是 `None`（ImportError 降级后从未建面板、Picker 已销毁）。
    若默认值写成 `home=None` 再 `home if home is not None else Mock()`，
    `make_app(hub=None, home=None)` 会把 home 换成 Mock，于是「缺失表面回退 root」
    的用例实际测的是可见 Mock，分支没被覆盖。
    """

    def make_app(self, *, hub=_UNSET, home=_UNSET, nav=None, root=None):
        import app

        planner = app.App.__new__(app.App)
        planner.root = root if root is not None else Mock()
        planner.root.winfo_exists.return_value = True
        planner.root.winfo_viewable.return_value = True
        planner.hub = None if hub is _UNSET else hub
        planner.home = Mock() if home is _UNSET else home
        planner.nav = nav
        planner.active = None
        planner.settings = {}
        planner.catalog = []          # search_catalog() 真实方法读它；空目录足够
        planner.metrics = Mock(window=(1160, 750), minimum=(860, 580), sidebar=315,
                               breakpoint='regular', scale=1.0, hub_columns=4,
                               content_max=1120, height_guard=False)
        return planner

    def init_app(self, *, root=None):
        """真实 `App.__init__` 的注册路径；只替换 build/select、磁盘与外部协作者。

        这条工厂让 `app.py:110` 的 `root.protocol(...)` 真正执行，用于验收「窗口关闭
        绑定回面板方法」；不创建 Tk、不读写用户数据。若实现把绑定挪进 `build()`，
        本工厂（patch 了 build）不再覆盖，Task 4 必须改用 `LegacyCase.build_planner`
        的补丁集跑真实 build()。
        """
        import tempfile
        from pathlib import Path

        import app
        import exploration
        import susu_data

        root = root if root is not None else Mock()
        tempdir = tempfile.TemporaryDirectory()
        self.addCleanup(tempdir.cleanup)
        data = Path(tempdir.name)
        lib = Mock(archived_routes=data / 'archived.json')
        lib.all.return_value = [{'id': 'route-1', 'name': '示例', 'progress': [], 'points': []}]
        self.stack.enter_context(patch.object(app.App, 'build'))
        self.stack.enter_context(patch.object(app.App, 'select'))
        self.stack.enter_context(patch.object(app, 'Image'))
        self.stack.enter_context(patch.object(app, 'Library', return_value=lib))
        self.stack.enter_context(patch.object(app, 'theme_manager', return_value=self.manager))
        self.stack.enter_context(patch.object(app, 'DATA', data))
        self.stack.enter_context(patch.object(app.tk, 'StringVar', FakeVar))
        self.stack.enter_context(patch.object(app.tk, 'BooleanVar', FakeVar))
        self.stack.enter_context(patch.object(exploration, 'Exploration'))
        self.stack.enter_context(patch.object(susu_data, 'areas', return_value=[]))
        return app.App(root)

    def fake_picker(self):
        """把 `susu_ui.choose_points` 换成返回 `FakePicker` 的工厂，返回已建列表。"""
        import susu_ui

        created = []

        def choose_points(*args, **kwargs):
            created.append(FakePicker(**kwargs))
            return created[-1]

        self.stack.enter_context(patch.object(susu_ui, 'choose_points', choose_points))
        return created

    def fake_launch_hub(self):
        import launch_hub

        factory = Mock()
        self.stack.enter_context(patch.object(launch_hub, 'LaunchHub', factory))
        return factory
```

```python
class LegacyCase(HeadlessCase):
    """`test_planner_reflow.py` 的原规划器替身。

    可触碰属性白名单（仅这些）：`root`、`metrics`、`main`、`_header_actions`、
    `header_actions_frame`、`route`、`mode`、`zoom`、`pan`。测试不得假设未列出的 `App` 属性存在。
    """

    def legacy(self):
        import app

        planner = app.App.__new__(app.App)
        planner.root = Mock()
        planner.metrics = Mock(window=(1160, 750), minimum=(860, 580), sidebar=315,
                               breakpoint='regular', scale=1.0, hub_columns=4,
                               content_max=1120, height_guard=False)
        planner.main = Mock()
        planner._header_actions = [Mock() for _ in range(4)]
        planner.header_actions_frame = Mock()
        planner.route = {'progress': [1, 2, 3]}
        planner.mode = 'resource'
        planner.zoom = 2.0
        planner.pan = [20, -10]
        return planner

    def build_planner(self, *, metrics=None):
        """真实 `App.build()` 的 headless 构造；只替换控件工厂与外部协作者。

        假工厂边界见 Task 7「Fixture 清单」：`app.tk` 的 Frame/Label/Canvas/Listbox、
        `app.ttk` 的 Frame/Label/Combobox/Panedwindow/Button/Checkbutton、
        `StringVar`/`BooleanVar` → `FakeVar`、`HomeGlass` → `self.glass`、
        `theme_manager` → `self.manager`、`planner_surface` → `Mock`（`build()` 内的
        `surface = partial(planner_surface, glass)` 由它派生，因此 `surface(...)` 也返回
        `Mock`）、两处 `RouteModeControl` 与 `Image` → `Mock`。
        `build()` 新增任何控件种类都必须先加入该清单，否则会落到真实 Tk 并报错。
        """
        import app

        self.factories(app.tk, 'Frame Label Canvas Listbox')
        self.factories(app.ttk, 'Frame Label Combobox Panedwindow Button Checkbutton')
        self.stack.enter_context(patch.object(app.tk, 'StringVar', FakeVar))
        self.stack.enter_context(patch.object(app.tk, 'BooleanVar', FakeVar))
        self.stack.enter_context(patch.object(app, 'HomeGlass', return_value=self.glass))
        self.stack.enter_context(
            patch.object(app, 'theme_manager', return_value=self.manager))
        # planner_surface 是 app.py:24 的模块级名字，build() 的所有面板/字段都由它产出；
        # 不 patch 会去画真实玻璃面板并读 Image，属于漏 patch 的协作者。
        self.stack.enter_context(
            patch.object(app, 'planner_surface', side_effect=lambda *a, **k: Mock()))
        self.stack.enter_context(patch.object(app, 'RouteModeControl'))
        self.stack.enter_context(patch.object(susu_ui, 'RouteModeControl'))
        self.stack.enter_context(patch.object(app, 'Image'))
        planner = app.App.__new__(app.App)
        planner.root = Mock()
        planner.root.winfo_width.return_value = 1160
        planner.filter, planner.subtitle, planner.status = Mock(), Mock(), Mock()
        planner.navigate = Mock()
        planner.settings = {'capture_mode': 'fixed', 'rare_kibo_enabled': False}
        planner.metrics = metrics or Mock(
            window=(1160, 750), minimum=(860, 580), sidebar=315, breakpoint='regular',
            scale=1.0, hub_columns=4, content_max=1120, height_guard=False)
        planner.build()
        return planner
```

### 用例如何组装（每个新测试文件只有薄壳）

```python
import unittest

from headless_fixtures import PickerCase, setUpModule, tearDownModule  # noqa: F401

import susu_ui


class _SomeBehaviourCases(PickerCase):     # 普通 mixin：只放 test_* 与断言
    def test_something(self):
        ...


class SomeBehaviour(_SomeBehaviourCases, unittest.TestCase):   # 唯一被收集的类
    pass
```

- `unittest.TestCase` **只出现在最后一层具体类**；带 `test_*` 的 `_XxxCases` 是普通
  mixin，由具体类收集（与 `tests/test_exploration_ui.py` 的
  `_PickerExplorationMixin` / `PickerExplorationControls` 同一模式）。
- `setUpModule` / `tearDownModule` 从 `headless_fixtures` 导入后绑定到**本模块**命名空间，
  守卫在任何用例运行前生效；不使用环境变量。
- 各文件使用的 Base：`test_layout_metrics.py` 只 `from headless_fixtures import
  setUpModule, tearDownModule`（纯函数，模块级 `def test_...()` 即可，不需要 Base）；
  `test_capture_toggle_ui.py` → `PickerCase`；`test_launch_hub.py` → `HubCase` + `AppCase`；
  `test_planner_reflow.py` → `PickerCase` + `LegacyCase` + `HubCase`；
  `test_exploration_ui.py` → 它原有的 `_PickerExplorationMixin`（不改）。
- 多 Base 组合时 MRO 为 `_ReflowCases → PickerCase → LegacyCase → HubCase →
  HeadlessCase → object`；`HubCase.setUp` 调 `super().setUp()` 一次，控件注册表与
  `self.state` 都在同一次 `setUp` 里就绪。
- 旧的 `build_picker` 内联定义作废，下面各任务只引用本节的工厂，不再重复实现。

`tests/test_home_flow.py` 保持原样（规格 12.9），不在本计划任何步骤中修改或扩展。

---

## 工厂与断言的自洽检查（实现前必须读）

1. 任何 `test_*` 方法里出现的 `self.X` 只能来自：`HeadlessCase.setUp` 建立的
   `stack`/`widgets`/`paints`/`theme_callbacks`/`glass`/`manager`，`HubCase.setUp`
   建立的 `state`，或本节列出的工厂方法（`build_picker`/`build_hub`/`make_app`/
   `init_app`/`fake_picker`/`fake_launch_hub`/`legacy`/`factories`）。**不得**再出现未定义的 `self.build_*`。
2. `build_picker` 只有 `on_home`/`capture`/`on_capture_toggle` 非 `None` 时才把对应关键字传给
   `choose_points`，所以 Task 2 的几何用例在 Task 4/6 落地前即可运行；`winfo_fpixels('1i')`
   固定返回 `96`，几何断言不受宿主 DPI 影响。
3. 每个带 `self.` 的用例都写在 `_XxxCases(Base)` 里，再以
   `class Xxx(_XxxCases, unittest.TestCase): pass` 收集；裸 `def test_...()` 只允许出现在
   不碰 fixture 的纯函数断言（Task 1）与不碰 `self` 的模块级断言（Task 5 首例、Task 8）。

---

## 自审覆盖表（对照 review-design-final 全部差异）

| # | 审查差异 | 落点 | 可执行证据 |
|---|---|---|---|
| 1 | **4K 档位**：4K@100% 必须是 **wide**（1680×1050），@150% regular 2112×1188，@200% regular 2320×1500 | Task 1 规则 + 测试；Task 8 手动矩阵 | `test_4k_at_100_percent_is_wide_at_1680x1050`、`test_4k_at_150_percent_takes_the_55_percent_width`、`test_4k_at_200_percent_is_regular_with_a_2320x1500_window` |
| 2 | **已批准决策**：规格 12 第 1–3 项已决（1A/2A/3A），阻断项清零；4–10 默认 | 文档头 + 「已批准决策」表 | 表格结论列 + 头部三项已决说明 |
| 3 | **真实 Tk 测试禁令**：不新增任何创建 Tk 的测试，`test_home_flow.py` 不改不扩 | Global Constraint 10；Task 4/7 全用 Mock；File Structure 标「不改」 | 四个新测试文件的模块级 `_tkinter.create` 守卫；Task 8 Step 4 只跑 headless 文件 |
| 4 | **lazy import fallback**：`launch_hub` 不得模块级导入；真实 `ImportError` 回退并记录 `app.hub` | Global Constraint 9；Task 4 接口与测试 | `test_real_import_error_falls_back_to_the_picker`（`patch.dict(sys.modules, {'launch_hub': None})`） |
| 5 | **height protection**：`height_guard` 字段 + 三处消费；启动面板按**自身 980×560 放置结果**用同一 `height_guard_for` 重算（不读 planner metrics 的原值，那描述的是 1160×750 的窗口） | Task 1 算法/测试；Task 2 Picker；Task 3 面板（`_place()` 的 `replace`）；Task 6 图例 | `test_short_windows_enable_height_guard`、`test_height_guard_hides_the_two_legend_rows`、`test_height_guard_hides_the_subtitle`（屏幕驱动）、`test_1080p_hub_places_1056x594_and_guards`、`test_1024x768_hub_places_960x560_and_guards`、`test_height_guard_ignores_the_planner_metrics_flag` |
| 6 | **主题切换刷新**：主题切换调用 `refresh_capture()` 且不改取景状态 | Task 6 规则与测试 | `test_theme_switch_refreshes_capture_without_changing_state` |
| 7 | **导入后规划器状态**：Picker 勾选/计数、原规划器绘制、面板脚注 | Task 5 `_refresh_data_surfaces()` | `test_import_refreshes_both_planners_and_the_hub_footer` |
| 8 | **resize 保持**：草稿/选中/搜索词/Notebook/zoom-pan/探索勾选不丢；只 `grid_configure` | Task 7 规则与测试 | `test_reflow_preserves_the_picker_state`、`test_reflow_preserves_the_legacy_state_without_reopening_the_map` |
| 9 | **saved geometry 越界**：非法/低于最小值/完全越界→默认居中；部分越界→钳制 | Task 1 `resolve_saved_geometry` | `test_saved_geometry_missing_or_unparsable_centers_the_default`、`..._below_minimum_is_discarded`、`..._fully_offscreen_is_discarded`、`test_partially_visible_saved_geometry_is_clamped` |
| 10 | **dialog parent 回退**：hub → home → 可见的 root → 可见的 nav.hud → 兜底 root（即使 withdrawn），永不 `None` | Task 4 `_dialog_parent()` + `error_parent()` 委托 | `test_dialog_parent_falls_back_through_hud_to_root_and_never_returns_none`、`test_export_uses_the_visible_surface_as_dialog_parent` |
| 11 | **接口对齐**：`geometry_for` 返回四元组；`refresh_capture`；`export/import_exploration(parent=None)`；`build()` 两处新增 | Task 1/4/5/6 Interfaces 块 | 类型签名与测试调用形状（`geometry_for(...) == (1160, 750, 860, 580)`） |
| 12 | **版本/白名单**：`build.MODULES` 与 `tests/test_loftr_release.py` 的 `V025_MODULES` 各纳入 `launch_hub`、`layout_metrics`（两者由 `assertCountEqual` 全等约束，只改一侧即失败）；`tracking_diagnostics.DIAGNOSTIC_VERSION` 与 `build_windows.VERSION` 为 `1.0.0`；`error_log.VERSION` 仍为 `0.2.6`；文档写 1.0.0 但明确未发布 | Task 8 范围说明与测试 | `test_build_whitelist_and_version_boundaries`、`test_v0261_dry_run_runtime_inventory`、`test_docs_mark_1_0_0_unreleased_and_keep_the_last_download_link` |
| 13 | **测试写具体断言，不写注释占位** | 每个任务的 Step 1 | 所有测试块均为可执行 `assert`/`assert_called_*`，无空壳 |
| 14 | **测试作用域闭合**：所有 `self.*` 只在 `_XxxCases(Base)` 内使用，`unittest.TestCase` 只出现在收集层 | 「测试骨架」+ Task 2/3/4/5/6/7 Step 1 的类包裹 | `HeadlessCase.setUp` 提供 `stack/widgets/paints/theme_callbacks/glass/manager` 与 `theme_callback_for(widget)`；`HubCase.setUp` 提供 `state`；无裸 `def test_...` 使用 `self` |
| 15 | **工厂单一定义**：`build_picker`/`build_hub`/`build_planner`/`make_app`/`fake_launch_hub`/`legacy`/`factories` 只在 `tests/headless_fixtures.py` 定义 | File Structure 新增该文件；Task 2 创建、Task 3/7 追加 | 各任务只引用工厂，不再内联重复实现；`PickerCase.build_picker` 含 `winfo_fpixels=96`；`LegacyCase.build_planner` 跑真实 `App.build()` |
| 16 | **Task 2 先于 Task 6 可运行**：`choose_points` 的 `capture`/`on_capture_toggle` 仅非 `None` 时才传 | `PickerCase.build_picker` 的条件 `kwargs` | Task 2 的几何用例不传这两个关键字，故 Task 6 未落地也能构建 Picker |
| 17 | **取景合法值**：`FIXED='fixed'`、`FOREGROUND_COMPAT='foreground_compat'`，非法回落 FIXED | Task 6 规则与测试 | `test_only_the_two_capture_modes_are_legal`、`test_capture_state_matches_the_overlay_decision` |
| 18 | **页脚只显示注入版本**：副标题不显示版本；页脚显示 `v1.0.0`，不出现构建号、短哈希、`0.2.6`、`errors-v026` 或 schema 号；`launch_hub.py` 不导入版本模块 | Global Constraint 6；Task 3 规则与测试；Task 4 注入 | `test_footer_shows_only_the_injected_version`、`test_launch_hub_source_does_not_import_the_version_module`、`test_show_hub_injects_the_single_version_value` |
| 19 | **探索导入零写入分层 + pack 顺序锚点**：空 `new` 必须直接调真实 `commit_import` 断言零写入（与 App 提前返回分开）；`build()` 先 `pack` `nav_row`，`pack(before=nav_row)` 插入「探索数据」行 | Task 5 规则/测试；规格 §11.1 对应行 | `test_import_without_new_points_does_not_ask_and_does_not_write`、`test_commit_import_itself_skips_an_empty_preview`、`test_legacy_exploration_row_packs_before_the_navigation_row`、`test_build_packs_the_exploration_row_between_unmark_and_navigation` |
| 20 | **复审 P1：缺失表面夹具**：`AppCase.make_app` 用 `_UNSET` 哨兵区分未传与显式 `None`，`home=None` 必须真的是 `None`；并覆盖 `hub=None`/`home=None` 回退 root、不访问缺失表面方法 | 「测试骨架」的 `AppCase`；Task 4 用例 | `test_make_app_distinguishes_an_omitted_home_from_an_explicit_none`、`test_dialog_parent_falls_back_to_root_when_hub_and_home_are_none` |
| 21 | **复审 P2：现有 parent 签名**：`configure`/`import_route`/`export_route` 签名已存在、零改动；至少一条真实方法体用例（不 mock 方法本身）断言 `export_route` 收到 `self.route` 且 `parent=hub`；其余两个仅转发 parent | Task 4 Interfaces 与回调映射表；Task 4 用例 | `test_hub_export_route_forwards_the_selected_route_and_the_hub_as_parent`、`test_existing_dialog_methods_keep_their_parent_signature`、`test_import_route_success_switches_to_legacy_and_hides_the_hub`（`import_route(parent=hub)`）、`test_settings_close_refreshes_route_state_and_capture_controls`（`configure(parent=hub)`） |
| 22 | **两排固定容器**：八按钮只挂 `buttons_frame` 下 `primary_row`/`transfer_row`，各固定 4 列；行列权重只配置这些 Frame，不对 Toplevel 调 `rowconfigure`/`columnconfigure`/`grid_*configure`；compact 只调间距并放大按钮 `-width` 请求（不换行、不截断） | Task 3 规则；Task 7 规则与用例 | `test_buttons_live_in_two_fixed_row_containers_with_four_columns_each`、`test_compact_keeps_four_plus_four_and_never_moves_buttons`、`test_compact_hub_keeps_four_plus_four_without_moving_buttons`、`test_hub_grids_only_its_inner_containers` |
| 23 | **水平分栏固定**：compact/regular/wide 三档都保持水平 `Panedwindow`，只 `sash_place(0, min(sidebar,420), 0)` 夹紧，任何档位都不调 `configure(orient=...)` | Task 7 规则与用例 | `test_reflow_never_switches_the_paned_orientation`、`test_ultrawide_side_panel_is_capped` |
| 24 | **顶栏容器与档位恢复**：compact 只移动 `header_actions_frame`（row=1/column=0/columnspan=2），regular/wide 恢复到 row=0/column=1/columnspan=1，四个按钮自身不被逐个 `grid_configure`；真实 `App.build()` 结构验证 | Task 7 `LegacyCase.build_planner`、Files/Fixture 清单与用例 | `test_build_puts_the_four_header_buttons_inside_one_container`、`test_compact_moves_the_real_container_and_regular_and_wide_restore_it`、`test_compact_moves_only_the_legacy_header_actions_container` |
| 25 | **refresh 守卫（home 缺失）**：`_refresh_data_surfaces()` 与 `_refresh_capture_controls()` 在 `home=None` 时用 `getattr(..., None)` 跳过该表面，其余表面照常刷新且不抛 `AttributeError` | Task 5/6 规则与用例 | `test_refresh_data_surfaces_tolerates_a_missing_picker`、`test_refresh_capture_controls_tolerates_a_missing_picker` |
| 26 | **图例有意调整**：两行图例由直接 `pack` 改为 `legend_frame` 内 `grid`（提示行 row=0 在上、高处行 row=1 在下）；CHANGELOG/教程须写成有意调整，**不得称「与现状一致」** | Task 6 规则与用例；Task 8 静态断言 + 人工核对 | `test_height_guard_hides_the_two_legend_rows`、`test_tall_picker_keeps_both_legend_rows`、`test_docs_mark_1_0_0_unreleased_and_keep_the_last_download_link` |
| 27 | **Task 8 文档口径可验收**：静态断言按现有文件风格取词，要求 CHANGELOG 的 `## 1.0.0（尚未发布）` 段、教程逐字新增 `## 关闭与返回`、`## 分辨率与显示`；断言只用 `Path(__file__).resolve().parents[1]` 定位仓库根、且只在新增段切片内检查；README 的 `v0.2.6.3` 链接保持不动；负断言只列肯定宣称（`已发布`/`可下载`/`已上传`/`下载 v1.0.0`），不取裸词 `Release` | Task 8 Step 1 静态断言、Step 3 写法、Step 5「文档口径」勾选项 | `test_docs_mark_1_0_0_unreleased_and_keep_the_last_download_link`（`REPO_ROOT` + `_section()`；`'## 1.0.0（尚未发布）'`、`'## 关闭与返回'`、`'## 分辨率与显示'` 各出现一次；`'releases/tag/v1.0.0' not in readme`）+ Step 5 checkpoint |
| 28 | **`build()` 的 `surface` helper 有定义**：`build()` 内 `surface = partial(planner_surface, glass)`（`from functools import partial`），两个建行 helper 统一 `(self, parent, surface, button, *, after\|before)` 顺序、共用同一 `surface`；`build_planner()` patch 模块级 `planner_surface` 后 `surface(...)` 返回 `Mock` | Task 4「`build()` 内的统一 `surface` helper」、Task 4/5 Files 与 Interfaces、Task 5 规则、Task 7 Fixture 清单 | `test_build_puts_the_four_header_buttons_inside_one_container`、`test_compact_moves_the_real_container_and_regular_and_wide_restore_it`（真实 `build()` 能跑通即证明无 `NameError`）；`test_home_action_row_is_one_packed_row_after_navigation_bound_to_show_hub`、`test_legacy_exploration_row_packs_before_the_navigation_row`（假 `surface` 的单测） |
| 29 | **GUI 验收只能由用户执行**：Task 8 Step 5 的手动矩阵由用户在真实桌面逐项操作并留证；子代理不得启动 GUI/EXE、不得代截图、不得勾选任何复选框；未执行即未验收 | Task 8 Step 5 执行人限制段 | 评审/实现阶段该步骤全部保持未勾选；`git grep` 不出现代理代填的验收结论 |
| 30 | **README 下载链接不更新**：本计划不发布，链接继续指向 `v0.2.6.3`；不得新增 `v1.0.0` 下载入口或已发布声明 | Task 8 Step 7「不执行」；File Structure 的 README 行 | `test_docs_mark_1_0_0_unreleased_and_keep_the_last_download_link` 的 `v0.2.6.3`/`releases/tag/v1.0.0 not in` 断言 |
| 31 | **启动面板主题同步**：构造时注册 `theme_manager` 回调，主题切换后更新背景/玻璃/按钮样式；不重建按钮、不重排 4+4、不新增主题系统 | 规格 §2.3/6.4/13.10；Task 3 规则与测试；Task 7 测试 | `test_hub_registers_with_the_theme_manager_at_construction`、`test_theme_switch_updates_the_hub_without_rebuilding_buttons`、`test_hub_theme_switch_does_not_reflow_or_rebuild_buttons` |
| 32 | **关闭规划器回 Hub 的真实生产接线（用户已确认 2A）**：`root.protocol('WM_DELETE_WINDOW', ...)` 绑定 `close_planner` 而非 `App.close`；`search_catalog()` 传 `on_home=self.show_hub`；`on_home` 在 Task 4 以可选参数引入并由真实初始化/注册路径验收，Task 6 只接取景 UI 参数且不得改回 `on_exit` | Task 4 Files/Interfaces/规则/Step 1/Step 3；Task 6 Files/Interfaces/关闭回调段；「测试骨架」的 `AppCase.init_app`/`FakePicker` 与 `PickerCase.build_picker(on_home=...)` | `test_real_app_init_binds_the_window_close_protocol_to_close_planner`、`test_search_catalog_passes_on_home_to_the_fresh_picker`、`test_closing_the_planner_returns_to_the_hub_without_destroying_it`、`test_on_home_defaults_to_on_exit_when_not_supplied`（Task 4 `_PickerCloseCases`）、`test_picker_close_uses_on_home_when_supplied` |

上表即规格各节的唯一映射清单（1–32 连续编号，不在此重复列举）。若要核对某条规格：
先在上表找「落点」列的任务号，再到该任务的 Interfaces/规则/Step 1 找同名用例；两处都找不到，
说明映射缺失，应补表格而不是另写一段重复说明。

**文档基线（消歧）：** 本目录下 `2026-12-11-v027-launch-hub-responsive-ui.md` 是早期合并稿，
已与本规格/本计划脱节（八按钮定义、模块名与配置项均有出入），**只作历史存档，不是基线**，
不得从中抽取步骤或接口，也不得据其覆盖本计划。发生歧义时只有两处有效依据：本规格（唯一行为
契约）与本计划（唯一任务分解），二者冲突时先改规格。

### 规格—计划一致性核对（2026-12-11，三项已决后）

- 规格文件：`docs/superpowers/specs/2026-12-11-launch-hub-responsive-planner.md`，**521 行 / 56,597 字节**，SHA-256 `3AE4C5E00EC0642457A703E53ED66891DE922302C0A39A17C6AD9E92E58EC9A1`（行数按换行符计，末行已换行；与头部同一快照。二者任一不符时先停下重读规格，不得按旧快照实现）。
- 规格 §12 第 1–3 项已决：1A 独立小窗口、2A 关闭规划器返回面板、3A 无路线禁用导出ZIP；**阻断项清零**。§12 第 4–10 项按规格当前选择执行。
- 规格 2.2/2.3（两排 4+4、逐字标签、页脚 `v1.0.0`）、3.1/3.2（表面互斥与关闭返回）、4（双规划器探索导入导出）、5（取景切换）、6（几何/高度保护/重排状态）、7（接口表）、8/9（非目标与兼容性）、10（性能）、11.1/11.2（测试与手动验收）、12（已决 1–3，4–10 默认）、13（验收判据）在本文均有对应任务或条款，映射见上表。
- 计划未新增规格 §7 表格之外的**公开**接口：`resolve_saved_geometry`、`App.main`、`App._header_actions` 与 `tests/headless_fixtures.py` 已在规格 §7.1 登记为**测试支撑（非公开 API）**；`_header_actions` 用下划线标明私有。
- 三个既有假 `Toplevel` shim（`test_exploration_ui.py`、`test_free_navigation.py`、`test_round_planner_wiring.py`）只增补 `winfo_fpixels=96`，不新增用例；工作区已有的 `susu_ui.py` 工具栏顺序改动与其测试保持。
- 规格 12.8 的「不新增创建 Tk 的测试」由「测试骨架」的 `setUpModule` 守卫与 Base 类落实；`tests/test_home_flow.py`、`tests/test_susu_ui.py` 均不改。

未决项：**无批准阻断项**。三项用户可见语义已由用户决定（1A/2A/3A）；`plan` 不再保留「不提升版本号 / 页脚不得显示版本 / compact 两列按钮」等旧条款。发布（tag/Release/ZIP/SHA/安装器/README 下载链接）不在本计划内。
