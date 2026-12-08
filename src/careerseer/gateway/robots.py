"""robots.txt parsing and matching per RFC 9309 (design section 19).

Generic web fetches obey robots.txt. Rules come from the groups whose user-agent matches the
product token `careerseer`, or else the `*` groups. The longest matching path pattern wins and
`allow` wins a tie; `*` matches any sequence and a trailing `$` anchors the end. A missing
robots.txt (4xx) allows everything; an unreachable one (5xx, network error) disallows all.
Lines other than user-agent, allow and disallow (sitemap, crawl-delay, ...) are ignored.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from urllib.parse import urlsplit

from careerseer.urls import normalize_percent

MAX_ROBOTS_BYTES = 500 * 1024
_PATTERN_SAFE = "/:@!$&'()*+,;=-._~?"


@dataclass(frozen=True, slots=True)
class _Rule:
    allow: bool
    pattern: str
    regex: re.Pattern[str]


@dataclass(slots=True)
class _Group:
    agents: list[str] = field(default_factory=list)
    rules: list[_Rule] = field(default_factory=list)


def _compile(pattern: str) -> re.Pattern[str]:
    anchored = pattern.endswith("$")
    body = pattern[:-1] if anchored else pattern
    regex = ".*".join(re.escape(piece) for piece in body.split("*"))
    return re.compile(regex + (r"\Z" if anchored else ""))


def _normalise_pattern(value: str) -> str:
    return normalize_percent(value, safe=_PATTERN_SAFE)


class RobotsPolicy:
    """The parsed rules that apply to CareerSeer on one host."""

    def __init__(self, rules: list[_Rule], *, allow_all: bool = False, deny_all: bool = False):
        self._rules = rules
        self._allow_all = allow_all
        self._deny_all = deny_all

    @classmethod
    def allow_all(cls) -> RobotsPolicy:
        """A policy for hosts without robots.txt (4xx)."""
        return cls([], allow_all=True)

    @classmethod
    def deny_all(cls) -> RobotsPolicy:
        """A policy for hosts whose robots.txt is unreachable (5xx, network error)."""
        return cls([], deny_all=True)

    @classmethod
    def from_status(cls, status: int, body: bytes, token: str) -> RobotsPolicy:
        """Build the policy from a robots.txt fetch result (RFC 9309 section 2.3.1)."""
        if 200 <= status < 300:
            return cls.parse(body[:MAX_ROBOTS_BYTES].decode("utf-8", errors="replace"), token)
        if 400 <= status < 500:
            return cls.allow_all()
        return cls.deny_all()

    @classmethod
    def parse(cls, text: str, token: str) -> RobotsPolicy:
        """Parse robots.txt `text` and keep the rules for product `token`."""
        groups: list[_Group] = []
        current: _Group | None = None
        in_agents = False
        for raw_line in text.splitlines():
            line = raw_line.split("#", 1)[0].strip()
            if ":" not in line:
                continue
            key, value = (part.strip() for part in line.split(":", 1))
            key = key.lower()
            if key == "user-agent":
                if current is None or not in_agents:
                    current = _Group()
                    groups.append(current)
                current.agents.append(value.lower())
                in_agents = True
            elif key in {"allow", "disallow"} and current is not None:
                in_agents = False
                if value:
                    pattern = _normalise_pattern(value)
                    current.rules.append(_Rule(key == "allow", pattern, _compile(pattern)))
        wanted = token.lower()
        chosen = [group for group in groups if wanted in group.agents]
        if not chosen:
            chosen = [group for group in groups if "*" in group.agents]
        return cls([rule for group in chosen for rule in group.rules])

    def can_fetch(self, url: str) -> bool:
        """Return True if `url` may be fetched."""
        if self._allow_all:
            return True
        if self._deny_all:
            return False
        parts = urlsplit(url)
        path = parts.path or "/"
        if path == "/robots.txt":
            return True
        target = _normalise_pattern(path + (f"?{parts.query}" if parts.query else ""))
        best: _Rule | None = None
        for rule in self._rules:
            if rule.regex.match(target) is None:
                continue
            if (
                best is None
                or len(rule.pattern) > len(best.pattern)
                or (len(rule.pattern) == len(best.pattern) and rule.allow and not best.allow)
            ):
                best = rule
        return best is None or best.allow
