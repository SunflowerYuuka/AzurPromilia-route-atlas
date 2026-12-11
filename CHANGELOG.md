# 更新日志 / Changelog

## v0.2.6.3 · 公开预发布测试版 · 2026-12-11

> **素材来源说明：**本项目未获游戏权利人对相关游戏素材的授权；包内所用游戏底图、图像与文本标注为来源于《蓝色星原：旅谣》官方游戏资源。此标注仅说明来源，不构成许可、转授权或再分发许可。素素地图 NOTICE 所载 CC BY-NC 4.0 仅适用于其有权授权的站点内容，不取代游戏权利人对游戏素材的权利。该版本按用户指示公开测试；此记录不代表已取得授权。
>
> **Theme/source attribution:** The game assets included in this project are unlicensed for this project and are stated to originate from official game resources. This attribution is not a license or redistribution permission. The upstream Susu Map notice says CC BY-NC 4.0 applies only to content the site is authorized to license and does not sublicense game-owned materials. This version is published for testing at the user's direction; no license is claimed.

### 素材声明修正（本版重点）

- **包内素材声明与公开仓库对齐。** 上一版 `v0.2.6.2` 的 ZIP 内 `assets/susu/NOTICE.md` 与 `NOTICES/Susu-Map.md` 仍是旧文案，只写「游戏底图与游戏原文保留各自权利」，缺少明确的未授权说法。本版重新打包，两份副本均含「本项目未获游戏权利人授权……该标注只说明来源，不构成复制或再分发许可」。
- 素素地图有权授权的站点内容仍按其原声明适用 CC BY-NC 4.0，并需保留来源、署名、许可与免责说明；游戏图片、动画、音频及原文文本的权利仍属上海蛮啾网络科技有限公司，不在该 CC BY-NC 授权范围内。来源标注不是许可。
- 应用与诊断版本号改为 `0.2.6.3`；`error_log.VERSION` 仍为 `0.2.6`，那是错误日志文件格式版本，与应用版本无关。

### 功能与行为

- 本版**不包含**启动面板、双规划器探索数据操作、素素取景切换、多分辨率响应式布局等后续改动。这些仍处于设计/计划阶段，未获书面批准，未实现。
- 除素材声明、版本号与文档外，功能与 `v0.2.6.2` 相同：定位与导航、稀有奇波提醒、探索进度导入导出、诊断与报告导出的行为不变。

### 测试及限制

- 自动验证仍为无窗口测试；本轮执行的是定向 headless 套件，未启动打包后的 EXE。
- 4K、16:9、4:3 与超宽屏的手动 GUI 验收本轮**未执行**，不做已验证声明。实际游戏窗口校准与 Boss 场景实时重定位时序同样需要本机 GUI/游戏验收。

## v0.2.6.2 · 本地测试版 · 2026-12-10

> **素材来源说明：**本项目未获游戏权利人对相关游戏素材的授权；包内所用游戏底图、图像与文本标注为来源于《蓝色星原：旅谣》官方游戏资源。此标注仅说明来源，不构成许可、转授权或再分发许可。素素地图 NOTICE 所载 CC BY-NC 4.0 仅适用于其有权授权的站点内容，不取代游戏权利人对游戏素材的权利。该版本按用户指示提供公开测试；此记录不代表已取得授权。
>
> **Theme/source attribution:** The game assets included in this project are unlicensed for this project and are stated to originate from official game resources. This attribution is not a license or redistribution permission. The upstream Susu Map notice says CC BY-NC 4.0 applies only to content the site is authorized to license and does not sublicense game-owned materials. This version is published for testing at the user's direction; no license is claimed.

### 定位与导航

- Boss 圆形头像及外缘从小地图特征证据中排除；剩余地形继续参与 masked SIFT。模糊或地形不足时继续拒绝定位，不降低局部复核、独立帧确认或到达门槛。
- masked SIFT 无候选时，在同一取景代际内，以最近可信点及其记录比例为搜索范围，尝试有界亮度归一化匹配。锚点只限制搜索范围，不直接作为候选；候选仍须通过原有局部复核与第二帧确认。粗搜和不支持遮罩的 LoFTR 不回流使用未遮罩像素。
- 保留对开放金色弧线的拒绝规则。
- 粗搜候选和小地图覆盖干扰复核移出开发者模式；开启它们不会自动启用完整定位诊断。用户显式开启诊断后，可记录关键裁图和坐标，并可分别关闭。
- 移除独立前台兼容导航按钮，改为开始导航旁的取景切换；稀有奇波提醒开启时锁定路线与自由导航为前台兼容模式，不覆盖已保存的取景偏好。

### 稀有奇波提醒

- 默认提示音改为单次播放的内存双拍“叮—咚”；用户自定义 WAV 流程不变。
- 增加本地引导校准：选择游戏窗口，等待其处于前台，仅采集其客户区，再框选视野和图标。模板保存于本机；运行时继续校验窗口实例和前台条件。

### 探索进度

- 新增独立于路线 ZIP 的版本化 JSON 导出。
- 导入前预览；用户确认后只合并已知的新点位。未知/非法记录跳过，既有标记与路线不覆盖、不删除。
- 素素地图页增加独立的探索进度导入与导出操作。

### 测试及限制

- 构建白名单加入校准及探索交换模块；本地日志、诊断、客户端解包与社区快照不随包发布。
- 自动验证为无窗口测试。实际游戏窗口校准、4K/16:9/4:3 显示和 Boss 场景实时重定位时序仍需本机 GUI/游戏验收。
- 应用与诊断版本为 0.2.6.2；构建器版本对应该本地测试包。本地测试版不是正式授权声明。
