"""Jira import bundle: the Jira CSV plus each user story's screens, as one ZIP.

Jira's CSV importer cannot embed pictures (it only fetches attachments from addresses Jira can reach, and BA
Copilot's screens are private). The bundle keeps them private: the analyst imports the CSV, then drags each
story's folder of screens onto the matching Jira issue. Each story's description lists the files to attach."""

import io
import re
import uuid
import zipfile
from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import DocumentImage, DocumentSection, Project
from app.services.exports import JiraOptions, ProjectGraph, jira_csv
from app.services.images import EXTENSIONS, quote_position, resolve_section, split_by_scenario
from app.services.storage import get_storage

MAX_BUNDLE_BYTES = 300 * 1024 * 1024  # screens beyond this are left out and listed in the README


@dataclass
class ScreenFile:
    filename: str
    storage_uri: str
    size: int


def _slug(text: str, fallback: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:40].strip("-")
    return slug or fallback


async def story_screens(session: AsyncSession, graph: ProjectGraph) -> dict[uuid.UUID, list[ScreenFile]]:
    """The screens each story shows in BA Copilot: those placed with its requirement's own scenario."""
    sections: dict[uuid.UUID, DocumentSection | None] = {}
    images: dict[uuid.UUID, list[DocumentImage]] = {}
    out: dict[uuid.UUID, list[ScreenFile]] = {}
    for st in graph.stories:
        req = graph.requirements.get(st.requirement_id) if st.requirement_id else None
        if req is None:
            continue
        if req.id not in sections:
            sections[req.id] = await resolve_section(session, req)
        section = sections[req.id]
        if section is None:
            continue
        if section.id not in images:
            images[section.id] = list(
                await session.scalars(
                    select(DocumentImage)
                    .where(DocumentImage.section_id == section.id)
                    .order_by(DocumentImage.order_index)
                )
            )
        if not images[section.id]:
            continue
        primary, _ = split_by_scenario(
            images[section.id], section.content, quote_position(section.content, req.source_quote)
        )
        out[st.id] = [
            ScreenFile(
                filename=f"{i:02d}-{_slug(img.alt_text, 'screen')}.{EXTENSIONS.get(img.content_type, 'png')}",
                storage_uri=img.storage_uri,
                size=img.size_bytes,
            )
            for i, img in enumerate(primary, start=1)
        ]
    return out


def _readme(
    project: Project,
    graph: ProjectGraph,
    files: dict[uuid.UUID, list[ScreenFile]],
    csv_name: str,
    skipped: list[str],
) -> str:
    rows = [
        f"  {st.story_key:<9} {len(files[st.id]):>3} {'screen' if len(files[st.id]) == 1 else 'screens':<7}   "
        f"screens/{st.story_key}/   {st.title}"
        for st in graph.stories
        if files.get(st.id)
    ]
    lines = [
        "BA Copilot - Jira import with screens",
        f"Project: {project.key} - {project.name}",
        f"Exported: {datetime.now(UTC):%Y-%m-%d %H:%M} UTC",
        "",
        "HOW TO IMPORT",
        f"1. In Jira, import {csv_name} (Jira Settings > System > External system import > CSV,",
        "   or in a project: Import issues from CSV). Map the columns Issue Type, Summary, Description,",
        "   Epic Name, Epic Link, Priority and Labels to the Jira fields of the same name.",
        "2. Open each story listed below in Jira (search by its label, e.g. labels = us-001) and drag the",
        "   files from its folder onto the issue to attach them. The story's description lists the same",
        "   files under 'Screens'.",
        "",
        "STORIES WITH SCREENS",
        *(rows or ["  (none - no story in this project has screens)"]),
    ]
    if skipped:
        lines += ["", "LEFT OUT (bundle size limit reached) - download them from BA Copilot:", *skipped]
    lines += [
        "",
        "These screens come from the project's source documents and may be client-confidential.",
        "Share this ZIP only with people allowed to see those documents.",
    ]
    return "\n".join(lines) + "\n"


async def build_bundle(
    session: AsyncSession, project: Project, graph: ProjectGraph, opts: JiraOptions
) -> tuple[bytes, dict[str, int]]:
    files = await story_screens(session, graph)
    keys = {st.id: st.story_key for st in graph.stories}

    # Fit the bundle in the size limit, story by story in key order.
    total = 0
    kept: dict[uuid.UUID, list[ScreenFile]] = {}
    skipped: list[str] = []
    for st in graph.stories:
        for f in files.get(st.id, []):
            if total + f.size > MAX_BUNDLE_BYTES:
                skipped.append(f"  screens/{st.story_key}/{f.filename}")
                continue
            total += f.size
            kept.setdefault(st.id, []).append(f)

    csv_name = f"{project.key}-jira-import.csv"
    csv_text = jira_csv(graph, opts, {sid: [f.filename for f in fs] for sid, fs in kept.items()})
    storage = get_storage()
    cache: dict[str, bytes] = {}  # a screen shared by several stories is read once
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr(csv_name, csv_text.encode("utf-8-sig"), compress_type=zipfile.ZIP_DEFLATED)
        zf.writestr(
            "README.txt", _readme(project, graph, kept, csv_name, skipped), compress_type=zipfile.ZIP_DEFLATED
        )
        for sid, fs in kept.items():
            for f in fs:
                if f.storage_uri not in cache:
                    cache[f.storage_uri] = await storage.get(f.storage_uri)
                # Pictures are already compressed: store them as they are.
                zf.writestr(
                    f"screens/{keys[sid]}/{f.filename}",
                    cache[f.storage_uri],
                    compress_type=zipfile.ZIP_STORED,
                )
    summary = {
        "stories": len(graph.stories),
        "stories_with_screens": len(kept),
        "screens": sum(len(fs) for fs in kept.values()),
        "screens_left_out": len(skipped),
    }
    return buf.getvalue(), summary
