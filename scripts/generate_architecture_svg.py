#!/usr/bin/env python3
"""Generate publication-grade vector architecture diagram (docs/architecture.svg).

Stdlib-only deterministic SVG generator with built-in geometry & collision checks.
"""

from __future__ import annotations

from dataclasses import dataclass
from html import escape
from pathlib import Path
import sys
import xml.etree.ElementTree as ET


WIDTH = 1280
HEIGHT = 680

SANS_FONT = 'Inter, -apple-system, BlinkMacSystemFont, "Segoe UI", Helvetica, Arial, sans-serif'
MONO_FONT = '"JetBrains Mono", ui-monospace, SFMono-Regular, Menlo, monospace'


@dataclass(frozen=True)
class Box:
    id: str
    x: float
    y: float
    w: float
    h: float
    title: str
    subtitle: str
    fill: str = "#FFFFFF"
    stroke: str = "#D1D5DB"
    stroke_width: float = 1.2
    rx: float = 6.0
    title_size: float = 12.5
    subtitle_size: float = 10.0
    subtitle_mono: bool = True
    has_db_icon: bool = False
    is_chip: bool = False

    @property
    def right(self) -> float:
        return self.x + self.w

    @property
    def bottom(self) -> float:
        return self.y + self.h

    @property
    def cx(self) -> float:
        return self.x + self.w / 2.0

    @property
    def cy(self) -> float:
        return self.y + self.h / 2.0


@dataclass(frozen=True)
class Band:
    num: str
    title: str
    x: float
    y: float
    w: float
    h: float
    fill: str = "#F8FAFC"
    stroke: str = "#CBD5E1"
    badge_fill: str = "#334155"
    title_color: str = "#1E293B"
    dashed: bool = False
    footer: str = ""


@dataclass(frozen=True)
class Arrow:
    name: str
    points: tuple[tuple[float, float], ...]
    kind: str  # "primary" | "sse" | "loop"
    bidirectional: bool = False


def estimate_text_width(text: str, size: float, bold: bool = False, mono: bool = False) -> float:
    """Conservative width estimate in SVG px so text never overflows box borders."""
    if mono:
        factor = 0.61
    elif bold:
        factor = 0.58
    else:
        factor = 0.54
    return len(text) * size * factor


def build_layout() -> tuple[list[Band], list[Box], list[Arrow]]:
    bands = [
        Band(
            num="1",
            title="Ingestion & Extraction",
            x=24,
            y=76,
            w=268,
            h=420,
        ),
        Band(
            num="2",
            title="Canonical Store & Bus",
            x=320,
            y=76,
            w=260,
            h=420,
        ),
        Band(
            num="3",
            title="Ground-Truth Core",
            x=608,
            y=76,
            w=312,
            h=420,
            fill="#EFF6FF",
            stroke="#93C5FD",
            badge_fill="#1D4ED8",
            title_color="#1E3A8A",
            footer="Zero customer hardcoding · Verbatim source proof",
        ),
        Band(
            num="4",
            title="Agents & Command Center",
            x=948,
            y=76,
            w=308,
            h=420,
        ),
        Band(
            num="",
            title="Closed-Loop Supplier & Owner Execution",
            x=320,
            y=534,
            w=936,
            h=92,
            fill="#FFFBEB",
            stroke="#FCD34D",
            badge_fill="#D97706",
            title_color="#92400E",
            dashed=True,
        ),
    ]

    boxes = [
        # Stage 1 — Ingestion & Extraction (x=38..278, w=240)
        Box(
            id="portal_api",
            x=38,
            y=124,
            w=240,
            h=62,
            title="Portal API",
            subtitle="GET /api/v1/files · SHA-256",
        ),
        Box(
            id="schema_sync",
            x=38,
            y=214,
            w=240,
            h=62,
            title="Schema-Agnostic Sync",
            subtitle="portal_sync.py · Checksum-gated",
        ),
        Box(
            id="unstructured_docs",
            x=38,
            y=314,
            w=240,
            h=62,
            title="Unstructured Docs",
            subtitle="PDF · JPG Scans · XLSX · Notices",
        ),
        Box(
            id="multimodal_ext",
            x=38,
            y=404,
            w=240,
            h=62,
            title="Multimodal Extractor",
            subtitle="doc_extractor.py · Gemini + 768d",
        ),
        # Stage 2 — Canonical Store & Bus (x=334..566, w=232)
        Box(
            id="sqlite_store",
            x=334,
            y=128,
            w=232,
            h=84,
            title="SQLite WAL Store",
            subtitle="db.py · 20 Canonical Tables",
            subtitle_size=9.5,
            has_db_icon=True,
        ),
        Box(
            id="hybrid_rag",
            x=334,
            y=260,
            w=232,
            h=72,
            title="Hybrid RAG Index",
            subtitle="FTS5 Lexical + Cosine 768d",
        ),
        Box(
            id="event_bus",
            x=334,
            y=386,
            w=232,
            h=72,
            title="Live EventBus",
            subtitle="events.py · Async SSE Stream",
        ),
        # Stage 3 — Ground-Truth Core (x=622..906, w=284)
        Box(
            id="detectors",
            x=622,
            y=128,
            w=284,
            h=72,
            title="Deterministic Detectors",
            subtitle="detector.py · ~0.38s Python/SQL",
        ),
        # 2x2 category chips (w=137 each, gap=10 -> 622..759 and 769..906)
        Box(
            id="chip_line_stop",
            x=622,
            y=248,
            w=137,
            h=56,
            title="Line-Stop Risk",
            subtitle="BOM + Dock Scans",
            stroke="#BFDBFE",
            rx=5.0,
            title_size=11.0,
            subtitle_size=9.5,
            subtitle_mono=False,
            is_chip=True,
        ),
        Box(
            id="chip_governance",
            x=769,
            y=248,
            w=137,
            h=56,
            title="ERP Governance",
            subtitle="AQL · Releases",
            stroke="#BFDBFE",
            rx=5.0,
            title_size=11.0,
            subtitle_size=9.5,
            subtitle_mono=False,
            is_chip=True,
        ),
        Box(
            id="chip_exec_gap",
            x=622,
            y=318,
            w=137,
            h=56,
            title="Execution Gap",
            subtitle="Missing OAs · Slips",
            stroke="#BFDBFE",
            rx=5.0,
            title_size=11.0,
            subtitle_size=9.5,
            subtitle_mono=False,
            is_chip=True,
        ),
        Box(
            id="chip_leakage",
            x=769,
            y=318,
            w=137,
            h=56,
            title="Commercial Leakage",
            subtitle="LD · Price Locks",
            stroke="#BFDBFE",
            rx=5.0,
            title_size=10.5,
            subtitle_size=9.5,
            subtitle_mono=False,
            is_chip=True,
        ),
        # Stage 4 — Agents & Command Center (x=962..1220, w=258; right gutter 1220..1256)
        Box(
            id="action_agent",
            x=962,
            y=124,
            w=258,
            h=64,
            title="Policy-Gated Action Agent",
            subtitle="action_agent.py · Auto vs. 1-Click",
        ),
        Box(
            id="brief_agent",
            x=962,
            y=212,
            w=258,
            h=62,
            title="1-Page Executive Brief",
            subtitle="brief_agent.py · Line-Down First",
        ),
        Box(
            id="fastapi",
            x=962,
            y=302,
            w=258,
            h=64,
            title="FastAPI Backend",
            subtitle="18 REST / SSE / Evidence Routes",
        ),
        Box(
            id="nextjs_ui",
            x=962,
            y=398,
            w=258,
            h=64,
            title="Next.js Command Center",
            subtitle="Inbox · Brief · Policies · Evidence",
            subtitle_mono=False,
        ),
        # Bottom Rail — Closed-Loop Supplier & Owner Execution (y=562..614)
        Box(
            id="reply_parser",
            x=334,
            y=562,
            w=396,
            h=52,
            title="Reply Parser & PO Projection",
            subtitle="Extracts commitments → updates POs & re-runs",
            stroke="#F59E0B",
            subtitle_mono=False,
        ),
        Box(
            id="smtp_imap",
            x=864,
            y=562,
            w=356,
            h=52,
            title="Live SMTP / IMAP Channel",
            subtitle="mail_client.py · Bilingual MIME Threading",
            stroke="#F59E0B",
        ),
    ]

    # Orthogonal routing through column gutters & inter-band horizontal corridor
    # Gutter 1-2: x=292..320 | Gutter 2-3: x=580..608 | Gutter 3-4: x=920..948
    # Right Stage-4 gutter: x=1220..1256 | Inter-band corridor: y=498..532
    arrows = [
        # 1. Portal API -> Schema Sync -> SQLite WAL Store
        Arrow(
            name="portal_to_sync",
            points=((158, 186), (158, 214)),
            kind="primary",
        ),
        Arrow(
            name="sync_to_sqlite",
            points=((278, 236), (300, 236), (300, 156), (334, 156)),
            kind="primary",
        ),
        # 2. Unstructured Docs -> Multimodal Extractor -> SQLite WAL Store & Hybrid RAG
        Arrow(
            name="docs_to_ext",
            points=((158, 376), (158, 404)),
            kind="primary",
        ),
        Arrow(
            name="ext_to_rag",
            points=((278, 422), (312, 422), (312, 296), (334, 296)),
            kind="primary",
        ),
        Arrow(
            name="ext_to_sqlite",
            points=((312, 296), (312, 184), (334, 184)),
            kind="primary",
        ),
        # 3. SQLite WAL Store <-> Deterministic Detectors (paired crisp arrows)
        Arrow(
            name="sqlite_to_detectors",
            points=((566, 152), (622, 152)),
            kind="primary",
        ),
        Arrow(
            name="detectors_to_sqlite",
            points=((622, 174), (566, 174)),
            kind="primary",
        ),
        # 4. Deterministic Detectors -> Action Agent & 1-Page Executive Brief
        Arrow(
            name="detectors_to_action",
            points=((906, 152), (962, 152)),
            kind="primary",
        ),
        Arrow(
            name="detectors_to_brief",
            points=((906, 176), (928, 176), (928, 243), (962, 243)),
            kind="primary",
        ),
        # 5. SQLite WAL Store -> FastAPI Backend -> Next.js Command Center
        Arrow(
            name="sqlite_to_fastapi",
            points=((566, 200), (590, 200), (590, 506), (928, 506), (928, 324), (962, 324)),
            kind="primary",
        ),
        Arrow(
            name="fastapi_to_nextjs",
            points=((1091, 366), (1091, 398)),
            kind="primary",
        ),
        # 6. SSE EventBus flows (dashed blue)
        Arrow(
            name="sync_to_bus",
            points=((278, 256), (296, 256), (296, 440), (334, 440)),
            kind="sse",
        ),
        Arrow(
            name="action_to_bus",
            points=((1220, 142), (1246, 142), (1246, 524), (450, 524), (450, 458)),
            kind="sse",
        ),
        Arrow(
            name="bus_to_fastapi",
            points=((566, 422), (582, 422), (582, 515), (938, 515), (938, 344), (962, 344)),
            kind="sse",
        ),
        # 7. Closed-loop bottom arc (dashed amber)
        Arrow(
            name="action_smtp_loop",
            points=((1220, 168), (1234, 168), (1234, 588), (1220, 588)),
            kind="loop",
            bidirectional=True,
        ),
        Arrow(
            name="smtp_to_parser",
            points=((864, 588), (730, 588)),
            kind="loop",
        ),
        Arrow(
            name="parser_to_sqlite",
            points=((602, 562), (602, 190), (566, 190)),
            kind="loop",
        ),
        Arrow(
            name="parser_to_detectors",
            points=((602, 190), (622, 190)),
            kind="loop",
        ),
    ]

    return bands, boxes, arrows


def _segments_from_points(pts: tuple[tuple[float, float], ...]):
    for i in range(len(pts) - 1):
        yield pts[i], pts[i + 1]


def _seg_intersects_box_interior(
    p1: tuple[float, float],
    p2: tuple[float, float],
    box: Box,
    tol: float = 0.5,
) -> bool:
    """Return True if an orthogonal segment enters the interior of `box`."""
    x1, y1 = p1
    x2, y2 = p2
    bx0, by0, bx1, by1 = box.x + tol, box.y + tol, box.right - tol, box.bottom - tol
    if abs(x1 - x2) < 1e-6:
        ymin, ymax = min(y1, y2), max(y1, y2)
        return (bx0 < x1 < bx1) and (ymax > by0 and ymin < by1)
    if abs(y1 - y2) < 1e-6:
        xmin, xmax = min(x1, x2), max(x1, x2)
        return (by0 < y1 < by1) and (xmax > bx0 and xmin < bx1)
    raise ValueError(f"Non-orthogonal segment: {p1} -> {p2}")


def run_geometry_critic(bands: list[Band], boxes: list[Box], arrows: list[Arrow]) -> None:
    """Verify zero text overflow, zero box overlaps, and zero arrow collisions."""
    errors: list[str] = []

    for box in boxes:
        pad_left = 52.0 if box.has_db_icon else 10.0
        avail = box.w - pad_left - 10.0
        tw = estimate_text_width(box.title, box.title_size, bold=True, mono=False)
        sw = estimate_text_width(box.subtitle, box.subtitle_size, bold=False, mono=box.subtitle_mono)
        if tw > avail:
            errors.append(f"Title overflow in {box.id}: est={tw:.1f}px > avail={avail:.1f}px ({box.title!r})")
        if sw > avail:
            errors.append(f"Subtitle overflow in {box.id}: est={sw:.1f}px > avail={avail:.1f}px ({box.subtitle!r})")

    for i, a in enumerate(boxes):
        for b in boxes[i + 1 :]:
            if a.x < b.right and a.right > b.x and a.y < b.bottom and a.bottom > b.y:
                errors.append(f"Box overlap: {a.id} and {b.id}")

    for arrow in arrows:
        for p1, p2 in _segments_from_points(arrow.points):
            if abs(p1[0] - p2[0]) > 1e-6 and abs(p1[1] - p2[1]) > 1e-6:
                errors.append(f"Diagonal segment in {arrow.name}: {p1} -> {p2}")
                continue
            for box in boxes:
                if _seg_intersects_box_interior(p1, p2, box):
                    errors.append(f"Arrow {arrow.name} intersects interior of box {box.id} at {p1}->{p2}")

    for box in boxes:
        if box.x < 16 or box.right > WIDTH - 16 or box.y < 70 or box.bottom > HEIGHT - 40:
            errors.append(f"Box {box.id} near or outside canvas bounds")

    if errors:
        raise RuntimeError("Geometry critic failed:\n - " + "\n - ".join(errors))


def render_svg(bands: list[Band], boxes: list[Box], arrows: list[Arrow]) -> str:
    lines: list[str] = []
    lines.append(
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {WIDTH} {HEIGHT}" '
        f'width="{WIDTH}" height="{HEIGHT}" role="img" '
        f'aria-labelledby="fig-title fig-desc">'
    )
    lines.append('  <title id="fig-title">Figure 1 · Takt System Architecture</title>')
    lines.append(
        '  <desc id="fig-desc">Four-stage supply and commercial ground-truth architecture '
        "with checksum-gated multimodal ingestion, SQLite WAL and Hybrid RAG store, "
        "deterministic detectors, policy-gated agents, Next.js command center, and closed-loop SMTP/IMAP execution.</desc>"
    )

    lines.append("  <defs>")
    for marker_id, color in (
        ("arrow-primary", "#374151"),
        ("arrow-sse", "#2563EB"),
        ("arrow-loop", "#D97706"),
    ):
        lines.append(
            f'    <marker id="{marker_id}" viewBox="0 0 10 10" refX="9" refY="5" '
            f'markerWidth="6.5" markerHeight="6.5" orient="auto-start-reverse">'
            f'<path d="M 1 1.5 L 9 5 L 1 8.5 z" fill="{color}"/></marker>'
        )
    lines.append("  </defs>")

    # Crisp paper background frame
    lines.append(
        f'  <rect x="1" y="1" width="{WIDTH - 2}" height="{HEIGHT - 2}" rx="10" '
        f'fill="#FFFFFF" stroke="#E5E7EB" stroke-width="1"/>'
    )

    # Header block
    lines.append(
        f'  <text x="24" y="34" font-family="{escape(SANS_FONT)}" font-size="16" '
        f'font-weight="700" fill="#111827">Figure 1 · Takt System Architecture</text>'
    )
    lines.append(
        f'  <text x="24" y="54" font-family="{escape(SANS_FONT)}" font-size="12" '
        f'font-weight="400" fill="#6B7280">'
        "Checksum-gated multimodal ingestion, deterministic ground-truth reconciliation, "
        "and policy-governed closed-loop execution.</text>"
    )

    # Stage bands & bottom rail
    lines.append('  <g id="stage-bands">')
    for band in bands:
        dash_attr = ' stroke-dasharray="5 4"' if band.dashed else ""
        lines.append(
            f'    <rect x="{band.x}" y="{band.y}" width="{band.w}" height="{band.h}" '
            f'rx="8" fill="{band.fill}" stroke="{band.stroke}" stroke-width="1.2"{dash_attr}/>'
        )
        if band.num:
            lines.append(
                f'    <rect x="{band.x + 12}" y="{band.y + 12}" width="20" height="20" rx="5" '
                f'fill="{band.badge_fill}"/>'
            )
            lines.append(
                f'    <text x="{band.x + 22}" y="{band.y + 26}" text-anchor="middle" '
                f'font-family="{escape(SANS_FONT)}" font-size="11" font-weight="700" '
                f'fill="#FFFFFF">{escape(band.num)}</text>'
            )
            lines.append(
                f'    <text x="{band.x + 40}" y="{band.y + 26}" '
                f'font-family="{escape(SANS_FONT)}" font-size="12.5" font-weight="700" '
                f'fill="{band.title_color}">{escape(band.title)}</text>'
            )
        else:
            lines.append(
                f'    <circle cx="{band.x + 15}" cy="{band.y + 18}" r="4" fill="{band.badge_fill}"/>'
            )
            lines.append(
                f'    <text x="{band.x + 25}" y="{band.y + 22}" '
                f'font-family="{escape(SANS_FONT)}" font-size="11.2" font-weight="700" '
                f'fill="{band.title_color}">{escape(band.title)}</text>'
            )

        if band.footer:
            lines.append(
                f'    <text x="{band.x + band.w / 2:.1f}" y="{band.y + band.h - 24}" '
                f'text-anchor="middle" font-family="{escape(SANS_FONT)}" font-size="10.2" '
                f'font-style="italic" fill="#1E40AF">{escape(band.footer)}</text>'
            )
    lines.append("  </g>")

    # Connectors (drawn beneath nodes so arrowheads seat crisply at node edges)
    style_map = {
        "primary": ("#374151", "1.5", "", "arrow-primary"),
        "sse": ("#2563EB", "1.4", ' stroke-dasharray="4 3"', "arrow-sse"),
        "loop": ("#D97706", "1.5", ' stroke-dasharray="5 3"', "arrow-loop"),
    }
    lines.append('  <g id="connectors" fill="none" stroke-linejoin="round" stroke-linecap="round">')
    for arrow in arrows:
        color, sw, dash, marker_id = style_map[arrow.kind]
        d_parts = [f"M {arrow.points[0][0]:.1f} {arrow.points[0][1]:.1f}"]
        for px, py in arrow.points[1:]:
            d_parts.append(f"L {px:.1f} {py:.1f}")
        d_attr = " ".join(d_parts)
        start_attr = f' marker-start="url(#{marker_id})"' if arrow.bidirectional else ""
        lines.append(
            f'    <path id="{escape(arrow.name)}" d="{d_attr}" stroke="{color}" '
            f'stroke-width="{sw}"{dash}{start_attr} marker-end="url(#{marker_id})"/>'
        )
    lines.append("  </g>")

    # Component nodes
    lines.append('  <g id="components">')
    for box in boxes:
        lines.append(
            f'    <rect x="{box.x}" y="{box.y}" width="{box.w}" height="{box.h}" '
            f'rx="{box.rx}" fill="{box.fill}" stroke="{box.stroke}" stroke-width="{box.stroke_width}"/>'
        )
        if box.has_db_icon:
            ix = box.x + 14
            iy = box.cy - 11
            lines.append(
                f'    <g stroke="#475569" stroke-width="1.2" fill="#F1F5F9">'
                f'<path d="M {ix} {iy + 4} v 14 c 0 2.6 8 4.2 14 4.2 s 14 -1.6 14 -4.2 v -14"/>'
                f'<ellipse cx="{ix + 14}" cy="{iy + 4}" rx="14" ry="4.2"/>'
                f'<path d="M {ix} {iy + 11} c 0 2.6 8 4.2 14 4.2 s 14 -1.6 14 -4.2" fill="none"/>'
                f"</g>"
            )
            text_x = box.x + 52
            anchor = "start"
        else:
            text_x = box.cx
            anchor = "middle"

        title_y = box.cy - 5.5 if box.is_chip else box.cy - 6.0
        sub_y = box.cy + 13.0 if box.is_chip else box.cy + 14.5
        sub_font = MONO_FONT if box.subtitle_mono else SANS_FONT

        lines.append(
            f'    <text x="{text_x:.1f}" y="{title_y:.1f}" text-anchor="{anchor}" '
            f'font-family="{escape(SANS_FONT)}" font-size="{box.title_size}" '
            f'font-weight="600" fill="#111827">{escape(box.title)}</text>'
        )
        lines.append(
            f'    <text x="{text_x:.1f}" y="{sub_y:.1f}" text-anchor="{anchor}" '
            f'font-family="{escape(sub_font)}" font-size="{box.subtitle_size}" '
            f'font-weight="400" fill="#4B5563">{escape(box.subtitle)}</text>'
        )
    lines.append("  </g>")

    # Legend (bottom strip, y=638..666)
    lines.append('  <g id="legend">')
    lines.append(
        '    <rect x="610" y="638" width="646" height="28" rx="6" '
        'fill="#F9FAFB" stroke="#E5E7EB" stroke-width="1"/>'
    )
    legend_items = [
        (624, "#374151", "1.5", "", "arrow-primary", "Primary pipeline flow"),
        (800, "#2563EB", "1.4", ' stroke-dasharray="4 3"', "arrow-sse", "Real-time SSE EventBus"),
        (984, "#D97706", "1.5", ' stroke-dasharray="5 3"', "arrow-loop", "Closed-loop email & PO projection"),
    ]
    for lx, color, sw, dash, marker_id, label in legend_items:
        lines.append(
            f'    <line x1="{lx}" y1="652" x2="{lx + 24}" y2="652" '
            f'stroke="{color}" stroke-width="{sw}"{dash} marker-end="url(#{marker_id})"/>'
        )
        lines.append(
            f'    <text x="{lx + 32}" y="655.5" font-family="{escape(SANS_FONT)}" '
            f'font-size="10.5" font-weight="500" fill="#374151">{escape(label)}</text>'
        )

    lines.append(
        f'    <text x="24" y="655.5" font-family="{escape(SANS_FONT)}" '
        f'font-size="10.5" fill="#6B7280">All stages generalize across unseen portal syncs &amp; new plants via runtime schema mapping.</text>'
    )
    lines.append("  </g>")
    lines.append("</svg>\n")
    return "\n".join(lines)


def main() -> int:
    repo_root = Path(__file__).resolve().parent.parent
    out_path = repo_root / "docs" / "architecture.svg"
    out_path.parent.mkdir(parents=True, exist_ok=True)

    bands, boxes, arrows = build_layout()
    run_geometry_critic(bands, boxes, arrows)
    svg_text = render_svg(bands, boxes, arrows)
    out_path.write_text(svg_text, encoding="utf-8")

    root = ET.fromstring(svg_text)
    print(
        f"Generated {out_path} ({len(boxes)} boxes, {len(arrows)} orthogonal connectors, "
        f"viewBox={root.attrib.get('viewBox')})"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
