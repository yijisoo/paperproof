"""Characterization tests for src/pipeline/titlecase.py (SKILL.md 2f')."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from pipeline.titlecase import capitalize_word, title_case  # noqa: E402


def test_lowercases_minor_words_but_not_first():
    assert title_case("the nature of procrastination") == "The Nature of Procrastination"


def test_preserves_acronyms():
    assert title_case("a study of LLMs and AI") == "A Study of LLMs and AI"


def test_preserves_internal_caps():
    assert title_case("your brain on ChatGPT") == "Your Brain on ChatGPT"
    assert capitalize_word("McAdams") == "McAdams"


def test_first_word_always_capitalized_even_if_minor():
    assert title_case("of mice and men") == "Of Mice and Men"


def test_colon_starts_new_segment_capitalized():
    out = title_case("gradual disempowerment: systemic existential risks")
    assert out == "Gradual Disempowerment: Systemic Existential Risks"


def test_question_mark_segment():
    out = title_case("happiness is everything, or is it?")
    # 'or' and 'is' are minor; 'it' before '?' — segment split keeps first-of-segment caps
    assert out.startswith("Happiness Is Everything")


def test_ordinals_lowercased_suffix():
    assert capitalize_word("21st") == "21st"
    assert title_case("the 20th century") == "The 20th Century"


def test_hyphenated_words():
    assert title_case("short-term mood repair") == "Short-Term Mood Repair"


def test_possessive():
    assert title_case("a child's garden") == "A Child's Garden"


def test_empty_and_none():
    assert title_case("") == ""
    assert title_case(None) is None


def test_idempotent_on_already_title_case():
    s = "The Nature of Procrastination"
    assert title_case(s) == s
