# Azur Promilia Route Atlas · 蓝色星原探索地图手册

面向《蓝色星原：旅谣》玩家的 Windows 非官方路线规划工具。按资源类别查点，在地图上依次连线，把自由途经点、文字说明和参考图一起保存。地图可离线浏览，探索记录存放在本机。

**AI 制作提醒**　本项目使用生成式 AI 辅助编写程序、文档、应用图标和宣传片。宣传片采用原创演示地形、独立演示资料库和模拟位置，保留字幕但不含配音。

**维护说明**　平常主要修复 bug。欢迎提交复现步骤、软件版本和脱敏截图。新功能看维护者的兴趣和时间安排。

[项目主页](https://github.com/SunflowerYuuka/AzurPromilia-route-atlas)

## 在 Windows 上启动

**Windows x64 便携版**　从 [v0.2.0 发布页面](https://github.com/SunflowerYuuka/AzurPromilia-route-atlas/releases/tag/v0.2.0) 下载 `AzurPromilia-Route-Atlas-Windows-x64.zip`，解压后双击同名 EXE。首次启动需要几秒钟展开内置运行库。

从源码运行时，安装带 Tk 的 Python 3.11 或更高版本，在项目目录执行以下命令。

```powershell
python -m pip install -r requirements.txt
python app.py
```

需要无控制台启动时，可以双击 [Start.vbs](Start.vbs)。请确保它调用的 Python 环境已经安装上述依赖。

## 跑一条采集路线

1. 在首页选择区域，勾选一项或多项资源类别。点击地图标点或从列表加入路线。左键拖动平移，滚轮缩放。在「自由点连线」页点击桥头、岔路等位置可添加途经点。
2. 选好路线后可以整条标记已探索。确认前请核对路线，批量操作针对其中可识别的地图资源点，自由途经点只用于指路。
3. 开始导航后，半透明置顶窗口以可信定位为中心显示地图。采集完成时按 **F6** 完成当前目标。对于素素地图资源点，这一步同时写入本机已探索记录。经过一个点后仍由玩家决定何时完成。
4. 有附图的点可以按 **F10** 查看，方向键翻页，Esc 关闭。需要分享时，在规划器导出 ZIP。接收方导入后获得独立路线和新的采集进度。标准路线引用对应地图包的标识、版本和尺寸。

| 默认快捷键 | 操作 |
|---|---|
| F6 / F7 / F8 | 完成当前点 / 跳过 / 撤销上一步 |
| F9 / F10 | 切换鼠标交互 / 查看当前点参考图 |
| F11 | 隐藏或显示地图 |
| F12 / Ctrl+Shift+Q | 停止导航，返回规划界面 |

地图穿透、隐藏或正在看图时，仍可点击独立的「停止导航」按钮。路线连线表示访问顺序，请自行判断地形能否通行。

## 地图和定位范围

当前快照包含新芽山谷、弗利斯城邦、夏露露村和家园。8,425 个点位使用来自素素地图的图标，91 处保留原站上下箭头。箭头表达原站的位置提示。按图标查询和规划均可以离线操作。[数据来源及转换说明](assets/susu/NOTICE.md)

定位读取前台游戏客户区小地图的可见像素。可启用随窗口缩放取景，以 1920×1080 为参考；关闭时坐标按游戏客户区像素填写。切出游戏或定位失效时会暂停或冻结显示。新芽山谷沿岸通过了自有录屏回放核验，其余区域的实机精度仍需验证。录屏回放可以通过文件选择器选择自己有权使用的视频。开发者可用 `python -B -m unittest discover -s tests -v` 运行测试，录屏用例另需提供本地素材。

### 实验：SIFT 候选 + LoFTR 局部验证（v0.2.1）

从 [v0.2.1 发布页](https://github.com/SunflowerYuuka/AzurPromilia-route-atlas/releases/tag/v0.2.1) 下载并完整解压 `AzurPromilia-LoFTR-Installer-0.2.1.zip`。只用普通模式可直接双击 `AzurPromilia-Route-Atlas-Windows-x64.exe`，无需安装环境；要用 LoFTR，先双击 `Install-LoFTR.cmd`。安装器先显示固定下载源、约 2.56 GiB 的下载上限、用户专属安装目录和 NVIDIA 驱动前提，输入 `INSTALL` 才会开始下载。镜像地址提示处直接回车即使用官方源；也可以输入清华镜像 `https://pypi.tuna.tsinghua.edu.cn/simple/`。镜像只服务普通 PyPI wheels，不会改变 Python、PyTorch CUDA 或模型来源。安装器将 CPython 3.12.10 和锁定依赖装入 `%LOCALAPPDATA%\AzurPromiliaNavigator-LoFTR\runtime`，不需要管理员权限，不修改系统 PATH、注册表或其他 Python 环境。之后双击 `AzurPromilia-LoFTR-Trial.exe`。建议首次安装前在用户目录所在磁盘预留至少 10 GiB。安装失败可重新运行安装器；已校验的下载可以复用，旧构建不会自动删除，也不会替换普通版数据。当前不提供自动卸载器。

启动时会先在私有 Python 环境检查 Tk、CUDA 和真实 LoFTR 推理。CUDA 不可用时可以取消，或明确选择较慢且非实时的 CPU 实验模式；导航 HUD 会标明设备。应用不会下载模型或上传小地图画面。模型使用固定 SHA-256 `21f5bec5968178e8bc8b7633441836fe5de4f47d861dd2cd7dc38e271b0479ec`。[官方权重及许可](https://huggingface.co/kornia/loftr)。

仅在素素区域地图的常规定位无候选时启用。地形特征及湖岸结构提名几个可能位置，LoFTR 在原小地图上检查这些地图块；证据不够、两个相似位置无法区分时仍冻结。实验仍按北向小地图定位。`python tools/dense_replay.py 录像.mp4 --weights 权重.ckpt --device cuda` 可对同一批帧比较接受率、首定位、最长失锁和处理延时。接受率不是定位准确率。

## 隐私与分享

普通模式的路线、探索记录和主动添加的附图默认保存在 `%LOCALAPPDATA%\AzurPromiliaNavigator`；LoFTR 模式使用独立的 `%LOCALAPPDATA%\AzurPromiliaNavigator-LoFTR`。需要跨模式使用同一条路线时，请导出后再导入。导出 ZIP 包含所选路线的点位、说明和附图。公开分享前，请打开附图逐张检查 UID、聊天、角色名、桌面通知和水印，也请检查路线名称与说明。向维护者报告问题时，建议使用新建的演示路线和裁剪过的截图。

## 署名、素材许可与发布风险

- 地图资料来源为 **© 素素地图**。原站将其原创内容按 **CC BY-NC 4.0** 授权。本项目转换了点位坐标、合成了离线图标，并保留来源和说明。复制、再分发或录制涉及上述资料的内容时，请保留署名、原页和许可链接，标明修改。商业用途需要取得相应许可。[素素地图](https://lsxy.susudesu.com/) · [CC BY-NC 4.0](https://creativecommons.org/licenses/by-nc/4.0/deed.zh-hans) · [完整权利声明](assets/susu/NOTICE.md)
- 原站声明游戏图片、动画、音频及原文文本的版权属于**上海蛮啾网络科技有限公司**。游戏底图、图标、商标和游戏画面涉及独立权利。将整套素材随 GitHub 仓库或安装包公开分发，或在公开视频中展示这些素材前，应核实适用的游戏二创及分发授权。第三方素材保留各自许可。仓库维护者选定代码许可证时应明确其适用范围。
- 这是社区工具。游戏运营方的用户协议和第三方工具规则会影响实机使用，存在账号处罚风险。缺少运营方对实时悬浮导航的明确许可时，建议使用离线规划与回放。请以当前版本的游戏协议及运营方答复为准。[《蓝色星原：旅谣》用户协议](https://policy.manjuu.com/protocol/72561be40d72b3f5a1ebb2f78feb7254/game/user_agreement) · [官方公告入口](https://taptap.cn/app/593829/topic?type=official)
