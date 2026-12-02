# LoFTR 用户态安装器与 v0.2.1 发布设计

## 背景与目标

v0.2.0 LoFTR 试验 EXE 依赖用户自行安装的 Python、PyTorch、Kornia 和模型文件。跨设备启动时，依赖缺失会弹出 Python 解释器文件选择框，体验不完整。完整 CUDA PyTorch 环境在当前验证机仅 torch/lib 目录就约 3.75 GiB，依赖库、模型与应用素材会让单文件 EXE 无法进入 GitHub 单附件上限。

用户已确认改用双击安装脚本：安装器只在当前用户目录创建独立 Python 3.12 + PyTorch CUDA 12.6 + Kornia 环境；安装前显示预计下载体积并等用户明确确认；不需要管理员权限，不修改系统 PATH、注册表、全局 Python 或驱动；模型下载后校验官方 SHA-256；完成后运行独立 LoFTR 入口。v0.2.0 普通版保持原状。v0.2.1 包含普通轻量 EXE、LoFTR GUI 启动器、安装器脚本和相关许可/校验信息；本机深度学习运行库与 checkpoint 由安装器联网安装至用户目录，不打包在 GitHub Release。随 Release 的应用及地图数据仍须小于 2 GiB。

## 目标用户流程

1. 解压 v0.2.1 ZIP，双击 `Install-LoFTR.cmd`。
2. 窗口显示将使用的 Python 版本、PyTorch/CUDA/Kornia 版本、模型来源/哈希、预计下载量、安装目标目录，以及 GPU 驱动需要已预先安装。可选择默认官方 PyPI 源或输入兼容的 HTTPS PyPI 镜像 URL。只有用户确认继续后才联网下载。
3. 安装器在 `%LOCALAPPDATA%\AzurPromiliaNavigator-LoFTR\runtime` 创建 CPython 3.12.10 x64 完整 app-local ZIP（包含 Tcl/Tk）的私有运行时，安装 PyTorch CUDA 12.6 wheel、Kornia、应用依赖和 LoFTR outdoor 权重。不得调用管理员权限，不得更改系统级配置。
4. 每个下载完成即校验 wheel / checkpoint 哈希和预期版本；网络中断可安全重试。校验失败时停止启动并保留有明确说明的失败状态，不导入损坏模型。
5. 安装成功显示“启动 LoFTR 导航”按钮或明确提示用户双击随包 `AzurPromilia-LoFTR-Trial.exe`。后续启动器自动检测已安装的私有环境和权重，不弹文件选择框。
6. 启动时检查 CUDA 设备；不可用时提供“切换 CPU（速度较慢） / 取消”选项。HUD 显示 CUDA 或 CPU。CPU 模式降低推理频率，标注实验非实时。
7. 首发不提供自动卸载功能。README 显示 LoFTR 私有运行时的确切用户目录。失败可安全重试且不删除或复用普通模式资料库。

## 组件与数据边界

- **`Install-LoFTR.ps1`**：无管理员权限 PowerShell 安装器；收集安装源选择与安装确认、检查下载目标、从 Python.org 获取固定版本 CPython 3.12.10 x64 完整 app-local ZIP distribution（包含 Tk；固定 URL/SHA-256）、建立用户私有运行目录、调用该私有 Python 安装固定版本 wheel、验证来源和哈希、显示分阶段进度、失败时给出可重试提示。兼容的 HTTPS PyPI 镜像只用于普通 PyPI wheel；PyTorch CUDA wheel 与模型始终从固定官方源获取。
- **`Install-LoFTR.cmd`**：只作为双击入口，启动 PowerShell 安装器并保留可读错误信息；脚本本身不写入系统范围。
- **`loftr_launcher.pyw` / frozen launcher**：无控制台启动器仅连接已安装私有 Python 环境和本地模型；环境缺失时提示重跑安装器，不让用户浏览选择 pythonw.exe 或 checkpoint。
- **`dense_verify.py` / `sift_candidates.py` / `susu_tracker.py`**：沿用现有离线候选与验证逻辑；保守拒绝歧义，失锁冻结上一可信位置。
- **本机私有运行时**：仅 `%LOCALAPPDATA%\AzurPromiliaNavigator-LoFTR\runtime` 和同产品用户设置/权重目录；绝不复用、覆盖或删除 manga-env / 系统 Python。
- **普通模式**：继续使用当前普通 EXE 和 `%LOCALAPPDATA%\AzurPromiliaNavigator`；LoFTR 安装失败不影响它。

## 依赖、来源与许可基线

- Python：Python.org 官方 CPython `3.12.10` Windows x64 完整 app-local ZIP（32,399,361 bytes；包含 Tcl/Tk），URL `https://www.python.org/ftp/python/3.12.10/python-3.12.10-amd64.zip`，SHA-256 `8649692de846c56a7189d6dae5c322ab20deb1b5908b6f39426b62a36f39415d`；不执行全局安装，不探测或复用用户其他 Python/Conda 环境。
- PyTorch：`2.13.0+cu126` Windows wheel，使用 PyTorch 官方 CUDA 12.6 wheel index；必须固定 URL、文件 SHA 和官方许可。
- Kornia：`0.8.1`。
- OpenCV / NumPy：锁文件中使用已测的 Windows 兼容版本，不允许浮动到未经回归测试的 latest。
- LoFTR 权重：官方 Kornia `loftr_outdoor.ckpt`，来源 `https://huggingface.co/kornia/loftr/resolve/ccc5764ce31dc3f36622379a598f7bea239e2e44/loftr_outdoor.ckpt`，SHA-256 `21f5bec5968178e8bc8b7633441836fe5de4f47d861dd2cd7dc38e271b0479ec`；发布前按固定 blob/revision 核验，禁止安装器自动改用不同权重。
- 运行时还依赖操作系统已安装的兼容 NVIDIA GPU 驱动；安装器不会下载或更改显示驱动。
- 安装包随附依赖下载来源、校验摘要和已核实的 LICENSE/NOTICE；本地安装运行时仅供用户本人使用，不将本机 CUDA/Torch 二进制再分发到 GitHub。

## 安全与失败处理

- 使用前显示估算下载总量与所有下载源；需要显式同意后才下载安装。兼容的 HTTPS PyPI 镜像只可提供已锁定且 SHA-256 固定的普通 wheel，镜像配置绝不覆盖官方 CUDA 专用 PyTorch wheel 索引与固定 Hugging Face checkpoint 来源。
- 所有下载使用固定域名、固定版本和 SHA-256 清单；绝不执行任意模型/包脚本之外的项目代码，普通 PyPI wheel 依赖严格锁定哈希；仅允许官方 PyTorch wheel 的安装源。
- 将所有目标解析到固定应用私有目录。若产品目录、runtime 文件夹、wheel staging 或 checkpoint staging 位置是 junction/symlink，安装必须拒绝；所有下载写入应用目录内唯一 staging 子目录，校验通过后才原子替换。
- 网络超时、磁盘空间不足、哈希错误、Python wheel 不兼容、CUDA 初始化失败均需明确报错，保持普通路线规划可用。
- 不自动获取用户录屏、不读取用户路线用于安装，不上传日志、地图帧或个人数据。
- 本首发不提供卸载器或递归删除功能。README 展示私有运行时目录；本版不注册 Windows 卸载项，目录清理由用户自行管理；失败重试只复用通过 SHA 校验的缓存，不删除已有用户数据。

## 备选方式比较

1. **用户态安装器（本设计，推荐）**：下载依赖到用户目录，Release 小；用户需联网并等待大文件下载，但依赖用户可控、哈希可核验，无管理员权限。
2. **完整 CUDA 单文件/目录大包**：无安装步骤，但 CUDA 运行库及 torch 本身已超过 3.7 GiB 原始体积，超过 GitHub 2 GiB附件限制，而且权限与清单审核负担更大；不采用。
3. **只提供 LoFTR 程序源码**：需要用户自行安装与调试多个依赖，不能解决本次跨设备启动体验；不采用。

## 验收

1. 双击安装器时首先显示预计下载量、源、安装目标、版本和 NVIDIA 驱动需求；取消确认时不新建环境、不发生网络请求。
2. 普通 Windows 用户目录可以完成安装，无管理员权限、系统 PATH/注册表保持不变；普通 EXE 安装前后仍可启动。
3. 下载依赖和 checkpoint 后逐项校验锁定的 SHA-256；篡改 wheel/权重时安装失败，不启动模型。
4. 安装成功后 LoFTR 启动器直接启动，不再显示选择 torch/kornia Python 或模型文件的对话框。
5. RTX 4060 Ti + CUDA 12.6 执行真实 forward；无 NVIDIA GPU 环境可明确取消或选 CPU 并显示 CPU 提示。
6. GPU/CPU 实验启动和模型错误不会影响普通版的启动或用户数据。
7. 安装失败重试与卸载范围测试通过；卸载只触碰产品私有 runtime 路径。
8. 新录屏与旧录屏 A/B 测量可信覆盖、最长失锁、p95 耗时和共同接受位置差；仍保留冻结，不以假阳性换覆盖率。
9. v0.2.1 GitHub Release 仅附普通轻量 EXE、LoFTR 启动入口/安装器、应用资源、许可与 SHA 清单；不包含 Python/Torch/CUDA runtime 和模型权重。Release tag、commit 与服务器资产摘要在上传后逐一核验。
