"""Three-axis calibration scorer.

Reads a brief Markdown file plus a loaded Tenant; returns a row shaped
by schemas/calibration-run.schema.json.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from markdown_it import MarkdownIt

from brief_matrix.loader import Tenant
from brief_matrix import voice_gate


FRONT_MATTER_RE = re.compile(r"^---\s*\n(.*?)\n---\s*\n", re.DOTALL)
H2_RE = re.compile(r"^##\s+(.+?)\s*$", re.MULTILINE)
INLINE_LINK_RE = re.compile(r"\[[^\]]+\]\((https?://[^)\s]+)\)")
MARKDOWN = MarkdownIt("commonmark")


@dataclass
class CalibrationResult:
    voice_score: float
    citation_score: float
    section_score: float
    voice_hits: list[str]
    sections_declared: list[str]
    sections_filled: list[str]


def _strip_front_matter(text: str) -> tuple[str, dict[str, Any]]:
    import yaml

    match = FRONT_MATTER_RE.match(text)
    if not match:
        return text, {}
    fm_raw = match.group(1)
    body = text[match.end():]
    try:
        fm = yaml.safe_load(fm_raw) or {}
    except yaml.YAMLError:
        fm = {}
    return body, (fm if isinstance(fm, dict) else {})


def _rendered_sections(body: str) -> tuple[set[str], set[str]]:
    """Find completed sections and their HTTP(S) citations in rendered Markdown."""
    filled: set[str] = set()
    cited: set[str] = set()
    section = None
    heading = False
    for token in MARKDOWN.parse(body):
        if token.type == "heading_open" and token.tag == "h2" and token.level == 0:
            heading = True
            continue
        if heading:
            if token.type == "inline":
                section = "".join(part.content for part in token.children or []).strip().lower()
            elif token.type == "heading_close":
                heading = False
            continue
        if section is None:
            continue
        if token.type in ("code_block", "fence") and token.content.strip():
            filled.add(section)
        elif token.type == "html_block" and not token.content.lstrip().startswith("<!--"):
            if re.sub(r"<[^>]*>", "", token.content).strip():
                filled.add(section)
        elif token.type == "inline":
            for part in token.children or []:
                if part.type == "image" or (part.type in ("text", "code_inline") and part.content.strip()):
                    filled.add(section)
                if part.type == "link_open" and str(part.attrGet("href")).lower().startswith(("https://", "http://")):
                    cited.add(section)
    return filled, cited


def _sections_filled(body: str, declared: list[str]) -> list[str]:
    filled, _ = _rendered_sections(body)
    return [name for name in declared if name.lower() in filled]


def score(brief_path: str | Path, tenant: Tenant) -> CalibrationResult:
    text = Path(brief_path).read_text(encoding="utf-8")
    body, _front_matter = _strip_front_matter(text)

    voice = voice_gate.check_tenant(body, tenant)
    voice_score = 1.0 if voice.passed else 0.0

    declared = tenant.section_names
    filled_names, cited_names = _rendered_sections(body)
    filled = [name for name in declared if name.lower() in filled_names]
    section_score = (len(filled) / len(declared)) if declared else 0.0

    # Only sections that the spec marks `requires_citation: true` count
    # toward citation coverage. If the spec is silent (older fixtures
    # with no flags) every section is required, preserving prior behaviour.
    cite_required = [
        s["name"]
        for s in tenant.section_structure
        if s.get("requires_citation", True)
    ]
    cited_count = sum(name.lower() in cited_names for name in cite_required)
    citation_score = (cited_count / len(cite_required)) if cite_required else 0.0

    return CalibrationResult(
        voice_score=voice_score,
        citation_score=round(citation_score, 4),
        section_score=round(section_score, 4),
        voice_hits=voice.hits,
        sections_declared=declared,
        sections_filled=filled,
    )


def make_row(
    result: CalibrationResult,
    *,
    tenant_id: str,
    iso_week: str,
    brief_path: str,
    notes: str | None = None,
) -> dict[str, Any]:
    row: dict[str, Any] = {
        "schema_version": 1,
        "tenant_id": tenant_id,
        "iso_week": iso_week,
        "brief_path": brief_path,
        "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "voice_score": result.voice_score,
        "citation_score": result.citation_score,
        "section_score": result.section_score,
        "voice_hits": result.voice_hits,
        "sections_declared": result.sections_declared,
        "sections_filled": result.sections_filled,
    }
    if notes:
        row["notes"] = notes
    return row
