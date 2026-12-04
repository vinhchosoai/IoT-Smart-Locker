"""Generate standardized English UML/Architecture/ERD/DFD/Sequence/FSM diagrams in draw.io & SVG formats.

Run: .venv/Scripts/python.exe backend/scripts/generate_uml_svgs.py
Outputs:
  - UML/Smart_Locker_Standardized.drawio (multi-page draw.io workbook with all 10 diagrams)
  - UML/<DiagramName>.drawio (10 standalone editable draw.io files)
  - UML/<DiagramName>.drawio.svg (10 draw.io-compatible SVG files with embedded mxfile)
  - docs/uml_fixed/<DiagramName>.svg (10 SVG files with embedded mxfile for reports & draw.io)
"""

from __future__ import annotations

import math
from pathlib import Path
import xml.etree.ElementTree as ET
from xml.sax.saxutils import escape

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
SVG_OUT_DIR = PROJECT_ROOT / "docs" / "uml_fixed"
UML_OUT_DIR = PROJECT_ROOT / "UML"

FORBIDDEN_STRINGS = (
    "AVAIBLE",
    "updateAt",
    "Facing vector",
    "backupPin",
    "TEMP_OPEN",
    "isExpired",
)


def _mx_html_lines(lines: list[str], bold_first: bool = True) -> str:
    """Format multi-line text for draw.io html=1 mxCell value."""
    parts: list[str] = []
    for idx, ln in enumerate(lines):
        esc = escape(ln)
        if bold_first and idx == 0:
            parts.append(f"<b>{esc}</b>")
        else:
            parts.append(esc)
    return "<br>".join(parts)


def _polyline_midpoint(points: list[tuple[float, float]]) -> tuple[float, float]:
    """Return exact point at 50% of polyline total path length (matches mxGraph edge anchor x=0)."""
    if len(points) == 1:
        return points[0]
    seg_lens = [
        math.hypot(points[i + 1][0] - points[i][0], points[i + 1][1] - points[i][1])
        for i in range(len(points) - 1)
    ]
    total = sum(seg_lens)
    if total <= 1e-6:
        return points[0]
    half = total / 2.0
    acc = 0.0
    for i, sl in enumerate(seg_lens):
        if acc + sl >= half:
            ratio = (half - acc) / sl if sl > 1e-6 else 0.0
            x = points[i][0] + (points[i + 1][0] - points[i][0]) * ratio
            y = points[i][1] + (points[i + 1][1] - points[i][1]) * ratio
            return x, y
        acc += sl
    return points[-1]


def _ellipse_edge_point(
    cx: float, cy: float, rx: float, ry: float, tx: float, ty: float
) -> tuple[float, float]:
    """Compute point on ellipse perimeter along ray from (cx, cy) toward (tx, ty)."""
    dx, dy = tx - cx, ty - cy
    denom = math.hypot(dx / rx, dy / ry)
    if denom <= 1e-6:
        return cx, cy
    return round(cx + dx / denom, 1), round(cy + dy / denom, 1)


class DualDiagramCanvas:
    """Builds synchronized SVG graphics and native editable draw.io mxGraphModel XML."""

    def __init__(self, diagram_id: str, name: str, width: int, height: int, title: str) -> None:
        self.diagram_id = diagram_id
        self.name = name
        self.width = width
        self.height = height
        self.title = title
        self.svg_items: list[str] = []
        self.mx_cells: list[str] = [
            '<mxCell id="0"/>',
            '<mxCell id="1" parent="0"/>',
        ]
        self._next_id = 2

        tid = self._alloc_id()
        self.mx_cells.append(
            f'<mxCell id="{tid}" value="{escape(f"<b>{escape(title)}</b>")}" '
            f'style="text;html=1;strokeColor=none;fillColor=none;align=center;'
            f'verticalAlign=middle;whiteSpace=wrap;rounded=0;fontSize=17;fontColor=#0f172a;" '
            f'vertex="1" parent="1">'
            f'<mxGeometry x="0" y="6" width="{width}" height="30" as="geometry"/>'
            f"</mxCell>"
        )

    def _alloc_id(self) -> str:
        cid = f"c{self._next_id}"
        self._next_id += 1
        return cid

    def _svg_text(
        self,
        x: float,
        y: float,
        content: str,
        size: int = 13,
        weight: str = "normal",
        fill: str = "#0f172a",
        anchor: str = "middle",
    ) -> None:
        self.svg_items.append(
            f'<text x="{x}" y="{y}" font-family="Segoe UI, Arial, sans-serif" '
            f'font-size="{size}" font-weight="{weight}" fill="{fill}" '
            f'text-anchor="{anchor}">{escape(content)}</text>'
        )

    def _svg_line(
        self,
        x1: float,
        y1: float,
        x2: float,
        y2: float,
        stroke: str = "#94a3b8",
        width: float = 1.4,
        dashed: bool = False,
    ) -> None:
        dash = ' stroke-dasharray="5,5"' if dashed else ""
        self.svg_items.append(
            f'<line x1="{x1}" y1="{y1}" x2="{x2}" y2="{y2}" stroke="{stroke}" stroke-width="{width}"{dash}/>'
        )

    def lifeline(self, x: int, y1: int, y2: int) -> None:
        self._svg_line(x, y1, x, y2, stroke="#94a3b8", width=1.4, dashed=True)
        cid = self._alloc_id()
        self.mx_cells.append(
            f'<mxCell id="{cid}" value="" '
            f'style="edgeStyle=none;endArrow=none;dashed=1;html=0;strokeColor=#94a3b8;strokeWidth=1.4;" '
            f'edge="1" parent="1">'
            f'<mxGeometry relative="1" as="geometry">'
            f'<mxPoint x="{x}" y="{y1}" as="sourcePoint"/>'
            f'<mxPoint x="{x}" y="{y2}" as="targetPoint"/>'
            f"</mxGeometry></mxCell>"
        )

    def rect(
        self,
        x: int,
        y: int,
        w: int,
        h: int,
        fill: str = "#ffffff",
        stroke: str = "#334155",
        stroke_width: float = 1.6,
        rx: int = 8,
        dashed: bool = False,
        emit_mx: bool = True,
    ) -> str:
        dash_attr = ' stroke-dasharray="6,4"' if dashed else ""
        self.svg_items.append(
            f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="{rx}" '
            f'fill="{fill}" stroke="{stroke}" stroke-width="{stroke_width}"{dash_attr}/>'
        )
        cid = ""
        if emit_mx:
            cid = self._alloc_id()
            mx_fill = "none" if fill == "none" else fill
            mx_dash = "dashed=1;" if dashed else ""
            mx_round = "rounded=1;" if rx > 0 else "rounded=0;"
            self.mx_cells.append(
                f'<mxCell id="{cid}" value="" '
                f'style="{mx_round}whiteSpace=wrap;html=1;fillColor={mx_fill};'
                f'strokeColor={stroke};strokeWidth={stroke_width};{mx_dash}" '
                f'vertex="1" parent="1">'
                f'<mxGeometry x="{x}" y="{y}" width="{w}" height="{h}" as="geometry"/>'
                f"</mxCell>"
            )
        return cid

    def text(
        self,
        x: float,
        y: float,
        content: str,
        size: int = 13,
        weight: str = "normal",
        fill: str = "#0f172a",
        anchor: str = "middle",
    ) -> None:
        """Draw standalone text in both SVG and draw.io."""
        self._svg_text(x, y, content, size=size, weight=weight, fill=fill, anchor=anchor)
        cid = self._alloc_id()
        font_style = "1" if weight == "bold" else "0"
        align = "left" if anchor == "start" else ("right" if anchor == "end" else "center")
        est_w = max(120, int(len(content) * size * 0.60) + 20)
        gx = x if anchor == "start" else (x - est_w if anchor == "end" else x - est_w / 2)
        gy = y - size - 2
        self.mx_cells.append(
            f'<mxCell id="{cid}" value="{escape(content)}" '
            f'style="text;html=0;strokeColor=none;fillColor=none;align={align};'
            f'verticalAlign=middle;whiteSpace=nowrap;rounded=0;fontSize={size};'
            f'fontStyle={font_style};fontColor={fill};" vertex="1" parent="1">'
            f'<mxGeometry x="{gx:.1f}" y="{gy:.1f}" width="{est_w}" height="{size + 8}" as="geometry"/>'
            f"</mxCell>"
        )

    def box(
        self,
        x: int,
        y: int,
        w: int,
        h: int,
        lines: list[str],
        fill: str = "#f8fafc",
        stroke: str = "#1e293b",
        title_fill: str = "#0f172a",
        body_fill: str = "#334155",
        rx: int = 8,
        dashed: bool = False,
    ) -> str:
        self.rect(x, y, w, h, fill=fill, stroke=stroke, rx=rx, dashed=dashed, emit_mx=False)
        line_h = 18
        total_h = len(lines) * line_h
        start_y = y + (h - total_h) / 2 + 13
        for idx, ln in enumerate(lines):
            w_font = "bold" if idx == 0 else "normal"
            c_font = title_fill if idx == 0 else body_fill
            s_font = 13 if idx == 0 else 12
            self._svg_text(x + w / 2, start_y + idx * line_h, ln, size=s_font, weight=w_font, fill=c_font)

        cid = self._alloc_id()
        mx_dash = "dashed=1;" if dashed else ""
        val = escape(_mx_html_lines(lines, bold_first=True))
        self.mx_cells.append(
            f'<mxCell id="{cid}" value="{val}" '
            f'style="rounded=1;whiteSpace=wrap;html=1;fillColor={fill};strokeColor={stroke};'
            f'strokeWidth=1.6;{mx_dash}fontSize=12;fontColor={title_fill};align=center;verticalAlign=middle;" '
            f'vertex="1" parent="1">'
            f'<mxGeometry x="{x}" y="{y}" width="{w}" height="{h}" as="geometry"/>'
            f"</mxCell>"
        )
        return cid

    def class_card(
        self,
        x: int,
        y: int,
        w: int,
        title: str,
        attrs: list[str],
        methods: list[str],
        header_bg: str = "#e2e8f0",
        stroke: str = "#1e293b",
    ) -> int:
        attr_h = max(24, len(attrs) * 17 + 12)
        meth_h = max(24, len(methods) * 17 + 12)
        total_h = 28 + attr_h + meth_h

        self.rect(x, y, w, total_h, fill="#ffffff", stroke=stroke, rx=4, emit_mx=False)
        self.rect(x, y, w, 28, fill=header_bg, stroke=stroke, rx=4, emit_mx=False)
        self._svg_text(x + w / 2, y + 19, title, size=13, weight="bold", fill="#0f172a")
        y_line = y + 28 + attr_h
        self._svg_line(x, y_line, x + w, y_line, stroke=stroke, width=1.2)
        for idx, a in enumerate(attrs):
            self._svg_text(x + 10, y + 44 + idx * 17, a, size=11, fill="#1e293b", anchor="start")
        for idx, m in enumerate(methods):
            self._svg_text(x + 10, y_line + 16 + idx * 17, m, size=11, fill="#1e293b", anchor="start")

        card_id = self._alloc_id()
        self.mx_cells.append(
            f'<mxCell id="{card_id}" value="{escape(title)}" '
            f'style="swimlane;fontStyle=1;align=center;verticalAlign=top;childLayout=stackLayout;'
            f'horizontal=1;startSize=28;horizontalStack=0;resizeParent=1;resizeParentMax=0;'
            f'resizeLast=0;collapsible=0;marginBottom=0;fillColor={header_bg};strokeColor={stroke};'
            f'strokeWidth=1.5;fontSize=12;fontColor=#0f172a;rounded=0;" '
            f'vertex="1" parent="1">'
            f'<mxGeometry x="{x}" y="{y}" width="{w}" height="{total_h}" as="geometry"/>'
            f"</mxCell>"
        )
        attr_id = self._alloc_id()
        attr_val = escape("<br>".join(escape(a) for a in attrs)) if attrs else ""
        self.mx_cells.append(
            f'<mxCell id="{attr_id}" value="{attr_val}" '
            f'style="text;strokeColor=none;fillColor=#ffffff;align=left;verticalAlign=top;'
            f'spacingLeft=8;spacingRight=6;spacingTop=4;overflow=hidden;rotatable=0;'
            f'points=[[0,0.5],[1,0.5]];portConstraint=eastwest;whiteSpace=wrap;html=1;'
            f'fontSize=11;fontColor=#1e293b;" vertex="1" parent="{card_id}">'
            f'<mxGeometry y="28" width="{w}" height="{attr_h - 4}" as="geometry"/>'
            f"</mxCell>"
        )
        sep_id = self._alloc_id()
        self.mx_cells.append(
            f'<mxCell id="{sep_id}" value="" '
            f'style="line;strokeWidth=1;fillColor=none;align=left;verticalAlign=middle;'
            f'spacingTop=-1;spacingLeft=3;spacingRight=3;rotatable=0;labelPosition=right;'
            f'points=[];portConstraint=eastwest;strokeColor={stroke};" '
            f'vertex="1" parent="{card_id}">'
            f'<mxGeometry y="{28 + attr_h - 4}" width="{w}" height="8" as="geometry"/>'
            f"</mxCell>"
        )
        meth_id = self._alloc_id()
        meth_val = escape("<br>".join(escape(m) for m in methods)) if methods else ""
        self.mx_cells.append(
            f'<mxCell id="{meth_id}" value="{meth_val}" '
            f'style="text;strokeColor=none;fillColor=#ffffff;align=left;verticalAlign=top;'
            f'spacingLeft=8;spacingRight=6;spacingTop=4;overflow=hidden;rotatable=0;'
            f'points=[[0,0.5],[1,0.5]];portConstraint=eastwest;whiteSpace=wrap;html=1;'
            f'fontSize=11;fontColor=#1e293b;" vertex="1" parent="{card_id}">'
            f'<mxGeometry y="{28 + attr_h + 4}" width="{w}" height="{meth_h - 4}" as="geometry"/>'
            f"</mxCell>"
        )
        return total_h

    def _emit_edge_mx(
        self,
        points: list[tuple[float, float]],
        label: str,
        label_x: float,
        label_y: float,
        color: str,
        dashed: bool,
        two_way: bool,
        orthogonal: bool,
    ) -> None:
        cid = self._alloc_id()
        mx_dash = "dashed=1;" if dashed else ""
        mx_start = "startArrow=classic;startFill=1;" if two_way else "startArrow=none;"
        edge_style = (
            "edgeStyle=orthogonalEdgeStyle;rounded=0;orthogonalLoop=1;jettySize=auto;"
            if orthogonal
            else "edgeStyle=none;rounded=0;"
        )

        mid_pts = "".join(f'<mxPoint x="{px}" y="{py}"/>' for px, py in points[1:-1])
        array_xml = f'<Array as="points">{mid_pts}</Array>' if mid_pts else ""

        offset_xml = ""
        if label:
            ax, ay = _polyline_midpoint(points)
            # In SVG, text baseline is y; visual center of 11px label is around label_y - 4
            ox = round(label_x - ax, 1)
            oy = round((label_y - 4.0) - ay, 1)
            offset_xml = f'<mxPoint x="{ox}" y="{oy}" as="offset"/>'

        self.mx_cells.append(
            f'<mxCell id="{cid}" value="{escape(label)}" '
            f'style="{edge_style}endArrow=classic;endFill=1;{mx_start}{mx_dash}html=0;'
            f'strokeColor={color};strokeWidth=1.5;fontSize=11;fontStyle=1;'
            f'fontColor={color};labelBackgroundColor=#ffffff;" edge="1" parent="1">'
            f'<mxGeometry x="0" y="0" relative="1" as="geometry">'
            f'<mxPoint x="{points[0][0]}" y="{points[0][1]}" as="sourcePoint"/>'
            f'<mxPoint x="{points[-1][0]}" y="{points[-1][1]}" as="targetPoint"/>'
            f"{array_xml}{offset_xml}"
            f"</mxGeometry></mxCell>"
        )

    def arrow(
        self,
        x1: float,
        y1: float,
        x2: float,
        y2: float,
        label: str = "",
        label_dx: float = 0,
        label_dy: float = -6,
        color: str = "#334155",
        dashed: bool = False,
        two_way: bool = False,
        orthogonal: bool = False,
    ) -> None:
        dash_attr = ' stroke-dasharray="6,4"' if dashed else ""
        start_attr = ' marker-start="url(#arrow-start)"' if two_way else ""
        self.svg_items.append(
            f'<line x1="{x1}" y1="{y1}" x2="{x2}" y2="{y2}" stroke="{color}" '
            f'stroke-width="1.6" marker-end="url(#arrow)"{start_attr}{dash_attr}/>'
        )
        mx = (x1 + x2) / 2 + label_dx
        my = (y1 + y2) / 2 + label_dy
        if label:
            self._svg_text(mx, my, label, size=11, weight="bold", fill=color)
        self._emit_edge_mx(
            [(x1, y1), (x2, y2)],
            label=label,
            label_x=mx,
            label_y=my,
            color=color,
            dashed=dashed,
            two_way=two_way,
            orthogonal=orthogonal,
        )

    def polyline_arrow(
        self,
        points: list[tuple[float, float]],
        label: str = "",
        lx: float | None = None,
        ly: float | None = None,
        color: str = "#334155",
        dashed: bool = False,
        orthogonal: bool = True,
    ) -> None:
        pts_str = " ".join(f"{x},{y}" for x, y in points)
        dash_attr = ' stroke-dasharray="6,4"' if dashed else ""
        self.svg_items.append(
            f'<polyline points="{pts_str}" fill="none" stroke="{color}" '
            f'stroke-width="1.6" marker-end="url(#arrow)"{dash_attr}/>'
        )
        px = lx if lx is not None else points[len(points) // 2][0]
        py = ly if ly is not None else points[len(points) // 2][1] - 6
        if label:
            self._svg_text(px, py, label, size=11, weight="bold", fill=color)
        self._emit_edge_mx(
            points,
            label=label,
            label_x=px,
            label_y=py,
            color=color,
            dashed=dashed,
            two_way=False,
            orthogonal=orthogonal,
        )

    def ellipse(
        self,
        cx: float,
        cy: float,
        rx: float,
        ry: float,
        lines: list[str],
        fill: str = "#eff6ff",
        stroke: str = "#1d4ed8",
    ) -> None:
        self.svg_items.append(
            f'<ellipse cx="{cx}" cy="{cy}" rx="{rx}" ry="{ry}" fill="{fill}" stroke="{stroke}" stroke-width="1.6"/>'
        )
        start_y = cy - (len(lines) - 1) * 8 + 4
        for idx, ln in enumerate(lines):
            self._svg_text(cx, start_y + idx * 16, ln, size=12, weight="bold" if idx == 0 else "normal", fill="#0f172a")

        cid = self._alloc_id()
        val = escape(_mx_html_lines(lines, bold_first=True))
        self.mx_cells.append(
            f'<mxCell id="{cid}" value="{val}" '
            f'style="ellipse;whiteSpace=wrap;html=1;fillColor={fill};strokeColor={stroke};'
            f'strokeWidth=1.6;fontSize=12;fontColor=#0f172a;" vertex="1" parent="1">'
            f'<mxGeometry x="{cx - rx}" y="{cy - ry}" width="{2 * rx}" height="{2 * ry}" as="geometry"/>'
            f"</mxCell>"
        )

    def actor(self, cx: float, cy: float, label: str) -> None:
        self.svg_items.append(f'<circle cx="{cx}" cy="{cy - 22}" r="10" fill="#ffffff" stroke="#0f172a" stroke-width="1.6"/>')
        self.svg_items.append(f'<line x1="{cx}" y1="{cy - 12}" x2="{cx}" y2="{cy + 14}" stroke="#0f172a" stroke-width="1.6"/>')
        self.svg_items.append(f'<line x1="{cx - 14}" y1="{cy - 4}" x2="{cx + 14}" y2="{cy - 4}" stroke="#0f172a" stroke-width="1.6"/>')
        self.svg_items.append(f'<line x1="{cx}" y1="{cy + 14}" x2="{cx - 12}" y2="{cy + 32}" stroke="#0f172a" stroke-width="1.6"/>')
        self.svg_items.append(f'<line x1="{cx}" y1="{cy + 14}" x2="{cx + 12}" y2="{cy + 32}" stroke="#0f172a" stroke-width="1.6"/>')
        self._svg_text(cx, cy + 48, label, size=12, weight="bold", fill="#0f172a")

        cid = self._alloc_id()
        self.mx_cells.append(
            f'<mxCell id="{cid}" value="{escape(label)}" '
            f'style="shape=umlActor;verticalLabelPosition=bottom;verticalAlign=top;html=1;'
            f'outlineConnect=0;fillColor=#ffffff;strokeColor=#0f172a;strokeWidth=1.6;'
            f'fontSize=12;fontStyle=1;fontColor=#0f172a;" vertex="1" parent="1">'
            f'<mxGeometry x="{cx - 15}" y="{cy - 32}" width="30" height="62" as="geometry"/>'
            f"</mxCell>"
        )

    def diamond(
        self,
        cx: float,
        cy: float,
        w: float,
        h: float,
        label: str,
        fill: str = "#fef9c3",
        stroke: str = "#a16207",
    ) -> None:
        hw, hh = w / 2, h / 2
        pts = f"{cx},{cy - hh} {cx + hw},{cy} {cx},{cy + hh} {cx - hw},{cy}"
        self.svg_items.append(f'<polygon points="{pts}" fill="{fill}" stroke="{stroke}" stroke-width="1.6"/>')
        self._svg_text(cx, cy + 4, label, size=11, weight="bold", fill="#0f172a")

        cid = self._alloc_id()
        self.mx_cells.append(
            f'<mxCell id="{cid}" value="{escape(label)}" '
            f'style="rhombus;whiteSpace=wrap;html=1;fillColor={fill};strokeColor={stroke};'
            f'strokeWidth=1.6;fontSize=11;fontStyle=1;fontColor=#0f172a;" vertex="1" parent="1">'
            f'<mxGeometry x="{cx - hw}" y="{cy - hh}" width="{w}" height="{h}" as="geometry"/>'
            f"</mxCell>"
        )

    def render_diagram_tag(self) -> str:
        """Return <diagram>...</diagram> block for .drawio file."""
        cells_xml = "\n        ".join(self.mx_cells)
        return (
            f'  <diagram id="{escape(self.diagram_id)}" name="{escape(self.name)}">\n'
            f'    <mxGraphModel dx="1280" dy="820" grid="1" gridSize="10" guides="1" '
            f'tooltips="1" connect="1" arrows="1" fold="1" page="1" pageScale="1" '
            f'pageWidth="{self.width}" pageHeight="{self.height}" math="0" shadow="0">\n'
            f'      <root>\n'
            f'        {cells_xml}\n'
            f'      </root>\n'
            f'    </mxGraphModel>\n'
            f'  </diagram>'
        )

    def render_single_drawio(self) -> str:
        return (
            '<?xml version="1.0" encoding="UTF-8"?>\n'
            '<mxfile host="Electron" agent="IoT-Smart-Locker-Generator" version="24.0.0">\n'
            f"{self.render_diagram_tag()}\n"
            "</mxfile>\n"
        )

    def render_svg(self, embed_drawio: bool = True) -> str:
        content_attr = ""
        if embed_drawio:
            raw_mx = (
                '<mxfile host="Electron" agent="IoT-Smart-Locker-Generator" version="24.0.0">'
                + self.render_diagram_tag()
                + "</mxfile>"
            )
            content_attr = f' content="{escape(raw_mx, {"\"": "&quot;"})}"'

        header = (
            '<?xml version="1.0" encoding="UTF-8"?>\n'
            f'<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink" '
            f'width="{self.width}" height="{self.height}" '
            f'viewBox="-0.5 -0.5 {self.width} {self.height}"{content_attr}>\n'
            '<defs>\n'
            '  <marker id="arrow" markerWidth="10" markerHeight="7" refX="9" refY="3.5" orient="auto">\n'
            '    <polygon points="0 0, 10 3.5, 0 7" fill="#334155"/>\n'
            '  </marker>\n'
            '  <marker id="arrow-start" markerWidth="10" markerHeight="7" refX="1" refY="3.5" orient="auto">\n'
            '    <polygon points="10 0, 0 3.5, 10 7" fill="#334155"/>\n'
            '  </marker>\n'
            '</defs>\n'
            f'<rect x="0" y="0" width="{self.width}" height="{self.height}" fill="#ffffff"/>\n'
        )
        title_svg = (
            f'<text x="{self.width / 2}" y="28" font-family="Segoe UI, Arial, sans-serif" '
            f'font-size="17" font-weight="bold" fill="#0f172a" text-anchor="middle">'
            f'{escape(self.title)}</text>\n'
        )
        return header + title_svg + "\n".join(self.svg_items) + "\n</svg>\n"


def build_architecture() -> DualDiagramCanvas:
    c = DualDiagramCanvas(
        "arch-3-1",
        "Architecture_3_1",
        1160,
        700,
        "Figure 3.1: IoT Smart Locker System Architecture (4-Layer Code-First)",
    )
    c.rect(30, 50, 1100, 115, fill="#eff6ff", stroke="#2563eb", dashed=True)
    c.text(50, 72, "LAYER 1: PRESENTATION & EDGE USER INTERFACES", size=12, weight="bold", fill="#1d4ed8", anchor="start")
    c.box(70, 86, 460, 64, ["Customer Kiosk (Streamlit :8501)", "Camera / Upload Image -> HTTP + Header X-Kiosk-Key", "Supports Deposit, Two-Phase Retrieve & Call Staff"], fill="#ffffff", stroke="#1d4ed8")
    c.box(630, 86, 460, 64, ["Admin & Staff Dashboard (Streamlit :8502)", "JWT Authentication (RBAC ADMIN / STAFF)", "Locker Grid, PENDING_PICKUP, Emergency Open, CRUD & Logs"], fill="#ffffff", stroke="#1d4ed8")

    c.rect(30, 200, 1100, 178, fill="#f0fdf4", stroke="#16a34a", dashed=True)
    c.text(50, 222, "LAYERS 2 & 3: FASTAPI ROUTERS (RFC 9110) -> DOMAIN SERVICES (CLEAN ARCHITECTURE)", size=12, weight="bold", fill="#15803d", anchor="start")
    c.box(55, 236, 325, 55, ["Kiosk Router (/api/kiosk/*)", "SlidingWindowRateLimiter (429) & X-Kiosk-Key (401)"], fill="#ffffff", stroke="#16a34a")
    c.box(415, 236, 330, 55, ["Auth, Lockers, Users, Logs Routers", "JWT + bcrypt + RBAC (401/403/409)"], fill="#ffffff", stroke="#16a34a")
    c.box(780, 236, 325, 55, ["Background Housekeeping (5s)", "Offline Sweep, Pickup Timeout, Ghost Cancel"], fill="#ffffff", stroke="#16a34a")
    c.box(160, 306, 840, 62, ["LockerService (threading.RLock + SELECT ... FOR UPDATE)", "deposit_item() | retrieve_item() 2-phase | cleanup_session_states()", "emergency_open_locker() | _purge_biometric_data()"], fill="#dcfce7", stroke="#15803d")

    c.rect(30, 412, 1100, 115, fill="#fefce8", stroke="#ca8a04", dashed=True)
    c.text(50, 434, "LAYER 4: AI ENGINE, DATABASE & MESSAGING INFRASTRUCTURE", size=12, weight="bold", fill="#a16207", anchor="start")
    c.box(55, 450, 340, 64, ["FaceRecognitionService (OpenCV DNN)", "check_image_quality -> CLAHE -> YuNet -> SFace", "Cosine Distance <= 0.45 (128-D Open-Set)"], fill="#ffffff", stroke="#ca8a04")
    c.box(415, 450, 330, 64, ["SQLAlchemy 2.0 ORM (MySQL 8.0 / SQLite WAL)", "users | lockers | sessions | action_logs", "Composite Indexes & Biometric Purge"], fill="#ffffff", stroke="#ca8a04")
    c.box(765, 450, 340, 64, ["MQTTManager (paho-mqtt 2.x + TLS/Auth)", "Sign Command HMAC & Verify Status HMAC", "Wait ACK (MQTT_REQUIRE_ACK) & 2-Locker LWT"], fill="#ffffff", stroke="#ca8a04")

    c.rect(30, 560, 1100, 115, fill="#faf5ff", stroke="#7e22ce", dashed=True)
    c.text(50, 582, "IOT DEVICE LAYER: ESP32-DEVKIT-V1 & WOKWI SIMULATOR (1 ESP32 = 2 INDEPENDENT LOCKERS)", size=12, weight="bold", fill="#6b21a8", anchor="start")
    c.box(55, 598, 340, 64, ["MQTT Broker (HiveMQ / Mosquitto)", "Topic: iot_smartlocker_2026/locker/{1,2}/command", "Topic: .../status & .../status (LWT)"], fill="#ffffff", stroke="#7e22ce")
    c.box(415, 598, 330, 64, ["ESP32 Firmware (millis() Non-blocking)", "Verify HMAC + NTP (<=60s) + QoS 1 Dedup (32)", "5s Auto-Lock, 30s Alert, Send ACK & 2-Locker LWT"], fill="#ffffff", stroke="#7e22ce")
    c.box(765, 598, 340, 64, ["Hardware / Wokwi (2 Channels + LCD + Buzzer)", "L1: Relay GPIO26, Reed GPIO32 | L2: GPIO27, GPIO33", "LCD 16x2 I2C (GPIO21,22) | Buzzer GPIO15"], fill="#ffffff", stroke="#7e22ce")

    # Orthogonal connectors
    c.arrow(217, 150, 217, 236, "HTTP/REST", label_dx=42, label_dy=-4, orthogonal=True)
    c.polyline_arrow([(780, 150), (780, 182), (580, 182), (580, 236)], "HTTP + JWT", lx=680, ly=176)
    c.arrow(217, 291, 217, 306, orthogonal=True)
    c.arrow(580, 291, 580, 306, orthogonal=True)
    c.arrow(942, 291, 942, 306, orthogonal=True)
    c.arrow(225, 368, 225, 450, "128-D", label_dx=28, label_dy=-4, orthogonal=True)
    c.arrow(580, 368, 580, 450, "ORM Tx", label_dx=30, label_dy=-4, orthogonal=True)
    c.arrow(935, 368, 935, 450, "Command/ACK", label_dx=48, label_dy=-4, orthogonal=True)
    c.polyline_arrow([(935, 514), (935, 542), (225, 542), (225, 598)], "MQTT QoS 1", lx=580, ly=536)
    c.arrow(395, 630, 415, 630, two_way=True, orthogonal=True)
    c.arrow(745, 630, 765, 630, two_way=True, orthogonal=True)
    return c


def build_use_case() -> DualDiagramCanvas:
    c = DualDiagramCanvas(
        "usecase-4-1",
        "UseCase_4_1",
        1060,
        665,
        "Figure 4.1: IoT Smart Locker System Use Case Diagram",
    )
    c.rect(200, 50, 660, 555, fill="#f8fafc", stroke="#334155", rx=12)
    c.text(530, 76, "IOT SMART LOCKER SYSTEM", size=14, weight="bold", fill="#0f172a")

    c.actor(95, 160, "Customer")
    c.actor(95, 450, "Staff")
    c.actor(965, 450, "Admin")
    c.actor(965, 160, "ESP32 / Wokwi")

    c.ellipse(390, 125, 115, 26, ["Deposit Item (Check-in)"])
    c.ellipse(390, 210, 125, 26, ["Two-Phase Retrieve"])
    c.ellipse(685, 165, 130, 30, ["Verify Face", "(YuNet + SFace 128-D)"])
    c.ellipse(390, 295, 115, 26, ["Call Staff for Support"])

    c.ellipse(410, 390, 125, 26, ["Login & Monitor Lockers"])
    c.ellipse(410, 465, 130, 26, ["Emergency Open Locker"])
    c.ellipse(410, 540, 130, 26, ["Update / Maintain Locker"])

    c.ellipse(710, 415, 115, 26, ["Create / Delete Locker"])
    c.ellipse(710, 490, 115, 26, ["Manage Staff (CRUD)"])
    c.ellipse(710, 565, 115, 26, ["View Action Logs"])

    c.ellipse(700, 275, 130, 28, ["Actuate Lock & Monitor", "Door / 30s Alert via MQTT"])

    c.arrow(125, 150, 275, 125)
    c.arrow(125, 165, 265, 210)
    c.arrow(125, 180, 275, 295)

    p1 = _ellipse_edge_point(685, 165, 130, 30, 505, 125)
    p2 = _ellipse_edge_point(685, 165, 130, 30, 515, 210)
    c.arrow(505, 125, p1[0], p1[1], "<<include>>", label_dx=-6, label_dy=-12, dashed=True, color="#1d4ed8")
    c.arrow(515, 210, p2[0], p2[1], "<<include>>", label_dx=-4, label_dy=16, dashed=True, color="#1d4ed8")

    p_esp = _ellipse_edge_point(700, 275, 130, 28, 935, 160)
    c.arrow(935, 160, p_esp[0], p_esp[1])

    c.arrow(125, 440, 285, 390)
    c.arrow(125, 450, 280, 465)
    c.arrow(125, 465, 280, 540)

    c.arrow(935, 435, 825, 415)
    c.arrow(935, 455, 825, 490)
    c.arrow(935, 475, 825, 565)
    c.polyline_arrow(
        [(965, 515), (965, 630), (95, 630), (95, 512)],
        "Inherits Staff Role (Generalization)",
        lx=530,
        ly=624,
        color="#475569",
        dashed=True,
    )
    return c


def build_activity_kiosk() -> DualDiagramCanvas:
    c = DualDiagramCanvas(
        "act-4-2a",
        "Activity_4_2a_Kiosk",
        1120,
        790,
        "Figure 4.2a: Activity Diagram - Customer Kiosk (Deposit & Two-Phase Retrieve)",
    )
    lanes = [
        (30, 250, "Customer / Kiosk (:8501)", "#eff6ff"),
        (280, 520, "Backend FastAPI + AI (YuNet/SFace)", "#f0fdf4"),
        (800, 290, "MQTT Broker & ESP32 (2 Channels)", "#faf5ff"),
    ]
    for lx, lw, title, bg in lanes:
        c.rect(lx, 50, lw, 715, fill=bg, stroke="#475569", rx=6)
        c.text(lx + lw / 2, 72, title, size=13, weight="bold", fill="#0f172a")

    c.box(55, 118, 210, 48, ["Capture / Upload Face Image", "Send with Header X-Kiosk-Key"], fill="#ffffff", stroke="#1d4ed8")
    c.box(315, 115, 215, 54, ["Verify X-Kiosk-Key (401)", "& IP Rate Limit (429)", "check_image_quality + CLAHE"], fill="#ffffff", stroke="#15803d")
    c.diamond(660, 142, 130, 56, "Valid Image?")
    c.box(55, 210, 210, 46, ["Return 400 Bad Request", "Prompt User to Retake Photo"], fill="#fee2e2", stroke="#b91c1c")

    c.box(315, 215, 215, 48, ["Extract 128-D Embedding", "Cosine Match <= 0.45"], fill="#ffffff", stroke="#15803d")
    c.diamond(660, 239, 130, 56, "Select Flow?")

    c.box(305, 320, 225, 56, ["[DEPOSIT] Check Duplicate Face", "ACTIVE/PENDING_PICKUP -> 409", "RLock + Pick Free Locker (503)"], fill="#ffffff", stroke="#15803d")
    c.box(305, 402, 225, 52, ["Create Session ACTIVE", "Set Locker = OCCUPIED", "Publish OPEN + HMAC"], fill="#ffffff", stroke="#15803d")

    c.box(565, 320, 210, 56, ["[RETRIEVE] Match Face (401)", "Set PENDING_PICKUP (+60s)", "Keep Locker = OCCUPIED"], fill="#ffffff", stroke="#15803d")
    c.box(565, 402, 210, 52, ["Publish OPEN + HMAC", "Allow Re-scan REOPEN_PICKUP"], fill="#ffffff", stroke="#15803d")

    c.box(825, 315, 240, 62, ["ESP32 Verify HMAC + NTP", "QoS 1 Dedup (ring buffer 32)", "Send ACK (ack_command_id)"], fill="#ffffff", stroke="#7e22ce")
    c.diamond(945, 445, 140, 54, "ACK Received?")
    c.box(305, 505, 235, 48, ["Rollback DB & Purge Temp Image", "Return HTTP 503 Unavailable"], fill="#fee2e2", stroke="#b91c1c")

    c.box(825, 525, 240, 56, ["Unlock Relay 5s (millis)", "Door Open -> Close (OPEN->CLOSED)", "Trigger Alert if Open > 30s"], fill="#ffffff", stroke="#7e22ce")

    c.box(305, 605, 470, 52, ["Receive status OPEN -> CLOSED in PENDING_PICKUP", "Mark COMPLETED + Purge Image/Vector + Set AVAILABLE"], fill="#dcfce7", stroke="#15803d")
    c.box(305, 678, 470, 58, ["Timeout Rules:", "60s Unopened Pickup -> Revert ACTIVE (PICKUP_TIMEOUT_REVERT)", "90s Unopened Deposit -> Cancel CANCELLED (ABANDONED_DEPOSIT) + Purge"], fill="#fef9c3", stroke="#a16207")

    # Orthogonal non-crossing routes
    c.arrow(265, 142, 315, 142, orthogonal=True)
    c.arrow(530, 142, 595, 142, orthogonal=True)
    c.polyline_arrow([(660, 114), (660, 96), (40, 96), (40, 233), (55, 233)], "No (400)", lx=450, ly=90, color="#b91c1c")
    c.polyline_arrow([(660, 170), (660, 188), (422, 188), (422, 215)], "Yes", lx=540, ly=182, color="#15803d")
    c.arrow(530, 239, 595, 239, orthogonal=True)
    c.polyline_arrow([(660, 267), (660, 292), (417, 292), (417, 320)], "Deposit", lx=510, ly=286, color="#15803d")
    c.polyline_arrow([(725, 239), (788, 239), (788, 304), (670, 304), (670, 320)], "Retrieve", lx=755, ly=270, color="#15803d")
    c.arrow(417, 376, 417, 402, orthogonal=True)
    c.arrow(670, 376, 670, 402, orthogonal=True)

    # Merge Deposit + Retrieve MQTT OPEN along y=474 -> x=790 -> y=346 -> ESP32
    c.polyline_arrow([(417, 454), (417, 474), (790, 474), (790, 346), (825, 346)], "MQTT OPEN", lx=600, ly=468, color="#334155")
    c.polyline_arrow([(670, 454), (670, 474), (790, 474), (790, 346), (825, 346)], "", color="#334155")

    c.arrow(945, 377, 945, 418, orthogonal=True)
    c.polyline_arrow([(875, 445), (812, 445), (812, 529), (540, 529)], "No / Timeout (503)", lx=675, ly=522, color="#b91c1c")
    c.arrow(945, 472, 945, 525, "ACK OK", label_dx=32, label_dy=-4, orthogonal=True)
    c.polyline_arrow([(945, 581), (945, 631), (775, 631)], "OPEN->CLOSED", lx=860, ly=624, color="#15803d")
    c.arrow(540, 657, 540, 678, orthogonal=True)
    return c


def build_activity_locker() -> DualDiagramCanvas:
    c = DualDiagramCanvas(
        "act-4-2b",
        "Activity_4_2b_Locker_Management",
        960,
        560,
        "Figure 4.2b: Activity Diagram - Locker Management Subsystem",
    )
    c.box(40, 60, 200, 52, ["Login Dashboard (:8502)", "Verify JWT (STAFF / ADMIN)"], fill="#eff6ff", stroke="#1d4ed8")
    c.box(290, 60, 230, 52, ["GET /api/lockers", "View Locker Grid, door_opened,", "PENDING_PICKUP & 30s Alerts"], fill="#f0fdf4", stroke="#15803d")
    c.diamond(630, 86, 150, 56, "Select Action?")

    c.box(40, 200, 270, 68, ["1. Emergency Open (STAFF / ADMIN)", "POST /api/lockers/{id}/emergency-open", "Send MQTT OPEN + HMAC, Wait ACK"], fill="#ffffff", stroke="#b91c1c")
    c.box(40, 295, 270, 64, ["Close ACTIVE/PENDING_PICKUP", "-> COMPLETED + Purge Biometrics", "Set AVAILABLE + Write ActionLog"], fill="#dcfce7", stroke="#15803d")

    c.box(345, 200, 260, 68, ["2. Update Locker (STAFF / ADMIN)", "PATCH /api/lockers/{id}", "Edit label / MAINTENANCE / online"], fill="#ffffff", stroke="#ca8a04")
    c.diamond(475, 315, 160, 56, "Live Session?")
    c.box(345, 405, 260, 52, ["Return 409 Conflict (RFC 9110)", "Block Maintenance on Occupied Locker"], fill="#fee2e2", stroke="#b91c1c")
    c.box(345, 480, 260, 50, ["Save DB + Write ActionLog", "Return 200 OK (403 if STAFF edits #)"], fill="#dcfce7", stroke="#15803d")

    c.box(660, 200, 260, 68, ["3. Create / Delete (ADMIN Only)", "POST /api/lockers | DELETE /{id}", "STAFF Request -> 403 Forbidden"], fill="#ffffff", stroke="#7e22ce")
    c.box(660, 295, 260, 64, ["Check Duplicate ID / Number (409)", "Block Deleting OCCUPIED Locker (409)", "Update DB + Write ActionLog"], fill="#faf5ff", stroke="#7e22ce")

    c.arrow(240, 86, 290, 86, orthogonal=True)
    c.arrow(520, 86, 555, 86, orthogonal=True)
    c.polyline_arrow([(630, 114), (630, 148), (175, 148), (175, 200)], "Emergency", lx=310, ly=142, color="#b91c1c")
    c.polyline_arrow([(630, 114), (630, 148), (475, 148), (475, 200)], "Update", lx=555, ly=142, color="#a16207")
    c.polyline_arrow([(705, 86), (790, 86), (790, 200)], "CRUD (ADMIN)", lx=790, ly=78, color="#7e22ce")
    c.arrow(175, 268, 175, 295, orthogonal=True)
    c.arrow(475, 268, 475, 287, orthogonal=True)
    c.arrow(475, 343, 475, 405, "Yes (409)", label_dx=34, label_dy=-4, orthogonal=True)
    c.polyline_arrow([(555, 315), (632, 315), (632, 505), (605, 505)], "No", lx=632, ly=425, color="#15803d")
    c.arrow(790, 268, 790, 295, orthogonal=True)
    return c


def build_activity_staff() -> DualDiagramCanvas:
    c = DualDiagramCanvas(
        "act-4-2c",
        "Activity_4_2c_Staff_Management",
        920,
        460,
        "Figure 4.2c: Activity Diagram - Staff Management & Action Logs (RBAC)",
    )
    c.box(40, 60, 210, 52, ["User Login", "POST /api/auth/login -> JWT"], fill="#eff6ff", stroke="#1d4ed8")
    c.diamond(360, 86, 150, 56, "role == ADMIN?")
    c.box(40, 185, 240, 58, ["STAFF Account Restricted", "Calls to /api/users & /api/logs", "return 403 Forbidden"], fill="#fee2e2", stroke="#b91c1c")

    c.box(520, 60, 320, 52, ["Unlock Staff Management Module", "and Action Logs Tab (/api/logs)"], fill="#dcfce7", stroke="#15803d")
    c.diamond(680, 170, 170, 54, "Select ADMIN Task?")

    c.box(330, 270, 235, 80, ["Create Staff (POST /api/users)", "Check Duplicate Username (409)", "Hash Password with bcrypt", "Log USER_MGMT -> 201 Created"], fill="#ffffff", stroke="#15803d")
    c.box(590, 270, 265, 80, ["Update / Delete (PATCH / DELETE)", "Prevent Self-Lock / Self-Delete (400)", "Update role, password, is_active", "Log USER_MGMT -> 200 OK"], fill="#ffffff", stroke="#15803d")
    c.box(330, 375, 525, 56, ["Query Action Logs (GET /api/logs?action=...&locker_id=...)", "Audit CHECK_IN, CHECK_OUT, PICKUP_COMPLETED, PICKUP_TIMEOUT_REVERT, ABANDONED_DEPOSIT, EMERGENCY_OPEN"], fill="#faf5ff", stroke="#7e22ce")

    c.arrow(250, 86, 285, 86, orthogonal=True)
    c.polyline_arrow([(360, 114), (360, 148), (160, 148), (160, 185)], "No (STAFF)", lx=260, ly=142, color="#b91c1c")
    c.arrow(435, 86, 520, 86, "Yes (ADMIN)", label_dy=-8, orthogonal=True)
    c.arrow(680, 112, 680, 143, orthogonal=True)
    c.polyline_arrow([(595, 170), (447, 170), (447, 270)], "Create", lx=520, ly=162, color="#15803d")
    c.polyline_arrow([(680, 197), (680, 228), (722, 228), (722, 270)], "Update/Delete", lx=725, ly=222, color="#15803d")
    c.polyline_arrow([(765, 170), (885, 170), (885, 403), (855, 403)], "Audit Logs", lx=845, ly=260, color="#7e22ce")
    return c


def build_class_diagram() -> DualDiagramCanvas:
    c = DualDiagramCanvas(
        "class-4-3",
        "Class_4_3",
        1180,
        780,
        "Figure 4.3: Class Diagram - 4-Layer FastAPI Architecture (Code-First Synced)",
    )
    h_kr = c.class_card(
        35,
        74,
        255,
        "KioskRouter (routers/kiosk.py)",
        ["- rate_limiter: SlidingWindowRateLimiter"],
        [
            "+ verify_kiosk_key(x_kiosk_key)",
            "+ enforce_rate_limit(request)",
            "+ kiosk_deposit(file, db)",
            "+ kiosk_retrieve(file, db)",
            "+ kiosk_call_staff(payload, db)",
        ],
        header_bg="#dbeafe",
    )
    h_lr = c.class_card(
        315,
        74,
        265,
        "LockersRouter (routers/lockers.py)",
        [],
        [
            "+ list_lockers(db): List[LockerRead]",
            "+ create_locker(payload, db, user)",
            "+ update_locker(id, payload, db, user)",
            "+ delete_locker(id, db, user)",
            "+ emergency_open(id, payload, db, user)",
        ],
        header_bg="#dbeafe",
    )
    h_ls = c.class_card(
        665,
        74,
        480,
        "LockerService (services/locker_service.py)",
        ["- _locker_tx_lock: threading.RLock", "- LIVE_SESSION_STATUSES = ('ACTIVE','PENDING_PICKUP')"],
        [
            "+ cleanup_session_states(db): None",
            "+ refresh_support_requests(db): None",
            "+ deposit_item(db, image_bytes): dict",
            "+ retrieve_item(db, image_bytes): dict",
            "+ emergency_open_locker(db, id, user, reason): dict",
            "- _purge_biometric_data(session): None",
        ],
        header_bg="#dcfce7",
    )

    c.class_card(
        35,
        320,
        265,
        "AuthSecurity (app/auth.py)",
        ["- bearer_scheme: HTTPBearer"],
        [
            "+ hash_password(plain): str",
            "+ verify_password(plain, hash): bool",
            "+ create_access_token(user): str",
            "+ get_current_user(cred, db): User",
            "+ require_admin(user): User",
        ],
        header_bg="#fee2e2",
    )
    c.class_card(
        330,
        320,
        355,
        "FaceRecognitionService (app/face.py)",
        ["+ modelName: str", "+ distanceThreshold: float = 0.45"],
        [
            "+ checkImageQuality(bgr_frame): bool",
            "+ apply_clahe_lighting(bgr_img): ndarray",
            "+ extractEmbedding(image_bytes): list[float]",
            "+ calculateDistance(vec_a, vec_b): float",
            "+ findMatch(emb, active_sessions): (id, dist)",
            "+ remove_face_image(rel_path): None",
        ],
        header_bg="#fef9c3",
    )
    c.class_card(
        715,
        320,
        430,
        "MQTTManager (app/mqtt_client.py)",
        ["- _client: mqtt.Client", "- _ack_events: dict[str, Event]"],
        [
            "+ sign_command(id, cmd, cmd_id, ts): str",
            "+ sign_status(id, door, lock, alert, ack, ts, up): str",
            "+ publish_command(id, cmd, reason, sid, wait_ack): bool",
            "+ handle_status_payload(id, payload, verify_hmac): None",
            "+ refresh_online_states(db, enforce_all): None",
        ],
        header_bg="#f3e8ff",
    )

    c.class_card(
        35,
        550,
        235,
        "User (ORM: users)",
        [
            "+ id: int (PK)",
            "+ username: str (UNIQUE)",
            "+ password_hash: str",
            "+ full_name: str",
            "+ role: Enum(ADMIN, STAFF)",
            "+ is_active: bool",
        ],
        ["+ created_at: datetime"],
        header_bg="#e2e8f0",
    )
    c.class_card(
        290,
        550,
        270,
        "Locker (ORM: lockers)",
        [
            "+ id: int (PK)",
            "+ locker_number: int (UNIQUE)",
            "+ label: str",
            "+ status: Enum(AVAILABLE, OCCUPIED, ...)",
            "+ door_state: Enum(CLOSED, OPEN)",
            "+ lock_state: Enum(LOCKED, UNLOCKED)",
            "+ online: bool | alert: str?",
        ],
        ["+ updated_at: datetime"],
        header_bg="#e2e8f0",
    )
    c.class_card(
        615,
        550,
        295,
        "LockerSession (ORM: sessions)",
        [
            "+ id: int (PK) | locker_id: int (FK)",
            "+ face_embedding: JSON (128-D)",
            "+ face_image_path: str ('PURGED')",
            "+ status: Enum(ACTIVE, PENDING_PICKUP, ...)",
            "+ door_opened / pickup_door_opened: bool",
            "+ pickup_expires_at / biometric_purged_at",
        ],
        ["+ check_in_at / check_out_at: datetime"],
        header_bg="#e2e8f0",
    )
    c.class_card(
        935,
        550,
        220,
        "ActionLog (ORM: action_logs)",
        [
            "+ id: int (PK)",
            "+ locker_id: int? (FK)",
            "+ session_id: int? (FK)",
            "+ user_id: int? (FK)",
            "+ action: str(50)",
            "+ details: str(500)?",
        ],
        ["+ created_at: datetime"],
        header_bg="#e2e8f0",
    )

    # Clean non-crossing orthogonal routing anchored to exact card bounds
    c.polyline_arrow([(162, 74), (162, 48), (905, 48), (905, 74)], "delegates", lx=530, ly=42)
    c.arrow(580, 145, 665, 145, "delegates", label_dy=-8, orthogonal=True)
    c.polyline_arrow([(365, 74 + h_lr), (365, 282), (240, 282), (240, 320)], "RBAC", lx=302, ly=276, dashed=True)
    c.polyline_arrow([(700, 74 + h_ls), (700, 290), (508, 290), (508, 320)], "uses", lx=604, ly=284)
    c.arrow(905, 74 + h_ls, 905, 320, "uses", label_dx=22, label_dy=-2, orthogonal=True)
    c.arrow(560, 640, 615, 640, "1..*", label_dy=-8, orthogonal=True)
    c.arrow(910, 640, 935, 640, "0..*", label_dy=-8, orthogonal=True)
    return c


def build_erd() -> DualDiagramCanvas:
    c = DualDiagramCanvas(
        "erd-4-4",
        "ERD_4_4",
        1150,
        620,
        "Figure 4.4: Entity Relationship Diagram (ERD) - Normalized Physical Schema",
    )
    c.class_card(
        40,
        80,
        245,
        "users",
        [
            "PK  id : INT (AUTO_INCREMENT)",
            "UK  username : VARCHAR(50)",
            "    password_hash : VARCHAR(255)",
            "    full_name : VARCHAR(100)",
            "    role : ENUM('ADMIN','STAFF')",
            "    is_active : BOOLEAN",
            "    created_at : DATETIME",
        ],
        ["Index: ix_users_username"],
        header_bg="#dbeafe",
    )
    c.class_card(
        345,
        65,
        355,
        "lockers",
        [
            "PK  id : INT (matches ESP32 channel)",
            "UK  locker_number : INT",
            "    label : VARCHAR(50)",
            "    status : ENUM('AVAILABLE','OCCUPIED',",
            "             'MAINTENANCE','ERROR','DISABLED')",
            "    door_state : ENUM('CLOSED','OPEN')",
            "    lock_state : ENUM('LOCKED','UNLOCKED')",
            "    alert : VARCHAR(50) NULL",
            "    support_requested_at : DATETIME NULL",
            "    support_note : VARCHAR(400) NULL",
            "    online : BOOLEAN | last_seen_at : DATETIME",
            "    updated_at : DATETIME",
        ],
        ["Index: ix_lockers_status_online (status, online)"],
        header_bg="#dcfce7",
    )
    c.class_card(
        775,
        65,
        335,
        "sessions",
        [
            "PK  id : INT (AUTO_INCREMENT)",
            "FK  locker_id : INT -> lockers.id",
            "FK  ended_by_user_id : INT? -> users.id",
            "    face_embedding : JSON (128-D / [])",
            "    face_image_path : VARCHAR(255)",
            "    status : ENUM('ACTIVE','PENDING_PICKUP',",
            "             'COMPLETED','CANCELLED')",
            "    door_opened : BOOLEAN",
            "    pickup_door_opened : BOOLEAN",
            "    pickup_expires_at : DATETIME NULL",
            "    biometric_purged_at : DATETIME NULL",
            "    check_in_at / check_out_at : DATETIME",
            "    note : VARCHAR(255) NULL",
        ],
        ["Index: ix_sessions_locker_status (locker_id, status)"],
        header_bg="#fef9c3",
    )
    c.class_card(
        375,
        405,
        340,
        "action_logs",
        [
            "PK  id : INT (AUTO_INCREMENT)",
            "FK  locker_id : INT? -> lockers.id",
            "FK  session_id : INT? -> sessions.id",
            "FK  user_id : INT? -> users.id",
            "    action : VARCHAR(50)",
            "    details : VARCHAR(500) NULL",
            "    created_at : DATETIME",
        ],
        ["Indexes: locker_id, session_id, action, created_at"],
        header_bg="#f3e8ff",
    )

    c.arrow(700, 165, 775, 165, "1..*", label_dy=-8, color="#0f172a", orthogonal=True)
    c.polyline_arrow([(162, 270), (162, 480), (375, 480)], "users (1) -- (0..*) action_logs", lx=268, ly=472, color="#475569")
    c.arrow(525, 362, 525, 405, "1..*", label_dx=22, color="#475569", orthogonal=True)
    c.polyline_arrow([(945, 362), (945, 480), (715, 480)], "sessions (1) -- (0..*) action_logs", lx=830, ly=472, color="#475569")
    return c


def build_dfd_level0() -> DualDiagramCanvas:
    c = DualDiagramCanvas(
        "dfd-4-5",
        "DFD_4_5",
        1180,
        560,
        "Figure 4.5: Data Flow Diagram Level 0 (DFD Level 0 - Actual Architecture)",
    )
    cx, cy, rx, ry = 590, 280, 155, 78
    c.ellipse(cx, cy, rx, ry, ["0. Smart Locker", "Management System", "(FastAPI + AI + DB + MQTT)"], fill="#eff6ff", stroke="#1d4ed8")

    c.box(25, 105, 200, 84, ["Customer (Kiosk)", "Kiosk camera captures", "face image at terminal"], fill="#f8fafc", stroke="#0f172a")
    c.box(25, 365, 200, 84, ["Staff (STAFF)", "Manage lockers, emergency open", "(NO access to Action Logs)"], fill="#f8fafc", stroke="#0f172a")
    c.box(955, 105, 200, 84, ["Administrator (ADMIN)", "Locker CRUD, Staff CRUD,", "audit Action Logs"], fill="#f8fafc", stroke="#0f172a")
    c.box(955, 365, 200, 84, ["ESP32 / Wokwi Device", "Drive 2 Relays, read 2 Reed", "switches, LCD & Buzzer"], fill="#faf5ff", stroke="#7e22ce")

    # Strictly orthogonal non-crossing flows hitting exact ellipse perimeter points
    y_in_top = round(cy - ry * math.sqrt(1 - ((510 - cx) / rx) ** 2), 1)
    y_in_bot = round(cy + ry * math.sqrt(1 - ((510 - cx) / rx) ** 2), 1)
    y_out_top = round(cy - ry * math.sqrt(1 - ((455 - cx) / rx) ** 2), 1)
    y_out_bot = round(cy + ry * math.sqrt(1 - ((455 - cx) / rx) ** 2), 1)

    c.polyline_arrow([(225, 124), (510, 124), (510, y_in_top)], "Face Photo + Deposit / Retrieve", lx=365, ly=116)
    c.polyline_arrow([(455, y_out_top), (455, 172), (225, 172)], "Locker #, PENDING_PICKUP", lx=340, ly=188, color="#15803d")

    c.polyline_arrow([(225, 382), (455, 382), (455, y_out_bot)], "JWT, Maint. / Emergency Cmd", lx=340, ly=374)
    c.polyline_arrow([(510, y_in_bot), (510, 430), (225, 430)], "Locker status, 30s alerts", lx=365, ly=446, color="#15803d")

    c.polyline_arrow([(955, 124), (670, 124), (670, y_in_top)], "JWT, locker & user config", lx=815, ly=116)
    c.polyline_arrow([(725, y_out_top), (725, 172), (955, 172)], "Lockers, Users & Action Logs", lx=840, ly=188, color="#15803d")

    c.polyline_arrow([(725, y_out_bot), (725, 382), (955, 382)], "MQTT OPEN + HMAC-SHA256", lx=840, ly=374, color="#7e22ce")
    c.polyline_arrow([(955, 430), (670, 430), (670, y_in_bot)], "Door, ACK, Heartbeat, LWT", lx=815, ly=446, color="#a16207")
    return c


def build_sequence() -> DualDiagramCanvas:
    c = DualDiagramCanvas(
        "seq-5-3",
        "Sequence_5_3",
        1180,
        780,
        "Figure 5.3: Sequence Diagram - Deposit & Two-Phase Retrieve Flow",
    )
    actors = [
        (90, "Customer / Kiosk"),
        (285, "FastAPI Router"),
        (490, "LockerService & DB"),
        (695, "FaceEngine AI"),
        (890, "MQTT Broker"),
        (1080, "ESP32 (2 Channels)"),
    ]
    for ax, label in actors:
        c.box(ax - 70, 50, 140, 36, [label], fill="#e2e8f0", stroke="#1e293b", rx=6)
        c.lifeline(ax, 86, 745)

    c.rect(25, 100, 1130, 275, fill="none", stroke="#2563eb", dashed=True)
    c.text(40, 118, "PHASE A: DEPOSIT (CHECK-IN)", size=12, weight="bold", fill="#1d4ed8", anchor="start")
    c.arrow(90, 145, 285, 145, "1. POST /api/kiosk/deposit + X-Kiosk-Key", label_dy=-7)
    c.arrow(285, 175, 695, 175, "2. check_image_quality + CLAHE + YuNet + SFace", label_dy=-7)
    c.arrow(695, 205, 490, 205, "3. 128-D embedding", label_dy=-7, dashed=True)
    c.arrow(285, 235, 490, 235, "4. RLock + Dup(409) + FOR UPDATE(503)", label_dy=-7)
    c.arrow(490, 265, 890, 265, "5. Publish OPEN + command_id + ts + HMAC", label_dy=-7)
    c.arrow(890, 290, 1080, 290, "6. Forward command (QoS 1)", label_dy=-7)
    c.arrow(1080, 318, 890, 318, "7. Verify HMAC/NTP -> Unlock 5s + ACK", label_dy=-7, color="#7e22ce")
    c.arrow(890, 340, 490, 340, "8. Valid ACK -> db.commit()", label_dy=-7, color="#15803d")
    c.arrow(490, 364, 90, 364, "9. 200 OK (or rollback + 503 on ACK timeout)", label_dy=-7, dashed=True)

    c.rect(25, 392, 1130, 345, fill="none", stroke="#15803d", dashed=True)
    c.text(40, 410, "PHASE B: TWO-PHASE RETRIEVE (ACTIVE -> PENDING_PICKUP -> COMPLETED)", size=12, weight="bold", fill="#15803d", anchor="start")
    c.arrow(90, 438, 285, 438, "10. POST /api/kiosk/retrieve + face image", label_dy=-7)
    c.arrow(285, 466, 695, 466, "11. Extract 128-D embedding", label_dy=-7)
    c.arrow(695, 494, 490, 494, "12. Cosine match <= 0.45 (401 on mismatch)", label_dy=-7, dashed=True)
    c.arrow(490, 524, 890, 524, "13. Set PENDING_PICKUP (+60s), keep OCCUPIED, send OPEN+HMAC", label_dy=-7)
    c.arrow(890, 550, 1080, 550, "14. Unlock latch 5s + ACK", label_dy=-7)
    c.arrow(490, 578, 90, 578, "15. 200 OK (PENDING_PICKUP; allows REOPEN_PICKUP within 60s)", label_dy=-7, dashed=True)

    c.arrow(1080, 612, 890, 612, "16. Door opened: status door=OPEN (+HMAC)", label_dy=-7, color="#a16207")
    c.arrow(890, 638, 490, 638, "17. Record pickup_door_opened = True", label_dy=-7, color="#a16207")
    c.arrow(1080, 668, 890, 668, "18. Door closed: status door=CLOSED (+HMAC)", label_dy=-7, color="#15803d")
    c.arrow(890, 694, 490, 694, "19. Mark COMPLETED + Purge biometrics + AVAILABLE", label_dy=-7, color="#15803d")
    c.text(590, 722, "[If 60s expires with door unopened: revert to ACTIVE (PICKUP_TIMEOUT_REVERT)]", size=11, weight="bold", fill="#b91c1c")
    return c


def build_esp32_fsm() -> DualDiagramCanvas:
    c = DualDiagramCanvas(
        "fsm-6-2",
        "ESP32_FSM_6_2",
        1060,
        600,
        "Figure 6.2: Finite State Machine (FSM) - 2-Channel Non-Blocking ESP32 Firmware",
    )
    c.box(40, 235, 190, 72, ["BOOT & CONNECT", "GPIO 26/27, 32/33, 21/22, 15", "WiFi + NTP (configTime)", "MQTT + 2-Locker LWT"], fill="#e2e8f0", stroke="#1e293b")
    c.box(290, 235, 210, 72, ["LOCKED_IDLE", "Relay LOW | LCD L1/L2", "Heartbeat every 10s (HMAC)", "Wait MQTT QoS 1 Command"], fill="#f0fdf4", stroke="#15803d")

    c.box(290, 75, 260, 86, ["VERIFY COMMAND", "1. Verify HMAC-SHA256", "2. Check NTP |now - ts| <= 60s", "3. Dedup ring buffer (32 IDs)"], fill="#eff6ff", stroke="#1d4ed8")
    c.box(615, 75, 220, 86, ["UNLOCKED_5S", "Relay HIGH | Buzzer beep 250ms", "Store unlockedAt = millis()", "Send ACK (ack_command_id)"], fill="#fef9c3", stroke="#ca8a04")

    c.box(615, 235, 220, 72, ["DOOR_OPEN", "Reed Switch HIGH", "Store doorOpenedAt = millis()", "Publish door=OPEN (+HMAC)"], fill="#ffedd5", stroke="#c2410c")
    c.box(615, 385, 260, 80, ["DOOR_OPEN_TIMEOUT", "Open > 30000ms elapsed", "Pulse Buzzer every 500ms", "Publish alert=DOOR_OPEN_TIMEOUT"], fill="#fee2e2", stroke="#b91c1c")
    c.box(290, 395, 220, 68, ["DOOR_CLOSED_RESET", "Reed Switch LOW", "Stop Buzzer & clear alert=NONE", "Publish door=CLOSED (+HMAC)"], fill="#dcfce7", stroke="#15803d")

    c.arrow(230, 271, 290, 271, "Connected", orthogonal=True)
    c.arrow(395, 235, 395, 161, "Receive OPEN", label_dx=42, orthogonal=True)
    c.arrow(550, 118, 615, 118, "Valid", orthogonal=True)
    c.polyline_arrow([(725, 161), (725, 198), (460, 198), (460, 235)], "5000ms elapsed -> Auto Lock", lx=595, ly=192, color="#334155")
    c.arrow(500, 271, 615, 271, "Door Open", label_dy=-8, orthogonal=True)
    c.arrow(725, 307, 725, 385, "now - doorOpenedAt >= 30s", label_dx=78, orthogonal=True)
    c.arrow(615, 425, 510, 425, "Door Closed", label_dy=-8, orthogonal=True)
    c.polyline_arrow([(640, 307), (640, 345), (460, 345), (460, 395)], "Closed < 30s", lx=550, ly=339, color="#15803d")
    c.arrow(395, 395, 395, 307, "Return IDLE", label_dx=-42, orthogonal=True)
    return c


DIAGRAMS = {
    "Architecture_3_1": build_architecture,
    "UseCase_4_1": build_use_case,
    "Activity_4_2a_Kiosk": build_activity_kiosk,
    "Activity_4_2b_Locker_Management": build_activity_locker,
    "Activity_4_2c_Staff_Management": build_activity_staff,
    "Class_4_3": build_class_diagram,
    "ERD_4_4": build_erd,
    "DFD_4_5": build_dfd_level0,
    "Sequence_5_3": build_sequence,
    "ESP32_FSM_6_2": build_esp32_fsm,
}


def validate_xml_and_english(path: Path, check_embedded_mx: bool = False) -> None:
    text = path.read_text(encoding="utf-8")
    root = ET.fromstring(text)
    for bad in FORBIDDEN_STRINGS:
        if bad in text:
            raise AssertionError(f"{path.name} contains forbidden string: {bad}")
    non_ascii = [ch for ch in text if ord(ch) > 0x7F]
    if non_ascii:
        raise AssertionError(f"{path.name} contains non-ASCII/non-English chars: {non_ascii[:10]}")
    if check_embedded_mx:
        mx_content = root.attrib.get("content", "")
        if not mx_content:
            raise AssertionError(f"{path.name} missing draw.io content attribute")
        mx_root = ET.fromstring(mx_content)
        if mx_root.tag != "mxfile":
            raise AssertionError(f"{path.name} embedded content is not mxfile")


def main() -> int:
    SVG_OUT_DIR.mkdir(parents=True, exist_ok=True)
    UML_OUT_DIR.mkdir(parents=True, exist_ok=True)

    diagram_tags: list[str] = []
    for base_name, builder in DIAGRAMS.items():
        canvas = builder()
        diagram_tags.append(canvas.render_diagram_tag())

        drawio_path = UML_OUT_DIR / f"{base_name}.drawio"
        drawio_path.write_text(canvas.render_single_drawio(), encoding="utf-8")
        validate_xml_and_english(drawio_path)

        drawio_svg_path = UML_OUT_DIR / f"{base_name}.drawio.svg"
        svg_payload = canvas.render_svg(embed_drawio=True)
        drawio_svg_path.write_text(svg_payload, encoding="utf-8")
        validate_xml_and_english(drawio_svg_path, check_embedded_mx=True)

        svg_fixed_path = SVG_OUT_DIR / f"{base_name}.svg"
        svg_fixed_path.write_text(svg_payload, encoding="utf-8")
        validate_xml_and_english(svg_fixed_path, check_embedded_mx=True)

        print(f"[OK] Generated .drawio, .drawio.svg, and .svg: {base_name}")

    master_path = UML_OUT_DIR / "Smart_Locker_Standardized.drawio"
    master_xml = (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<mxfile host="Electron" agent="IoT-Smart-Locker-Generator" version="24.0.0">\n'
        + "\n".join(diagram_tags)
        + "\n</mxfile>\n"
    )
    master_path.write_text(master_xml, encoding="utf-8")
    validate_xml_and_english(master_path)
    print(f"[OK] Generated master multi-page draw.io workbook: {master_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
