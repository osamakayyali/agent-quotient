"""The report's hero figure: an isometric lab rack of five graduated cylinders, one per axis.

Each cylinder is filled to the person's score out of 10. The output is one self-contained <svg>
with no script: colours come from the host page's CSS variables, and each cylinder carries a
data-tip for the page's own tooltip.
"""
import html
import math
from typing import Dict, List, Optional, Tuple

from aq.public import LEVEL_CUTS, level_name

ORDER = ["execution_leverage", "steering", "engineering_quality", "product_thinking", "planning"]
LEVELS = [name for _, name in LEVEL_CUTS]
FALLBACK = {"--lvl-1": "#84b9f3", "--lvl-2": "#519ced", "--lvl-3": "#257de0", "--lvl-4": "#1757ac"}
SANS = "-apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, Helvetica, Arial, sans-serif"
MONO = "ui-monospace, SFMono-Regular, Menlo, Consolas, monospace"

INK = "var(--ink, #191919)"
MUTED = "var(--muted, #666)"
LINE = "var(--line, #e4e2dc)"
SURFACE = "var(--surface-1, #fff)"
PAPER = "var(--paper, #f7f6f2)"
GLASS = "var(--glass, rgba(120,140,160,.12))"

W, H = 760, 650
AZ = math.radians(24)
CA, SA = math.cos(AZ), math.sin(AZ)
SIN_EL, COS_EL = 0.5, math.cos(math.radians(30))

SPACING = 112
R = 22
FOOT_R = 30
BASE = (-104, 104 + 4 * SPACING, -50, 50, 0, 14)
GLASS_Z0, GLASS_Z1 = 20, 246
FLOOR_Z, STEP_Z = 28, 20
RAIL_Z = (204, 216)
RAIL_Y = (-44, -34)


def _f(v: float) -> str:
    s = "%.1f" % v
    return "0.0" if s == "-0.0" else s


def _esc(text) -> str:
    return html.escape(str(text), quote=True)


def level_index(score: float) -> int:
    """0..3 for Starting out, Solid, Strong, Exceptional."""
    return LEVELS.index(level_name(score))


def _clamp(score) -> Optional[float]:
    if score is None:
        return None
    try:
        v = float(score)
    except (TypeError, ValueError):
        return None
    if v != v:
        return None
    return min(10.0, max(1.0, v))


def _lvl(score: float) -> str:
    name = "--lvl-%d" % (level_index(score) + 1)
    return "var(%s, %s)" % (name, FALLBACK[name])


def _raw(x: float, y: float, z: float) -> Tuple[float, float]:
    return x * CA - y * SA, (x * SA + y * CA) * SIN_EL - z * COS_EL


def _offset() -> Tuple[float, float]:
    """Centre the rack across the card and drop its bottom edge just above the footer."""
    x0, x1, y0, y1 = BASE[0] - 16, BASE[1] + 16, BASE[2] - 16, BASE[3] + 16
    left, right = _raw(x0, y1, 0)[0], _raw(x1, y0, 0)[0]
    bottom = _raw(x1, y1, -8)[1]
    return (W - (right - left)) / 2 - left, H - 64 - bottom


OX, OY = _offset()


def _proj(x: float, y: float, z: float) -> Tuple[float, float]:
    sx, sy = _raw(x, y, z)
    return sx + OX, sy + OY


def _pts(points) -> str:
    return " ".join("%s,%s" % (_f(x), _f(y)) for x, y in points)


def _poly(points, fill: str, extra: str = "") -> str:
    return '<polygon points="%s" fill="%s"%s/>' % (_pts(points), fill, extra)


def _shade(points, opacity: float, white: bool = False) -> str:
    return '<polygon points="%s" fill="%s" fill-opacity="%s"/>' % (_pts(points), "#fff" if white else "#000",
                                                                    "%.2f" % opacity)


def _line(a, b, stroke: str, width: float, extra: str = "") -> str:
    return '<line x1="%s" y1="%s" x2="%s" y2="%s" stroke="%s" stroke-width="%s"%s/>' % (
        _f(a[0]), _f(a[1]), _f(b[0]), _f(b[1]), stroke, width, extra)


def _box(x0, x1, y0, y1, z0, z1, fill: str = SURFACE, edge: str = MUTED) -> List[str]:
    """A shaded block: top, front (+y) and right (+x) faces with an outline."""
    top = [_proj(x0, y0, z1), _proj(x1, y0, z1), _proj(x1, y1, z1), _proj(x0, y1, z1)]
    front = [_proj(x0, y1, z1), _proj(x1, y1, z1), _proj(x1, y1, z0), _proj(x0, y1, z0)]
    side = [_proj(x1, y0, z1), _proj(x1, y1, z1), _proj(x1, y1, z0), _proj(x1, y0, z0)]
    stroke = ' stroke="%s" stroke-width="1" stroke-linejoin="round" stroke-opacity=".55"' % edge
    return [
        _poly(top, fill), _shade(top, 0.02),
        _poly(front, fill), _shade(front, 0.08),
        _poly(side, fill), _shade(side, 0.17),
        _poly(top, "none", stroke), _poly(front, "none", stroke), _poly(side, "none", stroke),
    ]


def _disc(x, y, z0, z1, r, fill: str = SURFACE, shade: float = 0.1, edge: str = MUTED) -> List[str]:
    """A short vertical cylinder (foot, socket, cap)."""
    cx, bot = _proj(x, y, z0)
    _, top = _proj(x, y, z1)
    ry = r * SIN_EL
    side = ("M%s,%s L%s,%s A%s,%s 0 0 0 %s,%s L%s,%s A%s,%s 0 0 1 %s,%s Z"
            % (_f(cx - r), _f(top), _f(cx - r), _f(bot), _f(r), _f(ry), _f(cx + r), _f(bot),
               _f(cx + r), _f(top), _f(r), _f(ry), _f(cx - r), _f(top)))
    return [
        '<path d="%s" fill="%s" stroke="%s" stroke-opacity=".55" stroke-width="1"/>' % (side, fill, edge),
        '<path d="%s" fill="#000" fill-opacity="%.2f"/>' % (side, shade),
        '<ellipse cx="%s" cy="%s" rx="%s" ry="%s" fill="%s" stroke="%s" stroke-opacity=".55" stroke-width="1"/>'
        % (_f(cx), _f(top), _f(r), _f(ry), fill, edge),
    ]


def _band(cx: float, y_at, r: float, t_hi: float, t_lo: float, z0: float, z1: float) -> str:
    """Path for a vertical strip of a cylinder's front surface between two angles (degrees)."""
    ry = r * SIN_EL

    def pt(t, z):
        a = math.radians(t)
        return cx + r * math.cos(a), y_at(z) + ry * math.sin(a)

    a0, a1 = pt(t_hi, z1), pt(t_hi, z0)
    b0, b1 = pt(t_lo, z0), pt(t_lo, z1)
    return ("M%s,%s L%s,%s A%s,%s 0 0 0 %s,%s L%s,%s A%s,%s 0 0 1 %s,%s Z"
            % (_f(a0[0]), _f(a0[1]), _f(a1[0]), _f(a1[1]), _f(r), _f(ry), _f(b0[0]), _f(b0[1]),
               _f(b1[0]), _f(b1[1]), _f(r), _f(ry), _f(a0[0]), _f(a0[1])))


def _body(cx: float, y_at, r: float, z0: float, z1: float) -> str:
    """Silhouette of a vertical cylinder from z0 to z1 (front arc at the bottom, back arc on top)."""
    ry = r * SIN_EL
    return ("M%s,%s L%s,%s A%s,%s 0 0 0 %s,%s L%s,%s A%s,%s 0 0 0 %s,%s Z"
            % (_f(cx - r), _f(y_at(z1)), _f(cx - r), _f(y_at(z0)), _f(r), _f(ry), _f(cx + r), _f(y_at(z0)),
               _f(cx + r), _f(y_at(z1)), _f(r), _f(ry), _f(cx - r), _f(y_at(z1))))


def _arc_pt(cx, y, r, t):
    a = math.radians(t)
    return cx + r * math.cos(a), y + r * SIN_EL * math.sin(a)


def _rack() -> List[str]:
    x0, x1, y0, y1, z0, z1 = BASE
    out = []
    for k, inset in ((0, 16), (1, 8)):
        pts = [_proj(x0 - inset, y0 - inset, -8), _proj(x1 + inset, y0 - inset, -8),
               _proj(x1 + inset, y1 + inset, -8), _proj(x0 - inset, y1 + inset, -8)]
        out.append(_shade(pts, 0.035))
    for fx, fy in ((x0 + 14, y0 + 14), (x1 - 14, y0 + 14), (x0 + 14, y1 - 14), (x1 - 14, y1 - 14)):
        out += _disc(fx, fy, -8, 0, 9, shade=0.2)
    out += _box(x0, x1, y0, y1, z0, z1)
    groove = [_proj(x0 + 6, y0 + 6, z1), _proj(x1 - 6, y0 + 6, z1), _proj(x1 - 6, y1 - 6, z1),
              _proj(x0 + 6, y1 - 6, z1)]
    out.append(_poly(groove, "none", ' stroke="%s" stroke-opacity=".28" stroke-width="1"' % MUTED))
    strip = [_proj(x0 + 16, 36, z1), _proj(x1 - 16, 36, z1), _proj(x1 - 16, 42, z1), _proj(x0 + 16, 42, z1)]
    out.append(_shade(strip, 0.05))
    out.append(_poly(strip, "none", ' stroke="%s" stroke-opacity=".35" stroke-width=".8"' % MUTED))
    x = x0 + 24
    i = 0
    while x <= x1 - 24:
        major = i % 5 == 0
        out.append(_line(_proj(x, 42, z1), _proj(x, 37 if major else 39.5, z1), MUTED, 0.9 if major else 0.6,
                         ' stroke-opacity="%s"' % (".7" if major else ".45")))
        x += 8
        i += 1
    for sx, sy in ((x0 + 14, y0 + 14), (x1 - 14, y0 + 14), (x0 + 14, y1 - 14), (x1 - 14, y1 - 14)):
        cx, cy = _proj(sx, sy, z1)
        out.append('<ellipse cx="%s" cy="%s" rx="4" ry="2" fill="none" stroke="%s" stroke-opacity=".55"/>'
                   % (_f(cx), _f(cy), MUTED))
        out.append('<circle cx="%s" cy="%s" r="1.3" fill="%s"/>' % (_f(cx), _f(cy), MUTED))
    mid = (x0 + x1) / 2
    plate = [_proj(mid - 64, y1 + 0.5, 11.5), _proj(mid + 64, y1 + 0.5, 11.5), _proj(mid + 64, y1 + 0.5, 2.5),
             _proj(mid - 64, y1 + 0.5, 2.5)]
    out.append(_poly(plate, PAPER, ' stroke="%s" stroke-opacity=".6" stroke-width=".8"' % MUTED))
    for ex in (mid - 59, mid + 59):
        px, py = _proj(ex, y1 + 0.5, 7)
        out.append('<circle cx="%s" cy="%s" r="1.1" fill="%s"/>' % (_f(px), _f(py), MUTED))
    tx, ty = _proj(mid, y1 + 0.5, 4.6)
    out.append('<text transform="matrix(%s %s 0 1 %s %s)" text-anchor="middle" font-family="%s" font-size="7" '
               'letter-spacing="1.6" fill="%s">AQ · FIVE AXES</text>'
               % (_f(CA), "%.3f" % (SA * SIN_EL), _f(tx), _f(ty), MONO, MUTED))
    for i in range(5):
        out += _disc(i * SPACING, 0, z1 - 1.5, z1, FOOT_R + 5, fill=SURFACE, shade=0.12)
    ux = (x0 + 10, x1 - 22)
    pa, pb = RAIL_Y
    za, zb = RAIL_Z
    out += _box(ux[0], ux[0] + 12, pa - 2, pb + 2, z1, zb + 8)
    out += _box(ux[0] + 12, ux[1], pa, pb, za, zb)
    for i in range(5):
        hx = i * SPACING
        out += _box(hx - 7, hx + 7, pb, pb + 6, za + 2, zb - 2)
    out += _box(ux[1], ux[1] + 12, pa - 2, pb + 2, z1, zb + 8)
    for ex in (ux[0] + 6, ux[1] + 6):
        cx, cy = _proj(ex, (pa + pb) / 2, zb + 8)
        out.append('<circle cx="%s" cy="%s" r="1.4" fill="%s"/>' % (_f(cx), _f(cy), MUTED))
    return out


def _cylinder(i: int, score: Optional[float]) -> Tuple[List[str], Tuple[float, float]]:
    x = i * SPACING
    cx, _ = _proj(x, 0, 0)

    def y_at(z):
        return _proj(x, 0, z)[1]

    out = []
    out += _disc(x, 0, BASE[5], GLASS_Z0, FOOT_R, shade=0.14)
    out += _disc(x, 0, GLASS_Z0, GLASS_Z0 + 3, R + 3, shade=0.08)

    rr = R + 3
    za, zb = RAIL_Z
    clip = ("M%s,%s A%s,%s 0 0 1 %s,%s L%s,%s A%s,%s 0 0 0 %s,%s Z"
            % (_f(cx - rr), _f(y_at(zb - 2)), _f(rr), _f(rr * SIN_EL), _f(cx + rr), _f(y_at(zb - 2)),
               _f(cx + rr), _f(y_at(za + 2)), _f(rr), _f(rr * SIN_EL), _f(cx - rr), _f(y_at(za + 2))))
    out.append('<path d="%s" fill="%s" stroke="%s" stroke-opacity=".55" stroke-width="1"/>' % (clip, SURFACE, MUTED))
    out.append('<path d="%s" fill="#000" fill-opacity=".18"/>' % clip)

    body = _body(cx, y_at, R, GLASS_Z0 + 3, GLASS_Z1)
    dashed = ' stroke-dasharray="5 4"' if score is None else ""
    out.append('<path d="%s" fill="%s"/>' % (body, GLASS))
    out.append('<path class="glass-o" d="%s" fill="none" stroke="%s" stroke-opacity=".6" stroke-width="1.3"%s/>'
               % (body, INK, dashed))

    lr = R - 3
    if score is not None:
        zl = FLOOR_Z + score * STEP_Z
        colour = _lvl(score)
        liquid = _body(cx, y_at, lr, FLOOR_Z, zl)
        out.append('<path d="%s" fill="%s"/>' % (liquid, colour))
        out.append('<path d="%s" fill="#fff" fill-opacity=".22"/>' % _band(cx, y_at, lr, 168, 132, FLOOR_Z, zl))
        out.append('<path d="%s" fill="#000" fill-opacity=".14"/>' % _band(cx, y_at, lr, 48, 0, FLOOR_Z, zl))
        out.append('<path d="%s" fill="#000" fill-opacity=".14"/>' % _band(cx, y_at, lr, 20, 0, FLOOR_Z, zl))
        out.append('<ellipse cx="%s" cy="%s" rx="%s" ry="%s" fill="%s"/>'
                   % (_f(cx), _f(y_at(zl)), _f(lr), _f(lr * SIN_EL), colour))
        out.append('<ellipse cx="%s" cy="%s" rx="%s" ry="%s" fill="#fff" fill-opacity=".3" stroke="#000" '
                   'stroke-opacity=".18" stroke-width=".8"/>'
                   % (_f(cx), _f(y_at(zl)), _f(lr), _f(lr * SIN_EL)))
        out.append('<ellipse cx="%s" cy="%s" rx="%s" ry="%s" fill="#fff" fill-opacity=".25"/>'
                   % (_f(cx - lr * 0.25), _f(y_at(zl) - 0.5), _f(lr * 0.45), _f(lr * SIN_EL * 0.35)))

    for v in range(1, 11):
        z = FLOOR_Z + v * STEP_Z
        major = v % 5 == 0
        a = _arc_pt(cx, y_at(z), R, 168)
        b = _arc_pt(cx, y_at(z), R, 108 if major else 132)
        out.append('<path d="M%s,%s A%s,%s 0 0 0 %s,%s" fill="none" stroke="%s" stroke-opacity="%s" '
                   'stroke-width="%s"/>' % (_f(a[0]), _f(a[1]), R, _f(R * SIN_EL), _f(b[0]), _f(b[1]), INK,
                                            ".75" if major else ".5", "1.2" if major else ".9"))
        if i == 0 and v % 2 == 0:
            tx, ty = _arc_pt(cx, y_at(z), R, 175)
            out.append('<text x="%s" y="%s" text-anchor="end" font-family="%s" font-size="12" fill="%s">%d</text>'
                       % (_f(tx - 7), _f(ty + 4), MONO, MUTED, v))
    out.append('<path d="%s" fill="#fff" fill-opacity=".38"/>'
               % _band(cx, y_at, R, 150, 141, GLASS_Z0 + 10, GLASS_Z1 - 10))
    out.append('<path d="%s" fill="#fff" fill-opacity=".18"/>'
               % _band(cx, y_at, R, 34, 28, GLASS_Z0 + 16, GLASS_Z1 - 22))

    top = y_at(GLASS_Z1)
    out.append('<ellipse cx="%s" cy="%s" rx="%s" ry="%s" fill="%s" stroke="%s" stroke-opacity=".6" '
               'stroke-width="1.3"%s/>' % (_f(cx), _f(top), R, _f(R * SIN_EL), GLASS, INK, dashed))
    out.append('<ellipse cx="%s" cy="%s" rx="%s" ry="%s" fill="none" stroke="%s" stroke-opacity=".3" '
               'stroke-width="1"/>' % (_f(cx), _f(top), _f(R - 2.5), _f((R - 2.5) * SIN_EL), INK))
    return out, (cx, top - R * SIN_EL)


def anatomy_svg(axes: Dict[str, Optional[float]], names: Dict[str, str]) -> str:
    """The hero figure as one <svg> string. axes maps each axis key to a score 1-10 or None."""
    parts = []
    summary = []
    groups = []
    for i, key in enumerate(ORDER):
        name = names.get(key, key.replace("_", " ").capitalize())
        score = _clamp(axes.get(key))
        if score is None:
            tip = "%s: not scored" % name
            summary.append("%s not scored" % name)
        else:
            tip = "%s: %s out of 10 (%s)" % (name, _f(score), LEVELS[level_index(score)])
            summary.append("%s %s out of 10" % (name, _f(score)))
        body, rim = _cylinder(i, score)
        cx, rim_y = rim
        tier = 0 if i % 2 == 0 else 1
        name_y = 92 + tier * 62
        score_y = name_y + 23
        g = ['<g class="cyl" tabindex="0" data-axis="%s" data-tip="%s">' % (_esc(key), _esc(tip)),
             "<title>%s</title>" % _esc(tip)]
        g += body
        g.append(_line((cx, score_y + 9), (cx, rim_y - 3), MUTED, 1, ' class="lead" stroke-opacity=".8"'))
        g.append('<circle cx="%s" cy="%s" r="3" fill="%s"/>' % (_f(cx), _f(rim_y), INK))
        g.append('<circle cx="%s" cy="%s" r="2" fill="%s"/>' % (_f(cx), _f(score_y + 9), MUTED))
        g.append('<text x="%s" y="%s" text-anchor="middle" font-family="%s" font-size="17" font-weight="600" '
                 'fill="%s">%s</text>' % (_f(cx), name_y, SANS, INK, _esc(name)))
        if score is None:
            g.append('<text x="%s" y="%s" text-anchor="middle" font-family="%s" font-size="15" fill="%s" '
                     'font-style="italic">not scored</text>' % (_f(cx), score_y, SANS, MUTED))
        else:
            g.append('<text x="%s" y="%s" text-anchor="middle" font-family="%s" font-size="15" fill="%s">'
                     '<tspan font-family="%s" font-size="18" font-weight="700" fill="%s">%s</tspan>'
                     '<tspan dx="6">%s</tspan></text>'
                     % (_f(cx), score_y, SANS, MUTED, MONO, INK, _f(score), _esc(LEVELS[level_index(score)])))
        g.append("</g>")
        groups.append("\n".join(g))

    label = "Anatomy of how you work. " + "; ".join(summary) + "."
    parts.append('<svg class="aq-anatomy" viewBox="0 0 %d %d" width="100%%" '
                 'style="height:auto;max-width:100%%;display:block" role="img" aria-label="%s" font-family="%s">'
                 % (W, H, _esc(label), SANS))
    parts.append('<style>.aq-anatomy .cyl{cursor:default;outline:none}'
                 '.aq-anatomy .cyl:hover .lead,.aq-anatomy .cyl:focus .lead{stroke:%s;stroke-opacity:1}'
                 '.aq-anatomy .cyl:hover .glass-o,.aq-anatomy .cyl:focus .glass-o{stroke-width:2.2;stroke-opacity:.9}'
                 '.aq-anatomy .cyl:focus-visible .glass-o{stroke:%s}</style>' % (INK, "var(--lvl-3, #257de0)"))
    parts.append('<rect x="1" y="1" width="%d" height="%d" rx="14" fill="%s" stroke="%s"/>'
                 % (W - 2, H - 2, SURFACE, LINE))
    parts.append('<text x="28" y="40" font-family="%s" font-size="13" letter-spacing=".5" fill="%s">FIG. 1</text>'
                 % (MONO, MUTED))
    parts.append('<text x="%d" y="40" text-anchor="end" font-size="15" font-weight="600" fill="%s">'
                 'Anatomy of how you work</text>' % (W - 28, INK))
    parts.append(_line((28, 56), (W - 28, 56), LINE, 1))
    parts += _rack()
    parts += groups
    parts.append(_line((28, H - 52), (W - 28, H - 52), LINE, 1))
    parts.append('<text x="28" y="%d" font-size="14" fill="%s">Each cylinder is one axis, filled to your score '
                 'out of 10.</text>' % (H - 24, MUTED))
    parts.append('<text x="%d" y="%d" text-anchor="end" font-size="13" fill="%s">Hover or tap a cylinder for detail</text>'
                 % (W - 28, H - 24, MUTED))
    parts.append("</svg>")
    return "\n".join(parts)
