# 蓝色星原探索地图手册 · Azur Promilia Route Atlas

《蓝色星原：旅谣》的非官方 Windows 路线规划工具。无需启动游戏，就能离线查资源、规划采集路线、记录探索进度，或把路线和参考图分享给朋友。

## 下载与快速上手

**[下载 1.0.1 正式版（Windows x64）](https://github.com/SunflowerYuuka/AzurPromilia-route-atlas/releases/download/v1.0.1/AzurPromilia-Route-Atlas-1.0.1-Stable.zip)**

[SHA-256 校验清单](https://github.com/SunflowerYuuka/AzurPromilia-route-atlas/releases/download/v1.0.1/AzurPromilia-Route-Atlas-1.0.1-Stable-SHA256SUMS.txt) · [发布说明](https://github.com/SunflowerYuuka/AzurPromilia-route-atlas/releases/tag/v1.0.1) · [新手教程](docs/tutorial.md)

1. 下载 ZIP，核对 SHA-256，再完整解压到新目录，不要直接在压缩包里启动。
2. 双击 `AzurPromilia-Route-Atlas-Windows-x64.exe` 启动普通模式，无需另装 Python 或显卡推理环境。
3. 在启动面板选择 **素素地图·地图规划器** 或 **自定义地图规划器**，就可以开始选点。

## 能做什么

- **查地图、排路线**：按资源类别找点，把采集点和自由途经点连起来，给难找的点加说明或附图。
- **分享路线、迁移进度**：路线用 ZIP，探索进度用 JSON，两个规划器都支持导入和导出。程序 ZIP 不是路线备份。
- **可选实机导航**：用游戏小地图辅助定位，不会替玩家移动；定位证据不足时，上一次可信位置不代表当前位置。

## 普通模式还是 LoFTR？

| 入口 | 适合什么场景 |
| --- | --- |
| **普通模式（推荐）** | 查图、规划路线、分享，或先试用导航。解压即可使用。 |
| **LoFTR 试验模式** | 想尝试另一种定位方法时再配置。按照 [LoFTR 安装教程](docs/tutorial.md#loftr) 配好环境后，启动 `AzurPromilia-LoFTR-Trial.exe`。 |

两种模式使用独立的本机资料库；换解压目录不会隔离旧数据。分享路线前请检查附图是否含 UID、角色名或聊天等信息。详见[新手教程](docs/tutorial.md)。

## 版本与反馈

**1.0.1** 调整了窗口背景和规划器顶栏，并修正路线 ZIP 的暂存方式。详细改动见 [CHANGELOG](CHANGELOG.md)；[v0.2.6.3 预发布测试版](https://github.com/SunflowerYuuka/AzurPromilia-route-atlas/releases/tag/v0.2.6.3)仅供历史查阅，1.0.0 仅本地打包，尚未发布。

真实 Windows 窗口的缩放显示，以及普通账户能否直接读取新导出的路线 ZIP，仍待实机确认。遇到问题请[提交 Issue](https://github.com/SunflowerYuuka/AzurPromilia-route-atlas/issues)，附上版本、运行模式、复现步骤，以及预期与实际结果。截图请先脱敏。

## 代码许可与素材边界

[MIT 许可证](LICENSE)仅适用于本项目有权授权的自有代码。© [素素地图](https://lsxy.susudesu.com/) 有权授权的站点内容适用 [CC BY-NC 4.0](https://creativecommons.org/licenses/by-nc/4.0/deed.zh-hans)，再分发须保留来源、署名、许可与修改说明，不得擅自商用。本项目未获游戏权利人对相关游戏素材的授权；来源标注不等于再分发许可。第三方依赖和模型另有各自条款，详见[素材声明](assets/susu/NOTICE.md)与[模型声明](assets/susu/loftr-checkpoint-NOTICE.md)。

<details>
<summary>从源码运行普通模式</summary>

使用带 Tk 的 Python 3.11 或更高版本，在项目根目录执行：

```powershell
python -m pip install -r requirements.txt
python app.py
```

已配置好依赖的 Windows 用户也可以双击 [Start.vbs](Start.vbs)。

</details>
