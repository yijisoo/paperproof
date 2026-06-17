"""Parse the human-readable reference list out of a white-paper draft (CITE 2c).

Extracted verbatim from research-draft/SKILL.md. The draft ends with a
'## References' section of `[@slug]: citation text … DOI` lines; this returns
{slug: {'citation_text', 'doi'}}.
"""
import re


def parse_references(text):
    ref_section = re.search(r"## References\n(.*)", text, re.DOTALL)
    ref_block = ref_section.group(1) if ref_section else ""
    refs = {}
    for m in re.finditer(r"\[@([^\]]+)\]:\s*(.+?)(?=\n\[@|\Z)", ref_block, re.DOTALL):
        slug = m.group(1).strip()
        citation_text = " ".join(m.group(2).split())
        doi_match = re.search(r"10\.\d{4,}/\S+", citation_text)
        doi = doi_match.group(0).rstrip(".,)") if doi_match else None
        refs[slug] = {"citation_text": citation_text, "doi": doi}
    return refs
