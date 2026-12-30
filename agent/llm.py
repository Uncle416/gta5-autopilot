"""Minimal OpenAI-compatible chat client with provider fallback. Standard library only.

Configuration comes from environment variables (never put keys in code or in git):

    DEEPSEEK_API_KEY     DeepSeek key
    DASHSCOPE_API_KEY    Qwen (Alibaba Model Studio / 百炼) key. Keys are region-specific.
    LLM_ORDER            provider order, default "deepseek,qwen"
    DEEPSEEK_MODEL       default "deepseek-flash"
    DEEPSEEK_BASE_URL    default "https://api.deepseek.com"
    QWEN_MODEL           default "qwen-plus"
    QWEN_BASE_URL        default "https://dashscope-intl.aliyuncs.com/compatible-mode/v1" (Singapore)
                         (Beijing keys: https://dashscope.aliyuncs.com/compatible-mode/v1)
    LLM_TIMEOUT          seconds per provider attempt, default 12

Model names and endpoints change; the defaults were checked against the vendors'
docs on 2026-11-17. If a call fails with 400/404, check the model name first.
"""
import fnmatch
import http.client
import io
import ssl
import time
import json
import os
import re
import select
import socket
import threading
import urllib.parse
import urllib.error
import urllib.request

from .language import preferred, speaker

QWEN_SINGAPORE = "https://dashscope-intl.aliyuncs.com/compatible-mode/v1"
QWEN_BEIJING = "https://dashscope.aliyuncs.com/compatible-mode/v1"


def ask_qwen_url():
    """The one region question. Keys do not work across regions, so an unclear answer is asked again."""
    if os.getenv("QWEN_BASE_URL"):
        return os.environ["QWEN_BASE_URL"]
    t = speaker(preferred())
    while True:
        answer = input(t("千问（百炼）地域 [回车 新加坡 / B 北京] > ")).strip().lower()
        if answer in ("", "2", "i"):        # "2" and "I" meant Singapore in earlier versions
            return QWEN_SINGAPORE
        if answer == "b":
            return QWEN_BEIJING
        print(t("请直接回车选新加坡，或输入 B 选北京。"))


class LLMError(Exception):
    def __init__(self, kind, detail):
        super().__init__(f"{kind}: {detail}")
        self.kind = kind        # timeout | network | http | bad_response | not_configured
        self.detail = detail


def https_proxy(host):
    """The proxy for this host, or None. Matches the Windows exception list by name only.

    urllib would also look up the host's reverse DNS name before every request. On some networks
    that stalls for about 5 s each time (measured 2026-12-24).
    """
    proxy = urllib.request.getproxies().get("https")
    if not proxy:
        return None
    if os.name != "nt" or urllib.request.getproxies_environment():
        return None if urllib.request.proxy_bypass(host) else proxy
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                            r"Software\Microsoft\Windows\CurrentVersion\Internet Settings") as key:
            exceptions = str(winreg.QueryValueEx(key, "ProxyOverride")[0]).split(";")
    except OSError:
        exceptions = []
    names = [e.strip().lower() for e in exceptions if e.strip()]
    return None if any(fnmatch.fnmatchcase(host.lower(), e) for e in names) else proxy


class Connection(http.client.HTTPSConnection):
    """Only reconnect before HTTP request bytes are sent. Never replay a paid POST."""
    attempts = 2

    def connect(self):
        start = time.monotonic()
        for attempt in range(self.attempts):
            try:
                return super().connect()
            except ssl.SSLCertVerificationError:
                raise
            # Windows reports some broken TLS handshakes as FileNotFoundError.
            except (ssl.SSLEOFError, ConnectionError, FileNotFoundError, socket.gaierror, TimeoutError):
                if self.sock is not None:
                    self.sock.close()
                    self.sock = None
                if attempt == self.attempts - 1 or time.monotonic() - start > 6:
                    raise
                time.sleep(.45 * (attempt + 1))


class Session:
    """One persistent HTTPS channel to one provider, kept for 60 s (both vendors held 75 s idle, 2026-12-24). Not thread-safe: Provider lends it to one call at a time."""
    def __init__(self, attempts=2):
        self.attempts = attempts    # connection attempts, not requests
        self.conn = None

    def open(self, req, timeout):
        target = urllib.parse.urlsplit(req.full_url)
        if target.scheme != "https":
            return urllib.request.urlopen(req, timeout=timeout)     # a local model server
        if self.conn:
            sock = self.conn.sock
            if (not sock or self.host != target.netloc or
                    time.monotonic() - self.last > 60 or select.select([sock], [], [], 0)[0]):
                self.close()
        if not self.conn:
            proxy = https_proxy(target.hostname)
            if proxy:
                endpoint = urllib.parse.urlsplit(proxy if "://" in proxy else "http://" + proxy)
                if endpoint.scheme != "http" or endpoint.username or not endpoint.hostname:
                    return urllib.request.urlopen(req, timeout=timeout)
                self.conn = Connection(endpoint.hostname, endpoint.port or 80, timeout=timeout)
                self.conn.set_tunnel(target.hostname, target.port or 443)
            else:
                self.conn = Connection(target.netloc, timeout=timeout)
            self.conn.attempts = self.attempts
            self.host = target.netloc
        try:
            self.conn.request(req.get_method(), req.selector, req.data, dict(req.header_items()))
            response = self.conn.getresponse()
            rejected = response.read() if response.status >= 300 else None
        except Exception:
            self.close()
            raise
        self.last = time.monotonic()
        if rejected is not None:    # read already, so the reason survives closing the connection
            raise urllib.error.HTTPError(req.full_url, response.status, response.reason, response.headers,
                                         io.BytesIO(rejected))
        return response

    def close(self):
        if self.conn:
            self.conn.close()
            self.conn = None


def fields(reply):
    """The JSON object in a reply, {} if there is none."""
    match = re.search(r"\{[\s\S]*\}", reply)
    try:
        return json.loads(match.group()) if match else {}
    except ValueError:
        return {}


class Provider:
    def __init__(self, name, base_url, api_key, model, timeout=12.0, extra_body=None,
                 tool_choice="auto"):
        self.tool_choice = tool_choice
        self.extra_body = dict(extra_body or {})    # vendor-specific request fields
        self.last_usage = {}
        self.session = Session(attempts=5 if name == "vision" else 2)
        self._session_lock = threading.Lock()
        self.name, self.base_url, self.api_key, self.model, self.timeout = name, base_url.rstrip("/"), api_key, model, timeout

    def _send(self, req):
        if self.name == "vision" and not req.full_url.startswith("https:"):
            raise ValueError("Vision requires HTTPS")
        # A newer question must not wait for a dropped one, so an overlapping call gets its own connection.
        shared = self._session_lock.acquire(blocking=False)
        session = self.session if shared else Session(self.session.attempts)
        reusable = False
        try:
            with session.open(req, timeout=self.timeout) as resp:
                raw = resp.read()
            reusable = shared
            return raw
        except urllib.error.HTTPError:
            reusable = shared       # a complete answer, only not the wanted one
            raise
        finally:
            if not reusable:
                session.close()
            if shared:
                self._session_lock.release()

    def chat(self, messages, tools=None):
        """Returns the assistant message dict: {'content': str|None, 'tool_calls': [...]|None}."""
        self.last_usage = {}
        body = {"model": self.model, "messages": messages, "temperature": 0.1, "max_tokens": 600, "stream": False,
                **self.extra_body}
        if tools:
            body["tools"] = tools
            body["tool_choice"] = self.tool_choice
        req = urllib.request.Request(
            self.base_url + "/chat/completions",
            data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
            headers={"Content-Type": "application/json", "Authorization": "Bearer " + self.api_key},
            method="POST")
        try:
            raw = self._send(req).decode("utf-8", errors="replace")
        except urllib.error.HTTPError as e:
            detail = ""
            try:
                detail = e.read().decode("utf-8", errors="replace")[:300]
            except Exception:
                pass
            raise LLMError("http", f"{self.name} HTTP {e.code} {detail}") from None
        except (socket.timeout, TimeoutError):
            raise LLMError("timeout", f"{self.name} no answer within {self.timeout}s") from None
        except urllib.error.URLError as e:
            if isinstance(e.reason, (socket.timeout, TimeoutError)):
                raise LLMError("timeout", f"{self.name} no answer within {self.timeout}s") from None
            raise LLMError("network", f"{self.name} {e.reason}") from None
        except (OSError, http.client.HTTPException) as e:
            raise LLMError("network", f"{self.name} {e}") from None
        try:
            data = json.loads(raw)
            usage = data.get("usage") if isinstance(data, dict) else None
            if isinstance(usage, dict):
                self.last_usage = {k: usage[k] for k in ("prompt_tokens", "completion_tokens", "total_tokens")
                                   if type(usage.get(k)) is int and usage[k] >= 0}
            message = data["choices"][0]["message"]
            if not isinstance(message, dict):
                raise TypeError("message is not an object")
            return message
        except (ValueError, KeyError, IndexError, TypeError) as e:
            raise LLMError("bad_response", f"{self.name} unexpected body: {e}: {raw[:200]}") from None


class LLMChain:
    """Try each provider in order; raise the last error if all fail."""

    def __init__(self, providers):
        self.providers = list(providers)
        self.last_used = None
        self.on_attempt = None
        self.qwen = None        # for looking at pictures, also when it did not pass the test as a navigation model

    def _report(self, provider, error):
        if self.on_attempt is not None:
            try:
                self.on_attempt(provider, error)
            except OSError:
                pass

    def chat(self, messages, tools=None):
        if not self.providers:
            raise LLMError("not_configured", "no API key set (DEEPSEEK_API_KEY or DASHSCOPE_API_KEY)")
        last = None
        for provider in self.providers:
            try:
                message = provider.chat(messages, tools)
                self.last_used = provider.name
                self._report(provider, None)
                return message
            except LLMError as e:
                self._report(provider, e)
                last = e
        raise last


def chain_from_env(env=None):
    env = os.environ if env is None else env
    timeout = float(env.get("LLM_TIMEOUT", "12"))
    available = {}
    if env.get("DEEPSEEK_API_KEY"):
        available["deepseek"] = Provider(
            "deepseek", env.get("DEEPSEEK_BASE_URL", "https://api.deepseek.com"),
            env["DEEPSEEK_API_KEY"], env.get("DEEPSEEK_MODEL", "deepseek-flash"), timeout,
            # Thinking is on by default and then requires reasoning_content to be echoed with
            # tool calls (HTTP 400 otherwise). The scene turn builds its tool call locally.
            # "required" is only accepted with thinking off. It avoids plain-text replies and a retry.
            extra_body={"thinking": {"type": "disabled"}}, tool_choice="required")
    if env.get("DASHSCOPE_API_KEY"):
        available["qwen"] = Provider(
            "qwen", env.get("QWEN_BASE_URL") or QWEN_SINGAPORE,
            env["DASHSCOPE_API_KEY"], env.get("QWEN_MODEL", "qwen-plus"), timeout)
    order = [n.strip() for n in env.get("LLM_ORDER", "deepseek,qwen").split(",") if n.strip()]
    return LLMChain([available[n] for n in order if n in available])
