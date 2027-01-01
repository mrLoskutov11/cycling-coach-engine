"""Draw the synthetic week as an SVG bar chart (used in the README). No plotting dependency."""

import sys
from pathlib import Path
from xml.sax.saxutils import escape

from synthetic import MONDAY, context

import cycling_coach_engine as cce

COLORS = {"recovery": "#9aa5b1", "endurance": "#4c9f70", "long_ride": "#2f6f8f", "sweet_spot": "#e09f3e",
          "tempo": "#d4b43c", "threshold": "#d1603d", "vo2max": "#b23a48", "strength": "#7b5ea7", "sprint": "#b23a48"}


def render() -> str:
    plan = cce.build_week(context(), MONDAY).plan
    width, base, scale = 720, 250, 1.4
    parts = [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} 300" font-family="sans-serif" font-size="12">',
             '<rect width="100%" height="100%" fill="#ffffff"/>',
             f'<text x="16" y="24" font-size="15" fill="#1f2933">Synthetic week: target {plan.target_load:.0f} TSS, '
             f'planned {plan.planned_load:.0f} TSS</text>']
    for i, day in enumerate(plan.days):
        x, top = 24 + i * 98, base
        for session in day.sessions:
            height = session.load * scale
            top -= height
            kind = session.type.value
            parts.append(f'<rect x="{x}" y="{top:.0f}" width="72" height="{height:.0f}" fill="{COLORS.get(kind, "#888")}">'
                         f'<title>{escape(session.workout.name)}</title></rect>')
            if height >= 16:
                parts.append(f'<text x="{x + 36}" y="{top + height / 2 + 4:.0f}" text-anchor="middle" fill="#fff">'
                             f'{kind.replace("_", " ")}</text>')
        parts.append(f'<text x="{x + 36}" y="{top - 6:.0f}" text-anchor="middle" fill="#1f2933">{day.load:.0f}</text>')
        parts.append(f'<text x="{x + 36}" y="270" text-anchor="middle" fill="#52606d">{day.date:%a}</text>')
    parts.append("</svg>")
    return "\n".join(parts) + "\n"


if __name__ == "__main__":
    Path(sys.argv[1] if len(sys.argv) > 1 else "week.svg").write_text(render(), encoding="utf-8")
