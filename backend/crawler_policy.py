"""
Which automated visitor a request comes from, and how much of the site it may
take. Pure (no Flask, no store): rate_limit.RateLimitMiddleware enforces the
caps, crawler_lite decides who gets the bare text page.

Tiers, checked in this order (first match wins):

- ``ai_user``: an AI assistant fetching a page because a person asked it to
  (Claude-User, ChatGPT-User, ...). Generous caps; bare page.
- ``ai_crawler``: bulk AI-training and SEO crawlers (ClaudeBot, GPTBot,
  AhrefsBot, ...). These pushed the free Vercel team over its Fast Origin
  Transfer allowance in December 2026. Strict caps matching robots.txt's
  600 s Crawl-delay; bare page.
- ``search``: search engines (Googlebot, Bingbot, ...). Sensible caps, the
  full page (a different page for the bot would read as cloaking).
- ``other_bot``: anything else that calls itself a bot, crawler or spider.
  Moderate caps; bare page.

Caps are per bot family (the matched name), not per IP: crawlers spread
across many addresses. Search engines' caps are per family and network
(IPv4 /16, IPv6 /32), so a faked User-Agent cannot use up the real
crawler's. Edge-cached pages never reach the function, so they
are free and uncounted.
"""

import re
from typing import NamedTuple, Optional


class Tier(NamedTuple):
    name: str
    per_hour: int
    per_day: int
    lite: bool


AI_USER = Tier("ai_user", per_hour=60, per_day=300, lite=True)
AI_CRAWLER = Tier("ai_crawler", per_hour=10, per_day=150, lite=True)
SEARCH = Tier("search", per_hour=120, per_day=1500, lite=False)
OTHER_BOT = Tier("other_bot", per_hour=30, per_day=300, lite=True)

_FAMILIES = (
    (AI_USER, ("Claude-User", "ChatGPT-User", "Perplexity-User", "MistralAI-User", "DuckAssistBot")),
    (AI_CRAWLER, (
        "ClaudeBot", "Claude-SearchBot", "anthropic-ai", "GPTBot", "OAI-SearchBot", "CCBot",
        "Bytespider", "PerplexityBot", "Amazonbot", "meta-externalagent", "Applebot-Extended",
        "cohere-ai", "Diffbot", "AhrefsBot", "SemrushBot", "MJ12bot", "DotBot", "PetalBot",
    )),
    (SEARCH, ("Googlebot", "bingbot", "DuckDuckBot", "Applebot", "YandexBot", "Baiduspider", "Slurp")),
)

_GENERIC_BOT = re.compile(r"bot|crawl|spider|scraper", re.IGNORECASE)

# Never capped: a crawler must always be able to read the rules.
UNCAPPED_PATHS = frozenset({"/robots.txt"})


class Match(NamedTuple):
    tier: Tier
    family: str


def classify(user_agent: Optional[str]) -> Optional[Match]:
    """The tier and bot family for ``user_agent``, or None for a browser."""
    agent = user_agent or ""
    lowered = agent.lower()
    for tier, names in _FAMILIES:
        for name in names:
            if name.lower() in lowered:
                return Match(tier, name)
    found = _GENERIC_BOT.search(agent)
    if found:
        # Name the family by the product token that holds the match
        # ("FooBot/2.1" -> "FooBot") so one bot's hits share a count.
        token = re.search(r"[\w.-]*" + re.escape(found.group(0)) + r"[\w.-]*", agent, re.IGNORECASE)
        return Match(OTHER_BOT, (token.group(0) if token else found.group(0)).lower()[:40])
    return None
