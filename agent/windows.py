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
from .gazetteer import Gazetteer, norm
from .llm import ask_qwen_url, chain_from_env, LLMError
from .nlu import ask_llm, Context
from .roam import road_points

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
        name = key + '点'
        aliases = ['测试点' + key, '地点' + key]
        if key in gaz.places:
            raise ValueError('Duplicate id')
        gaz.places[key] = dict(coords, id=key, name=name, aliases=aliases,
                               category='实测', verified=True)
        for label in [name] + aliases:
            gaz._names.setdefault(norm(label), set()).add(key)
    return gaz


def keep_awake():
    """Windows would go to sleep after a while without input, in the middle of a long drive."""
    if os.name == 'nt':
        import ctypes
        continuous, system, display = 0x80000000, 1, 2
        ctypes.windll.kernel32.SetThreadExecutionState(continuous | system | display)   # until this program ends


def credentials():
    if not sys.stdin.isatty():
        raise SystemExit('请在本机交互式终端运行。')
    env = {k: os.environ[k] for k in ('DEEPSEEK_MODEL', 'QWEN_MODEL', 'LLM_ORDER', 'LLM_TIMEOUT') if k in os.environ}
    print('密钥输入时不显示，仅用于本次会话。直接回车跳过该服务。两项都留空可离线测试 Num6。')
    print('启动时每家会调用一次路线解析，输出无效时最多重试一次，可能产生 API 费用。')
    for key, label in [('DEEPSEEK_API_KEY','DeepSeek'), ('DASHSCOPE_API_KEY','Qwen 百炼')]:
        value = (os.getenv(key) or getpass.getpass(label + ' API Key > ')).strip()
        if value:
            env[key] = value
    if env.get('DASHSCOPE_API_KEY'):
        env['QWEN_BASE_URL'] = ask_qwen_url()
    return chain_from_env(env)


def failure(exc):
    if exc.kind == 'network':
        detail = exc.detail.lower()
        for token, reason in [('certificate_verify_failed', '证书验证失败'),
                              ('unexpected_eof', 'TLS 连接提前断开'),
                              ('getaddrinfo', '域名解析失败'),
                              ('10054', '连接被重置'), ('10061', '连接被拒绝')]:
            if token in detail:
                return 'network / ' + reason
        for token, reason in [('remote end closed', '远端连接关闭'), ('tunnel connection failed', '代理隧道失败'),
                              ('10060', '连接超时'), ('10051', '网络不可达'), ('ssl', 'TLS 通信异常')]:
            if token in detail:
                return 'network / ' + reason
        code = re.search(r'(?:winerror|errno) (\d+)', detail)
        return 'network / ' + ('系统错误 ' + code.group(1) if code else '未收到有效网络响应')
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


def select_models(gaz, record):
    chain = credentials()
    while chain.providers:
        valid = []
        for p in chain.providers:
            result = check(p, gaz)
            record(p.name + ' ' + result)
            if result == 'PASS':
                valid.append(p)
        if valid:
            chain.providers = valid
            return chain
        print('接口自检未通过。网络错误请检查网络或代理；HTTP 401 请核对密钥。')
        while True:
            choice = input('回车 重试（可能计费） / K 重填密钥 / O 离线模式 / Q 退出 > ').strip().lower()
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


def main():
    gaz = local_places()
    folder = TOOLS / 'logs'
    folder.mkdir(exist_ok=True)
    stamp = time.strftime('%Y%m%d-%H%M%S')
    report = folder / ('api-' + stamp + '.txt')

    def record(msg):
        print(msg, flush=True)
        with report.open('a', encoding='utf-8') as f:
            print(msg, file=f)

    record('GTA5 导航助手 | API 检测阶段不会发车')
    chain = select_models(gaz, record)
    if chain is None:
        return 1
    if chain.providers:
        print(' → '.join(p.name + ' / ' + p.model for p in chain.providers))
    else:
        record('离线关键词模式，不调用模型。可试「状态」。')
    def attempt(provider, error):
        status = log_status(error) if error else 'response'
        with report.open('a', encoding='utf-8') as f:
            print(time.strftime('%H:%M:%S'), provider.name, provider.model, status, file=f)

    vision, save_scenes, collector = None, False, None
    if os.getenv("GTA_VISION_START") == "1":
        from .collect import FOLDER, SceneCollector, wanted
        from .vision import start
        qwen = next((p for p in chain.providers if p.name == "qwen"), None)
        metrics = folder / ('vision-' + stamp + '.jsonl')
        vision = start(qwen, metrics)
        if vision:
            print("视觉统计日志", metrics)
            save_scenes = wanted()
    chain.on_attempt = attempt
    agent = Agent(gaz, chain if chain.providers else None, lambda s: print('\n导航> ' + s, flush=True),
                  log_path=str(folder / ('agent-' + stamp + '.jsonl')),
                  confirm=True, reconnect=True, dwell_s=4, game_input=True, preview_places=True, vision=vision,
                  road_points=road_points(folder))
    if save_scenes:
        collector = SceneCollector(vision, lambda: agent.client, FOLDER / stamp).start()
        print("行驶时会自动存图，位置", collector.folder)
    try:
        if agent.connect():
            record('TCP connected')
            agent.submit('状态')
        else:
            print('等待游戏连接，进入故事模式后会自动重试。')
            agent.start_reconnect()
        print('请保持游戏运行，切出时不要暂停。断线后自动重连，不重发旧指令。')
        if gaz.get('A') and gaz.get('B'):
            print('输入「先去B点，再回A点」，核对路线后输入「确认」。')
        else:
            print('A、B 点未采集齐全。可在两处停车后分别运行 python tools/smoke_test.py capture A 和 capture B，再重启助手。')
        print('可输入「状态」「停下」「退出」。想无人值守长跑，说「一直跑」或「随机跑3个小时」。')
        keep_awake()
        print('Num6 可说「慢慢开」「开快点」「运动模式」。切换风格需要确认。')
        while True:
            line = input('你> ').strip()
            if line == '退出':
                break
            if line:
                agent.submit(line)
    finally:
        if collector:
            collector.stop()
            print(f"本次存了 {collector.saved} 张画面。")
        if vision:
            vision.stop.set()
            vision.model.session.close()
        agent.close()
        print('退出助手不会自动停止车辆。')
    return 0


if __name__ == '__main__':
    try:
        sys.exit(main())
    except (KeyboardInterrupt, EOFError):
        pass
