# LoFTR Windows 完整便携版与 v0.2.1 发布设计

## 背景与目标

另一台设备启动当前 LoFTR 试验 EXE 时出现“选择已安装 torch 和 kornia 的 pythonw.exe”文件对话框。根因是 v0.2.0 ZIP 只含无控制台 launcher 与应用源码，没有带入 Python、PyTorch、Kornia、CUDA 运行库或 LoFTR 权重。该包只能在调用方另行安装这些组件后运行，不符合“完整 LoFTR 版本”的预期。

目标是交付无需预装 Python/torch/kornia 或另选权重文件的 Windows x64 LoFTR 单文件 EXE，保留原 SIFT/录像地图路径作为回退；发布 v0.2.1 时提供此 LoFTR EXE 及对应校验清单，不重复附通用轻量 EXE。v0.2.0 轻量版保持原状。

## 已有证据

- 本机 LoFTR：CPython 3.12.13、PyTorch 2.13.0+cu126、Kornia 0.8.1、RTX 4060 Ti、46,341,978 字节官方 outdoor checkpoint。
- checkpoint SHA-256：`21f5bec5968178e8bc8b7633441836fe5de4f47d861dd2cd7dc38e271b0479ec`。
- 既有 SIFT 候选 + LoFTR verifier 在长录屏同帧 404 个样本中接受 373 个（92.3%），首定位 0.6 秒，最长失锁 1.4 秒。p95 更新耗时约 398 ms；这只是当前机器的离线实验数据，不代表坐标准确率或达到实时延迟要求。
- 错区 101000 的 4 个指定样本都有非空候选并被 LoFTR 拒绝；覆盖不足以证明所有区域和所有地形可靠。

## 组件设计

### 推荐方案：单文件 LoFTR 便携应用（one-file GUI）

使用专门的 LoFTR Python 3.12 CUDA 构建环境，PyInstaller one-file 打包应用、Tk、torch、Kornia、OpenCV、NumPy、checkpoint 与实际运行所需 CUDA 用户态库。启动后 bootloader 将文件解压到受限临时目录，应用从 `_MEIPASS` 中解析离线数据和 checkpoint；GPU 驱动仍由系统提供，不捆绑 NVIDIA 内核驱动，也不调用网络下载模型。程序启动后直接加载包内 checkpoint 并尝试 GPU，不弹“选择解释器/权重”窗口。检测不到兼容 GPU 或 CUDA 初始化失败时，显示明确提示，并允许用户取消或显式进入 CPU 回退模式；CPU 模式不得宣称满足导航帧率目标。

经实测本机 torch 包树约 3.9 GiB，checkpoint 约 44 MiB；受支持的应用启动临时目录必须有足够可写空间。安装包必须测量实际 one-file EXE 与 ZIP 大小。GitHub Release 单个附件上限为 2 GiB；如果压缩后 EXE 或 ZIP 任一超过 2 GiB，本设计的单文件分发验收不通过，必须停止上传并提交替代的、同样无需 Python 的交付设计（例如有明确校验/安装体验的多资产拆分），不得把超限资产放进仓库、不得临时去掉 torch CUDA DLL、不得说成已完整 LoFTR。

v0.2.0 中普通轻量 EXE 与 Release 均保持不变。v0.2.1 Release 只提供一个完整 LoFTR CUDA 单文件 EXE 和 SHA256 清单，不重复附通用 EXE。单文件 EXE 内嵌应用模块、离线地图/图标、Python/Tk、模型 checkpoint 和实际所需 Torch/Kornia/CUDA 用户态运行库；另附包含依赖许可、权重来源与哈希的 NOTICES 文件。LoFTR EXE 使用独立 GUI 入口，共用现有应用与 LoFTR 验证器；入口预检 CUDA，用户可取消或确认改用 CPU，并在 HUD 明确显示运行模式。程序资料库与设置保存在本机 LocalAppData；安装包不携带用户路线、缓存、凭证或录屏。

v0.2.1 下载 ZIP 提供 `AzurPromilia-LoFTR.exe` 与其运行目录、完整离线地图/图标、模型和 `NOTICES/Release.txt`。不包含通用版 `AzurPromilia-Route-Atlas-Windows-x64.exe`。保留 v0.2.0 普通版 Release；源代码仍含普通模式。程序资料库与设置保存到本机 LocalAppData，安装包不携带用户路线、缓存、凭证或录屏。

运行失败原则：启动错误必须以 GUI 对话框解释驱动、CUDA、模型或运行库问题。权重 SHA 启动时校验；缺失/损坏即报错退出，不悄悄下载。运行时用显式模式状态提示 GPU/CPU，CPU 回退时减采样频率并显示实验提示。

### 不推荐方案 A：向当前 launcher ZIP 添加可选运行库目录

体积最小、继续依赖 external Python，但要求用户另装兼容 Python/torch/Kornia，不能解决本次跨设备弹选择框的问题。

### 不推荐方案 B：将 EXE、运行库目录及权重分散在一个文件夹

比单文件启动快且易替换单个 DLL，但文件容易被用户挑选性复制或遗漏，也增加安装目录和启动器状态管理。当前首要诉求是跨设备双击使用，故选择 one-file 试验版，同时保留 v0.2.0 轻量 EXE 供不需要 LoFTR 的用户使用。

## 窗口化支持合入范围

当前未提交改动允许原 ROI 随 1920×1080 基准比例缩放，并在游戏窗口移动/改变尺寸后刷新捕获。该行为及测试纳入 v0.2.1：宽/高不一致时用 min(sx, sy) 等比缩放 ROI，仍以客户区左上为原点；不做非等比拉伸，不搜索整个屏幕，不更改游戏 DPI 或输入。重尺寸后首帧暂停并重置 tracker 锁定状态，再重新确认，旧坐标继续冻结，直到可信定位恢复。用户可在设置中关闭自动等比缩放并使用显式客户区像素。

## 权限与分发约束

- 按依赖版本将 Python、Tk、PyTorch CUDA 版、Kornia、opencv-python、NumPy、PyInstaller、模型权重分别收集其 LICENSE/COPYING/NOTICE；NVIDIA CUDA runtime 组件的再分发许可需从实际 wheel 元数据、随附文本或适用 NVIDIA Redistributable Agreement 核实，未能确认的库不得打包发布。
- LoFTR checkpoint 来源、SHA、模型卡许可需在 Release 说明或 `NOTICES/Model.md` 中明确；许可文本和源链接随包提供。
- CC BY-NC 素素地图署名/修改说明与游戏素材权利声明原样保留；不添加未经授权的游戏录屏、用户视频或账号数据。
- 包含 GPU 权重的 ZIP 预期明显大于 v0.2.0 轻量包。确认 GitHub 单附件限制和实际文件大小，采用代理上传并验证 asset SHA 后才发布。
- 只有 Release API 明确报告 `draft=false`、tag `v0.2.1`、目标 commit 为本次最终 main 且附件摘要匹配，才标记发布完成。

## 验收

1. 纯净 Windows 用户目录无 Python/torch/kornia、显式无控制台，解压双击普通 LoFTR GUI 直接启动；不弹解释器或权重选择框，不启动 CMD 子进程。
2. 兼容 NVIDIA 驱动的 RTX 4060 Ti 环境中，LoFTR 单文件 EXE 离线载入内置模型成功；真实测试 checkpoint 输出非空可信结果，无网络请求。
3. 无 NVIDIA GPU/驱动的隔离环境显示可理解的 CPU/兼容性提示，可取消或明确进入 CPU 模式；不会错误宣传 GPU 实时能力。
4. 用户 20.31.57.08 长视频与旧两条自有录屏可用文件选择输入；基线与实验逐帧 A/B 记录接受率、最长拒绝间隔、时间/帧率、两路径共同接受时坐标差，正确区域和错误区域负例均纳入。失锁继续冻结，不以低门槛假阳性换接受率。
5. 客户区 1280×720、1600×900、1920×1080；窗口位置、宽度和高度分别改变后捕获坐标仍对齐，超小窗口明确暂停，地图覆盖 ROI 时明确暂停。试验模式 HUD 明确显示 CUDA 或 CPU，并报告处理耗时；CPU 和超出实时帧预算时显示实验提示。
6. 主项目全量测试通过；用户录像测试使用路径环境变量且不提交个人录像。
7. 解压后启动关闭、ZIP CRC、EXE 图标、无 console 子进程、checkpoint 与 Release SHA 都有命令输出证据。
8. GitHub v0.2.1 Release 只包含完整 LoFTR 包和 SHA256SUMS，不重复附普通版 EXE；旧 v0.2.0 保留且普通版可继续从该 release 下载。无 CUDA 设备的显式 CPU 选项和警告界面有独立启动测试。
