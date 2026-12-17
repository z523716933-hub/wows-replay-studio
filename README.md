# WoWS Replay Studio · 战舰世界个人回放复盘工具

本地运行的《战舰世界》回放分析工具：解析 `.wowsreplay`，在真实地形小地图上回放战局，生成单局/时段/多局总结与个人复盘（未配置 AI 时使用本地规则，也可接入多个兼容 OpenAI / Anthropic / Gemini 的 API）。

![screenshot](docs/screenshot.png)

## 功能

- **单局实况地图**
  - 使用每张地图真实世界边界 + 内置地形小地图（WoWSP / 游戏资源），按真实坐标与半径显示 A/B/C 占领点、占领进度、争夺状态与归属
  - 游戏原生舰种图标（DD/CA/BB/CV/SS）表示舰船，尖端指向船头；敌舰按回放 `visibilityFlags` 只在点亮时显示，失联后以偏白半透明图标标出最后位置，击沉后为偏黑不透明图标
  - 顶部 HUD：双方比分、A/B/C 占领状态、双方存活舰种图标与存活人数
  - 可拖动时间条、播放/倍速；主视角当前 HP、位置格、全程伤害、该时刻所有舰船状态
  - 游戏 `global.mo` 本地化舰船名（自动读取客户端 `preferences.xml` 语言）、1013 条舰船数据库（`ship_id → index/舰种/等级/国家/血量`）
- **总结与复盘**
  - AI 整局总结、AI 时段解读（基于整局总结，从主视角分析局势/行动/优缺点/可选更好行动），原理解读以金色条标在时间轴上并可重新生成
  - 结合参考库（wows-stats-box 2.1 数据集，342 局 / 3047 条玩家经历）的“历史相似局面统计”：按同图/时刻/位置/舰种/朝向查询未来 30/60/120 秒被点亮、发现新敌、受伤、阵亡、平均掉血概率（Wilson 区间）及走位与战术事实，作为 AI 与本地规则复盘的风险参考
  - 多局总结：回放库、批量解析、批量生成单局总结、个人风格/强弱项整体总结
  - 右侧可收纳 AI 对话抽屉：可引用当前对局、当前时段、个人整体总结进行问答
- **多 API 配置**：支持保存多个 OpenAI 兼容 / Anthropic / Gemini 配置并切换当前使用项（设置保存在本地 `studio/data/settings.json`，不随仓库分发）

## 快速开始

环境要求：Windows、Python 3.9+（仅使用标准库）。

1. 下载/克隆本仓库，保持 `studio/` 与 `bin/` 的相对位置不变（`studio/` 会调用 `../bin/replayshark.exe` 解密回放）。
2. 将 `.wowsreplay` 文件放到仓库根目录的 `replays` 位置或任意目录（可在页面「多局总结 → 回放扫描目录」或设置中指定；默认扫描 `studio/` 的上一级目录）。
3. 双击 `studio/start.bat`，或命令行运行：

```bat
cd /d studio
python -I -X utf8 server.py
```

浏览器会打开 `http://127.0.0.1:8765/`（可加 `--no-browser` 或 `--port 8766`）。

> 解析需要 `bin/replayshark.exe`（已随仓库附带，MIT 许可，见 `bin/replayshark-LICENSE.txt` 与 `bin/THIRD_PARTY_NOTICES.txt`）。舰船中文名与地图名优先读取本机游戏客户端 `bin\<build>\res\texts\<locale>\LC_MESSAGES\global.mo`；未安装游戏时会回退到内置数据库名称。
>
> 个人数据（`studio/data/battles/`、`index.json`、`profile.json`、`settings.json`、`tmp/`）已在 `.gitignore` 中排除，不会上传；运行时会自动创建。

更多细节见 [`studio/README.md`](studio/README.md)。

## 数据与致谢

- 地图地形小地图 / 世界边界 / 舰种图标：来自游戏客户端资源与 WoWSP 内置资源（`data/maps/`、`web/icons/`）
- 历史战术统计参考库：由 [wows-stats-box 2.1](https://github.com/Unfoxfoot/wows-stats-box/releases/tag/2.1) 数据集离线构建为 `studio/data/tactical_stats.sqlite`
- 回放解密：`replayshark`（Copyright 2026 Lander Brandt，MIT）
- 本项目为个人非官方工具，与 Wargaming / World of Warships 无关。
