# 蓝色星原探索地图手册 · Azur Promilia Route Atlas

《蓝色星原：旅谣》的非官方 Windows 路线规划工具。在离线地图上查资源，把采集点和自由途经点连成路线，给难找的点附上参考图，再把路线分享给朋友。无需启动游戏也能规划。

**[下载 v0.2.3（Windows x64）](https://github.com/SunflowerYuuka/AzurPromilia-route-atlas/releases/download/v0.2.3/AzurPromilia-LoFTR-Installer-0.2.3.zip)** · **[新手教程：从选点到跑完第一条路线](docs/tutorial.md)** · [发布说明与 SHA-256 清单](https://github.com/SunflowerYuuka/AzurPromilia-route-atlas/releases/tag/v0.2.3)

## v0.2.4c 本地测试版（不属于 GitHub 正式发布）

完整解压到新目录后直接启动。选择素素区域地图并启动实机导航，默认启用「局部跟随」与后台重定位；选录屏示例地图或内部回放仍使用原有定位。使用游戏「锁定方向」小地图进行同路线比较。已锁定补帧与首次找位置不是一回事，冷启动需在后台建立索引。

排查时可从同一 PowerShell 会话设置 `$env:AZUR_FAST_TRACKING='0'` 恢复原定位流程；启动程序后再比较。换目录不隔离探索资料，若只做测速请先备份自己的 LocalAppData 资料或不更改路线、探索记录。

实机优先用 Windows Graphics Capture（WGC）从已确认的游戏窗口读取小地图；不可用时仍支持前台无遮挡时的屏幕裁剪。后台仅在窗口继续交付新帧时尝试定位，不自动推进目标；断帧或失锁时不要把冻结的圆点当作当前位置。合成窗口已用于验证捕获与回退，实机窗口化、无边框、独占全屏及最小化尚未验收；不保证后台有新帧或独占全屏能显示悬浮窗。

### 怎么试用、怎么反馈

1. 把 ZIP **完整解压到新目录**，不要覆盖旧版本。先双击 `AzurPromilia-Route-Atlas-Windows-x64.exe` 试普通版；已配置 LoFTR 私有环境的用户可试 `AzurPromilia-LoFTR-Trial.exe`。尚未配置时先阅读[安装教程](docs/tutorial.md#loftr)，普通版不需要安装。两个入口分别使用自己的本机探索资料，新解压目录不会隔离这些资料。
2. 先用窗口化或无边框模式，把游戏小地图设为「锁定方向」，选择对应素素区域启动实机导航。HUD 没有单独的取景源标识：Alt+Tab 后如果仍能随游戏的新画面更新位置，说明窗口取景仍在工作；若暂停或提示「无新帧」，仅凭这一点不能区分窗口断帧和只剩前台回退。回退只允许游戏在前台且小地图无遮挡。切回游戏后观察是否重新定位；**后台不自动推进目标**，冻结的圆点不是实时位置。
3. 反馈时写明 v0.2.4c、普通／LoFTR、Windows 版本、游戏显示模式与分辨率，以及切换前／后台／切回后的状态。区分「无新帧」「重复画面」「无候选」「复核失败」，并记下 HUD 给出的取景和定位耗时（如有）。截图请先脱敏。

此包未启用 Boss 整头像遮罩、蛋闪烁遮罩、多分辨率粗搜或 DXGI 显示器取景。已知实机原生布局仍可使用轻量白／金色遮罩；旧逐图标校准的 `icons` 会被忽略，有效的朝向校准仍可使用。

## 第一次用：选哪个入口？

**先完整解压 ZIP。** 同一个包里有两个入口，不必因为文件名里有 `LoFTR-Installer` 就安装深度学习环境。

| 你想做什么 | 解压后怎么启动 |
|---|---|
| 查地图、规划路线、分享，或试用普通导航 | **推荐先用普通模式**：双击 `AzurPromilia-Route-Atlas-Windows-x64.exe`。无需另装 Python，也不需要显卡推理环境。 |
| 普通导航在飞行或沿岸时经常失锁，想试试另一种定位方法 | 先双击 `Install-LoFTR.cmd`，确认下载后完成安装，再双击 `AzurPromilia-LoFTR-Trial.exe`。[安装步骤、镜像和故障排查](docs/tutorial.md#loftr) |

**v0.2.3 安装器**先检查已有环境。普通用户可以选 CPU 专用包或 CUDA 包，并看到下载进度；已有 AI／Conda 环境的用户可选「检查我已有的 Python 环境」。只检查你主动指定并信任的解释器，不向该环境安装、升级或卸载软件包。如果卡在最后的模型下载，可复用已校验的本地模型，或选择独立的 CVUT 模型站；不必重下已缓存的 torch。

**本机探索数据：**普通版的探索标记与路线保存在 `%LOCALAPPDATA%\AzurPromiliaNavigator`；LoFTR 试验版保存在 `%LOCALAPPDATA%\AzurPromiliaNavigator-LoFTR`。两个模式分开保存。同一 Windows 用户用新版解压到新文件夹后仍读取对应原数据，继续使用即可；不要删除旧的 LocalAppData 数据目录，也不要把程序 ZIP 当路线备份。

旧版本仍可从 [v0.2.0 发布页](https://github.com/SunflowerYuuka/AzurPromilia-route-atlas/releases/tag/v0.2.0) 下载。

## 路线怎么跑？

1. 首页选择区域和资源类别，选中搜索结果，点 **加入路线**。想绕过山壁或记下桥头，切到 **自由点连线**，在地图上点一个途经点。
2. 输入路线名称，点 **创建路线**。在规划器里调整点位顺序、补说明和附图；只做离线规划可以到此为止。
3. 点 **开始游戏导航**，切回游戏。采集后按 **F6** 完成当前点；按 **F12** 停止。规划器的 **导出 ZIP** 分享的是当前路线，不是程序安装包。

当前地图快照包含新芽山谷、弗利斯城邦、夏露露村和家园，共 8,425 个点位。91 处上下箭头保留了原站的高低提示，不表示一定有可通行的路。导航只读取游戏客户区的小地图画面；证据不足会冻结上一次可信位置，不会替玩家移动。LoFTR 是可选的补充验证，不保证提高所有区域的精度。

## 代码许可与素材边界

**[MIT 许可证](LICENSE)仅适用于本项目有权授权的自有代码。** 你可以修改、分发或商用这些代码，但须按 MIT 条款保留版权和许可声明。文档、地图数据、底图、图标、商标、宣传素材、模型权重和第三方依赖不在本次 MIT 授权范围内。复制代码与再分发带素材的完整安装包是两件事；后者还需分别遵守所含内容的许可。

- 路线、探索记录和附图保存在本机。普通模式与 LoFTR 模式的资料库独立，可用路线 ZIP 交换。**导出会包含附图**，公开前请检查 UID、角色名、聊天和通知。
- 地图资料来自 **© [素素地图](https://lsxy.susudesu.com/)**。原站原创内容（另有注明者除外）采用 [CC BY-NC 4.0](https://creativecommons.org/licenses/by-nc/4.0/deed.zh-hans)。本项目转换了点位坐标并整理了离线图标；再分发须保留来源、署名、许可及修改说明，不得擅自商用。详见[地图来源与完整声明](assets/susu/NOTICE.md)。
- 原站标明游戏图片、动画、音频及原文文本版权属于**上海蛮啾网络科技有限公司**。第三方依赖及[模型权重](assets/susu/loftr-checkpoint-NOTICE.md)另有各自条款；能下载不等于有权再次分发。请遵守[游戏用户协议](https://policy.manjuu.com/protocol/72561be40d72b3f5a1ebb2f78feb7254/game/user_agreement)。不确定是否允许实时悬浮导航时，可只做离线规划或录屏回放。

## 从源码运行普通模式

使用带 Tk 的 Python 3.11 或更高版本，在项目根目录执行：

```powershell
python -m pip install -r requirements.txt
python app.py
```

已配置好依赖的 Windows 用户也可双击 [Start.vbs](Start.vbs) 无控制台启动。开发者可用 `python -B -m unittest discover -s tests -v` 运行测试；真实模型和录屏用例需要另行配置本地素材。

**维护与反馈：**本项目主要修复 bug。提交 [Issue](https://github.com/SunflowerYuuka/AzurPromilia-route-atlas/issues) 时，请说明版本、普通或 LoFTR 模式、复现步骤，以及预期和实际结果；截图请先脱敏。程序、文档、应用图标和宣传片使用生成式 AI 辅助制作；宣传片使用演示资料库与模拟位置，不是定位精度证明。
