"""Single source of truth for place names and coordinates.

The LLM only ever handles place ids. Coordinates come from here and nowhere else.
"""
import difflib
import json
import os
import re
from functools import lru_cache

DEFAULT_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "places.json")


@lru_cache(4096)
def norm(text):
    """Drop whitespace, punctuation and case. Each Latin word gets a capital, so 'Port' is not found in 'Airport'."""
    words = re.findall(r"[a-z0-9]+|[^\W_a-z0-9]+", re.sub("['’]", "", str(text).lower()))
    return "".join(w.capitalize() if w.isascii() else w for w in words)


@lru_cache(4096)
def clauses(text):
    """norm() for whole sentences. Commas and new lines stay as '|': '市中心、服装店' is not the place '市中心服装店'."""
    return "|".join(filter(None, map(norm, re.split(r"[,，、;；:：。!！?？\n]+", text))))


@lru_cache(4096)
def forms(name):
    """Normalized spellings of a name: 'Maze Bank' may be typed as 'mazebank'."""
    return frozenset((norm(name), norm(re.sub(r"[\W_]+", "", name))))


GOES_ON = re.compile("(?!e?s(?![a-z]))[a-z]")       # the Latin word is longer, and not just a plural


def find(word, text, start=0):
    """Where a normalized word occurs in a normalized text, or -1. 'Fib' is not in 'Fiber', 'Beach' is in 'Beaches'."""
    at = text.find(word, start)
    while at >= 0 and word[-1].isascii() and GOES_ON.match(text, at + len(word)):
        at = text.find(word, at + 1)
    return at


class Gazetteer:
    def __init__(self, path=DEFAULT_PATH):
        self.path = path
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        self._raw = data
        self.places = {}
        self._names = {}        # normalized name/alias -> set of ids
        for p in data["places"]:
            self.add(p)
        self.ambiguous = data.get("ambiguous", [])
        for group in self.ambiguous:
            for cid in group["candidates"] + ([group["default"]] if group.get("default") else []):
                if cid not in self.places:
                    raise ValueError(f"ambiguous group refers to unknown place: {cid}")

    def add(self, place):
        if place["id"] in self.places:
            raise ValueError(f"duplicate place id: {place['id']}")
        self.places[place["id"]] = place
        for form in {f for n in self.names_of(place["id"]) for f in forms(n)}:
            self._names.setdefault(form, set()).add(place["id"])

    def is_name(self, text):
        """True if the text is nothing but a place name."""
        return norm(text) in self._names

    def get(self, place_id):
        return self.places.get(place_id)

    def name(self, place_id, lang="zh"):
        p = self.places.get(place_id)
        return (lang == "en" and p.get("en") or p["name"]) if p else str(place_id)

    def stop(self, place_id, lang="zh"):
        """Protocol 'stop' object for set_route."""
        p = self.places[place_id]
        return {"id": p["id"], "name": self.name(place_id, lang), "x": float(p["x"]), "y": float(p["y"]), "z": float(p["z"])}

    def names_of(self, place_id):
        p = self.places[place_id]
        return [n for n in (p["name"], p.get("en"), *p.get("aliases", [])) if n]

    def mentioned_literally(self, place_id, text):
        """True if the text contains this place's own name or one of its aliases."""
        return bool(self._own_names_in(place_id, clauses(text)))

    def _own_names_in(self, place_id, normalized_text):
        """This place's names in the text. '丘马什服装店' does not name the beach called '丘马什'."""
        names = {f for n in self.names_of(place_id) for f in forms(n)}
        return [n for n in names if self._stands_alone(n, normalized_text)]

    def _stands_alone(self, word, normalized_text):
        """True if the word occurs outside longer place names."""
        if find(word, normalized_text) < 0:
            return False
        for name in sorted((k for k in self._names if word in k and k != word), key=len, reverse=True):
            normalized_text = normalized_text.replace(name, "|")
        return find(word, normalized_text) >= 0

    def pick(self, text, options):
        """The one option singled out by the text ('小首尔那家'), or None."""
        t = clauses(text)
        terms = [w for g in self.ambiguous if set(options) & set(g["candidates"]) for w in g["terms"]]
        group = {"candidates": options, "terms": terms}
        named = [pid for pid in options if any(self._stands_alone(q, t) for q in self.qualifiers(pid, group))]
        return named[0] if len(named) == 1 else None

    def ambiguity_for(self, place_id, text):
        """If the text only uses a generic word ('医院') that could mean several places
        including this one, return that group; otherwise None."""
        t = clauses(text)
        # A specific alias was used ('桑迪海岸医院' contains '医院' but is not ambiguous).
        generic = {f for g in self.ambiguous for term in g["terms"] for f in forms(term)}
        if any(n not in generic for n in self._own_names_in(place_id, t)):
            return None
        for group in self.ambiguous:
            if place_id not in group["candidates"]:
                continue
            if self.terms_in(group, t):
                if self._qualified(place_id, group, t):
                    # '机场那家改车王': the generic word is narrowed down to this one place.
                    return None
                return group
        return None

    @staticmethod
    def terms_in(group, normalized_text):
        """The group's generic words that occur in the text."""
        return [term for term in group["terms"] if any(find(f, normalized_text) >= 0 for f in forms(term))]

    @staticmethod
    def term(group, text, lang="zh"):
        """The word the user used for this kind of place, or the usual one in that language."""
        usual = next((w for w in group["terms"] if w.isascii() == (lang == "en")), group["terms"][0])
        return next(iter(Gazetteer.terms_in(group, clauses(text))), usual)

    # Words allowed between a qualifier and the generic word: '机场改车王', '机场的改车王',
    # '机场那家改车王'. Anything else ('先去机场再去改车王') is two separate places, not one.
    QUALIFIER_LINKS = ("", "的", "那家", "这家", "那个", "这个", "那边的", "旁边的", "附近的", "边上的", "s")
    # English also says it the other way round: 'the mod shop at the airport'.
    REVERSED_LINK = "(?:e?s)?(?:Over|Up|Down|Out)?(?:In|At|Near|By|On|From|Of)?(?:The)?"

    def qualifiers(self, place_id, group):
        """Words that single this place out within an ambiguous group: the part in brackets
        ('洛圣都改车王（机场）' -> '机场') or what comes before a generic word in a name or alias
        ('桑迪海岸医院' -> '桑迪海岸'). Words shared with another candidate are dropped."""
        def own(pid):
            found = set()
            for n in self.names_of(pid):
                m = re.search(r"[（(]([^）)]+)[）)]", n)
                if m:
                    found.add(norm(m.group(1)))
                nn = norm(n)
                for term in group["terms"]:
                    nt = norm(term)
                    if nt and nn.endswith(nt) and len(nn) > len(nt):
                        found.add(nn[: -len(nt)])
            return {q for q in found if len(q) >= 2}

        mine = own(place_id)
        others = set()
        for cid in group["candidates"]:
            if cid != place_id:
                others |= own(cid)
        return mine - others

    def _qualified(self, place_id, group, normalized_text):
        for q in self.qualifiers(place_id, group):
            for word in {f for term in group["terms"] for f in forms(term)}:
                if any(q + link + word in normalized_text for link in self.QUALIFIER_LINKS):
                    return True
                if q.isascii() and re.search(re.escape(word) + self.REVERSED_LINK + re.escape(q), normalized_text):
                    return True
        return False

    def same_kind(self, phrase):
        """'市中心便利店' is not a known place, but it is a convenience store: all of those, or []."""
        t = norm(phrase)
        for group in self.ambiguous:
            if any(t.endswith(norm(term)) or term.isascii() for term in self.terms_in(group, t)):
                return list(group["candidates"])
        return []

    def search(self, query, limit=4):
        """Closest place ids for a free-text name the user used. Never invents a match."""
        q = norm(re.sub("^(?:the|a|an) ", "", query.strip().lower()))
        if not q:
            return []
        scored = {}
        # Unrelated English words share more letters than unrelated Chinese ones.
        enough = .75 if q.isascii() else .6
        for key, ids in self._names.items():
            if q == key:
                score = 1.0
            elif q in key or key in q:
                score = 0.75 + 0.2 * min(len(q), len(key)) / max(len(q), len(key))
            else:
                score = difflib.SequenceMatcher(None, q, key).ratio()
            for pid in ids:
                scored[pid] = max(scored.get(pid, 0.0), score)
        ranked = sorted(scored.items(), key=lambda kv: -kv[1])
        return [pid for pid, score in ranked if score >= enough][:limit]

    def find_in_text(self, text):
        """Places whose name/alias literally occurs in the text, in order of appearance.
        Used only as the degraded mode when no LLM is available. Returns (place_ids, ambiguous_groups)."""
        t = clauses(text)
        hits = []  # (position, -length, ids)
        words = list(self._names.items())
        words += [(form, group) for group in self.ambiguous for term in group["terms"] for form in forms(term)]
        for word, target in words:
            start = find(word, t)
            while start != -1:
                hits.append((start, -len(word), start + len(word), target))
                start = find(word, t, start + 1)
        generic_groups = []
        hits.sort(key=lambda h: (h[0], h[1]))
        out, covered_until = [], 0
        for start, _neg, end, target in hits:
            if start < covered_until:
                continue  # inside a longer match that started earlier
            covered_until = end
            if isinstance(target, dict):
                if target.get("default"):
                    out.append(target["default"])
                else:
                    generic_groups.append(target)
            elif len(target) == 1:
                out.append(next(iter(target)))
            else:
                generic_groups.append({"terms": ["该名称", "that name"], "candidates": sorted(target), "default": None})
        return out, generic_groups

    def prompt_table(self):
        """Compact listing for the system prompt."""
        rows = []
        for p in self.places.values():
            aliases = "、".join(p.get("aliases", []))
            rows.append(f"{p['id']} | {p['name']} | {p.get('en', '')} | {aliases} | {p['category']}")
        return "\n".join(rows)

    def ambiguity_table(self):
        rows = []
        for g in self.ambiguous:
            cands = "、".join(f"{c}({self.name(c)})" for c in g["candidates"])
            default = f"；用户没说清时默认 {g['default']}" if g.get("default") else "；用户没说清时必须追问"
            rows.append(f"「{'/'.join(g['terms'])}」可能指：{cands}{default}")
        return "\n".join(rows)

    def set_coordinates(self, place_id, x, y, z):
        """Record in-game captured coordinates and mark the place verified. Rewrites the JSON file."""
        if place_id not in self.places:
            raise KeyError(place_id)
        for p in self._raw["places"]:
            if p["id"] == place_id:
                p.update(x=round(float(x), 1), y=round(float(y), 1), z=round(float(z), 1), verified=True)
        lines = ["{", f'  "_note": {json.dumps(self._raw.get("_note", ""), ensure_ascii=False)},', '  "places": [']
        ps, amb = self._raw["places"], self._raw.get("ambiguous", [])
        lines += ["    " + json.dumps(p, ensure_ascii=False) + ("," if i < len(ps) - 1 else "") for i, p in enumerate(ps)]
        lines += ["  ],", '  "ambiguous": [']
        lines += ["    " + json.dumps(a, ensure_ascii=False) + ("," if i < len(amb) - 1 else "") for i, a in enumerate(amb)]
        lines += ["  ]", "}"]
        tmp = self.path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            f.write("\n".join(lines) + "\n")
        os.replace(tmp, self.path)
