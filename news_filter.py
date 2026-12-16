"""
Shared news keyword matching for the anomaly detectors (BTC and multi-coin).

Why this file exists (2026-12-15): the old check was `kw in title`, a plain
substring test, so "sec" matched "security"/"second", "ban" matched
"bank"/"Binance", "halt" matched "Halton". About 64% of news alerts were
false and each one forced the bot flat, then it bought back an hour later
(fees for nothing). Now a keyword only matches as a whole word, and
acronyms such as SEC only match in capitals.

Rules:
- every keyword is a regex matched between word boundaries (\\b)
- a keyword written in ALL CAPS (SEC) is matched case-sensitively,
  so "sec" in "30 sec" or "Sec." in a person's name style text does not count
- everything else is case-insensitive
- a few words also match their usual forms (hack/hacked/hackers, ban/banned...)
"""

import re

# label -> regex (without the \b ... \b around it)
RISK_KEYWORDS = {
    "SEC": r"SEC",
    "ban": r"ban(?:s|ned|ning)?",
    "regulation": r"regulations?",
    "regulator": r"regulators?",
    "hack": r"hack(?:s|ed|er|ers|ing)?",
    "exploit": r"exploit(?:s|ed|er|ers)?",
    "government": r"governments?",
    "bond": r"bonds?",
    "interest rate": r"interest[- ]rates?",
    "lawsuit": r"lawsuits?",
    "halt": r"halt(?:s|ed|ing)?",
    "collapse": r"collaps(?:e|es|ed|ing)",
    "crash": r"crash(?:es|ed|ing)?",
    "seize": r"seiz(?:e|es|ed|ing|ure|ures)",
    "sanction": r"sanction(?:s|ed)?",
    "delist": r"delist(?:s|ed|ing)?",
    "insolvency": r"insolven(?:t|cy)",
}


def _compile(pattern):
    # ALL-CAPS acronyms are case-sensitive; words are not
    flags = 0 if re.fullmatch(r"[A-Z]{2,}", pattern) else re.IGNORECASE
    return re.compile(r"\b(?:" + pattern + r")\b", flags)


_COMPILED = {label: _compile(p) for label, p in RISK_KEYWORDS.items()}


def match_keywords(title, keywords=None):
    """Return the risk keyword labels that appear in `title` as whole words.
    `keywords` (label -> regex) overrides the default list, e.g. in tests."""
    if not title:
        return []
    compiled = _COMPILED if keywords is None else {k: _compile(v) for k, v in keywords.items()}
    return [label for label, rx in compiled.items() if rx.search(title)]


def _alias_regex(alias):
    """Tickers in capitals (SOL, OP, NEAR) must appear in capitals; names
    (Solana, Chainlink) match in any case."""
    flags = 0 if alias.isupper() else re.IGNORECASE
    return re.compile(r"(?<![A-Za-z0-9$])\$?" + re.escape(alias) + r"(?![A-Za-z0-9])", flags)


def build_coin_matchers(aliases_by_symbol):
    """aliases_by_symbol: {"SOL/USDT": ["SOL", "Solana"], ...} -> compiled matchers."""
    return {sym: [_alias_regex(a) for a in aliases] for sym, aliases in aliases_by_symbol.items()}


def mentioned_coins(title, coin_matchers):
    """Which tracked coins a headline names (by ticker or name)."""
    if not title:
        return []
    return [sym for sym, rxs in coin_matchers.items() if any(rx.search(title) for rx in rxs)]
