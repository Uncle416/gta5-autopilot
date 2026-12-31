"""Chinese and English.

The program is written with its Chinese sentences, and ENGLISH holds their translations. Only what the user reads
depends on the language. Both languages are always understood, whichever one is set.
"""
import os
import re

# Used by Chinese speakers too, so these words alone do not switch the language.
SHARED = set("ok okay yes no y n stop go next a b ai gps km h mph hi hello".split())


def language(text, current="zh"):
    """The language the user is writing in: zh | en."""
    if re.search("[\u4e00-\u9fff]", text):
        return "zh"
    return "en" if set(re.findall("[a-z]+", text.lower())) - SHARED else current


def preferred():
    """The language to start with, before the user has said anything. Start-Vision-English.cmd sets it."""
    return "en" if os.getenv("GTA_LANG", "").lower().startswith("en") else "zh"


def speaker(lang):
    """A function that fills in a sentence template in this language. {s} is a plural ending that goes with {count}."""
    def say(sentence, **values):
        if lang == "en":
            sentence = ENGLISH.get(sentence, sentence)
            values.setdefault("s", "" if values.get("count") == 1 else "s")
        return sentence.format(**values) if "{" in sentence else sentence
    say.lang = lang
    return say


ENGLISH = {
    "、": ", ",
    "；": "; ",
    # background.py
    "还没有可用的密钥，现在只听得懂“先去机场，再去赌场”这类简单的话。\n要用大模型：退出游戏，用记事本打开游戏文件夹里的 "
    "scripts\\GTA5AutoPilot.ini，把密钥粘贴在等号后面，保存后再开游戏。":
        'There is no usable key yet, so I only understand simple sentences like "go to the airport, then the casino".\n'
        "To use a language model, close the game, open scripts\\GTA5AutoPilot.ini in the game folder with Notepad, paste your "
        "key after the equals sign, save, and start the game again.",
    "{service} 不认这个密钥。请退出游戏，检查 scripts\\GTA5AutoPilot.ini 里的密钥，千问还要看区域对不对，再开游戏。":
        "{service} rejected the key. Close the game, check the key in scripts\\GTA5AutoPilot.ini (for Qwen the region too), "
        "and start the game again.",
    "看图功能没有开成：{why}。其他功能照常。": "Vision could not be turned on: {why}. Everything else works as usual.",
    "缺少抓取画面的组件": "the component that captures the game window is missing",
    "还没填千问密钥": "there is no Qwen key yet",
    # nlu.py
    "舒适 50 km/h": "Comfort (50 km/h)",
    "标准 80 km/h": "Standard (80 km/h)",
    "运动 120 km/h": "Sport (120 km/h)",
    "狂野 180 km/h（不等红灯）": "Wild (180 km/h, runs red lights)",
    "狂野模式不等红灯，需要你明确说“狂野模式”才能切换。":
        'Wild mode runs red lights. Say "wild mode" explicitly if you want it.',
    "现在没有等你确认的操作，需要什么可以直接说。": "Nothing is waiting for your confirmation. Just tell me what you need.",
    "这些地点的坐标还没有在游戏里实测，我不会拿未经确认的坐标去导航：{places}。\n"
    "可以去掉这一站或换个地点。想去的话，先把车停到该地点路边，运行 `python -m agent.capture <id>` 采点。行程没有改动。":
        "I have no coordinates measured in the game for: {places}. I will not drive to a guess.\n"
        "You can drop that stop or name another place. To add it, park on the road there and run "
        "`python -m agent.capture <id>`. The trip has not changed.",
    "「{term}」有好几个，你要去哪一个？": 'There are several places for "{term}". Which one?',
    "「{term}」目前只有一个能去，要去这里吗？": 'For "{term}" there is only one place I can drive to. Is this the one?',
    "（另有 {count} 个没有实测坐标，暂时不能去）": " ({count} more cannot be reached yet: no measured coordinates.)",
    "一次最多 {most} 站，你说的有 {count} 站，可以分几次说吗？":
        "I can take {most} stops at a time and you named {count}. Could you split them up?",
    "「{term}」按默认理解为{place}": 'I take "{term}" to mean {place}',
    "「{term}」理解为{place}（不是默认的{usual}）": 'I take "{term}" to mean {place}, not the usual {usual}',
    "{place}是根据你的描述推断的": "{place} is my guess from your description",
    "我的地点库里没有「{phrase}」。": 'I do not know a place called "{phrase}".',
    "可以从下面选一个相近的，也可以换个说法，或在游戏地图上选点。原行程没有改动。":
        "Pick a similar one below, say it differently, or set a point on the game map. The trip has not changed.",
    "可以换个说法，或在游戏地图上选点。原行程没有改动。":
        "Say it differently, or set a point on the game map. The trip has not changed.",
    "这样行程就空了。你是想取消全部行程吗？说「停下」即可取消。":
        'That would leave no stops. Do you want to cancel the whole trip? Say "stop" to do that.',
    "我没听出要去哪里，可以直接说地点名，比如「先去赌场，再去天文台」。":
        'I did not catch where to go. Just name places, for example "go to the casino, then the observatory".',
    "（模型不可用：{why}）": "(Language model unavailable: {why}) ",
    "超时": "timeout",
    "网络错误": "network error",
    "接口报错": "the service returned an error",
    "密钥被拒绝": "the key was rejected",
    "账户余额不足": "the account has no credit left",
    "输出不合格式": "unusable answer",
    "未配置 API key": "no API key set",
    "内部错误 {name}": "internal error {name}",
    "这句话我没法只靠关键词可靠理解，原行程没有改动。可以稍后再试，或直接说「去A，然后去B」，也可以在游戏地图上选点。":
        "I cannot safely understand that from keywords alone. The trip has not changed. Try again later, "
        'say it as "go to A, then B", or set a point on the game map.',
    "我没能从这句话里认出地点，原行程没有改动。可以稍后再试，或在游戏地图上选点。":
        "I did not recognise a place in that. The trip has not changed. Try again later, or set a point on the game map.",
    "以下是按关键词出现顺序匹配的结果，请仔细核对": "These stops were matched by keyword, in the order you said them. Please check them",
    # core.py. An English sentence that follows another one starts with a space.
    "你现在不在车里。": "You are not in a vehicle.",
    "角色当前不可用（死亡或正在重生）。": "Your character is dead or respawning.",
    "行程是空的。": "The trip is empty.",
    "当前状态下不能这样做。": "That is not possible right now.",
    "车已经不是在去那一站的路上了。": "The car is no longer on its way to that stop.",
    "游戏还在加载，暂时不知道你在哪，过一会儿再说一次。行程没有改动。":
        "The game is still loading, so I do not know where you are yet. Say it again in a moment. The trip has not changed.",
    "游戏里的任务已经变了，我的信息过期了。": "The trip in the game has changed meanwhile, so my information is out of date.",
    "有站点的坐标不合法，游戏拒绝了这条路线。": "One of the stops has invalid coordinates. The game rejected the route.",
    "游戏拒绝了这条路线。": "The game rejected the route.",
    "你下车了，导航已暂停，行程保留。回到车上会自动继续。":
        "You left the car. Navigation is paused and the trip is kept. It goes on when you are back in the car.",
    "车辆已损毁，导航已暂停，行程保留。换一辆车上车后会自动继续。":
        "The car is wrecked. Navigation is paused and the trip is kept. It goes on when you get into another car.",
    "角色死亡，导航已暂停，行程保留。": "Your character died. Navigation is paused and the trip is kept.",
    "导航已暂停：{reason}": "Navigation is paused: {reason}",
    "已重新连上游戏。": "Reconnected to the game. ",
    "连不上游戏（mod 没在运行，或连接断了）。指令没有发出。":
        "I cannot reach the game (the mod is not running or the connection is down). The command was not sent.",
    "指令已发出，但游戏没有回执（可能暂停了或开着地图）。我不确定它是否生效。":
        "The command was sent, but the game did not answer. It may be paused or showing the map. "
        "I do not know whether it took effect.",
    "和游戏的连接断了，这条指令的结果未知。": "The connection to the game broke. I do not know what became of that command.",
    " 注意：游戏里现在跑的不是我上次下发的行程，以游戏里的为准。":
        " Note: the game is running a different trip from the one I sent last. The game's version counts.",
    "（这句已根据当时的画面处理完。）": "(Answered from the picture at that moment.)",
    "刚才的方案已经失效，请重新说一次。": "That plan is no longer valid. Please say it again.",
    "我不确定你是不是同意，方案还没有执行。回复「好」执行，「不」放弃，也可以直接说新的要求。":
        'I am not sure you agree, so nothing has been done yet. Say "yes" to go ahead, "no" to drop it, '
        "or tell me what you want instead.",
    "好，已放弃这次改动，原行程不变。": "OK, dropped. The trip stays as it was.",
    "好，不换了，还是{style}。": "OK, no change. Still {style}.",
    "好，那先不出发。": "OK, not going then.",
    "切换为{style}。确认吗？（好 / 不）": "Switch to {style}. OK? (yes / no)",
    "这是最慢的一档。": " That is the calmest one.",
    "这是最快的一档。": " That is the fastest one.",
    "再快只有狂野 180 km/h，不等红灯，想要就说“狂野模式”。":
        " Only Wild (180 km/h) is faster, and it does not wait at red lights. Say \"wild mode\" if you want it.",
    "好，之后都用中文回答。": "OK, I will answer in English from now on.",
    "刚才的方案还没有执行。回复「好」执行，「不」放弃。": 'The plan is still waiting. Say "yes" to go ahead or "no" to drop it.',
    "刚才的问题还等你回答：": " My question is still open:",
    " 行程没有改动。": " The trip has not changed.",
    "附近没有我认识的路边点，暂时没法随机选站。行程没有改动。":
        "I know no roadside points near here, so I cannot pick random stops. The trip has not changed.",
    "我随机选了 {count} 站，到站后自动继续；开不到的站重试一次后跳过":
        "I picked {count} random stop{s}. The car goes on by itself, and skips a stop it cannot reach after one retry",
    "直到你说「停下」": 'until you say "stop"',
    "{hours} 小时": "{hours} h",
    "{minutes} 分钟": "{minutes} min",
    "共约 {length}，说「停下」可以提前结束": 'for about {length}, or until you say "stop"',
    "先随机选 {count} 站，没去过的地方优先，快跑完时自动接着选，{until}；开不到的站重试一次，再不行就把车挪回路上并跳过":
        "I start with {count} random stop{s}, new parts of the map first, and keep adding more {until}. "
        "A stop the car cannot reach is retried once. "
        "After that I put the car back on the road and skip it",
    "时间到了，这是最后一站。": "Time is up. This is the last stop.",
    "附近没有我认识的路边点。": "I know no roadside points near here.",
    "接着随机选了 {count} 站。": "Added {count} more random stop{s}.",
    "到现在跑过 {count} 格地图，每格 500 米见方。": " The car has seen {count} map square{s} of 500 m so far.",
    "没能接上下一批随机站。": "Could not add the next random stops. ",
    "好，路线定下来后一起换成{style}。": "OK, I will switch to {style} together with the trip.",
    "驾驶风格：": "Driving style: ",
    "沿用狂野模式（不等红灯）": "Still in wild mode (runs red lights)",
    "确认吗？（好 / 不）": "OK? (yes / no)",
    "切换为{style}，保留原路线。确认吗？（好 / 不）": "Switch to {style} and keep the route. OK? (yes / no)",
    "行程本来就是：{route}，没有变化。": "The trip already is {route}. Nothing to change.",
    "在末尾追加：{places}。\n行程变为：{route}": "Add at the end: {places}.\nThe trip becomes: {route}",
    "队列里有在地图上选的点，我没有它的坐标，没法在保留它的同时重排行程。可以只在末尾追加，或者整体换一条新路线。行程没有改动。":
        "The trip contains a point you set on the map. I do not have its coordinates, so I cannot rearrange the trip and keep it. "
        "I can add stops at the end or replace the whole route. The trip has not changed.",
    "路线：{route}": "Route: {route}",
    "去掉：{places}": "removed: {places}",
    "新增：{places}": "added: {places}",
    "调整了顺序": "new order",
    "行程改为：{route}\n（{changes}）": "The trip becomes: {route}\n({changes})",
    "现在正开往{old}，确认后会立刻改道去{new}。": "The car is on its way to {old} now and will turn towards {new} as soon as you confirm.",
    "注：": "Note: ",
    "试导航：{places}。坐标未实测，可能只能到附近。":
        "Trial drive: {places}. These coordinates are not measured, so the car may only get close.",
    " 这次改动没有生效，连上后回复「确认」可以重发。": ' The change did not take effect. Once connected, say "confirm" to send it again.',
    "当前插件还不支持驾驶风格，请更新插件。行程没有改动。":
        "The installed plugin has no driving styles. Please update it. The trip has not changed.",
    "已切换为{style}。": "Switched to {style}.",
    "没有确认风格切换成功，请查询状态。": "The game did not confirm the new style. Please ask for the status.",
    "这些站点在你确认之前都已经到过了，行程不需要再改。":
        "The car had already been to these stops before you confirmed. Nothing left to change.",
    " 说「状态」可以让我核对；需要的话回复「确认」重发。": ' Say "status" and I will check. Say "confirm" to send it again.',
    " 行程没有改动。上车后回复「确认」，我再下发。": ' The trip has not changed. Get into a car and say "confirm" to send it.',
    "游戏拒绝了这次改动：{error}（{message}）行程没有改动。": "The game rejected the change: {error} ({message}) The trip has not changed.",
    "好的，已下发。": "OK, sent to the game.",
    "好的，已追加。": "OK, added.",
    " 当前风格：": " Driving style: ",
    " 测试保护开着。": " Test protection is on.",
    "测试保护已开：你和车不会受伤，不会被拉下车，车也不会撞坏，警察不追。只在自动驾驶时有效。":
        "Test protection is on: you and the car cannot be hurt, nobody can pull you out, the car takes no damage and the police "
        "leave you alone. Only while the autopilot is driving.",
    "测试保护已关。": "Test protection is off.",
    "当前插件还不能这样开关测试保护，请更新插件。": "This version of the plugin cannot switch test protection. Please update it.",
    "测试保护没有设置成。": "Test protection could not be set. ",
    " 如果车还在走，请直接按{keys} 停车。": " If the car is still moving, press {keys} to stop it.",
    "已停止，行程已清空。": "Stopped. The trip is cleared.",
    "停止指令被拒绝：{error}。请按{keys} 停车。": "The stop command was refused: {error}. Please press {keys} to stop.",
    "小键盘 2": "numpad 2",
    " {key} 或小键盘 2": "{key} or numpad 2",
    "好，继续前往下一站。": "OK, going on to the next stop.",
    "好，再试一次。": "OK, trying again.",
    "好，跳过这一站。": "OK, skipping this stop.",
    "现在没有停在中途站等待，所以没有可以「继续」的。": "The car is not waiting at a stop, so there is nothing to continue.",
    "现在没有卡住，不需要重试。": "The car is not stuck, so there is nothing to retry.",
    "（当前状态：{nav}）": " (Current state: {nav})",
    "当前没有在导航。": "No trip is running.",
    "已装载但未出发的行程：{route}。": " Loaded but not started: {route}.",
    "之后：{route}。": " After that: {route}.",
    "这是最后一站。": " This is the last stop.",
    "，还有约 {metres} 米": ", about {metres} m to go",
    "正在前往{stop}{left}。": "Heading to {stop}{left}.",
    "导航被游戏内热键暂停了，目标是{stop}{left}。": "Navigation was paused with a key in the game. The next stop is {stop}{left}.",
    "已停在中途站，下一站是{stop}。": "Waiting at a stop. Next is {stop}.",
    "卡在去{stop}的路上{left}。": "Stuck on the way to {stop}{left}.",
    "可以说「重试」「跳过」或「停下」。": ' Say "retry", "skip" or "stop".',
    " 可以说「重试」「跳过」或「停下」。": ' Say "retry", "skip" or "stop".',
    "状态：{nav}": "State: {nav}",
    "（处理游戏事件时出错：{error}）": "(Error while handling a game event: {error})",
    "车停了一会儿没有继续，我再发一次指令。": "The car has been standing for a while, so I am sending the command again.",
    "有一会儿没收到游戏的状态了：游戏可能暂停了或开着地图，期间导航不会推进。":
        "I have not heard from the game for a while. It may be paused or showing the map. Navigation waits until it goes on.",
    "Num6 已被占用，请在旧助手终端输入「退出」。本窗口会自动重试。":
        'Num6 is taken by another assistant. Type "exit" in its window. This one keeps trying.',
    "Num6 已连接。": "Num6 connected.",
    "Num6 注册失败，请检查游戏插件版本。": "Num6 could not be connected. Please check the version of the game plugin.",
    "和游戏的连接断了。车如果正在自动驾驶，会按游戏里的任务继续，但我暂时收不到进展。":
        "The connection to the game broke. If the car is driving itself, it follows the trip in the game, "
        "but I cannot see its progress.",
    "我会自动重连。": " I will reconnect by myself.",
    "刚才那条没收到回执的指令，游戏其实已经执行了。": "The game did carry out the command it had not answered.",
    "第 {retry} 次重试，": "Retry {retry}: ",
    "正在前往{stop}（包括这站还剩 {count} 站）。": "Heading to {stop} ({count} stop{s} left, this one included).",
    "已到达{stop}附近（离目标点约 {metres} 米，车开不到更近的位置）。":
        "Arrived near {stop}, about {metres} m from the point. The car cannot get any closer.",
    "已到达{stop}。": "Arrived at {stop}.",
    "下一站": "the next stop",
    "{seconds} 秒后前往{stop}，说「停下」可以取消。": ' Going on to {stop} in {seconds} s. Say "stop" to cancel.',
    "说「继续」前往{stop}。": ' Say "continue" to go on to {stop}.',
    "去{stop}的路上卡住了。": "Stuck on the way to {stop}.",
    "我把车挪到附近空着的路上，沿导航线再试一次。": " I am putting the car on a free road nearby and trying once more along the GPS line.",
    "前面过不去{what}。我倒点车，沿导航线换条路走。": "Something blocks the way{what}. I am backing up a little and going round along the GPS line.",
    "前面过不去{what}，后面也没地方倒车。我让司机沿导航线换条路走。":
        "Something blocks the way{what}, and there is no room to back up. I am making the driver go round along the GPS line.",
    "自动重试没有成功。": "The automatic retry failed. ",
    "还是开不到{stop}。这不是你点名的站，我把车挪回路上，跳过它。":
        "The car still cannot reach {stop}. You did not ask for this stop yourself, so I am putting the car back on the road and skipping it.",
    "没能跳过。": "Could not skip it. ",
    "去{stop}的路上又卡住了，已重试 {count} 次，我不再自动重试。":
        "Stuck again on the way to {stop} after {count} attempt{s}. I will not retry by myself any more.",
    "这一站还在行程里，没有算作到达。你来决定：「重试」「跳过」这一站，或「停下」。":
        ' The stop is still on the trip and does not count as reached. Your choice: "retry", "skip" or "stop".',
    "已跳过{stop}（没有到达）。": "Skipped {stop} (not reached).",
    "条件恢复了，继续导航。": "Everything is fine again. Navigation goes on.",
    "自动驾驶被游戏内热键关闭了，行程保留。按小键盘 0 或说「继续」恢复。":
        'The autopilot was switched off with a key in the game. The trip is kept. Press numpad 0 or say "continue" to go on.',
    "自动驾驶已恢复。": "The autopilot is on again.",
    "继续前往{stop}。": "Going on to {stop}.",
    "检查地点要拍画面，要用 Start-Vision.cmd 启动助手再说一次（安装包里不带）。行程没有改动。":
        "Checking places needs pictures. Start the assistant with Start-Vision.cmd (not in the installed package) and ask again. "
        "The trip has not changed.",
    "没有剩下要检查的地点了：都验证过，或者已经拍过图。行程没有改动。":
        "No places are left to check: all are verified or already photographed. The trip has not changed.",
    "还有 {count} 个地点的坐标没人检查过，我从近的开始去，到点后镜头转一圈拍四张图，只存本地。"
    "坐标可能不准；开不到的站重试一次，再不行就把车挪回路上并跳过。说「停下」可以提前结束":
        "Nobody has checked the coordinates of {count} place{s} yet. I start with the nearest. At each one the camera turns once "
        "around for four pictures, kept on this computer only. The coordinates may be off. A stop I cannot reach is tried once "
        'more, then the car is put back on the road and the stop skipped. Say "stop" to end it early',
    "已拍下{place}，{count} 张。": "Photographed {place}: {count} picture{s}.",
    "没能拍下{place}。": "I could not take a picture of {place}.",
    "要检查的地点都安排完了，这是最后一站。": "That was the last place to check. This is the final stop.",
    "接着去下 {count} 个没检查过的地点。": "Going on to the next {count} unchecked place{s}.",
    "好，继续走。": "OK, going on.",
    "好，先停在这里，行程保留。": "OK, staying here. The trip is kept.",
    "好，我在前面找地方靠边停，行程保留。想马上停车就按{keys}，行程会清空。":
        "OK, I will pull over where there is room ahead. The trip is kept. To stop at once, press {keys}; that clears the trip.",
    "当前插件还不会靠边停车，请更新插件。行程没有改动。说「停下」可以马上停车，但会清空行程。":
        'This plugin cannot pull over yet, please update it. The trip has not changed. "stop" stops the car at once but clears the trip.',
    "车已经靠边停着了。说「继续」接着走。": 'The car is already standing at the roadside. Say "continue" to go on.',
    "现在没有在自动驾驶，不用靠边停。": "The autopilot is not driving right now, so there is nothing to pull over.",
    "车现在卡住停着，不用靠边停。可以说「重试」「跳过」或「停下」。":
        'The car is stuck and standing already. You can say "retry", "skip" or "stop".',
    "已靠边停着，目标是{stop}{left}。说「继续」接着走。": 'Standing at the roadside on the way to {stop}{left}. Say "continue" to go on. ',
    "正在找地方靠边停。": "Looking for a place to pull over. ",
    "车停在这一站不走。": "Staying at this stop. ",
    "已靠边停好。": "Parked at the roadside. ",
    "车停下了，但没能靠到路边，可能会挡住后面的车。": "The car has stopped but did not make it to the roadside, so it may block the cars behind. ",
    "行程保留，说「继续」接着前往{stop}。": 'The trip is kept. Say "continue" to go on to {stop}.',
    "一直没找到能靠边停的地方，我继续往前开，行程没变。可以过一会儿再说一次。":
        "I found no place to pull over, so I am driving on. The trip has not changed. You can ask again in a while.",
    "车在去{stop}的路上兜圈，我让它沿着地图上的紫色导航线开。":
        "The car is driving in circles on the way to {stop}. I am making it follow the purple GPS line on the map.",
    "车在去{stop}的路上一直兜圈，可能开不到。你可以说「跳过」或「停下」。":
        'The car keeps driving in circles on the way to {stop} and may never get there. You can say "skip" or "stop".',
    "车在去{stop}的路上一直兜圈，开不到。这不是你点名的站，我跳过它。":
        "The car keeps driving in circles on the way to {stop} and cannot get there. You did not ask for this stop yourself, so I am skipping it.",
    "车已经挪回路上。": "The car is back on the road.",
    "附近没找到空的路面，车留在原地。": "There is no free road nearby, so the car stays where it is.",
    "全部行程结束。": "The trip is finished.",
    "其中有 {count} 站是跳过的，没有到达。": " {count} stop{s} skipped, not reached.",
    "所有站点都已到达。": " All stops were reached.",
    "行程在游戏里被热键取消了。": "The trip was cancelled with a key in the game.",
    "你在地图上加了一个点，现在的行程：{route}。": "You set a point on the map. The trip is now: {route}.",
    "自动前往下一站失败：": "Could not go on to the next stop: ",
    " 说「继续」可以再试。": ' Say "continue" to try again.',
    "没能自动前往下一站：": "Could not go on to the next stop: ",
    # perception.py and vision.py
    "驾驶档位没有改变。": "The driving style has not changed.",
    "本轮已取消。": "Cancelled.",
    "这要看游戏画面才知道，但看图功能没有开。要开的话，退出游戏，在 scripts\\GTA5AutoPilot.ini 里填好千问密钥，把 Vision 改成 true。原行程不变。":
        "I would have to look at the game for that, but vision is off. To turn it on, close the game, enter a Qwen key in "
        "scripts\\GTA5AutoPilot.ini and set Vision to true. The trip stays as it is.",
    "画面分析失败，原行程不变。": "I could not analyse the picture. The trip stays as it is.",
    "没有获得画面。": "I got no picture.",
    "画面答复：": "What I see: ",
    "还不能把画面目标定位到可停车的路边。原行程保留，请说具体地点或在地图上标点；只想就近停一会儿，说「靠边停」。":
        "I cannot turn something in the picture into a place to stop yet. The trip stays as it is. "
        'Please name a place or set a point on the map. To stop nearby for a while, say "pull over".',
    "现在已经是{style}。": "The car is already in {style}.",
    "上一个画面请求还在处理中，请稍后再问。": "I am still looking at the previous picture. Please ask again in a moment.",
    "没有新鲜的游戏画面，请确认 GTA 增强版窗口未最小化，稍后再问。":
        "I have no recent picture of the game. Make sure the GTA window is not minimised, then ask again.",
    "没有收到画面描述。": "I got no description of the picture.",
    "百炼视觉连接中断或超时。可直接重新提问，无需重启或重填密钥。":
        "The connection to the vision service broke or timed out. Just ask again. No restart and no new key needed.",
    "千问不认这个密钥，看不了画面。请检查密钥和区域。": "Qwen rejected the key, so I cannot look at the game. Please check the key and the region.",
    "百炼视觉请求失败（{error}），请检查模型、密钥和区域。": "The vision request failed ({error}). Please check the model, key and region.",
    "游戏窗口采集失败，稍后重试。": "Could not capture the game window. Trying again shortly.",
    "无法写入视觉统计日志。": "Could not write the vision log.",
    "视觉功能仅缓存 GTA 增强版窗口最近 6 秒。需要观察时助手会自动将问题、1–4 张截图和测到的周围车辆、行人发给百炼，文字摘要可交给当前导航模型（含 DeepSeek），可能计费。":
        "Vision keeps only the last 6 seconds of the GTA window. When the assistant needs to look, it sends your question, "
        "1 to 4 pictures and the measured cars and people nearby to Alibaba Model Studio (Qwen). A text summary may go to the navigation model (DeepSeek included). This may cost money.",
    "输入 YES 开启本次会话，回车跳过 > ": "Type YES to turn it on for this session, or press Enter to skip > ",
    "没有能用的千问密钥，本次不开看图，也不存图。": "No Qwen key that works, so vision is off this time and no pictures are saved.",
    "百炼视觉 API Key（回车关闭）> ": "Qwen vision API key (Enter to turn vision off) > ",
    "未能加载窗口采集依赖，本次仅提供导航。": "The window capture packages could not be loaded, so there is only navigation this time.",
    "视觉已开启（{model}）。在对话窗口里问「前面有什么？」或「看图：刚才发生了什么？」":
        'Vision is on ({model}). Ask in the chat window: "What is ahead?" or "Look: what just happened?"',
    # windows.py, cli.py, collect.py and llm.py
    "请在本机交互式终端运行。": "Please run this in an interactive terminal on this PC.",
    "密钥输入时不显示，仅用于本次会话，千问的密钥看图也用。直接回车跳过该服务。两项都留空可离线测试 Num6。":
        "Keys are not shown while you type and are used for this session only. The Qwen key is also used for vision. Press Enter to skip a service. "
        "Skip both to test Num6 offline.",
    "启动时每家会调用一次路线解析，输出无效时最多重试一次，可能产生 API 费用。":
        "Each service is tested once with a route, and once more if the answer is unusable. This may cost money.",
    "千问不认这个密钥。重新输入，或直接回车不用千问 > ": "Qwen rejected this key. Type another one, or press Enter to go without Qwen > ",
    "Qwen 百炼": "Qwen (Alibaba Model Studio)",
    "证书验证失败": "certificate check failed",
    "TLS 连接提前断开": "TLS connection closed early",
    "域名解析失败": "host name not found",
    "连接被重置": "connection reset",
    "连接被拒绝": "connection refused",
    "远端连接关闭": "closed by the other side",
    "代理隧道失败": "proxy tunnel failed",
    "连接超时": "connection timed out",
    "网络不可达": "network unreachable",
    "TLS 通信异常": "TLS error",
    "系统错误 {code}": "system error {code}",
    "未收到有效网络响应": "no usable response",
    "接口自检未通过。网络错误请检查网络或代理；HTTP 401 请核对密钥。":
        "The test failed. For network errors, check the network or proxy. For HTTP 401, check the key.",
    "回车 重试（可能计费） / K 重填密钥 / O 离线模式 / Q 退出 > ": "Enter: retry (may cost money) / K: new keys / O: offline mode / Q: quit > ",
    "GTA5 导航助手 | API 检测阶段不会发车": "GTA5 navigation assistant | The car does not move during the API test",
    "离线关键词模式，不调用模型。可试「状态」。": 'Offline keyword mode, no language model. Try "status".',
    "视觉统计日志": "Vision log",
    "导航> ": "Nav> ",
    "你> ": "You> ",
    "行驶时会自动存图，位置": "Pictures are saved while driving, in",
    "状态": "status",
    "等待游戏连接，进入故事模式后会自动重试。": "Waiting for the game. I will connect by myself once story mode has loaded.",
    "请保持游戏运行，切出时不要暂停。断线后自动重连，不重发旧指令。":
        "Keep the game running and do not pause it when you switch windows. I reconnect by myself and never repeat old commands.",
    "输入「先去B点，再回A点」，核对路线后输入「确认」。": 'Type "go to Point B, then Point A", check the route and type "confirm".',
    "A、B 点未采集齐全。可在两处停车后分别运行 python tools/smoke_test.py capture A 和 capture B，再重启助手。":
        "Points A and B are not both recorded. Park at two places, run python tools/smoke_test.py capture A and capture B there, "
        "and restart the assistant.",
    "可输入「状态」「停下」「退出」。想无人值守长跑，说「一直跑」或「随机跑3个小时」。":
        'You can type "status", "stop" or "exit". For a long unattended drive, say "keep driving until I say stop" '
        'or "drive around for 3 hours".',
    "Num6 可说「慢慢开」「开快点」「运动模式」。切换风格需要确认。":
        'In Num6 you can say "slow down", "drive faster" or "sport mode". A change of style needs your confirmation.',
    "也可以直接用英文说（or just type in English）。": "You can also type in Chinese（也可以直接说中文）.",
    "本次存了 {count} 张画面。": "{count} picture{s} saved this time.",
    "退出助手不会自动停止车辆。": "Closing the assistant does not stop the car.",
    "GTA5 导航助手。直接说要去哪，例如「先去赌场，再去天文台」。说「停下」随时停车，Ctrl+C 退出。":
        'GTA5 navigation assistant. Say where to go, for example "go to the casino, then the observatory". '
        'Say "stop" to stop at any time. Ctrl+C quits.',
    "模型：": "Models: ",
    "未配置 API key，仅关键词模式": "no API key set, keyword mode only",
    "已连接游戏 {address}": "Connected to the game at {address}",
    "现在连不上游戏 {address}（游戏没开、mod 没加载或游戏暂停中）。我会在你下指令时再提示。":
        "Cannot reach the game at {address} (not running, mod not loaded, or paused). I will tell you again when you give a command.",
    "已退出。注意：退出不会让车停下，行程仍在游戏里继续。": "Closed. Note: this does not stop the car. The trip goes on in the game.",
    "测试保护？你和车不会受伤，不会被拉下车，车不会撞坏，警察不追，只在自动驾驶时有效。回车 开启 / N 不开 > ":
        "Test protection? You and the car cannot be hurt, nobody can pull you out, the car takes no damage and the police leave "
        "you alone, only while the autopilot is driving. Enter: on / N: off > ",
    "顺便存图？行驶中每 {seconds} 秒最多存一张画面和游戏实测数据，只存本地，用于以后测试看图。回车 存图 / N 不存 > ":
        "Save pictures as well? While driving, at most one picture with the game's measurements every {seconds} seconds, "
        "stored on this PC only, for testing vision later. Enter: save / N: do not save > ",
    "停车时看图帮车脱困？车停住 {still} 秒时，自动把 1 张截图和测到的周围车辆、行人发给百炼，问它车为什么停。"
    "看到门、墙这类东西挡路，就倒车换条路走。每小时约 {count} 张，可能计费。输入 YES 开启，回车跳过 > ":
        "Look at the screen when the car stands, to get it free? After {still} seconds, one picture and the measured cars and "
        "people nearby go to Alibaba Model Studio (Qwen), with the question why the car is standing. If something like a gate or "
        "a wall blocks the way, the car backs up and takes another one. About {count} pictures an hour. This may cost money. "
        "Type YES to turn it on, or press Enter to skip > ",
    "停车时看了 {count} 次图，回答在会话日志里。": "Looked at {count} stop{s}. The answers are in the session log.",
    "百炼连续拒绝了停车看图的请求，本次不再看。其他功能照常。":
        "Alibaba Model Studio kept refusing the pictures of the stops, so there are no more this time. Everything else goes on.",
    "存图失败，本次不再存图：{error}": "Could not save a picture, so no more are saved this time: {error}",
    "千问（百炼）地域 [回车 新加坡 / B 北京] > ": "Qwen (Alibaba Model Studio) region [Enter: Singapore / B: Beijing] > ",
    "请直接回车选新加坡，或输入 B 选北京。": "Press Enter for Singapore or type B for Beijing.",
}
