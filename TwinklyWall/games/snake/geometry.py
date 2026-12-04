"""Segment distance helpers for modern path collision."""

from __future__ import annotations

import math


def hypot(x: float, y: float) -> float:
    return math.hypot(x, y)


def dist(a, b) -> float:
    return math.hypot(b[0] - a[0], b[1] - a[1])


def lerp(a, b, t: float):
    return (a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t)


def _orient(a, b, c) -> float:
    return (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])


def _on_segment(a, b, c) -> bool:
    return (
        min(a[0], b[0]) - 1e-8 <= c[0] <= max(a[0], b[0]) + 1e-8
        and min(a[1], b[1]) - 1e-8 <= c[1] <= max(a[1], b[1]) + 1e-8
    )


def segments_intersect(a1, a2, b1, b2) -> bool:
    o1 = _orient(a1, a2, b1)
    o2 = _orient(a1, a2, b2)
    o3 = _orient(b1, b2, a1)
    o4 = _orient(b1, b2, a2)
    if o1 * o2 < 0.0 and o3 * o4 < 0.0:
        return True
    if abs(o1) <= 1e-8 and _on_segment(a1, a2, b1):
        return True
    if abs(o2) <= 1e-8 and _on_segment(a1, a2, b2):
        return True
    if abs(o3) <= 1e-8 and _on_segment(b1, b2, a1):
        return True
    if abs(o4) <= 1e-8 and _on_segment(b1, b2, a2):
        return True
    return False


def point_segment_distance(p, a, b) -> float:
    abx = b[0] - a[0]
    aby = b[1] - a[1]
    apx = p[0] - a[0]
    apy = p[1] - a[1]
    ab2 = abx * abx + aby * aby
    if ab2 <= 1e-12:
        return math.hypot(p[0] - a[0], p[1] - a[1])
    t = max(0.0, min(1.0, (apx * abx + apy * aby) / ab2))
    cx = a[0] + abx * t
    cy = a[1] + aby * t
    return math.hypot(p[0] - cx, p[1] - cy)


def segment_distance(a1, a2, b1, b2) -> float:
    if segments_intersect(a1, a2, b1, b2):
        return 0.0
    return min(
        point_segment_distance(a1, b1, b2),
        point_segment_distance(a2, b1, b2),
        point_segment_distance(b1, a1, a2),
        point_segment_distance(b2, a1, a2),
    )


def polyline_length(points) -> float:
    total = 0.0
    for i in range(1, len(points)):
        total += dist(points[i - 1], points[i])
    return total


def trim_polyline(points, arc_limit: float):
    """Keep the head and enough of the path that the arc length is arc_limit."""
    if not points:
        return []
    if arc_limit <= 1e-6 or len(points) == 1:
        return [points[0]]
    kept = [points[0]]
    remaining = arc_limit
    for i in range(1, len(points)):
        seg = dist(points[i - 1], points[i])
        if seg <= remaining + 1e-9:
            kept.append(points[i])
            remaining -= seg
            if remaining <= 1e-9:
                break
        else:
            t = remaining / seg if seg else 0.0
            kept.append(lerp(points[i - 1], points[i], t))
            break
    return kept


def path_hits(travel, points, radius: float, skip_arc: float = 0.0, tail_exempt: float = 0.0) -> bool:
    """True if segment `travel` (p0, p1) comes within radius of the polyline."""
    if not points:
        return False
    if len(points) == 1:
        if skip_arc > 0.0:
            return False
        return point_segment_distance(points[0], travel[0], travel[1]) <= radius

    total = polyline_length(points)
    arc = 0.0
    for i in range(len(points) - 1):
        a = points[i]
        b = points[i + 1]
        seglen = dist(a, b)
        seg_start = arc
        seg_end = arc + seglen
        arc = seg_end
        if seglen <= 1e-12:
            continue
        if seg_end <= skip_arc:
            continue
        if tail_exempt > 0.0 and seg_start >= total - tail_exempt:
            continue
        clip_a = a
        clip_b = b
        if seg_start < skip_arc:
            t = (skip_arc - seg_start) / seglen
            clip_a = lerp(a, b, max(0.0, min(1.0, t)))
        if tail_exempt > 0.0 and seg_end > total - tail_exempt:
            t = (total - tail_exempt - seg_start) / seglen
            if t <= 0.0:
                continue
            clip_b = lerp(a, b, max(0.0, min(1.0, t)))
        if segment_distance(travel[0], travel[1], clip_a, clip_b) <= radius:
            return True
    return False
