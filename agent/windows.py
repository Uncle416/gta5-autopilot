"""Windows session launcher. Run python -m agent.windows from the repository root."""
import getpass
import json
import math
import os
import re
import sys
import time
from pathlib import Path

from .core import Agent
from .gazetteer import Gazetteer
from .language import preferred, speaker
from .llm import ask_qwen_url, chain_from_env, LLMError
from .nlu import ask_llm, Context
from .roam import from_logs

TOOLS = Path(__file__).resolve().parents[1] / 'tools'
PROMPT = '先去B点，再回A点'


def local_places(path=TOOLS / 'captured_places.json'):
    gaz = Gazetteer()
    data = json.loads(path.read_text(encoding='utf-8-sig')) if path.exists() else {}
    for key in ('A', 'B'):
        if key not in data:
            continue
        coords = {k: float(data[key][k]) for k in 'xyz'}
        if not all(math.isfinite(x) for x in coords.values()):
            raise ValueError('Invalid capture')
        if key in gaz.places:
            raise ValueError('Duplicate id')
        gaz.add(dict(coords, id=key, name=key + '点', en='Point ' + key, category='实测', verified=True,
                     aliases=['测试点' + key, '地点' + key, 'Test point ' + key, 'Spot ' + key]))
    return gaz


def keep_awake():
    """Windows would go to sleep after a while without input, in the middle of a long drive."""
    if os.name == 'nt':
        import ctypes
        continuous, system, display = 0x80000000, 1, 2
        ctypes.windll.kernel32.SetThreadExecutionState(continuous | system | display)   # until this program ends


def stay_awake(agent):
    """The same for the assistant that runs with the game, but only while the car is driving itself."""
    while not agent._stop.wait(30):
        client = agent.client
        state = client and client.last_state or {}
        if state.get("nav") == "driving" and state.get("autopilot") and time.monotonic() - client.last_state_at < 5:
            import ctypes
            ctypes.windll.kernel32.SetThreadExecutionState(1 | 2)       # starts the countdown to sleep again


def credentials():
    t = speaker(preferred())
    if not sys.stdin.isatty():
        raise SystemExit(t('请在本机交互式终端运行。'))
    env = {k: os.environ[k] for k in ('DEEPSEEK_MODEL', 'QWEN_MODEL', 'LLM_ORDER', 'LLM_TIMEOUT') if k in os.environ}
    print(t('密钥输入时不显示，仅用于本次会话，千问的密钥看图也用。直接回车跳过该服务。两项都留空可离线测试 Num6。'))
    print(t('启动时每家会调用一次路线解析，输出无效时最多重试一次，可能产生 API 费用。'))
    for key, label in [('DEEPSEEK_API_KEY','DeepSeek'), ('DASHSCOPE_API_KEY', t('Qwen 百炼'))]:
        value = (os.getenv(key) or getpass.getpass(label + ' API Key > ')).strip()
        if value:
            env[key] = value
    if env.get('DASHSCOPE_API_KEY'):
        env['QWEN_BASE_URL'] = ask_qwen_url()
    return chain_from_env(env)


# The first one that occurs in the error message counts.
NETWORK_REASONS = [('certificate_verify_failed', '证书验证失败'), ('unexpected_eof', 'TLS 连接提前断开'),
                   ('getaddrinfo', '域名解析失败'), ('10054', '连接被重置'), ('10061', '连接被拒绝'),
                   ('remote end closed', '远端连接关闭'), ('tunnel connection failed', '代理隧道失败'),
                   ('10060', '连接超时'), ('10051', '网络不可达'), ('ssl', 'TLS 通信异常')]


def failure(exc):
    if exc.kind == 'network':
        t, detail = speaker(preferred()), exc.detail.lower()
        code = re.search(r'(?:winerror|errno) (\d+)', detail)
        other = t('系统错误 {code}', code=code.group(1)) if code else t('未收到有效网络响应')
        return 'network / ' + next((t(reason) for token, reason in NETWORK_REASONS if token in detail), other)
    status = re.search(r'HTTP (\d{3})', exc.detail)
    return status.group(0) if status else exc.kind


def log_status(exc):
    """failure() plus the server's explanation of a rejected request. Local log only.

    Limited to 400: a 401 body can echo part of the API key.
    """
    status = failure(exc)
    if status != 'HTTP 400':
        return status
    body = ' '.join(exc.detail.partition('HTTP 400')[2].split())
    return status + (' ' + body if body else '')


def check(provider, gaz):
    try:
        prompt, expected = PROMPT, ['B', 'A']
        if not all(gaz.get(key) for key in expected):
            prompt, expected = '先去钻石赌场，再去伽利略天文台', ['casino', 'observatory']
        d = ask_llm(prompt, Context(), gaz, provider)
        return 'PASS' if d.kind == 'route' and d.stops == expected else 'route_mismatch'
    except LLMError as exc:
        return failure(exc)
    except Exception as exc:
        return type(exc).__name__


def another_key(provider):
    """Qwen rejected its key, which is asked for only once: let the user type another one now."""
    t = speaker(preferred())
    key = getpass.getpass(t('千问不认这个密钥。重新输入，或直接回车不用千问 > ')).strip()
    if key:
        provider.api_key, provider.base_url = key, ask_qwen_url()
    return bool(key)


def select_models(gaz, record):
    chain = credentials()
    while chain.providers:
        valid = []
        chain.qwen = next((p for p in chain.providers if p.name == 'qwen'), None)
        for p in chain.providers:
            result = check(p, gaz)
            record(p.name + ' ' + result)
            while p is chain.qwen and result == 'HTTP 401' and another_key(p):
                result = check(p, gaz)
                record(p.name + ' ' + result)
            if result == 'PASS':
                valid.append(p)
            elif p is chain.qwen and result == 'HTTP 401':
                chain.qwen = None       # looking at the screen would only use the same rejected key
        if valid:
            chain.providers = valid
            return chain
        t = speaker(preferred())
        print(t('接口自检未通过。网络错误请检查网络或代理；HTTP 401 请核对密钥。'))
        while True:
            choice = input(t('回车 重试（可能计费） / K 重填密钥 / O 离线模式 / Q 退出 > ')).strip().lower()
            if choice in ('', 'r'):
                break
            if choice == 'k':
                chain = credentials()
                break
            if choice == 'o':
                chain.providers = []
                return chain
            if choice == 'q':
                return None
    return chain


def protected():
    """In normal play the car and its driver can be hurt. A test drive that nobody watches would end there."""
    question = speaker(preferred())('测试保护？你和车不会受伤，不会被拉下车，车不会撞坏，警察不追，只在自动驾驶时有效。回车 开启 / N 不开 > ')
    return input(question).strip().lower() != 'n'


def main():
    lang = preferred()
    t = speaker(lang)
    gaz = local_places()
    folder = TOOLS / 'logs'
    folder.mkdir(exist_ok=True)
    stamp = time.strftime('%Y%m%d-%H%M%S')
    report = folder / ('api-' + stamp + '.txt')

    def record(msg):
        print(msg, flush=True)
        with report.open('a', encoding='utf-8') as f:
            print(msg, file=f)

    record(t('GTA5 导航助手 | API 检测阶段不会发车'))
    chain = select_models(gaz, record)
    if chain is None:
        return 1
    if chain.providers:
        print(' → '.join(p.name + ' / ' + p.model for p in chain.providers))
    else:
        record(t('离线关键词模式，不调用模型。可试「状态」。'))
    def attempt(provider, error):
        status = log_status(error) if error else 'response'
        with report.open('a', encoding='utf-8') as f:
            print(time.strftime('%H:%M:%S'), provider.name, provider.model, status, file=f)

    protect = protected()
    vision, save_scenes, watch_stops, collector, watch = None, False, False, None, None
    if os.getenv("GTA_VISION_START") == "1":
        from . import standing
        from .collect import FOLDER, Album, SceneCollector, wanted
        from .survey import Survey
        from .vision import start
        metrics = folder / ('vision-' + stamp + '.jsonl')
        vision = start(chain.qwen, metrics)
        if vision:
            print(t("视觉统计日志"), metrics)
            save_scenes, watch_stops = wanted(), standing.wanted()
    chain.on_attempt = attempt
    agent = Agent(gaz, chain if chain.providers else None, lambda s: print('\n' + t('导航> ') + s, flush=True),
                  log_path=str(folder / ('agent-' + stamp + '.jsonl')),
                  confirm=True, reconnect=True, dwell_s=4, game_input=True, preview_places=True, vision=vision,
                  roads=from_logs(folder), lang=lang, protect=protect,
                  survey=Survey(vision, FOLDER / stamp / "places") if vision else None)
    if vision:
        album = Album(FOLDER / stamp)
        if save_scenes:
            collector = SceneCollector(vision, lambda: agent.client, album).start()
        if watch_stops:
            watch = standing.StandWatch(vision, lambda: agent.client, album, agent.get_free).start()
        if collector or watch:
            print(t("行驶时会自动存图，位置"), album.folder)
    try:
        if agent.connect():
            record('TCP connected')
            agent.submit(t('状态'))
        else:
            print(t('等待游戏连接，进入故事模式后会自动重试。'))
            agent.start_reconnect()
        print(t('请保持游戏运行，切出时不要暂停。断线后自动重连，不重发旧指令。'))
        if gaz.get('A') and gaz.get('B'):
            print(t('输入「先去B点，再回A点」，核对路线后输入「确认」。'))
        else:
            print(t('A、B 点未采集齐全。可在两处停车后分别运行 python tools/smoke_test.py capture A 和 capture B，再重启助手。'))
        print(t('可输入「状态」「停下」「退出」。想无人值守长跑，说「一直跑」或「随机跑3个小时」。'))
        keep_awake()
        print(t('Num6 可说「慢慢开」「开快点」「运动模式」。切换风格需要确认。'))
        print(t('也可以直接用英文说（or just type in English）。'))
        while True:
            line = input(t('你> ')).strip()
            if line.lower() in ('退出', 'exit', 'quit'):
                break
            if line:
                agent.submit(line)
    finally:
        if collector:
            collector.stop()
            print(t("本次存了 {count} 张画面。", count=collector.saved))
        if watch:
            watch.stop()
            print(t("停车时看了 {count} 次图，回答在会话日志里。", count=watch.asked))
        if vision:
            vision.stop.set()
            vision.model.session.close()
        agent.close()
        print(t('退出助手不会自动停止车辆。'))
    return 0


if __name__ == '__main__':
    try:
        sys.exit(main())
    except (KeyboardInterrupt, EOFError):
        pass
