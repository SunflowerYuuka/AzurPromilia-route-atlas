# 启动面板、双规划器探索数据与响应式布局 · 设计规格

> 状态：设计稿（已批准；§12 第 1–3 项已决为 1A/2A/3A，阻断项清零）。本文件只定义行为、接口与验收，不含实施步骤；未获书面批准前不修改代码。
>
> 基线：`main` @ `34ad5f0`（v0.2.6.3 发布提交）。文中行号以该提交为准，仅用于定位，不构成接口承诺。
>
> 需求确认：用户已书面确认启动面板的**两排分组、逐字标签与左右次序**，以及产品版本 **1.0.0**；并已决定 §12 的 1A（独立小窗口）、2A（关闭规划器返回面板）、3A（无路线禁用导出ZIP），阻断项清零。发布本身未获授权（见 1.2）。

## 1. 目的与范围

本规格定义五项用户可见变更：

1. 启动后先显示**上下两排、每排四个板块按钮的启动面板**，不再直接进入素素地图；从面板进入任一规划器或数据操作。
2. **两个规划器**（素素地图 Picker / 原规划器 Legacy）都能导入、导出探索进度。
3. **素素 Picker** 增加取景模式切换，并遵守稀有奇波提醒的前台兼容锁定。
4. **响应式布局**覆盖 4K、16:9、4:3 及任意比例窗口，不再依赖单一固定几何。
5. **产品应用版本更新为 1.0.0**，覆盖版本文件与面向用户文档；不包含发布（见 1.2）。

不在本规格内的内容见第 8 节「非目标」。

### 1.1 现状基线（必须尊重的既有事实）

| 事实 | 位置 |
|---|---|
| `main()` 创建并隐藏 `root`，构造 `App(root)`，随即 `planner.search_catalog()` | `app.py:1136-1177`，调用在 `app.py:1160` |
| `root` 本身就是原规划器窗口，由 `App.build()` 一次性搭好 | `app.py:112-227` |
| 素素 Picker 是 `tk.Toplevel`，`on_exit` 默认执行 `App.close` | `susu_ui.py:83-105`，`app.py:610-624` |
| `show_legacy()` 隐藏 Picker、显示 root；`search_catalog()` 反向 | `app.py:610-624`、`app.py:701-703` |
| 取景切换目前只存在于原规划器 | `app.py:224-264` |
| 稀有奇波开启时导航强制前台兼容，但**不覆盖**已存偏好 | `overlay.py:38-51`、`app.py:1090-1091` |
| 探索交换是纯函数模块，不依赖 UI/文件系统 | `exploration_transfer.py:1-14`、`92-254` |
| Picker 已有探索导入/导出按钮与回调 | `susu_ui.py:148-151`、`611-625` |
| 原规划器只有路线 ZIP 的导入/导出，没有探索数据入口 | `app.py:134-137`、`979-1027` |
| 固定几何与硬编码像素：`1160x750`、`minsize(860,580)`；Picker `1060x700`、`minsize(760,570)`；状态栏 `wraplength=790`；侧栏 `width=315` | `app.py:58-59`、`app.py:141`、`app.py:152`、`susu_ui.py:106-109` |
| DPI 感知已设为 per-monitor v2；字体以 pt 指定，Tk 会随 DPI 缩放；像素 padding/宽度不会 | `app.py:1140`、`theme.py:177-182` |
| 当前应用/诊断版本为 `0.2.6.3`；错误日志格式版本为 `0.2.6`，文件名 `errors-v026.json` | `tracking_diagnostics.py:15`、`tools/build_windows.py:22`、`error_log.py:18-20` |

结论：`root` 不能废弃或重建；它承载 `Library`、`Exploration`、设置与导航状态。启动面板应作为**新的顶层窗口**叠加在隐藏的 `root` 之上，沿用现有 Toplevel 生命周期，避免重写 `App.build()`。

### 1.2 版本号 1.0.0 与发布边界（用户已确认）

用户已确认产品应用版本号为 **1.0.0**。版本修改范围严格限定如下：

| 项 | 目标值 | 说明 |
|---|---|---|
| `tracking_diagnostics.DIAGNOSTIC_VERSION` | `'1.0.0'` | 产品应用版本在诊断会话/报告中的记录值；**不是**诊断文件 schema 版本 |
| `tools/build_windows.VERSION` | `'1.0.0'` | 构建包版本；与 `DIAGNOSTIC_VERSION` 一致（现有注释要求 match） |
| 启动面板页脚 | `v1.0.0` | 由 `App` 注入单一版本值；`launch_hub.py` 不硬编码第二份 |
| `README.md`、`CHANGELOG.md`、`docs/tutorial.md` | 当前产品版本写 1.0.0 | 未发布时必须明确标记「1.0.0 尚未发布」；不得声称已发布或可下载 |
| `tools/build_windows.py` 模块 docstring | `v1.0.0` | 仅版本字样 |
| 历史发布段、旧版教程段（v0.2.3/v0.2.6.x） | 不改写 | 保留历史事实，不把旧版本号改成 1.0.0 |

**不得修改**（这些是数据/日志格式版本，不是产品版本）：

- `error_log.VERSION = '0.2.6'` 与 `_FILENAME = 'errors-v026.json'`：错误日志文件格式与归档名；`error-logs/errors-v026.json` 的读取/校验兼容逻辑不变。
- `exploration_transfer.SCHEMA/VERSION`：`azurpromilia.exploration` v1。
- `tracking_report.SCHEMA_VERSION = 2`：定位问题报告 schema。
- 任何读取上述常量的兼容分支、测试断言或历史日志文件名。

**发布边界：** 版本号改为 1.0.0 **不等于发布**。打 tag、创建 GitHub Release、生成/上传 ZIP 与 SHA-256 清单、构建安装器、修改 README 下载链接，均须用户另行书面授权；本规格与实现不得执行，也不得在文档中声称 1.0.0 已发布或可下载。未发布期间，README 首屏下载入口继续指向最后一个真实存在的发布资产（当前为 v0.2.6.3）。

**测试同步（实现阶段，不在本规格修改测试）：** 固定应用/诊断版本字符串的断言同步改为 `1.0.0`，例如 `tests/test_loftr_release.py` 的 `LOCAL_VERSION`、`tests/test_tracking_diagnostics.py` 与 `tests/test_experimental_review_regressions.py` 的会话版本断言；`tests/test_error_log.py` 的 `0.2.6` 断言保持不变。`tools/build_windows.VERSION == tracking_diagnostics.DIAGNOSTIC_VERSION` 的既有断言继续保留。

## 2. 八按钮、两排分组的启动面板

### 2.1 窗口与启动流程

- 新增模块 `launch_hub.py`，提供 `LaunchHub(tk.Toplevel)` 与 `HubAction` 表。
- `main()` 在 `App(root)` 构造完成后调用 `planner.show_hub()`，替换 `planner.search_catalog()`（`app.py:1160`）。
- `root.withdraw()` 保持在 `App(root)` 之前（`app.py:1158`），启动瞬间只出现启动面板。
- 面板不阻塞事件循环；不启动任何导航、捕获、模型加载或联网请求。
- 面板为单例：`App.show_hub()` 复用存活的 `self.hub`，只做 `deiconify()`、`lift()`、聚焦默认按钮；不重复构造。

### 2.2 八按钮定义（两排分组）

八个按钮固定分成上下两排，每排四个；`id` 用于测试与埋点式断言，不写入设置。两排的上下关系、每排内的左右次序都是用户确认的界面契约，不是可自适应重排的普通网格。

**上排（`primary_row`：规划器与应用生命周期）**

| # | id | 标签（逐字） | 动作 | 可用条件 |
|---|---|---|---|---|
| 1 | `susu_planner` | 素素地图·地图规划器 | `App.show_catalog()` | 始终 |
| 2 | `legacy_planner` | 自定义地图规划器 | `App.show_legacy()` | 始终 |
| 3 | `settings` | 设置 | `App.configure(parent=hub)` | 始终 |
| 4 | `exit` | 退出 | `App.close()` | 始终 |

**下排（`transfer_row`：数据导入导出）**

| # | id | 标签（逐字） | 动作 | 可用条件 |
|---|---|---|---|---|
| 1 | `import_route` | 导入ZIP | `App.import_route(parent=hub)` | 始终 |
| 2 | `export_route` | 导出ZIP | `App.export_route(self.route, hub)` | 仅 `self.route is not None` |
| 3 | `import_exploration` | 导入探索进度 | `App.import_exploration(parent=hub)` | 始终 |
| 4 | `export_exploration` | 导出探索进度 | `App.export_exploration(parent=hub)` | 始终 |

**映射（用户已确认）：** `susu_planner` 即现 SuSu Picker（`susu_ui.choose_points` / `App.show_catalog()`）；`legacy_planner` 即现原规划器（代码与本文内部称 Legacy，`App.show_legacy()`）。启动面板文案一律使用上表标签；代码内部可继续沿用 Picker/Legacy 名称，但不得把内部名称显示给用户。

规则：

- **分组固定**：`primary_row` 与 `transfer_row` 是两个独立容器，各固定 4 个按钮。宽屏、紧凑和任何中间宽度都保持「上排 4 + 下排 4」；不得跨行移动按钮、不得合并或拆散分组、不得改成单一 8 格网格后按列数重排。
- **次序固定**：每排从左到右严格按上表；不得按字母、可用性、最近使用或任何动态规则排序。Tab 顺序也是上排 1→4、下排 1→4。
- **标签逐字**：不得改写、缩写、截断或加空格变体；紧凑宽度下允许在按钮内换行成两行，但文字必须完整。
- 下排第 2 项（导出ZIP）不可用时按钮置 `disabled`，面板脚注显示统一文案「未选择路线；进入自定义地图规划器选择路线后再导出」。该文案是唯一变体；禁用不是错误弹窗。
- 下排第 1 项（导入ZIP）成功后切到自定义地图规划器并显示新路线，同时隐藏面板；隐藏由 `show_legacy()` 包装自身唯一负责（调用方只调用 `show_legacy()`，不重复 `withdraw()`）；导入失败或用户取消时面板保持可见，不切窗口。
- 下排第 3/4 项（导入/导出探索进度）直接复用 `App.import_exploration` / `App.export_exploration`，但必须支持 `parent` 参数（见 4.1），对话框锚定面板而非隐藏的 root。
- 上排第 3 项（设置）关闭后（无论保存或取消），面板刷新下排第 2 项状态与脚注；同时调用 `App._refresh_capture_controls()`，使两个规划器的取景按钮反映可能变化的稀有奇波开关；若设置改变了活动路线（`active`），还要调用 `App.refresh()` 并刷新面板路线名。
- 上排第 4 项（退出）等价于关闭面板（见 3.2），必须走 `App.close()` 以停止导航、注销热键、关闭捕获。

### 2.3 视觉与布局

- 面板使用既有 `theme_manager` / `HomeGlass` / `planner_surface` 表面，四套主题随设置切换。
- **主题同步：** 启动面板在构造时应用当前 `theme_manager` 主题；`theme_manager.set_theme` 后必须更新面板背景、`HomeGlass` 表面与按钮样式，**不得重建窗口或按钮**。只复用现有 `theme_manager`/`HomeGlass`/`planner_surface`，不得新增独立主题系统、主题 ID 或硬编码配色。
- 顶部：标题「星原 / 路线手册」与副标题一行。副标题不显示版本号；版本号只在页脚出现（见下条）。
- 中部：**两排板块按钮，每排 4 列**；八个按钮等宽等高，上排与下排之间留出固定的分组间距。`compact` 只缩小 padding、按钮内边距并允许标签换行，**不改变 4+4 分组和左右次序**。不得出现「宽屏 4×2、紧凑 2×4」或任何跨行重排。
- 八按钮必须挂在面板内部的单一容器 `buttons_frame = ttk.Frame(self)` 上，`buttons_frame` 内再放 `primary_row`、`transfer_row` 两个行容器；先 `buttons_frame.grid(...)` 放进 Toplevel，行列权重只调用 `self.buttons_frame.columnconfigure(...)` / `rowconfigure(...)` 以及两个行容器的行列配置。**不得在 `LaunchHub`（Toplevel）实例本身上调用 `rowconfigure`/`columnconfigure`/`grid_rowconfigure`/`grid_columnconfigure`**；headless 工厂只替换 `ttk.Frame`/`ttk.Button`，不补真实 Tk 的行列配置方法。
- 底部：左侧显示当前状态（路线名或统一文案「未选择路线；进入自定义地图规划器选择路线后再导出」），右侧显示产品版本 `v1.0.0` 与数据来源声明链接；不重复 CHANGELOG 全文。该状态文案与 2.2 下排第 2 项规则逐字一致。
- **版本显示边界**：页脚只显示 `v1.0.0`，且由 `App` 注入唯一应用版本值；`launch_hub.py` 不直接导入版本模块、不硬编码第二份。页脚**不得**显示构建号、短哈希、错误日志格式版本 `0.2.6`、`errors-v026` 或诊断/报告 schema 号。
- 按钮高度、图标区、间距由响应式度量生成（见第 5 节），不写死像素。
- 键盘：Tab 顺序为上排 1→4、下排 1→4；Enter/Space 触发；Esc 关闭面板（等价退出，见 3.2）。

## 3. 状态与窗口生命周期

### 3.1 表面（surface）状态机

引入单一可见表面状态，避免 `withdraw/deiconify` 散落导致双窗或全隐：

```
SURFACES = hub | picker | legacy | navigation
```

| 当前 | 事件 | 目标 | 动作 |
|---|---|---|---|
| hub | `susu_planner`（上排 1，素素地图·地图规划器） | picker | `hub.withdraw()`；`show_catalog()` 构造/显示 Picker |
| hub | `legacy_planner`（上排 2，自定义地图规划器） | legacy | `hub.withdraw()`；`root.deiconify()`、`lift()` |
| picker | 切到自定义地图规划器 | legacy | `home.withdraw()`；`root.deiconify()`；保留草稿 |
| picker | 关闭 / Esc | hub | `home.withdraw()`（不销毁）；`show_hub()` |
| legacy | 返回启动面板（新增按钮） | hub | `root.withdraw()`；`show_hub()` |
| legacy | 关闭窗口 | hub | 同上（不再直接退出） |
| picker/legacy | 开始导航成功 | navigation | 现有逻辑：隐藏来源窗口，显示 HUD |
| navigation | 停止导航 | 来源规划器 | 沿用 `return_home` / 现有 `navigate` 回调 |
| 任意 | `App.close()` | 退出 | 关闭导航、保存设置、销毁 Picker/hub/root |

不变量：

1. 任一时刻最多一个主表面可见（navigation 的 HUD 属于覆盖层，不与主表面互斥）。
2. `hub` 存活时不销毁 Picker；Picker 关闭只隐藏，区域、草稿、搜索词、探索勾选保持。
3. `legacy` 关闭只隐藏 root，不触发 `App.close`；退出只能来自面板或导航内退出。
4. 所有 `messagebox` / `filedialog` 的 `parent` 必须是当前可见表面。`App._dialog_parent()` 依次返回 `hub`、`home`、`root` 中第一个 `winfo_exists() and winfo_viewable()` 的窗口；若都不可见（启动瞬间或导航中），返回仍存活且可见的 `self.nav.hud`；再不可用则返回 `self.root`（即使 withdrawn）。**永不返回 `None`**，避免 Tk 把对话框挂到默认根或抛 `TclError`。
5. 错误钩子 `error_parent()`（`app.py:1148-1153`）需把 hub 纳入候选顺序。

### 3.2 关闭语义变更（用户可见）

| 窗口 | 旧行为 | 新行为 |
|---|---|---|
| 素素地图·地图规划器（Picker）关闭/Esc | 退出整个应用 | 返回启动面板，保留草稿 |
| 自定义地图规划器（Legacy/原规划器）关闭 | 退出整个应用 | 返回启动面板 |
| 启动面板关闭/Esc | — | 退出应用 |
| 导航 HUD 退出 | 回到来源规划器 | 不变 |

该变更必须写入 `CHANGELOG.md`，并在发布说明中标注行为变化，避免用户误以为程序卡住。

### 3.3 导航与面板的互斥

- 导航运行中不显示面板；`show_hub()` 若被调用（例如全局快捷键或错误对话框回跳），先 `self.nav.close()` 再显示面板，且不自动推进路线。
- `App.close()` 在导航中先停止导航，再销毁窗口；不得留下捕获线程或热键注册。
- 稀有奇波提醒运行时不改变面板行为；取景锁定只影响 Picker/原规划器的切换控件（见第 5 节前的取景小节）。

## 4. 双规划器的探索数据导入导出

### 4.1 共享接口

`App` 的两个方法增加可选 `parent`，默认保持旧行为：

```python
def export_exploration(self, parent=None) -> bool
def import_exploration(self, parent=None) -> bool
```

- `parent = parent or self._dialog_parent()`；不再固定 `self.root`。
- 返回值语义不变：成功写入/合并返回 `True`；用户取消、校验失败、无新增返回 `False`。
- 成功后统一调用 `self._refresh_data_surfaces()`：刷新 Picker 的探索勾选与按钮态、面板脚注、原规划器当前路线绘制。
- 失败路径沿用 `error_log.show_error(parent, ...)`，错误详情不得包含绝对路径。

数据契约不变：`exploration_transfer.SCHEMA/VERSION`（`azurpromilia.exploration` v1）、`build_document`、`parse_document`、`preview_import`、`commit_import`、`format_report` 均不改。导入仍只合并 `preview.new`，不覆盖、不删除既有标记与路线。

### 4.2 素素 Picker

- 保留现有「导出探索进度」「导入探索进度」按钮与 `on_export_exploration` / `on_import_exploration` 回调（`susu_ui.py:148-151`、`611-625`）。
- 回调由 `App` 注入时绑定 `parent=self.home`，使对话框锚定 Picker。
- 导入成功后 Picker 重新读取 `is_explored`，已勾选点位的图标与计数立即更新，无需重建窗口。

### 4.3 原规划器 Legacy

- 在右侧动作区新增一行「探索数据」：`导出探索进度`、`导入探索进度` 两个按钮，排在「整条路线标记未探索」之后、「开始游戏导航」之前。
- 该动作区（`actions`）是 **pack 容器**（`app.py:207`、`216-226`），新行只能用 `pack(before=nav_row)` 插入，**不得**改为 grid 或与 grid 混用；`nav_row` 是既有局部变量（`app.py:220`），插入调用必须写在 `unmark_route_button.pack(...)` 之后、`nav_row.pack(...)` 之后用 `before=nav_row` 定位。
- 按钮始终可用（探索进度是全局资料库状态，不依赖当前路线）。
- 导入成功后调用 `self.draw()` 与 `self.refresh()`，使当前路线的已探索标记立即反映合并结果。
- 不新增第三套按钮到顶部工具栏，避免与 4K/窄屏下的工具栏溢出叠加。

### 4.4 启动面板

- 面板下排第 3/4 项（导入/导出探索进度）与规划器共享同一实现，不复制校验、预览、合并逻辑。
- 面板下排第 1 项（导入ZIP）成功后的可见结果固定：切到自定义地图规划器并隐藏面板；不得出现「面板仍可见但路线已变」的中间态。
- 面板不显示「已探索 N 项」之类需要加载全量目录的统计，避免启动时额外扫描。

## 5. 素素 Picker 的取景模式切换

### 5.1 状态模型

在 `capture_target.py` 增加纯数据与文案（不引入 Tk）：

```python
@dataclass(frozen=True)
class CaptureState:
    mode: str        # FIXED | FOREGROUND_COMPAT
    locked: bool     # rare_kibo_enabled is True
    reason: str      # 锁定时的人类可读原因，否则 ''

def capture_state(settings) -> CaptureState
def capture_button_text(state: CaptureState) -> str
```

文案必须与原规划器完全一致，避免两个入口说法不同：

| 条件 | 文案 |
|---|---|
| 锁定 | `取景：前台兼容 · 已锁定` |
| 偏好为前台兼容 | `取景：前台兼容（点击切换）` |
| 偏好为固定窗口 | `取景：固定窗口（点击切换）` |

`capture_state` 的判定与 `overlay.effective_capture_mode`（`overlay.py:38-51`）保持一致：`rare_kibo_enabled is True` 时 `mode=FOREGROUND_COMPAT, locked=True`；否则 `mode` 取合法偏好，非法值回落 `FIXED`。**偏好的存储值不被锁定改写**，关闭稀有奇波后恢复原选择。

### 5.2 Picker 接线

`choose_points` 增加两个关键字参数，保持向后兼容：

```python
choose_points(..., capture=None, on_capture_toggle=None, on_home=None)
```

- `capture: Callable[[], CaptureState]`：Picker 在构造、`deiconify`、设置关闭后读取。
- `on_capture_toggle: Callable[[], CaptureState]`：点击时由 `App` 翻转偏好、保存设置，并返回新状态；Picker 只负责刷新按钮，不直接写 `settings.json`。
- `on_home: Callable[[], None]`：关闭/Esc 的目标；为 `None` 时回退到既有 `on_exit`，保证旧调用方不破坏。

Picker 内新增取景控件，位置在「创建路线 / 开始导航」动作行上方，独占一行，与开始导航同宽：

- 文本由 `capture_button_text(state)` 生成。
- `locked=True` 时 `state(['disabled'])`，并在按钮下方以 muted 文案显示 `reason`（例如「稀有奇波提醒开启时使用前台兼容」）。
- 点击后调用 `on_capture_toggle()`，用返回值刷新文本与禁用态，并在 Picker 状态区提示「取景模式：固定窗口 / 前台兼容」。
- 提供 `refresh_capture()` 公共方法；`App` 在设置对话框关闭、主题切换、从导航返回时调用。
- Picker 不缓存 `settings` 副本，所有状态经回调读取，避免设置对话框与 Picker 各持一份。

### 5.3 设置与锁定联动

- 设置对话框关闭后（无论保存或取消），`App._refresh_capture_controls()` 同时刷新原规划器的 `capture_button` 与 `self.home.refresh_capture()`。
- 主题切换后（`theme_manager.set_theme` 触发重绘时）也必须调用 `refresh_capture()`：按钮文本由主题重绘，若不刷新会出现旧文案或旧禁用态；主题切换不得改变 `capture_mode` 或稀有奇波开关。
- 稀有奇波开启时，两个入口的取景按钮都禁用；原规划器现有逻辑保持，Picker 新增同等行为。
- `_refresh_capture_controls()` 必须用 `button = getattr(self, 'capture_button', None)` 守卫，仅当非 `None` 时才 `configure` 原规划器按钮；`self.home` 同样先 `getattr(self, 'home', None)`。headless `App.__new__` 替身和 `build()` 之前的中间态没有这些属性，不得因此抛 `AttributeError`。
- 开始导航时仍由 `overlay.effective_capture_mode(settings)` 决定实际模式；锁定不改变已保存偏好。
- 导航 HUD 不新增取景控件；运行中不允许改取景，符合现有「重新开始导航才生效」的行为。

## 6. 响应式布局

### 6.1 度量模型

新增纯函数模块 `layout_metrics.py`（无 Tk 依赖，便于 headless 测试），字段与存档计划 `docs/superpowers/plans/2026-12-11-v027-launch-hub-responsive-ui.md` 的 `LayoutMetrics` 保持一致：

```python
@dataclass(frozen=True)
class LayoutMetrics:
    scale: float             # DPI 倍率，clamp 到 [1.0, 2.5]
    breakpoint: str          # 'compact' | 'regular' | 'wide'
    window: tuple[int, int]
    minimum: tuple[int, int]
    sidebar: int
    hub_columns: int         # 固定 4：启动面板每排 4 个，两排分组不随档位变化
    content_max: int
    height_guard: bool       # 逻辑高度 < 620，隐藏图例行/副标题

def round_half_up(value: float) -> int
def dpi_scale(fpixels_per_inch: float) -> float
HEIGHT_GUARD_HEIGHT = 620
def height_guard_for(window_height: float, scale: float = 1.0) -> bool
def geometry_for(screen_w, screen_h, scale, *, base, minsize, maxsize) -> tuple[int, int, int, int]
def metrics_for_screen(screen_w: int, screen_h: int, *, scale: float = 1.0) -> LayoutMetrics
def breakpoint_for(window_width: int, scale: float) -> str
def apply_window_metrics(window, metrics: LayoutMetrics) -> None
```

**判定对象（消歧）：** 档位只看**该窗口自身客户区宽度** `window.winfo_width() / metrics.scale`，即 `breakpoint_for(window.winfo_width(), scale)`；**不看屏幕宽度**。屏幕尺寸只参与首次几何、`avail_w/avail_h` 钳制与 `scale`。三个主窗口（启动面板、Picker、原规划器）各自独立计算档位、独立重排。

几何公式（逐条照做）：

```
scale    = clamp(scale, 1.0, 2.5)；非有限值或 <= 0 视为 1.0
avail_w  = max(640, screen_w - 64)
avail_h  = max(480, screen_h - 120)
min_w    = min(round_half_up(860 * scale), avail_w)
min_h    = min(round_half_up(580 * scale), avail_h)
want_w   = max(round_half_up(1160 * scale), round_half_up(screen_w * 0.55))
want_h   = max(round_half_up(750 * scale),  round_half_up(screen_h * 0.55))
max_w    = min(round_half_up(1680 * scale), avail_w)
max_h    = min(round_half_up(1050 * scale), avail_h)
window   = (clamp(want_w, min_w, max(min_w, max_w)),
            clamp(want_h, min_h, max(min_h, max_h)))
minimum  = (min_w, min_h)
sidebar  = clamp(max(round_half_up(315 * scale), round_half_up(280 * scale)),
                 round_half_up(240 * scale),
                 min(round_half_up(420 * scale), window[0] // 3))
hub_columns = 4
content_max = round_half_up(1120 * scale)
height_guard = height_guard_for(window[1], scale)   # 共享纯函数，阈值仅此一处
```

`breakpoint` 在 `window` 之后由 `breakpoint_for(window[0], scale)` 得出；`geometry_for` 返回 `(window_w, window_h, min_w, min_h)`，`metrics_for_screen` 用原规划器预设填充 `breakpoint/sidebar/hub_columns/content_max/height_guard`，其中 `height_guard` 只调用共享纯函数 `height_guard_for(window[1], scale)` 得出，不得在别处重写 `(window[1] / scale) < 620`。`hub_columns` 只表示**每排按钮数**，恒为 4；启动面板的上下两排分组由 `HUB_ROWS` 固定，不随档位合并或拆散（2.2/2.3）。

**取整规则（消歧）：** 一律 `round_half_up(x) = int(x + 0.5)`，只在最后一步取整，中间计算保留浮点；禁止 Python 内置 `round()` 的银行家舍入，避免 0.5 边界在不同平台或版本上漂移。结果再经 `clamp` 与 `int()`。例：`315 × 1.3 = 409.5 → 410`；`1160 × 1.5 = 1740`、`750 × 1.5 = 1125` 无平局。

几何公式以原规划器为基准（`base=1160×750`、`minsize=860×580`、`maxsize=1680×1050`）。Picker 与启动面板复用同一 helper，只替换参数：Picker `base=1060×700`、`minsize=760×570`；面板 `base=980×560`、`minsize=720×480`；两者 `maxsize` 沿用 1680×1050。`sidebar` 只对两个规划器生效。`apply_window_metrics` 只调用 `window.geometry(f'{w}x{h}')` 与 `window.minsize(*minimum)`。

**记住几何的解析规则（消歧）：** 保存值必须能解析为 `WxH+X+Y`（`app.py` 现有 `_parse_geometry` 同类逻辑）。若格式无效、宽或高小于 `minimum`、或矩形与所有屏幕可用区**完全无交集**，丢弃保存值，使用默认尺寸并按屏幕居中；若仅部分越界，把 `x/y` 钳制进最近的可用区，`W/H` 钳制到 `[minimum, avail]`。任何情况下都不得把窗口恢复到屏幕外或小于 `minimum`。

### 6.2 布局档位

档位由**窗口客户区逻辑宽度** `breakpoint_for(window.winfo_width(), scale)` 判定；高度只用于收紧纵向间距：

| 档位 | 逻辑宽度 | 素素 Picker | 原规划器 | 启动面板 |
|---|---|---|---|---|
| `compact` | < 1000 | 侧栏按公式 245–315（960 宽时 315；下限 240）；工具栏折成两行；地图优先 | 水平分栏，侧栏按公式 245–315（960 宽时 315）；工具栏两行 | 两排各 4 列（固定分组；只缩间距/允许标签换行） |
| `regular` | 1000–1499 | 侧栏 315；单行工具栏 | 水平 `Panedwindow`，左 3 : 右 1 | 两排各 4 列 |
| `wide` | ≥ 1500 | 侧栏 ≤420；多余宽度给地图 | 同 regular，侧栏夹紧 420 | 两排各 4 列 |

**边界说明（消歧）：** 1024×768 屏幕经 `avail_w = 1024 - 64 = 960` 钳制后，窗口为 **960×648**，逻辑宽 960 < 1000 → **compact**；既不是 `regular`/`wide`，也不是独立 `narrow` 档。本规格取消原 `narrow` 档，低于 1000 一律 compact，避免在 860 最小宽度附近出现第四种布局。

高度保护：阈值 `HEIGHT_GUARD_HEIGHT = 620`（逻辑像素）与判定 `height_guard_for(window_height, scale) = (window_height / scale) < HEIGHT_GUARD_HEIGHT` 只在 `layout_metrics.py` 定义一次。`LayoutMetrics.height_guard` 由该纯函数得出；为真时，Picker 隐藏两行图例，启动面板隐藏副标题，原规划器只收紧纵向 padding；两个规划器的按钮与数据操作全部保留，不改变可点击性。

**窗口只读字段（消歧）：** UI 代码只读取 `metrics.height_guard`，不得在窗口代码里重复 `(高度 / scale) < 620` 这类判断，也不得另写阈值常量。启动面板使用自己的 `base=980×560` 预设，因此它在 `_place()` 里以 `replace` 生成**自己的** `LayoutMetrics`（只替换 `window`/`minimum`，并用 `height_guard_for(放置后的高度, scale)` 覆盖 `height_guard`），随后像其它窗口一样只读 `self.metrics.height_guard`；这不是窗口侧重复判定，而是同一纯函数对同一窗口几何的再计算。

图例的几何管理器（消歧）：现状两行图例是 `map_panel` 的直接子控件、用 `pack` 管理（`susu_ui.py:170-173`）。本规格把它们改为**专属容器**：新增 `legend_frame = ttk.Frame(map_panel)`，由 `pack(fill='x', pady=(0, 4))` 放进 `map_panel`；`legend_hint`（「单击添加点…」，`row=0`）与 `legend_high`（「↑ 高处…」，`row=1`）作为 `legend_frame` 的子控件**只用 `grid`**，不再对它们调用 `pack`。高度保护隐藏的是这两行：`legend_hint.grid_remove()` 与 `legend_high.grid_remove()`，恢复用 `grid()`；**不得**对它们调用 `pack_forget()`，也不得把 `legend_frame` 本身从 `map_panel` 里 `pack_forget`（`legend_frame` 只承担分组与 pack 定位，其可见高度随两行 grid 隐藏自然归零）。`legend_frame`、`legend_hint`、`legend_high` 都保存为 `_Picker` 属性，供测试直接断言。

### 6.3 比例覆盖

布局按可用宽高计算，不绑定 16:9：

| 场景 | 期望 |
|---|---|
| 3840×2160，200% 缩放 | `regular`；窗口 2320×1500（逻辑 1160），面板两排各 4 |
| 3840×2160，150% 缩放 | `regular`；窗口 2112×1188（宽度取 `screen_w×0.55`，不是 1740） |
| 3840×2160，100% 缩放 | `wide`；窗口 **1680×1050**（逻辑宽 1680 ≥ 1500），地图占主要面积，侧栏 ≤420 |
| 2560×1440，100% | `regular`；窗口 1408×792 |
| 3440×1440（21:9） | `wide`；窗口 1680×792，侧栏夹紧 420 |
| 1920×1080 | `regular`；窗口 1160×750，与 v0.2.6.3 的规划器观感基本一致 |
| 1600×1200（4:3） | `regular`；窗口 1160×750，完整可用 |
| 1280×1024（5:4） | `regular`；窗口 1160×750，无横向滚动、无按钮截断 |
| 1024×768（4:3） | **compact**；窗口 960×648，面板两排各 4、工具栏两行 |
| 800×600 | `compact`；窗口 736×480，动作仍可点击 |
| 任意比例、窗口自由缩放 | 跨档位时重排一次，不重建窗口、不丢草稿与选中状态；启动面板只改间距/高度，不改 4+4 分组与左右次序 |

### 6.4 重排实现约束

- 只在顶层窗口 `<Configure>` 后计算档位，且档位变化才重排；同一档位内仅更新 `wraplength` 与画布尺寸。
- 重排用 `after(120, ...)` 去抖；连续拖动期间最多每 120 ms 重排一次。
- Tk 不能跨父容器重排控件，因此 Picker 预先构建「右侧栏」与「底部栏」两个位置，切换时 `grid_configure` 到不同行列。
- **原规划器在所有档位都使用水平 `Panedwindow`，不做 `orient` 切换**：compact/regular/wide 只通过 `main.sash_place(0, x, 0)` 夹紧左侧 sash（`x = min(metrics.sidebar, 420)`），`main.configure(orient=...)` 在所有档位都不得被调用；紧凑档不改成垂直分栏，避免方向切换与 sash 语义分叉。
- compact 下顶部动作**折行**而非收进菜单：控件仍实例化并保留属性引用（`export_button`、`import_exploration_button` 等测试契约不变），只改变 `grid` 的行列与 `padx`；`invoke()` 语义不变。「更多」菜单仅作为开放决策中的备选。
- 重排前后必须保持状态：Picker 的 `chosen` 顺序、`route_name`、`search_text`、当前 Notebook 标签、`zoom/pan`、已探索集合；原规划器的选中路线下标、`mode`、`zoom/pan`、`route['progress']`。重排只调用 `grid_configure`、`sash_place` 这类几何调用，**不调用 `configure(orient=...)`**，不得销毁或重建这些控件与数据。
- **原规划器顶栏容器**：顶栏由 `pack` 改为 `grid`，标题区在列 0，四个按钮统一放进单一容器 `header_actions_frame`（`ttk.Frame`）并放在列 1。compact 时**只移动该容器** `header_actions_frame.grid_configure(row=1, column=0, columnspan=2, sticky='ew')`；容器内四个按钮保持原有 `grid` 行列，**不得逐个按钮调用 `grid_configure(row=1, columnspan=2)`**。`_header_actions` 仍按创建顺序保存四个按钮引用，只用于属性契约与断言，不承担重排。
- **启动面板分组不参与重排**：`primary_row` 与 `transfer_row` 的按钮集合、左右次序、上下关系在所有档位固定；`compact` 只调整 `padx/pady`、按钮内边距和标签换行，**不得**把上排按钮移到下排、把下排按钮移到上排，或改成 2 列 × 4 行。`buttons_frame` 只负责外层两行布局，两个行容器各自 4 列。
- 主题切换与档位切换相互独立；主题切换后启动面板、Picker、原规划器都通过既有 `theme_manager` 更新配色，**不重排 4+4 分组、不重建控件、不触发 `Image.open` 重复解码**；不得新增独立主题系统。
- 图例的几何管理器在重排中保持不变：`legend_frame` 始终 `pack` 在 `map_panel` 内，两行图例始终 `grid` 在 `legend_frame` 内；档位切换不移动 `legend_frame`，高度保护只切两行图例的 `grid_remove()`/`grid()`（6.2）。

### 6.5 本轮消歧决策（已定）

| # | 决策 | 与存档计划的关系 |
|---|---|---|
| 1 | 档位阈值按**窗口逻辑宽度**：`<1000 compact`、`1000–1499 regular`、`≥1500 wide`；1024×768 → 960×648 → compact；取消 narrow 档 | 存档计划 `2026-12-11-v027-launch-hub-responsive-ui.md:174` 与第 120 行已是此口径，保持 |
| 2 | 档位只吃**窗口客户区宽度** `winfo_width()/scale`，屏幕宽度只用于几何与 scale；三个窗口各自判定 | 存档计划第 174 行 `window[0]/scale` 一致，保持 |
| 3 | 尺寸取整统一 `round_half_up(x)=int(x+0.5)`，只在最后取整；4K@100% 为 **1680×1050** | 存档计划第 115 行数值一致；实现时建议把 `round()` 换成 half-up helper，并加 `scale=1.3`（315×1.3=409.5→410）用例 |
| 4 | **本轮不改 `theme.py`**；字号仍用 pt 由 DPI 缩放，像素尺寸只由 `layout_metrics` 与规划器布局代码消费 | 存档计划 D8（第 142 行）与第 230 行一致，保持 |
| 5 | **启动面板固定两排分组**：上排为两个规划器、设置、退出；下排为四个数据动作；所有档位 4+4，不跨组重排、不动态排序 | 存档计划中的 4×2/2×4 单网格与扁平顺序已过时，以本规格为准 |

第 4 项的例外：仅当 4K@100% 手动验收确认字号不可读时，**另开书面批准**，最小改动范围限定为 `theme.py:177`、`182`、`187`、`188`、`192`、`196`、`352-353` 的字体与 padding 常量；不得改配色、主题 ID 或 `HomeGlass` 绘制。未经批准不在本规格实施范围内。

与存档计划的关系：本规格是**需求基线**；`docs/superpowers/plans/2026-12-11-v027-launch-hub-responsive-ui.md`（674 行）与 `docs/superpowers/plans/2026-12-11-launch-hub-responsive-planner.md` 仅作存档与实现步骤参考，不因本规格自动修改，也不删除。若两者冲突（尤其是扁平八按钮顺序、compact 2×4 面板、页脚禁止版本号、把版本固定在 0.2.6.3/0.2.7），以本规格为准；计划须由主代理或计划作者另行同步，不能直接把旧计划交给实现者。

## 7. 接口汇总

| 模块 | 新增/变更 | 备注 |
|---|---|---|
| `launch_hub.py`（新） | `HUB_ACTIONS`、`HUB_ROWS`、`hub_actions()`、`hub_rows()`、`LaunchHub(..., version=...)`、回调注入 | 不持有 `App`；版本由 `App` 注入，页脚显示 `v1.0.0`；上/下两排分组固定（2.2/2.3） |
| `app.py` | `App.show_hub()` 内部**延迟导入** `launch_hub` 并注入版本；`show_catalog()`、`_dialog_parent()`（含 hud→root 回退）、`_refresh_data_surfaces()`、`_refresh_capture_controls()`；`export_exploration(parent=None)`、`import_exploration(parent=None)`；`build()` 增加「返回启动面板」与「探索数据」行 | `main()` 改调 `show_hub()`；`ImportError` 回退 `search_catalog()`（9.6） |
| `susu_ui.py` | `choose_points(..., capture, on_capture_toggle, on_home)`；`_Picker.refresh_capture()`、取景控件；compact 工具栏折行；`legend_frame`（pack 到 `map_panel`）及其 grid 子控件 `legend_hint`/`legend_high`（`height_guard` 时 `grid_remove()`） | 既有位置参数与关键字参数保持兼容 |
| `capture_target.py` | `CaptureState`、`capture_state()`、`capture_button_text()` | 纯函数，不导入 tkinter |
| `layout_metrics.py`（新） | `LayoutMetrics`（含 `height_guard`、`hub_columns=4`）、`HEIGHT_GUARD_HEIGHT`、`height_guard_for`、`round_half_up`、`dpi_scale`、`geometry_for`、`metrics_for_screen`、`breakpoint_for`、`apply_window_metrics` | 纯函数，无 Tk 依赖 |
| `tracking_diagnostics.py` | `DIAGNOSTIC_VERSION = '1.0.0'` | 产品应用版本；不是诊断/错误日志 schema 版本（1.2） |
| `error_log.py` | **不改** `VERSION='0.2.6'` 与 `_FILENAME='errors-v026.json'` | 错误日志文件格式版本，与应用版本无关（1.2） |
| `theme.py` | **本轮不改** | 字号继续用 pt 随 DPI；例外改动须单独批准（6.5） |
| `overlay.py` | 不改 | `effective_capture_mode` 继续作为导航唯一裁决 |
| `tools/build_windows.py` | `VERSION = '1.0.0'`；`MODULES` 加入 `launch_hub`、`layout_metrics`（`capture_target` 已在） | 版本号修改见 1.2；安装器与 Release 打包不在本规格 |
| `README.md` / `CHANGELOG.md` / `docs/tutorial.md` | 当前产品版本写 1.0.0；明确「未发布」 | 不改写历史发布段；1.0.0 发布与下载链接须另行授权（1.2） |

### 7.1 测试支撑（非公开 API）

以下项目为 headless 测试所需，但**都不是对外契约**，实现时可自由调整内部形态；
公开接口仍以 §7 表格为准。

| 项 | 说明 |
|---|---|
| `tests/headless_fixtures.py`（新，辅助模块） | 不以 `test_` 开头、pytest 不收集；提供 `setUpModule`/`tearDownModule` 的 `_tkinter.create` 守卫、`HeadlessCase`、`PickerCase.build_picker`、`HubCase.build_hub`、`AppCase.make_app`/`fake_launch_hub`、`LegacyCase.legacy` 与假控件工厂；**不创建 Tk**。 |
| 既有假 `Toplevel` shim（改 3 个既有文件） | `tests/test_exploration_ui.py`、`tests/test_free_navigation.py`、`tests/test_round_planner_wiring.py` 在 patch `winfo_screenwidth`/`winfo_screenheight` 的同一条语句里增补 `winfo_fpixels`（返回 96）。否则 `_Picker.__init__` 的 DPI 读取会落到真实方法并因缺少 `self.tk` 失败；只改 shim，不新增用例。 |
| `layout_metrics.resolve_saved_geometry` | 6.1 保存几何解析规则的实现，纯函数，供内部与测试使用；不承诺跨版本签名稳定。 |
| `App.main` / `App._header_actions` / `App.header_actions_frame` | 重排断言的内部钩子：把既有局部 `main` 原样存为属性（不改 `orient`）；顶栏四个按钮按创建顺序收集为私有列表 `_header_actions`；新增单一容器 `header_actions_frame` 承载四个按钮，compact 只移动该容器（6.4）。不构成公开 API。 |
| `LaunchHub.buttons_frame` / `primary_row` / `transfer_row` | 面板两排按钮的外层与行容器：`buttons_frame` 承载两个行容器，每个行容器固定 4 列；行列配置只作用于这些 Frame，不对 Toplevel 调用 `rowconfigure`/`columnconfigure`（2.2/2.3）。不构成公开 API。 |
| `App._refresh_capture_controls` 的缺失属性守卫 | 对 `capture_button` 与 `home` 先 `getattr(..., None)`，缺失时跳过刷新而不抛错（5.3）；供 headless `App.__new__` 替身使用，不构成公开 API。 |
| `App.close_planner` | 原规划器 `WM_DELETE_WINDOW` 的处理器：`root.withdraw()` 后 `show_hub()`，不销毁窗口（3.1、3.2）。存在只为把「关闭即返回面板」从 `App.close` 中拆出、可被无窗口测试直接断言；不构成公开 API。 |
| `App._exploration_action_row` | 原规划器「探索数据」行的构造器：在 `actions`（pack 容器）里以 `pack(fill='x', pady=1, before=nav_row)` 插入，返回该行控件并写入 `export_exploration_button`/`import_exploration_button`。**只用 pack**，不得与 grid 混用；内部方法，不构成公开 API。 |

## 8. 非目标

- 不改定位、SIFT/LoFTR、Boss 遮罩、到达判定、粗搜与诊断采集逻辑。
- 不改路线 ZIP 格式、探索 JSON 架构、`Explorer` 的 sqlite 结构。
- 不新增云同步、账号、遥测或自动更新。
- 不做导航 HUD 的响应式重排；HUD 继续使用其记住的几何与现有边界钳制。
- 不新增主题、不改四套主题的配色与插画资源。
- 不引入多语言框架；界面文案仍为中文（英文仅限 CHANGELOG/NOTICE 既有段落）。
- 不做多显示器自动迁移；跨 DPI 显示器拖动后的运行时重算列为开放决策。
- 不实现「一键从面板开始导航」；导航仍要求先进入规划器选点/选路线。
- 不增加、删除或合并启动面板按钮；上排 4 + 下排 4 是固定集合，不加入「教程」「检查更新」「开始导航」等第 9 项。
- 不发布 1.0.0：不打 tag、不建 Release、不上传 ZIP/SHA-256、不构建安装器、不改下载链接（1.2）。

## 9. 兼容性

1. **设置文件**：只新增可选键（若最终决定持久化面板几何），不改既有键语义；旧版本读取未知键会原样保留。`capture_mode` 仍是偏好，稀有奇波锁定仍是派生状态。
2. **资料库**：`%LOCALAPPDATA%\AzurPromiliaNavigator` 与 `-LoFTR` 路径、`settings.json`、`exploration.sqlite`、路线库均不变；升级后首次启动不迁移、不重写。
3. **命令行/入口**：仍为两个 EXE；`main()` 返回码语义不变。无 `--hub` 之类新参数。
4. **测试契约**：`tests/test_home_flow.py` 依赖 `planner.search_catalog()` 后 `planner.home` 可见；保留该方法与其语义（只是不再在启动时自动调用）。`tests/test_exploration_ui.py` 依赖 `export_exploration_button` / `import_exploration_button` 属性，必须保留。
5. **行为变更**：素素地图·地图规划器/自定义地图规划器关闭改为返回面板（3.2），属于用户可见变更，必须写入 CHANGELOG 与教程「关闭与返回」小节。
6. **降级（按现有 `app.py` 结构落地）**：`app.py` 的模块级 `try/except`（`app.py:10-31`）在 `__main__` 下捕获任何导入失败后直接 `SystemExit(1)`，因此 `launch_hub` **不得**出现在模块级 import 区。`App.show_hub()` 内部执行 `from launch_hub import LaunchHub`（与 `search_catalog()` 内部导入 `choose_points` 同一写法），捕获 `ImportError` 后 `error_log.record_error('app.hub', exc)` 并回退 `self.search_catalog()`。测试必须触发**真实 `ImportError`**（例如 `patch.dict(sys.modules, {'launch_hub': None})`），不得只 mock 一个 `raise ImportError` 的假导入函数。
7. **构建白名单（本轮交付要求）**：`tools/build_windows.py` 的 `MODULES`（`tools/build_windows.py:35` 一带）必须加入 `launch_hub`、`layout_metrics`；`capture_target` 已存在。缺少任一项，frozen EXE 会在启动时 `ImportError`。版本号 1.0.0 的修改范围见 1.2；安装器构建与 Release 打包不属于本规格。
8. **版本与发布边界（用户已确认）**：应用/诊断版本、构建版本与面向用户文档写 1.0.0；启动面板页脚显示 `v1.0.0`；`error_log.VERSION='0.2.6'`、`errors-v026.json`、探索 JSON v1 与报告 schema 2 全部保持不变。1.0.0 的 tag、Release、ZIP、SHA-256、安装器与下载链接均须用户另行书面授权；未发布前不得声称已发布或可下载（1.2）。

## 10. 性能预算

| 指标 | 预算 | 验证方式 |
|---|---|---|
| 启动到面板可交互 | ≤ 500 ms（1080p，SSD，含 `App` 构造） | 手动计时 + 现有启动耗时日志对照 |
| 面板按钮响应 | ≤ 100 ms 进入目标窗口 | 手动 |
| 档位计算 | 单次 ≤ 1 ms | 纯函数基准测试 |
| 重排 | 每次 ≤ 16 ms；去抖 120 ms | 手动拖动 + `after` 计数 |
| 面板内存增量 | ≤ 30 MB（含背景图） | 任务管理器对照 |
| 4K 重绘 | 拖动缩放时 ≥ 30 fps，无整图重复解码 | 手动；`HomeGlass` 按 (theme, size) 缓存 |

约束：面板与 Picker 不得在启动时加载全部点位图标；Picker 继续只解码当前区域的底图与可见图标。

## 11. 测试策略

### 11.1 自动测试（headless，禁止创建 Tk）

沿用现有约定：模块级把 `_tkinter.create` 替换为抛错函数（参考 `tests/test_exploration_ui.py:18-32`），或用 mock 控件工厂构造 Picker。新增文件共用 `tests/headless_fixtures.py`（§7.1）：它提供守卫、Base 类与全部工厂，**不创建 Tk**。

| 测试文件（新/改） | 覆盖 |
|---|---|
| `tests/test_layout_metrics.py`（新） | `height_guard_for` 纯函数边界（619→真、620→假、`620×1.5@1.5`→假、`900@1.5`→真、`480@1.0`→真）且 `metrics_for_screen(...).height_guard is height_guard_for(window[1], scale)`（阈值只在共享函数里定义）；3840×2160@2.0→2320×1500 regular；3840×2160@1.0→**1680×1050 wide**；3440×1440@1.0→1680×792 wide；1920×1080@1.0→1160×750 regular；1280×1024@1.0→1160×750 regular；1024×768@1.0→960×648 compact 且 `height_guard=False`；1280×720@1.0→1160×600 且 `height_guard=True`；800×600@1.0→736×480 compact 且 `height_guard=True`；`scale=1.3` 时 sidebar 为 410（half-up，不是 409）；`hub_columns` 在所有档位恒为 4；保存几何格式非法/完全越界 → 默认居中，部分越界 → x/y 与宽高钳制；`round_half_up` 的 .5 行为 |
| `tests/test_planner_reflow.py`（新，headless 假控件） | 跨档位只调用 `grid_configure`/`sash_place`，从不调用 `configure(orient=...)`；compact 只移动 `header_actions_frame` 而不逐个移动顶栏按钮；`LaunchHub` 的行列配置只作用于 `buttons_frame`/`primary_row`/`transfer_row`、不对 Toplevel 调用 `rowconfigure`/`columnconfigure`；compact 后上排仍 4 个、下排仍 4 个，按钮归属与左右次序不变；Picker 的 `chosen`、`route_name`、`search_text`、Notebook 选中、`zoom/pan`、已探索集合不变；Legacy 的选中路线下标、`mode`、`route['progress']` 不变；不重建控件 |
| `tests/test_launch_hub.py`（新） | 八个 id、**逐字标签**、**上排 4/下排 4 的分组与左右次序**；`export_route` 仅在有路线时可用；回调只被调用一次；选规划器后 hub 隐藏；`show_hub` 单例；关闭走 `App.close`；页脚显示 `v1.0.0` 且不含构建号、短哈希或 `0.2.6`；面板导入ZIP成功后调用 `show_legacy()` 且 hub 隐藏；设置关闭后刷新路线与取景；`_dialog_parent()` 在无可见窗口时依次回退 `nav.hud`→`root`，永不 `None`；`launch_hub` 真实 `ImportError`（`sys.modules['launch_hub']=None`）回退 `search_catalog()` 并记录错误 |
| `tests/test_capture_toggle_ui.py`（新） | 三种文案；`locked` 时禁用且不改偏好；点击后返回新状态；`rare_kibo_enabled` 关闭后恢复原偏好；`effective_capture_mode` 与 `capture_state` 一致；主题切换后 `refresh_capture()` 被调用且不改取景状态；`choose_points` 缺少 `capture` 时不显示取景控件；`on_home` 缺省回退到 `on_exit`；`height_guard` 为真时 `legend_hint`/`legend_high` 各调用一次 `grid_remove()`、为假时不调用（图例是 `legend_frame` 内 grid 控件）；`_refresh_capture_controls()` 在缺少 `capture_button` 的 App 替身上不抛错，有按钮时更新文案 |
| `tests/test_exploration_ui.py`（改） | 原规划器新增两个按钮的 `command` 路由与 `invoke()` 语义；`parent` 参数传到对话框；导入后刷新回调被调用；零写入用例调用**真实** `commit_import` + 隔离的假 `Explorer`（`mark_many`）并断言 `marked` 与写入记录未变，不得只 mock `commit_import` 后断言「未被调用」；其中**空 `new` 用例必须直接调用 `exploration_transfer.commit_import(store, preview)`**，断言 `added == 0`、`store.writes == []` 且既有 `marked` 原样保留，与 `App.import_exploration` 提前返回的用例分开，分别锁住「App 不写」与「`commit_import` 层内不写」；「探索数据」行在原规划器动作区**用 pack**插入，顺序经 `pack_slaves()`/`pack_info()` 断言为「整条路线标记未探索」→「探索数据」→「开始游戏导航」，不得用 `grid`；**`build()` 用例另断言 `exploration_row.pack_info()['before'] is nav_row`，且插入时 `nav_row` 已在容器中（`build()` 先 `pack` `nav_row`）**；既有 Picker 用例不回归 |
| 版本断言（改） | `tests/test_loftr_release.py` 的 `LOCAL_VERSION` 改为 `1.0.0`，并继续断言 `release.VERSION == DIAGNOSTIC_VERSION`；`tests/test_tracking_diagnostics.py` 与 `tests/test_experimental_review_regressions.py` 的会话/报告版本断言改为 `1.0.0`；`tests/test_error_log.py` 的 `0.2.6` 与 `errors-v026.json` 断言保持原样 |
| `tests/headless_fixtures.py`（新，辅助） | Tk 守卫、Base 类与假控件/面板/App 工厂，被四个新测试文件导入；文件名不以 `test_` 开头，pytest 不收集 |
| `tests/test_free_navigation.py`、`tests/test_round_planner_wiring.py`（仅 shim） | 与 `test_exploration_ui.py` 同步，在既有假 `Toplevel` patch 清单中增补 `winfo_fpixels`；不新增、不扩展用例 |
| `tests/test_susu_ui.py`（**不改**） | 既有真实 Tk 用例保持原样，不新增、不扩展、不改写；本节原先列在 `test_susu_ui.py` 的两项覆盖已移入 `test_capture_toggle_ui.py`，与计划 File Structure 的「不改」一致 |
| `tests/test_home_flow.py`（**不新增、不扩展**） | 现有真实 Tk 冒烟是本项目历史例外；本规格不新增任何创建 Tk 的测试。面板/Picker 流程全部由上面的 mock 工厂测试覆盖，真实窗口行为只由 11.2 手动矩阵验收 |

自动测试通过标准：以上全部通过，且禁止 Tk 的用例中不出现 `_tkinter.create` 调用。

### 11.2 手动 GUI 验收矩阵（自动测试不能替代）

| 分辨率 / 缩放 | 检查 |
|---|---|
| 启动面板（任意分辨率） | 上排从左到右为「素素地图·地图规划器」「自定义地图规划器」「设置」「退出」；下排从左到右为「导入ZIP」「导出ZIP」「导入探索进度」「导出探索进度」；八按钮文字完整；页脚显示 `v1.0.0`，不出现 `0.2.6` 或构建号 |
| 3840×2160 @150% | 窗口 2112×1188、regular；面板两排各 4、八按钮完整；Picker 侧栏不溢出；原规划器分栏可用；地图清晰 |
| 3840×2160 @100% | 窗口 1680×1050、**wide**；字号为默认 pt（本轮不改 theme.py），确认可读；不占满全屏 |
| 1920×1080 @100% | 窗口 1160×750、regular；与 v0.2.6.3 的规划器视觉基本一致，无回归 |
| 2560×1080 @100% | 窗口 1408×750、regular；超宽下地图扩展、侧栏不拉长 |
| 1280×1024 @100% | 窗口 1160×750、regular；无横向滚动 |
| 1024×768 @100% | 窗口 960×648、compact；面板两排各 4、标签换行但完整、工具栏两行、按钮可点击 |
| 任意窗口拖拽 | 跨档位只重排一次；面板始终保持上排 4/下排 4，不跨行重排；草稿、选中点位、探索勾选不丢 |
| 稀有奇波开/关 | 两个规划器取景按钮同步禁用/恢复；导航实际模式为前台兼容 |
| 导航返回 | HUD 关闭后回到来源规划器；关闭规划器回到面板；关闭面板退出 |

**验收主体与边界：** 上表必须由用户本人（或用户明确授权的验收者）在真实 Windows 桌面、目标分辨率与缩放比例下打开程序逐项查看，最终效果由用户确认。headless 自动测试只能验证模型、按钮顺序、布局调用和文本，**不得**声称验证了真实窗口、视觉、4K、拖拽或游戏内效果；截图只能作为用户查看后的留档，不能替代用户本人确认。

## 12. 开放决策

以下项已在**书面批准本规格时**确认。第 1–3 项已由用户明确决定（1A/2A/3A），**阻断项清零**；第 4–10 项按本节当前选择执行，实现中不得临时改默认。八按钮的两排分组、逐字标签与左右次序，以及版本 1.0.0 已由用户确认，不再列为开放项。

1. **面板承载方式（已决 1A）：** 采用独立小窗口 `tk.Toplevel` 弹出，隐藏 `root`；不把面板做成 root 内容，也不把自定义地图规划器改成 Toplevel。
2. **规划器关闭语义（已决 2A）：** 素素地图·地图规划器与自定义地图规划器关闭/Esc 都返回启动面板；不退出应用，保留草稿与选中状态。该语义影响 3.2。
3. **下排第 2 项（导出ZIP）无路线时（已决 3A）：** 禁用按钮 + 脚注提示；不自动进入自定义地图规划器。
4. **面板几何是否持久化**：当前不持久化，每次按屏幕默认尺寸居中；持久化需新增 `hub_geometry` 键并处理越界。
5. **紧凑档位工具栏（已定）**：compact 下折成两行、按钮全部可见（6.2/6.4）；「更多」菜单仅作为折行仍溢出时的备选，不是默认实现。
6. **运行时 DPI 迁移**：当前只在启动与手动刷新时重算。是否监听 `WM_DPICHANGED` 并在跨显示器拖动后重排，取决于 Tk 在目标 Windows 版本的可靠性。
7. **探索数据入口位置**：自定义地图规划器当前放在右侧动作区。替代：顶部工具栏「数据」菜单，减少侧栏高度压力。
8. **真实 Tk 测试（已定）**：本规格**不新增**任何创建 Tk 的测试；`tests/test_home_flow.py` 仅作历史例外保留现状，不扩展。未来若引入 CI，也不得在无显示环境创建 Tk；面板/Picker 流程用 mock 工厂覆盖。
9. **4K@100% 字号**：本轮不做字号缩放（6.5 第 4 项）。若手动验收认为偏小，另开书面批准，仅调整 `theme.py` 指定常量；不在本规格默认范围。
10. **版本显示与发布（已定）**：页脚显示 `v1.0.0`，由 App 注入；不显示构建号或错误日志格式版本。版本号修改范围见 1.2；发布须用户另行书面授权，未授权前不得打 tag、建 Release、上传资产或改下载链接。

## 13. 验收判据（设计层面）

设计被视为可进入实施，当且仅当：

1. 八按钮的 id、**逐字标签**、上排 4/下排 4 的分组、左右次序、可用条件与关闭语义在评审中确认；第 12 节 1–3 项已决（1A/2A/3A）。上排为「素素地图·地图规划器」「自定义地图规划器」「设置」「退出」，下排为「导入ZIP」「导出ZIP」「导入探索进度」「导出探索进度」。
2. 两个规划器的探索导入/导出共用 `App` 方法，且 `parent` 锚定当前表面；不复制 `exploration_transfer` 逻辑。
3. Picker 取景控件与稀有奇波锁定的文案、禁用、偏好恢复三项与 `overlay.effective_capture_mode` 的裁决一致；设置关闭与主题切换都会刷新取景控件。
4. `layout_metrics.py` 的度量与档位规则能覆盖第 11.2 节矩阵（窗口客户区宽度、half-up 取整、compact/regular/wide；4K@100% 为 wide；`hub_columns` 恒为 4，面板 4+4 不跨档位重排），且不引入固定像素回归。
5. 高度保护、记住几何回落、重排保留草稿/选中状态均有 11.1 的 headless 测试；`_dialog_parent` 的 hud→root 回退与永不 `None` 有测试。
6. `launch_hub` 延迟导入并在真实 `ImportError` 时回退 `search_catalog()`；`tools/build_windows.py` 的 `MODULES` 已含 `launch_hub`、`layout_metrics`；`VERSION` 为 `1.0.0`。
7. **版本边界**：应用/诊断版本、构建版本与面向用户文档为 `1.0.0`；启动面板页脚显示 `v1.0.0`；`error_log.VERSION='0.2.6'` 与 `errors-v026.json` 不变；探索 JSON v1、报告 schema 2 不变；未发布前没有 1.0.0 的下载资产或已发布声明。
8. 所有新增测试可在禁止创建 Tk 的模式下运行；视觉与 4K 结论只来自手动矩阵。
9. **用户本人的 GUI/视觉验收是硬门槛**：第 11.2 节必须由用户本人在真实 Windows 桌面、目标分辨率与缩放下查看并确认，至少覆盖八按钮文字与两排次序、页脚 `v1.0.0`、1024×768 紧凑布局、跨档位拖拽不重排分组。headless 测试与截图不得替代该确认，也不得被表述为自动验证了 GUI。
10. 启动面板在初始化和主题切换后都随既有 `theme_manager` 更新配色（背景、玻璃表面、按钮样式），不重建窗口/按钮、不新增主题系统；headless 测试覆盖构造时注册主题回调与切换后更新。
