"""Asks a language model for other ways to say a line, then filters out those that changed its meaning."""
import re

from agent.gazetteer import norm
from agent.nlu import CHINESE, parse_tool_call


def _tool(name, field, item):
    return [{"type": "function", "function": {"name": name, "description": "提交结果", "parameters": {
        "type": "object", "properties": {field: {"type": "array", "items": {"type": item}}}, "required": [field]}}}]


def _call(llm, system, user, name, field, item):
    messages = [{"role": "system", "content": system + f"只调用一次 {name}。"}, {"role": "user", "content": user}]
    called, args = parse_tool_call(llm.chat(messages, _tool(name, field, item)))
    values = args.get(field) if called == name else None
    return values if isinstance(values, list) else []


def suggest(llm, step, count, attempts=2):
    """Returns (phrases, rejected). Tries again if too few survive. Raises LLMError if the model fails."""
    vary, kept, rejected = step["vary"], [], []
    known = [step["say"]] + step.get("variants", [])
    language, limit = ("中文", "30 字") if CHINESE.search(step["say"]) else ("英文", "20 个词，全部用英文写")
    for _ in range(attempts):
        raw = _call(llm,
                    f"你在测试一个{language}车载助手。玩家在游戏里打字，说法随意。请为给定的话写出意思完全相同的不同说法，"
                    "彼此差别要大：口语、省略、倒装、带语气词、绕着说、常见错别字都可以。"
                    f"不要增加或去掉要求，不要改变条件，每句不超过 {limit}。",
                    f"意思：{vary['intent']}\n原话：{step['say']}\n已有说法，不要重复：{'；'.join(known + kept + rejected)}\n"
                    f"需要 {count - len(kept) + 2} 句。", "write_phrasings", "phrasings", "string")
        seen, fresh = {norm(k) for k in known + kept + rejected}, []
        for text in raw:
            text = " ".join(text.split()) if isinstance(text, str) else ""
            if not text or norm(text) in seen:
                continue
            seen.add(norm(text))
            usable = (len(text) <= (40 if language == "中文" else 120) and bool(CHINESE.search(text)) == (language == "中文")
                      and re.search(vary.get("keep", ""), text, re.I)
                      and not ("avoid" in vary and re.search(vary["avoid"], text, re.I)))
            (fresh if usable else rejected).append(text)
        if fresh:
            numbers = _call(llm,
                            "你负责核对测试数据。逐句判断玩家说的话是否仍表达给定的意思。口语、省略和语气不影响判断；"
                            "多了或少了要求、条件或对象变了、像是在提问或拒绝，才算不符合。返回符合的编号。",
                            f"意思：{vary['intent']}\n原话：{step['say']}\n"
                            + "\n".join(f"{i}. {p}" for i, p in enumerate(fresh, 1)), "accept", "numbers", "integer")
            same = {str(n) for n in numbers}
            for i, text in enumerate(fresh, 1):
                (kept if str(i) in same else rejected).append(text)
        if len(kept) >= count:
            break
    return kept[:count], rejected
