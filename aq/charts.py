"""The report's SVG charts. Every colour is a CSS variable set by the report template, so light
and dark mode both work, and every mark carries a data-tip the page's tooltip script reads.
Callers pass tool-made text only; anything the person typed is escaped before it gets here.
"""
import html
from typing import Dict, List, Optional, Sequence, Tuple

from aq.levels import LEVELS, LEVEL_RANGES, level, level_index
from aq.public import fmt_score

LEVEL_NAMES = [name for _, name in LEVELS]
FONT = "-apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, Helvetica, Arial, sans-serif"
MONO = "ui-monospace, 'SF Mono', Menlo, Consolas, monospace"


def _x(text) -> str:
    return html.escape(str(text))


def _scale(value: float, left: float, width: float) -> float:
    return left + (min(max(value, 1.0), 10.0) - 1.0) / 9.0 * width


def level_var(score) -> str:
    i = level_index(score)
    return "var(--muted)" if i is None else "var(--lvl-%d)" % (i + 1)


def _bands(left: float, width: float, top: float, height: float, labels: bool) -> List[str]:
    out = []
    for i, name in enumerate(LEVEL_NAMES):
        lo, hi = LEVEL_RANGES[name]
        x0, x1 = _scale(lo, left, width), _scale(hi, left, width)
        out.append('<rect x="%.1f" y="%.1f" width="%.1f" height="%.1f" fill="var(--lvl-%d)" fill-opacity=".14"/>'
                   % (x0, top, x1 - x0, height, i + 1))
        if i:
            out.append('<line x1="%.1f" y1="%.1f" x2="%.1f" y2="%.1f" stroke="var(--axis)" stroke-dasharray="2 3"/>'
                       % (x0, top, x0, top + height))
        if labels:
            last = i == len(LEVEL_NAMES) - 1
            out.append('<text class="band" x="%.1f" y="%.1f" text-anchor="%s" font-size="11" letter-spacing=".06em" '
                       'fill="var(--muted)">%s</text>'
                       % (x1 if last else (x0 + x1) / 2, top - 7, "end" if last else "middle", _x(name.upper())))
    return out


def _ticks(left: float, width: float, y: float) -> List[str]:
    out = ['<line x1="%.1f" y1="%.1f" x2="%.1f" y2="%.1f" stroke="var(--axis)"/>' % (left, y, left + width, y)]
    for v in range(1, 11):
        x = _scale(v, left, width)
        out.append('<line x1="%.1f" y1="%.1f" x2="%.1f" y2="%.1f" stroke="var(--axis)"/>' % (x, y, x, y + 5))
        out.append('<text class="tick" x="%.1f" y="%.1f" text-anchor="middle" font-size="11" font-family="%s" '
                   'fill="var(--muted)">%d</text>' % (x, y + 18, MONO, v))
    return out


def _swarm(xs: List[float], gap: float = 10.0) -> List[int]:
    """A lane for each x so that dots closer than gap stack instead of overlapping."""
    lanes: List[int] = []
    placed: List[Tuple[float, int]] = []
    for x in xs:
        lane = 0
        while any(abs(x - px) < gap and pl == lane for px, pl in placed):
            lane += 1
        placed.append((x, lane))
        lanes.append(lane)
    return lanes


def density_path(values: Sequence[float], left: float, width: float, base: float, height: float) -> Optional[str]:
    """A smoothed histogram of other people's scores, as an SVG path over the ruler."""
    if not values:
        return None
    bins = [0.0] * 37  # quarter-point bins from 1 to 10
    for v in values:
        bins[int(round((min(max(v, 1.0), 10.0) - 1.0) * 4))] += 1
    smooth = []
    for i in range(len(bins)):
        window = bins[max(0, i - 2):i + 3]
        smooth.append(sum(window) / len(window))
    peak = max(smooth) or 1
    points = ["%.1f,%.1f" % (_scale(1 + i / 4, left, width), base - s / peak * height) for i, s in enumerate(smooth)]
    return "M%.1f,%.1f L%s L%.1f,%.1f Z" % (left, base, " L".join(points), left + width, base)


def ruler_svg(name: str, mean: Optional[float], values: List[float], spread: Optional[Tuple[float, float]],
              others: Optional[Sequence[float]] = None, percentile: Optional[int] = None) -> str:
    """One axis on a 1 to 10 scale: level bands, each scored episode as a dot, the middle half of
    those episodes as a bar, the average as the large marker, and other people as a faint curve."""
    w, left, right = 640, 14, 14
    width = w - left - right
    top, height = 22, 66
    mid = top + 20
    out = ['<svg class="ruler" viewBox="0 0 %d 124" role="img" font-family="%s" aria-label="%s">'
           % (w, FONT, _x("%s: %s out of 10%s" % (name, fmt_score(mean), ", %s" % level(mean) if mean is not None else "")))]
    out += _bands(left, width, top, height, True)
    if others:
        path = density_path(others, left, width, top + height, height - 8)
        if path:
            tip = "Everyone else's scores" + (": you are ahead of %d%%" % percentile if percentile is not None else "")
            out.append('<path d="%s" fill="var(--ink)" fill-opacity=".07" stroke="var(--muted)" stroke-width="1" '
                       'stroke-opacity=".6"><title>%s</title></path>' % (path, _x(tip)))
    if spread:
        x0, x1 = _scale(spread[0], left, width), _scale(spread[1], left, width)
        out.append('<rect class="mark" x="%.1f" y="%.1f" width="%.1f" height="10" rx="5" fill="var(--ink)" '
                   'fill-opacity=".16" tabindex="0" data-tip="%s"/>'
                   % (x0, mid - 5, max(x1 - x0, 2), _x("Your usual range: %s to %s" % (fmt_score(spread[0]), fmt_score(spread[1])))))
    ordered = sorted(values)
    xs = [_scale(v, left, width) for v in ordered]
    for v, x, lane in zip(ordered, xs, _swarm(xs)):
        out.append('<circle class="mark" cx="%.1f" cy="%.1f" r="4.5" fill="var(--surface-1)" stroke="var(--muted)" '
                   'stroke-width="1.5" tabindex="0" data-tip="%s"/>'
                   % (x, top + height - 9 - min(lane, 3) * 11, _x("One piece of work: %s" % fmt_score(v))))
    if mean is not None:
        x = _scale(mean, left, width)
        out.append('<line x1="%.1f" y1="%.1f" x2="%.1f" y2="%.1f" stroke="var(--ink)" stroke-width="2"/>'
                   % (x, top - 2, x, top + height))
        out.append('<circle class="mark" cx="%.1f" cy="%.1f" r="8" fill="%s" stroke="var(--surface-1)" '
                   'stroke-width="2.5" tabindex="0" data-tip="%s"/>'
                   % (x, mid, level_var(mean), _x("Your average: %s (%s)" % (fmt_score(mean), level(mean)))))
    out += _ticks(left, width, top + height + 4)
    out.append("</svg>")
    return "".join(out)


def fingerprint_svg(axes: Dict[str, Optional[float]], names: Dict[str, str], order: Sequence[str]) -> str:
    """All five axes on one shared 1 to 10 scale, one row each."""
    w, left, right = 720, 170, 56
    width = w - left - right
    row, top = 40, 30
    h = top + row * len(order) + 30
    out = ['<svg class="fingerprint" viewBox="0 0 %d %d" role="img" font-family="%s" aria-label="%s">'
           % (w, h, FONT, _x("; ".join("%s %s" % (names[a], fmt_score(axes.get(a))) for a in order)))]
    out += _bands(left, width, top, row * len(order), True)
    for i, axis in enumerate(order):
        y = top + row * i + row / 2
        value = axes.get(axis)
        out.append('<text x="%d" y="%.1f" font-size="14" fill="var(--ink)" text-anchor="end">%s</text>'
                   % (left - 14, y + 5, _x(names[axis])))
        out.append('<line x1="%d" y1="%.1f" x2="%d" y2="%.1f" stroke="var(--line)"/>' % (left, y, left + width, y))
        if value is None:
            out.append('<text x="%d" y="%.1f" font-size="12" fill="var(--muted)">not scored</text>' % (left + 6, y + 4))
            continue
        x = _scale(value, left, width)
        out.append('<line x1="%d" y1="%.1f" x2="%.1f" y2="%.1f" stroke="%s" stroke-width="3" stroke-linecap="round"/>'
                   % (left, y, x, y, level_var(value)))
        out.append('<circle class="mark" cx="%.1f" cy="%.1f" r="8" fill="%s" stroke="var(--surface-1)" stroke-width="2.5" '
                   'tabindex="0" data-tip="%s"/>'
                   % (x, y, level_var(value), _x("%s: %s (%s)" % (names[axis], fmt_score(value), level(value)))))
        out.append('<text x="%d" y="%.1f" font-size="14" font-weight="600" font-family="%s" fill="var(--ink)">%s</text>'
                   % (left + width + 12, y + 5, MONO, fmt_score(value)))
    out += _ticks(left, width, top + row * len(order) + 2)
    out.append("</svg>")
    return "".join(out)


def trend_svg(points: List[Tuple[str, float]]) -> str:
    """A small line of one axis across runs. points are (label, score), oldest first."""
    w, h, pad = 160, 44, 6
    if len(points) < 2:
        return ""
    xs = [pad + i * (w - 2 * pad) / (len(points) - 1) for i in range(len(points))]
    lo = max(1.0, min(v for _, v in points) - 1)
    hi = min(10.0, max(v for _, v in points) + 1)
    ys = [h - pad - (min(max(v, lo), hi) - lo) / (hi - lo) * (h - 2 * pad) for _, v in points]
    path = " ".join("%s%.1f,%.1f" % ("M" if i == 0 else "L", x, y) for i, (x, y) in enumerate(zip(xs, ys)))
    out = ['<svg class="trend" viewBox="0 0 %d %d" role="img" aria-label="%s">'
           % (w, h, _x(", ".join("%s %s" % (label, fmt_score(v)) for label, v in points))),
           '<path d="%s" fill="none" stroke="var(--ink)" stroke-width="2" stroke-linejoin="round"/>' % path]
    for (label, v), x, y in zip(points, xs, ys):
        out.append('<circle class="mark" cx="%.1f" cy="%.1f" r="4" fill="%s" stroke="var(--surface-1)" stroke-width="1.5" '
                   'tabindex="0" data-tip="%s"/>' % (x, y, level_var(v), _x("%s: %s" % (label, fmt_score(v)))))
    out.append("</svg>")
    return "".join(out)
