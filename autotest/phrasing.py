"""Asks a language model for other ways to say a line, then filters out those that changed its meaning."""
import re

from agent.gazetteer import norm
from agent.nlu import parse_tool_call


def _tool(name, field, item):
    return [{"type": "function", "function": {"name": name, "description": "提交结果", "parameters": {
        "type": "object", "properties": {field: {"type": "array", "items": {"type": item}}}, "required": [field]}}}]


def _call(llm, system, user, name, field, item):
    messages = [{"role": "system", "content": system + f"只调用一次 {name}。"}, {"role": "user", "content": user}]
    called, args = parse_tool_call(llm.chat(messages, _tool(name, field, item)))
    values = args.get(field) if called == name else None
    return values if isinstance(values, list) else []


def suggest(llm, step, count):
    """Returns (phrases, number rejected). Raises LLMError if the model cannot be reached."""
    vary, original = step["vary"], step["say"]
    known = [original] + step.get("variants", [])
    raw = _call(llm,
                "你在测试一个中文车载助手。玩家在游戏里打字，说法随意。请为给定的话写出意思完全相同的不同说法，"
                "彼此差别要大：口语、省略、倒装、带语气词、绕着说、常见错别字都可以。"
                "不要增加或去掉要求，不要改变条件，每句不超过 30 字。",
                f"意思：{vary['intent']}\n原话：{original}\n已有说法，不要重复：{'；'.join(known)}\n需要 {count + 2} 句。",
                "write_phrasings", "phrasings", "string")
    seen, phrases = {norm(k) for k in known}, []
    for text in raw:
        text = " ".join(text.split()) if isinstance(text, str) else ""
        if not 0 < len(text) <= 40 or norm(text) in seen:
            continue
        if not re.search(vary.get("keep", ""), text) or ("avoid" in vary and re.search(vary["avoid"], text)):
            continue
        seen.add(norm(text))
        phrases.append(text)
    if not phrases:
        return [], len(raw)
    same = _call(llm,
                 "你负责核对测试数据。逐句判断玩家说的话是否仍明确表达给定的意思，要求、条件和对象都不能变。"
                 "有歧义或拿不准就不算。返回符合的编号。",
                 f"意思：{vary['intent']}\n" + "\n".join(f"{i}. {p}" for i, p in enumerate(phrases, 1)),
                 "accept", "numbers", "integer")
    kept = [p for i, p in enumerate(phrases, 1) if i in same][:count]
    return kept, len(raw) - len(kept)
