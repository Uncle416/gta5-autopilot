# GTA5 AutoPilot 技术说明

第一次来？先看[项目介绍](../README.zh-CN.md)。

**[AI 开发交接](HANDOFF.md)** · [自动测试与长跑](AUTOTEST.md) · [视觉采集与评测](VISION.md)

[English](TECHNICAL.md) | 简体中文

GTA V Enhanced 多途经点导航原型，正在向「LLM 导航 Agent」推进：用户用自然语言说要去哪、怎么改行程，外部 Agent 解析成经过校验的地点序列，通过 TCP 交给 mod，由游戏原生 NPC AI 依次开过去，并对各种失败给出明确反馈。

## 实测结果

### 真游戏里的长跑

说一次“跑全图”并确认，车就一站接一站地开，没去过的地方优先。助手自己续站，遇到麻烦自己处理。下面是 2026-12-25 五次超过 45 分钟的驾驶：

| 开始 | 时长、里程 | 到站 | 路上的麻烦 |
| --- | --- | --- | --- |
| 13:14 | 57 分钟，18.9 km | 10 | 排队时误报卡住 1 次，已修 |
| 14:21 | 89 分钟，31.5 km | 17 | 无 |
| 16:02 | 199 分钟，109.7 km | 19 | 兜圈 30 多分钟，手动跳过；之后加了自动识别 |
| 22:23 | 66 分钟，44.2 km | 14 | 在山上窄路被堵死，自动救援成功 |
| 23:37 | 93 分钟，54.0 km | 18 | 又兜圈，约 2.5 分钟后自动识别并跳过 |

这几次长跑时插件让人和车无敌。从 2.0 版起默认关闭，把 `GTA5AutoPilot.ini` 里的 `Protection` 改成 true 才会打开。方向盘由游戏自己的司机控制，不是本项目实现的驾驶算法。

### 卡住和兜圈怎么处理

- **卡住：** 等红灯和排队不算。重试无效后，把车挪回路上、修好，再去下一站。
- **兜圈：** 去同一站的路上，第 4 次同方向经过同一处就算。查到的一个原因在插件：绕远路时每 6 秒重发一次指令，司机跟着重新选路。修好后又兜过一次，所以这不是全部原因。
- **新办法，还没在游戏里见到效果：** 兜圈后，插件沿紫色导航线每次领司机开约 350 米。这样还不行，才跳过随机站；你点名的站只提醒。

### 由游戏判分的看图评测

开车时助手可以每 20 秒存一张画面，同时记下游戏自己知道的事实：周围的车和人在哪，本车是不是在等红灯。这样不用人工标注就有标准答案，实测定不下来的不出题。

1. **第一批 88 张：** 模型常把别的车道的车当成前车。在问题里讲清车道后，这一题从 70% 升到 83%。
2. **第二批 120 张新图**，城里城外、亮暗各半：城外和暗处没有更难，真正的弱点是把距离看近了。
3. **第三批 120 张新图：** 改了问法，比较三个模型，都不开思考：

| 得分（永远答同一个答案是 50%） | qwen3-vl-plus | qwen3.7-plus | qwen4-max |
| --- | --- | --- | --- |
| 30 米内有没有前车 | 78% | 98% | **97%** |
| 是不是在等红灯 | 90% | 86% | 89% |
| 20 米内有没有行人 | 96% | 84% | **97%** |
| 有前车时判断远近 | 22/55 | 43/53 | **45/51** |
| 每张图耗时中位数 | 1.1 秒 | 1.8 秒 | 1.6 秒 |

助手现在用 qwen4-max。前车这题的提升远超偶然，两个大模型之间的差别则没有把握。图只来自几次驾驶，考的又是选择题，不能直接推到自由描述。详见[视觉评测](VISION.md)。

## Windows 安装与现状

在故事模式关闭失焦暂停，安装下方构建的插件后，双击 **Start-Navigation.cmd** 或在仓库根目录运行 `python -m agent.windows`。首次使用可以跳过两个密钥进入离线模式。配置模型后会运行可能计费的路线自检。手动输入的密钥仅用于本次会话。千问的密钥只问一次，看图共用；千问不认时可当场重填。助手断线后会自动重连。

在两个路边停车点分别执行 `python tools/smoke_test.py capture A` 和 `python tools/smoke_test.py capture B`，然后重启助手。采点和日志只保存在本机。未采集时可先测试「状态」。

用安装包时不用终端：游戏文件夹里有 `GTA5AutoPilot`（自带 Python 和助手），插件在进入游戏约 2 秒后在后台启动 `python -m agent.background`，密钥由助手自己从 `scripts/GTA5AutoPilot.ini` 读，不出现在命令行和日志里。插件握着助手的标准输入，游戏退出、崩溃或重载脚本时管道断开，助手随之退出。手动启动的助手（比如 `Start-Vision.cmd`）会接替后台这一个。ini 里 `Vision = true` 且填了千问密钥时，后台助手也能看图，缩放和存成 JPEG 用 Windows 自带的 GDI+（`agent/screen.py`），不需要 numpy 和 OpenCV。日志在 `%LOCALAPPDATA%\GTA5AutoPilot\logs`，留最近 30 次。

## 当前完成范围

| 能力 | 实现 | 验证情况 |
| --- | --- | --- |
| TCP v2 和多站驾驶 | C# 插件、Python 助手 | Windows 增强版实测了状态回执、心跳、无效指令拒绝、两站驾驶及中途停车 4 秒后自动继续 |
| Num6 聊天浮窗 | 中文输入、追问、确认、自动收起 | 离线模式实测了 A 点到 B 点，最终停车并清空队列 |
| 外部模型 | DeepSeek、百炼 Qwen | 两家均曾通过启动自检。增强版中使用 DeepSeek 和 Num6 实测了途中追加、改道和单独调速 |
| 四档风格与红灯计时 | 热键、模型工具和离线短语 | 实测舒适档与运动档切换，单独调速保留路线，红灯后恢复行驶 |
| 自然语言理解准确率 | 有评测集（60 条） | 2026-12-01 实测：DeepSeek（`deepseek-flash`）59/60，中位延迟 0.96 秒；Qwen（`qwen-plus`）54/60，中位延迟 0.56 秒，8 次未给出合格工具调用而降级；无模型的关键词模式 22/60。原始结果在 `eval_results/`。两家共同失败的 new-13 是程序的歧义检查过严，已修复，待重跑评测确认 |
| 地点库 `agent/places.json`（81 个地点） | 有 | 81 个都由车开到过，并看图或在游戏里核对，见 [docs/PLACES.md](PLACES.md) |
| 嵌入式 NLU（LlamaSharp + GGUF） | 无 | 已删除，由 `agent/` 取代 |
| `nlu_sidecar/`（旧的外部 NLU） | 有 | 将由 `agent/` 取代；已知 `extract_yes_no` 子串误判问题未修 |
| 全图随机跑 | C# 插件、Python 助手 | 实机已开出城，到过地图最北端。截至 12 月 25 日去过 155 个 500 米方格，还没跑遍全图 |
| “在前面停一下” | C# 插件、Python 助手 | 靠边停下，行程保留，说“继续”再走。12 月 26 日在真游戏里成功过，城里路沿和采石场土路都试过；路旁停满车的情况还没遇到 |
| 穿过放下的栏杆 | C# 插件 | 游戏的司机有时会在栏杆前一直等。停满 6 秒后，插件让车慢慢开过去；军事基地、监狱和铁路道口除外。规则测试通过，还没在游戏里触发过 |
| 自动测试 | Python、C# | 2026-12-26：308 项 Python 测试和 C# 驾驶规则测试通过，不需要游戏和密钥 |
| 卡住后的分阶段脱困 | C# 插件、Python 助手 | 挪回路上在实机有效。倒车还不够好：12 月 26 日顶住矮柱时只退了约 2 米，又开回去顶住，靠人接管。已改成退 3.5 米，还没实测。规则：红灯和终点 40 米内不触发早期脱困。正前方紧跟着有司机的停驶车辆时视为排队，最多多等 120 秒。原地约 12 秒（刚等过红灯是 20 秒）重发驾驶任务，再过 12 秒检查车头障碍、周围人车和后方空间，条件允许时以最高 2 m/s 退 3.5 米，否则只重发任务。90 秒（排队时 180 秒，队伍散了重新计）仍卡住则沿用原重试流程。 |

旧的 [PLAN.md](../PLAN.md) 和 [phase1_status.md](../phase1_rule_based/phase1_status.md) 只作历史参考，与本页冲突时以本页和当前源码为准。

## 架构

```text
用户（终端里说话）
  → agent/  外部 Python 进程，与游戏在同一台 Windows 上
       固定说法（停下 / 取消 / 继续 / 跳过 / 重试 / 到哪了）本地精确匹配，不经过模型
       其余交给云端 LLM（DeepSeek / Qwen，OpenAI 兼容接口，两家顺序回退）
       导航模型可按需调用 inspect_scene。路线只给地点 id，坐标由程序查询
       任何路线改动先复述、等用户确认
  → TCP 127.0.0.1:21556（协议 v2，每行一个 JSON）
  → C# mod：只做确定性执行，在游戏脚本线程里改队列、下发驾驶任务、上报事件
  → GTA V 原生 AI 驾驶（TASK_VEHICLE_DRIVE_TO_COORD_LONGRANGE）
  → 事件 / 心跳回到 Agent，Agent 转述并决定下一步（自动继续、追问、重试或停下）
```

- 底层驾驶是游戏 NPC AI，不是本项目实现的驾驶算法；地点序列不等于道路路径规划。
- 可选的[视觉模式](VISION.md)只在需要时让视觉模型描述游戏窗口，可建议驾驶档位（需确认），不控制方向，也不定位目标。项目不宣称 VLA / 端到端视觉导航。
- 三层状态必须分开：socket 写入成功 ≠ 收到 `ack` ≠ 收到 `arrived` 事件。
- API key 只从环境变量读取（`DEEPSEEK_API_KEY`、`DASHSCOPE_API_KEY`），不要写进代码或提交。

各种失败（未知地点、多义地点、改口、模型超时、断线、无回执、卡住、下车等）的具体处理见 [docs/AGENT.md](AGENT.md) 的对照表。

## 快速开始

文字导航可用 Python 3.9+。视觉模式的额外依赖见[视觉说明](VISION.md)。

```bash
# 测试（不需要游戏，不需要 key）
python -m unittest discover -s tests -v          # 协议、Agent 与启动器测试

# 量一下真实模型的理解准确率（不需要游戏）
export DEEPSEEK_API_KEY=...
export DASHSCOPE_API_KEY=...
python -m agent.eval --provider deepseek --out eval-deepseek.jsonl
python -m agent.eval --provider qwen --out eval-qwen.jsonl
python -m agent.eval --cases agent/evalset.en.jsonl              # 同样的 60 句，英文版

# 对模拟游戏端聊天
python tools/mock_game.py --port 21777 --speedup 20             # 终端 A
python -m agent.cli --port 21777 --allow-unverified             # 终端 B

# 真游戏（Windows，mod 已加载）
python tools/smoke_test.py state                 # 先确认协议打通，完整步骤见 docs/WINDOWS_SMOKE_TEST.md
python -m agent.capture --list                   # 哪些地点还没实测坐标
python -m agent.capture casino                   # 把车停到该地点路边后执行
python -m agent.cli
```

## 仓库结构

| 路径 | 内容 |
| --- | --- |
| `phase1_rule_based/GTA5AutoPilot/` | C# mod（SHVDN v3）。本轮改了 `Networking/TcpCommandServer.cs`、`EntryPoint.cs`、`WaypointManager.cs`、`Configuration.cs` |
| `agent/` | 外部导航 Agent：地点库、LLM 客户端、意图解析、对话与执行、终端、采点、评测 |
| `tools/` | 协议客户端 `gta_client.py`、Windows 打通脚本 `smoke_test.py`、模拟游戏端 `mock_game.py`；运行日志写到 `tools/logs/`（已忽略） |
| `tests/` | 协议与 Agent 的单元 / 集成测试 |
| `autotest/` | 独立的[自动测试 Agent](AUTOTEST.md)：在模拟游戏里替人输入、确认并判定结果；看图评测是 `python -m autotest.sight` |
| `docs/` | `PROTOCOL.md` 协议约定、`AGENT.md` Agent 行为、`WINDOWS_SMOKE_TEST.md` Windows 验收表 |
| `nlu_sidecar/` | 旧外部 NLU，待 `agent/` 实测后移除 |

## 其他待办

优先级见[交接文档](HANDOFF.md)。每步留下可复现的记录（日期、commit、版本、输入、预期、实际、日志位置、通过 / 失败 / 未测）。

1. **Mac，无需游戏**：重跑 `agent.eval` 确认 new-13 已修复；针对 Qwen 的失败用例（工具调用格式不稳、该追问时自行选点、改行程时丢站）调提示词。
2. **驾驶验证**：在相同路线上对比四档速度、变道和等灯行为，复测 40 米范围内的静止计时。
3. **Windows**：按 [验收表](WINDOWS_SMOKE_TEST.md) 在本机验证。仅分享脱敏结果，保留原始日志在本机。
4. 模拟游戏端改为回放真实日志，让开发测试贴近真实行为。
5. 在游戏里复测倒车脱困和穿过栏杆；`nlu_sidecar/` 下线。

已知未处理：

- Agent 持锁等回执时，“停下”最多可能延迟 3 秒。
- 队列里有地图选点（无 id 的站）时只能追加或整体替换，不能重排。
- **断线恢复（2026-12-24）**：CLI 和 Windows 助手只启动一个重连循环，状态探测失败先关闭连接，重连后核对行程并在 Windows 重新注册 Num6。断线前未确认的方案和旧连接的自动继续定时器失效。若在中途站断线，请查询状态后手动说「继续」。

## 两台电脑如何交接

本页是共享的状态入口，不依赖聊天历史。

- Mac：整理需求、写代码与文档、跑不需要游戏的测试和评测，提交并推送。
- Windows：先保护本机未提交的工作，再拉取；按验收表实测，把脱敏结果和修复提交推送，并更新本页的完成范围与下一步。
- 不要提交 API key、Codex / Claude 配置、登录凭据或本地缓存。

### 2026-12-24 Windows 交接

79 项 Python 测试和 C# 驾驶规则测试通过。新增地点初测未见明显问题，30 个参考位置尚未逐点验证。C# Release 构建通过，4 个警告。运行 tests/DrivingRulesTest.cs 时与 Configuration.cs、DrivingRules.cs、PullOver.cs 和 Greetings.cs 一起编译。A、B 为可选的本机采点，未采点时自检使用赌场与天文台，不会发车。

### 2026-12-01 历史交接

- 日期：2026-12-01（Mac 端，Claude 协助）。
- 本轮：用真实模型跑完理解评测（DeepSeek 59/60，Qwen 54/60），结果存入 `eval_results/`；修复 new-13：用户用修饰词限定泛称时（如「机场那家改车王」），歧义检查不再强行改成追问，新增 2 个测试；CLI 重复显示「你>」的问题已修；用故障注入发现重连时的连接泄漏，记入已知未处理。
- 验证：53 个 Python 测试通过；关键词模式基线仍为 22/60。new-13 修复后未用真实模型重跑。C# 未编译、未进游戏；坐标未实测。
- 下一步：见上方“下一步”第 1、3 项。

#### 更早的交接

- 2026-11-17：TCP 协议 v2 与对应的 C# 改动；外部导航 Agent、地点库、60 条评测集；README 重写为当前状态。51 个测试通过；未调用真实模型。

- 2026-10-22：只更新 README，明确职责、状态、目标与验收步骤；未构建、未运行。

---

## 现有操作参考

以下保留原项目使用入口，不代表每一项已完成端到端验证。驾驶风格只是传给原生 AI 的配置，不保证交通行为。

## 环境要求

- **GTA V Enhanced** (Epic Games) v1.0.1158.16
- [Script Hook V](https://www.dev-c.com/gtav/scripthookv/) (Enhanced 版)
- [Script Hook V .NET Enhanced v3](https://github.com/Chiheb-Bacha/ScriptHookVDotNetEnhanced/releases)

> Steam Enhanced 版理论兼容，未测试。Legacy 版未测试。**不支持 FiveM / GTA Online。**

## 安装

安装与游戏版本兼容的两套 Script Hook，在 phase1_rule_based/deps 下放置 ScriptHookVDotNet3.dll。按文末步骤编译并在游戏退出后将 GTA5AutoPilot.dll 和 Newtonsoft.Json.dll 放入游戏的 scripts 目录。Num6 通过外部助手通信，无需 GGUF 模型。

## 键位

| 按键 | 功能 |
|------|------|
| **Num0** | 开关自动驾驶 |
| **Num1** | 继续到下一站 |
| **Num2** | 停止导航 |
| **Num3** | 按住显示途经队列 |
| **Num4** | 驾驶风格 -（更怂） |
| **Num5** | 驾驶风格 +（更猛） |
| **Num6** | 打开对话窗口 |
| **小数点 (.)** | 紧急停止 |

## 使用流程

### 添加途经点
1. 打开地图 → 左键点位置 → **Enter 确认** → 关闭地图
2. 标记自动加入队列，小地图 GPS 自动更新
3. 重复以上步骤添加更多途经点

### 开始导航
1. 上车 → **Num0** 开启自动驾驶
2. 到达途经点后自动刹停，屏幕提示 **Num1 继续 / Num2 停止**
3. 到达最终目的地后自动停止

### 随便逛逛

不想选点时，说“随便逛逛”或“随机跑 10 个点”，确认后车会自己一站接一站开。说“一直跑”“跑全图”或“随机跑 3 个小时”就是无人值守长跑，没去过的地方优先，见 [docs/AUTOTEST.md](AUTOTEST.md)。

### 检查地点

说“检查地点”，车会依次去还没验证过坐标的地点，每处转一圈拍四张图，存在本机，供之后核对。需要 Start-Vision.cmd，见 [docs/PLACES.md](PLACES.md)。

### 在前面停一下

开车途中说“在前面停一下”“靠边停”或 “pull over”，车会在前面找一处路边停下，行程保留，说“继续”接着走。“停下”不一样，它会清空行程。要马上停车请按 Num2。

### Num6 对话

窗口在游戏画面右下角，顶部显示当前行程。输入「先去A点，再去B点」，核对路线后按 Enter、点击确认或输入「好」。输入框上方有常用快捷按钮，↑ 找回上一条，PageUp / PageDown 或滚轮翻看记录。需要补充时窗口保持打开，答复完成后自动收起。Esc 收起窗口并放弃未确认的改动，正在执行的驾驶继续。Tab 在中文和英文输入法之间切换。点回游戏后，窗口几秒内自己收起，没发出去的字会留着；它还开着时再按 Num6，键盘就回到窗口里。要停车请用 Num2 或输入「停下」。

### 中英文

两种语言随时都能听懂，你用哪种说，助手就用哪种答，地名、窗口按钮和字幕也跟着变。

- 默认从中文开始。想一开始就是英文，双击 **Start-Vision-English.cmd**，或设置 `GTA_LANG=en`。
- 只说地名、数字或 ok 不会切换。说「speak English」或「用中文」后，这次会话固定用这种语言。
- 窗口和字幕变英文，要安装这个分支编译的插件。旧插件的按钮仍是中文，其他功能不受影响。
- 2026-12-26 第一次在游戏里用英文对话。真实模型的英文理解准确率还没有测过。测试报告和 `docs/` 里的文档仍是中文。

## 驾驶风格

| 档位 | 攻击性 | 目标速度 | 等红灯 |
| --- | --- | --- | --- |
| 舒适 | 0.05 | 50 km/h | 是 |
| 标准（默认） | 0.20 | 80 km/h | 是 |
| 运动 | 0.40 | 120 km/h | 是 |
| 狂野 | 0.95 | 180 km/h | 否 |

Num4 降档，Num5 升档。也可以输入「慢慢开」「开快点」或「去A点，运动模式」。实际速度取决于游戏 AI 和路况。

## TCP 接口

协议 v2（带回执、事件和状态心跳，代码已写）见 [docs/PROTOCOL.md](PROTOCOL.md)。下面的旧版消息仍然兼容：

```
端口: 21556
```

```json
{"type": "set_waypoints", "waypoints": [{"name": "机场", "x": -1267, "y": 2995, "z": 15}]}
{"type": "command", "action": "continue"}
{"type": "command", "action": "stop"}
```

## 已知问题

- GTA V 同时只能保留一个地图标记，无法在地图内多选途经点（需反复开关地图添加）
- 当前工程的道路节点导航相关实现为 stub；实际驾驶依赖原生 AI，不据此推断所有版本的 API 均不可用
- 选道/绕路行为不可精确控制，受 GTA V AI 内部逻辑限制

## 构建 (开发者)

```bash
# 在 Windows Git Bash 中，从仓库根目录进入项目目录
cd phase1_rule_based/GTA5AutoPilot
# 原项目使用 .NET SDK 8.0 x86；需先配置 deps/ScriptHookVDotNet3.dll
PATH="/c/Program Files (x86)/dotnet:$PATH" dotnet build -c Release

# 部署
cp bin/Release/net48/GTA5AutoPilot.{dll,ini} "D:/Epic Games/GTAVEnhanced/scripts/"
```

给不编译的人做安装包：先提交，再按上面编译，然后在仓库根目录运行 `python tools/package.py`，得到 `dist/GTA5AutoPilot-v2.0.zip`，里面的 `scripts` 和 `GTA5AutoPilot` 直接拖进游戏文件夹。第一次打包前，把脚本里写明的官方 Python 压缩包下载到 `build/python/`，再把 windows-capture 2.0.1 装到 `.vision-deps`（见 [VISION.md](VISION.md)），脚本会核对两者的校验值。安装说明的原文在 `packaging/`。版本号写在 `GTA5AutoPilot.csproj`。
