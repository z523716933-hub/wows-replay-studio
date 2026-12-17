# WoWS Replay Studio · 个人复盘工具

一个本地运行的《战舰世界》回放分析与个人复盘工具。前端选择本地网页（HTML/JS/CSS + Python 标准库本地服务），不需要安装 Node，也不需要额外 Python 依赖；比打包 exe 更轻量、更容易修改。

## 启动

双击 `start.bat`，或在命令行运行：

```bat
cd /d "D:\Steam\steamapps\common\World of Warships\replays\studio"
python -I -X utf8 server.py
```

浏览器会自动打开 `http://127.0.0.1:8765/`。命令行可加 `--no-browser` 不自动打开，或 `--port 8766` 改端口。

## 功能

### 1. 单局分析

左侧选择回放（未解析的点击会自动解析）。右侧有两个分页：

- **当前地图实况**
  - 可拖动的时间条 / 播放 / 倍速，按回放时钟显示任意时刻的战场地图。
  - 支持**地图底图**：内置从 WoWSP 提取的 53 张完整地形小地图（`data/maps/wowsp/`）及每张图的世界边界（`data/maps/map_meta.json`），实况地图按真实地图边界换算舰船位置，地图名来自游戏 `global.mo` 的 `IDS_SPACES/<地图键>`（如 `45_Zigzag` = 群岛之环、`40_Okinawa` = 巨舰之殇、`53_Shoreside` = 北方水域）。内置库没有的地图仍可用“查询收录地图底图”按设置中的图源模板下载并缓存到 `data/maps/`（默认图源 `https://wows.shinoaki.com/static/space_map/{map_key}/minimap.png`）。
  - 地图用游戏本身的舰种图标（DD/CA/BB/CV/SS，来自 `web/icons/`）表示舰船：图标形状区分舰种，尖端指向船头方向（按回放 yaw 换算），并按你/我方/敌方/阵亡着色；右侧显示主视角当前 HP、位置格、全程伤害、该时刻所有舰船 HP/位置/存活状态。
  - **敌舰可见性**：解析回放 `visibilityFlags`（EntityProperty 35）时间线。敌舰在首次被点亮前不显示；被点亮时显示实际位置；点亮消失后停留在最后被点亮的位置，以偏白半透明图标表示“失联”（不再画圆框）；被击沉的显示为偏黑不透明图标。右侧状态表中未发现/失联的敌舰位置分别显示“未发现”/“格号（失联）”。
  - **占领点、比分与存活 HUD**：解析回放 `InteractiveZone`（EntityCreate spec 14）的坐标/半径/控制点编号（A/B/C），以及 `PropertyUpdate`/`EntityProperty` 的占领进度、入侵方、争夺状态、归属队伍和 `BattleLogic` 的 `teamsScore` 比分。地图上按真实世界坐标与半径绘制占领圈（归属着色、占领进度弧、争夺中虚线环和状态文字）；地图上方 HUD 显示双方比分、A/B/C 占领状态菱形与双方每艘船的舰种图标及“存活 x/总数”（阵亡图标变暗为沉没图标）。
  - **AI 时段解读**：先拖动时间条确定时刻，再选择解读区间（默认当前时间前后约 45 秒），点击“解读当前时段”。
    - 如果还没有整局总结，会先自动生成整局总结，再生成时段解读（整局总结作为上下文）。
    - 时段解读不是数据罗列，而是以整局总结为基础、从主视角出发分析：这个时段处于什么局面、我做了什么、哪里做得好/不好、还有哪些可选或更好的行动。
    - 时段解读会保存并显示在时间轴上（金色高亮条），可点击定位、重新生成（二次确认）或删除。
- **战斗结束总结**
  - 显示双方结算表、击杀时间线（点击可跳到实况对应时间）。
  - AI 整局总结；有内容时按钮变为“重新生成 AI 解读”，重新生成需要确认。

### 2. 多局总结

- 上半部分为 **Replay 收录页**：扫描工作区里的 `.wowsreplay`，支持单选/多选/全选。
  - “收录并解析所选”：解析所选回放并缓存。
  - “生成所选单局总结”：为所选出战回放生成并保存单局总结（若已存在则复用，不重复生成）。
  - “生成整体总结”：把所选的已解析回放（未选则用全部已解析）汇总成个人风格/特点/水平总结。
  - 单局总结会被单局分析直接读取，无需重新生成。
- 下半部分为 **个人总结**：统计卡片（场次、胜率、场均伤害、场均击杀、存活率）、按舰船统计表，以及整体 AI 总结文本。

### 3. 右侧 AI 对话窗口

- 右侧可收纳/展开的对话抽屉（点击边缘 💬 按钮）。
- 可读取当前引用对局的整局总结、已保存的时段解读、个人整体总结与统计数据。
- 在单局分析页可点击“引用当前对局”或“引用当前时段”，让 AI 针对某一局或某一时间段的总结来交流。

## AI 配置（支持多个 API / 模型）

点击右上角“设置”，可以保存**多个 API 配置**并随时切换当前使用哪一个：

- 左侧列表管理配置，支持“新增”“删除”“设为当前使用”；
- 每个配置包含：显示名称、接口类型（OpenAI 兼容 / Anthropic / Google Gemini）、API Base、API Key、模型；
- 提供 DeepSeek / OpenAI / Claude / Gemini / Ollama 快速预设按钮，模型输入框带建议列表也可自由输入；
- “测试连接”可验证当前编辑的配置是否可用；
- 设置还包含：回放扫描目录、远程地图图片源 URL 模板（仅内置地图库没有的地图使用）、`global.mo` 路径（留空自动查找最新游戏 build，同时用于舰船名和地图名）。

兼容 DeepSeek、OpenAI、OpenAI 兼容中转、Anthropic Claude、Google Gemini、本地 Ollama 等接口。也支持环境变量 `OPENAI_API_KEY` / `OPENAI_BASE_URL` / `OPENAI_MODEL` 作为旧配置迁移来源。

**未配置 AI 时软件仍然可用**：会使用本地规则生成分析式复盘、时段点评和个人总结，并在文本里标明“本地规则”。配置 AI 后重新生成即可切换为 AI 解读（已有本地总结可以选择“重新生成”覆盖）。

## 回放解析说明

- 使用仓库自带的 `../bin/replayshark.exe decrypt` 解密（不需要匹配版本的客户端数据），再按原始包流解析：
  - 开局 roster 包中的 `player_states`（玩家、entity、血量、队伍）；
  - `Position` / `PlayerOrientation` 包（逐秒位置、朝向）；
  - `EntityProperty` 中载具的 `health` 属性和 `ShipDestroyed`（Method 83）事件；
  - 末尾 `BattleResults` 包（伤害、击杀、经验、存活、潜在伤害等完整结算）。
- 已在 15.7.0 / 15.10.0 / 15.11.0 回放上验证。不同版本结算数组长度不同，解析器按长度与版本布局兼容；更老的版本可能需要补充字段映射。
- **舰船命名**：游戏本体里舰船名在 `bin\<build>\res\texts\<locale>\LC_MESSAGES\global.mo`，键为 `IDS_<ship_index>` / `IDS_<ship_index>_FULL`（例如 `IDS_PJSB730`：`zh_sg` = 远笠、`zh` = 鳝）。程序会读取游戏根目录 `preferences.xml` 里的 `<locale>`（本机为 `zh_sg`）优先使用对应语言文件，再回退 `zh_sg` / `zh` / `zh_cn` / `zh_tw`；同时仍优先使用 `设计.txt` 提取的 `data/design_names.json` 覆盖层。`data/ships_min.json`（1013 条）保存 `ship_id -> index/mo_key/舰种/等级/国家/血量` 映射：主体来自游戏数据缓存（WoWSP encyclopedia 1007 条，`ship_index` 可从图标的 URL 得到），15.9–15.11 新增船（如 `3529455312` 远笠、`3539940816` 故土/Rodina、`3247355152` 远征者、`3332356080` 大黄蜂B、`3331274160` 维多利亚B、`4276041488` 毛里茨亲王）通过 `replayshark -g <游戏目录> query players --json <回放>`（读取游戏构建的 idx/GameParams 数据，输出 `ship_id ↔ ship_index`）补全。若将来再遇到数据库里没有的新船，解析器也会自动调用同一命令取得 `ship_index` 并用 `global.mo` 补出名称/舰种。
- **地图底图与坐标**：内置 WoWSP 小地图与 `minimaps.json` 边界（`data/maps/map_meta.json`），世界坐标按每张图各自的 `[minX,maxX]/[minZ,maxZ]` 线性映射，`v = 1 - (z-minZ)/(maxZ-minZ)`；10×10 格网与游戏一致（列 1–10、行 A–J）。地图显示名优先读取 `global.mo` 的 `IDS_SPACES/<MAPKEY>`。多局总结页可一键“收录已解析地图底图”。
- **主视角位置修正**：部分版本回放中，录像玩家自身没有 `Position` 包，`PlayerOrientation` 里还会混入绑定物体（x≈3e-5）的占位坐标；解析器现在过滤近零占位坐标，并且只有在本舰实体没有任何有效轨迹时才回退到 avatar_id（entity-1），避免自身位置在开局阶段落在 (0,0) 或跳到飞机坐标。
- **战术统计与历史相似局面（参考 wows-stats-box 2.1）**：`tactical_stats.py` 查询 `data/tactical_stats.sqlite`（由 wows-stats-box 2.1 的 342 局/3047 条玩家经历离线构建的紧凑索引）：按同地图、同时刻 ±60 秒、3km 内、同舰种、同朝向 ±45°（含南北镜像、样本不足时自动放宽朝向/舰种/半径）统计未来 30/60/120 秒的「被点亮/发现新敌/受到伤害/阵亡/平均掉血」概率与 Wilson 置信区间。单局总结和时段解读的 AI 提示词与本地规则摘要都会加入「走位与战术事实」（位置格轨迹、最近敌舰距离、最大掉血、阵亡坐标）和「历史相似局面统计」作为判断走位风险的参考。
- 时间轴为回放时钟（包含开局准备时间，约比实际战斗时间长 40 秒左右），与包内事件时间一致。

## 数据保存位置

- `data/battles/<id>.json`：解析后的单局数据、整局总结、时段解读；
- `data/index.json`：已解析回放索引；
- `data/profile.json`：整体个人总结；
- `data/settings.json`：AI 与扫描目录设置；
- `data/ships_min.json`：舰船名称映射；
- `data/maps/map_meta.json`：各地图世界边界与名称兜底；`data/maps/wowsp/`：内置地形小地图；
- `data/tactical_stats.sqlite`：历史战术统计查询索引（来源 wows-stats-box 2.1 数据集）；
- `web/icons/`：游戏舰种图标（DD/CA/BB/CV/SS）。

## 注意

- 回放协议的视野限制仍然存在：未解析点亮/隐蔽状态时，地图显示的是回放中记录到的全部舰船位置；如果后续需要严格做战争迷雾，可以继续扩展 `EntityProperty.visibilityFlags` 解析。
- AI 输出仅基于结构化的结算、血量、位置、击杀和已保存总结，不读取游戏内存，也不会修改游戏。
