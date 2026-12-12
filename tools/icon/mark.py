"""Gapbox mark: a glossy indigo cube with an ethernet port, the cable unplugged in front of it and a spark,
all inside a white sticker outline.

Writes one drawing per icon size beside this file, each laid out on its own pixel grid:
  gapbox.svg          256 px, full detail
  gapbox-<N>.svg      N = 16, 20, 24, 32, 40, 48, 64, 128; small sizes keep only the cube, plug and spark
  gapbox-mark.svg     the 256 drawing for the wordmark and README hero (gapbox-mark-dark.svg is the same)
Run: .venv/Scripts/python.exe -I tools/icon/mark.py   (generate_icons.py runs it first)
"""
import math
from pathlib import Path

HERE = Path(__file__).resolve().parent
SIZES = [16, 20, 24, 32, 40, 48, 64, 128, 256]
LINE, STICKER = "#1A1440", "#FFFFFF"

# per size: outline, sticker, corner radius, margin (all in output pixels), detail level
#   0: cube, plug and spark only   1: + port and cable   2: + gloss and connector   3: + contacts and port inside
STYLE = {
    16: (1.0, 0.0, 0.5, 0.0, 0), 20: (1.0, 0.0, 1.0, 0.0, 0), 24: (1.0, 1.0, 1.0, 0.0, 0),
    32: (1.0, 1.5, 1.5, 0.5, 1), 40: (1.25, 2.0, 2.0, 0.5, 1), 48: (1.5, 2.5, 2.5, 1.0, 2),
    64: (2.0, 3.0, 3.5, 1.0, 2), 128: (3.0, 5.0, 7.0, 2.0, 3), 256: (5.5, 9.0, 14.0, 3.0, 3),
}


def add(a, b, k=1.0):
    return (a[0] + b[0] * k, a[1] + b[1] * k)


def unit(v):
    n = math.hypot(*v)
    return (v[0] / n, v[1] / n)


def normal(a, b):
    """Outward normal of edge a -> b of a clockwise polygon (screen axes, y down)."""
    return unit((b[1] - a[1], a[0] - b[0]))


def f(v):
    return f"{round(v, 2):g}"


def pt(p):
    return f"{f(p[0])} {f(p[1])}"


def poly(ps):
    return "M" + " L".join(pt(p) for p in ps) + "Z"


def hull(ps):
    ps = sorted(set((round(x, 4), round(y, 4)) for x, y in ps))

    def half(seq):
        out = []
        for p in seq:
            while len(out) >= 2 and ((out[-1][0] - out[-2][0]) * (p[1] - out[-2][1])
                                     - (out[-1][1] - out[-2][1]) * (p[0] - out[-2][0])) <= 0:
                out.pop()
            out.append(p)
        return out[:-1]
    lo, up = half(ps), half(ps[::-1])
    return (lo + up)[::-1]


class Doc:
    def __init__(self, n):
        self.n, self.defs, self.body, self.ids = n, [], [], 0

    def grad(self, a, b, stops):
        self.ids += 1
        gid = f"g{self.ids}"
        st = "".join(f'<stop offset="{o}" stop-color="{c}"' + (f' stop-opacity="{op}"' if op != 1 else "") + "/>"
                     for o, c, op in stops)
        self.defs.append(f'<linearGradient id="{gid}" gradientUnits="userSpaceOnUse" x1="{f(a[0])}" y1="{f(a[1])}" '
                         f'x2="{f(b[0])}" y2="{f(b[1])}">{st}</linearGradient>')
        return f"url(#{gid})"

    def path(self, d, fill="none", stroke=None, width=0, op=1, cap="round"):
        s = f'<path d="{d}" fill="{fill}"'
        if stroke and width > 0:
            s += f' stroke="{stroke}" stroke-width="{f(width)}" stroke-linejoin="round" stroke-linecap="{cap}"'
        if op != 1:
            s += f' opacity="{op}"'
        self.body.append(s + "/>")

    def text(self):
        return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {self.n} {self.n}" width="{self.n}" height="{self.n}">\n'
                f"<defs>{''.join(self.defs)}</defs>\n" + "\n".join(self.body) + "\n</svg>\n")


def layout(detail):
    """The drawing in design units: cube hexagon, plug sizes along its axis, spark box, cable curve."""
    big = detail == 0  # small sizes: a chunkier plug and spark so they still read
    return {
        "cube": (100, 128, 88, 78),  # centre x, centre y, half height, half width
        "plug": (6, 22, 46, 36, 32) if big else (30, 46, 80, 36, 30),  # tip start, body start, body end, width, height
        "tip": (26, 20) if big else (24, 17),  # connector width, height
        "boot": 0 if big else 9,
        "spark": (182, 6, 258, 118) if big else (192, 30, 256, 128),  # bolt box: left, top, right, bottom
        "cable": [(0, 0), (18, 10), (22, 36), (-6, 40), (-34, 44), (-74, 46), (-104, 34)],
        "lift": 0 if big else 10,  # after the boot, relative
    }


def bezier(ps, k=12):
    out = []
    for i in range(0, len(ps) - 1, 3):
        a, b, c, d = ps[i:i + 4]
        for j in range(k + 1):
            t = j / k
            m = 1 - t
            out.append((m ** 3 * a[0] + 3 * m * m * t * b[0] + 3 * m * t * t * c[0] + t ** 3 * d[0],
                        m ** 3 * a[1] + 3 * m * m * t * b[1] + 3 * m * t * t * c[1] + t ** 3 * d[1]))
    return out


# 16 and 20 px: the spark drawn pixel by pixel ('#' yellow), with a one-pixel dark rim round it
PIXEL_SPARK = {16: ["..##", ".##.", "####", ".##.", "##.."],
               20: ["..###", ".###.", "#####", "..##.", ".##..", "##..."]}
SPARK = [(0.64, 0.0), (0.06, 0.58), (0.44, 0.58), (0.26, 1.0), (0.94, 0.38), (0.55, 0.38), (0.80, 0.0)]


def geometry(L):
    """Design-space points of every part (before fit)."""
    cx, cy, R, w = L["cube"]
    T, B = (cx, cy - R), (cx, cy + R)
    UR, LR, LL, UL = (cx + w, cy - R / 2), (cx + w, cy + R / 2), (cx - w, cy + R / 2), (cx - w, cy - R / 2)
    x0, y0, x1, y1 = L["spark"]
    spark = [(x0 + (x1 - x0) * a, y0 + (y1 - y0) * b) for a, b in SPARK]
    return {"hex": [T, UR, LR, B, LL, UL], "C": (cx, cy), "spark": spark}


def plug_parts(L, hexp, C):
    T, UR, LR, B, LL, UL = hexp
    F = tuple((C[i] + UR[i] + LR[i] + B[i]) / 4 for i in range(2))
    d, u, v = unit((C[0] - UL[0], C[1] - UL[1])), unit((UR[0] - C[0], UR[1] - C[1])), (0.0, 1.0)
    scale = math.hypot(UR[0] - C[0], UR[1] - C[1]) / math.hypot(78, 44)

    def box(t0, t1, wd, ht, lift=0.0):
        """Visible faces (top, side, end) of a box along d, centred on the port axis."""
        def P(t, a, b):
            return add(add(add(F, d, t * scale), u, a * scale), v, (b + lift) * scale)
        hw, hh = wd / 2, ht / 2
        top = [P(t0, -hw, -hh), P(t0, hw, -hh), P(t1, hw, -hh), P(t1, -hw, -hh)]
        side = [P(t0, -hw, -hh), P(t1, -hw, -hh), P(t1, -hw, hh), P(t0, -hw, hh)]
        end = [P(t1, -hw, -hh), P(t1, hw, -hh), P(t1, hw, hh), P(t1, -hw, hh)]
        return {"top": top, "side": side, "end": end, "all": top + side + end, "P": P}

    ta, t0, t1, wd, ht = L["plug"]
    tw, th = L["tip"]
    parts = {"F": F, "d": d, "u": u, "scale": scale,
             "tip": box(ta, t0, tw, th, L["lift"] - (ht - th) / 2 + 2), "body": box(t0, t1, wd, ht, L["lift"])}
    if L["boot"]:
        parts["boot"] = box(t1, t1 + L["boot"], wd * 0.55, ht * 0.55, L["lift"])
    tend = t1 + L["boot"]
    start = add(add(F, d, tend * scale), (0, 1), L["lift"] * scale)
    parts["cable"] = [add(start, (x * scale, y * scale)) for x, y in L["cable"]]
    return parts


def draw(n):
    o, st, r, margin, detail = STYLE[n]
    L = layout(detail)
    g = geometry(L)
    cw_d = 12 if detail else 0  # cable width in design units

    # fit: find the scale where the outer edge (sticker included) fills the square less the margin
    def extents(s, tx=0.0, ty=0.0):
        T = lambda p: (p[0] * s + tx, p[1] * s + ty)  # noqa: E731
        hexp = [T(p) for p in g["hex"]]
        C = T(g["C"])
        pp = plug_parts(L, hexp, C)
        items = [(hexp, r + o + st), ([T(p) for p in g["spark"]], (o if n > 24 else 0.6) + st)]
        items.append((pp["body"]["all"] + pp["tip"]["all"] + (pp["boot"]["all"] if "boot" in pp else []), o + st))
        if detail:
            items.append((bezier(pp["cable"]), cw_d * s / 2 + o + st))
        xs = [p[0] - e for ps, e in items for p in ps] + [p[0] + e for ps, e in items for p in ps]
        ys = [p[1] - e for ps, e in items for p in ps] + [p[1] + e for ps, e in items for p in ps]
        return min(xs), min(ys), max(xs), max(ys)

    lo, hi = 0.01, 2.0
    for _ in range(50):
        s = (lo + hi) / 2
        a, b, c, e = extents(s)
        if max(c - a, e - b) > n - 2 * margin:
            hi = s
        else:
            lo = s
    s = lo
    a, b, c, e = extents(s)
    tx, ty = (n - (c - a)) / 2 - a, (n - (e - b)) / 2 - b

    # cube corners on the pixel grid: the outer edge (corner radius + outline) lands on whole pixels
    edge = r + o
    snap = lambda v, sgn: round(v + sgn * edge) - sgn * edge  # noqa: E731
    cx, cy, R, w = L["cube"]
    left, right = snap((cx - w) * s + tx, -1), snap((cx + w) * s + tx, 1)
    mid = (left + right) / 2
    top, bot = snap((cy - R) * s + ty, -1), snap((cy + R) * s + ty, 1)
    Rp = (bot - top) / 2
    C = (mid, (top + bot) / 2)
    hexp = [(mid, top), (right, C[1] - Rp / 2), (right, C[1] + Rp / 2), (mid, bot), (left, C[1] + Rp / 2), (left, C[1] - Rp / 2)]
    Tf = lambda p: (p[0] * s + tx, p[1] * s + ty)  # noqa: E731
    spark = [Tf(p) for p in g["spark"]]
    pp = plug_parts(L, hexp, C)
    cable = pp["cable"]
    cw = cw_d * s

    D = Doc(n)
    plug_boxes = [pp["tip"], pp["body"]] + ([pp["boot"]] if "boot" in pp else [])

    # sticker: one white shape under everything
    if st > 0:
        if detail:
            D.path("M" + pt(cable[0]) + "C" + " ".join(pt(p) for p in cable[1:]), stroke=STICKER, width=cw + 2 * (o + st))
        D.path(poly(hexp), STICKER, STICKER, 2 * (r + o + st))
        for bx in plug_boxes:
            D.path(poly(hull(bx["all"])), STICKER, STICKER, 2 * (o + st))
        D.path(poly(spark), STICKER, STICKER, 2 * (o + st))
        # fill the notches between the parts so the sticker reads as one piece
        bridge = hull([hexp[1], hexp[2]] + pp["body"]["all"] + spark)
        D.path(poly(bridge), STICKER, STICKER, 2 * (o + st) if detail else 0)

    # cable, behind the cube and plug
    if detail:
        cd = "M" + pt(cable[0]) + "C" + " ".join(pt(p) for p in cable[1:])
        D.path(cd, stroke=LINE, width=cw + 2 * o)
        D.path(cd, stroke=D.grad(cable[0], cable[-1], [(0, "#5B49D8", 1), (1, "#3A2A9E", 1)]), width=cw)
        if detail >= 2:
            hl = [add(p, (-cw * 0.18, -cw * 0.22)) for p in cable]
            D.path("M" + pt(hl[0]) + "C" + " ".join(pt(p) for p in hl[1:]), stroke="#9A8CFF", width=cw * 0.28, op=0.7)

    # cube: outline, then three faces with rounded outer corners
    D.path(poly(hexp), LINE, LINE, 2 * (r + o))
    nin = [normal(hexp[i - 1], hexp[i]) for i in range(6)]
    nout = [normal(hexp[i], hexp[(i + 1) % 6]) for i in range(6)]
    mids = [unit(add(nin[i], nout[i])) for i in range(6)]

    def face(idx):
        d = "M" + pt(C)
        for k, i in enumerate(idx):
            a = mids[i] if k == 0 else nin[i]
            b = mids[i] if k == len(idx) - 1 else nout[i]
            p0, p1 = add(hexp[i], a, r), add(hexp[i], b, r)
            d += "L" + pt(p0) + (f"A{f(r)} {f(r)} 0 0 1 {pt(p1)}" if r > 0 else "")
        return d + "Z"

    T_, UR, LR, B_, LL, UL = hexp
    top_fill = D.grad(UL, LR, [(0, "#A495FF", 1), (0.5, "#7E6CF4", 1), (1, "#6450E0", 1)])
    left_fill = D.grad(UL, (LL[0] + 0.3 * (B_[0] - LL[0]), B_[1]), [(0, "#6552E6", 1), (1, "#3B2BB0", 1)])
    right_fill = D.grad(C, LR, [(0, "#4C38C8", 1), (1, "#3A1F96", 1)])
    D.path(face([5, 0, 1]), top_fill)
    D.path(face([3, 4, 5]), left_fill)
    D.path(face([1, 2, 3]), right_fill)
    # soft light along the three inner edges
    hw = max(0.6, o * 0.45)
    for i, op in ((5, 0.55), (1, 0.4), (3, 0.3)):
        D.path("M" + pt(C) + "L" + pt(add(hexp[i], mids[i], r * 0.4)), stroke="#C7BEFF", width=hw, op=op)

    if detail >= 2:
        # gloss: a bright sheet over the top face and a softer one down the left face
        tc = ((T_[0] + C[0]) / 2 - 0.1 * (UR[0] - UL[0]) / 2, (T_[1] + C[1]) / 2 - 0.02 * (C[1] - T_[1]))
        rx, ry = 0.46 * (UR[0] - UL[0]) / 2, 0.24 * (C[1] - T_[1])
        gl = D.grad((tc[0] - rx, tc[1] - ry), (tc[0] + rx * 0.6, tc[1] + ry), [(0, "#FFFFFF", 0.75), (1, "#FFFFFF", 0)])
        D.body.append(f'<ellipse cx="{f(tc[0])}" cy="{f(tc[1])}" rx="{f(rx)}" ry="{f(ry)}" fill="{gl}"/>')
        lc = (UL[0] + 0.35 * (C[0] - UL[0]), UL[1] + 0.45 * (LL[1] - UL[1]))
        sl = [add(lc, (p[0] - lc[0], p[1] - lc[1]), 0.72) for p in (UL, C, B_, LL)]
        D.path(poly(sl), D.grad(sl[0], (sl[0][0], sl[3][1]), [(0, "#FFFFFF", 0.32), (0.7, "#FFFFFF", 0)]), op=0.9)
        # a crisp highlight round the top-left corner
        a0, a1 = add(UL, mids[5], r * 0.55), add(T_, nin[0], r * 0.55)
        D.path("M" + pt(add(UL, nin[5], r * 0.55)) + f"A{f(r * 0.55)} {f(r * 0.55)} 0 0 1 {pt(a0)}" + "L" +
               pt(add(a0, (a1[0] - a0[0], a1[1] - a0[1]), 0.35)), stroke="#FFFFFF", width=max(1.0, o * 0.55), op=0.8)

    # ethernet port on the right face
    if detail:
        F, u, k = pp["F"], pp["u"], pp["scale"]
        F = add(add(F, (0, -8 * k)), u, -3 * k)

        def Q(a, b):
            return add(add(F, u, a * k), (0, 1), b * k)
        frame = [Q(-21, -19), Q(21, -19), Q(21, 19), Q(-21, 19)]
        D.path(poly(frame), LINE, LINE, 2 * o * 0.8)
        D.path(poly(frame), D.grad(Q(-21, -19), Q(21, 19), [(0, "#EEEBFB", 1), (1, "#B7AFE3", 1)]))
        hole = [Q(-14, -12), Q(14, -12), Q(14, 5), Q(7, 5), Q(7, 12), Q(-7, 12), Q(-7, 5), Q(-14, 5)]
        D.path(poly(hole), "#191338", "#191338", max(0.5, o * 0.4))
        if detail >= 3:
            D.path(poly([Q(-14, -12), Q(14, -12), Q(14, -6), Q(-14, -6)]), "#3B3375")
            for j in range(4):
                xa = -9 + j * 6
                D.path(poly([Q(xa - 1.2, -12), Q(xa + 1.2, -12), Q(xa + 1.2, -8), Q(xa - 1.2, -8)]), "#E6B83A")

    # plug: clear connector, body, cable boot (back to front)
    def draw_box(bx, cols, outline=True):
        if outline:
            D.path(poly(hull(bx["all"])), LINE, LINE, 2 * o)
        t, sd, en = bx["top"], bx["side"], bx["end"]
        D.path(poly(sd), D.grad(sd[0], sd[3], [(0, cols[1], 1), (1, cols[2], 1)]))
        D.path(poly(t), D.grad(t[0], t[2], [(0, cols[0], 1), (1, cols[1], 1)]))
        D.path(poly(en), D.grad(en[0], en[2], [(0, cols[2], 1), (1, cols[3], 1)]))
        if detail >= 1:
            D.path("M" + pt(t[3]) + "L" + pt(t[2]) + "L" + pt(t[1]),
                   stroke="#FFFFFF", width=max(0.5, o * 0.35), op=0.45)

    tip_cols = ("#F7FAFF", "#D5DEEE", "#AEB9D2", "#93A0BE")
    draw_box(pp["tip"], tip_cols)
    if detail >= 2:
        tp = pp["tip"]["top"]
        n_c = 4 if detail >= 3 else 2
        for j in range(n_c):
            fr = (j + 0.75) / (n_c + 0.5)
            a0 = add(tp[0], (tp[1][0] - tp[0][0], tp[1][1] - tp[0][1]), fr)
            b0 = add(tp[3], (tp[2][0] - tp[3][0], tp[2][1] - tp[3][1]), fr)
            m0 = add(a0, (b0[0] - a0[0], b0[1] - a0[1]), 0.05)
            m1 = add(a0, (b0[0] - a0[0], b0[1] - a0[1]), 0.55)
            D.path("M" + pt(m0) + "L" + pt(m1), stroke="#E9B52C", width=max(0.8, 2.6 * pp["scale"] * s), cap="butt")
    body_cols = ("#A193FF", "#6A57E8", "#4A37C2", "#35238F") if detail else ("#C2B8FF", "#8F7FFF", "#6E5CF0", "#5442D0")
    draw_box(pp["body"], body_cols)
    if "boot" in pp:
        draw_box(pp["boot"], ("#8E7EFA", "#5B48D6", "#3F2EAE", "#30208A"))

    # spark, black outline
    if n in PIXEL_SPARK:
        rows = PIXEL_SPARK[n]
        on = {(x, y) for y, row in enumerate(rows) for x, ch in enumerate(row) if ch == "#"}
        ox, oy = n - len(rows[0]) - 1, 1
        rim = {(x + dx, y + dy) for x, y in on for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1))} - on
        for cells, col in ((rim, "#000000"), (on, "#FFD21F")):
            D.body.append("".join(f'<rect x="{x + ox}" y="{y + oy}" width="1" height="1" fill="{col}"/>' for x, y in sorted(cells)))
        return D.text()
    so = o if n > 24 else 0.6  # under 32 px a full outline would swallow the spark
    D.path(poly(spark), "#000000", "#000000", 2 * so)
    sp_fill = D.grad(spark[0], spark[3], [(0, "#FFF27A", 1), (0.55, "#FFD21F", 1), (1, "#FFA90A", 1)])
    D.path(poly(spark), sp_fill)
    return D.text()


def write_all():
    out = {}
    for n in SIZES:
        name = "gapbox.svg" if n == 256 else f"gapbox-{n}.svg"
        out[name] = draw(n)
    out["gapbox-mark.svg"] = out["gapbox-mark-dark.svg"] = out["gapbox.svg"]
    for name, text in out.items():
        (HERE / name).write_text(text, encoding="utf-8")
    return sorted(out)


if __name__ == "__main__":
    print("wrote", ", ".join(write_all()))
