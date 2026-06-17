"""Chicago-style Title Case for CrossRef titles.

Extracted verbatim (behavior-preserving) from research-draft/SKILL.md Stage
2f'. Lowercases articles/conjunctions/prepositions, but preserves: all-caps
acronyms (>=2 letters), internal-cap words (ChatGPT, McAdams, LLMs),
possessives, and ordinals (21st). Always capitalizes the first content word of
each segment (segments split on : — – ? !).
"""
import re

LOWERCASE_TITLE_WORDS = {
    "a", "an", "the",
    "and", "or", "but", "nor", "so", "yet", "as", "if", "when", "while",
    "because", "although", "though", "unless", "until",
    "about", "above", "across", "after", "against", "along", "among",
    "around", "at", "before", "behind", "below", "beneath", "beside",
    "between", "beyond", "by", "despite", "down", "during", "except",
    "for", "from", "in", "inside", "into", "like", "near", "of", "off",
    "on", "onto", "out", "outside", "over", "past", "per", "since", "than",
    "through", "throughout", "to", "toward", "towards", "under",
    "underneath", "until", "up", "upon", "via", "vs", "with", "within", "without",
}


def _cap_first_alpha(word):
    out, seen = [], False
    for ch in word:
        if ch.isalpha():
            out.append(ch.upper() if not seen else ch.lower())
            seen = True
        else:
            out.append(ch)
    return "".join(out)


def _lower_alpha_only(word):
    return "".join(c.lower() if c.isalpha() else c for c in word)


def capitalize_word(word, force_cap=False):
    if not word:
        return word
    bare = re.sub(r"[^A-Za-z]", "", word)
    if not bare:
        return word
    m_ord = re.match(r"^(\d+)(st|nd|rd|th)([^\w]*)$", word, re.IGNORECASE)
    if m_ord:
        return m_ord.group(1) + m_ord.group(2).lower() + m_ord.group(3)
    if bare.isupper() and len(bare) >= 2:
        return word
    if "-" in word:
        return "-".join(
            capitalize_word(p, force_cap=(i == 0 and force_cap))
            for i, p in enumerate(word.split("-"))
        )
    if any(c.isupper() for c in bare[1:]):
        return word  # ChatGPT, McAdams
    if "'" in word:
        m = re.match(r"^([A-Za-z])'([A-Za-z]+)$", word)
        if m and m.group(1).isupper() and m.group(2)[0].isupper():
            return word
        parts = word.split("'", 1)
        head = _cap_first_alpha(parts[0]) if parts[0] else ""
        tail = parts[1].lower() if len(parts) > 1 else ""
        return head + "'" + tail
    if bare.lower() in LOWERCASE_TITLE_WORDS and not force_cap:
        return _lower_alpha_only(word)
    return _cap_first_alpha(word)


def title_case(s):
    if not s:
        return s
    out = []
    for seg in re.split(r"(\s*[:—–?!]\s*)", s):
        if re.match(r"\s*[:—–?!]\s*", seg) or not seg.strip():
            out.append(seg)
            continue
        words = re.split(r"(\s+)", seg)
        content_idx = [i for i, w in enumerate(words) if w.strip()]
        first = content_idx[0] if content_idx else -1
        new = [
            capitalize_word(w, force_cap=(i == first)) if w.strip() else w
            for i, w in enumerate(words)
        ]
        out.append("".join(new))
    return "".join(out)
