# GTA5AutoPilot TCP 协议 v2

Windows 扩展更新于 2026-12-26。

- register_agent 注册唯一 Num6 客户端，接收 user_input 和 chat_closed。agent_reply 的 phase 可为 confirm、clarify、done 或 notice。
- register_agent 和 agent_reply 可带 lang（zh 或 en），决定 Num6 窗口和驾驶风格字幕的语言，不带则为 zh。agent_reply 的 text 为空时只切换语言，不显示消息。stop 的 name 原样显示，由助手按用户的语言填写。
- register_agent 还可带 background（随游戏启动的助手为 true，手动启动的助手来注册时由后者接替）、vision（为 false 时窗口不提示看路况）和 note（第一次打开窗口时显示的提醒，例如还没填密钥）。
- register_agent 成功的 ack 带 stop_key，是 `GTA5AutoPilot.ini` 里 `[Keys]` 设的备用停车键，比如 F11，助手在提示里用。2.0 的插件不带这一项。
- set_style 或 set_route 的 drive_style 可选 comfort、standard、sport、wild。单独切换风格不替换队列。非法值返回 invalid_style。
- 状态里的 protected 为 true 表示本车和玩家此刻无敌、不会被拉下车，通缉也会被清掉。从 2.0 版起默认关闭，`GTA5AutoPilot.ini` 里 `[Testing]` 的 `Protection` 为 true，或收到 set_protection 时才启用。启用后车身不变形、轮子不掉，车刚受保护时有损伤会先修好（repaired 事件，reason 为 protected），并且跟随 autopilot 开关，关闭后恢复游戏默认值，会覆盖其他修改器设的无敌。
- set_protection 的 on 为 true 或 false，随时开关上面的保护，回执带 protection。只在本次游戏有效，重开游戏后回到 ini 的设置。on 不是布尔值时返回 invalid_protection。状态里的 protection 是这个设置，protected 是此刻是否真的在保护。
- 状态新增 drive_style、target_kmh、drive_flags、at_light 和 near_parked_ms，保留旧 style 数值。gps_follow 为 true 表示正沿地图上的导航线开。queuing 为 true 表示正排在停驶车辆后面，暂缓脱困步骤（最多 120 秒；排队时 180 秒没有位移才算卡住，其他情况是 90 秒，从排队结束时重新计）。同向停驶、有司机、横向偏差 3 米以内的前车才算排队。40 米内连续停稳 18 秒才触发就近到达，等红灯、起步或离开范围会重置计时。如果游戏的司机已经自己结束这一程，停稳 1 秒就算到达。

## 传输

- 地址：`127.0.0.1:21556`（mod 只监听回环地址，Agent 必须和游戏跑在同一台 Windows 上）。
- 编码：UTF-8，每行一个 JSON 对象，以 `\n` 结尾。
- 长连接：客户端连上后保持连接，持续读取。mod 向所有已连接客户端广播事件和状态心跳。最多 8 个客户端。
- mod 只在游戏脚本线程里执行指令。地图、暂停菜单打开时脚本线程挂起，期间没有回执、事件和心跳。**心跳中断不等于断线**，客户端应以 TCP 连接状态和回执超时为准。

## 消息分类

| 方向 | `type` | 含义 |
| --- | --- | --- |
| 客户端 → mod | 见"请求" | 指令，建议都带 `id` |
| mod → 客户端 | `ack` | 对某条请求的回执，只发给发请求的客户端 |
| mod → 所有客户端 | `event` | 导航状态发生变化 |
| mod → 所有客户端 | `state` | 每秒一次的状态心跳 |

三个层次必须分开看待：socket 写入成功 ≠ 收到 `ack` ≠ 收到 `arrived` 事件。

## 请求

所有请求可带 `id`（字符串，回执里原样返回）。控制类请求可带 `mission_id`，与 mod 当前任务不一致时被拒绝（`stale_mission`），用来丢弃过期指令。

### `hello` / `get_state`

```json
{"id": "1", "type": "get_state"}
```

回执里带完整 `state` 对象（字段同状态心跳）。

### `set_route`

```json
{
  "id": "2", "type": "set_route",
  "mission_id": "m-20261117-001",
  "mode": "replace",
  "autostart": true,
  "stops": [
    {"id": "lsia", "name": "洛圣都国际机场", "x": -1037.0, "y": -2737.0, "z": 13.9},
    {"id": "beach", "name": "威斯普奇海滩", "x": -1550.0, "y": -890.0, "z": 5.0}
  ]
}
```

- `mode`：`replace`（默认，清空旧队列，旧任务会收到 `cancelled` 事件）或 `append`（追加到队尾，保留当前任务和 `mission_id`）。
- `mission_id`：`replace` 时成为新任务 ID，省略则由 mod 生成；`append` 时若提供则必须等于当前任务 ID。
- `autostart`：默认 `false`，只装载不出发。
- `stops`：1 到 20 个。每个必须有数值型 `x`、`y`、`z`，且在地图范围内（x ∈ [-4500, 5000]，y ∈ [-4500, 8500]，z ∈ [-200, 1500]）。任何一个不合格则整条请求被拒绝，队列不变。

### `find_roads`

```json
{"id": "3", "type": "find_roads", "places": [{"x": 2000, "y": 3500}, {"x": -3500, "y": -3500}]}
{"type": "ack", "id": "3", "ok": true, "roads": [
  {"place": {"x": 2000.0, "y": 3500.0}, "road": {"x": 1981.2, "y": 3512.8, "z": 40.1}},
  {"place": {"x": -3500.0, "y": -3500.0}, "road": null}
]}
```

给每个位置找一处 250 米以内、适合停车的普通道路，一次 1 到 20 个。快速路、路口、隧道、断头路、土路和没有车流的路不算。

- **离车 1.5 公里以内的 null 才可信**：表示附近没有合适的路。实机里游戏只加载约 2 公里内的路网，更远处也会立刻声称已加载，然后答 null。
- 游戏说还没加载好的位置最多等 1 秒，仍没有就不出现在回执里。实测 20 个位置约 0.3 秒答完。
- 新的查询会取代没做完的旧查询，旧的不再有回执。查询不影响正在进行的导航。

### `look_at`

```json
{"id": "4", "type": "look_at", "x": 1181, "y": -331, "z": 69, "turn": 90}
```

镜头转向这个位置，再向左偏 `turn` 度，保持约 2.5 秒，不影响驾驶。回执带 `street`、`zone` 和 `markers`：这个位置 150 米内的游戏地图图标，每个有 `sprite`、`name`、`x`、`y`、`z`，最多 20 个。

### 控制指令

| `type` | 前置状态 | 作用 |
| --- | --- | --- |
| `start` | 队列非空，玩家在车内 | 从第一站出发；若任务被热键暂停（Num0 关闭），则恢复 |
| `continue` | `waiting`、`parked` 或正在靠边 | 中途站停靠后前往下一站；靠边停着时接着开往原来那一站；正在找地方靠边时取消靠边，继续开 |
| `retry` | `stuck` | 对当前站重新下发驾驶任务。带 `"rescue": true` 时，先把车挪到附近空着的路面并修好，发出 `rescued`，再沿导航线开往同一站，开头的走法和 `get_free` 相同 |
| `skip` | 队列非空 | 放弃当前目标站，前往下一站；没有下一站则任务结束。带 `stop_id` 时，只有当前目标站是它才跳过，否则拒绝（`stale_stop`）；助手自动跳站都带，迟到的指令就不会跳错站。带 `"rescue": true` 且当前是 stuck 时，先把车挪到附近空着的路面并修好，发出 `rescued` |
| `follow_gps` | `driving` 且自动驾驶开着 | 这一站剩下的路沿地图上的紫色导航线开：每次只让司机去线上约 350 米外的一点，每开 150 米换下一点。换站后恢复平常开法，`retry` 不影响。找不到线超过 5 秒会自动关掉。不在行驶时返回 `invalid_state` |
| `get_free` | `driving` 且自动驾驶开着 | 有人从画面上看到前面被固定的东西挡住，让车脱困，目的地不变。插件自己先核对：停了 5 秒以上（刚等过红灯是 20 秒），不在等灯、排队、倒车、过栏杆或靠边，离这一站 40 米以外；不符合就返回 `not_stuck`。然后倒车最多 8 米（车后没有东西、没有来车、地面踏实才倒，倒的时候每 0.25 秒再看一次），再沿导航线开。开头 300 米每次只让司机去线上约 100 米外的一点，最高 50 km/h，免得它又从原来的路走；离终点近时一直这样。回执的 `how`：`reverse` 倒车再换路，`line` 车后没地方所以只换路，`stuck` 在 40 米内已经试过两次，直接判定卡住并发 `stuck`。可以带 `stop_id`，规则同 `skip` |
| `pull_over` | `driving` 且自动驾驶开着，或 `waiting` | 在前方找一处路边停下，行程不变，等 `continue`。先降到 40 km/h 以内，每 0.5 秒在本车所在的路上往前找一次，不越过路口，不停在隧道里、已有车或行人的地方。停好后发 `parked`；1.5 公里或 3 分钟内找不到就照常开，发 `pull_over_failed`。先到了站就停在站上。`waiting` 时立即算停好 |
| `stop` | 任意 | 停车并清空队列，幂等 |

### 旧版兼容

`{"type":"set_waypoints","waypoints":[...]}` 等价于 `set_route` + `replace` + 不自动出发。
`{"type":"command","action":"continue"|"stop"}` 仍可用。旧客户端发完即断开，收不到回执。

## 回执 `ack`

```json
{"type": "ack", "id": "2", "ok": true, "mission_id": "m-20261117-001", "nav": "driving"}
{"type": "ack", "id": "2", "ok": false, "error": "invalid_stop", "message": "stops[1]: y out of range"}
```

| `error` | 含义 |
| --- | --- |
| `bad_json` | 不是合法 JSON 对象，或单行超过 64 KB |
| `unknown_type` | `type` 缺失或不认识 |
| `invalid_route` | `stops` 缺失、为空或超过 20 个，或 `mode` 不合法 |
| `invalid_stop` | 某一站坐标缺失、非数值或越界 |
| `invalid_places` | `find_roads` 的 `places` 缺失、为空、超过 20 个，或坐标不是数值 |
| `stale_mission` | `mission_id` 与当前任务不一致 |
| `stale_stop` | `skip` 或 `get_free` 带了 `stop_id`，但车已经不是在去那一站 |
| `invalid_state` | 当前导航状态下不能执行该指令 |
| `not_stuck` | `get_free` 时车并没有被挡住：在走、在等灯或排队、刚停下，或已经快到站 |
| `empty_queue` | 队列为空 |
| `no_vehicle` | 玩家不在车内 |
| `player_dead` | 玩家角色不可用或已死亡 |
| `internal_error` | mod 处理请求时抛出异常，`message` 为异常信息 |

`ok: true` 只表示指令已被接受并生效到队列或状态机，不表示车已到达。

## 事件 `event`

公共字段：`event`、`seq`（递增）、`clock_ms`（mod 内部时钟，游戏暂停时不走）、`mission_id`。

| `event` | 附加字段 | 触发时机 |
| --- | --- | --- |
| `route_loaded` | `mode`（`replace` / `append` / `map`）, `queue` | 队列被 `set_route`、旧版指令或地图选点修改 |
| `leg_started` | `stop`, `retry`（第几次重试，0 表示首次）, `remaining` | 开始驶向某一站 |
| `arrived` | `stop`, `near`, `dist_m`, `final`, `next` | 车已停稳。`near: true` 表示没进入到达半径，但已在目标 40 米内停住无法更近 |
| `stuck` | `stop`, `dist_m`, `stationary_ms`, `retries` | 远离目标且长时间没有位移，mod 已停止驾驶任务，等待 `retry` / `skip` / `stop` |
| `rescued` | `ok` | 重试或跳过卡住的一站前挪过车；`ok` 为 false 表示附近没有空路面，车没动 |
| `repaired` | `reason`, `engine_health`, `body_health` | 车修好了，数值是修之前的；`reason` 为 `slow`（没有等灯排队却一直开不快）或 `arrived`（到站时车有损伤） |
| `gps_follow` | `on`, `stop` | 开始沿导航线开（`follow_gps`、`get_free`、带 `rescue` 的 `retry`，或插件停了 24 秒自己换路）；`on` 为 false 表示没有线可跟，已改回平常开法 |
| `drive_order` | `reason`, `x`, `y` | 给司机发了一次驾驶指令。`reason`：`start`（出发、换档或恢复）、`gps_line`（线上的下一点）、`driver_done`（司机自己停了）、`standing`（停了 30 秒以上）、`replan`、`reversed`、`gate`（刚穿过栏杆）、`pull_over`（去选好的路边）、`park`（靠边停进去，带 `edge`：路沿位置来自 `boundary`、`side` 还是按车道数估算的 `lanes`；`edge_m`：路沿在本车道右侧多少米；`shoulder`：`free` 表示停到边线外的路肩上，否则是不能停的原因，如 `uneven`、`blocked`、`no ground` 或地面材质名） |
| `parked` | `stop`（接下来去哪一站）, `at_stop`, `at_side`, `off_m`, `aside_m` | 应 `pull_over` 停好了。`at_stop` 为 true 表示停在站上；`at_side` 为 false 表示停下了，但沿路差了 5 米以上，或横向差了 1.5 米以上；`off_m` 是相差的距离，`aside_m` 是横向偏差，负数表示偏左 |
| `pull_over_failed` | `stop` | 一直没找到能靠边的地方，车继续开 |
| `skipped` | `stop`, `remaining` | 某一站被跳过 |
| `blocked` | `reason`（`no_vehicle` / `vehicle_destroyed` / `player_dead`） | 行驶中前置条件丢失，任务保留并暂停 |
| `unblocked` | 无 | 前置条件恢复，mod 会重新下发驾驶任务 |
| `style_changed` | `from`, `to`, `source`（`agent` / `hotkey`） | 档位确实改变时；`hotkey` 指小键盘 4 / 5 |
| `paused` / `resumed` | `resumed` 在靠边后继续时带 `stop` | 玩家用热键关闭 / 重新打开自动驾驶，队列保留；靠边停过之后继续开 |
| `mission_completed` | `skipped`（被跳过的站数） | 最后一站到达或被跳过 |
| `cancelled` | `reason`（`stop` / `replaced` / `hotkey`） | 任务被取消 |

`stop` 对象形如 `{"id": "lsia", "name": "洛圣都国际机场"}`。

## 状态心跳 `state`

约每秒一次，仅在有客户端连接时发送。

```json
{
  "type": "state", "seq": 42, "clock_ms": 183000,
  "nav": "driving", "autopilot": true, "braking": false,
  "mission_id": "m-20261117-001", "blocked": null,
  "in_vehicle": true, "pos": {"x": -800.1, "y": -1200.5, "z": 20.3}, "speed_mps": 18.2,
  "current": {"id": "lsia", "name": "洛圣都国际机场", "dist_m": 1650.0},
  "queue": [{"id": "lsia", "name": "洛圣都国际机场"}, {"id": "beach", "name": "威斯普奇海滩"}],
  "style": 0.15
}
```

`nav` 取值：`idle`、`driving`、`waiting`（已到中途站，等 `continue`）、`parked`（在路上靠边停着，等 `continue`）、`stuck`。`pulling_over` 为 true 表示正在找地方或正在靠边。距离均为水平（2D）距离。

## 需要在 Windows 上标定的参数

均在 `Configuration.cs`，当前值是未经实测的起点：

| 参数 | 当前值 | 说明 |
| --- | --- | --- |
| `ProgressCheckMs` | 6000 | 进度检查窗口 |
| `TaskSafetyReissueMs` | 30000 | 兜底重发驾驶任务的间隔 |
| `StationaryMoveThreshold` | 5 m | 一个窗口内位移小于它算"没动" |
| `NearStationaryArriveMs` | 18000 | 目标 40 米内连续没动这么久，按"就近到达"处理 |
| `StuckStationaryMs` | 90000 | 连续没动这么久判为卡住。须大于最长红灯和正常堵车时间 |
| `ArrivalBrakeTimeoutMs` | 8000 | 到站刹车超时，超时后强制速度归零 |
