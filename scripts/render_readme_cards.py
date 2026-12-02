#!/usr/bin/env python3
"""Render animated & static light/dark SVG profile cards into cards/."""

from __future__ import annotations

import base64
import html
import io
import json
import os
import sys
from datetime import datetime
from pathlib import Path

from fontTools.subset import Options, Subsetter, load_font, save_font
from fontTools.ttLib import TTFont

ROOT = Path(__file__).resolve().parent.parent
FONTS_DIR = ROOT / "fonts"
DATA_PATH = ROOT / "data" / "contributions.json"
CARDS_DIR = ROOT / "cards"

STATIC = os.environ.get("STATIC", "0") == "1"

# Subset range: printable ASCII + middle dot + en/em dashes + arrows
SUBSET_UNICODES = (
    list(range(0x0020, 0x007F))
    + [0x00B7, 0x2013, 0x2014, 0x2190, 0x2191, 0x2192, 0x2193, 0x2197]
)

THEMES = {
    "light": {
        "bg": "#FAF9F6",
        "surface": "#F3F1EC",
        "border": "#E3E0D8",
        "border_strong": "#D2CEC3",
        "ink": "#141413",
        "muted": "#5C5A54",
        "subtle": "#8C8980",
        "accent": "#1D4ED8",
        "accent_soft": "#EFF4FF",
        "accent_border": "#BFDBFE",
        "chip_bg": "#F2F0EA",
        "chip_border": "#E0DDD4",
        "shine_color": "#1D4ED8",
        "levels": ["#ECEAE4", "#DBEAFE", "#93C5FD", "#3B82F6", "#1D4ED8"],
        "bar_zero": "#E8E6DF",
        "bar_fill": "#1D4ED8",
        "bar_peak": "#1E3A8A",
    },
    "dark": {
        "bg": "#111318",
        "surface": "#171A21",
        "border": "#242934",
        "border_strong": "#313847",
        "ink": "#F3F2ED",
        "muted": "#9BA1AE",
        "subtle": "#6E7585",
        "accent": "#3B82F6",
        "accent_soft": "#15223D",
        "accent_border": "#1E3A8A",
        "chip_bg": "#1A1E27",
        "chip_border": "#2B3140",
        "shine_color": "#60A5FA",
        "levels": ["#1C212B", "#172554", "#1E40AF", "#2563EB", "#60A5FA"],
        "bar_zero": "#202531",
        "bar_fill": "#3B82F6",
        "bar_peak": "#60A5FA",
    },
}


class FontRegistry:
    """Verify font name tables, subset to WOFF base64 data URIs, and measure text."""

    def __init__(self, fonts_dir: Path) -> None:
        self.fonts_dir = fonts_dir
        self.specs = [
            ("Instrument Serif", "normal", 400, "InstrumentSerif-Regular.ttf", False),
            ("Instrument Serif", "italic", 400, "InstrumentSerif-Italic.ttf", True),
            ("Geist", "normal", 400, "Geist-Regular.ttf", False),
            ("Geist", "normal", 500, "Geist-Medium.ttf", False),
            ("Geist", "normal", 600, "Geist-SemiBold.ttf", False),
        ]
        self.woff_b64: dict[tuple[str, str, int], str] = {}
        self.metrics: dict[tuple[str, str, int], tuple[int, dict[int, str], dict[str, int]]] = {}
        self._load_all()

    def _verify_name_table(self, font: TTFont, filename: str, expected_italic: bool) -> None:
        name_table = font["name"]
        subfamily_rec = name_table.getName(2, 3, 1, 0x409) or name_table.getName(2, 1, 0, 0)
        subfamily = subfamily_rec.toUnicode().lower() if subfamily_rec else ""
        italic_angle = float(font["post"].italicAngle)
        mac_style_italic = bool(font["head"].macStyle & 2)
        is_italic = ("italic" in subfamily) or (italic_angle != 0.0) or mac_style_italic
        if is_italic != expected_italic:
            raise RuntimeError(
                f"Font {filename} name/style mismatch: expected italic={expected_italic}, "
                f"got subfamily={subfamily!r}, italicAngle={italic_angle}, macStyle={font['head'].macStyle}"
            )

    def _subset_woff_b64(self, ttf_path: Path) -> str:
        options = Options()
        options.flavor = "woff"
        options.desubroutinize = True
        options.layout_features = ["kern", "liga"]
        font = load_font(str(ttf_path), options)
        subsetter = Subsetter(options=options)
        subsetter.populate(unicodes=SUBSET_UNICODES)
        subsetter.subset(font)
        buf = io.BytesIO()
        save_font(font, buf, options)
        return base64.b64encode(buf.getvalue()).decode("ascii")

    def _load_all(self) -> None:
        for family, style, weight, filename, expected_italic in self.specs:
            path = self.fonts_dir / filename
            if not path.exists():
                raise FileNotFoundError(f"Missing font file: {path}")
            tt = TTFont(path)
            self._verify_name_table(tt, filename, expected_italic)
            upem = int(tt["head"].unitsPerEm)
            cmap = tt.getBestCmap() or {}
            hmtx = {g: m[0] for g, m in tt["hmtx"].metrics.items()}
            key = (family, style, weight)
            self.metrics[key] = (upem, cmap, hmtx)
            self.woff_b64[key] = self._subset_woff_b64(path)

    def measure(self, text: str, family: str = "Geist", size: float = 13.0, style: str = "normal", weight: int = 400) -> float:
        key = (family, style, weight)
        if key not in self.metrics:
            key = (family, "normal", 400)
        upem, cmap, hmtx = self.metrics[key]
        total_units = 0
        fallback = upem * 0.55
        for ch in text:
            gid = cmap.get(ord(ch))
            total_units += hmtx.get(gid, fallback) if gid else fallback
        return (total_units / upem) * size

    def css_block(self, families_needed: list[tuple[str, str, int]]) -> str:
        rules = []
        for family, style, weight in families_needed:
            b64 = self.woff_b64[(family, style, weight)]
            rules.append(
                f"@font-face {{\n"
                f"  font-family: '{family}';\n"
                f"  font-style: {style};\n"
                f"  font-weight: {weight};\n"
                f"  src: url('data:font/woff;base64,{b64}') format('woff');\n"
                f"}}"
            )
        return "\n".join(rules)


def esc(text: str) -> str:
    return html.escape(text, quote=True)


def wrap_lines(
    fonts: FontRegistry,
    text: str,
    max_width: float,
    family: str = "Geist",
    size: float = 13.5,
    weight: int = 400,
) -> list[str]:
    words = text.split(" ")
    lines: list[str] = []
    cur = ""
    for w in words:
        candidate = f"{cur} {w}".strip()
        if not cur or fonts.measure(candidate, family=family, size=size, weight=weight) <= max_width:
            cur = candidate
        else:
            lines.append(cur)
            cur = w
    if cur:
        lines.append(cur)
    return lines


def svg_shell(
    width: int,
    height: int,
    theme: dict,
    fonts: FontRegistry,
    font_keys: list[tuple[str, str, int]],
    css: str,
    defs_extra: str,
    body: str,
) -> str:
    font_css = fonts.css_block(font_keys)
    reduced_motion = "" if STATIC else """
@media (prefers-reduced-motion: reduce) {
  *, *::before, *::after {
    animation-duration: 0.001ms !important;
    animation-delay: 0ms !important;
    animation-iteration-count: 1 !important;
    transition: none !important;
  }
  .rm-hide { display: none !important; }
  .rm-show { opacity: 1 !important; transform: none !important; }
}
"""
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}" fill="none">
  <defs>
    <style><![CDATA[
{font_css}
* {{ box-sizing: border-box; }}
.serif {{ font-family: 'Instrument Serif', Georgia, serif; }}
.sans {{ font-family: 'Geist', -apple-system, BlinkMacSystemFont, 'Segoe UI', sans-serif; }}
{css}
{reduced_motion}
    ]]></style>
{defs_extra}
  </defs>
  <rect x="0.5" y="0.5" width="{width - 1}" height="{height - 1}" rx="14" fill="{theme['bg']}" stroke="{theme['border']}" stroke-width="1"/>
{body}
</svg>
"""


# ---------------------------------------------------------------------------
# 1. Hero Card (840 x 216)
# ---------------------------------------------------------------------------
def render_hero(theme: dict, fonts: FontRegistry) -> str:
    w, h = 840, 216
    font_keys = [
        ("Instrument Serif", "normal", 400),
        ("Instrument Serif", "italic", 400),
        ("Geist", "normal", 400),
        ("Geist", "normal", 500),
        ("Geist", "normal", 600),
    ]

    status_text = "Open to internships / junior roles."
    status_w = fonts.measure(status_text, "Geist", 11.5, weight=500) + 34
    status_x = w - 32 - status_w

    srinivas_w = fonts.measure("Srinivas ", "Instrument Serif", 54)
    surname_x = 32 + srinivas_w

    if STATIC:
        css = ""
        pulse_ring = ""
        shine_block = ""
        line1_cls = line2_cls = line3_cls = line4_cls = "rm-show"
    else:
        css = """
@keyframes riseIn {
  0% { opacity: 0; transform: translateY(105%); }
  100% { opacity: 1; transform: translateY(0%); }
}
@keyframes fadeIn {
  0% { opacity: 0; transform: translateY(6px); }
  100% { opacity: 1; transform: translateY(0); }
}
@keyframes dotPulse {
  0%, 100% { opacity: 1; }
  50% { opacity: 0.45; }
}
@keyframes ringPing {
  0% { r: 3.5; opacity: 0.7; }
  75%, 100% { r: 9; opacity: 0; }
}
@keyframes surnameShine {
  0%, 10% { transform: translateX(-80px); opacity: 0; }
  25% { opacity: 1; }
  45% { transform: translateX(95px); opacity: 0; }
  100% { transform: translateX(95px); opacity: 0; }
}
.line-1 { opacity: 0; animation: riseIn 0.55s cubic-bezier(0.22, 1, 0.36, 1) 0.05s forwards; }
.line-2 { opacity: 0; animation: riseIn 0.52s cubic-bezier(0.22, 1, 0.36, 1) 0.20s forwards; }
.line-3 { opacity: 0; animation: riseIn 0.50s cubic-bezier(0.22, 1, 0.36, 1) 0.34s forwards; }
.line-4 { opacity: 0; animation: fadeIn 0.45s ease-out 0.46s forwards; }
.status-dot { animation: dotPulse 2.2s ease-in-out infinite; }
.status-ring { animation: ringPing 2.2s cubic-bezier(0, 0, 0.2, 1) infinite; }
.shine-sweep { animation: surnameShine 5.5s ease-in-out 0.75s infinite; }
"""
        pulse_ring = f'<circle class="status-ring rm-hide" cx="{status_x + 15:.1f}" cy="39" r="3.5" fill="none" stroke="{theme["accent"]}" stroke-width="1.3"/>'
        shine_block = f"""
      <g clip-path="url(#clip-surname)">
        <text class="serif" x="{surname_x:.1f}" y="106" font-size="54" fill="{theme['accent']}">J.</text>
        <rect class="shine-sweep rm-hide" x="{surname_x - 20:.1f}" y="52" width="38" height="66" fill="url(#hero-shine-grad)" mask="url(#mask-surname)"/>
      </g>"""
        line1_cls = "line-1 rm-show"
        line2_cls = "line-2 rm-show"
        line3_cls = "line-3 rm-show"
        line4_cls = "line-4 rm-show"

    defs_extra = f"""
    <clipPath id="clip-line-1"><rect x="28" y="54" width="784" height="62"/></clipPath>
    <clipPath id="clip-line-2"><rect x="28" y="118" width="784" height="28"/></clipPath>
    <clipPath id="clip-line-3"><rect x="28" y="146" width="784" height="24"/></clipPath>
    <clipPath id="clip-surname"><rect x="{surname_x - 2:.1f}" y="54" width="90" height="62"/></clipPath>
    <linearGradient id="hero-shine-grad" x1="0%" y1="0%" x2="100%" y2="0%">
      <stop offset="0%" stop-color="{theme['bg']}" stop-opacity="0"/>
      <stop offset="50%" stop-color="#FFFFFF" stop-opacity="0.72"/>
      <stop offset="100%" stop-color="{theme['bg']}" stop-opacity="0"/>
    </linearGradient>
    <mask id="mask-surname">
      <rect x="{surname_x - 20:.1f}" y="52" width="140" height="66" fill="black"/>
      <text class="serif" x="{surname_x:.1f}" y="106" font-size="54" fill="white">J.</text>
    </mask>"""

    body = f"""
  <text class="sans" x="32" y="43" font-size="10.5" font-weight="600" letter-spacing="1.8" fill="{theme['subtle']}">PROFILE · MADURAI, TAMIL NADU</text>
  <g class="{line4_cls}">
    <rect x="{status_x:.1f}" y="25" width="{status_w:.1f}" height="28" rx="14" fill="{theme['accent_soft']}" stroke="{theme['accent_border']}" stroke-width="1"/>
    {pulse_ring}
    <circle class="status-dot" cx="{status_x + 15:.1f}" cy="39" r="3.5" fill="{theme['accent']}"/>
    <text class="sans" x="{status_x + 25:.1f}" y="43" font-size="11.5" font-weight="500" fill="{theme['accent']}">{esc(status_text)}</text>
  </g>

  <g clip-path="url(#clip-line-1)">
    <g class="{line1_cls}">
      <text class="serif" x="32" y="106" font-size="54" fill="{theme['ink']}">Srinivas <tspan fill="{theme['accent']}">J.</tspan></text>
{shine_block}
    </g>
  </g>

  <g clip-path="url(#clip-line-2)">
    <text class="sans {line2_cls}" x="32" y="138" font-size="14" font-weight="500" fill="{theme['ink']}">Computer Science Engineering student building AI-integrated full-stack apps.</text>
  </g>

  <g clip-path="url(#clip-line-3)">
    <text class="sans {line3_cls}" x="32" y="162" font-size="12.5" fill="{theme['muted']}">Full-stack + AI developer · Madurai, India.  <tspan fill="{theme['subtle']}">|</tspan>  B.E. CSE, PSNA College of Engineering and Technology (2023–2027)</text>
  </g>

  <line x1="32" y1="184" x2="808" y2="184" stroke="{theme['border']}" stroke-width="1"/>
  <g class="{line4_cls}">
    <text class="sans" x="32" y="201" font-size="11" fill="{theme['muted']}">github.com/srinivasJ29  <tspan fill="{theme['subtle']}">·</tspan>  linkedin.com/in/sri-nivas-  <tspan fill="{theme['subtle']}">·</tspan>  srinivasjeyakumar13@gmail.com</text>
  </g>"""

    return svg_shell(w, h, theme, fonts, font_keys, css, defs_extra, body)


# ---------------------------------------------------------------------------
# 2. Contribution Graph Card (840 x 308)
# ---------------------------------------------------------------------------
def render_contributions(theme: dict, fonts: FontRegistry, data: dict) -> str:
    w, h = 840, 308
    font_keys = [
        ("Instrument Serif", "normal", 400),
        ("Geist", "normal", 400),
        ("Geist", "normal", 500),
        ("Geist", "normal", 600),
    ]

    weeks = data["weeks"]
    months = data["months"]
    total = data["total_contributions"]
    active_days = data["active_days"]
    current_streak = data["current_streak"]
    longest_streak = data["longest_streak"]
    busiest = data["busiest_day"]
    busiest_dt = datetime.strptime(busiest["date"], "%Y-%m-%d")
    busiest_label = f"{busiest['count']} on {busiest_dt.strftime('%b')} {busiest_dt.day}"

    # Grid geometry: 53 columns x 7 rows
    grid_x0 = 66
    grid_y0 = 74
    cell = 11
    gap = 3
    step = cell + gap  # 14px

    # Month header labels above grid columns
    month_labels_svg = []
    last_seen_ym = None
    last_label_x = -999
    for col_idx, week in enumerate(weeks):
        first_day = next((d for d in week if d is not None), None)
        if not first_day:
            continue
        ym = first_day["date"][:7]
        if ym != last_seen_ym:
            last_seen_ym = ym
            lx = grid_x0 + col_idx * step
            if lx - last_label_x >= 32:
                mon_txt = datetime.strptime(ym, "%Y-%m").strftime("%b")
                month_labels_svg.append(
                    f'<text class="sans" x="{lx}" y="{grid_y0 - 8}" font-size="10" fill="{theme["subtle"]}">{mon_txt}</text>'
                )
                last_label_x = lx

    # Weekday labels
    day_labels_svg = ""
    for row_idx, label in [(1, "Mon"), (3, "Wed"), (5, "Fri")]:
        ly = grid_y0 + row_idx * step + 9
        day_labels_svg += f'<text class="sans" x="32" y="{ly}" font-size="10" fill="{theme["subtle"]}">{label}</text>\n'

    # Heatmap cells
    cells_svg = []
    for col_idx, week in enumerate(weeks):
        delay = 0.72 + col_idx * 0.013
        col_cls = "rm-show" if STATIC else f"cell-pop"
        style_attr = "" if STATIC else f' style="animation-delay:{delay:.3f}s"'
        for row_idx, day in enumerate(week):
            if day is None:
                continue
            cx = grid_x0 + col_idx * step
            cy = grid_y0 + row_idx * step
            lvl = max(0, min(4, int(day["level"])))
            fill = theme["levels"][lvl]
            cells_svg.append(
                f'<rect class="{col_cls}" x="{cx}" y="{cy}" width="{cell}" height="{cell}" rx="2.5" fill="{fill}"{style_attr}/>'
            )

    # Monthly bar chart (bottom left: x=32..526, y=206..272)
    bar_area_x = 32
    bar_base_y = 268
    bar_max_h = 54
    bar_slot = 40
    bar_w = 24
    max_month_count = max((m["count"] for m in months), default=1) or 1

    bars_svg = []
    for idx, m in enumerate(months):
        cnt = m["count"]
        bx = bar_area_x + idx * bar_slot
        if cnt == 0:
            bh = 3
            by = bar_base_y - bh
            bfill = theme["bar_zero"]
        else:
            bh = max(5, round((cnt / max_month_count) * bar_max_h))
            by = bar_base_y - bh
            bfill = theme["bar_peak"] if cnt == max_month_count else theme["bar_fill"]

        delay = 1.05 + idx * 0.035
        bar_cls = "rm-show" if STATIC else "bar-grow"
        bar_style = "" if STATIC else f' style="animation-delay:{delay:.3f}s; transform-origin: {bx + bar_w/2}px {bar_base_y}px"'
        bars_svg.append(
            f'<rect class="{bar_cls}" x="{bx}" y="{by}" width="{bar_w}" height="{bh}" rx="3" fill="{bfill}"{bar_style}/>'
        )
        bars_svg.append(
            f'<text class="sans" x="{bx + bar_w / 2:.1f}" y="{bar_base_y + 15}" text-anchor="middle" font-size="10" fill="{theme["subtle"]}">{esc(m["label"])}</text>'
        )
        if cnt > 0:
            lbl_cls = "rm-show" if STATIC else "fade-stat"
            lbl_style = "" if STATIC else f' style="animation-delay:{delay + 0.15:.3f}s"'
            bars_svg.append(
                f'<text class="sans {lbl_cls}" x="{bx + bar_w / 2:.1f}" y="{by - 5}" text-anchor="middle" font-size="9.5" font-weight="500" fill="{theme["muted"]}"{lbl_style}>{cnt}</text>'
            )

    # Legend (top right)
    legend_x = 682
    legend_svg = f'<text class="sans" x="{legend_x}" y="42" font-size="10" fill="{theme["subtle"]}">Less</text>'
    for i, col in enumerate(theme["levels"]):
        legend_svg += f'<rect x="{legend_x + 28 + i * 14}" y="33" width="10" height="10" rx="2" fill="{col}"/>'
    legend_svg += f'<text class="sans" x="{legend_x + 102}" y="42" font-size="10" fill="{theme["subtle"]}">More</text>'

    # Stats block (bottom right: x=548..808)
    stat_cls = "rm-show" if STATIC else "fade-stat"
    stat_style = "" if STATIC else ' style="animation-delay:1.25s"'
    streak_val = f"{current_streak}d" if current_streak == longest_streak else f"{current_streak}d · max {longest_streak}d"

    if STATIC:
        css = ""
        card_cls = "rm-show"
    else:
        css = """
@keyframes cardFade {
  0% { opacity: 0; transform: translateY(8px); }
  100% { opacity: 1; transform: translateY(0); }
}
@keyframes cellPop {
  0% { opacity: 0; transform: scale(0.35); }
  70% { opacity: 1; transform: scale(1.12); }
  100% { opacity: 1; transform: scale(1); }
}
@keyframes barGrow {
  0% { opacity: 0; transform: scaleY(0); }
  100% { opacity: 1; transform: scaleY(1); }
}
@keyframes fadeStat {
  0% { opacity: 0; transform: translateY(4px); }
  100% { opacity: 1; transform: translateY(0); }
}
.card-enter { opacity: 0; animation: cardFade 0.45s ease-out 0.65s forwards; }
.cell-pop { opacity: 0; transform-box: fill-box; transform-origin: center; animation: cellPop 0.28s cubic-bezier(0.22, 1, 0.36, 1) forwards; }
.bar-grow { opacity: 0; animation: barGrow 0.42s cubic-bezier(0.22, 1, 0.36, 1) forwards; }
.fade-stat { opacity: 0; animation: fadeStat 0.4s ease-out forwards; }
"""
        card_cls = "card-enter rm-show"

    body = f"""
  <g class="{card_cls}">
    <text class="serif" x="32" y="42" font-size="25" fill="{theme['ink']}">Contribution Activity</text>
    <text class="sans" x="218" y="41" font-size="12" fill="{theme['muted']}">{total} contributions in the last year</text>
    {legend_svg}

    {''.join(month_labels_svg)}
    {day_labels_svg}
    {''.join(cells_svg)}

    <line x1="32" y1="188" x2="808" y2="188" stroke="{theme['border']}" stroke-width="1"/>
    <text class="sans" x="32" y="205" font-size="10" font-weight="600" letter-spacing="1.4" fill="{theme['subtle']}">MONTHLY CADENCE</text>
    {''.join(bars_svg)}

    <line x1="534" y1="198" x2="534" y2="286" stroke="{theme['border']}" stroke-width="1"/>
    <g class="{stat_cls}"{stat_style}>
      <text class="sans" x="556" y="205" font-size="10" font-weight="600" letter-spacing="1.4" fill="{theme['subtle']}">HIGHLIGHTS</text>

      <text class="sans" x="556" y="232" font-size="11.5" fill="{theme['muted']}">Streak</text>
      <text class="sans" x="808" y="232" text-anchor="end" font-size="12.5" font-weight="600" fill="{theme['ink']}">{esc(streak_val)}</text>

      <text class="sans" x="556" y="256" font-size="11.5" fill="{theme['muted']}">Active days</text>
      <text class="sans" x="808" y="256" text-anchor="end" font-size="12.5" font-weight="600" fill="{theme['ink']}">{active_days}</text>

      <text class="sans" x="556" y="280" font-size="11.5" fill="{theme['muted']}">Busiest day</text>
      <text class="sans" x="808" y="280" text-anchor="end" font-size="12.5" font-weight="600" fill="{theme['accent']}">{esc(busiest_label)}</text>
    </g>
  </g>"""

    return svg_shell(w, h, theme, fonts, font_keys, css, "", body)


# ---------------------------------------------------------------------------
# 3. Three Linked Tiles (each 270 x 214)
# ---------------------------------------------------------------------------
def render_tile(
    theme: dict,
    fonts: FontRegistry,
    idx: int,
    eyebrow: str,
    target_num: int,
    metric_label: str,
    lines: list[tuple[str, bool]],
    footer_hint: str,
) -> str:
    w, h = 270, 214
    font_keys = [
        ("Instrument Serif", "normal", 400),
        ("Geist", "normal", 400),
        ("Geist", "normal", 500),
        ("Geist", "normal", 600),
    ]

    enter_delay = 1.50 + idx * 0.14
    shine_delay = 2.60 + idx * 1.10

    # SMIL <set> count-up from 0 to target_num
    count_start = enter_delay + 0.12
    step_dur = 0.085
    steps_svg = []
    if STATIC:
        count_svg = f'<text class="serif" x="22" y="80" font-size="50" fill="{theme["accent"]}">{target_num}</text>'
        count_hold_css = ""
    else:
        for n in range(target_num):
            b = count_start + n * step_dur
            steps_svg.append(
                f'<text class="serif rm-hide" x="22" y="80" font-size="50" fill="{theme["accent"]}" opacity="0">{n}'
                f'<set attributeName="opacity" to="1" begin="{b:.3f}s" dur="{step_dur:.3f}s"/>'
                f'</text>'
            )
        final_t = count_start + target_num * step_dur
        count_hold_css = f"""
@keyframes holdCount_{idx} {{
  0% {{ opacity: 0; }}
  99.9% {{ opacity: 0; }}
  100% {{ opacity: 1; }}
}}
.count-final {{ opacity: 1; animation: holdCount_{idx} {final_t:.3f}s step-end backwards; }}
"""
        count_svg = "\n    ".join(steps_svg) + f'\n    <text class="serif count-final rm-show" x="22" y="80" font-size="50" fill="{theme["accent"]}" opacity="1">{target_num}</text>'

    num_w = fonts.measure(str(target_num), "Instrument Serif", 50)
    metric_x = 22 + num_w + 10

    lines_svg = []
    y = 112
    for txt, is_strong in lines:
        col = theme["ink"] if is_strong else theme["muted"]
        wt = 500 if is_strong else 400
        lines_svg.append(f'<text class="sans" x="22" y="{y}" font-size="11.5" font-weight="{wt}" fill="{col}">{esc(txt)}</text>')
        y += 18

    if STATIC:
        css = ""
        wrap_cls = "rm-show"
        shine_rect = ""
    else:
        css = f"""
@keyframes tileSwing {{
  0% {{ opacity: 0; transform: translateY(22px) rotate(-1.6deg); }}
  62% {{ opacity: 1; transform: translateY(-4px) rotate(0.45deg); }}
  82% {{ opacity: 1; transform: translateY(1.5px) rotate(-0.15deg); }}
  100% {{ opacity: 1; transform: translateY(0) rotate(0deg); }}
}}
@keyframes tileShine {{
  0%, 12% {{ transform: translateX(-160px) skewX(-18deg); opacity: 0; }}
  24% {{ opacity: 0.9; }}
  40% {{ transform: translateX(340px) skewX(-18deg); opacity: 0; }}
  100% {{ transform: translateX(340px) skewX(-18deg); opacity: 0; }}
}}
.tile-swing {{
  opacity: 0;
  transform-box: view-box;
  transform-origin: 50% 100%;
  animation: tileSwing 0.68s cubic-bezier(0.22, 1, 0.36, 1) {enter_delay:.2f}s forwards;
}}
.tile-shine {{
  opacity: 0;
  animation: tileShine 6.8s ease-in-out {shine_delay:.2f}s infinite;
}}
{count_hold_css}
"""
        wrap_cls = "tile-swing rm-show"
        shine_rect = f'<rect class="tile-shine rm-hide" x="0" y="0" width="90" height="{h}" fill="url(#tile-shine-{idx})" clip-path="url(#tile-clip-{idx})"/>'

    defs_extra = f"""
    <clipPath id="tile-clip-{idx}"><rect x="1" y="1" width="{w - 2}" height="{h - 2}" rx="13"/></clipPath>
    <linearGradient id="tile-shine-{idx}" x1="0%" y1="0%" x2="100%" y2="0%">
      <stop offset="0%" stop-color="{theme['shine_color']}" stop-opacity="0"/>
      <stop offset="50%" stop-color="{theme['shine_color']}" stop-opacity="0.11"/>
      <stop offset="100%" stop-color="{theme['shine_color']}" stop-opacity="0"/>
    </linearGradient>"""

    body = f"""
  <g class="{wrap_cls}">
    <text class="sans" x="22" y="30" font-size="10.5" font-weight="600" letter-spacing="1.6" fill="{theme['accent']}">{esc(eyebrow)}</text>
    <text class="sans" x="{w - 22}" y="30" text-anchor="end" font-size="11" fill="{theme['subtle']}">↗</text>
    <line x1="22" y1="39" x2="{w - 22}" y2="39" stroke="{theme['border']}" stroke-width="1"/>

    {count_svg}
    <text class="sans" x="{metric_x:.1f}" y="77" font-size="11.5" font-weight="500" fill="{theme['muted']}">{esc(metric_label)}</text>

    {''.join(lines_svg)}

    <line x1="22" y1="{h - 32}" x2="{w - 22}" y2="{h - 32}" stroke="{theme['border']}" stroke-width="1"/>
    <text class="sans" x="22" y="{h - 14}" font-size="10.5" font-weight="500" fill="{theme['subtle']}">{esc(footer_hint)}</text>
    {shine_rect}
  </g>"""

    return svg_shell(w, h, theme, fonts, font_keys, css, defs_extra, body)


# ---------------------------------------------------------------------------
# 4. Project Card (840 x 138 or 150 for multi-line)
# ---------------------------------------------------------------------------
def render_project(
    theme: dict,
    fonts: FontRegistry,
    idx: int,
    name: str,
    repo_label: str,
    description: str,
    chips: list[str],
) -> str:
    w = 840
    font_keys = [
        ("Instrument Serif", "normal", 400),
        ("Geist", "normal", 400),
        ("Geist", "normal", 500),
        ("Geist", "normal", 600),
    ]

    desc_lines = wrap_lines(fonts, description, max_width=776, family="Geist", size=13.0, weight=400)
    h = 128 + max(0, len(desc_lines) - 1) * 19

    delay = 2.20 + idx * 0.18

    desc_svg = []
    dy = 76
    for ln in desc_lines:
        desc_svg.append(f'<text class="sans" x="32" y="{dy}" font-size="13" fill="{theme["muted"]}">{esc(ln)}</text>')
        dy += 19

    # Chips row
    chip_y = dy + 4
    chips_svg = []
    cx = 32
    for c_idx, chip in enumerate(chips):
        cw = fonts.measure(chip, "Geist", 11.0, weight=500) + 20
        c_delay = delay + 0.12 + c_idx * 0.045
        c_cls = "rm-show" if STATIC else "chip-in"
        c_style = "" if STATIC else f' style="animation-delay:{c_delay:.3f}s"'
        chips_svg.append(
            f'<g class="{c_cls}"{c_style}>'
            f'<rect x="{cx}" y="{chip_y}" width="{cw:.1f}" height="24" rx="6" fill="{theme["chip_bg"]}" stroke="{theme["chip_border"]}" stroke-width="1"/>'
            f'<text class="sans" x="{cx + 10}" y="{chip_y + 15.5}" font-size="11" font-weight="500" fill="{theme["ink"]}">{esc(chip)}</text>'
            f'</g>'
        )
        cx += cw + 8

    if STATIC:
        css = ""
        card_cls = "rm-show"
    else:
        css = f"""
@keyframes projRise {{
  0% {{ opacity: 0; transform: translateY(10px); }}
  100% {{ opacity: 1; transform: translateY(0); }}
}}
@keyframes chipIn {{
  0% {{ opacity: 0; transform: translateY(4px); }}
  100% {{ opacity: 1; transform: translateY(0); }}
}}
.proj-enter {{ opacity: 0; animation: projRise 0.45s cubic-bezier(0.22, 1, 0.36, 1) {delay:.2f}s forwards; }}
.chip-in {{ opacity: 0; animation: chipIn 0.30s ease-out forwards; }}
"""
        card_cls = "proj-enter rm-show"

    body = f"""
  <rect x="0.5" y="20" width="3.5" height="{h - 40}" rx="1.75" fill="{theme['accent']}"/>
  <g class="{card_cls}">
    <text class="sans" x="32" y="28" font-size="10" font-weight="600" letter-spacing="1.6" fill="{theme['accent']}">0{idx + 1} / FEATURED PROJECT</text>
    <text class="sans" x="808" y="28" text-anchor="end" font-size="11" font-weight="500" fill="{theme['muted']}">{esc(repo_label)} ↗</text>

    <text class="serif" x="32" y="54" font-size="27" fill="{theme['ink']}">{esc(name)}</text>
    {''.join(desc_svg)}
    {''.join(chips_svg)}
  </g>"""

    return svg_shell(w, h, theme, fonts, font_keys, css, "", body)


# ---------------------------------------------------------------------------
# 5. Skills Card (840 x 232)
# ---------------------------------------------------------------------------
def render_skills(theme: dict, fonts: FontRegistry) -> str:
    w, h = 840, 232
    font_keys = [
        ("Instrument Serif", "normal", 400),
        ("Geist", "normal", 400),
        ("Geist", "normal", 500),
        ("Geist", "normal", 600),
    ]

    groups = [
        ("Languages", ["Java", "Python", "SQL"]),
        ("Backend", ["Node.js", "Express", "REST"]),
        ("Database", ["MySQL", "MongoDB"]),
        ("AI / ML", ["TensorFlow", "PyTorch", "OpenCV", "Generative AI", "Prompt Engineering"]),
        ("Tools", ["GitHub", "VS Code"]),
    ]

    base_delay = 2.82
    rows_svg = []
    chip_idx = 0
    ry = 76
    for g_idx, (label, items) in enumerate(groups):
        row_delay = base_delay + g_idx * 0.06
        r_cls = "rm-show" if STATIC else "row-in"
        r_style = "" if STATIC else f' style="animation-delay:{row_delay:.3f}s"'
        rows_svg.append(
            f'<text class="sans {r_cls}" x="32" y="{ry + 16}" font-size="11.5" font-weight="600" fill="{theme["muted"]}"{r_style}>{esc(label)}</text>'
        )
        cx = 136.0
        for item in items:
            iw = fonts.measure(item, "Geist", 11.5, weight=500) + 22
            c_delay = base_delay + 0.08 + chip_idx * 0.04
            c_cls = "rm-show" if STATIC else "skill-chip"
            c_style = "" if STATIC else f' style="animation-delay:{c_delay:.3f}s"'
            is_ai = label == "AI / ML"
            bg = theme["accent_soft"] if is_ai else theme["chip_bg"]
            bd = theme["accent_border"] if is_ai else theme["chip_border"]
            fg = theme["accent"] if is_ai else theme["ink"]
            rows_svg.append(
                f'<g class="{c_cls}"{c_style}>'
                f'<rect x="{cx:.1f}" y="{ry}" width="{iw:.1f}" height="24" rx="6" fill="{bg}" stroke="{bd}" stroke-width="1"/>'
                f'<text class="sans" x="{cx + 11:.1f}" y="{ry + 16}" font-size="11.5" font-weight="500" fill="{fg}">{esc(item)}</text>'
                f'</g>'
            )
            cx += iw + 8
            chip_idx += 1
        ry += 30

    if STATIC:
        css = ""
        head_cls = "rm-show"
    else:
        css = f"""
@keyframes rowIn {{
  0% {{ opacity: 0; transform: translateX(-6px); }}
  100% {{ opacity: 1; transform: translateX(0); }}
}}
@keyframes skillChip {{
  0% {{ opacity: 0; transform: translateY(5px) scale(0.96); }}
  100% {{ opacity: 1; transform: translateY(0) scale(1); }}
}}
.skills-head {{ opacity: 0; animation: rowIn 0.4s ease-out {base_delay - 0.08:.2f}s forwards; }}
.row-in {{ opacity: 0; animation: rowIn 0.35s ease-out forwards; }}
.skill-chip {{ opacity: 0; transform-box: fill-box; transform-origin: center; animation: skillChip 0.32s cubic-bezier(0.22, 1, 0.36, 1) forwards; }}
"""
        head_cls = "skills-head rm-show"

    body = f"""
  <g class="{head_cls}">
    <text class="sans" x="32" y="30" font-size="10" font-weight="600" letter-spacing="1.6" fill="{theme['subtle']}">CAPABILITIES</text>
    <text class="serif" x="32" y="54" font-size="26" fill="{theme['ink']}">Technical Stack</text>
    <line x1="32" y1="64" x2="808" y2="64" stroke="{theme['border']}" stroke-width="1"/>
  </g>
  {''.join(rows_svg)}"""

    return svg_shell(w, h, theme, fonts, font_keys, css, "", body)


# ---------------------------------------------------------------------------
# 6. Footer Card (840 x 106)
# ---------------------------------------------------------------------------
def render_footer(theme: dict, fonts: FontRegistry) -> str:
    w, h = 840, 106
    font_keys = [
        ("Instrument Serif", "normal", 400),
        ("Instrument Serif", "italic", 400),
        ("Geist", "normal", 400),
        ("Geist", "normal", 500),
        ("Geist", "normal", 600),
    ]

    pill_txt = "Email or connect →"
    pill_w = fonts.measure(pill_txt, "Geist", 12.0, weight=500) + 28
    pill_x = w - 32 - pill_w

    if STATIC:
        css = ""
        cls = "rm-show"
    else:
        css = """
@keyframes footerIn {
  0% { opacity: 0; transform: translateY(8px); }
  100% { opacity: 1; transform: translateY(0); }
}
.footer-enter { opacity: 0; animation: footerIn 0.5s cubic-bezier(0.22, 1, 0.36, 1) 3.45s forwards; }
"""
        cls = "footer-enter rm-show"

    body = f"""
  <g class="{cls}">
    <text class="sans" x="32" y="34" font-size="10" font-weight="600" letter-spacing="1.6" fill="{theme['subtle']}">NEXT STEP</text>
    <text class="serif" x="32" y="68" font-size="34" fill="{theme['ink']}">Let's build <tspan font-style="italic" fill="{theme['accent']}">something</tspan></text>
    <text class="sans" x="32" y="88" font-size="11.5" fill="{theme['muted']}">srinivasjeyakumar13@gmail.com  <tspan fill="{theme['subtle']}">·</tspan>  linkedin.com/in/sri-nivas-</text>

    <rect x="{pill_x:.1f}" y="35" width="{pill_w:.1f}" height="34" rx="17" fill="{theme['accent']}"/>
    <text class="sans" x="{pill_x + pill_w / 2:.1f}" y="56" text-anchor="middle" font-size="12" font-weight="500" fill="#FFFFFF">{esc(pill_txt)}</text>
  </g>"""

    return svg_shell(w, h, theme, fonts, font_keys, css, "", body)


def main() -> int:
    if not DATA_PATH.exists():
        raise FileNotFoundError(f"Missing {DATA_PATH}. Run scripts/fetch_contributions.py first.")
    contrib_data = json.loads(DATA_PATH.read_text(encoding="utf-8"))
    fonts = FontRegistry(FONTS_DIR)
    CARDS_DIR.mkdir(parents=True, exist_ok=True)

    projects = [
        (
            "project-earthai",
            "EarthAI",
            "srinivasJ29/GHG_Fusenet",
            "CO2 & NO2 forecasting with ML regression on satellite/sensor data; React dashboard + Node.js APIs.",
            ["Python", "TensorFlow", "PyTorch", "React", "Node.js"],
        ),
        (
            "project-handsign",
            "Hand Sign Recognition",
            "srinivasJ29/HAND_SIGN_MODEL",
            "Real-time CNN gesture recognition from webcam, served through a Flask REST API.",
            ["OpenCV", "TensorFlow", "Keras", "Flask", "JS"],
        ),
        (
            "project-naturekart",
            "NatureKart",
            "srinivasJ29/E-commerce",
            "AI-powered organic e-commerce with cart, checkout, order tracking, wishlists, AI health suggestions and an admin analytics dashboard.",
            ["React", "Node", "Express", "MongoDB"],
        ),
    ]

    tiles = [
        (
            "tile-build",
            "BUILD",
            4,
            "AI-integrated apps",
            [
                ("EarthAI · CO2 & NO2 ML", True),
                ("Hand Sign Recognition", True),
                ("NatureKart · MERN + AI", True),
            ],
            "Repositories on GitHub",
        ),
        (
            "tile-work",
            "WORK",
            2,
            "Internships",
            [
                ("Software Developer Intern", True),
                ("SSM Groups · Jul–Aug 2026", False),
                ("Data Analytics Intern", True),
                ("Osiz Technologies · 2025", False),
            ],
            "Experience on LinkedIn",
        ),
        (
            "tile-learn",
            "LEARN",
            8,
            "Certifications",
            [
                ("Anthropic: Agent Skills, MCP,", True),
                ("Claude Code in Action", True),
                ("NPTEL Gold (HCI) · Silver (IoT)", False),
                ("Gemini · Microsoft AI · MongoDB", False),
            ],
            "Credentials on LinkedIn",
        ),
    ]

    written: list[Path] = []
    for mode, theme in THEMES.items():
        outputs: dict[str, str] = {
            f"hero-{mode}.svg": render_hero(theme, fonts),
            f"contributions-{mode}.svg": render_contributions(theme, fonts, contrib_data),
            f"skills-{mode}.svg": render_skills(theme, fonts),
            f"footer-{mode}.svg": render_footer(theme, fonts),
        }
        for idx, (slug, eyebrow, num, lbl, lines, hint) in enumerate(tiles):
            outputs[f"{slug}-{mode}.svg"] = render_tile(theme, fonts, idx, eyebrow, num, lbl, lines, hint)
        for idx, (slug, name, repo_lbl, desc, chips) in enumerate(projects):
            outputs[f"{slug}-{mode}.svg"] = render_project(theme, fonts, idx, name, repo_lbl, desc, chips)

        for filename, content in outputs.items():
            out_path = CARDS_DIR / filename
            out_path.write_text(content, encoding="utf-8")
            written.append(out_path)

    mode_label = "STATIC=1" if STATIC else "animated"
    print(f"Rendered {len(written)} SVG cards into {CARDS_DIR} ({mode_label}).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
