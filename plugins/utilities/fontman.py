# Copyright 2026 - Solely by BrotherBoard
# Feel free to use this anywhere
# Bug? Feedback? Discord >> @BrotherBoard

"""
FontMan v2.0.0 - Font Manager

Adds a Font Manager button in the settings menu. Change the game's font to any
TTF from GitHub. Load a source (cached on disk, re-pull anytime), pick a font,
apply and the game reloads the font live. Reset makes the game restore its own original font files.
Built-in sources are fixed, but you can add your own (owner/repo[/path][@ref]).
Needs BombSquad 1.8 (asset packages). Fonts are generated on the fly from the TTF,
in the texture format your platform's game loads: BC7 on desktop, ASTC on mobile,
RGBA8 where the game falls back. Every format is a KTX2 blob, the only container
the game reads for asset packages.

Optional "Live preview" (View group in the toolbar): renders the font with the
game's real glyph metrics and animates a few sample lines, with the baseline and
advance widths marked in blue. It downloads and renders the font, so it is off
by default.
"""

from hashlib import sha256
from tempfile import mkstemp
from threading import Thread
from urllib.parse import quote
from struct import pack, unpack
from dataclasses import replace
from traceback import format_exc
from math import ceil, floor, sqrt
from urllib.error import HTTPError
from json import dumps, load, loads
from babase import Plugin, UIScale, app
from time import localtime, strftime, time
from urllib.request import Request, urlopen
from re import fullmatch, match, search, sub
from os import fdopen, listdir, makedirs, remove, replace as mv
from os.path import basename, dirname, getsize, isfile, join, splitext
from bauiv1 import _commonassets as _CMA, _uiv1assets as _UIA, _classicassets as _CLA
from _babase import bundled_asset_manifest_text as bam, bundled_cas_blob_bytes, bundled_cas_blob_size, preferred_texture_profile
from bauiv1 import (
    MainWindow,
    BasicMainWindowState,
    SpecialChar,
    CallPartial,
    textwidget as tw,
    apptimer as teck,
    AppTimer as tuck,
    imagewidget as iw,
    scrollwidget as sw,
    buttonwidget as buw,
    screenmessage as SM,
    containerwidget as cw,
    get_string_width as gsw,
    get_special_widget as zw,
    get_virtual_screen_size as res,
)

try:
    from _babase import reload_changed_media
except ImportError:
    reload_changed_media = None
try:
    from _babase import reload_media
except ImportError:
    reload_media = None
try:
    from babase._asset_packages import builtin_asset_package_apvernums
except ImportError:
    builtin_asset_package_apvernums = None

__version__ = '2.0.0'

plugman = dict(
    plugin_name="fontman",
    description="Change the game's font to any TTF from GitHub. Add your own sources, reset anytime.",
    external_url="https://BroBordd.github.io/byBordd",
    authors=[
        {
            "name": "BrotherBoard",
            "email": "brobordd@gmail.com",
            "discord": "BrotherBoard",
            "github": "BroBordd"
        },
    ],
    version=__version__,
    min_engine_build=23058,
)


class TTF:
    def __init__(s, data):
        s.d = data
        if data[:4] not in (b'\x00\x01\x00\x00', b'true'):
            raise ValueError('Not a TrueType (glyf) font; OTF/CFF not supported yet')
        n = unpack('>H', data[4:6])[0]
        s.t = {}
        for i in range(n):
            tag, _, off, ln = unpack('>4sIII', data[12 + 16 * i:28 + 16 * i])
            s.t[tag.decode('latin1')] = (off, ln)
        h = s.t['head'][0]
        s.upem = unpack('>H', data[h + 18:h + 20])[0]
        locfmt = unpack('>h', data[h + 50:h + 52])[0]
        m = s.t['maxp'][0]
        s.ng = unpack('>H', data[m + 4:m + 6])[0]
        lo = s.t['loca'][0]
        if locfmt == 0:
            s.loca = [2 * x for x in unpack('>%dH' % (s.ng + 1), data[lo:lo + 2 * (s.ng + 1)])]
        else:
            s.loca = list(unpack('>%dI' % (s.ng + 1), data[lo:lo + 4 * (s.ng + 1)]))
        s.cmap = s._cmap()

    def _cmap(s):
        d = s.d
        off = s.t['cmap'][0]
        n = unpack('>H', d[off + 2:off + 4])[0]
        subs = {}
        for i in range(n):
            pid, eid, so = unpack('>HHI', d[off + 4 + 8 * i:off + 12 + 8 * i])
            subs[(pid, eid)] = off + so
        best = None
        for k in ((3, 10), (0, 4), (0, 6), (3, 1), (0, 3), (0, 2), (0, 1), (0, 0)):
            if k in subs:
                best = subs[k]
                break
        if best is None:
            raise ValueError('No usable cmap')
        fmt = unpack('>H', d[best:best + 2])[0]
        m = {}
        if fmt == 4:
            sx2 = unpack('>H', d[best + 6:best + 8])[0]
            sc = sx2 // 2
            end = unpack('>%dH' % sc, d[best + 14:best + 14 + sx2])
            sta = unpack('>%dH' % sc, d[best + 16 + sx2:best + 16 + 2 * sx2])
            ido = unpack('>%dh' % sc, d[best + 16 + 2 * sx2:best + 16 + 3 * sx2])
            ro = best + 16 + 3 * sx2
            idr = unpack('>%dH' % sc, d[ro:ro + sx2])
            for i in range(sc):
                for c in range(sta[i], min(end[i], 0x4FF) + 1):
                    if idr[i] == 0:
                        g = (c + ido[i]) & 0xFFFF
                    else:
                        a = ro + 2 * i + idr[i] + 2 * (c - sta[i])
                        g = unpack('>H', d[a:a + 2])[0]
                        if g:
                            g = (g + ido[i]) & 0xFFFF
                    if g:
                        m[c] = g
        elif fmt == 12:
            ng = unpack('>I', d[best + 12:best + 16])[0]
            for i in range(ng):
                a, b, g0 = unpack('>III', d[best + 16 + 12 * i:best + 28 + 12 * i])
                for c in range(a, min(b, 0x4FF) + 1):
                    m[c] = g0 + c - a
        else:
            raise ValueError('cmap format %d unsupported' % fmt)
        return m

    def outline(s, gid, depth=0):
        if gid >= s.ng or depth > 6:
            return []
        a, b = s.loca[gid], s.loca[gid + 1]
        if a == b:
            return []
        d = s.d
        g = s.t['glyf'][0] + a
        nc = unpack('>h', d[g:g + 2])[0]
        p = g + 10
        if nc >= 0:
            ends = unpack('>%dH' % nc, d[p:p + 2 * nc])
            p += 2 * nc
            il = unpack('>H', d[p:p + 2])[0]
            p += 2 + il
            npts = ends[-1] + 1 if nc else 0
            fl = []
            while len(fl) < npts:
                f = d[p]
                p += 1
                fl.append(f)
                if f & 8:
                    r = d[p]
                    p += 1
                    fl.extend([f] * r)
            fl = fl[:npts]
            xs, v = [], 0
            for f in fl:
                if f & 2:
                    dx = d[p]
                    p += 1
                    v += dx if f & 16 else -dx
                elif not f & 16:
                    v += unpack('>h', d[p:p + 2])[0]
                    p += 2
                xs.append(v)
            ys, v = [], 0
            for f in fl:
                if f & 4:
                    dy = d[p]
                    p += 1
                    v += dy if f & 32 else -dy
                elif not f & 32:
                    v += unpack('>h', d[p:p + 2])[0]
                    p += 2
                ys.append(v)
            out, st = [], 0
            for e in ends:
                out.append([(xs[i], ys[i], fl[i] & 1) for i in range(st, e + 1)])
                st = e + 1
            return out
        out = []
        while True:
            f, gi = unpack('>HH', d[p:p + 4])
            p += 4
            if f & 1:
                a1, a2 = unpack('>hh', d[p:p + 4])
                p += 4
            else:
                a1, a2 = unpack('>bb', d[p:p + 2])
                p += 2
            if not f & 2:
                a1 = a2 = 0
            m = (1.0, 0.0, 0.0, 1.0)
            if f & 8:
                v = unpack('>h', d[p:p + 2])[0] / 16384.0
                m = (v, 0.0, 0.0, v)
                p += 2
            elif f & 0x40:
                x, y = unpack('>hh', d[p:p + 4])
                m = (x / 16384.0, 0.0, 0.0, y / 16384.0)
                p += 4
            elif f & 0x80:
                xx, yx, xy, yy = unpack('>hhhh', d[p:p + 8])
                m = (xx / 16384.0, yx / 16384.0, xy / 16384.0, yy / 16384.0)
                p += 8
            for c in s.outline(gi, depth + 1):
                out.append([(x * m[0] + y * m[2] + a1, x * m[1] + y * m[3] + a2, on)
                            for x, y, on in c])
            if not f & 0x20:
                break
        return out


def flatten(contour, scale):
    n = len(contour)
    if n < 2:
        return []
    if contour[0][2]:
        start, seq = contour[0][:2], contour[1:]
    elif contour[-1][2]:
        start, seq = contour[-1][:2], contour[:-1]
    else:
        start = ((contour[0][0] + contour[-1][0]) / 2, (contour[0][1] + contour[-1][1]) / 2)
        seq = contour
    out = [start]

    def quad(p0, c, p1):
        ln = (abs(c[0] - p0[0]) + abs(c[1] - p0[1]) + abs(p1[0] - c[0]) + abs(p1[1] - c[1])) * scale
        k = max(2, min(24, int(sqrt(ln) * 1.2) + 1))
        for i in range(1, k + 1):
            t = i / k
            u = 1 - t
            out.append((u * u * p0[0] + 2 * u * t * c[0] + t * t * p1[0],
                        u * u * p0[1] + 2 * u * t * c[1] + t * t * p1[1]))

    cur, ctrl = start, None
    for x, y, on in seq:
        if on:
            if ctrl is None:
                out.append((x, y))
            else:
                quad(cur, ctrl, (x, y))
                ctrl = None
            cur = (x, y)
        else:
            if ctrl is None:
                ctrl = (x, y)
            else:
                mid = ((ctrl[0] + x) / 2, (ctrl[1] + y) / 2)
                quad(cur, ctrl, mid)
                cur, ctrl = mid, (x, y)
    if ctrl is not None:
        quad(cur, ctrl, start)
    return out


def _line(a, w, h, x0, y0, x1, y1):
    if y0 == y1:
        return
    if y0 < y1:
        dr = 1.0
    else:
        dr = -1.0
        x0, y0, x1, y1 = x1, y1, x0, y0
    dxdy = (x1 - x0) / (y1 - y0)
    x = x0
    if y0 < 0:
        x -= y0 * dxdy
    for y in range(max(0, int(y0)), min(h, int(ceil(y1)))):
        ls = y * w
        dy = min(y + 1, y1) - max(y, y0)
        xn = x + dxdy * dy
        dd = dy * dr
        xa, xb = (x, xn) if x < xn else (xn, x)
        x0f = floor(xa)
        x0i = int(x0f)
        x1c = ceil(xb)
        x1i = int(x1c)
        if x1i <= x0i + 1:
            xm = 0.5 * (x + xn) - x0f
            a[ls + x0i] += dd - dd * xm
            a[ls + x0i + 1] += dd * xm
        else:
            sl = 1.0 / (xb - xa)
            xf = xa - x0f
            a0 = 0.5 * sl * (1 - xf) * (1 - xf)
            xf1 = xb - x1c + 1
            am = 0.5 * sl * xf1 * xf1
            a[ls + x0i] += dd * a0
            if x1i == x0i + 2:
                a[ls + x0i + 1] += dd * (1 - a0 - am)
            else:
                a1 = sl * (1.5 - xf)
                a[ls + x0i + 1] += dd * (a1 - a0)
                for xi in range(x0i + 2, x1i - 1):
                    a[ls + xi] += dd * sl
                a2 = a1 + (x1i - x0i - 3) * sl
                a[ls + x1i - 1] += dd * (1 - a2 - am)
            a[ls + x1i] += dd * am
        x = xn


def rasterize(polys):
    xs = [p[0] for pl in polys for p in pl]
    ys = [p[1] for pl in polys for p in pl]
    if not xs:
        return None
    ox, oy = int(floor(min(xs))) - 1, int(floor(min(ys))) - 1
    w = int(ceil(max(xs))) + 2 - ox
    h = int(ceil(max(ys))) + 2 - oy
    if w <= 0 or h <= 0 or w * h > 4_000_000:
        return None
    acc = [0.0] * (w * h + 2)
    for pl in polys:
        n = len(pl)
        for i in range(n):
            p, q = pl[i], pl[(i + 1) % n]
            _line(acc, w, h, p[0] - ox, p[1] - oy, q[0] - ox, q[1] - oy)
    out = bytearray(w * h)
    for y in range(h):
        s = 0.0
        b = y * w
        for x in range(w):
            s += acc[b + x]
            v = abs(s)
            out[b + x] = 255 if v >= 1 else int(v * 255 + 0.5)
    return ox, oy, w, h, bytes(out)


class Metrics:
    START = [0, 258, 416, 546, 698, 981, 1138, 1276]

    def __init__(s, pages):
        s.pages = pages

    def glyphs(s, page):
        st = s.START[page]
        return [(st + i, g) for i, g in enumerate(s.pages[page])]


PAD_EM = 0.097

CAP_EM = 0.579

LIM_EM = 0.02


def fit_params(font):
    g = font.cmap.get(ord('H'))
    top = None
    if g:
        pts = [p[1] for c in font.outline(g) for p in c]
        if pts:
            top = max(pts) - min(pts)
    if not top:
        top = 0.7 * font.upem
    return CAP_EM / top


def _split0(pl):
    out = []
    n = len(pl)
    for i in range(n):
        p, q = pl[i], pl[(i + 1) % n]
        out.append(p)
        if (p[1] < 0 < q[1]) or (p[1] > 0 > q[1]):
            t = p[1] / (p[1] - q[1])
            out.append((p[0] + (q[0] - p[0]) * t, 0.0))
    return out


def render_page(font, metrics, page, S=1024, k=None, pad=PAD_EM, stats=None, tick=None):
    W, H = S if isinstance(S, tuple) else (S, S)
    k = k or fit_params(font)
    A = bytearray(W * H)
    if stats is None:
        stats = {}
    gl = metrics.glyphs(page)
    for gi, (cp, (ox, oy, adv, xs_, ys_, u0, v0, u1, v1)) in enumerate(gl):
        if tick:
            tick(gi / len(gl))
        if xs_ <= 0 or ys_ <= 0 or cp <= 32:
            continue
        gid = font.cmap.get(cp)
        if not gid:
            stats.setdefault('missing', []).append(cp)
            continue
        cont = font.outline(gid)
        if not cont:
            continue
        left, right = u0 * W, u1 * W
        top, bot = v1 * H, v0 * H
        sx = (right - left) / xs_
        sy = (bot - top) / ys_
        polys = [flatten(c, k * max(sx, sy)) for c in cont]
        polys = [_split0(p) for p in polys if len(p) > 2]
        if not polys:
            continue
        allp = [p for pl in polys for p in pl]
        bx0 = min(p[0] for p in allp) * k
        bx1 = max(p[0] for p in allp) * k
        by0 = min(p[1] for p in allp) * k
        by1 = max(p[1] for p in allp) * k
        availw = xs_ - 2 * pad
        fx = min(1.0, availw / (bx1 - bx0)) if bx1 > bx0 else 1.0
        ytop = oy + ys_ - LIM_EM
        ybot = oy + LIM_EM
        fy = ytop / by1 if (by1 > ytop and by1 > 0) else 1.0
        cn = ybot / by0 if (by0 < ybot and by0 < 0 and ybot < 0) else 1.0
        cn = max(cn, 0.1)
        if fx < 0.999:
            stats.setdefault('squeezed', []).append(cp)
        if cn < 1.0:
            stats.setdefault('desc_squashed', []).append(cp)
        cx = ox + xs_ / 2.0
        ink_c = (bx0 + bx1) / 2.0 * fx
        px = []
        for pl in polys:
            q = []
            for x, y in pl:
                ye = y * k
                ye = ye * cn if ye < 0 else ye * fy
                q.append((left + ((x * k * fx - ink_c + cx) - ox) * sx,
                          top + ((oy + ys_) - ye) * sy))
            px.append(q)
        r = rasterize(px)
        if not r:
            continue
        rx, ry, rw, rh, data = r
        x_lo = max(rx, int(floor(left)), 0)
        x_hi = min(rx + rw, int(ceil(right)), W)
        y_lo = max(ry, int(floor(top)), 0)
        y_hi = min(ry + rh, int(ceil(bot)), H)
        for y in range(y_lo, y_hi):
            so = (y - ry) * rw - rx
            do = y * W
            for x in range(x_lo, x_hi):
                v = data[so + x]
                if v > A[do + x]:
                    A[do + x] = v
    return A


def _mips(alpha, W, H, nlevels=None):
    out = [bytes(alpha)]
    cur = bytes(alpha)
    w, h = W, H
    while (w > 1 or h > 1) and (nlevels is None or len(out) < nlevels):
        nw, nh = max(1, w // 2), max(1, h // 2)
        nxt = bytearray(nw * nh)
        for y in range(nh):
            y0, y1 = min(2 * y, h - 1), min(2 * y + 1, h - 1)
            r0 = cur[y0 * w:(y0 + 1) * w]
            r1 = cur[y1 * w:(y1 + 1) * w]
            if w > 1:
                nxt[y * nw:(y + 1) * nw] = bytes(
                    (a + b + c + d + 2) >> 2
                    for a, b, c, d in zip(r0[0::2], r0[1::2], r1[0::2], r1[1::2]))[:nw]
            else:
                nxt[y] = (r0[0] + r1[0] + 1) >> 1
        cur = bytes(nxt)
        out.append(cur)
        w, h = nw, nh
    return out


def _rgba(alpha):
    n = len(alpha)
    o = bytearray(n * 4)
    o[0::4] = b'\xff' * n
    o[1::4] = b'\xff' * n
    o[2::4] = b'\xff' * n
    o[3::4] = alpha
    return bytes(o)


def _dfd(premult=False):
    sm = []
    for ch, bit in ((0, 0), (1, 8), (2, 16), (15, 24)):
        lin = 0x10 if ch == 15 else 0
        sm.append(pack('<HBBIII', bit, 7, ch | lin, 0, 0, 255))
    w2 = 1 | (1 << 8) | (2 << 16) | ((1 if premult else 0) << 24)
    body = pack('<IIIIII', 0, 2 | (88 << 16), w2, 0, 4, 0) + b''.join(sm)
    return pack('<I', 4 + len(body)) + body


def _pack_ktx2(levels, W, H, vk, dfd, pad_to=None):
    nl = len(levels)
    off = 12 + 68 + 24 * nl + len(dfd)
    dfd_off = 12 + 68 + 24 * nl
    off = (off + 3) & ~3
    offs = []
    for lv in reversed(levels):
        offs.append(off)
        off += (len(lv) + 3) & ~3
    offs = offs[::-1]
    hdr = pack('<IIIIIIIIIIIIIQQ', vk, 1, W, H, 0, 0, 1, nl, 0,
               dfd_off, len(dfd), 0, 0, 0, 0)
    idx = b''.join(pack('<QQQ', offs[i], len(levels[i]), len(levels[i]))
                   for i in range(nl))
    buf = bytearray(b'\xabKTX 20\xbb\r\n\x1a\n' + hdr + idx + dfd)
    for i in reversed(range(nl)):
        buf.extend(b'\0' * (offs[i] - len(buf)))
        buf.extend(levels[i])
    if pad_to is not None:
        if len(buf) > pad_to:
            raise ValueError('ktx2 %d bytes > pad_to %d' % (len(buf), pad_to))
        buf.extend(b'\0' * (pad_to - len(buf)))
    return bytes(buf)


def write_ktx2(alpha, S, premult=False, pad_to=None, nlevels=None):
    W, H = S if isinstance(S, tuple) else (S, S)
    levels = [_rgba(m) for m in _mips(alpha, W, H, nlevels)]
    return _pack_ktx2(levels, W, H, 43, _dfd(premult), pad_to)


ASTC_VK = {158: (4, 4), 160: (5, 4), 162: (5, 5), 164: (6, 5), 166: (6, 6),
           168: (8, 5), 170: (8, 6), 172: (8, 8), 174: (10, 5), 176: (10, 6),
           178: (10, 8), 180: (10, 10), 182: (12, 10), 184: (12, 12)}

_ASTC_LEVELS = [2, 3, 4, 5, 6, 8, 10, 12, 16, 20, 24, 32]

_BM = None


def _bm_decode(bm):
    if (bm & 0x1FF) == 0x1FC:
        return None
    base = (bm >> 4) & 1
    hbit = (bm >> 9) & 1
    dual = (bm >> 10) & 1
    a = (bm >> 5) & 3
    if bm & 3:
        base |= (bm & 3) << 1
        b = (bm >> 7) & 3
        c = (bm >> 2) & 3
        if c == 0:
            x, y = b + 4, a + 2
        elif c == 1:
            x, y = b + 8, a + 2
        elif c == 2:
            x, y = a + 2, b + 8
        else:
            b &= 1
            if bm & 0x100:
                x, y = b + 2, a + 2
            else:
                x, y = a + 2, b + 6
    else:
        base |= ((bm >> 2) & 3) << 1
        if ((bm >> 2) & 3) == 0:
            return None
        b = (bm >> 9) & 3
        c = (bm >> 7) & 3
        if c == 0:
            x, y = 12, a + 2
        elif c == 1:
            x, y = a + 2, 12
        elif c == 2:
            x, y = a + 6, b + 6
            dual = 0
            hbit = 0
        else:
            x, y = (6, 10) if (bm & 0x100) else (10, 6)
    q = (base - 2) + 6 * hbit
    if q < 0 or q > 11:
        return None
    return x, y, dual, q


def _find_bm(bw, bh, wbits):
    global _BM
    if _BM is None:
        _BM = {}
        for bm in range(2048):
            r = _bm_decode(bm)
            if r and not r[2]:
                _BM.setdefault((r[0], r[1], r[3]), bm)
    return _BM.get((bw, bh, _ASTC_LEVELS.index(1 << wbits)))


def astc_wbits(bw, bh):
    n = bw * bh
    for b in (4, 3, 2, 1):
        if 24 <= n * b <= 79 and _find_bm(bw, bh, b) is not None:
            return b
    return None


def astc_encode_level(data, w, h, bw, bh, wbits):
    bm = _find_bm(bw, bh, wbits)
    n = bw * bh
    nb = n * wbits
    l1 = (1 << wbits) - 1
    rev = [int(format(i, '0%db' % wbits)[::-1], 2) for i in range(1 << wbits)]
    shifts = [nb - wbits * (i + 1) for i in range(n)]
    head = bm | (4 << 13)
    top = 128 - nb
    consts = {}

    def const_blk(v):
        b = consts.get(v)
        if b is None:
            b = (head | ((255 | (255 << 8) | (v << 16) | (v << 24)) << 17)).to_bytes(16, 'little')
            consts[v] = b
        return b

    nbx, nby = -(-w // bw), -(-h // bh)
    out = bytearray()
    zero = const_blk(0)
    for by in range(nby):
        rows = []
        for j in range(bh):
            y = min(by * bh + j, h - 1)
            rows.append(data[y * w:(y + 1) * w])
        if max(map(max, rows)) == 0:
            out += zero * nbx
            continue
        for bx in range(nbx):
            x0 = bx * bw
            x1 = x0 + bw
            if x1 <= w:
                vals = b''.join([r[x0:x1] for r in rows])
            else:
                vals = b''.join([r[x0:] + r[-1:] * (x1 - w) for r in rows])
            lo, hi = min(vals), max(vals)
            if lo == hi:
                out += const_blk(lo)
                continue
            span = hi - lo
            v = 0
            for px_, sh in zip(vals, shifts):
                v |= rev[((px_ - lo) * l1 * 2 + span) // (2 * span)] << sh
            blk = head | ((255 | (255 << 8) | (lo << 16) | (hi << 24)) << 17) | (v << top)
            out += blk.to_bytes(16, 'little')
    return bytes(out)


def _dfd_astc(bw, bh):
    sample = pack('<HBBIII', 0, 127, 0, 0, 0, 0xFFFFFFFF)
    body = pack('<IIIIII', 0, 2 | (40 << 16), 162 | (1 << 8) | (2 << 16),
                (bw - 1) | ((bh - 1) << 8), 16, 0) + sample
    return pack('<I', 4 + len(body)) + body


def astc_size(W, H, vk, nlevels):
    bw, bh = ASTC_VK[vk]
    t, w, h = 0, W, H
    for i in range(nlevels):
        t += -(-w // bw) * -(-h // bh) * 16
        w, h = max(1, w // 2), max(1, h // 2)
    return 12 + 68 + 24 * nlevels + 44 + t


def write_ktx2_astc(alpha, S, vk, nlevels=None, pad_to=None):
    W, H = S if isinstance(S, tuple) else (S, S)
    bw, bh = ASTC_VK[vk]
    wb = astc_wbits(bw, bh)
    if wb is None:
        raise ValueError('ASTC %dx%d not supported' % (bw, bh))
    mips = _mips(alpha, W, H, nlevels)
    levels, w, h = [], W, H
    for m in mips:
        levels.append(astc_encode_level(m, w, h, bw, bh, wb))
        w, h = max(1, w // 2), max(1, h // 2)
    return _pack_ktx2(levels, W, H, vk, _dfd_astc(bw, bh), pad_to)


BC7 = 146
MOB = ('android', 'ios')
WT = [0, 4, 9, 13, 17, 21, 26, 30, 34, 38, 43, 47, 51, 55, 60, 64]
NR = [min(range(16), key=lambda i: abs(WT[i] - w)) for w in range(65)]
CL = sum(127 << 7 + 7 * i for i in range(6))
B7C = {}
def plat(): return str(getattr(app.env, 'platform', 'unknown'))
def pvk(i): return i[0] if i else BC7 if tprof() == 'desktop_v1' and plat() not in MOB else 43


def tprof():
    try:
        return preferred_texture_profile()
    except Exception:
        return 'fallback_v1'


def b7p(a, b, x):
    if x[0] > 7:
        a, b, x = b, a, [15 - i for i in x]
    v = 64 | CL | a >> 1 << 49 | b >> 1 << 56 | (a & 1) << 63 | (b & 1) << 64 | x[0] << 65
    for i, q in enumerate(x[1:]):
        v |= q << 68 + 4 * i
    return v.to_bytes(16, 'little')


def b7k(v):
    if v not in B7C:
        B7C[v] = b7p(v & ~1, v | 1, [15 if v & 1 else 0] * 16)
    return B7C[v]


def b7b(v):
    lo, hi = min(v), max(v)
    if lo == hi:
        return b7k(lo)
    a, b = lo & ~1, hi | 1
    d = b - a
    return b7p(a, b, [NR[min(64, ((q - a) * 64 + d // 2) // d)] for q in v])


def bc7_encode_level(data, w, h):
    nx = -(-w // 4)
    out = bytearray()
    for by in range(-(-h // 4)):
        rows = [data[y * w:y * w + w] for y in (min(by * 4 + j, h - 1) for j in range(4))]
        if not max(map(max, rows)):
            out += b7k(0) * nx
            continue
        for bx in range(nx):
            x = bx * 4
            out += b7b(b''.join([r[x:x + 4] + r[-1:] * max(0, x + 4 - w) for r in rows]))
    return bytes(out)


def dfd7():
    b = pack('<IIIIII', 0, 2 | 40 << 16, 134 | 1 << 8 | 2 << 16, 3 | 3 <<
             8, 16, 0) + pack('<HBBIII', 0, 127, 0, 0, 0, 0xFFFFFFFF)
    return pack('<I', 4 + len(b)) + b


def bc7_size(W, H, n):
    t = 0
    for i in range(n):
        t += -(-max(1, W >> i) // 4) * -(-max(1, H >> i) // 4) * 16
    return 12 + 68 + 24 * n + 44 + t


def write_ktx2_bc7(alpha, S, nlevels=None, pad_to=None):
    W, H = S if isinstance(S, tuple) else (S, S)
    lv = [bc7_encode_level(m, max(1, W >> i), max(1, H >> i))
          for i, m in enumerate(_mips(alpha, W, H, nlevels))]
    return _pack_ktx2(lv, W, H, BC7, dfd7(), pad_to)


def ktx2_info(blob):
    if len(blob) < 80 or blob[:12] != b'\xabKTX 20\xbb\r\n\x1a\n':
        return None
    vk, ts, w, h, dpt, lay, face, nl = unpack('<IIIIIIII', blob[12:44])
    return vk, w, h, nl


def ktx2_size(S):
    lv, w = [], S
    while True:
        lv.append(w * w * 4)
        if w == 1:
            break
        w //= 2
    off = (12 + 68 + 24 * len(lv) + 92 + 3) & ~3
    return off + sum((x + 3) & ~3 for x in lv)


_METRICS = '''
-0.0457489677 -0.0959838703 0.751953125 0.131999999 0.143000007 0.00499999989 0.0182399992 0.0172400009 0.00499999989
-0.0457489677 -0.0959838703 0.217529297 0.131999999 0.143000007 0.00499999989 0.0182399992 0.0172400009 0.00499999989
-0.0457489677 -0.0959838703 0.249755859 0.131999999 0.143000007 0.00499999989 0.0182399992 0.0172400009 0.00499999989
-0.0457489677 -0.0959838703 0.249755859 0.131999999 0.143000007 0.00499999989 0.0182399992 0.0172400009 0.00499999989
-0.0457489677 -0.0959838703 0.249755859 0.131999999 0.143000007 0.00499999989 0.0182399992 0.0172400009 0.00499999989
-0.0457489677 -0.0959838703 0.249755859 0.131999999 0.143000007 0.00499999989 0.0182399992 0.0172400009 0.00499999989
-0.0457489677 -0.0959838703 0.249755859 0.131999999 0.143000007 0.00499999989 0.0182399992 0.0172400009 0.00499999989
-0.0457489677 -0.0959838703 0.249755859 0.131999999 0.143000007 0.00499999989 0.0182399992 0.0172400009 0.00499999989
-0.0457489677 -0.0959838703 0 0.131999999 0.143000007 0.00499999989 0.0182399992 0.0172400009 0.00499999989
-0.0457489677 -0.0959838703 0.217529297 0.131999999 0.143000007 0.00499999989 0.0182399992 0.0172400009 0.00499999989
-0.0457489677 -0.0959838703 0.217529297 0.131999999 0.143000007 0.00499999989 0.0182399992 0.0172400009 0.00499999989
-0.0457489677 -0.0959838703 0.249755859 0.131999999 0.143000007 0.00499999989 0.0182399992 0.0172400009 0.00499999989
-0.0457489677 -0.0959838703 0.249755859 0.131999999 0.143000007 0.00499999989 0.0182399992 0.0172400009 0.00499999989
-0.0457489677 -0.0959838703 0.217529297 0.131999999 0.143000007 0.00499999989 0.0182399992 0.0172400009 0.00499999989
-0.0457489677 -0.0959838703 0.249755859 0.131999999 0.143000007 0.00499999989 0.0182399992 0.0172400009 0.00499999989
-0.0457489677 -0.0959838703 0.249755859 0.131999999 0.143000007 0.00499999989 0.0182399992 0.0172400009 0.00499999989
-0.0457489677 -0.0959838703 0.249755859 0.131999999 0.143000007 0.00499999989 0.0182399992 0.0172400009 0.00499999989
-0.0457489677 -0.0959838703 0.249755859 0.131999999 0.143000007 0.00499999989 0.0182399992 0.0172400009 0.00499999989
-0.0457489677 -0.0959838703 0.249755859 0.131999999 0.143000007 0.00499999989 0.0182399992 0.0172400009 0.00499999989
-0.0457489677 -0.0959838703 0.249755859 0.131999999 0.143000007 0.00499999989 0.0182399992 0.0172400009 0.00499999989
-0.0457489677 -0.0959838703 0.249755859 0.131999999 0.143000007 0.00499999989 0.0182399992 0.0172400009 0.00499999989
-0.0457489677 -0.0959838703 0.249755859 0.131999999 0.143000007 0.00499999989 0.0182399992 0.0172400009 0.00499999989
-0.0457489677 -0.0959838703 0.249755859 0.131999999 0.143000007 0.00499999989 0.0182399992 0.0172400009 0.00499999989
-0.0457489677 -0.0959838703 0.249755859 0.131999999 0.143000007 0.00499999989 0.0182399992 0.0172400009 0.00499999989
-0.0457489677 -0.0959838703 0.249755859 0.131999999 0.143000007 0.00499999989 0.0182399992 0.0172400009 0.00499999989
-0.0457489677 -0.0959838703 0.249755859 0.131999999 0.143000007 0.00499999989 0.0182399992 0.0172400009 0.00499999989
-0.0457489677 -0.0959838703 0.249755859 0.131999999 0.143000007 0.00499999989 0.0182399992 0.0172400009 0.00499999989
-0.0457489677 -0.0959838703 0.249755859 0.131999999 0.143000007 0.00499999989 0.0182399992 0.0172400009 0.00499999989
-0.0457489677 -0.0959838703 0.249755859 0.131999999 0.143000007 0.00499999989 0.0182399992 0.0172400009 0.00499999989
-0.0457489677 -0.0959838703 0 0.131999999 0.143000007 0.00499999989 0.0182399992 0.0172400009 0.00499999989
-0.0457489677 -0.0959838703 0.249755859 0.131999999 0.143000007 0.00499999989 0.0182399992 0.0172400009 0.00499999989
-0.0457489677 -0.0959838703 0.249755859 0.131999999 0.143000007 0.00499999989 0.0182399992 0.0172400009 0.00499999989
-0.0457489677 -0.0959838703 0.217529297 0.131999999 0.143000007 0.00499999989 0.0182399992 0.0172400009 0.00499999989
-0.00815131143 -0.106726065 0.244384766 0.303874999 0.782160163 0.00499999989 0.0970999971 0.0326300003 0.0260000005
-0.0269501396 0.304162621 0.249755859 0.349529296 0.382013679 0.0413799994 0.0607200004 0.0731500015 0.0260000005
-0.0215790458 -0.0959838703 0.464599609 0.553630888 0.755304694 0.0413799994 0.137140006 0.0917100012 0.0684799999
-0.0296356864 -0.141638175 0.435058594 0.540203154 0.849298835 0.0413799994 0.222100005 0.0904899985 0.144889995
-0.0108368583 -0.106726065 0.596191406 0.66373831 0.79290235 0.10046 0.140560001 0.160799995 0.0684799999
-0.00815131143 -0.106726065 0.719726562 0.779216826 0.79290235 0.169550002 0.140560001 0.240390003 0.0684799999
-9.46707441e-05 0.304162621 0.166503906 0.209880859 0.382013679 0.00499999989 0.139579996 0.0240800008 0.104850002
0.0106475167 -0.106726065 0.346435547 0.368328124 0.79290235 0.0413799994 0.301939994 0.0748599991 0.229849994
0.0106475167 -0.106726065 0.346435547 0.368328124 0.79290235 0.0413799994 0.381770015 0.0748599991 0.309689999
0.0509307198 0.263879418 0.486083984 0.430095702 0.427667975 0.0413799994 0.42840001 0.0804800019 0.389519989
-0.00815131143 -0.0691284016 0.435058594 0.494548827 0.5780586 0.0413799994 0.488700002 0.0863400027 0.436150014
-0.0269501396 -0.144323722 0.217529297 0.317302734 0.35515821 0.0819000006 0.0582799986 0.110749997 0.0260000005
-0.0457489677 0.0920044109 0.187988281 0.322673827 0.242365241 0.119499996 0.0480300002 0.148839995 0.0260000005
-0.0215790458 -0.106726065 0.217529297 0.303874999 0.31218946 0.00499999989 0.175709993 0.0326300003 0.147330001
-0.0108368583 -0.106726065 0.397460938 0.462322265 0.79290235 0.0413799994 0.568539977 0.0834100023 0.496459991
-0.0215790458 -0.106726065 0.435058594 0.521404326 0.776789069 0.0413799994 0.646910012 0.0887800008 0.576290011
0.0589873604 -0.106726065 0.435058594 0.322673827 0.776789069 0.0413799994 0.725279987 0.0707100034 0.654659986
-0.0108368583 -0.106726065 0.435058594 0.502605498 0.776789069 0.0413799994 0.803640008 0.0870700032 0.733030021
-0.0108368583 -0.106726065 0.435058594 0.502605498 0.766046882 0.0413799994 0.881039977 0.0870700032 0.811399996
-0.0296356864 -0.106726065 0.435058594 0.542888701 0.766046882 0.0413799994 0.958429992 0.0907299966 0.888790011
-0.0108368583 -0.106726065 0.435058594 0.499919921 0.766046882 0.249139994 0.138119996 0.294589996 0.0684799999
-0.0215790458 -0.106726065 0.435058594 0.521404326 0.776789069 0.303339988 0.139090002 0.350739986 0.0684799999
-9.46707441e-05 -0.106726065 0.435058594 0.481121093 0.766046882 0.359490007 0.138119996 0.403230011 0.0684799999
-0.0269501396 -0.106726065 0.435058594 0.53483206 0.776789069 0.411980003 0.139090002 0.460599989 0.0684799999
-0.0215790458 -0.106726065 0.435058594 0.521404326 0.776789069 0.469359994 0.139090002 0.516759992 0.0684799999
-0.0215790458 -0.106726065 0.217529297 0.303874999 0.647882819 0.00499999989 0.242369995 0.0326300003 0.183469996
-0.0269501396 -0.147009268 0.217529297 0.317302734 0.688166022 0.525510013 0.131040007 0.554350019 0.0684799999
-0.00546576455 -0.0798705891 0.435058594 0.491863281 0.607599616 0.563109994 0.123709999 0.607819974 0.0684799999
-0.00815131143 0.024865739 0.435058594 0.494548827 0.39812696 0.616569996 0.104670003 0.661530018 0.0684799999
-0.00546576455 -0.0798705891 0.435058594 0.491863281 0.607599616 0.67027998 0.123709999 0.714999974 0.0684799999
-0.00815131143 -0.106726065 0.359863281 0.419353515 0.79290235 0.723749995 0.140560001 0.761870027 0.0684799999
-0.0108368583 -0.216833487 0.655273438 0.725505888 0.795587897 0.10046 0.220640004 0.166409999 0.148310006
-0.0215790458 -0.0959838703 0.523681641 0.610027373 0.782160163 0.770630002 0.139579996 0.826080024 0.0684799999
-0.00815131143 -0.0959838703 0.496826172 0.56974417 0.771417975 0.834829986 0.138610005 0.886629999 0.0684799999
-0.0269501396 -0.106726065 0.486083984 0.575115263 0.79290235 0.89538002 0.140560001 0.947660029 0.0684799999
-0.00815131143 -0.0959838703 0.504882812 0.583171904 0.771417975 0.10046 0.298519999 0.153469995 0.228389993
-0.00815131143 -0.0959838703 0.448486328 0.540203154 0.771417975 0.10046 0.376399994 0.149570003 0.306270003
-0.00815131143 -0.0959838703 0.410888672 0.532146513 0.771417975 0.10046 0.454279989 0.148839995 0.384149998
-0.0269501396 -0.106726065 0.496826172 0.588542998 0.79290235 0.10046 0.53411001 0.153960004 0.462029994
-0.00815131143 -0.0959838703 0.534423828 0.593914092 0.771417975 0.10046 0.611989975 0.154449999 0.541869998
-9.46707441e-05 -0.0959838703 0.247070312 0.298503906 0.771417975 0.00499999989 0.320250005 0.0321400017 0.250120014
-0.0484345146 -0.106726065 0.30078125 0.400554687 0.782160163 0.956420004 0.139579996 0.992829978 0.0684799999
-0.00815131143 -0.0959838703 0.491455078 0.564373076 0.771417975 0.10046 0.68987 0.151769996 0.619750023
-0.00815131143 -0.0959838703 0.413574219 0.505291045 0.771417975 0.10046 0.767759979 0.146390006 0.697629988
-0.00815131143 -0.0959838703 0.652587891 0.712078154 0.771417975 0.10046 0.845640004 0.165189996 0.775510013
-0.00815131143 -0.0959838703 0.534423828 0.593914092 0.771417975 0.10046 0.923520029 0.154449999 0.853389978
-0.0269501396 -0.106726065 0.534423828 0.634197295 0.79290235 0.175170004 0.220390007 0.232820004 0.148310006
-0.00815131143 -0.0959838703 0.469970703 0.567058623 0.771417975 0.241569996 0.218439996 0.293119997 0.148310006
-0.00815131143 -0.12821044 0.542480469 0.615398467 0.814386725 0.175170004 0.302179992 0.231110007 0.228139997
-0.00815131143 -0.0959838703 0.499511719 0.583171904 0.771417975 0.301880002 0.218439996 0.354889989 0.148310006
-0.0188934989 -0.106726065 0.486083984 0.56974417 0.79290235 0.36364001 0.220390007 0.415439993 0.148310006
-0.0457489677 -0.0986694172 0.469970703 0.607341826 0.78484571 0.424190015 0.219659999 0.479400009 0.148310006
-0.0215790458 -0.106726065 0.504882812 0.591228545 0.782160163 0.488150001 0.219420001 0.541899979 0.148310006
-0.0350067802 -0.114782706 0.483398438 0.596599638 0.790216804 0.550650001 0.220149994 0.604889989 0.148310006
-0.0350067802 -0.114782706 0.639160156 0.752361357 0.790216804 0.61364001 0.220149994 0.682039976 0.148310006
-0.0269501396 -0.0959838703 0.478027344 0.575115263 0.771417975 0.690789998 0.218439996 0.743070006 0.148310006
-0.0350067802 -0.0959838703 0.483398438 0.596599638 0.771417975 0.751829982 0.218439996 0.806060016 0.148310006
-0.0350067802 -0.0959838703 0.467285156 0.57780081 0.771417975 0.814809978 0.218439996 0.867340028 0.148310006
0.0106475167 -0.0959838703 0.30078125 0.341472656 0.782160163 0.87608999 0.219420001 0.907140017 0.148310006
-0.0376923271 -0.133581534 0.271240234 0.392498046 0.825128913 0.175170004 0.384939998 0.21085 0.309929997
-0.00815131143 -0.0959838703 0.30078125 0.341472656 0.782160163 0.915889978 0.219420001 0.946929991 0.148310006
-0.0135224052 0.175256357 0.440429688 0.510662138 0.481378913 0.10046 0.975030005 0.146880001 0.931270003
-0.0645477921 -0.243688941 0.375976562 0.548259795 0.2343086 0.157590002 0.0472999997 0.207430005 0.0260000005
-0.00815131143 0.419641137 0.290039062 0.298503906 0.304132819 0.00499999989 0.355650008 0.0321400017 0.328000009
-0.0215790458 -0.0959838703 0.392089844 0.467693359 0.637140632 0.175170004 0.450619996 0.217680007 0.392699987
-0.0108368583 -0.0959838703 0.402832031 0.486492187 0.787531257 0.175170004 0.529959977 0.219390005 0.45837
-0.0296356864 -0.106726065 0.367919922 0.462322265 0.647882819 0.175170004 0.59661001 0.217199996 0.537710011
-0.0296356864 -0.0959838703 0.408203125 0.491863281 0.78484571 0.175170004 0.675710022 0.21988 0.604369998
-0.0296356864 -0.106726065 0.394775391 0.489177734 0.647882819 0.175170004 0.742370009 0.219640002 0.683470011
-0.0403778739 -0.0959838703 0.268554688 0.392498046 0.787531257 0.955680013 0.219899997 0.991370022 0.148310006
-0.0269501396 -0.106726065 0.418945312 0.521404326 0.712335944 0.175170004 0.81487 0.222570002 0.750119984
-0.00815131143 -0.0959838703 0.408203125 0.473064452 0.787531257 0.175170004 0.894219995 0.218170002 0.822629988
-0.0108368583 -0.0959838703 0.198730469 0.266277343 0.787531257 0.00499999989 0.434989989 0.0292099994 0.363400012
-0.0457489677 -0.106726065 0.228271484 0.328044921 0.798273444 0.175170004 0.974539995 0.20499 0.901970029
-0.0108368583 -0.0959838703 0.38671875 0.48380664 0.787531257 0.239859998 0.299739987 0.283850014 0.228139997
-0.00546576455 -0.0959838703 0.193359375 0.26896289 0.787531257 0.00499999989 0.514339983 0.0294499993 0.442739993
-0.0108368583 -0.0959838703 0.636474609 0.701335967 0.653253913 0.292600006 0.287530005 0.356359988 0.228139997
-0.0108368583 -0.0959838703 0.416259766 0.481121093 0.653253913 0.239859998 0.36688 0.283600003 0.307489991
-0.0296356864 -0.106726065 0.408203125 0.513347685 0.647882819 0.36511001 0.287039995 0.41178 0.228139997
-0.0108368583 -0.0959838703 0.394775391 0.48380664 0.637140632 0.239859998 0.432550013 0.283850014 0.374630004
-0.0376923271 -0.0959838703 0.394775391 0.486492187 0.637140632 0.420529991 0.286069989 0.464749992 0.228139997
-0.0108368583 -0.0959838703 0.319580078 0.419353515 0.637140632 0.239859998 0.498219997 0.277990013 0.440299988
-0.0162079521 -0.106726065 0.389404297 0.465007812 0.647882819 0.239859998 0.56487 0.282139987 0.505980015
-0.0376923271 -0.106726065 0.273925781 0.387126952 0.747248054 0.239859998 0.640559971 0.275059998 0.572629988
-0.0108368583 -0.106726065 0.418945312 0.48380664 0.637140632 0.239859998 0.706229985 0.283850014 0.648310006
-0.0296356864 -0.106726065 0.38671875 0.491863281 0.637140632 0.473509997 0.286069989 0.518220007 0.228139997
-0.0296356864 -0.106726065 0.542480469 0.644939482 0.637140632 0.526970029 0.286069989 0.585600019 0.228139997
-0.0269501396 -0.0959838703 0.384033203 0.481121093 0.626398444 0.239859998 0.770929992 0.283600003 0.713980019
-0.0269501396 -0.106726065 0.38671875 0.48380664 0.637140632 0.239859998 0.836600006 0.283850014 0.778680027
-0.0269501396 -0.0959838703 0.351806641 0.446208984 0.626398444 0.239859998 0.901300013 0.280429989 0.844359994
-0.0350067802 -0.0959838703 0.30078125 0.405925781 0.782160163 0.239859998 0.980159998 0.276769996 0.909049988
0.0294463448 -0.332311988 0.255126953 0.236736327 1.0936836 0.00499999989 0.621519983 0.0265200008 0.522090018
-0.0269501396 -0.0959838703 0.30078125 0.405925781 0.782160163 0.292600006 0.36638999 0.32949999 0.29528001
-0.0188934989 0.0866333172 0.435058594 0.513347685 0.274591804 0.216179997 0.0509600006 0.262849987 0.0260000005
-0.0457489677 -0.0959838703 0.281982422 0.131999999 0.143000007 0.00499999989 0.0182399992 0.0172400009 0.00499999989
-0.0457489677 -0.0959838703 0.751953125 0.131999999 0.143000007 0.00499999989 0.0182399992 0.0172400009 0.00499999989
-0.0457489677 -0.0959838703 0.751953125 0.131999999 0.143000007 0.00499999989 0.0182399992 0.0172400009 0.00499999989
-0.0457489677 -0.0959838703 0.751953125 0.131999999 0.143000007 0.00499999989 0.0182399992 0.0172400009 0.00499999989
-0.0457489677 -0.0959838703 0.751953125 0.131999999 0.143000007 0.00499999989 0.0182399992 0.0172400009 0.00499999989
-0.0457489677 -0.0959838703 0.751953125 0.131999999 0.143000007 0.00499999989 0.0182399992 0.0172400009 0.00499999989
-0.0457489677 -0.0959838703 0.751953125 0.131999999 0.143000007 0.00499999989 0.0182399992 0.0172400009 0.00499999989
-0.0457489677 -0.0959838703 0.751953125 0.131999999 0.143000007 0.00499999989 0.0182399992 0.0172400009 0.00499999989
-0.0457489677 -0.0959838703 0.751953125 0.131999999 0.143000007 0.00499999989 0.0182399992 0.0172400009 0.00499999989
-0.0457489677 -0.0959838703 0.751953125 0.131999999 0.143000007 0.00499999989 0.0182399992 0.0172400009 0.00499999989
-0.0457489677 -0.0959838703 0.751953125 0.131999999 0.143000007 0.00499999989 0.0182399992 0.0172400009 0.00499999989
-0.0457489677 -0.0959838703 0.751953125 0.131999999 0.143000007 0.00499999989 0.0182399992 0.0172400009 0.00499999989
-0.0457489677 -0.0959838703 0.751953125 0.131999999 0.143000007 0.00499999989 0.0182399992 0.0172400009 0.00499999989
-0.0457489677 -0.0959838703 0.751953125 0.131999999 0.143000007 0.00499999989 0.0182399992 0.0172400009 0.00499999989
-0.0457489677 -0.0959838703 0.751953125 0.131999999 0.143000007 0.00499999989 0.0182399992 0.0172400009 0.00499999989
-0.0457489677 -0.0959838703 0.751953125 0.131999999 0.143000007 0.00499999989 0.0182399992 0.0172400009 0.00499999989
-0.0457489677 -0.0959838703 0.751953125 0.131999999 0.143000007 0.00499999989 0.0182399992 0.0172400009 0.00499999989
-0.0457489677 -0.0959838703 0.751953125 0.131999999 0.143000007 0.00499999989 0.0182399992 0.0172400009 0.00499999989
-0.0457489677 -0.0959838703 0.751953125 0.131999999 0.143000007 0.00499999989 0.0182399992 0.0172400009 0.00499999989
-0.0457489677 -0.0959838703 0.751953125 0.131999999 0.143000007 0.00499999989 0.0182399992 0.0172400009 0.00499999989
-0.0457489677 -0.0959838703 0.751953125 0.131999999 0.143000007 0.00499999989 0.0182399992 0.0172400009 0.00499999989
-0.0457489677 -0.0959838703 0.751953125 0.131999999 0.143000007 0.00499999989 0.0182399992 0.0172400009 0.00499999989
-0.0457489677 -0.0959838703 0.751953125 0.131999999 0.143000007 0.00499999989 0.0182399992 0.0172400009 0.00499999989
-0.0457489677 -0.0959838703 0.751953125 0.131999999 0.143000007 0.00499999989 0.0182399992 0.0172400009 0.00499999989
-0.0457489677 -0.0959838703 0.751953125 0.131999999 0.143000007 0.00499999989 0.0182399992 0.0172400009 0.00499999989
-0.0457489677 -0.0959838703 0.751953125 0.131999999 0.143000007 0.00499999989 0.0182399992 0.0172400009 0.00499999989
-0.0457489677 -0.0959838703 0.751953125 0.131999999 0.143000007 0.00499999989 0.0182399992 0.0172400009 0.00499999989
-0.0457489677 -0.0959838703 0.751953125 0.131999999 0.143000007 0.00499999989 0.0182399992 0.0172400009 0.00499999989
-0.0457489677 -0.0959838703 0.751953125 0.131999999 0.143000007 0.00499999989 0.0182399992 0.0172400009 0.00499999989
-0.0457489677 -0.0959838703 0.751953125 0.131999999 0.143000007 0.00499999989 0.0182399992 0.0172400009 0.00499999989
-0.0457489677 -0.0959838703 0.751953125 0.131999999 0.143000007 0.00499999989 0.0182399992 0.0172400009 0.00499999989
-0.0457489677 -0.0959838703 0.751953125 0.131999999 0.143000007 0.00499999989 0.0182399992 0.0172400009 0.00499999989
-0.0457489677 -0.0959838703 0.751953125 0.131999999 0.143000007 0.00499999989 0.0182399992 0.0172400009 0.00499999989
-0.0457489677 -0.0959838703 0.217529297 0.131999999 0.143000007 0.00499999989 0.0182399992 0.0172400009 0.00499999989
-0.00815131143 -0.0959838703 0.244384766 0.303874999 0.782160163 0.00499999989 0.700370014 0.0326300003 0.629270017
0.00796196982 -0.0879272297 0.435058594 0.462322265 0.760675788 0.338250011 0.364439994 0.380279988 0.29528001
-0.0484345146 -0.106726065 0.435058594 0.575115263 0.776789069 0.338250011 0.442799985 0.390540004 0.372189999
-9.46707441e-05 -0.0127319163 0.448486328 0.491863281 0.583429694 0.594359994 0.281179994 0.639069974 0.228139997
-0.0457489677 -0.106726065 0.435058594 0.56974417 0.766046882 0.338250011 0.520200014 0.390049994 0.450560004
0.0294463448 -0.262487769 0.255126953 0.236736327 0.954035163 0.00499999989 0.794860005 0.0265200008 0.708119988
-0.00546576455 -0.152380362 0.456542969 0.513347685 0.843927741 0.338250011 0.604669988 0.384920001 0.527949989
0.0133330636 0.435754418 0.427001953 0.44083789 0.266535163 0.271600008 0.0502300002 0.311679989 0.0260000005
-0.0215790458 -0.106726065 0.698242188 0.78458792 0.79290235 0.399289995 0.444270015 0.470609993 0.372189999
-0.0269501396 0.2235962 0.30078125 0.387126952 0.467951179 0.647819996 0.270689994 0.683019996 0.228139997
-0.00815131143 -0.0449584797 0.456542969 0.516033232 0.516291022 0.691770017 0.275079995 0.738680005 0.228139997
-0.00815131143 0.024865739 0.435058594 0.494548827 0.387384772 0.747430027 0.263359994 0.792389989 0.228139997
-0.0457489677 0.0920044109 0.187988281 0.322673827 0.242365241 0.320430011 0.0480300002 0.349759996 0.0260000005
-0.0215790458 -0.106726065 0.698242188 0.78458792 0.79290235 0.479369998 0.444270015 0.550689995 0.372189999
0.0401885323 0.435754418 0.375976562 0.338787109 0.2343086 0.358520001 0.0472999997 0.389310002 0.0260000005
-0.0162079521 0.255822778 0.311523438 0.381755859 0.422296882 0.80114001 0.266539991 0.83585 0.228139997
-0.00815131143 -0.104040518 0.435058594 0.494548827 0.666681647 0.38903001 0.355890006 0.433990002 0.29528001
-0.0350067802 0.143029809 0.263183594 0.373699218 0.52703321 0.844600022 0.276059985 0.87857002 0.228139997
-0.0323212333 0.134973168 0.263183594 0.371013671 0.524347663 0.887319982 0.275810003 0.921050012 0.228139997
0.0428740792 0.419641137 0.290039062 0.298503906 0.304132819 0.00499999989 0.830259979 0.0321400017 0.80260998
-0.0108368583 -0.0959838703 0.418945312 0.48380664 0.626398444 0.929799974 0.285089999 0.97378999 0.228139997
-0.0162079521 -0.144323722 0.437744141 0.486492187 0.82781446 0.338250011 0.687680006 0.382479995 0.612420022
-0.0215790458 0.0732055828 0.217529297 0.303874999 0.31218946 0.00499999989 0.86638999 0.0326300003 0.838010013
0.0401885323 -0.289343238 0.375976562 0.35490039 0.357843757 0.398070008 0.0585299991 0.430330008 0.0260000005
0.00259087607 0.148400903 0.263183594 0.274333984 0.521662116 0.00499999989 0.921559989 0.0299399998 0.874140024
-0.0376923271 0.231652841 0.30078125 0.419353515 0.459894538 0.442739993 0.337089986 0.480870008 0.29528001
-0.00815131143 -0.0449584797 0.456542969 0.516033232 0.516291022 0.48962 0.342220008 0.536530018 0.29528001
-0.0242645927 -0.104040518 0.652587891 0.730876982 0.771417975 0.559440017 0.442319989 0.625890017 0.372189999
-0.0242645927 -0.104040518 0.682128906 0.752361357 0.771417975 0.634639978 0.442319989 0.703040004 0.372189999
-0.0242645927 -0.104040518 0.698242188 0.776531279 0.771417975 0.711790025 0.442319989 0.782379985 0.372189999
-0.00815131143 -0.106726065 0.359863281 0.419353515 0.79290235 0.338250011 0.767509997 0.376379997 0.695429981
-0.0215790458 -0.0959838703 0.523681641 0.610027373 0.962091804 0.399289995 0.539479971 0.454739988 0.452019989
-0.0215790458 -0.0959838703 0.523681641 0.610027373 0.962091804 0.399289995 0.6347 0.454739988 0.547240019
-0.0215790458 -0.0959838703 0.523681641 0.610027373 0.959406257 0.399289995 0.729669988 0.454739988 0.642449975
-0.0215790458 -0.0959838703 0.523681641 0.610027373 0.943292975 0.399289995 0.82318002 0.454739988 0.737420022
-0.0215790458 -0.0959838703 0.523681641 0.610027373 0.943292975 0.399289995 0.916679978 0.454739988 0.830929995
-0.0215790458 -0.0959838703 0.523681641 0.610027373 0.975519538 0.463499993 0.540709972 0.518949986 0.452019989
-0.0215790458 -0.0959838703 0.792236328 0.897380888 0.782160163 0.791130006 0.443289995 0.87270999 0.372189999
-0.0269501396 -0.300085425 0.486083984 0.575115263 0.986261725 0.338250011 0.86492002 0.390540004 0.775259972
-0.00815131143 -0.0959838703 0.448486328 0.540203154 0.962091804 0.338250011 0.96013999 0.387360007 0.872680008
-0.00815131143 -0.0959838703 0.448486328 0.540203154 0.962091804 0.463499993 0.635919988 0.512610018 0.548460007
-0.00815131143 -0.0959838703 0.448486328 0.540203154 0.967462897 0.463499993 0.731620014 0.512610018 0.643670022
-0.00815131143 -0.0959838703 0.448486328 0.540203154 0.943292975 0.463499993 0.825129986 0.512610018 0.739369988
-0.0296356864 -0.0959838703 0.247070312 0.328044921 0.962091804 0.292600006 0.461600006 0.322420001 0.374139994
-9.46707441e-05 -0.0959838703 0.247070312 0.333416015 0.962091804 0.292600006 0.556819975 0.322910011 0.469359994
-0.0538056083 -0.0959838703 0.247070312 0.424724609 0.967462897 0.463499993 0.920830011 0.502110004 0.83288002
-0.0752899796 -0.0959838703 0.247070312 0.44083789 0.943292975 0.527710021 0.537779987 0.567780018 0.452019989
-0.0538056083 -0.0959838703 0.504882812 0.628826201 0.771417975 0.881460011 0.442319989 0.938629985 0.372189999
-0.00815131143 -0.0959838703 0.534423828 0.593914092 0.943292975 0.57652998 0.537779987 0.63053 0.452019989
-0.0269501396 -0.106726065 0.534423828 0.634197295 0.972833991 0.527710021 0.633970022 0.585359991 0.545530021
-0.0269501396 -0.106726065 0.534423828 0.634197295 0.972833991 0.527710021 0.730159998 0.585359991 0.641719997
-0.0269501396 -0.106726065 0.534423828 0.634197295 0.978205085 0.527710021 0.826839983 0.585359991 0.737909973
-0.0269501396 -0.106726065 0.534423828 0.634197295 0.954035163 0.527710021 0.921320021 0.585359991 0.834590018
-0.0269501396 -0.106726065 0.534423828 0.634197295 0.954035163 0.594110012 0.632260025 0.651769996 0.545530021
-0.0188934989 -0.0664428547 0.435058594 0.510662138 0.564630866 0.54527998 0.34661001 0.591709971 0.29528001
-0.0564911552 -0.136267081 0.534423828 0.682537138 0.822443366 0.639280021 0.526790023 0.701330006 0.452019989
-0.0215790458 -0.106726065 0.504882812 0.591228545 0.972833991 0.594110012 0.72845 0.647859991 0.640009999
-0.0215790458 -0.106726065 0.504882812 0.591228545 0.972833991 0.594110012 0.824639976 0.647859991 0.736199975
-0.0215790458 -0.106726065 0.504882812 0.591228545 0.978205085 0.594110012 0.921320021 0.647859991 0.83239001
-0.0215790458 -0.106726065 0.504882812 0.591228545 0.954035163 0.660520017 0.632260025 0.714269996 0.545530021
-0.0350067802 -0.0959838703 0.483398438 0.596599638 0.962091804 0.656610012 0.727469981 0.71085 0.640009999
0.0106475167 -0.0959838703 0.469970703 0.548259795 0.771417975 0.399289995 0.994560003 0.449129999 0.924430013
-0.00815131143 -0.106726065 0.418945312 0.502605498 0.809015632 0.710080028 0.525569975 0.755770028 0.452019989
-0.0215790458 -0.0959838703 0.392089844 0.467693359 0.817072272 0.764519989 0.526300013 0.807039976 0.452019989
-0.0215790458 -0.0959838703 0.392089844 0.467693359 0.817072272 0.815789998 0.526300013 0.858309984 0.452019989
-0.0215790458 -0.0959838703 0.392089844 0.467693359 0.822443366 0.867060006 0.526790023 0.909579992 0.452019989
-0.0215790458 -0.0959838703 0.392089844 0.467693359 0.798273444 0.918330014 0.524590015 0.96085 0.452019989
-0.0215790458 -0.0959838703 0.392089844 0.467693359 0.798273444 0.723020017 0.618099988 0.765540004 0.545530021
-0.0215790458 -0.0959838703 0.392089844 0.467693359 0.830500007 0.774290025 0.621029973 0.816799998 0.545530021
-0.0215790458 -0.106726065 0.617675781 0.704021513 0.647882819 0.600459993 0.354180008 0.664460003 0.29528001
-0.0296356864 -0.281286597 0.367919922 0.462322265 0.822443366 0.825559974 0.620289981 0.86759001 0.545530021
-0.0296356864 -0.106726065 0.394775391 0.489177734 0.82781446 0.876339972 0.620779991 0.920809984 0.545530021
-0.0296356864 -0.106726065 0.394775391 0.489177734 0.82781446 0.929560006 0.620779991 0.974030018 0.545530021
-0.0296356864 -0.106726065 0.394775391 0.489177734 0.833185554 0.656610012 0.810970008 0.701080024 0.735220015
-0.0296356864 -0.106726065 0.394775391 0.489177734 0.809015632 0.656610012 0.892270029 0.701080024 0.818719983
-0.0511200614 -0.0959838703 0.198730469 0.306560546 0.817072272 0.292600006 0.638849974 0.320470005 0.56457001
-0.0108368583 -0.0959838703 0.198730469 0.309246093 0.817072272 0.292600006 0.720879972 0.320710003 0.646600008
-0.088717714 -0.0959838703 0.198730469 0.422039062 0.822443366 0.656610012 0.974789977 0.694980025 0.900020003
-0.0994599015 -0.0959838703 0.198730469 0.44083789 0.798273444 0.719600022 0.712580025 0.759679973 0.640009999
-0.0296356864 -0.106726065 0.408203125 0.513347685 0.811701179 0.719600022 0.794120014 0.766269982 0.72033
-0.0108368583 -0.0959838703 0.416259766 0.481121093 0.798273444 0.768429995 0.712580025 0.812170029 0.640009999
-0.0296356864 -0.106726065 0.408203125 0.513347685 0.82781446 0.719600022 0.877129972 0.766269982 0.801869988
-0.0296356864 -0.106726065 0.408203125 0.513347685 0.82781446 0.719600022 0.96013999 0.766269982 0.884880006
-0.0296356864 -0.106726065 0.408203125 0.513347685 0.833185554 0.775020003 0.796079993 0.821690023 0.72033
-0.0296356864 -0.106726065 0.408203125 0.513347685 0.809015632 0.830439985 0.793879986 0.877110004 0.72033
-0.0296356864 -0.106726065 0.408203125 0.513347685 0.809015632 0.885860026 0.793879986 0.932529986 0.72033
-0.00815131143 -0.0664428547 0.435058594 0.494548827 0.5780586 0.673210025 0.347829998 0.718169987 0.29528001
-0.0430634208 -0.106726065 0.408203125 0.545574248 0.647882819 0.726920009 0.354180008 0.776520014 0.29528001
-0.0108368583 -0.106726065 0.418945312 0.48380664 0.82781446 0.941280007 0.795589983 0.98526001 0.72033
-0.0108368583 -0.106726065 0.418945312 0.48380664 0.82781446 0.775020003 0.879079998 0.819000006 0.803830028
-0.0108368583 -0.106726065 0.418945312 0.48380664 0.833185554 0.775020003 0.962580025 0.819000006 0.886839986
-0.0108368583 -0.106726065 0.418945312 0.48380664 0.809015632 0.827750027 0.87737 0.871739984 0.803830028
-0.0269501396 -0.106726065 0.38671875 0.48380664 0.82781446 0.827750027 0.960380018 0.871739984 0.885129988
-0.0108368583 -0.0959838703 0.394775391 0.48380664 0.78484571 0.947380006 0.443540007 0.991370022 0.372189999
-0.0269501396 -0.106726065 0.38671875 0.48380664 0.809015632 0.880490005 0.87737 0.924470007 0.803830028
-0.0457489677 -0.0959838703 0.539794922 0.671794951 0.951349616 0.880490005 0.97161001 0.94155997 0.885129988
-0.0162079521 -0.106726065 0.416259766 0.499919921 0.795587897 0.820919991 0.712339997 0.866370022 0.640009999

-0.0457489677 -0.0959838703 0.539794922 0.671794951 0.972833991 0.00499999989 0.0934400037 0.0660699978 0.00499999989
-0.0162079521 -0.106726065 0.416259766 0.499919921 0.814386725 0.00499999989 0.175229996 0.0504500009 0.101190001
-0.0457489677 -0.286657691 0.539794922 0.709392607 0.988947272 0.074819997 0.0948999971 0.139310002 0.00499999989
-0.0162079521 -0.286657691 0.416259766 0.548259795 0.819757819 0.00499999989 0.257499993 0.0548399985 0.182980001
-0.0135224052 -0.106726065 0.539794922 0.601970732 0.986261725 0.00499999989 0.354909986 0.0597199984 0.265249997
-0.0162079521 -0.106726065 0.416259766 0.499919921 0.822443366 0.00499999989 0.437429994 0.0504500009 0.362670004
-0.0135224052 -0.106726065 0.539794922 0.601970732 0.983576179 0.00499999989 0.534600019 0.0597199984 0.445190012
-0.0162079521 -0.106726065 0.416259766 0.499919921 0.819757819 0.00499999989 0.61688 0.0504500009 0.542349994
-0.0135224052 -0.106726065 0.539794922 0.601970732 0.997003913 0.00499999989 0.715269983 0.0597199984 0.624629974
-0.0162079521 -0.106726065 0.416259766 0.499919921 0.830500007 0.00499999989 0.798520029 0.0504500009 0.723020017
-0.0135224052 -0.106726065 0.539794922 0.601970732 0.988947272 0.00499999989 0.89617002 0.0597199984 0.806270003
-0.0162079521 -0.106726065 0.416259766 0.499919921 0.819757819 0.00499999989 0.97845 0.0504500009 0.903930008
0.0106475167 -0.0959838703 0.539794922 0.583171904 0.978205085 0.148069993 0.0939299986 0.201079994 0.00499999989
-0.0162079521 -0.106726065 0.537109375 0.650310576 0.809015632 0.209830001 0.0785500035 0.268949986 0.00499999989
-0.0457489677 -0.0959838703 0.539794922 0.639568388 0.798273444 0.277709991 0.0775699988 0.33585 0.00499999989
-0.0162079521 -0.106726065 0.459228516 0.553630888 0.809015632 0.344599992 0.0785500035 0.394930005 0.00499999989
0.0106475167 -0.0959838703 0.499511719 0.542888701 0.951349616 0.403679997 0.0914900005 0.453040004 0.00499999989
-0.0215790458 -0.106726065 0.416259766 0.499919921 0.795587897 0.461789995 0.0773300007 0.507229984 0.00499999989
0.0106475167 -0.0959838703 0.499511719 0.542888701 0.967462897 0.515990019 0.0929500014 0.565339983 0.00499999989
-0.0215790458 -0.106726065 0.416259766 0.499919921 0.814386725 0.574090004 0.0790399984 0.619539976 0.00499999989
0.0106475167 -0.0959838703 0.499511719 0.542888701 0.986261725 0.628289998 0.094659999 0.677640021 0.00499999989
-0.0215790458 -0.106726065 0.416259766 0.499919921 0.830500007 0.686399996 0.0804999992 0.731840014 0.00499999989
0.0106475167 -0.286657691 0.499511719 0.542888701 0.988947272 0.74059999 0.0948999971 0.789950013 0.00499999989
-0.0215790458 -0.286657691 0.416259766 0.499919921 0.819757819 0.798699975 0.079520002 0.844150007 0.00499999989
0.0106475167 -0.0959838703 0.499511719 0.542888701 0.978205085 0.852900028 0.0939299986 0.902249992 0.00499999989
-0.0215790458 -0.106726065 0.416259766 0.499919921 0.819757819 0.911010027 0.079520002 0.956449986 0.00499999989
-0.0135224052 -0.106726065 0.582763672 0.636882842 0.983576179 0.074819997 0.192070007 0.132719994 0.10266
-0.0162079521 -0.286657691 0.456542969 0.513347685 0.99968946 0.074819997 0.290710002 0.121490002 0.199819997
-0.0135224052 -0.106726065 0.582763672 0.636882842 0.983576179 0.074819997 0.387870014 0.132719994 0.298460007
-0.0162079521 -0.286657691 0.456542969 0.513347685 0.994318366 0.074819997 0.486019999 0.121490002 0.395619988
-0.0135224052 -0.106726065 0.582763672 0.636882842 0.99968946 0.074819997 0.58464998 0.132719994 0.493770003
-0.0162079521 -0.286657691 0.456542969 0.513347685 1.01043165 0.074819997 0.684260011 0.121490002 0.592400014
-0.0135224052 -0.286657691 0.582763672 0.636882842 0.99968946 0.074819997 0.782890022 0.132719994 0.692009985
-0.0162079521 -0.286657691 0.456542969 0.513347685 1.06414258 0.074819997 0.887380004 0.121490002 0.790639997
0.0106475167 -0.0959838703 0.539794922 0.564373076 0.972833991 0.074819997 0.983579993 0.12613 0.895139992
0.00527642295 -0.0959838703 0.456542969 0.489177734 0.978205085 0.14147 0.191579998 0.185949996 0.10266
-0.0430634208 -0.0959838703 0.539794922 0.671794951 0.798273444 0.194700003 0.175229996 0.255769998 0.10266
-0.0457489677 -0.0959838703 0.456542969 0.540203154 0.798273444 0.264519989 0.175229996 0.313630015 0.10266
-0.0645477921 -0.0959838703 0.209472656 0.384441406 0.954035163 0.14147 0.286069989 0.176420003 0.199340001
-0.0645477921 -0.0959838703 0.209472656 0.384441406 0.795587897 0.14147 0.366140008 0.176420003 0.293819994
-0.0618622489 -0.0959838703 0.209472656 0.373699218 0.951349616 0.14147 0.460379988 0.175449997 0.373899996
-0.0591767021 -0.0959838703 0.209472656 0.373699218 0.78484571 0.14147 0.539479971 0.175449997 0.468129992
-0.0591767021 -0.0959838703 0.209472656 0.368328124 0.967462897 0.14147 0.63519001 0.174960002 0.547240019
-0.0618622489 -0.0959838703 0.209472656 0.368328124 0.803644538 0.14147 0.716000021 0.174960002 0.642939985
-9.46707441e-05 -0.286657691 0.209472656 0.298503906 0.988947272 0.965210021 0.0948999971 0.992340028 0.00499999989
0.00527642295 -0.286657691 0.209472656 0.298503906 0.988947272 0.14147 0.813650012 0.168610007 0.723749995
0.00527642295 -0.0959838703 0.209472656 0.242107421 0.975519538 0.14147 0.910090029 0.163479999 0.82141
0.00527642295 -0.0959838703 0.209472656 0.236736327 0.618341804 0.14147 0.974049985 0.163000003 0.917840004
0.00527642295 -0.106726065 0.625732422 0.650310576 0.809015632 0.194700003 0.256529987 0.253820002 0.182980001
0.00527642295 -0.286657691 0.416259766 0.448894531 0.988947272 0.194700003 0.354180008 0.235510007 0.264279991
-0.0323212333 -0.106726065 0.416259766 0.537517607 0.983576179 0.194700003 0.451350003 0.243560001 0.361930013
-0.0806610733 -0.286657691 0.209472656 0.400554687 0.99968946 0.194700003 0.549979985 0.231110007 0.459100008
0.0106475167 -0.286657691 0.539794922 0.618084013 0.988947272 0.194700003 0.64763999 0.250889987 0.557730019
0.00527642295 -0.286657691 0.416259766 0.494548827 0.988947272 0.194700003 0.745289981 0.239659995 0.655390024
0.00527642295 -0.0959838703 0.416259766 0.494548827 0.618341804 0.322380006 0.158869997 0.367339998 0.10266
0.0106475167 -0.0959838703 0.456542969 0.510662138 0.975519538 0.194700003 0.841729999 0.241119996 0.753050029
-0.00546576455 -0.0959838703 0.209472656 0.301189452 0.967462897 0.194700003 0.937430024 0.222080007 0.849479973
0.0106475167 -0.286657691 0.456542969 0.510662138 0.983576179 0.262569994 0.272390008 0.308990002 0.182980001
-0.0457489677 -0.286657691 0.209472656 0.333416015 0.988947272 0.262569994 0.370050013 0.292879999 0.280149996
0.0106475167 -0.0959838703 0.456542969 0.510662138 0.806330085 0.317739993 0.256280005 0.364170015 0.182980001
0.00527642295 -0.0959838703 0.287353516 0.376384765 0.798273444 0.37608999 0.175229996 0.41031 0.10266
0.0106475167 -0.0959838703 0.456542969 0.510662138 0.79290235 0.419059992 0.174740002 0.465490013 0.10266
0.00527642295 -0.0959838703 0.306152344 0.384441406 0.798273444 0.474240005 0.175229996 0.509190023 0.10266
-0.0457489677 -0.0959838703 0.456542969 0.567058623 0.798273444 0.517939985 0.175229996 0.569490016 0.10266
-0.0430634208 -0.0959838703 0.209472656 0.338787109 0.798273444 0.578239977 0.175229996 0.609040022 0.10266
0.0106475167 -0.0959838703 0.539794922 0.564373076 0.975519538 0.372920007 0.27166 0.424230009 0.182980001
0.00527642295 -0.0959838703 0.456542969 0.489177734 0.811701179 0.432980001 0.256770015 0.477450013 0.182980001
0.0106475167 -0.286657691 0.539794922 0.564373076 0.988947272 0.30162999 0.370050013 0.352939993 0.280149996
0.00527642295 -0.286657691 0.456542969 0.489177734 0.819757819 0.486200005 0.257499993 0.530669987 0.182980001
0.0106475167 -0.0959838703 0.539794922 0.564373076 0.978205085 0.539420009 0.271910012 0.590730011 0.182980001
0.00527642295 -0.0959838703 0.456542969 0.489177734 0.809015632 0.599479973 0.256529987 0.643949986 0.182980001
-0.0188934989 -0.0959838703 0.617675781 0.669109404 0.798273444 0.617789984 0.175229996 0.678619981 0.10266
0.0106475167 -0.106726065 0.542480469 0.585857451 0.819757819 0.652710021 0.257499993 0.705959976 0.182980001
0.00527642295 -0.289343238 0.456542969 0.489177734 0.822443366 0.714720011 0.257750005 0.759190023 0.182980001
-0.0135224052 -0.106726065 0.582763672 0.65568167 0.962091804 0.767939985 0.270440012 0.827549994 0.182980001
-0.0162079521 -0.106726065 0.456542969 0.53483206 0.795587897 0.687370002 0.17498 0.735989988 0.10266
-0.0135224052 -0.106726065 0.582763672 0.65568167 1.00506055 0.361690015 0.371520013 0.421299994 0.280149996
-0.0162079521 -0.106726065 0.456542969 0.53483206 0.814386725 0.836300015 0.257010013 0.884920001 0.182980001
-0.0135224052 -0.106726065 0.582763672 0.65568167 0.988947272 0.430049986 0.370050013 0.489659995 0.280149996
-0.0162079521 -0.106726065 0.456542969 0.53483206 0.819757819 0.893670022 0.257499993 0.942290008 0.182980001
-0.0188934989 -0.106726065 0.749267578 0.832927763 0.819757819 0.498409986 0.354669988 0.574129999 0.280149996
-0.0162079521 -0.106726065 0.706298828 0.781902373 0.639826179 0.744750023 0.160820007 0.815829992 0.10266
0.0106475167 -0.0959838703 0.539794922 0.615398467 0.975519538 0.58288002 0.368829995 0.638830006 0.280149996
0.00527642295 -0.0959838703 0.290039062 0.384441406 0.811701179 0.95104003 0.256770015 0.985989988 0.182980001
0.0106475167 -0.286657691 0.539794922 0.615398467 0.988947272 0.647580028 0.370050013 0.70352 0.280149996
0.00527642295 -0.286657691 0.290039062 0.384441406 0.819757819 0.30162999 0.452329993 0.336580008 0.377799988
0.0106475167 -0.0959838703 0.539794922 0.615398467 0.978205085 0.712279975 0.369069993 0.768220007 0.280149996
-0.00546576455 -0.0959838703 0.290039062 0.395183593 0.809015632 0.30162999 0.53362 0.337559998 0.460079998
-0.0188934989 -0.106726065 0.499511719 0.56974417 0.986261725 0.776970029 0.369809985 0.828769982 0.280149996
-0.0269501396 -0.106726065 0.416259766 0.494548827 0.822443366 0.30162999 0.616140008 0.346590012 0.541379988
-0.0188934989 -0.106726065 0.499511719 0.56974417 0.983576179 0.837520003 0.369560003 0.889310002 0.280149996
-0.0269501396 -0.106726065 0.416259766 0.494548827 0.819757819 0.30162999 0.698419988 0.346590012 0.623899996
-0.0188934989 -0.286657691 0.499511719 0.56974417 0.99968946 0.898069978 0.371030003 0.949859977 0.280149996
-0.0269501396 -0.286657691 0.416259766 0.494548827 0.819757819 0.30162999 0.780700028 0.346590012 0.706170022
-0.0188934989 -0.106726065 0.499511719 0.56974417 0.988947272 0.361690015 0.469170004 0.413480014 0.379269987
-0.0269501396 -0.106726065 0.416259766 0.494548827 0.819757819 0.30162999 0.862969995 0.346590012 0.788450003
-0.0296356864 -0.286657691 0.456542969 0.553630888 0.988947272 0.30162999 0.96063 0.351960003 0.870720029
-0.0376923271 -0.286657691 0.249755859 0.371013671 0.975519538 0.958609998 0.368829995 0.992340028 0.280149996
-0.0296356864 -0.0959838703 0.456542969 0.553630888 0.978205085 0.361690015 0.565850019 0.412019998 0.476920009
-0.0376923271 -0.106726065 0.359863281 0.486492187 0.817072272 0.361690015 0.647880018 0.405919999 0.573599994
-0.0296356864 -0.0959838703 0.456542969 0.556316435 0.798273444 0.824580014 0.175229996 0.875150025 0.10266
-0.0430634208 -0.106726065 0.249755859 0.365642577 0.795587897 0.88391 0.17498 0.917150021 0.10266
0.00527642295 -0.106726065 0.539794922 0.564373076 0.96477735 0.361690015 0.743340015 0.412999988 0.655629992
0.00527642295 -0.106726065 0.456542969 0.486492187 0.806330085 0.361690015 0.824400008 0.405919999 0.75108999
0.00527642295 -0.106726065 0.539794922 0.564373076 0.962091804 0.361690015 0.919610023 0.412999988 0.832149982
0.00527642295 -0.106726065 0.456542969 0.486492187 0.795587897 0.925899982 0.17498 0.970130026 0.10266
0.00527642295 -0.106726065 0.539794922 0.564373076 0.978205085 0.422239989 0.468199998 0.473540008 0.379269987
0.00527642295 -0.106726065 0.456542969 0.486492187 0.814386725 0.48229 0.453299999 0.526520014 0.379269987
0.00527642295 -0.106726065 0.539794922 0.564373076 1.03728712 0.422239989 0.570249975 0.473540008 0.475950003
0.00527642295 -0.106726065 0.456542969 0.486492187 0.841242194 0.535269976 0.455740005 0.57950002 0.379269987
0.00527642295 -0.106726065 0.539794922 0.564373076 0.988947272 0.422239989 0.667900026 0.473540008 0.578000009
0.00527642295 -0.106726065 0.456542969 0.505291045 0.819757819 0.588249981 0.453790009 0.634190023 0.379269987
0.00527642295 -0.286657691 0.539794922 0.564373076 0.988947272 0.422239989 0.765559971 0.473540008 0.675650001
0.00527642295 -0.286657691 0.456542969 0.550945342 0.809015632 0.642939985 0.452809989 0.69303 0.379269987
-0.0430634208 -0.0959838703 0.706298828 0.83561331 0.972833991 0.701780021 0.467709988 0.777740002 0.379269987
-0.0430634208 -0.0959838703 0.582763672 0.717449248 0.809015632 0.786490023 0.452809989 0.851719975 0.379269987
-0.0457489677 -0.0959838703 0.499511719 0.634197295 0.972833991 0.860469997 0.467709988 0.918120027 0.379269987
-0.0403778739 -0.286657691 0.416259766 0.53483206 0.99968946 0.422239989 0.864189982 0.470860004 0.773310006
-0.0457489677 -0.0959838703 0.499511719 0.634197295 0.978205085 0.926880002 0.468199998 0.984529972 0.379269987
-0.0376923271 -0.0959838703 0.456542969 0.572429717 0.975519538 0.48229 0.564629972 0.53433001 0.475950003
-0.0323212333 -0.0959838703 0.373291016 0.478435546 0.811701179 0.422239989 0.945729971 0.465730011 0.871940017
-0.0376923271 -0.0959838703 0.456542969 0.572429717 0.986261725 0.48229 0.662039995 0.53433001 0.572380006
-0.0323212333 -0.0959838703 0.373291016 0.478435546 0.819757819 0.48229 0.744319975 0.525789976 0.66979003
-0.0376923271 -0.0959838703 0.456542969 0.572429717 0.978205085 0.48229 0.841000021 0.53433001 0.75207001
-0.0323212333 -0.0959838703 0.373291016 0.478435546 0.809015632 0.48229 0.922299981 0.525789976 0.848749995
0.00527642295 -0.0959838703 0.209472656 0.341472656 0.809015632 0.543089986 0.549489975 0.574129999 0.475950003
-0.0350067802 -0.106726065 0.614990234 0.69865042 0.860041022 0.543089986 0.635429978 0.606599987 0.557250023
-0.0403778739 -0.0959838703 0.684814453 0.773845732 0.806330085 0.58288002 0.549250007 0.653230011 0.475950003
0.0375029854 -0.0959838703 0.569335938 0.583171904 0.806330085 0.661979973 0.549250007 0.714999974 0.475950003
0.0375029854 -0.106726065 0.604248047 0.615398467 0.860041022 0.543089986 0.721369982 0.599030018 0.643180013
-0.0403778739 -0.0959838703 0.668701172 0.760417998 0.806330085 0.723749995 0.549250007 0.792879999 0.475950003
-0.0403778739 -0.0959838703 0.6015625 0.695964873 0.634455085 0.80163002 0.53362 0.864899993 0.475950003
-0.00815131143 -0.112097159 0.649902344 0.70670706 0.838556647 0.615350008 0.633480012 0.6796 0.557250023
-0.00278021768 -0.112097159 0.649902344 0.82755667 1.01043165 0.615350008 0.733089983 0.69058001 0.641229987
-0.00815131143 -0.106726065 0.510253906 0.658367217 0.87078321 0.543089986 0.808279991 0.602940023 0.729120016
-0.0296356864 -0.0959838703 0.741210938 0.819500029 0.806330085 0.873650014 0.549250007 0.948149979 0.475950003
-0.0403778739 -0.0959838703 0.835205078 0.92155081 0.806330085 0.688350022 0.630550027 0.772130013 0.557250023
-0.00815131143 -0.0959838703 0.569335938 0.583171904 0.806330085 0.543089986 0.889339983 0.596099973 0.816039979
-0.00546576455 -0.106726065 0.604248047 0.615398467 0.860041022 0.543089986 0.975279987 0.599030018 0.897090018
-0.00278021768 -0.283972144 0.569335938 0.618084013 0.8358711 0.780879974 0.633229971 0.837069988 0.557250023
-0.0135224052 -0.0959838703 0.547851562 0.567058623 0.806330085 0.84582001 0.630550027 0.897369981 0.557250023
-9.46707441e-05 -0.112097159 0.660644531 0.709392607 0.838556647 0.906120002 0.633480012 0.970610023 0.557250023
-0.00278021768 -0.112097159 0.499511719 0.564373076 0.838556647 0.615350008 0.817070007 0.666660011 0.740840018
-0.088717714 -0.283972144 0.529052734 0.679851592 0.994318366 0.615350008 0.915220022 0.677160025 0.824819982
-0.0511200614 -0.286657691 0.416259766 0.564373076 0.99968946 0.699339986 0.732110023 0.750639975 0.641229987
-0.00278021768 -0.112097159 0.682128906 0.822185576 1.01043165 0.699339986 0.831719995 0.774079978 0.739859998
-0.0403778739 -0.283972144 0.64453125 0.768474638 0.994318366 0.759389997 0.731620014 0.829259992 0.641229987
0.0375029854 -0.106726065 0.864746094 0.87052542 0.860041022 0.838010013 0.719420016 0.917150021 0.641229987
0.0213897042 -0.112097159 0.370605469 0.427410156 0.822443366 0.925899982 0.716000021 0.964749992 0.641229987
-0.0296356864 -0.0959838703 0.335693359 0.438152343 0.806330085 0.615350008 0.996270001 0.655179977 0.922969997
0.0375029854 -0.0959838703 0.647216797 0.687908232 0.814386725 0.699339986 0.913510025 0.761870027 0.839470029
0.0375029854 -0.0959838703 0.577392578 0.610027373 0.860041022 0.78283 0.818050027 0.838289976 0.739859998
-0.0296356864 -0.0959838703 0.330322266 0.432781249 0.849298835 0.847039998 0.817070007 0.886380017 0.739859998
-0.0296356864 -0.0959838703 0.572021484 0.687908232 0.849298835 0.895139992 0.817070007 0.957669973 0.739859998
0.0348174386 -0.112097159 1.01513672 0.986003935 0.822443366 0.78283 0.900569975 0.872470021 0.825800002
-0.0940888077 -0.283972144 0.700927734 0.800701201 0.994318366 0.881219983 0.916190028 0.95401001 0.825800002
0.0375029854 -0.273229957 0.598876953 0.572429717 0.825128913 0.699339986 0.996270001 0.751380026 0.921259999
-0.00546576455 -0.112097159 0.751953125 0.806072295 0.838556647 0.78283 0.984549999 0.856109977 0.90832001

-0.00546576455 -0.112097159 0.802978516 0.892009795 0.865412116 0.00499999989 0.0836699978 0.0860899985 0.00499999989
-0.00815131143 -0.106726065 0.655273438 0.746990263 0.682794929 0.0948399976 0.0670699999 0.162750006 0.00499999989
-0.00278021768 -0.273229957 1.06347656 1.07194138 0.99968946 0.00499999989 0.18231 0.102449998 0.091430001
-0.00815131143 -0.273229957 0.891601562 0.905437529 0.825128913 0.171499997 0.0800099969 0.253820002 0.00499999989
-0.0403778739 -0.0959838703 0.671386719 0.773845732 0.806330085 0.262569994 0.0782999992 0.332920015 0.00499999989
0.0375029854 -0.273229957 0.604248047 0.615398467 1.03728712 0.00499999989 0.284359992 0.0609499998 0.190060005
0.0375029854 -0.184606925 0.617675781 0.669109404 0.894953132 0.00499999989 0.373470008 0.0658299997 0.292109996
-0.0108368583 -0.112097159 0.520996094 0.57780081 0.838556647 0.341670007 0.0812299997 0.394199997 0.00499999989
0.0160186104 -0.106726065 0.515625 0.518718779 0.658625007 0.402949989 0.0648699999 0.450109988 0.00499999989
-0.0162079521 -0.0959838703 0.582763672 0.661052763 0.806330085 0.45886001 0.0782999992 0.518949986 0.00499999989
-0.0403778739 -0.283972144 0.515625 0.690593779 1.0480293 0.00499999989 0.476500005 0.067780003 0.381220013
-0.0108368583 -0.289343238 0.370605469 0.435466796 0.927179694 0.00499999989 0.568539977 0.0445900001 0.484250009
-0.0403778739 -0.0959838703 0.647216797 0.765789092 0.806330085 0.527710021 0.0782999992 0.59732002 0.00499999989
-0.0108368583 -0.106726065 0.370605469 0.435466796 0.87078321 0.0533399992 0.563409984 0.0929299966 0.484250009
-0.0350067802 -0.283972144 0.631103516 0.744304717 0.994318366 0.00499999989 0.666679978 0.0726599991 0.576290011
0.0321318917 -0.112097159 0.754638672 0.806072295 0.865412116 0.606069982 0.0836699978 0.679350019 0.00499999989
0.0321318917 -0.106726065 0.676757812 0.728191435 0.682794929 0.688109994 0.0670699999 0.754299998 0.00499999989
-0.0162079521 -0.112097159 0.765380859 0.840984404 0.822443366 0.763059974 0.0797699988 0.839510024 0.00499999989
0.0321318917 -0.112097159 0.682128906 0.687908232 0.833185554 0.848259985 0.0807399973 0.91079998 0.00499999989
-0.0296356864 -0.0959838703 0.628417969 0.765789092 0.814386725 0.919550002 0.0790399984 0.989170015 0.00499999989
-0.0323212333 -0.273229957 0.652587891 0.808757842 0.991632819 0.00499999989 0.764580011 0.07852 0.674430013
0.00259087607 -0.0959838703 0.588134766 0.62076956 0.806330085 0.00499999989 0.845640004 0.0614299998 0.772329986
0.00796196982 -0.0959838703 0.539794922 0.56974417 0.634455085 0.00499999989 0.911069989 0.0567900017 0.853389978
-9.46707441e-05 -0.112097159 0.539794922 0.575115263 0.822443366 0.00499999989 0.993589997 0.0572800003 0.918820024
0.00796196982 -0.112097159 0.539794922 0.575115263 0.822443366 0.111199997 0.166189998 0.163479999 0.091430001
-0.0135224052 -0.283972144 0.483398438 0.556316435 0.822443366 0.111199997 0.248710006 0.16178 0.173950002
-0.00546576455 -0.283972144 0.494140625 0.550945342 0.822443366 0.111199997 0.331230015 0.161290005 0.256460011
0.0213897042 -0.0959838703 0.596191406 0.57780081 0.822443366 0.172240004 0.166189998 0.224759996 0.091430001
0.0401885323 -0.112097159 0.577392578 0.559001982 0.822443366 0.111199997 0.413749993 0.162019998 0.338979989
-0.00278021768 -0.106726065 0.410888672 0.465007812 0.645197272 0.111199997 0.480159998 0.153469995 0.421499997
-0.0135224052 -0.106726065 0.504882812 0.575115263 0.744562507 0.111199997 0.555599988 0.163479999 0.487910002
0.0375029854 -0.273229957 0.590820312 0.601970732 0.817072272 0.233520001 0.165710002 0.288239986 0.091430001
0.0401885323 -0.273229957 0.247070312 0.212566406 1.02654493 0.0697000027 0.283380002 0.0890199989 0.190060005
0.0401885323 -0.273229957 0.413574219 0.376384765 1.02654493 0.111199997 0.656669974 0.14542 0.563350022
-0.00278021768 -0.273229957 0.418945312 0.465007812 1.02654493 0.111199997 0.757749975 0.153469995 0.664420009
0.0375029854 -0.0959838703 0.298095703 0.266277343 0.806330085 0.0745799989 0.36541 0.0987899974 0.292109996
0.0375029854 -0.0959838703 1.26757812 1.26530075 1.00506055 0.172240004 0.265309989 0.287259996 0.173950002
0.0375029854 -0.0959838703 1.23803711 1.23844528 0.860041022 0.296020001 0.252130002 0.408600003 0.173950002
-0.00546576455 -0.106726065 1.10644531 1.14982224 0.87078321 0.417349994 0.253109992 0.521879971 0.173950002
0.0375029854 -0.22757566 0.856689453 0.824871123 0.937921882 0.530629992 0.259209991 0.605620027 0.173950002
0.0375029854 -0.283972144 0.819091797 0.787273467 1.01580274 0.172240004 0.36541 0.243809998 0.273070008
0.0375029854 -0.283972144 0.572021484 0.540203154 1.03728712 0.111199997 0.859799981 0.16031 0.765500009
0.0375029854 -0.22757566 1.02050781 0.988689482 0.937921882 0.614380002 0.259209991 0.704259992 0.173950002
0.0375029854 -0.283972144 0.993652344 0.961834013 1.01580274 0.25255999 0.36541 0.340000004 0.273070008
0.0375029854 -0.283972144 0.891601562 0.859783232 1.01580274 0.25255999 0.465510011 0.330720007 0.373160005
-0.0350067802 -0.0959838703 0.671386719 0.78458792 1.00506055 0.713010013 0.265309989 0.78433001 0.173950002
-0.00815131143 -0.106726065 0.537109375 0.601970732 0.87078321 0.793089986 0.253109992 0.84780997 0.173950002
-0.0618622489 -0.0959838703 0.303466797 0.470378906 1.00506055 0.111199997 0.958920002 0.153960004 0.867550015
-0.0645477921 -0.0959838703 0.298095703 0.470378906 0.860041022 0.856559992 0.252130002 0.899320006 0.173950002
-0.00546576455 -0.112097159 0.751953125 0.806072295 1.02117383 0.25255999 0.566100001 0.325839996 0.473259985
-0.00815131143 -0.106726065 0.582763672 0.642253935 0.87078321 0.908079982 0.253109992 0.96645999 0.173950002
0.0321318917 -0.112097159 0.671386719 0.650310576 1.02117383 0.172240004 0.465999991 0.231360003 0.373160005
0.0321318917 -0.106726065 0.598876953 0.572429717 0.87078321 0.172240004 0.55290997 0.22428 0.473749995
0.0321318917 -0.112097159 0.671386719 0.652996123 1.12053907 0.172240004 0.662530005 0.231600001 0.560660005
0.0321318917 -0.106726065 0.598876953 0.575115263 0.970148444 0.172240004 0.758480012 0.224519998 0.67027998
0.0321318917 -0.112097159 0.671386719 0.652996123 1.18499219 0.172240004 0.873960018 0.231600001 0.766229987
0.0321318917 -0.106726065 0.598876953 0.575115263 1.03728712 0.172240004 0.976010025 0.224519998 0.881709993
0.0321318917 -0.112097159 0.671386719 0.652996123 1.18499219 0.25255999 0.681569993 0.311919987 0.573849976
0.0321318917 -0.106726065 0.598876953 0.575115263 1.03728712 0.25255999 0.78362 0.304839998 0.689329982
0.0321318917 -0.112097159 0.671386719 0.652996123 1.18499219 0.25255999 0.899100006 0.311919987 0.791379988
0.0321318917 -0.106726065 0.598876953 0.575115263 1.03728712 0.348749995 0.367370009 0.401030004 0.273070008
0.00796196982 -0.106726065 0.534423828 0.57780081 0.65593946 0.296990007 0.15106 0.349519998 0.091430001
-0.0350067802 -0.0959838703 0.671386719 0.78458792 1.10442579 0.348749995 0.475520015 0.420080006 0.375120014
-0.00815131143 -0.106726065 0.537109375 0.601970732 0.970148444 0.25255999 0.995050013 0.307280004 0.906859994
-0.0350067802 -0.0959838703 0.671386719 0.78458792 1.13665235 0.348749995 0.586600006 0.420080006 0.483269989
-0.00815131143 -0.106726065 0.537109375 0.601970732 1.00506055 0.409790009 0.364439994 0.464509994 0.273070008
-0.0376923271 -0.0959838703 0.875488281 0.967205107 0.948664069 0.473259985 0.359310001 0.561190009 0.273070008
-0.00815131143 -0.106726065 0.805664062 0.849041045 0.817072272 0.358269989 0.165710002 0.435460001 0.091430001
-0.00546576455 -0.112097159 0.735839844 0.803386748 0.838556647 0.569939971 0.349299997 0.64297998 0.273070008
-0.00546576455 -0.283972144 0.6015625 0.658367217 0.833185554 0.651730001 0.348809987 0.711579978 0.273070008
-0.00546576455 -0.112097159 0.682128906 0.704021513 1.02117383 0.72033 0.36590001 0.78433001 0.273070008
-0.00546576455 -0.283972144 0.6015625 0.615398467 1.0480293 0.348749995 0.689629972 0.404700011 0.594359994
0.0375029854 -0.0959838703 0.647216797 0.687908232 1.00506055 0.793089986 0.364439994 0.855620027 0.273070008
0.0375029854 -0.0959838703 0.577392578 0.610027373 1.00506055 0.864380002 0.364439994 0.919830024 0.273070008
-0.00278021768 -0.262487769 0.751953125 0.800701201 0.988947272 0.428829998 0.465020001 0.501619995 0.375120014
-0.00815131143 -0.262487769 0.582763672 0.642253935 0.814386725 0.444209993 0.165460005 0.502600014 0.091430001
-0.00278021768 -0.262487769 0.751953125 0.800701201 1.11516798 0.428829998 0.574150026 0.501619995 0.472770005
-0.00815131143 -0.262487769 0.582763672 0.642253935 0.972833991 0.928579986 0.361510009 0.986970007 0.273070008
-9.46707441e-05 -0.112097159 0.539794922 0.575115263 1.02117383 0.348749995 0.790220022 0.401030004 0.697380006
-0.0135224052 -0.283972144 0.483398438 0.553630888 1.0480293 0.348749995 0.893239975 0.399080008 0.797969997
-0.12631537 -0.283972144 0.303466797 0.540203154 1.0480293 0.348749995 0.996270001 0.397859991 0.901000023
0.0375029854 -0.0959838703 1.26757812 1.26530075 0.806330085 0.511349976 0.164729998 0.626380026 0.091430001
0.0375029854 -0.0959838703 1.23803711 1.23844528 0.806330085 0.635129988 0.164729998 0.74770999 0.091430001
-0.00546576455 -0.106726065 1.10644531 1.14982224 0.860041022 0.510370016 0.453299999 0.614899993 0.375120014
-0.00546576455 -0.112097159 0.682128906 0.704021513 1.02117383 0.428829998 0.674740016 0.492830008 0.581900001
-0.00546576455 -0.283972144 0.6015625 0.615398467 1.0480293 0.428829998 0.777769983 0.48477 0.682489991
0.0375029854 -0.112097159 0.977539062 0.983318388 0.822443366 0.756460011 0.166189998 0.845860004 0.091430001
0.0375029854 -0.0959838703 0.555908203 0.583171904 0.822443366 0.854610026 0.166189998 0.907630026 0.091430001
0.0375029854 -0.0959838703 0.700927734 0.669109404 1.00506055 0.428829998 0.876890004 0.489659995 0.785520017
0.0375029854 -0.0959838703 0.598876953 0.572429717 0.860041022 0.623650014 0.453299999 0.675689995 0.375120014
-0.0457489677 -0.0959838703 0.55859375 0.671794951 1.15813673 0.428829998 0.98992002 0.489899993 0.884639978
-0.0162079521 -0.106726065 0.456542969 0.499919921 1.01311719 0.510370016 0.56487 0.555819988 0.472770005
-0.0779755265 -0.0959838703 0.749267578 0.883953154 0.975519538 0.684440017 0.463800013 0.764800012 0.375120014
-0.0162079521 -0.106726065 0.666015625 0.736248076 0.822443366 0.916379988 0.166189998 0.983309984 0.091430001
-0.0242645927 -0.130895987 0.582763672 0.677166045 1.01043165 0.56457001 0.564629972 0.626129985 0.472770005
-0.0162079521 -0.125524893 0.456542969 0.53483206 0.841242194 0.773549974 0.451590002 0.822179973 0.375120014
-0.0350067802 -0.0959838703 0.671386719 0.78458792 1.00237501 0.634880006 0.563899994 0.706210017 0.472770005
-0.00815131143 -0.106726065 0.537109375 0.601970732 0.87078321 0.830929995 0.454279989 0.885649979 0.375120014
-0.0350067802 -0.0959838703 0.671386719 0.78458792 1.00506055 0.714959979 0.564140022 0.78628999 0.472770005
-0.00815131143 -0.106726065 0.537109375 0.601970732 0.87078321 0.894400001 0.454279989 0.949129999 0.375120014
0.0321318917 -0.0959838703 0.547851562 0.572429717 1.00237501 0.795040011 0.563899994 0.847079992 0.472770005
-0.00815131143 -0.106726065 0.534423828 0.57780081 0.87078321 0.855830014 0.551940024 0.908360004 0.472770005
0.0375029854 -0.0959838703 0.547851562 0.567058623 1.00506055 0.917110026 0.564140022 0.968659997 0.472770005
-0.00815131143 -0.106726065 0.534423828 0.57780081 0.87078321 0.56457001 0.651539981 0.6171 0.572380006
-0.112887636 -0.0959838703 0.303466797 0.510662138 1.00237501 0.56457001 0.750419974 0.610989988 0.659300029
-0.11825873 -0.0959838703 0.298095703 0.510662138 0.860041022 0.56457001 0.836359978 0.610989988 0.758170009
-0.0511200614 -0.0959838703 0.303466797 0.448894531 1.00506055 0.510370016 0.663999975 0.551180005 0.572629988
-0.0538056083 -0.0959838703 0.298095703 0.448894531 0.860041022 0.510370016 0.749930024 0.551180005 0.671750009
-0.00546576455 -0.112097159 0.751953125 0.806072295 1.01848829 0.625850022 0.664969981 0.699129999 0.572380006
-0.00815131143 -0.106726065 0.582763672 0.642253935 0.87078321 0.70788002 0.651539981 0.766269982 0.572380006
-0.00546576455 -0.112097159 0.751953125 0.806072295 1.02117383 0.625850022 0.765559971 0.699129999 0.672720015
-0.00815131143 -0.106726065 0.582763672 0.642253935 0.87078321 0.775020003 0.651539981 0.833410025 0.572380006
0.00796196982 -0.0959838703 0.631103516 0.701335967 1.00237501 0.842159986 0.663510025 0.905920029 0.572380006
-0.0350067802 -0.0959838703 0.413574219 0.518718779 0.860041022 0.56457001 0.922299981 0.61172998 0.844110012
0.0375029854 -0.0959838703 0.631103516 0.671794951 1.00506055 0.914669991 0.663749993 0.975740016 0.572380006
0.0375029854 -0.0959838703 0.416259766 0.448894531 0.860041022 0.510370016 0.835870028 0.551180005 0.757690012
0.0321318917 -0.112097159 0.671386719 0.650310576 1.01848829 0.625850022 0.86589998 0.684970021 0.773310006
0.0213897042 -0.106726065 0.598876953 0.583171904 0.87078321 0.625850022 0.952809989 0.678870022 0.873650014
0.0321318917 -0.112097159 0.671386719 0.650310576 1.02117383 0.70788002 0.765559971 0.76700002 0.672720015
0.0321318917 -0.106726065 0.598876953 0.572429717 0.87078321 0.775749981 0.751890004 0.827790022 0.672720015
-0.0188934989 -0.36453855 0.499511719 0.56974417 1.07757032 0.70788002 0.871270001 0.759679973 0.773310006
-0.0269501396 -0.36453855 0.416259766 0.494548827 0.897638679 0.510370016 0.925230026 0.555329978 0.843620002
-0.0296356864 -0.36453855 0.456542969 0.553630888 1.06682813 0.70788002 0.976010025 0.758210003 0.879019976
-0.0376923271 -0.36453855 0.249755859 0.368328124 1.0534004 0.768429995 0.869069993 0.801909983 0.773310006
-0.0108368583 -0.0959838703 0.523681641 0.556316435 0.806330085 0.836539984 0.746029973 0.887120008 0.672720015
-0.0108368583 -0.273229957 0.483398438 0.53483206 0.811701179 0.89586997 0.746519983 0.944490016 0.672720015
0.0375029854 -0.0959838703 0.711669922 0.679851592 1.00506055 0.810660005 0.864679992 0.872470021 0.773310006
0.0375029854 -0.0959838703 0.598876953 0.572429717 1.00506055 0.881219983 0.864679992 0.933260024 0.773310006
0.0375029854 -0.273229957 0.706298828 0.677166045 0.99968946 0.810660005 0.963310003 0.87221998 0.872430027
-0.00278021768 -0.22757566 0.905029297 0.991375029 0.980890632 0.880980015 0.961600006 0.971099973 0.872430027

-0.00815131143 -0.112097159 0.735839844 0.795330107 0.822443366 0.00499999989 0.0797699988 0.0772999972 0.00499999989
-9.46707441e-05 -0.106726065 0.593505859 0.636882842 0.860041022 0.00499999989 0.165710002 0.0628999993 0.0875200033
0.00259087607 -0.283972144 0.588134766 0.62076956 0.994318366 0.00499999989 0.263850003 0.0614299998 0.173460007
0.0106475167 -0.283972144 0.539794922 0.56974417 0.822443366 0.00499999989 0.346370012 0.0567900017 0.271600008
-0.0350067802 -0.0959838703 0.671386719 0.78458792 0.991632819 0.00499999989 0.444270015 0.0763299987 0.354119986
-0.00815131143 -0.106726065 0.537109375 0.601970732 0.860041022 0.00499999989 0.530210018 0.0597199984 0.452019989
0.0375029854 -0.289343238 0.547851562 0.56974417 0.99968946 0.00499999989 0.628840029 0.0567900017 0.537959993
-0.00815131143 -0.289343238 0.534423828 0.57780081 0.841242194 0.00499999989 0.713069975 0.0575300008 0.636590004
-0.00278021768 -0.112097159 0.751953125 0.800701201 1.12053907 0.0860499963 0.106870003 0.158849999 0.00499999989
-0.00815131143 -0.106726065 0.582763672 0.642253935 0.970148444 0.00499999989 0.809019983 0.0633900017 0.72082001
-0.00546576455 -0.112097159 0.751953125 0.806072295 1.15276563 0.0860499963 0.219420001 0.159329996 0.11462
-0.00815131143 -0.106726065 0.582763672 0.642253935 1.01580274 0.00499999989 0.90911001 0.0633900017 0.816770017
-0.00546576455 -0.112097159 0.751953125 0.803386748 1.0077461 0.167600006 0.0966100022 0.240630001 0.00499999989
-0.00815131143 -0.106726065 0.582763672 0.642253935 0.860041022 0.00499999989 0.995050013 0.0633900017 0.916869998
-0.00546576455 -0.112097159 0.751953125 0.803386748 1.14202344 0.0860499963 0.330989987 0.159089997 0.227170005
-0.00815131143 -0.106726065 0.582763672 0.642253935 1.00506055 0.249380007 0.0963699967 0.307770014 0.00499999989
-0.0296356864 -0.0959838703 0.625732422 0.725505888 0.948664069 0.316520005 0.0912400037 0.382479995 0.00499999989
-0.0323212333 -0.273229957 0.531738281 0.642253935 0.983576179 0.391229987 0.0944200009 0.449620008 0.00499999989
0.0375029854 -0.22757566 0.596191406 0.642253935 0.980890632 0.45837 0.0941699967 0.516759992 0.00499999989
0.0375029854 -0.22757566 0.905029297 0.951091826 0.779474616 0.525510013 0.0758600011 0.611970007 0.00499999989
-0.0108368583 -0.22757566 0.6015625 0.695964873 0.865412116 0.620720029 0.0836699978 0.683990002 0.00499999989
-0.12631537 -0.283972144 0.303466797 0.435466796 0.822443366 0.692740023 0.0797699988 0.732330024 0.00499999989
-0.00546576455 -0.114782706 0.864746094 0.916179717 0.833185554 0.741079986 0.0807399973 0.824370027 0.00499999989
-0.0135224052 -0.289343238 0.837890625 0.908123076 0.8358711 0.833130002 0.0809900016 0.915679991 0.00499999989
-0.0323212333 -0.187292472 0.617675781 0.728191435 0.994318366 0.924430013 0.0953899994 0.990629971 0.00499999989
-0.00546576455 -0.192663565 0.668701172 0.725505888 1.00237501 0.0860499963 0.429870009 0.152009994 0.338739991
-0.0188934989 -0.187292472 0.464599609 0.548259795 0.811701179 0.0860499963 0.511409998 0.135900006 0.437620014
-0.0564911552 -0.0959838703 0.515625 0.644939482 0.811701179 0.0860499963 0.592949986 0.144690007 0.519159973
-0.0323212333 -0.192663565 0.566650391 0.677166045 1.00237501 0.0860499963 0.691829979 0.147620007 0.600700021
-0.0108368583 -0.289343238 0.456542969 0.521404326 0.825128913 0.0860499963 0.774590015 0.13346 0.699580014
-0.0269501396 -0.289343238 0.456542969 0.56974417 0.814386725 0.0860499963 0.856379986 0.137850001 0.78233999
0.0240752511 -0.0959838703 0.515625 0.537517607 0.819757819 0.0860499963 0.938650012 0.134920001 0.86413002
0.0240752511 -0.0959838703 0.515625 0.537517607 0.645197272 0.168090001 0.173270002 0.216949999 0.11462
-0.0242645927 -0.0959838703 0.671386719 0.752361357 0.811701179 0.168090001 0.254819989 0.236479998 0.181030005
-0.0242645927 -0.114782706 0.786865234 0.875896513 0.830500007 0.245230004 0.256529987 0.324860007 0.181030005
-0.0215790458 -0.0959838703 0.617675781 0.714763701 0.811701179 0.168090001 0.336360008 0.233060002 0.262569994
0.0321318917 -0.192663565 0.617675781 0.626140654 1.00237501 0.168090001 0.43524 0.225009993 0.344110012
-0.0135224052 -0.187292472 0.515625 0.57780081 0.811701179 0.168090001 0.516780019 0.220609993 0.442990005
-0.0296356864 -0.114782706 0.502197266 0.585857451 0.830500007 0.168090001 0.600030005 0.221349999 0.524529994
-0.0645477921 -0.292028785 0.206787109 0.376384765 1.0077461 0.168090001 0.699400008 0.202299997 0.60777998
-0.0296356864 -0.302770972 0.797607422 0.889324248 1.03728712 0.245230004 0.358579993 0.326079994 0.264279991
-0.0296356864 -0.292028785 0.569335938 0.66373831 0.841242194 0.168090001 0.78362 0.228430003 0.707149982
-0.0269501396 -0.0959838703 0.725097656 0.806072295 0.811701179 0.333609998 0.254819989 0.406890005 0.181030005
-0.0350067802 -0.0959838703 0.362548828 0.470378906 0.642511725 0.225700006 0.173030004 0.268460006 0.11462
-0.0350067802 -0.0959838703 0.717041016 0.830242217 0.811701179 0.415639997 0.254819989 0.491120011 0.181030005
-0.0242645927 -0.294714332 0.569335938 0.674480498 0.830500007 0.168090001 0.86688 0.229399994 0.791379988
-0.0135224052 -0.106726065 0.537109375 0.601970732 0.65593946 0.168090001 0.934260011 0.22281 0.874629974
-0.00546576455 -0.106726065 0.6015625 0.615398467 0.658625007 0.499870002 0.240899995 0.555819988 0.181030005
0.0348174386 -0.106726065 0.6015625 0.615398467 0.658625007 0.56457001 0.240899995 0.620519996 0.181030005
0.0375029854 -0.106726065 0.604248047 0.615398467 0.87078321 0.245230004 0.445490003 0.301180005 0.366329998
-0.00278021768 -0.106726065 0.486083984 0.540203154 0.658625007 0.629270017 0.240899995 0.678380013 0.181030005
-0.00815131143 -0.184606925 0.515625 0.601970732 0.736505866 0.687129974 0.247979999 0.741850019 0.181030005
-0.00546576455 -0.283972144 0.620361328 0.736248076 1.03728712 0.245230004 0.547540009 0.312169999 0.453240007
-0.00546576455 -0.106726065 0.620361328 0.720134795 0.87078321 0.245230004 0.634459972 0.310699999 0.555289984
0.00796196982 -0.106726065 0.534423828 0.57780081 0.658625007 0.750609994 0.240899995 0.803129971 0.181030005
0.00796196982 -0.106726065 0.534423828 0.57780081 0.65593946 0.811879992 0.240659997 0.864409983 0.181030005
-0.00815131143 -0.106726065 0.741210938 0.832927763 0.65593946 0.873160005 0.240659997 0.948880017 0.181030005
0.00259087607 -0.106726065 0.459228516 0.505291045 0.658625007 0.245230004 0.702080011 0.291170001 0.642210007
-0.00815131143 -0.106726065 0.459228516 0.505291045 0.658625007 0.245230004 0.769710004 0.291170001 0.709829986
-0.00815131143 -0.106726065 0.649902344 0.74161917 0.658625007 0.245230004 0.837339997 0.312649995 0.777459979
-0.00815131143 -0.106726065 0.561279297 0.618084013 0.658625007 0.245230004 0.904959977 0.301420003 0.845089972
-0.115573183 -0.283972144 0.335693359 0.518718779 0.822443366 0.245230004 0.987479985 0.292389989 0.912710011
-0.00546576455 -0.283972144 0.620361328 0.720134795 1.0480293 0.334829986 0.359549999 0.400299996 0.264279991
-0.00546576455 -0.283972144 0.6015625 0.615398467 0.8358711 0.409049988 0.340270013 0.465000004 0.264279991
-0.00815131143 -0.106726065 0.566650391 0.596599638 0.658625007 0.473749995 0.324149996 0.527989984 0.264279991
-0.0457489677 -0.283972144 0.555908203 0.677166045 0.822443366 0.536740005 0.339040011 0.59829998 0.264279991
-0.0350067802 -0.106726065 0.537109375 0.650310576 0.658625007 0.607050002 0.324149996 0.666170001 0.264279991
0.0321318917 -0.273229957 0.598876953 0.572429717 0.811701179 0.674920022 0.338070005 0.726960003 0.264279991
0.0375029854 -0.0959838703 0.598876953 0.572429717 0.860041022 0.735710025 0.342460006 0.787750006 0.264279991
0.0375029854 -0.283972144 0.598876953 0.572429717 1.0480293 0.796500027 0.359549999 0.848540008 0.264279991
-0.0296356864 -0.0959838703 0.330322266 0.432781249 0.82781446 0.85729003 0.339529991 0.896640003 0.264279991
0.0375029854 -0.106726065 0.357177734 0.387126952 0.645197272 0.277220011 0.173270002 0.312409997 0.11462
-0.00278021768 -0.0959838703 0.373291016 0.422039062 0.634455085 0.321159989 0.172299996 0.359530002 0.11462
-0.0350067802 -0.0959838703 0.494140625 0.607341826 0.849298835 0.905390024 0.34149 0.960600019 0.264279991
-0.0350067802 -0.0959838703 0.494140625 0.607341826 0.849298835 0.334829986 0.444510013 0.390049994 0.367300004
0.0375029854 -0.283972144 0.314208984 0.387126952 1.03728712 0.334829986 0.546559989 0.370029986 0.452270001
0.0375029854 -0.283972144 0.631103516 0.650310576 1.03728712 0.398799986 0.461600006 0.457920015 0.367300004
0.0321318917 -0.106726065 0.886230469 0.859783232 0.645197272 0.368279994 0.173270002 0.446440011 0.11462
0.0321318917 -0.273229957 0.886230469 0.859783232 0.811701179 0.466670007 0.441100001 0.544830024 0.367300004
0.0375029854 -0.283972144 0.886230469 0.859783232 0.8358711 0.466670007 0.524839997 0.544830024 0.448850006
-0.0538056083 -0.283972144 0.614990234 0.679851592 0.8358711 0.553579986 0.524839997 0.615390003 0.448850006
0.0375029854 -0.283972144 0.620361328 0.679851592 0.8358711 0.624140024 0.524839997 0.685949981 0.448850006
0.0375029854 -0.0959838703 0.593505859 0.561687529 0.634455085 0.455199987 0.172299996 0.506259978 0.11462
-0.00815131143 -0.106726065 0.582763672 0.642253935 0.658625007 0.398799986 0.529229999 0.457190007 0.469359994
-0.00815131143 -0.106726065 0.743896484 0.814128935 0.658625007 0.553579986 0.427179992 0.627600014 0.367300004
-0.00815131143 -0.106726065 0.738525391 0.798015654 0.658625007 0.636349976 0.427179992 0.708890021 0.367300004
-0.0135224052 -0.273229957 0.714355469 0.781902373 1.02654493 0.466670007 0.625909984 0.537750006 0.532589972
-0.0242645927 -0.106726065 0.416259766 0.446208984 0.645197272 0.515009999 0.173270002 0.555570006 0.11462
-0.0242645927 -0.106726065 0.416259766 0.446208984 0.860041022 0.334829986 0.632499993 0.375400007 0.554319978
-0.0242645927 -0.283972144 0.416259766 0.553630888 0.822443366 0.334829986 0.715020001 0.385159999 0.640250027
0.0375029854 -0.273229957 0.416259766 0.446208984 0.822443366 0.334829986 0.797540009 0.375400007 0.722769976
0.0375029854 -0.283972144 0.416259766 0.446208984 0.833185554 0.334829986 0.881039977 0.375400007 0.805289984
0.0321318917 -0.0959838703 0.38671875 0.435466796 0.642511725 0.564329982 0.173030004 0.603910029 0.11462
-0.0350067802 -0.0959838703 0.38671875 0.435466796 0.642511725 0.612670004 0.173030004 0.652249992 0.11462
0.0375029854 -0.0959838703 0.531738281 0.575115263 0.634455085 0.661010027 0.172299996 0.713289976 0.11462
0.0375029854 -0.0959838703 0.531738281 0.575115263 0.634455085 0.722039998 0.172299996 0.774320006 0.11462
0.0240752511 -0.283972144 0.515625 0.518718779 0.8358711 0.334829986 0.964779973 0.381989986 0.888790011
-0.0940888077 -0.283972144 0.392089844 0.604656279 1.0480293 0.398799986 0.632260025 0.453770012 0.536979973
-0.088717714 -0.283972144 0.416259766 0.604656279 1.0480293 0.398799986 0.735289991 0.453770012 0.640009999
-0.0618622489 -0.283972144 0.392089844 0.604656279 0.8358711 0.398799986 0.819029987 0.453770012 0.743040025
-0.0350067802 -0.283972144 0.520996094 0.65568167 1.0480293 0.466670007 0.72894001 0.526279986 0.633660018
-0.0108368583 -0.192663565 0.370605469 0.435466796 0.744562507 0.398799986 0.894460022 0.438389987 0.826780021
-0.0108368583 -0.283972144 0.370605469 0.443523437 0.9218086 0.398799986 0.986020029 0.439119995 0.902220011
-0.0296356864 -0.106726065 0.633789062 0.736248076 0.645197272 0.783079982 0.173270002 0.850009978 0.11462
-0.0135224052 -0.106726065 0.636474609 0.704021513 0.645197272 0.858759999 0.173270002 0.92276001 0.11462
0.0321318917 -0.112097159 0.620361328 0.634197295 0.6639961 0.717649996 0.427670002 0.775300026 0.367300004
-0.0269501396 -0.0959838703 0.542480469 0.642253935 0.634455085 0.931509972 0.172299996 0.989899993 0.11462
-0.0135224052 -0.0959838703 0.786865234 0.857097685 0.634455085 0.784049988 0.424980015 0.861970007 0.367300004
-0.0350067802 -0.0959838703 0.531738281 0.642253935 0.811701179 0.870720029 0.441100001 0.929109991 0.367300004
-0.0403778739 -0.0959838703 0.488769531 0.61271292 0.634455085 0.937860012 0.424980015 0.993560016 0.367300004
0.0106475167 -0.283972144 0.545166016 0.690593779 0.822443366 0.694700003 0.523620009 0.757480025 0.448850006
0.00796196982 -0.22757566 0.655273438 0.725505888 0.766046882 0.766229987 0.518490016 0.832189977 0.448850006
-0.0135224052 -0.283972144 0.483398438 0.553630888 0.822443366 0.840939999 0.523620009 0.891269982 0.448850006
-0.0350067802 -0.359167457 0.512939453 0.599285185 0.897638679 0.466670007 0.818289995 0.521149993 0.736689985
-0.0269501396 -0.0959838703 0.440429688 0.53483206 0.860041022 0.466670007 0.904229999 0.515290022 0.82604003
-0.0242645927 -0.0959838703 0.440429688 0.53483206 0.860041022 0.466670007 0.990170002 0.515290022 0.911979973
-0.0269501396 -0.0959838703 0.445800781 0.53483206 0.860041022 0.546500027 0.610769987 0.595130026 0.532589972
-0.00815131143 -0.283972144 0.448486328 0.532146513 0.8358711 0.900020003 0.524839997 0.948400021 0.448850006
-0.00546576455 -0.112097159 0.751953125 0.803386748 0.838556647 0.603879988 0.608820021 0.676909983 0.532589972
0.0375029854 -0.0959838703 0.507568359 0.518718779 0.634455085 0.546500027 0.676199973 0.593659997 0.618529975
-0.00815131143 -0.106726065 0.561279297 0.62076956 0.658625007 0.685660005 0.592459977 0.7421 0.532589972
-0.00815131143 -0.106726065 0.572021484 0.720134795 0.87078321 0.603879988 0.695729971 0.669340014 0.616569996
0.0375029854 -0.0959838703 0.6015625 0.56974417 0.634455085 0.750850022 0.590269983 0.802640021 0.532589972
-0.0564911552 -0.283972144 0.459228516 0.588542998 1.01580274 0.603879988 0.795830011 0.657379985 0.703490019
-0.0269501396 -0.273229957 0.577392578 0.610027373 0.811701179 0.811399996 0.606379986 0.866850019 0.532589972
0.0375029854 -0.0959838703 0.437744141 0.478435546 0.634455085 0.546500027 0.741630018 0.589999974 0.683960021
-0.00546576455 -0.273229957 0.620361328 0.720134795 1.03728712 0.603879988 0.897880018 0.669340014 0.803579986
-0.0242645927 -0.0959838703 0.445800781 0.537517607 0.860041022 0.603879988 0.983820021 0.652740002 0.905629992
-0.0242645927 -0.0959838703 0.445800781 0.537517607 0.860041022 0.67809999 0.694760025 0.726960003 0.616569996
-0.00546576455 -0.106726065 0.993652344 1.03702927 0.860041022 0.735710025 0.694760025 0.829990029 0.616569996
-0.00278021768 -0.283972144 0.937255859 0.996746123 1.03728712 0.67809999 0.796809971 0.768710017 0.702509999
-0.00278021768 -0.22757566 1.14404297 1.22501755 0.980890632 0.777459979 0.791679978 0.888830006 0.702509999
-0.0108368583 -0.106726065 0.808349609 0.846355498 0.744562507 0.875609994 0.600279987 0.952549994 0.532589972
-0.0108368583 -0.283972144 0.708984375 0.83561331 1.0480293 0.67809999 0.899839997 0.75405997 0.804560006
-0.0108368583 -0.184606925 0.819091797 0.908123076 0.822443366 0.838739991 0.691340029 0.921299994 0.616569996
-0.0162079521 -0.283972144 0.921142578 0.951091826 1.0480293 0.777459979 0.894710004 0.863919973 0.799430013
0.0375029854 -0.106726065 0.703613281 0.693279326 0.860041022 0.930050015 0.694760025 0.993070006 0.616569996
0.0375029854 -0.0959838703 0.6875 0.687908232 0.849298835 0.67809999 0.984799981 0.740629971 0.907589972
-0.0135224052 -0.0959838703 0.566650391 0.634197295 0.849298835 0.897580028 0.779720008 0.955229998 0.702509999
0.0160186104 -0.0959838703 0.539794922 0.553630888 0.645197272 0.777459979 0.961120009 0.827790022 0.902459979
-0.0538056083 -0.273229957 0.620361328 0.679851592 0.825128913 0.872680008 0.874450028 0.934480011 0.799430013
-0.0457489677 -0.283972144 0.636474609 0.789959013 0.8358711 0.872680008 0.958190024 0.944490016 0.882200003
-0.00815131143 0.312219262 0.359863281 0.419353515 0.567316413 0.168090001 0.993589997 0.206210002 0.942009985
-0.00815131143 0.312219262 0.359863281 0.419353515 0.575373054 0.957639992 0.233329996 0.995760024 0.181030005
-0.0403778739 0.199426278 0.244384766 0.336101562 0.677423835 0.957149982 0.510429978 0.987699986 0.448850006
-0.00815131143 0.312219262 0.252441406 0.341472656 0.44915235 0.0860499963 0.987240016 0.1171 0.94641
-0.0403778739 0.304162621 0.252441406 0.341472656 0.44915235 0.125850007 0.987240016 0.156890005 0.94641
-0.0403778739 0.18062745 0.319580078 0.443523437 0.572687507 0.546500027 0.801450014 0.586820006 0.749379992
-0.00815131143 0.312219262 0.324951172 0.422039062 0.44109571 0.546500027 0.849300027 0.584869981 0.809199989
-0.0457489677 0.312219262 0.448486328 0.583171904 0.44109571 0.943229973 0.839529991 0.996249974 0.799430013
-0.0403778739 0.207482919 0.335693359 0.465007812 0.545832038 0.546500027 0.906669974 0.588779986 0.857050002
-0.0135224052 0.344445825 0.241699219 0.344158202 0.408869147 0.546500027 0.951590002 0.577790022 0.914420009

-0.0135224052 0.344445825 0.440429688 0.542888701 0.408869147 0.00499999989 0.0421699993 0.0543499999 0.00499999989
-0.00546576455 0.32296145 0.225585938 0.277019531 0.430353522 0.00499999989 0.0890400037 0.0301799998 0.0499200001
-0.00546576455 0.32296145 0.225585938 0.277019531 0.430353522 0.00499999989 0.135920003 0.0301799998 0.0967999995
-0.00546576455 0.32296145 0.225585938 0.277019531 0.430353522 0.00499999989 0.182789996 0.0301799998 0.143669993
-0.00278021768 0.344445825 0.236328125 0.295818359 0.408869147 0.0631100014 0.0421699993 0.0900000036 0.00499999989
-0.0135224052 0.344445825 0.236328125 0.295818359 0.408869147 0.0987500027 0.0421699993 0.125640005 0.00499999989
-0.0350067802 0.314904809 0.284667969 0.39786914 0.44915235 0.0389400013 0.0907500014 0.0751100034 0.0499200001
-0.0350067802 0.314904809 0.284667969 0.39786914 0.44915235 0.0389400013 0.139339998 0.0751100034 0.0985099971
-0.0457489677 0.312219262 0.341064453 0.438152343 0.44915235 0.0838600025 0.0907500014 0.123690002 0.0499200001
-0.00815131143 0.312219262 0.341064453 0.438152343 0.44915235 0.132440001 0.0907500014 0.17227 0.0499200001
-0.0350067802 0.314904809 0.324951172 0.438152343 0.44915235 0.181030005 0.0907500014 0.220860004 0.0499200001
-0.0350067802 0.314904809 0.324951172 0.438152343 0.44915235 0.229609996 0.0907500014 0.269439995 0.0499200001
-0.0457489677 0.438439965 0.249755859 0.379070312 0.27727735 0.134389997 0.0302099995 0.168860003 0.00499999989
-0.0457489677 0.438439965 0.249755859 0.379070312 0.27727735 0.177609995 0.0302099995 0.212070003 0.00499999989
-0.00278021768 0.344445825 0.177246094 0.223308593 0.408869147 0.220819995 0.0421699993 0.241119996 0.00499999989
-0.0403778739 0.454553246 0.249755859 0.373699218 0.228937507 0.249870002 0.0258099996 0.283850014 0.00499999989
-0.0350067802 0.476037621 0.249755859 0.362957031 0.288019538 0.292600006 0.0311799999 0.325590014 0.00499999989
-0.0350067802 0.476037621 0.249755859 0.362957031 0.288019538 0.33434999 0.0311799999 0.367339998 0.00499999989
-0.00278021768 -0.283972144 0.177246094 0.223308593 0.376642585 0.37608999 0.0392399989 0.396389991 0.00499999989
-0.0350067802 -0.273229957 0.308837891 0.422039062 0.2343086 0.405149996 0.0263 0.443509996 0.00499999989
-0.0350067802 -0.326940894 0.249755859 0.362957031 0.288019538 0.452270001 0.0311799999 0.48526001 0.00499999989
-0.0350067802 -0.326940894 0.249755859 0.362957031 0.288019538 0.494010001 0.0311799999 0.527010024 0.00499999989
0.0267607979 -0.0959838703 0.357177734 0.346843749 0.634455085 0.0389400013 0.204769999 0.0704699978 0.147090003
0.0267607979 0.177941903 0.357177734 0.346843749 0.360529304 0.535759985 0.0377800018 0.567290008 0.00499999989
-0.00278021768 0.129602075 0.236328125 0.295818359 0.408869147 0.57604003 0.0421699993 0.602940023 0.00499999989
-0.0135224052 0.129602075 0.236328125 0.295818359 0.408869147 0.611689985 0.0421699993 0.638580024 0.00499999989
-0.0188934989 0.183312997 0.394775391 0.475749999 0.35515821 0.647329986 0.0372899994 0.69058001 0.00499999989
-0.0188934989 0.183312997 0.394775391 0.475749999 0.35515821 0.699339986 0.0372899994 0.74259001 0.00499999989
-0.0188934989 0.0517212078 0.394775391 0.475749999 0.486750007 0.0838600025 0.142759994 0.127110004 0.0985099971
-0.0188934989 0.228967294 0.394775391 0.475749999 0.309503913 0.751339972 0.03314 0.794589996 0.00499999989
-0.0403778739 0.438439965 0.249755859 0.368328124 0.271906257 0.803340018 0.0297200009 0.836820006 0.00499999989
0.0294463448 0.449182153 0.249755859 0.236736327 0.263849616 0.845579982 0.0289900005 0.8671 0.00499999989
0.00796196982 0.414270043 0.249755859 0.277019531 0.3202461 0.875850022 0.0341099985 0.901030004 0.00499999989
0.0133330636 -0.286657691 0.249755859 0.298503906 0.347101569 0.909789979 0.0365500003 0.936919987 0.00499999989
-0.0457489677 0.441125512 0.249755859 0.384441406 0.258478522 0.945670009 0.0285 0.980620027 0.00499999989
-0.0108368583 0.438439965 0.249755859 0.430095702 0.27727735 0.278189987 0.0751300007 0.317290008 0.0499200001
-0.145114198 -0.0261596516 0.193359375 0.419353515 0.424982429 0.32604 0.0885600001 0.364170015 0.0499200001
-0.0135224052 0.403527856 0.341064453 0.411296874 0.422296882 0.372920007 0.0883100033 0.41031 0.0499200001
-0.0403778739 0.161828622 0.367919922 0.502605498 0.591486335 0.135859996 0.152280003 0.181549996 0.0985099971
-0.00278021768 0.312219262 0.187988281 0.234050781 0.567316413 0.00499999989 0.242119998 0.0262800008 0.190549999
-0.00546576455 0.306848168 0.335693359 0.392498046 0.454523444 0.0389400013 0.253839999 0.074620001 0.212520003
-0.0188934989 0.312219262 0.34375 0.424724609 0.44109571 0.419059992 0.0900200009 0.457670003 0.0499200001
-0.0242645927 0.312219262 0.306152344 0.39786914 0.551203132 0.0389400013 0.311699986 0.0751100034 0.261590004
-0.0403778739 -0.0959838703 0.354492188 0.430095702 0.70696485 0.0838600025 0.214780003 0.122960001 0.150509998
-0.0403778739 -0.0959838703 0.354492188 0.430095702 0.70696485 0.0838600025 0.286799997 0.122960001 0.222530007
-0.0403778739 -0.0959838703 0.354492188 0.430095702 0.70696485 0.0838600025 0.358819991 0.122960001 0.294550002
-0.0403778739 -0.0959838703 0.354492188 0.430095702 0.70696485 0.0838600025 0.430839986 0.122960001 0.366569996
-0.0403778739 -0.0959838703 0.354492188 0.430095702 0.70696485 0.0838600025 0.50286001 0.122960001 0.43858999
-0.00278021768 -0.0959838703 0.349121094 0.430095702 0.634455085 0.0838600025 0.568289995 0.122960001 0.510619998
-0.00278021768 -0.0959838703 0.349121094 0.430095702 0.634455085 0.0838600025 0.633719981 0.122960001 0.57604003
-0.0403778739 -0.184606925 0.341064453 0.462322265 0.443781257 0.466430008 0.0902699977 0.508459985 0.0499200001
-0.00815131143 0.183312997 0.373291016 0.432781249 0.357843757 0.517210007 0.0824500024 0.556550026 0.0499200001
-0.00278021768 0.333703637 0.413574219 0.462322265 0.419611335 0.565299988 0.0880699977 0.607330024 0.0499200001
-0.0350067802 -0.36453855 0.247070312 0.360271484 0.371271491 0.0389400013 0.353210002 0.0716900006 0.319449991
-0.0350067802 -0.36453855 0.247070312 0.360271484 0.371271491 0.0389400013 0.394710004 0.0716900006 0.360960007
-0.0242645927 -0.36453855 0.247070312 0.360271484 0.371271491 0.0389400013 0.436210006 0.0716900006 0.402460009
-0.0242645927 -0.36453855 0.247070312 0.360271484 0.371271491 0.0389400013 0.477719992 0.0716900006 0.443960011
-0.0350067802 -0.348425269 0.230957031 0.344158202 0.352472663 0.0389400013 0.517509997 0.070220001 0.485469997
-0.0350067802 0.250451684 0.249755859 0.362957031 0.288019538 0.0389400013 0.551450014 0.0719299987 0.525259972
-0.0350067802 0.250451684 0.400146484 0.513347685 0.288019538 0.616079986 0.0761099979 0.662750006 0.0499200001
-0.0350067802 0.250451684 0.400146484 0.513347685 0.288019538 0.671500027 0.0761099979 0.718169987 0.0499200001
-0.0350067802 -0.326940894 0.335693359 0.448894531 0.288019538 0.726920009 0.0761099979 0.767729998 0.0499200001
0.00259087607 0.0758911297 0.225585938 0.266277343 0.634455085 0.00499999989 0.307550013 0.0292099994 0.249870002
-0.0135224052 0.2235962 0.287353516 0.381755859 0.387384772 0.0389400013 0.594420016 0.0736399963 0.559199989
-0.0430634208 0.2235962 0.287353516 0.384441406 0.387384772 0.0389400013 0.637380004 0.0738800019 0.602169991
-0.0135224052 -0.168493643 0.287353516 0.381755859 0.390070319 0.0389400013 0.680599988 0.0736399963 0.645139992
-0.0430634208 -0.168493643 0.287353516 0.384441406 0.390070319 0.0389400013 0.723810017 0.0738800019 0.688350022
-0.0242645927 -0.273229957 0.351806641 0.443523437 0.27727735 0.776480019 0.0751300007 0.816799998 0.0499200001
-0.0242645927 -0.273229957 0.341064453 0.443523437 0.27727735 0.825559974 0.0751300007 0.865880013 0.0499200001
-0.0350067802 -0.316198707 0.440429688 0.542888701 0.365900397 0.874629974 0.0831900015 0.923979998 0.0499200001
-0.480807543 0.476037621 0 0.362957031 0.288019538 0.0389400013 0.757749975 0.0719299987 0.731559992
-0.421725512 0.476037621 0 0.362957031 0.288019538 0.0389400013 0.791679978 0.0719299987 0.765500009
-0.504977465 0.476037621 0 0.470378906 0.288019538 0.932730019 0.0761099979 0.975499988 0.0499200001
-0.494235277 0.476037621 0 0.448894531 0.290705085 0.0838600025 0.667900026 0.124669999 0.641470015
-0.502291918 0.476037621 0 0.465007812 0.223566413 0.0838600025 0.695980012 0.12613 0.675650001
-0.628512681 0.618371606 0 0.717449248 0.218195319 0.190300003 0.118340001 0.25553 0.0985099971
-0.494235277 0.476037621 0 0.448894531 0.290705085 0.0838600025 0.730159998 0.124669999 0.703729987
-0.402926683 0.476037621 0 0.266277343 0.27727735 0.00499999989 0.340510011 0.0292099994 0.315299988
-0.480807543 0.476037621 0 0.422039062 0.245050788 0.0838600025 0.76019001 0.122220002 0.737909973
-0.410983324 0.476037621 0 0.338787109 0.330988288 0.0389400013 0.829519987 0.0697299987 0.799430013
-0.437838793 0.476037621 0 0.336101562 0.347101569 0.0389400013 0.868830025 0.0694900006 0.837279975
-0.453952074 0.476037621 0 0.513347685 0.288019538 0.190300003 0.152280003 0.236970007 0.126090005
-0.504977465 0.476037621 0 0.470378906 0.288019538 0.0838600025 0.794120014 0.126619995 0.767939985
-0.381442308 0.476037621 0 0.223308593 0.309503913 0.00499999989 0.376399994 0.0252999999 0.348259985
-0.475436449 0.476037621 0 0.411296874 0.309503913 0.0838600025 0.830009997 0.121250004 0.801869988
-0.580172777 0.476037621 0 0.510662138 0.288019538 0.264279991 0.124690004 0.310699999 0.0985099971
-0.494235277 0.476037621 0 0.448894531 0.419611335 0.0838600025 0.875909984 0.124669999 0.837759972
-0.494235277 0.476037621 0 0.448894531 0.288019538 0.0838600025 0.909850001 0.124669999 0.883660018
-0.402926683 0.476037621 0 0.266277343 0.408869147 0.00499999989 0.421319991 0.0292099994 0.384149998
-0.402926683 0.476037621 0 0.266277343 0.408869147 0.00499999989 0.466239989 0.0292099994 0.429069996
-0.402926683 0.476037621 0 0.266277343 0.408869147 0.00499999989 0.511160016 0.0292099994 0.473989993
-0.177340761 0.476037621 0 0.266277343 0.408869147 0.00499999989 0.556089997 0.0292099994 0.518920004
-0.470065355 -0.326940894 0 0.362957031 0.288019538 0.0389400013 0.902769983 0.0719299987 0.87658
-0.421725512 -0.326940894 0 0.362957031 0.288019538 0.0389400013 0.936699986 0.0719299987 0.910520017
-0.44858098 -0.420935035 0 0.328044921 0.382013679 0.0389400013 0.979179978 0.0687600002 0.944450021
-0.419039965 -0.420935035 0 0.328044921 0.382013679 0.0838600025 0.952329993 0.113679998 0.917599976
-0.265963823 0.392785668 0 0.35490039 0.360529304 0.0838600025 0.992850006 0.116120003 0.960080028
-0.137057558 0.239709482 0.0778808594 0.298503906 0.339044929 0.319449991 0.129329994 0.346590012 0.0985099971
-0.413668871 -0.394079566 0 0.260906249 0.357843757 0.00499999989 0.596369982 0.0287200008 0.563839972
-0.472750902 -0.372595191 0 0.405925781 0.333673835 0.355340004 0.128839999 0.392239988 0.0985099971
-0.472750902 -0.372595191 0 0.405925781 0.333673835 0.400999993 0.128839999 0.437900007 0.0985099971
-0.472750902 -0.437048316 0 0.405925781 0.39812696 0.446649998 0.1347 0.483550012 0.0985099971
-0.472750902 -0.359167457 0 0.405925781 0.322931647 0.492300004 0.127859995 0.529209971 0.0985099971
-0.284762651 -0.283972144 0 0.373699218 0.333673835 0.537959993 0.128839999 0.571929991 0.0985099971
-0.284762651 -0.283972144 0 0.373699218 0.333673835 0.580680013 0.128839999 0.614660025 0.0985099971
-0.413668871 -0.281286597 0 0.266277343 0.27727735 0.00499999989 0.629329979 0.0292099994 0.604120016
-0.480807543 -0.283972144 0 0.422039062 0.245050788 0.623409986 0.120779999 0.66178 0.0985099971
-0.44052434 -0.391394019 0 0.341472656 0.35515821 0.670530021 0.130789995 0.701569974 0.0985099971
-0.408297777 -0.447790504 0 0.266277343 0.408869147 0.00499999989 0.674250007 0.0292099994 0.637080014
-0.427096605 -0.289343238 0 0.330730468 0.339044929 0.710319996 0.129329994 0.740390003 0.0985099971
-0.429782152 -0.259802222 0 0.35490039 0.309503913 0.749140024 0.126640007 0.781400025 0.0985099971
-0.381442308 -0.348425269 0 0.223308593 0.31218946 0.00499999989 0.710380018 0.0252999999 0.681999981
-0.472750902 -0.343054175 0 0.405925781 0.304132819 0.79016 0.126149997 0.827059984 0.0985099971
-0.518405199 -0.316198707 0 0.518718779 0.27727735 0.835810006 0.123709999 0.882969975 0.0985099971
-0.504977465 -0.326940894 0 0.470378906 0.288019538 0.891719997 0.124690004 0.934480011 0.0985099971
-0.504977465 -0.326940894 0 0.470378906 0.288019538 0.943229973 0.124690004 0.985989988 0.0985099971
-0.494235277 -0.326940894 0 0.448894531 0.288019538 0.135859996 0.186210006 0.17667 0.160030007
-0.494235277 -0.326940894 0 0.448894531 0.288019538 0.135859996 0.220149994 0.17667 0.193959996
-0.494235277 -0.326940894 0 0.448894531 0.288019538 0.135859996 0.254079998 0.17667 0.227899998
-0.502291918 -0.262487769 0 0.465007812 0.223566413 0.835810006 0.151789993 0.87808001 0.131459996
-0.628512681 -0.359167457 0 0.717449248 0.218195319 0.185420007 0.179869995 0.250640005 0.160030007
-0.628512681 -0.498815894 0 0.717449248 0.357843757 0.185420007 0.220149994 0.250640005 0.187619999
-0.590914965 0.0705200359 0 0.642253935 0.309503913 0.259389997 0.215749994 0.317779988 0.187619999
-0.590914965 0.113488786 0 0.642253935 0.223566413 0.32653001 0.207939997 0.384920001 0.187619999
-0.628512681 0.113488786 0 0.717449248 0.223566413 0.393669993 0.207939997 0.458889991 0.187619999
-0.590914965 -0.106726065 0 0.642253935 0.65593946 0.185420007 0.287530005 0.243809998 0.227899998
-0.757418931 -0.112097159 0 0.803386748 0.838556647 0.25255999 0.304129988 0.325590014 0.227899998
-0.386813402 -0.391394019 0 0.260906249 0.35515821 0.00499999989 0.750419974 0.0287200008 0.718129992
0.0213897042 -0.386022925 0.456542969 0.456951171 0.336359382 0.467649996 0.218199998 0.509190023 0.187619999
-0.472750902 -0.369909644 0 0.405925781 0.333673835 0.135859996 0.292169988 0.172759995 0.261839986
-0.518405199 -0.316198707 0 0.518718779 0.27727735 0.517939985 0.212819993 0.565100014 0.187619999
-0.462008715 0.476037621 0 0.384441406 0.317560554 0.135859996 0.328790009 0.170809999 0.299919993
-0.408297777 0.476037621 0 0.277019531 0.322931647 0.00499999989 0.787530005 0.0301799998 0.758170009
-0.628512681 0.618371606 0 0.717449248 0.35515821 0.573849976 0.219899997 0.639069974 0.187619999
-0.660739243 0.607629418 0 0.362957031 0.288019538 0.135859996 0.362729996 0.168860003 0.336540014
-0.241793886 0.607629418 0 0.362957031 0.288019538 0.135859996 0.39666 0.168860003 0.370480001
-0.494235277 0.476037621 0 0.448894531 0.288019538 0.135859996 0.430599988 0.17667 0.404410005
-0.408297777 0.476037621 0 0.298503906 0.333673835 0.135859996 0.468679994 0.163000003 0.438349992
-0.537204027 0.476037621 0 0.53483206 0.382013679 0.185420007 0.330009997 0.234040007 0.29528001
-0.384127855 -0.289343238 0 0.317302734 0.293390632 0.135859996 0.503109992 0.16471 0.476440012
-0.392184496 0.497521996 0 0.39786914 0.298761725 0.135859996 0.538020015 0.172030002 0.510860026
-0.486178637 -0.372595191 0 0.432781249 0.336359382 0.135859996 0.576349974 0.1752 0.545769989
-0.456637621 -0.348425269 0 0.373699218 0.31218946 0.135859996 0.612479985 0.169829994 0.584100008
-0.464694262 -0.359167457 0 0.338787109 0.322931647 0.135859996 0.649590015 0.166659996 0.620230019
-0.494235277 0.486779809 0 0.448894531 0.336359382 0.135859996 0.687919974 0.17667 0.65733999
-0.494235277 0.476037621 0 0.448894531 0.433039069 0.135859996 0.735040009 0.17667 0.695670009
-0.494235277 0.476037621 0 0.448894531 0.476007819 0.135859996 0.786069989 0.17667 0.742789984
-0.56943059 -0.369909644 0 0.599285185 0.365900397 0.185420007 0.371030003 0.239899993 0.337760001
-0.44858098 -0.383337379 0 0.357585937 0.390070319 0.135859996 0.829280019 0.168369994 0.793820024
-0.0457489677 -0.0959838703 0 0.131999999 0.143000007 0.00499999989 0.808529973 0.0172400009 0.79527998
-0.435153246 0.476037621 0 0.357585937 0.371271491 0.135859996 0.870779991 0.168369994 0.837029994
-0.419039965 0.476037621 0 0.260906249 0.35515821 0.00499999989 0.848569989 0.0287200008 0.816280007
-0.494235277 0.476037621 0 0.448894531 0.39812696 0.135859996 0.914730012 0.17667 0.878539979
-0.456637621 -0.348425269 0 0.373699218 0.309503913 0.135859996 0.950619996 0.169829994 0.922479987
-0.462008715 -0.4075073 0 0.357585937 0.368585944 0.135859996 0.99188 0.168369994 0.95836997
-0.429782152 -0.4075073 0 0.357585937 0.368585944 0.185420007 0.412290007 0.217930004 0.378780007
-0.590914965 -0.4075073 0 0.561687529 0.368585944 0.185420007 0.453550011 0.236479998 0.420040011
-0.381442308 0.476037621 0 0.260906249 0.35515821 0.00499999989 0.888610005 0.0287200008 0.856320024
-0.209567323 0.465295434 0 0.217937499 0.239679694 0.00499999989 0.918150008 0.0248099994 0.89635998
-0.445895433 -0.375280738 0 0.422039062 0.411554694 0.185420007 0.498710006 0.223790005 0.461299986
-0.472750902 -0.273229957 0 0.473064452 0.333673835 0.647819996 0.217950001 0.690829992 0.187619999
-0.437838793 0.414270043 0 0.403240234 0.435724616 0.185420007 0.546079993 0.222080007 0.506460011
-0.735934556 -0.324255347 0 0.99943167 0.35515821 0.699580014 0.219899997 0.790440023 0.187619999
-0.475436449 0.476037621 0 0.994060576 0.309503913 0.799189985 0.215749994 0.889559984 0.187619999
-0.475436449 0.486779809 0 0.994060576 0.223566413 0.898310006 0.207939997 0.988680005 0.187619999
-0.475436449 -0.273229957 0 0.994060576 0.223566413 0.33434999 0.248219997 0.424710006 0.227899998
-0.480807543 0.476037621 0 1.0048027 0.304132819 0.433470011 0.255549997 0.524810016 0.227899998
-0.475436449 0.476037621 0 0.994060576 0.309503913 0.33434999 0.28411001 0.424710006 0.255980015
-0.475436449 -0.369909644 0 0.994060576 0.365900397 0.433470011 0.296559989 0.52384001 0.263300002
-0.437838793 0.476037621 0 0.333416015 0.352472663 0.185420007 0.585870028 0.215729997 0.553830028
-0.443209887 0.476037621 0 0.328044921 0.352472663 0.185420007 0.625670016 0.215240002 0.593620002
-0.370700121 0.478723168 0 0.201824218 0.427667975 0.00499999989 0.964779973 0.0233500004 0.925899982
-0.445895433 0.476037621 0 0.352214843 0.352472663 0.185420007 0.665459991 0.217439994 0.633419991
-0.432467699 0.476037621 0 0.325359374 0.347101569 0.185420007 0.704770029 0.215000004 0.673210025
-0.443209887 0.476037621 0 0.303874999 0.352472663 0.185420007 0.744560003 0.213039994 0.712520003
-0.462008715 0.476037621 0 0.341472656 0.433039069 0.185420007 0.791679978 0.216460004 0.752309978
-0.432467699 0.481408715 0 0.325359374 0.427667975 0.185420007 0.838310003 0.215000004 0.799430013
-0.488864183 0.481408715 0 0.438152343 0.347101569 0.185420007 0.877619982 0.225250006 0.846059978
-0.381442308 0.481408715 0 0.274333984 0.347101569 0.185420007 0.91693002 0.210360005 0.885370016
-0.400241137 0.476037621 0 0.263591796 0.387384772 0.185420007 0.959890008 0.209380001 0.924679995
-0.44858098 0.481408715 0 0.35490039 0.341730475 0.533559978 0.258969992 0.565829992 0.227899998
-0.435153246 0.478723168 0 0.328044921 0.344416022 0.533559978 0.298029989 0.563390017 0.266719997
-0.00546576455 -0.101354972 0.381347656 0.475749999 0.7499336 0.574580014 0.296079993 0.617829978 0.227899998
-0.00546576455 -0.0986694172 0.303466797 0.39786914 0.586115241 0.62658 0.281179994 0.662750006 0.227899998
-0.0403778739 -0.101354972 0.537109375 0.661052763 0.7499336 0.671500027 0.296079993 0.731599987 0.227899998
-0.0403778739 -0.101354972 0.427001953 0.553630888 0.7499336 0.740350008 0.296079993 0.790679991 0.227899998
0.00796196982 0.298791528 0.314208984 0.360271484 0.411554694 0.799430013 0.265309989 0.832189977 0.227899998
-0.00278021768 -0.184606925 0.314208984 0.360271484 0.411554694 0.840939999 0.265309989 0.873690009 0.227899998
-0.00546576455 -0.106726065 0.657958984 0.712078154 0.755304694 0.882439971 0.296559989 0.947179973 0.227899998
-0.0108368583 -0.104040518 0.529052734 0.593914092 0.591486335 0.25255999 0.365660012 0.306549996 0.311879992
-0.0457489677 -0.0959838703 0.913085938 0.131999999 0.143000007 0.00499999989 0.808529973 0.0172400009 0.79527998
-0.0457489677 -0.0959838703 0.913085938 0.131999999 0.143000007 0.00499999989 0.808529973 0.0172400009 0.79527998
0.193264723 -0.289343238 0.582763672 0.290447265 0.282648444 0.185420007 0.993340015 0.211820006 0.967649996
-0.0162079521 -0.109411612 0.464599609 0.548259795 0.658625007 0.25255999 0.433279991 0.302399993 0.373409986
-0.0188934989 -0.109411612 0.464599609 0.548259795 0.658625007 0.25255999 0.500909984 0.302399993 0.441040009
-0.0188934989 -0.109411612 0.464599609 0.548259795 0.658625007 0.25255999 0.568539977 0.302399993 0.508660018
0.0160186104 -0.241003394 0.249755859 0.244792968 0.763361335 0.955929995 0.297300011 0.978179991 0.227899998
-0.0457489677 -0.0959838703 0.913085938 0.131999999 0.143000007 0.00499999989 0.808529973 0.0172400009 0.79527998
-0.0457489677 -0.0959838703 0.913085938 0.131999999 0.143000007 0.00499999989 0.808529973 0.0172400009 0.79527998
-0.0457489677 -0.0959838703 0.913085938 0.131999999 0.143000007 0.00499999989 0.808529973 0.0172400009 0.79527998
-0.0457489677 -0.0959838703 0.913085938 0.131999999 0.143000007 0.00499999989 0.808529973 0.0172400009 0.79527998
-0.0457489677 -0.0959838703 0.913085938 0.131999999 0.143000007 0.00499999989 0.808529973 0.0172400009 0.79527998
0.0213897042 0.435754418 0.249755859 0.301189452 0.279962897 0.799430013 0.298519999 0.826810002 0.273070008
-0.0994599015 0.435754418 0.249755859 0.491863281 0.27727735 0.25255999 0.601499975 0.29727 0.576290011
-0.0457489677 -0.0959838703 0.539794922 0.671794951 0.798273444 0.315299988 0.384460002 0.376379997 0.311879992
0.0267607979 0.250451684 0.249755859 0.236736327 0.271906257 0.00499999989 0.997250021 0.0265200008 0.972530007
-0.0484345146 -0.0959838703 0.639160156 0.74161917 0.798273444 0.385129988 0.384460002 0.452549994 0.311879992
-0.0484345146 -0.0959838703 0.679443359 0.763103545 0.798273444 0.461299986 0.384460002 0.530669987 0.311879992
-0.0511200614 -0.0959838703 0.351806641 0.443523437 0.798273444 0.25255999 0.681819975 0.292879999 0.609250009
-0.0457489677 -0.0959838703 0.913085938 0.131999999 0.143000007 0.00499999989 0.808529973 0.0172400009 0.79527998
-0.067233339 -0.106726065 0.614990234 0.74161917 0.819757819 0.385129988 0.466729999 0.452549994 0.392210007
-0.0457489677 -0.0959838703 0.913085938 0.131999999 0.143000007 0.00499999989 0.808529973 0.0172400009 0.79527998
-0.0511200614 -0.0959838703 0.695556641 0.832927763 0.798273444 0.539420009 0.384460002 0.615140021 0.311879992
-0.0699188858 -0.0959838703 0.628417969 0.74967581 0.809015632 0.461299986 0.465750009 0.529449999 0.392210007
-0.12631537 -0.0959838703 0.209472656 0.491863281 0.809015632 0.25255999 0.763119996 0.29727 0.68957001
-0.0457489677 -0.0959838703 0.539794922 0.671794951 0.798273444 0.315299988 0.464780003 0.376379997 0.392210007
0.0106475167 -0.0959838703 0.539794922 0.583171904 0.798273444 0.25255999 0.843439996 0.305570006 0.77086997
0.0106475167 -0.0959838703 0.451171875 0.513347685 0.79290235 0.25255999 0.923269987 0.299230009 0.851189971
-0.0484345146 -0.0959838703 0.537109375 0.674480498 0.798273444 0.623899996 0.384460002 0.68520999 0.311879992
0.0106475167 -0.0959838703 0.499511719 0.542888701 0.798273444 0.315299988 0.545099974 0.364659995 0.472530007
-0.0376923271 -0.0959838703 0.456542969 0.572429717 0.798273444 0.315299988 0.625419974 0.367339998 0.552850008
0.0106475167 -0.0959838703 0.539794922 0.564373076 0.798273444 0.315299988 0.705739975 0.366609991 0.633170009
-0.0108368583 -0.106726065 0.582763672 0.650310576 0.819757819 0.315299988 0.788020015 0.374419987 0.713500023
0.00527642295 -0.0959838703 0.209472656 0.242107421 0.798273444 0.315299988 0.868340015 0.337309986 0.795769989
0.0106475167 -0.0959838703 0.539794922 0.618084013 0.798273444 0.315299988 0.948660016 0.371490002 0.87608999
-0.0484345146 -0.0959838703 0.499511719 0.631511748 0.798273444 0.693960011 0.384460002 0.751380026 0.311879992
0.0106475167 -0.0959838703 0.623046875 0.652996123 0.798273444 0.760129988 0.384460002 0.819490016 0.311879992
0.0106475167 -0.0959838703 0.539794922 0.564373076 0.798273444 0.828239977 0.384460002 0.87954998 0.311879992
-0.00815131143 -0.0959838703 0.480712891 0.542888701 0.798273444 0.888300002 0.384460002 0.937650025 0.311879992
-0.0135224052 -0.106726065 0.582763672 0.65568167 0.819757819 0.385129988 0.549009979 0.444730014 0.474480003
0.0106475167 -0.0959838703 0.539794922 0.561687529 0.798273444 0.385129988 0.629329979 0.436190009 0.556760013
0.0106475167 -0.0959838703 0.499511719 0.545574248 0.798273444 0.94641 0.384460002 0.995999992 0.311879992
-0.0457489677 -0.0959838703 0.913085938 0.131999999 0.143000007 0.00499999989 0.808529973 0.0172400009 0.79527998
-0.0135224052 -0.0959838703 0.448486328 0.524089873 0.798273444 0.385129988 0.70964998 0.432770014 0.637080014
-0.0296356864 -0.0959838703 0.456542969 0.553630888 0.798273444 0.385129988 0.789969981 0.435460001 0.717400014
-0.0457489677 -0.0959838703 0.499511719 0.634197295 0.798273444 0.385129988 0.870289981 0.442779988 0.797720015
-0.0162079521 -0.122839347 0.612304688 0.687908232 0.843927741 0.385129988 0.954770029 0.447659999 0.878050029
-0.0430634208 -0.0959838703 0.499511719 0.636882842 0.798273444 0.538200021 0.464780003 0.596099973 0.392210007
-0.0162079521 -0.0959838703 0.604248047 0.677166045 0.798273444 0.604849994 0.464780003 0.666410029 0.392210007
-0.00815131143 -0.0959838703 0.598876953 0.661052763 0.809015632 0.675170004 0.465750009 0.73526001 0.392210007
-0.0645477921 -0.0959838703 0.209472656 0.379070312 0.978205085 0.461299986 0.562430024 0.495759994 0.473509997
-0.0457489677 -0.0959838703 0.499511719 0.634197295 0.978205085 0.504509985 0.562430024 0.562170029 0.473509997
-0.0188934989 -0.106726065 0.459228516 0.542888701 0.822443366 0.570919991 0.548269987 0.620270014 0.473509997
-0.0188934989 -0.106726065 0.354492188 0.451580077 0.822443366 0.629019976 0.548269987 0.670080006 0.473509997
0.00527642295 -0.275915504 0.456542969 0.489177734 0.991632819 0.504509985 0.660329998 0.548979998 0.570190012
-0.00546576455 -0.0959838703 0.209472656 0.301189452 0.811701179 0.461299986 0.643980026 0.488680005 0.570190012
-0.00546576455 -0.106726065 0.435058594 0.491863281 0.819757819 0.678830028 0.548030019 0.723540008 0.473509997
-0.0188934989 -0.106726065 0.459228516 0.542888701 0.639826179 0.25255999 0.989189982 0.301910013 0.931029975
0.00796196982 -0.275915504 0.456542969 0.510662138 0.988947272 0.557730019 0.660090029 0.604160011 0.570190012
-0.0403778739 -0.275915504 0.416259766 0.537517607 0.798273444 0.744009972 0.464780003 0.792879999 0.392210007
-0.0188934989 -0.106726065 0.453857422 0.532146513 0.809015632 0.80163002 0.465750009 0.850009978 0.392210007
-0.0188934989 -0.106726065 0.354492188 0.451580077 0.639826179 0.858759999 0.450370014 0.899810016 0.392210007
-0.0188934989 -0.289343238 0.34375 0.443523437 0.991632819 0.504509985 0.758229971 0.544830024 0.668089986
0.00527642295 -0.275915504 0.456542969 0.489177734 0.809015632 0.908559978 0.465750009 0.953040004 0.392210007
-0.0188934989 -0.106726065 0.405517578 0.48380664 0.819757819 0.73229003 0.548030019 0.776279986 0.473509997
0.00527642295 -0.0959838703 0.209472656 0.236736327 0.618341804 0.346060008 0.851979971 0.36759001 0.795769989
0.00527642295 -0.0959838703 0.416259766 0.494548827 0.618341804 0.785030007 0.529720008 0.829990029 0.473509997
-0.0403778739 -0.0959838703 0.416259766 0.537517607 0.798273444 0.838739991 0.546079993 0.887610018 0.473509997
0.00527642295 -0.275915504 0.456542969 0.486492187 0.798273444 0.89635998 0.546079993 0.94058001 0.473509997
-0.0430634208 -0.0959838703 0.416259766 0.53483206 0.618341804 0.612909973 0.626399994 0.661530018 0.570190012
-0.0188934989 -0.286657691 0.333007812 0.44083789 0.99968946 0.504509985 0.856869996 0.544589996 0.765990019
-0.0162079521 -0.106726065 0.456542969 0.53483206 0.639826179 0.612909973 0.692319989 0.661530018 0.634150028
-0.0269501396 -0.0959838703 0.572021484 0.671794951 0.618341804 0.67027998 0.626399994 0.731360018 0.570190012
-0.00278021768 -0.275915504 0.461914062 0.52677542 0.809015632 0.612909973 0.773620009 0.66079998 0.700070024
-0.0188934989 -0.286657691 0.389404297 0.48380664 0.819757819 0.949339986 0.548030019 0.993319988 0.473509997
-0.0188934989 -0.106726065 0.512939453 0.601970732 0.639826179 0.67027998 0.692319989 0.725009978 0.634150028
-0.0269501396 -0.0959838703 0.335693359 0.430095702 0.618341804 0.504509985 0.920830011 0.543609977 0.86461997
-0.00278021768 -0.106726065 0.435058594 0.48380664 0.629083991 0.504509985 0.985769987 0.548489988 0.928579986
-0.0188934989 -0.275915504 0.537109375 0.61271292 0.809015632 0.67027998 0.773620009 0.725979984 0.700070024
-0.0403778739 -0.275915504 0.432373047 0.556316435 0.798273444 0.67027998 0.85394001 0.720860004 0.781369984
-0.00546576455 -0.275915504 0.563964844 0.61271292 0.798273444 0.67027998 0.934260011 0.725979984 0.861689985
-0.0188934989 -0.106726065 0.633789062 0.709392607 0.629083991 0.733759999 0.691340029 0.79825002 0.634150028
-0.0645477921 -0.0959838703 0.209472656 0.379070312 0.811701179 0.461299986 0.725520015 0.495759994 0.651730001
-0.00278021768 -0.106726065 0.435058594 0.48380664 0.822443366 0.557730019 0.742609978 0.601719975 0.667840004
-0.0162079521 -0.106726065 0.456542969 0.53483206 0.822443366 0.612909973 0.856130004 0.661530018 0.781369984
-0.00278021768 -0.106726065 0.435058594 0.48380664 0.822443366 0.557730019 0.825129986 0.601719975 0.750360012
-0.0188934989 -0.106726065 0.633789062 0.709392607 0.822443366 0.734740019 0.774839997 0.79922998 0.700070024
0.0133330636 -0.324255347 0.515625 0.57780081 0.811701179 0.807980001 0.773859978 0.860509992 0.700070024
0.00259087607 -0.106726065 0.507568359 0.561687529 0.87078321 0.734740019 0.861750007 0.78579998 0.782589972
-0.0135224052 -0.106726065 0.574707031 0.661052763 0.87078321 0.794550002 0.861750007 0.854650021 0.782589972
-0.0269501396 -0.0959838703 0.609619141 0.720134795 0.806330085 0.869260013 0.773370028 0.93471998 0.700070024
-0.0457489677 -0.0959838703 0.829833984 0.959148467 0.849298835 0.863399982 0.859799981 0.950590014 0.782589972
-0.0296356864 -0.0959838703 0.609619141 0.720134795 0.959406257 0.863399982 0.954770029 0.928870022 0.867550015

-0.00278021768 -0.273229957 0.725097656 0.776531279 1.02654493 0.00499999989 0.0983199999 0.0755899996 0.00499999989
-0.0350067802 -0.106726065 0.872802734 0.96451956 0.645197272 0.0843499973 0.0636499971 0.172030002 0.00499999989
-0.0188934989 -0.283972144 0.510253906 0.593914092 0.82781446 0.00499999989 0.181329995 0.0589900017 0.106069997
-0.00546576455 -0.273229957 0.751953125 0.803386748 0.99968946 0.0843499973 0.162290007 0.15738 0.0714100003
-0.00815131143 -0.273229957 0.582763672 0.642253935 0.825128913 0.00499999989 0.264090002 0.0633900017 0.18908
-0.00815131143 -0.283972144 0.628417969 0.717449248 1.0936836 0.00499999989 0.371270001 0.070220001 0.27184999
-0.00815131143 -0.283972144 0.502197266 0.585857451 0.905695319 0.00499999989 0.461360008 0.0582600012 0.379020005
0.0375029854 -0.0959838703 0.523681641 0.548259795 0.806330085 0.00499999989 0.542410016 0.0548399985 0.469110012
0.0401885323 -0.273229957 0.523681641 0.513347685 0.811701179 0.00499999989 0.623960018 0.05167 0.550170004
-0.0188934989 -0.0959838703 0.523681641 0.604656279 0.806330085 0.00499999989 0.705009997 0.0599699989 0.631709993
-0.0242645927 -0.273229957 0.494140625 0.583171904 1.02654493 0.00499999989 0.806089997 0.0580199994 0.712759972
-0.0457489677 -0.112097159 0.561279297 0.66373831 0.841242194 0.00499999989 0.890309989 0.0653399974 0.813839972
-0.0296356864 -0.273229957 0.743896484 0.82755667 1.02654493 0.166130006 0.164729998 0.241370007 0.0714100003
-0.00278021768 -0.283972144 0.81640625 0.865154326 0.994318366 0.250120014 0.161799997 0.328770012 0.0714100003
0.00259087607 -0.283972144 0.821777344 0.854412138 0.817072272 0.337520003 0.145689994 0.415190011 0.0714100003
-0.0162079521 -0.0959838703 0.590820312 0.677166045 0.806330085 0.00499999989 0.971369982 0.0665600002 0.898069978
0.00259087607 -0.273229957 0.55859375 0.639568388 0.806330085 0.0843499973 0.243340001 0.14249 0.170039997
-0.0269501396 -0.283972144 0.625732422 0.70670706 0.994318366 0.0843499973 0.34149 0.148589998 0.25108999
-0.0269501396 -0.283972144 0.55859375 0.636882842 0.817072272 0.0843499973 0.423519999 0.142240003 0.349240005
-0.00278021768 -0.117468253 0.510253906 0.567058623 0.843927741 0.0843499973 0.507990003 0.135900006 0.431270003
-0.0188934989 -0.273229957 0.437744141 0.505291045 0.817072272 0.0843499973 0.590020001 0.130280003 0.515739977
-0.0188934989 -0.0959838703 0.593505859 0.669109404 0.806330085 0.0843499973 0.671079993 0.145170003 0.597769976
-0.0135224052 -0.0959838703 0.547851562 0.618084013 0.639826179 0.180779994 0.0631700009 0.236970007 0.00499999989
-9.46707441e-05 -0.112097159 0.636474609 0.679851592 0.838556647 0.0843499973 0.755060017 0.146149993 0.678830028
0.00527642295 -0.106726065 0.55859375 0.585857451 0.87078321 0.0843499973 0.841970026 0.137610003 0.762809992
-0.0269501396 -0.0959838703 0.593505859 0.690593779 0.806330085 0.0843499973 0.923030019 0.147129998 0.849730015
-0.0296356864 -0.273229957 0.47265625 0.57780081 1.02654493 0.423949987 0.164729998 0.476469994 0.0714100003
-0.0188934989 -0.106726065 0.510253906 0.591228545 0.650568366 0.0843499973 0.98992002 0.13809 0.930779994
0.00259087607 -0.273229957 0.555908203 0.604656279 0.819757819 0.485219985 0.145930007 0.540189981 0.0714100003
-0.00815131143 -0.106726065 0.486083984 0.540203154 0.658625007 0.548950016 0.131280005 0.598049998 0.0714100003
-0.12631537 -0.283972144 0.303466797 0.435466796 1.01580274 0.606809974 0.163749993 0.646390021 0.0714100003
-0.00546576455 -0.112097159 0.751953125 0.806072295 0.838556647 0.655149996 0.147640005 0.728429973 0.0714100003
-0.00546576455 -0.106726065 0.496826172 0.548259795 0.658625007 0.737179995 0.131280005 0.787020028 0.0714100003
-0.00278021768 -0.106726065 0.496826172 0.545574248 0.658625007 0.795769989 0.131280005 0.845369995 0.0714100003
0.0375029854 -0.0959838703 0.555908203 0.580486357 0.806330085 0.854120016 0.144710004 0.906889975 0.0714100003
0.0375029854 -0.273229957 0.598876953 0.604656279 1.02654493 0.915639997 0.164729998 0.970610023 0.0714100003
-0.00278021768 -0.112097159 0.649902344 0.70670706 0.838556647 0.166130006 0.248710006 0.230379999 0.172480002
0.0375029854 -0.0959838703 0.824462891 0.79264456 0.806330085 0.239130005 0.245780006 0.311190009 0.172480002
0.0375029854 -0.0959838703 0.692871094 0.661052763 0.634455085 0.245719999 0.0626799986 0.305819988 0.00499999989
-0.0135224052 -0.27860105 0.649902344 0.709392607 0.819757819 0.239130005 0.328060001 0.303620011 0.253540009
-0.00546576455 -0.114782706 0.668701172 0.725505888 0.846613288 0.312370002 0.330500007 0.378329992 0.253540009
-0.00546576455 -0.114782706 0.668701172 0.725505888 0.846613288 0.387080014 0.330500007 0.453040004 0.253540009
-0.00546576455 -0.114782706 0.668701172 0.725505888 0.846613288 0.461789995 0.330500007 0.527740002 0.253540009
0.0375029854 -0.0959838703 0.547851562 0.567058623 1.00506055 0.166130006 0.347829998 0.217680007 0.256460011
0.0106475167 -0.0959838703 0.499511719 0.542888701 0.978205085 0.166130006 0.444510013 0.215489998 0.355589986
-0.0269501396 -0.101354972 0.663330078 0.74967581 0.803644538 0.319940001 0.245539993 0.388090014 0.172480002
0.0106475167 -0.0959838703 0.451171875 0.513347685 0.975519538 0.166130006 0.54095 0.212799996 0.452270001
-0.0135224052 -0.106726065 0.531738281 0.601970732 0.819757819 0.166130006 0.623220026 0.220860004 0.548699975
-0.0188934989 -0.106726065 0.499511719 0.56974417 0.819757819 0.166130006 0.705500007 0.217930004 0.630980015
0.00527642295 -0.0959838703 0.209472656 0.242107421 0.798273444 0.166130006 0.785820007 0.188140005 0.713249981
-0.0645477921 -0.0959838703 0.209472656 0.379070312 0.978205085 0.166130006 0.882499993 0.20059 0.793569982
-0.0323212333 -0.106726065 0.416259766 0.478435546 0.809015632 0.166130006 0.963800013 0.209629998 0.890250027
-0.0350067802 -0.0986694172 0.819091797 0.908123076 0.800958991 0.39684999 0.245289996 0.479400009 0.172480002
0.0106475167 -0.0959838703 0.797607422 0.838298857 0.798273444 0.488150001 0.245049998 0.564360023 0.172480002
-0.0242645927 -0.0959838703 0.655273438 0.714763701 0.798273444 0.573119998 0.245049998 0.638090014 0.172480002
0.0106475167 -0.0959838703 0.456542969 0.529460967 0.975519538 0.239130005 0.424490005 0.287259996 0.335810006
0.0375029854 -0.0959838703 0.717041016 0.685222685 1.00506055 0.239130005 0.523620009 0.301420003 0.432249993
-0.0457489677 -0.106726065 0.464599609 0.599285185 0.978205085 0.239130005 0.620289981 0.293610007 0.531369984
0.0106475167 -0.275915504 0.539794922 0.561687529 0.978205085 0.239130005 0.716970026 0.290190011 0.628050029
-0.0457489677 -0.0959838703 0.539794922 0.671794951 0.798273444 0.64684999 0.245049998 0.707920015 0.172480002
0.0106475167 -0.0959838703 0.539794922 0.583171904 0.798273444 0.716669977 0.245049998 0.769689977 0.172480002
0.0106475167 -0.0959838703 0.539794922 0.583171904 0.798273444 0.778439999 0.245049998 0.831449986 0.172480002
0.0106475167 -0.0959838703 0.451171875 0.513347685 0.79290235 0.840210021 0.244560003 0.886870027 0.172480002
-0.0484345146 -0.238317847 0.534423828 0.652996123 0.940607429 0.239130005 0.810239971 0.298489988 0.724730015
0.0106475167 -0.0959838703 0.499511719 0.542888701 0.798273444 0.895630002 0.245049998 0.944980025 0.172480002
-0.0376923271 -0.0959838703 0.676757812 0.795330107 0.803644538 0.536490023 0.326590002 0.608799994 0.253540009
-0.0296356864 -0.106726065 0.467285156 0.548259795 0.819757819 0.239130005 0.892509997 0.288969994 0.817990005
0.0106475167 -0.0959838703 0.539794922 0.564373076 0.798273444 0.239130005 0.972829998 0.290439993 0.900259972
0.0106475167 -0.0959838703 0.539794922 0.564373076 0.967462897 0.312370002 0.426200002 0.363680005 0.338250011
0.0106475167 -0.0959838703 0.456542969 0.529460967 0.803644538 0.617550015 0.326590002 0.665679991 0.253540009
-0.0350067802 -0.101354972 0.526367188 0.593914092 0.803644538 0.674430013 0.326590002 0.728429973 0.253540009
0.0106475167 -0.0959838703 0.623046875 0.652996123 0.798273444 0.737179995 0.326110005 0.796540022 0.253540009
0.0106475167 -0.0959838703 0.539794922 0.564373076 0.798273444 0.805289984 0.326110005 0.856599987 0.253540009
-0.0135224052 -0.106726065 0.582763672 0.65568167 0.819757819 0.865350008 0.328060001 0.924960017 0.253540009
0.0106475167 -0.0959838703 0.539794922 0.561687529 0.798273444 0.933709979 0.326110005 0.98477 0.253540009
0.0106475167 -0.0959838703 0.499511719 0.545574248 0.798273444 0.312370002 0.506529987 0.361970007 0.433959991
-0.0135224052 -0.106726065 0.539794922 0.601970732 0.819757819 0.372429997 0.412779987 0.427159995 0.338250011
-0.0296356864 -0.0959838703 0.456542969 0.553630888 0.798273444 0.312370002 0.586849988 0.362699986 0.514280021
-0.0457489677 -0.106726065 0.464599609 0.599285185 0.809015632 0.435909986 0.411799997 0.490390003 0.338250011
-0.0135224052 -0.0959838703 0.639160156 0.709392607 0.798273444 0.499139994 0.410820007 0.563629985 0.338250011
-0.0430634208 -0.0959838703 0.499511719 0.636882842 0.798273444 0.572380006 0.410820007 0.630280018 0.338250011
0.0106475167 -0.238317847 0.547851562 0.607341826 0.940607429 0.372429997 0.506039977 0.427639991 0.420529991
-9.46707441e-05 -0.0959838703 0.526367188 0.559001982 0.798273444 0.312370002 0.667169988 0.363189995 0.594600022
0.0106475167 -0.0959838703 0.751953125 0.773845732 0.798273444 0.63902998 0.410820007 0.709379971 0.338250011
0.0106475167 -0.238317847 0.762695312 0.822185576 0.940607429 0.436399996 0.506039977 0.511139989 0.420529991
-0.0376923271 -0.0959838703 0.649902344 0.74161917 0.798273444 0.718129992 0.410820007 0.785549998 0.338250011
0.0106475167 -0.0959838703 0.746582031 0.776531279 0.798273444 0.794309974 0.410820007 0.864899993 0.338250011
0.0106475167 -0.0959838703 0.539794922 0.583171904 0.798273444 0.873650014 0.410820007 0.926670015 0.338250011
-0.0135224052 -0.106726065 0.531738281 0.601970732 0.819757819 0.935419977 0.412779987 0.990140021 0.338250011
0.0106475167 -0.106726065 0.770751953 0.816814482 0.819757819 0.51989001 0.495050013 0.594150007 0.420529991
-0.0430634208 -0.0959838703 0.539794922 0.615398467 0.798273444 0.602900028 0.493099988 0.658850014 0.420529991
-0.0162079521 -0.106726065 0.416259766 0.499919921 0.639826179 0.31457001 0.0631700009 0.360020012 0.00499999989
-0.0108368583 -0.106726065 0.461914062 0.532146513 0.825128913 0.312370002 0.749930024 0.36074999 0.674920022
0.00796196982 -0.0959838703 0.459228516 0.510662138 0.618341804 0.368770003 0.061209999 0.415190011 0.00499999989
0.00796196982 -0.0959838703 0.311523438 0.392498046 0.618341804 0.423949987 0.061209999 0.459630013 0.00499999989
-0.0457489677 -0.222204581 0.475341797 0.593914092 0.744562507 0.372429997 0.581480026 0.426420003 0.513790011
-0.0215790458 -0.106726065 0.416259766 0.499919921 0.639826179 0.468380004 0.0631700009 0.513830006 0.00499999989
-0.0457489677 -0.0959838703 0.531738281 0.666423857 0.62102735 0.522580028 0.0614599995 0.583159983 0.00499999989
-0.0376923271 -0.106726065 0.373291016 0.470378906 0.639826179 0.591910005 0.0631700009 0.634679973 0.00499999989
0.00796196982 -0.0959838703 0.459228516 0.489177734 0.618341804 0.643429995 0.061209999 0.687900007 0.00499999989
0.00796196982 -0.0959838703 0.456542969 0.489177734 0.803644538 0.312370002 0.830739975 0.356840014 0.757690012
0.00527642295 -0.0959838703 0.373291016 0.456951171 0.62102735 0.696650028 0.0614599995 0.738189995 0.00499999989
-0.0376923271 -0.106726065 0.475341797 0.553630888 0.629083991 0.746940017 0.06219 0.79727 0.00499999989
0.0106475167 -0.0959838703 0.553222656 0.583171904 0.618341804 0.806029975 0.061209999 0.859040022 0.00499999989
0.00259087607 -0.0959838703 0.451171875 0.486492187 0.618341804 0.867789984 0.061209999 0.912020028 0.00499999989
-0.0162079521 -0.106726065 0.456542969 0.53483206 0.639826179 0.920769989 0.0631700009 0.969389975 0.00499999989
0.00527642295 -0.0959838703 0.451171875 0.481121093 0.618341804 0.312370002 0.894710004 0.356110007 0.838500023
0.00527642295 -0.275915504 0.456542969 0.513347685 0.809015632 0.312370002 0.976010025 0.359039992 0.902459979
-0.0162079521 -0.106726065 0.416259766 0.499919921 0.639826179 0.372429997 0.647390008 0.417879999 0.589230001
-0.0376923271 -0.0959838703 0.367919922 0.486492187 0.618341804 0.372429997 0.711359978 0.416660011 0.655149996
-0.0403778739 -0.286657691 0.416259766 0.53483206 0.809015632 0.372429997 0.792659998 0.421050012 0.719110012
-0.0162079521 -0.275915504 0.655273438 0.728191435 0.978205085 0.436399996 0.602720022 0.502600014 0.513790011
-0.0430634208 -0.0959838703 0.416259766 0.540203154 0.618341804 0.372429997 0.856620014 0.421539992 0.800409973
0.00527642295 -0.222204581 0.459228516 0.52677542 0.744562507 0.372429997 0.932060003 0.420320004 0.864369988
-0.00278021768 -0.0959838703 0.435058594 0.478435546 0.618341804 0.372429997 0.996029973 0.415930003 0.939809978
0.00527642295 -0.0959838703 0.623046875 0.65568167 0.618341804 0.667599976 0.476740003 0.727209985 0.420529991
0.00527642295 -0.222204581 0.631103516 0.701335967 0.744562507 0.735960007 0.488209993 0.799709976 0.420529991
-0.0350067802 -0.0959838703 0.545166016 0.639568388 0.618341804 0.808470011 0.476740003 0.866609991 0.420529991
0.0106475167 -0.0959838703 0.668701172 0.690593779 0.618341804 0.875360012 0.476740003 0.938139975 0.420529991
0.0106475167 -0.0959838703 0.459228516 0.507976592 0.618341804 0.946889997 0.476740003 0.993070006 0.420529991
-0.0242645927 -0.106726065 0.413574219 0.494548827 0.639826179 0.436399996 0.668630004 0.481359988 0.610469997
0.00527642295 -0.106726065 0.639160156 0.693279326 0.639826179 0.436399996 0.734549999 0.499419987 0.676389992
-0.0484345146 -0.0959838703 0.437744141 0.524089873 0.618341804 0.436399996 0.798520029 0.484039992 0.742299974
-0.00815131143 -0.106726065 0.534423828 0.57780081 0.87078321 0.436399996 0.885429978 0.488920003 0.806270003
-0.0215790458 -0.106726065 0.416259766 0.499919921 0.822443366 0.436399996 0.967949986 0.481840014 0.893180013
-0.0457489677 -0.286657691 0.456542969 0.540203154 0.988947272 0.511349976 0.603690028 0.560459971 0.513790011
0.00796196982 -0.0959838703 0.311523438 0.392498046 0.811701179 0.511349976 0.685239971 0.547029972 0.611450016
-0.0162079521 -0.106726065 0.413574219 0.497234374 0.639826179 0.511349976 0.751150012 0.556550026 0.692990005
-0.0269501396 -0.106726065 0.416259766 0.494548827 0.639826179 0.511349976 0.817070007 0.556309998 0.75891
0.00527642295 -0.0959838703 0.209472656 0.236736327 0.798273444 0.196889997 0.785820007 0.218419999 0.713249981
-0.067233339 -0.0959838703 0.209472656 0.379070312 0.811701179 0.511349976 0.898620009 0.545809984 0.824819982
-0.0779755265 -0.286657691 0.209472656 0.322673827 0.988947272 0.511349976 0.996270001 0.540679991 0.906369984
-0.0376923271 -0.106726065 0.725097656 0.824871123 0.629083991 0.569209993 0.570980012 0.644200027 0.513790011
0.00796196982 -0.0959838703 0.679443359 0.730876982 0.618341804 0.652949989 0.569999993 0.719389975 0.513790011
-0.0457489677 -0.0959838703 0.456542969 0.540203154 0.798273444 0.569209993 0.651300013 0.618319988 0.578729987
0.00527642295 -0.0959838703 0.373291016 0.456951171 0.811701179 0.569209993 0.732840002 0.61075002 0.659049988
0.0375029854 -0.0959838703 0.614990234 0.583171904 0.860041022 0.62707001 0.656920016 0.68009001 0.578729987
-0.0403778739 -0.286657691 0.416259766 0.53483206 0.994318366 0.569209993 0.830990016 0.617829978 0.74059999
0.00527642295 -0.275915504 0.451171875 0.48380664 0.798273444 0.569209993 0.911310017 0.613189995 0.838739991
-0.0242645927 -0.112097159 0.800292969 0.892009795 0.822443366 0.688839972 0.653500021 0.769930005 0.578729987
-0.0108368583 -0.0959838703 0.636474609 0.69865042 0.634455085 0.778680027 0.636409998 0.842199981 0.578729987
-0.0457489677 -0.0959838703 0.674072266 0.771160185 0.806330085 0.850950003 0.652029991 0.921050012 0.578729987
-0.0403778739 -0.0959838703 0.526367188 0.618084013 0.849298835 0.929799974 0.655939996 0.985989988 0.578729987
0.0375029854 -0.112097159 0.829833984 0.846355498 0.838556647 0.62707001 0.74089998 0.70401001 0.664669991
0.0375029854 -0.106726065 0.711669922 0.74161917 0.658625007 0.62707001 0.808529973 0.694490016 0.748650014
-0.0376923271 -0.0959838703 0.671386719 0.787273467 0.806330085 0.62707001 0.889580011 0.698639989 0.816280007
-0.0430634208 -0.0959838703 0.566650391 0.695964873 0.634455085 0.62707001 0.955009997 0.690339983 0.897329986
0.0375029854 -0.0959838703 0.896972656 0.937664092 0.806330085 0.712759972 0.737969995 0.798009992 0.664669991
0.0375029854 -0.0959838703 0.797607422 0.846355498 0.634455085 0.806760013 0.722350001 0.883700013 0.664669991
-0.0430634208 -0.0959838703 0.735839844 0.862468779 0.806330085 0.892449975 0.737969995 0.970860004 0.664669991
-0.0296356864 -0.0959838703 0.647216797 0.74967581 0.634455085 0.712759972 0.80339998 0.780920029 0.745720029
0.0375029854 -0.0959838703 1.00439453 1.05314255 0.806330085 0.789669991 0.819029987 0.885410011 0.745720029
0.0375029854 -0.0959838703 0.907714844 0.943035185 0.634455085 0.894159973 0.80339998 0.979889989 0.745720029
-0.0350067802 -0.283972144 0.563964844 0.658367217 1.19304883 0.712759972 0.919610023 0.772620022 0.811150014
-0.0350067802 -0.283972144 0.496826172 0.575115263 1.01580274 0.789669991 0.919120014 0.841949999 0.826780021
-0.0323212333 -0.0959838703 0.698242188 0.811443388 0.806330085 0.850700021 0.900080025 0.924470007 0.826780021
-0.0350067802 -0.273229957 0.6875 0.800701201 0.894953132 0.850700021 0.989189982 0.923489988 0.90783

-0.00546576455 -0.112097159 0.751953125 0.806072295 0.838556647 0.00499999989 0.0812299997 0.0782800019 0.00499999989
-0.00815131143 -0.106726065 0.582763672 0.642253935 0.658625007 0.00499999989 0.148859993 0.0633900017 0.0889799967
-0.0350067802 -0.0959838703 0.674072266 0.789959013 0.806330085 0.00499999989 0.229910001 0.0768100023 0.156609997
-0.0296356864 -0.0959838703 0.561279297 0.66373831 0.634455085 0.00499999989 0.295340002 0.0653399974 0.237670004
-0.0350067802 -0.0959838703 0.674072266 0.789959013 1.00237501 0.00499999989 0.394219995 0.0768100023 0.30309999
-0.0296356864 -0.0959838703 0.561279297 0.66373831 0.860041022 0.00499999989 0.480159998 0.0653399974 0.401969999
-0.00546576455 -0.273229957 1.17358398 1.25724411 0.99968946 0.087030001 0.0958800018 0.201330006 0.00499999989
-0.00815131143 -0.273229957 1.06884766 1.15519333 0.825128913 0.210079998 0.0800099969 0.315100014 0.00499999989
-0.00546576455 -0.179235831 0.751953125 0.803386748 0.972833991 0.00499999989 0.576349974 0.0780399963 0.487910002
-0.00815131143 -0.173864737 0.582763672 0.642253935 0.790216804 0.00499999989 0.655939996 0.0633900017 0.584100008
-0.0242645927 -0.112097159 0.800292969 0.889324248 1.11785352 0.087030001 0.205259994 0.167879999 0.103629999
-0.0108368583 -0.0959838703 0.636474609 0.69865042 0.959406257 0.00499999989 0.750909984 0.0685100034 0.663689971
-0.0242645927 -0.112097159 0.800292969 0.889324248 1.02117383 0.087030001 0.305839986 0.167879999 0.213009998
-0.0108368583 -0.0959838703 0.636474609 0.701335967 0.862726569 0.00499999989 0.837090015 0.0687600002 0.758660018
-0.0135224052 -0.0959838703 0.6015625 0.661052763 0.822443366 0.00499999989 0.919610023 0.0650999993 0.84483999
-0.0135224052 -0.0959838703 0.445800781 0.505291045 0.647882819 0.00499999989 0.986259997 0.0509399995 0.927359998
-0.0296356864 -0.112097159 0.574707031 0.677166045 0.838556647 0.323850006 0.0812299997 0.385410011 0.00499999989
-0.486178637 0.476037621 0 0.432781249 0.387384772 0.394160002 0.0402199998 0.433499992 0.00499999989
-0.480807543 0.476037621 0 0.454265624 0.288019538 0.442259997 0.0311799999 0.483550012 0.00499999989
-0.502291918 0.476037621 0 0.454265624 0.387384772 0.442259997 0.0741500035 0.483550012 0.0389400013
-0.49154973 0.476037621 0 0.454265624 0.387384772 0.492300004 0.0402199998 0.533599973 0.00499999989
-0.255221635 0.40889895 0 0.553630888 0.304132819 0.542349994 0.0326500013 0.592679977 0.00499999989
-0.48349309 -0.249060035 0 1.0101738 0.954035163 0.601440012 0.0917299986 0.693270028 0.00499999989
-0.467379808 -0.27860105 0 0.980632842 1.01580274 0.176630005 0.195979998 0.265780002 0.103629999
0.0375029854 -0.22757566 0.717041016 0.773845732 1.1339668 0.087030001 0.416680008 0.15738 0.31358999
0.0375029854 -0.2060913 0.649902344 0.669109404 0.970148444 0.702019989 0.0931999981 0.762849987 0.00499999989
-0.0403778739 -0.0959838703 0.588134766 0.674480498 0.806330085 0.771600008 0.0782999992 0.832920015 0.00499999989
-0.0403778739 -0.0959838703 0.526367188 0.618084013 0.717707038 0.841669977 0.0702499971 0.897859991 0.00499999989
0.0375029854 -0.0959838703 0.561279297 0.588542998 0.806330085 0.906610012 0.0782999992 0.960120022 0.00499999989
0.0375029854 -0.273229957 0.604248047 0.615398467 0.825128913 0.087030001 0.499449998 0.142979994 0.424430013
0.0106475167 -0.0959838703 0.413574219 0.489177734 0.940607429 0.087030001 0.592710018 0.131500006 0.507200003
0.00527642295 -0.0959838703 0.311523438 0.395183593 0.74187696 0.087030001 0.667900026 0.122960001 0.600459993
-0.0403778739 -0.0959838703 0.504882812 0.623455107 0.806330085 0.087030001 0.748960018 0.143710002 0.675650001
-0.0403778739 -0.0959838703 0.467285156 0.585857451 0.634455085 0.087030001 0.814390004 0.140290007 0.756709993
0.0375029854 -0.22757566 0.617675781 0.631511748 0.937921882 0.087030001 0.907400012 0.144439995 0.822139978
0.0375029854 -0.22757566 0.531738281 0.545574248 0.766046882 0.087030001 0.984799981 0.136629999 0.91516
-0.0242645927 -0.2060913 0.870117188 0.967205107 0.916437507 0.274529994 0.186949998 0.362459987 0.103629999
-0.0269501396 -0.2060913 0.754638672 0.854412138 0.744562507 0.371210009 0.171320006 0.448879987 0.103629999
-0.0162079521 -0.289343238 0.520996094 0.585857451 1.01580274 0.457639992 0.195979998 0.510900021 0.103629999
-0.0108368583 -0.289343238 0.461914062 0.516033232 0.838556647 0.519649982 0.179869995 0.56655997 0.103629999
0.0375029854 -0.2060913 0.641845703 0.677166045 0.916437507 0.575309992 0.186949998 0.636870027 0.103629999
0.0375029854 -0.2060913 0.563964844 0.599285185 0.744562507 0.645630002 0.171320006 0.700110018 0.103629999
0.0375029854 -0.0959838703 0.741210938 0.768474638 0.806330085 0.70885998 0.176939994 0.778720021 0.103629999
0.0375029854 -0.0959838703 0.663330078 0.685222685 0.634455085 0.787469983 0.161310002 0.849759996 0.103629999
-0.0403778739 -0.0959838703 0.620361328 0.725505888 0.806330085 0.858519971 0.176939994 0.924470007 0.103629999
-0.0403778739 -0.0959838703 0.547851562 0.650310576 0.849298835 0.933220029 0.180840001 0.992340028 0.103629999
-0.0403778739 -0.0959838703 0.708984375 0.811443388 0.806330085 0.176630005 0.277029991 0.250400007 0.203730002
-0.0403778739 -0.0959838703 0.614990234 0.714763701 0.634455085 0.176630005 0.342460006 0.241610005 0.284790009
0.0375029854 -0.22757566 0.741210938 0.771160185 0.937921882 0.176630005 0.435479999 0.246739998 0.350210011
0.0375029854 -0.2060913 0.639160156 0.658367217 0.744562507 0.176630005 0.510919988 0.236479998 0.443230003
0.0375029854 -0.0959838703 0.827148438 0.867839873 0.806330085 0.259149998 0.277029991 0.338039994 0.203730002
0.0375029854 -0.0959838703 0.698242188 0.736248076 0.634455085 0.176630005 0.576349974 0.243560001 0.518670022
0.0375029854 -0.22757566 0.964111328 0.975261748 0.937921882 0.259149998 0.370050013 0.34781 0.284790009
0.0375029854 -0.22757566 0.837890625 0.851726592 0.766046882 0.346799999 0.273369998 0.424230009 0.203730002
-0.0215790458 -0.203405753 0.706298828 0.800701201 0.929865241 0.176630005 0.668630004 0.249420002 0.584100008
-0.00815131143 -0.211462393 0.577392578 0.66373831 0.763361335 0.176630005 0.745779991 0.236970007 0.676389992
-0.00278021768 -0.289343238 0.649902344 0.70670706 1.01580274 0.176630005 0.845879972 0.240879998 0.753539979
-0.00815131143 -0.289343238 0.486083984 0.540203154 0.841242194 0.176630005 0.930109978 0.225740001 0.853630006
-0.0350067802 -0.2060913 0.633789062 0.746990263 0.916437507 0.259149998 0.461120009 0.327060014 0.377799988
-0.0376923271 -0.2060913 0.456542969 0.575115263 0.744562507 0.432980001 0.271420002 0.48526001 0.203730002
-0.0296356864 -0.0959838703 0.625732422 0.725505888 0.806330085 0.494010001 0.277029991 0.559970021 0.203730002
-0.0403778739 -0.0959838703 0.494140625 0.618084013 0.634455085 0.176630005 0.995540023 0.232820004 0.937860012
-0.0296356864 -0.0959838703 0.625732422 0.725505888 0.806330085 0.568719983 0.277029991 0.634679973 0.203730002
-0.0403778739 -0.0959838703 0.494140625 0.618084013 0.634455085 0.643429995 0.261409998 0.699620008 0.203730002
-0.0242645927 -0.22757566 0.636474609 0.733562529 0.937921882 0.259149998 0.554130018 0.325839996 0.468870014
-0.0135224052 -0.2060913 0.553222656 0.639568388 0.744562507 0.70836997 0.271420002 0.76651001 0.203730002
-0.0350067802 -0.22757566 0.862060547 0.96451956 0.937921882 0.259149998 0.64714998 0.34683001 0.561879992
-0.0269501396 -0.2060913 0.706298828 0.789959013 0.744562507 0.775259972 0.271420002 0.847079992 0.203730002
0.00527642295 -0.22757566 0.657958984 0.720134795 0.937921882 0.259149998 0.740170002 0.324620008 0.654900014
-9.46707441e-05 -0.2060913 0.572021484 0.626140654 0.744562507 0.855830014 0.271420002 0.912750006 0.203730002
0.00259087607 -0.0959838703 0.682128906 0.685222685 0.806330085 0.921500027 0.277029991 0.983799994 0.203730002
-9.46707441e-05 -0.0959838703 0.6015625 0.607341826 0.634455085 0.259149998 0.805599988 0.314359993 0.747919977
0.0375029854 -0.0959838703 0.631103516 0.634197295 0.806330085 0.259149998 0.886650026 0.316799998 0.813350022
0.0375029854 -0.0959838703 0.537109375 0.542888701 0.634455085 0.259149998 0.952080011 0.308499992 0.894400001
-0.0350067802 -0.112097159 0.800292969 0.875896513 0.838556647 0.356559992 0.361019999 0.436190009 0.284790009
-0.0350067802 -0.106726065 0.682128906 0.752361357 0.658625007 0.444940001 0.344660014 0.513339996 0.284790009
-0.0350067802 -0.262487769 0.800292969 0.875896513 0.988947272 0.356559992 0.45866999 0.436190009 0.368770003
-0.0350067802 -0.262487769 0.682128906 0.752361357 0.814386725 0.522090018 0.358819991 0.590489984 0.284790009
0.0375029854 -0.0959838703 0.303466797 0.271648437 0.806330085 0.968869984 0.0782999992 0.993560016 0.00499999989
-0.0242645927 -0.0959838703 0.837890625 0.929607451 1.00237501 0.444940001 0.459890008 0.529449999 0.368770003
-0.0269501396 -0.0959838703 0.719726562 0.819500029 0.860041022 0.356559992 0.544610023 0.431059986 0.466430008
0.0375029854 -0.22757566 0.620361328 0.628826201 0.937921882 0.356559992 0.637629986 0.413729995 0.552359998
0.0375029854 -0.22757566 0.537109375 0.542888701 0.766046882 0.599240005 0.35442999 0.648590028 0.284790009
-0.0376923271 -0.22757566 0.706298828 0.800701201 0.937921882 0.356559992 0.730650008 0.429349989 0.64538002
-0.0323212333 -0.2060913 0.604248047 0.693279326 0.744562507 0.65733999 0.352470011 0.720369995 0.284790009
0.0375029854 -0.283972144 0.711669922 0.679851592 0.994318366 0.356559992 0.828790009 0.418370008 0.738399982
0.0375029854 -0.283972144 0.604248047 0.572429717 0.822443366 0.729120016 0.359549999 0.781159997 0.284790009
0.0375029854 -0.22757566 0.751953125 0.771160185 0.937921882 0.356559992 0.921809971 0.426670015 0.836539984
0.0375029854 -0.2060913 0.639160156 0.658367217 0.744562507 0.789910018 0.352470011 0.849759996 0.284790009
0.00527642295 -0.22757566 0.631103516 0.631511748 0.937921882 0.538200021 0.454039991 0.595610023 0.368770003
-9.46707441e-05 -0.2060913 0.537109375 0.542888701 0.744562507 0.858519971 0.352470011 0.907869995 0.284790009
0.0375029854 -0.22757566 0.867431641 0.886638701 0.937921882 0.604369998 0.454039991 0.684970021 0.368770003
0.0375029854 -0.2060913 0.717041016 0.736248076 0.744562507 0.916620016 0.352470011 0.983550012 0.284790009
0.0401885323 -0.0959838703 0.2578125 0.217937499 0.629083991 0.140249997 0.564390004 0.160070002 0.507200003
-0.0350067802 -0.0959838703 0.671386719 0.78458792 1.00237501 0.693719983 0.459890008 0.765049994 0.368770003
-0.00815131143 -0.106726065 0.537109375 0.601970732 0.87078321 0.773800015 0.447930008 0.82852 0.368770003
-0.0350067802 -0.0959838703 0.671386719 0.78458792 0.959406257 0.837279975 0.455989987 0.908599973 0.368770003
-0.00815131143 -0.106726065 0.537109375 0.601970732 0.82781446 0.917349994 0.444029987 0.972079992 0.368770003
-0.0376923271 -0.0959838703 0.875488281 0.967205107 0.806330085 0.444940001 0.54095 0.532869995 0.467649996
-0.00815131143 -0.106726065 0.805664062 0.849041045 0.65593946 0.356559992 0.989189982 0.433750004 0.929560006
0.0375029854 -0.0959838703 0.547851562 0.567058623 1.00237501 0.444940001 0.639829993 0.496490002 0.548699975
-0.00815131143 -0.106726065 0.534423828 0.57780081 0.87078321 0.444940001 0.726740003 0.497469991 0.647580028
0.00259087607 -0.112097159 0.655273438 0.701335967 0.838556647 0.444940001 0.810720026 0.508700013 0.734489977
0.00796196982 -0.106726065 0.534423828 0.57780081 0.65593946 0.444940001 0.878109992 0.497469991 0.818480015
0.00259087607 -0.112097159 0.655273438 0.701335967 0.975519538 0.444940001 0.974539995 0.508700013 0.885860026
0.00796196982 -0.106726065 0.534423828 0.57780081 0.82781446 0.541620016 0.542900026 0.594150007 0.467649996
-0.0215790458 -0.0959838703 0.837890625 0.924236357 0.959406257 0.541620016 0.637870014 0.625639975 0.550650001
-0.0269501396 -0.0959838703 0.719726562 0.819500029 0.817072272 0.602900028 0.54193002 0.677399993 0.467649996
-0.0188934989 -0.112097159 0.520996094 0.585857451 0.975519538 0.541620016 0.734309971 0.594879985 0.645619988
-0.0108368583 -0.106726065 0.461914062 0.516033232 0.82781446 0.686150014 0.542900026 0.733060002 0.467649996
-0.0135224052 -0.112097159 0.510253906 0.575115263 0.822443366 0.741819978 0.542410016 0.794099987 0.467649996
-0.0215790458 -0.283972144 0.47265625 0.556316435 0.822443366 0.802850008 0.542410016 0.853429973 0.467649996
0.0375029854 -0.0959838703 0.717041016 0.685222685 0.948664069 0.541620016 0.828299999 0.603910029 0.742060006
0.0375029854 -0.0959838703 0.614990234 0.583171904 0.806330085 0.862179995 0.54095 0.915189981 0.467649996
0.0375029854 -0.0959838703 0.717041016 0.687908232 0.959406257 0.541620016 0.923269987 0.604160011 0.836049974
0.0375029854 -0.0959838703 0.614990234 0.585857451 0.817072272 0.923950016 0.54193002 0.977209985 0.467649996
-0.00278021768 -0.112097159 0.751953125 0.800701201 0.975519538 0.634389997 0.639339983 0.707189977 0.550650001
-0.00815131143 -0.106726065 0.582763672 0.642253935 0.82781446 0.715939999 0.625909984 0.774320006 0.550650001
-0.00546576455 -0.112097159 0.751953125 0.806072295 0.838556647 0.783079982 0.626890004 0.856360018 0.550650001
-0.00815131143 -0.106726065 0.582763672 0.642253935 0.658625007 0.541620016 0.99089998 0.600009978 0.931029975
-0.00546576455 -0.112097159 0.751953125 0.806072295 0.975519538 0.86510998 0.639339983 0.938390017 0.550650001
-0.00815131143 -0.106726065 0.582763672 0.642253935 0.82781446 0.634389997 0.722350001 0.692780018 0.647090018
-0.00815131143 -0.112097159 0.649902344 0.70670706 0.975519538 0.70152998 0.735769987 0.765779972 0.647090018
-0.0108368583 -0.106726065 0.491455078 0.556316435 0.82781446 0.634389997 0.805350006 0.684970021 0.730099976
-0.0188934989 -0.112097159 0.625732422 0.728191435 0.96477735 0.774529994 0.734799981 0.840730011 0.647090018
-0.0323212333 -0.273229957 0.531738281 0.644939482 0.983576179 0.70152998 0.832939982 0.760160029 0.743529975
-0.0188934989 -0.112097159 0.625732422 0.725505888 0.975519538 0.849479973 0.735769987 0.915440023 0.647090018
-0.0323212333 -0.273229957 0.531738281 0.644939482 0.994318366 0.70152998 0.931089997 0.760160029 0.840690017
-0.0188934989 -0.112097159 0.625732422 0.728191435 1.01848829 0.768920004 0.836120009 0.835120022 0.743529975
-0.0323212333 -0.273229957 0.531738281 0.644939482 1.03728712 0.768920004 0.938170016 0.827549994 0.843869984
0.00527642295 -0.0959838703 0.631103516 0.631511748 0.959406257 0.634389997 0.900319993 0.691799998 0.813109994
-9.46707441e-05 -0.0959838703 0.537109375 0.545574248 0.817072272 0.634389997 0.982360005 0.683990002 0.908079982
0.0401885323 -0.251745582 0.561279297 0.596599638 0.978205085 0.843869984 0.832449973 0.898100019 0.743529975
0.0213897042 -0.219519034 0.405517578 0.446208984 0.755304694 0.947139978 0.619319975 0.987699986 0.550650001
0.0375029854 -0.0959838703 0.821777344 0.789959013 0.959406257 0.924189985 0.734309971 0.995999992 0.647090018
0.0375029854 -0.0959838703 0.762695312 0.730876982 0.817072272 0.906859994 0.817799985 0.97329998 0.743529975
-0.0457489677 -0.289343238 0.494140625 0.628826201 0.994318366 0.836300015 0.934260011 0.893459976 0.843869984
-0.0457489677 -0.289343238 0.333007812 0.467693359 0.814386725 0.902220011 0.917900026 0.944729984 0.843869984

-0.0403778739 -0.289343238 0.609619141 0.730876982 0.994318366 0.00499999989 0.0953899994 0.0714399964 0.00499999989
-0.0403778739 -0.289343238 0.456542969 0.583171904 0.814386725 0.00499999989 0.177180007 0.0580199994 0.103139997
-0.0242645927 -0.0959838703 0.628417969 0.725505888 0.822443366 0.00499999989 0.2597 0.0709600002 0.184929997
-0.0296356864 -0.0959838703 0.47265625 0.564373076 0.631769538 0.00499999989 0.324880004 0.0563100018 0.267450005
'''


def load_metrics():
    pages = [[[float(x) for x in r.split()] for r in p.split('\n')]
             for p in _METRICS.strip().split('\n\n')]
    return Metrics(dict(enumerate(pages)))


def _ctx():
    return app.assets


def _font_entries(text):
    A = _ctx()
    fms = {}
    pk = {}
    if text:
        for apv, ent in loads(text).get('asset_package_versions', {}).items():
            for coord, fh in ent.get('flavor_manifests', {}).items():
                pk.setdefault(apv, []).append((coord, fh))
    builtin = set()
    for apv, lst in pk.items():
        for coord, fh in lst:
            data = A._read_blob(fh)
            if data and b'font_small' in data:
                builtin.add(apv)
                fms[(apv, fh)] = ('bundle', coord)
    try:
        cm = load(open(join(app.env.cache_directory, 'manifest.json')))
        for apv, ent in cm.get('p', {}).items():
            if str(apv) in builtin:
                for coord, fh in ent.get('fm', {}).items():
                    fms.setdefault((str(apv), fh), ('cache', coord))
    except Exception:
        pass
    out = {}
    for (apv, fh), (src, coord) in fms.items():
        data = A._read_blob(fh)
        if not data:
            continue
        try:
            ents = loads(data)['e']
        except Exception:
            continue
        for path, info in ents.items():
            m = search(r'font_small(\d)$', path)
            if not m:
                continue
            for part, comp in info.items():
                out.setdefault(int(m.group(1)), {}).setdefault(
                    comp['h'], (comp['s'], src, apv, coord, path))
    return out


def _build_blob(font, M, page, canon, info, cache, tick=None):
    vk = pvk(info)
    W, H, nl = (info[1], info[2], info[3]) if info else (512, 512, None)
    if vk not in (43, BC7) and vk not in ASTC_VK:
        return None, 'unsupported original vkFormat %d' % vk
    if vk in ASTC_VK and astc_wbits(*ASTC_VK[vk]) is None:
        vk = 43
    while min(W, H) >= 16:
        if vk == 43:
            size = ktx2_size(W) if W == H else None
            if size is None:
                W = H = min(W, H)
                continue
            if nl is not None and nl != W.bit_length():
                nl = None
        elif vk == BC7:
            size = bc7_size(W, H, nl or (max(W, H).bit_length()))
        else:
            size = astc_size(W, H, vk, nl or (max(W, H).bit_length()))
        if size <= canon:
            break
        W -= 8
        H -= 8
        nl = None
    else:
        return None, 'cannot fit in %d bytes' % canon
    key = (page, W, H)
    if key not in cache:
        cache[key] = bytes(render_page(font, M, page, (W, H), tick=tick))
    alpha = cache[key]
    if vk == 43:
        blob = write_ktx2(alpha, (W, H), pad_to=canon, nlevels=nl)
        what = 'RGBA8 %dx%d' % (W, H)
    elif vk == BC7:
        blob = write_ktx2_bc7(alpha, (W, H), nlevels=nl, pad_to=canon)
        what = 'BC7 %dx%d' % (W, H)
    else:
        bw, bh = ASTC_VK[vk]
        blob = write_ktx2_astc(alpha, (W, H), vk, nlevels=nl, pad_to=canon)
        what = 'ASTC%dx%d %dx%d' % (bw, bh, W, H)
    assert len(blob) == canon
    return blob, what


def cdir(): return join(app.env.cache_directory, 'FontMan')


def wr(dest, data):
    makedirs(dirname(dest), exist_ok=True)
    fd, tmp = mkstemp(dir=dirname(dest), prefix='.tmp_fm_')
    with fdopen(fd, 'wb') as f:
        f.write(data)
    mv(tmp, dest)


def blob_state(h):
    p = _ctx()._writable_blob_path(h)
    if not isfile(p):
        return 'orig'
    with open(p, 'rb') as f:
        return 'orig' if sha256(f.read()).hexdigest() == h else 'custom'


def font_jobs(mt):
    ents = _font_entries(mt)
    jobs = {}
    for n in sorted(ents):
        for h, v in ents[n].items():
            jobs.setdefault(h, (n, v))
    return jobs


def font_state(mt):
    jobs = font_jobs(mt)
    return dict(total=len(jobs), bad=sum(blob_state(h) == 'custom' for h in jobs))


FMT = {}


def fmt_io(w=0):
    f = join(cdir(), 'formats.json')
    if w:
        try:
            wr(f, dumps(FMT).encode())
        except Exception:
            pass
    elif isfile(f) and not FMT:
        try:
            FMT.update(load(open(f)))
        except Exception:
            pass


def orig_info(h):
    fmt_io()
    p = _ctx()._writable_blob_path(h)
    d = None
    if isfile(p):
        with open(p, 'rb') as f:
            d = f.read()
        if sha256(d).hexdigest() != h:
            d = None
    if d is None:
        d = bundled_cas_blob_bytes(h)
    i = ktx2_info(d) if d else None
    if i:
        if FMT.get(h) != list(i):
            FMT[h] = list(i)
            fmt_io(1)
        return i
    return tuple(FMT[h]) if h in FMT else None


def install(fp, ents, log=print, pg=lambda f: 0, chk=lambda: 0):
    if not ents:
        raise RuntimeError('Game font pages not found (needs 1.8)')
    font = TTF(open(fp, 'rb').read())
    M = load_metrics()
    log(f'Platform {plat()}, texture profile {tprof()}')
    log(f'Parsed {basename(fp)}: {font.ng} glyphs, {font.upem} upem')
    jobs = [(n, h, v) for n in sorted(ents) for h, v in ents[n].items()]
    t0 = time()
    cache = {}
    wrote = 0
    hs = set()
    for j, (n, h, (canon, src, apv, coord, path)) in enumerate(jobs):
        chk()
        log(f'Page {n} [{src}] {h[:8]}')
        t1 = time()
        info = orig_info(h)
        info or log('  original format unknown, using ' + ('BC7' if pvk(None) == BC7 else 'RGBA8'))
        blob, what = _build_blob(font, M, n, canon, info, cache,
                                 tick=lambda f, j=j: (chk(), pg((j + f * 0.9) / len(jobs))))
        if blob is None:
            log(f'  skipped: {what}')
            continue
        wr(_ctx()._writable_blob_path(h), blob)
        wrote += 1
        hs.add(h)
        log(f'  {what}, {canon} bytes, {time() - t1:.1f}s')
        pg((j + 1) / len(jobs))
    log(f'Wrote {wrote} blobs in {time() - t0:.0f}s')
    return len(hs)


def cs(c): return c.value
def _snake(n): return sub(r'(?<=[a-z0-9])(?=[A-Z])', '_', n).lower()


def _find(kind, name):
    n = _snake(splitext(name)[0])
    for w in (_CMA, _UIA, _CLA):
        g = getattr(w, kind, None)
        h = getattr(g, n, None) if g is not None else None
        if h is not None and callable(getattr(h, 'get', None)):
            return h


def gt(n):
    h = _find('textures', n)
    if h is None:
        raise KeyError(f'No texture asset named {n!r}')
    return h.get()


def gs(n):
    h = _find('audio', n)
    if h is None:
        raise KeyError(f'No sound asset named {n!r}')
    return h.get()


def snd(n, d=0.16):
    l = gs(n)
    l.play()
    d and teck(d, l.stop)
    return l


def var(k, v=None):
    c = app.config
    k = 'fnm_' + k
    if v is None:
        return c.get(k)
    c[k] = v
    c.commit()


UA = {'User-Agent': 'FontMan/' + __version__}
SRC = [
    dict(r='JetBrains/JetBrainsMono', p='fonts/ttf', f='HEAD'),
    dict(r='adobe-fonts/source-code-pro', p='TTF', f='HEAD'),
    dict(r='adobe-fonts/source-sans', p='TTF', f='HEAD'),
    dict(r='adobe-fonts/source-serif', p='TTF', f='HEAD'),
    dict(r='IBM/plex', p='packages/plex-sans/fonts/complete/ttf', f='HEAD'),
    dict(r='mozilla/Fira', p='ttf', f='HEAD'),
    dict(r='googlefonts/noto-fonts', p='hinted/ttf/NotoSans', f='HEAD'),
    dict(r='googlefonts/noto-fonts', p='hinted/ttf/NotoSerif', f='HEAD'),
] + [dict(r='google/fonts', p='ofl/' + _, f='HEAD') for _ in (
    'pressstart2p', 'lobster', 'vt323', 'bangers', 'silkscreen', 'pacifico', 'anton', 'creepster'
)]
def nm(s): return s['r'] + ('/' + s['p'] if s['p'] else '') + \
    ('@' + s['f'] if s['f'] != 'HEAD' else '')


def allsrc(): return SRC + list(var('src') or [])
def slug(s): return sub(r'[^\w.\-]+', '_', s)


def sfile(src): return join(cdir(), 'sources', slug(nm(src)) + '.json')


def cget(src):
    try:
        with open(sfile(src)) as f:
            d = load(f)
        return d if isinstance(d.get('it'), list) else None
    except Exception:
        return None


def cput(src, its):
    wr(sfile(src), dumps(dict(t=time(), it=its)).encode())


def cdel(src):
    try:
        remove(sfile(src))
    except OSError:
        pass


def tfile(src, it):
    return join(cdir(), 'fonts', slug(src['r'].replace('/', '-') + '-' + it['p'].replace('/', '-')))


def tpurge(src):
    d = join(cdir(), 'fonts')
    p = slug(src['r'].replace('/', '-') + '-')
    try:
        for f in listdir(d):
            if f.startswith(p):
                try:
                    remove(join(d, f))
                except OSError:
                    pass
    except OSError:
        pass


def ago(t):
    s = max(0, int(time() - t))
    for n, u in ((86400, 'd'), (3600, 'h'), (60, 'm')):
        if s >= n:
            return f'{s // n}{u} ago'
    return 'just now'


def parse(t):
    t = t.strip().rstrip('/')
    if m := match(r'https?://github\.com/([^/\s]+)/([^/\s]+?)(?:\.git)?(?:/tree/([^/\s]+)(?:/(\S*))?)?$', t):
        o, r, f, p = m.groups()
        return dict(r=f'{o}/{r}', p=(p or '').strip('/'), f=f or 'HEAD')
    f = 'HEAD'
    if '@' in t:
        t, f = t.rsplit('@', 1)
    q = [_ for _ in t.split('/') if _]
    q = [_.removesuffix('.git') if i == 1 else _ for i, _ in enumerate(q)]
    if len(q) < 2 or not all(fullmatch(r'[\w.\-]+', _) for _ in q[:2]):
        return None
    return dict(r='/'.join(q[:2]), p='/'.join(q[2:]), f=f.strip() or 'HEAD')


class Stop(Exception):
    pass


def rld(pull=False):
    def go():
        try:
            reload_changed_media and reload_changed_media()
        except Exception:
            pass
        reload_media and teck(1.5, reload_media)
    if not (pull and builtin_asset_package_apvernums):
        return go()

    async def fetch():
        try:
            nums = builtin_asset_package_apvernums()
            for n in nums:
                app.assets._settled_coords.pop(n, None)
            await app.assets.resolve(nums, allow_downloads=True, label='fontman reset')
        except Exception as e:
            SM(f'Asset pull failed: {e}', color=(1, 0.3, 0.3))
            return
        go()
    try:
        app.create_async_task(fetch(), name='fontman asset pull')
    except Exception:
        go()


class Task:
    def __init__(s):
        s.l = []
        s.p = 0.0
        s.done = s.stop = s.ok = False
        s.res = ''
        s.cur = None
        s.out = None
        s.rl = 0

    def log(s, *a): s.l.append(' '.join(map(str, a)))
    def pg(s, f): s.p = None if f is None else max(s.p or 0, min(1.0, f))

    def chk(s):
        if s.stop:
            raise Stop


def get(u, t=None, pg=None):
    try:
        r = urlopen(Request(u, headers=UA), timeout=30)
    except HTTPError as e:
        if e.code == 403 and e.headers.get('x-ratelimit-remaining') == '0':
            raise RuntimeError('GitHub rate limit hit, resets ' + strftime('%H:%M',
                               localtime(int(e.headers.get('x-ratelimit-reset', 0)))))
        raise
    with r:
        n = int(r.headers.get('Content-Length') or 0)
        b = bytearray()
        while c := r.read(65536):
            t and t.chk()
            b += c
            pg and pg(len(b) / n if n else None)
    return bytes(b)


def fetch_list(t, src):
    o, r = src['r'].split('/')
    p, f = src['p'], src['f']
    d = rel = None
    for tr in ([f'{f}:{p}'] if p else []) + [f]:
        u = f'https://api.github.com/repos/{o}/{r}/git/trees/{quote(tr, safe=":/")}?recursive=1'
        t.log('GET', u)
        try:
            d = loads(get(u, t))
            rel = bool(p) and tr != f
            break
        except HTTPError as e:
            t.log(f'HTTP {e.code}')
    if not d:
        raise RuntimeError('Could not list ' + nm(src))
    its = []
    for e in d['tree']:
        q = e['path']
        if e['type'] != 'blob' or not q.lower().endswith('.ttf'):
            continue
        if rel:
            q = p + '/' + q
        elif p and not q.startswith(p + '/'):
            continue
        its.append(dict(p=q, s=e.get('size', 0)))
    d.get('truncated') and t.log('List truncated, add a narrower source')
    its.sort(key=lambda i: i['p'].lower())
    cput(src, its)
    tpurge(src)
    t.log(f'Cached {len(its)} font' + 's' * (len(its) != 1))
    return its


def do_list(t, src):
    its = fetch_list(t, src)
    t.ok = True
    return f'{len(its)} fonts cached'


def do_list_all(t, todo):
    good = bad = 0
    for i, src in enumerate(todo):
        t.chk()
        t.log(f'[{i + 1}/{len(todo)}] {nm(src)}')
        try:
            fetch_list(t, src)
            good += 1
        except Stop:
            raise
        except Exception as e:
            bad += 1
            t.log(f'  failed: {e}')
            if 'rate limit' in str(e):
                break
        t.pg((i + 1) / len(todo))
    t.ok = good > 0
    return f'{good} cached' + (f', {bad} failed' if bad else '')


def do_apply(t, src, it, mt):
    fn = basename(it['p'])
    dst = tfile(src, it)
    if isfile(dst) and getsize(dst) > 1024:
        t.log(f'Using cached {fn}')
    else:
        u = f'https://raw.githubusercontent.com/{src["r"]}/{src["f"]}/{quote(it["p"])}'
        t.log('GET', u)
        b = get(u, t, lambda f: t.pg(None if f is None else f * 0.1))
        t.log(f'Downloaded {len(b) // 1024} KB')
        wr(dst, b)
    t.pg(0.1)
    ents = _font_entries(mt)
    t.log(f'Found {sum(len(v) for v in ents.values())} font blobs in {len(ents)} pages')
    try:
        k = install(dst, ents, t.log, lambda f: t.pg(0.1 + f * 0.9), t.chk)
    except Stop:
        raise
    except Exception:
        try:
            remove(dst)
        except OSError:
            pass
        raise
    t.cur = dict(n=fn, r=nm(src), k=k)
    t.ok = t.rl = True
    return f'Installed {fn}. Reloading fonts...'


def do_reset(t, mt):
    A = _ctx()
    jobs = font_jobs(mt)
    if not jobs:
        raise RuntimeError('Game font pages not found (needs 1.8)')
    t.log(f'Checking {len(jobs)} font files')
    bad = []
    for i, (h, (n, v)) in enumerate(jobs.items()):
        t.chk()
        if blob_state(h) == 'custom':
            bad.append((h, v[0]))
        t.pg((i + 1) / len(jobs) * 0.5)
    t.cur = {}
    if not bad:
        t.ok = True
        t.log('All font files are original')
        return 'Already using the original font.'
    for i, (h, canon) in enumerate(bad):
        t.chk()
        remove(A._writable_blob_path(h))
        t.log(f'Dropped {h[:8]}, ' + ('bundled copy takes over' if bundled_cas_blob_size(h)
              == canon else 'game re-downloads it'))
        t.pg(0.5 + (i + 1) / len(bad) * 0.5)
    t.ok = True
    t.rl = 2
    return f'Reset {len(bad)} files. Pulling assets, reloading fonts...'


class Widget:
    def __init__(s):
        s.transitioning_out = False

    def __bool__(s):
        return s.root.exists() and (not getattr(s.parent, 'transitioning_out', False))

    def exists(s):
        return bool(s)

    @staticmethod
    def lerp(a, b, t):
        return a + (b - a) * t

    @staticmethod
    def ease_out(t):
        return 1 - (1 - t) ** 3


class Button(Widget):
    def __init__(s, parent, size=(200, 60), position=(0, 0), label='', border_ratio=(0.07, 0.13), color=(0, 0, 0), textcolor=(1, 1, 1), on_activate_call=None, border_color=None):
        bx = size[0] / (1 + border_ratio[0] * 2)
        by = size[1] / (1 + border_ratio[1] * 2)
        pad_x = (size[0] - bx) / 2
        pad_y = (size[1] - by) / 2
        super().__init__()
        s.parent = parent
        s.size = size
        s.position = position
        s.label = label
        s.border_ratio = border_ratio
        s.border_color = border_color or textcolor
        s.color = color
        s.textcolor = textcolor
        s.on_activate_call = on_activate_call
        s.button_size = (bx, by)
        s.pad = (pad_x, pad_y)
        s.root = cw(parent=parent, size=size, position=position, background=False)
        s.border = iw(parent=s.root, size=size, position=(0, 0),
                      texture=gt('white'), color=s.border_color)
        s.button = buw(parent=s.root, size=s.button_size, position=(pad_x, pad_y), label=s.label, enable_sound=False, texture=gt(
            'white'), color=s.color, textcolor=s.textcolor, on_activate_call=s.on_activate_call)

    def delete(s):
        s.root.delete()


class Toast(Widget):
    def __init__(s, parent, text='This is a toast!', duration=3, color=(0.0, 0.0, 0.0)):
        cent = parent.get_screen_space_center()
        virt = res()
        that = (hack := tw(parent=parent, size=(0, 0))).get_screen_space_center()
        hack.delete()
        pize = ((cent[0] - that[0]) * 2, (cent[1] - that[1]) * 2)
        super().__init__()
        s.parent = parent
        s.duration = duration
        s.color = color
        text_w = gsw(text, True)
        if text_w <= 0 and text:
            text_w = len(text) * 30
        pad_x = 40
        height = 50
        maxwidth = virt[0] * 0.8
        width = min(maxwidth, text_w + pad_x * 2)
        size = (width, height)
        s.size = size
        base_x = -virt[0] / 2 + pize[0] / 2 - cent[0]
        s.root_x = base_x + (virt[0] - width) / 2
        s.root_y = -virt[1] / 2 + pize[1] / 2 - cent[1]
        s.root = cw(parent=parent, size=size, position=(s.root_x, s.root_y), background=False)
        s.cap_l = iw(parent=s.root, texture=gt('circle'), position=(
            0, 0), size=(height, height), color=s.color, opacity=0.0)
        s.cap_r = iw(parent=s.root, texture=gt('circle'), position=(
            width - height, 0), size=(height, height), color=s.color, opacity=0.0)
        s.body_widget_bg = iw(parent=s.root, texture=gt('white'), color=s.color, position=(
            height / 2, 0), size=(width - height, height), opacity=0.0)
        s.text_col = (1, 1, 1)
        s.text_widget = tw(parent=s.root, position=(0, 0), size=size, text=text, h_align='center',
                           v_align='center', maxwidth=max(1.0, width - pad_x * 2), color=(*s.text_col, 0.0))
        s.life_timer = tuck(0.01, lambda: not s and s.delete(), repeat=True)
        s.anim_finish = s.standby
        s.anim_in()

    def anim_in(s):
        s.anim_start = 0.0
        s.anim_end = 1.0
        s.anim_fire()

    def standby(s):
        s.anim_timer = tuck(s.duration, s.dismiss)

    def anim_out(s):
        s.anim_start = 1.0
        s.anim_end = 0.0
        s.anim_fire()

    def anim_fire(s):
        s.anim_duration = 10
        s.anim_indx = 0
        s.anim_timer = tuck(1 / 60, s.anim_step, repeat=True)

    def anim_step(s):
        if not s:
            return
        s.anim_indx += 1
        if s.anim_indx > s.anim_duration:
            s.anim_timer = None
            s.anim_apply(s.anim_end)
            s.anim_finish()
            return
        t = s.anim_indx / s.anim_duration
        eased_t = s.ease_out(t)
        value = s.lerp(s.anim_start, s.anim_end, eased_t)
        s.anim_apply(value)

    def anim_apply(s, t):
        iw(s.cap_l, opacity=t)
        iw(s.cap_r, opacity=t)
        iw(s.body_widget_bg, opacity=t)
        tw(s.text_widget, color=(*s.text_col, t))

    def dismiss(s):
        if s.transitioning_out:
            return
        s.transitioning_out = True
        s.anim_finish = s.delete
        s.anim_out()

    def delete(s):
        s.anim_timer = None
        s.life_timer = None
        s.root.delete()


class Switch(Widget):
    def __init__(s, parent, size=(80, 50), position=(0, 0), value=False, color=(0, 0, 0), on_value_change=None):
        super().__init__()
        s.parent = parent
        s.size = size
        s.value = value
        s.anim_t = 1.0 if value else 0.0
        s.color = color
        s.on_value_change = on_value_change
        s.bleed = 0.5
        s.bg_bleed = 0.5
        s.root = cw(parent=parent, size=size, background=False, position=position)
        col = s.color
        iw(parent=s.root, texture=gt('circle'), position=(0, 0), size=(size[1], size[1]), color=col)
        iw(parent=s.root, texture=gt('circle'), position=(
            size[0] - size[1], 0), size=(size[1], size[1]), color=col)
        iw(parent=s.root, texture=gt('white'), color=col, position=(
            size[1] / 2, s.bleed), size=(size[0] - size[1], size[1] - s.bleed * 2.0))
        s.wear()
        s.button = buw(parent=s.root, texture=gt('empty'), enable_sound=False,
                       label='', size=size, position=(0, 0), on_activate_call=s.toggle)
        s.anim_timer = None

    @staticmethod
    def lerp_col(a, b, t):
        return tuple((Widget.lerp(a[i], b[i], t) for i in range(3)))

    def toggle(s):
        snd('deek')
        s.value = not s.value
        s.anim_start = s.anim_t
        s.anim_end = 1.0 if s.value else 0.0
        s.anim_fire()
        if s.on_value_change:
            s.on_value_change(s.value)

    def anim_fire(s):
        s.anim_duration = 20
        s.anim_indx = 0
        s.anim_timer = tuck(1 / 60, s.anim_step, repeat=True)

    def anim_step(s):
        if not s:
            return
        s.anim_indx += 1
        if s.anim_indx > s.anim_duration:
            s.anim_timer = None
            s.anim_t = s.anim_end
            s.anim_apply()
            return
        t = s.anim_indx / s.anim_duration
        eased_t = s.ease_out(t)
        s.anim_t = s.lerp(s.anim_start, s.anim_end, eased_t)
        s.anim_apply()

    def anim_apply(s):
        s.wiggle()

    def wear(s):
        pize = s.size
        s.track_off_col = (0.15, 0.15, 0.15)
        s.track_on_col = (0.45, 0.45, 0.45)
        s.thumb_off_col = (1, 1, 1)
        s.thumb_on_col = (0.05, 0.05, 0.05)
        rim = pize[1] * 0.08
        chunk_h = pize[1] - rim * 2
        bar_w = pize[0] - pize[1]
        juice = s.lerp_col(s.track_off_col, s.track_on_col, s.anim_t)
        s.capsule_l = iw(parent=s.root, texture=gt('circle'), position=(
            rim, rim), size=(chunk_h, chunk_h), color=juice)
        s.capsule_r = iw(parent=s.root, texture=gt('circle'), position=(
            pize[0] - pize[1] + rim, rim), size=(chunk_h, chunk_h), color=juice)
        s.capsule_bar = iw(parent=s.root, texture=gt('white'), color=juice, position=(
            pize[1] / 2, rim + s.bg_bleed), size=(bar_w, chunk_h - s.bg_bleed * 2.0))
        squirt_lo = 0.55
        squirt_hi = 0.82
        gap_lo = pize[1] * 0.12
        gap_hi = pize[1] * 0.08
        s.nub_lo_size = pize[1] * squirt_lo
        s.nub_hi_size = pize[1] * squirt_hi
        s.nub_lo_x = gap_lo
        s.nub_hi_x = pize[0] - s.nub_hi_size - gap_hi
        blob_size = s.lerp(s.nub_lo_size, s.nub_hi_size, s.anim_t)
        nub_x = s.lerp(s.nub_lo_x, s.nub_hi_x, s.anim_t)
        nub_y = (pize[1] - blob_size) / 2
        blob = s.lerp_col(s.thumb_off_col, s.thumb_on_col, s.anim_t)
        s.thumb = iw(parent=s.root, texture=gt('circle'), position=(
            nub_x, nub_y), size=(blob_size, blob_size), color=blob)
        n = 80
        pts = [(0.3, 0.5), (0.42, 0.38), (0.66, 0.62)]
        dot = blob_size * 0.06
        off_x = 0.05
        off_y = -0.05
        s.dots = []
        for i in range(n):
            t = i / (n - 1)
            seg = t * (len(pts) - 1)
            a = pts[int(seg)]
            b = pts[min(int(seg) + 1, len(pts) - 1)]
            f = seg - int(seg)
            px = s.lerp(a[0], b[0], f)
            py = s.lerp(a[1], b[1], f)
            dx = nub_x + (px + off_x) * blob_size - dot / 2
            dy = nub_y + (py + off_y) * blob_size - dot / 2
            d = iw(parent=s.root, texture=gt('circle'), position=(
                dx, dy), size=(dot, dot), color=juice, opacity=s.anim_t)
            s.dots.append(d)

    def wiggle(s):
        pize = s.size
        juice = s.lerp_col(s.track_off_col, s.track_on_col, s.anim_t)
        blob = s.lerp_col(s.thumb_off_col, s.thumb_on_col, s.anim_t)
        blob_size = s.lerp(s.nub_lo_size, s.nub_hi_size, s.anim_t)
        nub_x = s.lerp(s.nub_lo_x, s.nub_hi_x, s.anim_t)
        nub_y = (pize[1] - blob_size) / 2
        iw(s.capsule_l, color=juice)
        iw(s.capsule_r, color=juice)
        iw(s.capsule_bar, color=juice)
        iw(s.thumb, position=(nub_x, nub_y), size=(blob_size, blob_size), color=blob)
        n = 80
        pts = [(0.3, 0.5), (0.42, 0.38), (0.66, 0.62)]
        dot = blob_size * 0.06
        off_x = 0.05
        off_y = -0.05
        for i in range(n):
            t = i / (n - 1)
            seg = t * (len(pts) - 1)
            a = pts[int(seg)]
            b = pts[min(int(seg) + 1, len(pts) - 1)]
            f = seg - int(seg)
            px = s.lerp(a[0], b[0], f)
            py = s.lerp(a[1], b[1], f)
            dx = nub_x + (px + off_x) * blob_size - dot / 2
            dy = nub_y + (py + off_y) * blob_size - dot / 2
            iw(s.dots[i], position=(dx, dy), size=(dot, dot), color=juice, opacity=s.anim_t)


class ProgressBar(Widget):
    def __init__(s, parent, size=(400, 20), position=(0, 0), value=0.0, indeterminate=False, color=(1, 1, 1)):
        super().__init__()
        s.parent = parent
        s.size = size
        s.value = value
        s.indeterminate = indeterminate
        s.color = color
        s.root = cw(parent=parent, size=size, background=False, position=position)
        pize = s.size
        border_col = (0.05, 0.05, 0.05)
        iw(parent=s.root, texture=gt('circle'), position=(
            0, 0), size=(pize[1], pize[1]), color=border_col)
        iw(parent=s.root, texture=gt('circle'), position=(
            pize[0] - pize[1], 0), size=(pize[1], pize[1]), color=border_col)
        iw(parent=s.root, texture=gt('white'), color=border_col,
           position=(pize[1] / 2, 0), size=(pize[0] - pize[1], pize[1]))
        rim = pize[1] * 0.12
        chunk = (pize[0] - rim * 2, pize[1] - rim * 2)
        chunk_y = rim
        empty_col = (0.55, 0.55, 0.55)
        iw(parent=s.root, texture=gt('circle'), position=(
            rim, chunk_y), size=(chunk[1], chunk[1]), color=empty_col)
        iw(parent=s.root, texture=gt('circle'), position=(
            rim + chunk[0] - chunk[1], chunk_y), size=(chunk[1], chunk[1]), color=empty_col)
        s.track = iw(parent=s.root, texture=gt('white'), color=empty_col, position=(
            rim + chunk[1] / 2, chunk_y), size=(chunk[0] - chunk[1], chunk[1]))
        s.rim = rim
        s.chunk = chunk
        s.chunk_y = chunk_y
        s.cap_l = iw(parent=s.root, texture=gt('circle'), position=(rim, chunk_y), size=(
            chunk[1], chunk[1]), color=s.color, opacity=0.0 if s.indeterminate else 1.0)
        chunk_t = 0.0 if s.indeterminate else s.value
        s.fill = iw(parent=s.root, texture=gt('white'), color=s.color, position=(
            rim + chunk[1] / 2, chunk_y), size=(max(0.0, chunk[0] * chunk_t - chunk[1] / 2), chunk[1]))
        s.wave_l = None
        s.wave_r = None
        s.wave_h = None
        if s.indeterminate:
            s.wave_l = iw(parent=s.root, texture=gt('circle'), position=(rim, chunk_y),
                          size=(chunk[1], chunk[1]), color=s.color, opacity=1.0)
            s.wave_r = iw(parent=s.root, texture=gt('circle'), position=(
                rim + chunk[0] - chunk[1], chunk_y), size=(chunk[1], chunk[1]), color=s.color, opacity=0.0)
            s.wave_h = iw(parent=s.root, texture=gt('circle'), position=(rim, chunk_y),
                          size=(chunk[1], chunk[1]), color=s.color, opacity=0.0)
        s.anim_timer = None
        if s.indeterminate:
            s.anim_indx = 0
            s.anim_timer = tuck(1 / 60, s.anim_step, repeat=True)

    def set_value(s, value):
        s.value = value
        chunk = s.chunk
        iw(s.fill, size=(max(0.0, chunk[0] * value - chunk[1] / 2), chunk[1]))

    def anim_step(s):
        if not s:
            return
        rim = s.rim
        chunk = s.chunk
        chunk_y = s.chunk_y
        radius = chunk[1] / 2
        s.anim_indx += 1
        loop = 100
        t = s.anim_indx % loop / loop
        head_t = s.ease_out(min(1.0, t * 1.6))
        tail_t = s.ease_out(max(0.0, (t - 0.35) * 1.55))
        head = s.lerp(0.0, 1.0, head_t)
        tail = s.lerp(0.0, 1.0, tail_t)
        head = max(head, tail)
        span = chunk[0] - radius * 2
        head_px = rim + radius + span * head
        tail_px = rim + radius + span * tail
        w = max(0.0, head_px - tail_px)
        w_drawn = w if w > chunk[1] else 0.0
        iw(s.fill, position=(tail_px, chunk_y), size=(w_drawn, chunk[1]))
        fade_span_l = 0.05
        alpha_l = 1.0 if tail <= 0.0 else max(0.0, 1.0 - tail / fade_span_l)
        iw(s.wave_l, opacity=alpha_l)
        right_wall = rim + chunk[0] - radius
        cap_x = min(tail_px, right_wall) - radius
        hold_start = 0.625
        hold_end = 1.0
        hold_mid = hold_start + (hold_end - hold_start) / 2 + 0.072
        fade_span = 0.08
        fade_t = 1.0
        if t >= hold_mid - fade_span:
            fade_t = max(0.0, (hold_mid - t) / fade_span)
        left_wall = rim + radius
        cap_h_x = max(head_px, left_wall) - radius
        merge_t = s.ease_out(max(0.0, min(1.0, 1.0 - fade_t)))
        cap_x_merged = s.lerp(cap_x, cap_h_x, merge_t)
        alpha = 1.0 - merge_t if w > 0.0 else 0.0
        iw(s.wave_r, position=(cap_x_merged, chunk_y), opacity=alpha)
        alpha_h = fade_t if w > 0.0 else 0.0
        iw(s.wave_h, position=(cap_h_x, chunk_y), opacity=alpha_h)

    def delete(s):
        s.anim_timer = None
        s.root.delete()


class Dialog(Widget):
    BG_SCALE_MIN = 0.85
    BG_SCALE_MAX = 1.0

    def __init__(s, parent=None, title='Dialog', text='', action_label='OK', action_callback=None, cancel_label='Cancel', cancel_callback=None, color=(0.94, 0.94, 0.94)):
        pize = (420, 240)
        margin = 16
        titlebar_h = 36
        btn_size = (100, 32)
        btn_gap = 16
        icon_size = titlebar_h * 0.7
        super().__init__()
        s.parent = parent or zw('overlay_stack')
        s.size = pize
        s.color = color
        s.root = cw(parent=s.parent, transition='none', size=pize, background=False)
        s.bg_pize = pize
        s.bg_widget = iw(parent=s.root, texture=gt('white'), size=pize,
                         position=(0, 0), color=s.color, opacity=0.0)
        s.border_widget = iw(parent=s.root, texture=gt('white'), size=(
            pize[0] + 2, pize[1] + 2), position=(-1, -1), color=(0.6, 0.6, 0.6), opacity=0.0)
        s.border_fill_widget = iw(parent=s.root, texture=gt(
            'white'), size=pize, position=(0, 0), color=s.color, opacity=0.0)
        titlebar_y = pize[1] - titlebar_h
        s.titlebar_widget = iw(parent=s.root, texture=gt('white'), size=(
            pize[0], titlebar_h), position=(0, titlebar_y), color=(0.88, 0.88, 0.88), opacity=0.0)
        icon_head_x = margin * 0.5
        icon_head_y = titlebar_y + (titlebar_h - icon_size) / 2
        s.icon_head_widget = iw(parent=s.root, texture=gt('white'), size=(
            icon_size, icon_size), position=(icon_head_x, icon_head_y), color=(0.5, 0.5, 0.5), opacity=0.0)
        eye_size = icon_size * 0.16
        eye_y = icon_head_y + icon_size * 0.58
        eye_l_x = icon_head_x + icon_size * 0.22
        eye_r_x = icon_head_x + icon_size * 0.62
        s.icon_eye_l_widget = iw(parent=s.root, texture=gt('white'), size=(
            eye_size, eye_size), position=(eye_l_x, eye_y), color=s.color, opacity=0.0)
        s.icon_eye_r_widget = iw(parent=s.root, texture=gt('white'), size=(
            eye_size, eye_size), position=(eye_r_x, eye_y), color=s.color, opacity=0.0)
        mouth_w = icon_size * 0.55
        mouth_h = icon_size * 0.09
        mouth_x = icon_head_x + (icon_size - mouth_w) / 2
        mouth_y = icon_head_y + icon_size * 0.2
        s.icon_mouth_widget = iw(parent=s.root, texture=gt('white'), size=(
            mouth_w, mouth_h), position=(mouth_x, mouth_y), color=s.color, opacity=0.0)
        title_x = icon_head_x * 2 + icon_size - margin
        title_w = pize[0] - title_x - margin - titlebar_h
        s.title_col = (0.1, 0.1, 0.1)
        s.title_widget = tw(parent=s.root, position=(title_x, titlebar_y), size=(
            title_w, titlebar_h), text=title, v_align='center', maxwidth=title_w - 8, scale=0.85, color=(*s.title_col, 0.0))
        close_size = titlebar_h * 0.9
        close_inset = (titlebar_h - close_size) / 2
        s.close_textcol = (0.1, 0.1, 0.1)
        s.close_btn = buw(parent=s.root, texture=gt('white'), color=(0.88, 0.88, 0.88), textcolor=(*s.close_textcol, 0.0), enable_sound=False, size=(close_size, close_size),
                          position=(pize[0] - close_size - close_inset, titlebar_y + close_inset), label=SpecialChar.CLOSE.value, on_activate_call=s.dismiss, opacity=0.0)
        body_top = titlebar_y
        body_bottom = btn_size[1] + margin * 2
        s.body_col = (0.15, 0.15, 0.15)
        s.body_widget = tw(parent=s.root, position=(margin, body_bottom), size=(
            pize[0] - margin * 2, body_top - body_bottom), text=text, h_align='left', v_align='center', maxwidth=pize[0] - margin * 2, color=(*s.body_col, 0.0))
        btn_y = margin
        rip = pize[0] - margin
        s.cancel_btn = None
        if cancel_label:
            cancel_x = rip - btn_size[0]
            s.cancel_textcol = (1, 1, 1)
            s.cancel_btn = buw(parent=s.root, texture=gt('white'), color=(0.45, 0.45, 0.45), textcolor=(*s.cancel_textcol, 0.0), enable_sound=False,
                               size=btn_size, position=(cancel_x, btn_y), label=cancel_label, on_activate_call=CallPartial(s.press, cancel_callback), opacity=0.0)
            action_x = cancel_x - btn_gap - btn_size[0]
        else:
            action_x = rip - btn_size[0]
        s.action_textcol = (1, 1, 1)
        s.action_btn = buw(parent=s.root, texture=gt('white'), color=(0.0, 0.0, 0.0), textcolor=(*s.action_textcol, 0.0), enable_sound=False,
                           size=btn_size, position=(action_x, btn_y), label=action_label, on_activate_call=CallPartial(s.press, action_callback), opacity=0.0)
        s.life_timer = tuck(0.01, lambda: not s and s.delete(), repeat=True)
        s.anim_timer = None
        s.anim_in()

    def anim_in(s):
        s.anim_start = s.BG_SCALE_MIN
        s.anim_end = s.BG_SCALE_MAX
        s.anim_apply(s.anim_start)
        s.anim_fire()

    def anim_out(s):
        s.anim_start = s.BG_SCALE_MAX
        s.anim_end = s.BG_SCALE_MIN
        s.anim_fire()

    def anim_fire(s):
        s.anim_duration = 10
        s.anim_indx = 0
        s.anim_timer = tuck(1 / 60, s.anim_step, repeat=True)

    def anim_step(s):
        if not s.root.exists():
            s.anim_timer = None
            return
        s.anim_indx += 1
        if s.anim_indx > s.anim_duration:
            s.anim_timer = None
            s.anim_apply(s.anim_end)
            if s.transitioning_out:
                s.delete()
            return
        t = s.anim_indx / s.anim_duration
        eased_t = s.ease_out(t)
        value = s.lerp(s.anim_start, s.anim_end, eased_t)
        s.anim_apply(value)

    def anim_apply(s, t):
        scale_span = s.BG_SCALE_MAX - s.BG_SCALE_MIN
        fade_t = (t - s.BG_SCALE_MIN) / scale_span if scale_span else 1.0
        fade_t = max(0.0, min(1.0, fade_t))
        bg_w = s.bg_pize[0] * t
        bg_h = s.bg_pize[1] * t
        extra_x = s.bg_pize[0] - bg_w
        extra_y = s.bg_pize[1] - bg_h
        iw(s.bg_widget, size=(bg_w, bg_h), position=(extra_x / 2, extra_y / 2), opacity=fade_t)
        iw(s.border_widget, opacity=fade_t)
        iw(s.border_fill_widget, opacity=fade_t)
        iw(s.titlebar_widget, opacity=fade_t)
        iw(s.icon_head_widget, opacity=fade_t)
        iw(s.icon_eye_l_widget, opacity=fade_t)
        iw(s.icon_eye_r_widget, opacity=fade_t)
        iw(s.icon_mouth_widget, opacity=fade_t)
        tw(s.title_widget, color=(*s.title_col, fade_t))
        tw(s.body_widget, color=(*s.body_col, fade_t))
        buw(s.close_btn, opacity=fade_t, textcolor=(*s.close_textcol, fade_t))
        if s.cancel_btn:
            buw(s.cancel_btn, opacity=fade_t, textcolor=(*s.cancel_textcol, fade_t))
        buw(s.action_btn, opacity=fade_t, textcolor=(*s.action_textcol, fade_t))

    def press(s, callback):
        snd('deek')
        if callback:
            callback()
        s.dismiss()

    def dismiss(s):
        if s.transitioning_out:
            return
        snd('deek')
        s.transitioning_out = True
        s.anim_out()

    def delete(s):
        s.anim_timer = None
        s.life_timer = None
        s.root.delete()


class TextBox(Widget):
    def __init__(s, parent, text='', hint='Write Something...', position=(0, 0), size=(300, 40), scale=1.0, on_text_change=None):
        super().__init__()
        s.parent = parent
        s.text = text
        s.hint = hint
        s.size = size
        s.scale = scale
        s.on_text_change = on_text_change
        s.focused = False
        s.blink_state = False
        s.border_thick = 1.2
        s.pad_left = 14.0
        clear_sz = size[1] - 12.0
        clear_x = size[0] - clear_sz - 6.0
        clear_y = 6.0
        s.clear_sz = clear_sz
        s.max_text_w = clear_x - s.pad_left - 8.0
        text_x = s.pad_left + (s.scale - 1.0) * (s.max_text_w /
                                                 2.0) if s.scale != 1.0 else s.pad_left
        s.text_x = text_x
        cursor_h = size[1] * 0.52
        s.cursor_y = (size[1] - cursor_h) / 2.0
        s.cursor_h = cursor_h
        s.root = cw(parent=parent, size=size, background=False, position=position)
        s.border = iw(parent=s.root, texture=gt('white'), size=size,
                      position=(0, 0), color=(0.0, 0.0, 0.0))
        s.bg = iw(parent=s.root, texture=gt('white'), size=(
            size[0] - s.border_thick * 2.0, size[1] - s.border_thick * 2.0), position=(s.border_thick, s.border_thick), color=(1.0, 1.0, 1.0))
        s.button = buw(parent=s.root, texture=gt('empty'), enable_sound=False, label='',
                       size=size, position=(0, 0), on_activate_call=s.press, on_select_call=s.focus)
        s.engine = tw(parent=s.root, size=(0, 0), position=(-999, -999), text=s.text, editable=True)
        s.hint_widget = tw(parent=s.root, position=(s.text_x, 0), size=(s.max_text_w, size[1]), text=s.hint, v_align='center', h_align='left', scale=s.scale, color=(
            0.55, 0.55, 0.55, 0.0 if s.text else 0.5), maxwidth=s.max_text_w)
        s.label_widget = tw(parent=s.root, position=(s.text_x, 0), size=(
            s.max_text_w, size[1]), text=s.text, v_align='center', h_align='left', scale=s.scale, color=(0.1, 0.1, 0.1), maxwidth=s.max_text_w)
        s.blinker = iw(parent=s.root, texture=gt('white'), size=(1.8, s.cursor_h),
                       position=(s.pad_left, s.cursor_y), color=(0.1, 0.1, 0.1), opacity=0.0)
        s.clear_btn = buw(parent=s.root, texture=gt('white'), enable_sound=False, size=(clear_sz, clear_sz), position=(
            clear_x, clear_y), color=(0.88, 0.88, 0.88), textcolor=(0.45, 0.45, 0.45), label=SpecialChar.CLOSE.value, on_activate_call=s.clear)
        s.blink_timer = None
        s.update_blinker_pos()
        s.poll_timer = tuck(1 / 60, s.poll, repeat=True)

    def focus(s):
        if s.focused:
            return
        s.focused = True
        tw(s.hint_widget, color=(0.55, 0.55, 0.55, 0.0))
        s.update_blinker_pos()
        s.reset_blink()

    def unfocus(s):
        if not s.focused:
            return
        s.focused = False
        s.stop_blink()
        tw(s.hint_widget, color=(0.55, 0.55, 0.55, 0.0 if s.text else 0.5))

    def press(s):
        snd('deek')
        s.engine.activate()
        s.focus()

    def clear(s):
        snd('deek')
        s.text = ''
        tw(s.engine, text='')
        tw(s.label_widget, text='')
        hint_alpha = 0.0 if s.focused else 0.5
        tw(s.hint_widget, color=(0.55, 0.55, 0.55, hint_alpha))
        s.update_blinker_pos()
        if s.focused:
            s.reset_blink()
        else:
            s.stop_blink()
        if s.on_text_change:
            s.on_text_change('')

    def update_blinker_pos(s):
        text_w = gsw(s.text, suppress_warning=True) * s.scale if s.text else 0.0
        max_visual_w = s.max_text_w * s.scale
        cx = min(s.pad_left + text_w + 1.5, s.pad_left + max_visual_w)
        s.blinker.exists() and iw(s.blinker, position=(cx, s.cursor_y))

    def reset_blink(s):
        s.blink_state = True
        s.blinker.exists() and iw(s.blinker, opacity=1.0)
        s.blink_timer = tuck(0.45, s.toggle_blink, repeat=True)

    def stop_blink(s):
        s.blink_timer = None
        s.blink_state = False
        s.blinker.exists() and iw(s.blinker, opacity=0.0)

    def toggle_blink(s):
        if not s.root.exists() or getattr(s.parent, 'transitioning_out', False):
            s.stop_blink()
            return
        if not s.focused:
            s.stop_blink()
            return
        s.blink_state = not s.blink_state
        iw(s.blinker, opacity=1.0 if s.blink_state else 0.0)

    def poll(s):
        if not s.root.exists() or getattr(s.parent, 'transitioning_out', False):
            s.poll_timer = None
            s.stop_blink()
            return
        if s.focused and hasattr(s.parent, 'get_selected_child') and (s.parent.get_selected_child() != s.root):
            s.unfocus()
        current = tw(query=s.engine)
        if current != s.text:
            s.text = current
            tw(s.label_widget, text=s.text)
            hint_alpha = 0.0 if s.focused or s.text else 0.5
            tw(s.hint_widget, color=(0.55, 0.55, 0.55, hint_alpha))
            s.update_blinker_pos()
            if s.focused:
                s.reset_blink()
            else:
                s.stop_blink()
            if s.on_text_change:
                s.on_text_change(s.text)


PV_POOL = 1000
PV_GUIDES = 40
PV_STEPS = 8
PV_HOLD = 16
PV_PMAX = 44.0
PV_SAMPLES = ('Hamburgefonstiv 0123', 'The quick brown fox',
              'Pack my box with five', '!?@#$%&*()[]{}<>+=/')
PCACHE = {}


def _runs(rows, fw, fh):
    out, op = [], {}
    for y in range(fh + 1):
        cur = set()
        if y < fh:
            r = rows[y]
            x = 0
            while x < fw:
                if r[x]:
                    x0 = x
                    while x < fw and r[x]:
                        x += 1
                    cur.add((x0, x - x0))
                else:
                    x += 1
        for k in list(op):
            if k not in cur:
                out.append(tuple(op.pop(k)))
        for k in cur:
            if k in op:
                op[k][3] += 1
            else:
                op[k] = [k[0], y, k[1], 1]
    out.sort()
    return out


def _layout(A, W, H, gl, P, top_u, bot_u):
    fw = int(ceil(sum(g[2] for _, g in gl) * P)) + 3
    fh = int(ceil((top_u - bot_u) * P)) + 3
    base = int(round(top_u * P)) + 1
    rows = [bytearray(fw) for _ in range(fh)]
    pen, ticks = 1.0, []
    for ch, (ox, oy, adv, xs_, ys_, u0, v0, u1, v1) in gl:
        ticks.append(int(round(pen)))
        if xs_ > 0 and ys_ > 0 and ord(ch) > 32:
            left, right, top, bot = u0 * W, u1 * W, v1 * H, v0 * H
            dx0 = int(round(pen + ox * P))
            dy0 = int(round(base - (oy + ys_) * P))
            dw, dh = max(1, int(round(xs_ * P))), max(1, int(round(ys_ * P)))
            cwp, chp = right - left, bot - top
            for j in range(dh):
                y = dy0 + j
                if not 0 <= y < fh:
                    continue
                iy0 = int(top + j * chp / dh)
                iy1 = max(iy0 + 1, int(ceil(top + (j + 1) * chp / dh)))
                for i in range(dw):
                    x = dx0 + i
                    if not 0 <= x < fw:
                        continue
                    ix0 = int(left + i * cwp / dw)
                    ix1 = max(ix0 + 1, int(ceil(left + (i + 1) * cwp / dw)))
                    tot = n = 0
                    for yy in range(max(iy0, 0), min(iy1, H)):
                        o = yy * W
                        for xx in range(max(ix0, 0), min(ix1, W)):
                            tot += A[o + xx]
                            n += 1
                    if n and tot / n >= 100:
                        rows[y][x] = 1
        pen += adv * P
    ticks.append(int(round(pen)))
    guides = [(0, base, fw, 1)] + [(x, base - 2, 1, 9) for x in ticks]
    if len(guides) > PV_GUIDES:
        guides = guides[:1] + guides[1::max(1, len(guides) // (PV_GUIDES - 1) + 1)]
    return dict(w=fw, h=fh, runs=_runs(rows, fw, fh), g=guides[:PV_GUIDES])


def build_frames(A, W, H, M, area):
    gm = dict(M.glyphs(0))
    aw, ah = area
    frames = []
    for text in PV_SAMPLES:
        gl = [(c, gm[ord(c)]) for c in text if ord(c) in gm]
        if not gl:
            continue
        ink = [g for _, g in gl if g[3] > 0 and g[4] > 0]
        top_u = max([g[1] + g[4] for g in ink] or [0.7])
        bot_u = min([g[1] for g in ink] or [-0.2])
        adv = sum(g[2] for _, g in gl)
        P = min(PV_PMAX, (aw - 6) / max(adv, 0.1), (ah - 6) / max(top_u - bot_u, 0.1))
        while True:
            fr = _layout(A, W, H, gl, P, top_u, bot_u)
            if len(fr['runs']) <= PV_POOL or P < 6:
                break
            P *= 0.85
        fr['runs'] = fr['runs'][:PV_POOL]
        fr['t'] = text
        frames.append(fr)
    return frames


def do_preview(t, src, it, area):
    fn = basename(it['p'])
    dst = tfile(src, it)
    if isfile(dst) and getsize(dst) > 1024:
        t.log(f'Using cached {fn}')
    else:
        u = f'https://raw.githubusercontent.com/{src["r"]}/{src["f"]}/{quote(it["p"])}'
        t.log(f'Downloading {fn}')
        b = get(u, t, lambda f: t.pg(None if f is None else f * 0.15))
        wr(dst, b)
    t.pg(0.15)
    t.chk()
    try:
        font = TTF(open(dst, 'rb').read())
    except Stop:
        raise
    except Exception:
        try:
            remove(dst)
        except OSError:
            pass
        raise
    t.log(f'Rendering {fn}')
    M = load_metrics()
    W = H = 512
    A = render_page(font, M, 0, (W, H), tick=lambda f: (t.chk(), t.pg(0.15 + f * 0.8)))
    t.log('Laying out samples')
    t.out = build_frames(A, W, H, M, area)
    t.ok = True
    return 'ok'


class C:
    BG = (0.05, 0.05, 0.05)
    BAR = (0.10, 0.10, 0.10)
    PANE = (0.03, 0.03, 0.03)
    LINE = (0.26, 0.26, 0.26)
    TXT = (1, 1, 1)
    DIM = (0.6, 0.6, 0.6)
    WARN = (1, 1, 0.5)
    BTN = (0.17, 0.17, 0.17)
    OKB = (0, 0.5, 0)
    SEL = (0.07, 0.27, 0.5)
    ICON = (0.0, 0.2, 0.45)
    GUIDE = (0.25, 0.55, 1.0)
    BAD = (1, 0.5, 0.5)
    GOOD = (0.5, 1, 0.5)


TH = 38
SHRINK = 0.78
BORDER_X = 0.10


def txt(p, text, x, y, w, h, scale=1.0, align='left', color=C.TXT, v='center', **k):
    ox = {'left': 1, 'right': -1}.get(align, 0) * (scale - 1) * w / 2
    return tw(parent=p, text=text, position=(x + ox, y), size=(w, h), scale=scale,
              h_align=align, v_align=v, maxwidth=max(1.0, w), color=color, **k)


def rect(p, x, y, w, h, c, o=1.0):
    return iw(parent=p, texture=gt('white'), position=(x, y), size=(w, h), color=c, opacity=o)


def button(p, label, oac, x, y, slot, h, color=C.BTN, border=C.LINE, scale=0.8):
    w = slot * SHRINK
    b = Button(parent=p, size=(w, h), position=(x + (slot - w) / 2, y), label=label,
               color=color, textcolor=C.TXT, border_color=border, on_activate_call=oac,
               border_ratio=(BORDER_X, 0.13))
    buw(b.button, text_scale=scale)
    return b


def chrome(p, w, h, title, close):
    rect(p, -1, -1, w + 2, h + 2, C.LINE)
    rect(p, 0, 0, w, h, C.BG)
    buw(parent=p, texture=gt('empty'), label='', size=(w, h), enable_sound=False)
    rect(p, 0, h - TH, w, TH, C.BAR)
    rect(p, 0, h - TH - 1, w, 1, C.LINE)
    iz = 24
    iy = h - TH + (TH - iz) / 2
    rect(p, 10, iy, iz, iz, C.ICON)
    txt(p, 'FM', 10, iy, iz, iz, scale=0.55, align='center')
    txt(p, title, 44, h - TH, w - 100, TH, scale=0.9)
    cwid = 44 * SHRINK
    return buw(parent=p, texture=gt('white'), color=C.BAR, textcolor=C.TXT, label=SpecialChar.CLOSE.value,
               on_activate_call=close, enable_sound=False, text_scale=0.8,
               size=(cwid, TH - 8), position=(w - 44 + (44 - cwid) / 2, h - TH + 4))


class Frame:
    def __init__(s, w, h, title, on_close, outside=False):
        rx, ry = res()
        s.parent = zw('overlay_stack')
        s.closed = False
        s.size = (w, h)
        s.root = cw(parent=s.parent, size=(rx, ry), background=False, transition='in_scale',
                    on_cancel_call=on_close, **(dict(on_outside_click_call=on_close) if outside else {}))
        buw(parent=s.root, label='', texture=gt('empty'),
            size=(rx, ry), position=(0, 0), enable_sound=False)
        px, py = (rx - w) / 2, (ry - h) / 2
        s.win = cw(parent=s.root, size=(w, h), position=(px, py), background=False)
        chrome(s.win, w, h, title, on_close)

    def close(s):
        if s.closed:
            return
        s.closed = True
        cw(s.root, transition='out_scale')


class PBar:
    def __init__(s, p, pos, size, color=(0.2, 0.85, 0.35)):
        s.p, s.pos, s.sz, s.co = p, pos, size, color
        s.bar = s.mode = None

    def set(s, v):
        m = 'i' if v is None else 'd'
        if m != s.mode:
            s.kill()
            s.mode = m
            s.bar = ProgressBar(parent=s.p, size=s.sz, position=s.pos,
                                value=0.0, indeterminate=(m == 'i'), color=s.co)
        if m == 'd':
            s.bar.set_value(max(0.0, min(1.0, v)))

    def tint(s, c):
        try:
            iw(s.bar.fill, color=c)
            iw(s.bar.cap_l, color=c)
        except Exception:
            pass

    def kill(s):
        try:
            s.bar and s.bar.delete()
        except Exception:
            pass
        s.bar = s.mode = None


class FontMan(MainWindow):
    def main_window_should_preserve_selection(s): return False
    M = 10
    NL = 8

    def __init__(s, src=None, transition='in_scale'):
        s.busy = s.ov = s.tm = s.sm = s.st = s.tt = None
        s.si = s.fi = None
        s.fl = []
        s.kids = [[], []]
        s.bands = [[], []]
        s.cs = [None, None]
        s.sc = [None, None]
        s.lh = [0, 0]
        s.pvon = bool(var('prev'))
        s.pvbox = s.pc = s.pk = s.pt = s.pn = s.pvs = s.pbar = s.ptok = None
        s.pool, s.gpool = [], []
        rx, ry = res()
        s.size = (rx * 0.8, ry * 0.8)
        x, y = s.size
        m = s.M
        s.p = cw(background=False, toolbar_visibility='no_menu_minimal',
                 size=s.size, on_cancel_call=s.bye)
        super().__init__(root_widget=s.p, transition=transition, origin_widget=src)
        chrome(s.p, x, y, 'Font Manager', s.bye)
        compact = y < 500
        rb = 52 if compact else 76
        bh = 36 if compact else 40
        r0 = y - TH - rb
        rect(s.p, 0, r0, x, rb, C.BAR)
        rect(s.p, 0, r0, x, 1, C.LINE)
        by = r0 + (8 if compact else 24)
        vw = 190
        slot = max(64, (x - 2 * m - vw - 32) / 6)
        g1 = m
        g2 = g1 + 4 * slot + 16
        g3 = g2 + 2 * slot + 16
        rect(s.p, g1 + 4 * slot + 7, r0 + 8, 1, rb - 16, C.LINE)
        rect(s.p, g2 + 2 * slot + 7, r0 + 8, 1, rb - 16, C.LINE)
        if not compact:
            for gx, gw, name in ((g1, 4 * slot, 'Sources'), (g2, 2 * slot, 'Font'), (g3, vw, 'View')):
                txt(s.p, name, gx, r0 + 3, gw, 16, scale=0.55, align='center', color=C.DIM)
        s.bl = button(s.p, 'Load', s.load, g1, by, slot, bh)
        button(s.p, 'Load all', s.load_all, g1 + slot, by, slot, bh)
        button(s.p, 'Add', s.add, g1 + 2 * slot, by, slot, bh)
        button(s.p, 'Del', s.rm, g1 + 3 * slot, by, slot, bh)
        button(s.p, 'Apply', s.apply, g2, by, slot, bh, color=C.OKB)
        button(s.p, 'Reset', s.reset, g2 + slot, by, slot, bh)
        Switch(parent=s.p, size=(60, 34), position=(g3 + 6, by + (bh - 34) / 2),
               value=s.pvon, on_value_change=s.pv_toggle)
        txt(s.p, 'Live preview', g3 + 74, by, vw - 80, bh, scale=0.8)
        ah = 28
        a0 = r0 - ah
        rect(s.p, 0, a0, x, ah, C.PANE)
        rect(s.p, 0, a0, x, 1, C.LINE)
        s.ad = txt(s.p, '', m, a0, x - 2 * m, ah, scale=0.7, color=C.DIM)
        sb = 26
        rect(s.p, 0, 0, x, sb, C.BAR)
        rect(s.p, 0, sb, x, 1, C.LINE)
        s.t1 = txt(s.p, '', m, 0, x * 0.55 - m, sb, scale=0.7)
        s.t2 = txt(s.p, '', x * 0.55, 0, x * 0.45 - m, sb, scale=0.7, align='right', color=C.DIM)
        hh = 26
        hy = a0 - m - hh
        s.ly = sb + m + 1
        s.ph = hy - s.ly
        cwid = x - 3 * m
        s.pw = [cwid * 0.36, cwid * 0.64]
        s.px = [m, 2 * m + cwid * 0.36]
        s.hc = []
        s.dk = []
        for i, name in enumerate(('Sources', 'Fonts')):
            rect(s.p, s.px[i], hy, s.pw[i], hh, C.BAR)
            txt(s.p, name, s.px[i] + 8, hy, 120, hh, scale=0.85)
            s.hc.append(txt(s.p, '', s.px[i] + 100, hy, s.pw[i] - 108,
                        hh, scale=0.65, align='right', color=C.DIM))
            s.dk.append(rect(s.p, s.px[i], s.ly, s.pw[i], s.ph, C.PANE))
            s.lh[i] = s.ph
            s.sc[i] = sw(parent=s.p, color=C.TXT, size=(s.pw[i], s.ph),
                         position=(s.px[i], s.ly), border_opacity=0)
            s.cs[i] = cw(parent=s.sc[i], size=(s.pw[i], s.ph), background=False)
        s.fsrc()
        s.relayout()
        s.fstat()
        s.scan()
        snd('powerup01')

    def fill(s, i, rows):
        for _ in s.kids[i] + s.bands[i]:
            _.delete()
        s.kids[i], s.bands[i] = [], []
        w = s.pw[i] - 14
        fy = max(len(rows) * 30, s.lh[i] - 5)
        cw(s.cs[i], size=(w, fy))
        for j, r in enumerate(rows):
            y0 = fy - 30 * j - 30
            tag = r.get('tag')
            s.bands[i].append(rect(s.cs[i], 0, y0, w, 30, C.SEL, 1.0 if r.get('sel') else 0.0))
            t = tw(parent=s.cs[i], text=r['tx'], glow_type='uniform', click_activate=True, selectable=True,
                   position=(8, y0), size=(w - 8, 30), maxwidth=w - 16 - (84 if tag else 0),
                   h_align='left', v_align='center', color=r['co'])
            tw(t, on_activate_call=r['cb'])
            s.kids[i].append(t)
            if tag:
                txt(s.cs[i], tag[0], w - 90, y0, 84, 30, scale=0.65, align='right', color=tag[1])

    def scol(s, i):
        a = allsrc()
        if i == s.si:
            return C.TXT
        c = C.WARN if i >= len(SRC) else C.TXT
        return c if cget(a[i]) else tuple(_ * 0.5 for _ in c)

    def fsrc(s):
        a = allsrc()
        s.fill(0, [dict(tx=nm(_), co=s.scol(i), cb=CallPartial(s.pick, i), sel=(i == s.si))
               for i, _ in enumerate(a)])
        tw(s.hc[0], text=f'{len(a)}')
        s.fbtn()

    def fbtn(s):
        c = s.si is not None and cget(allsrc()[s.si])
        buw(s.bl.button, label='Re-pull' if c else 'Load')

    def ffont(s):
        if s.si is None:
            s.fl = []
            tw(s.hc[1], text='')
            return s.fill(1, [dict(tx='Pick a source', co=C.DIM, cb=lambda: 0)])
        a = allsrc()[s.si]
        d = cget(a)
        if d is None:
            s.fl = []
            tw(s.hc[1], text='')
            return s.fill(1, [dict(tx='Not loaded yet. Press Load.', co=C.DIM, cb=lambda: 0)])
        s.fl = d['it']
        tw(s.hc[1], text=f'{len(s.fl)}')
        b = [basename(_['p']) for _ in s.fl]
        u = len(set(b)) != len(b)
        c = var('cur')
        live = bool(c and s.st and s.st['bad'])
        s.fill(1, [dict(tx=(_['p'] if u else b[i]), co=C.TXT, cb=CallPartial(s.fpick, i), sel=(i == s.fi),
                        tag=(('installed', C.GOOD) if live and c.get('r') == nm(a) and c.get('n') == basename(_['p']) else None))
                   for i, _ in enumerate(s.fl)])

    def fstat(s):
        s.fcur()
        s.fsel()

    def fcur(s):
        st = s.st
        if st is None:
            return tw(s.t1, text='Checking installed font...', color=C.DIM)
        c = var('cur')
        if not st['total']:
            tw(s.t1, text='Game font pages not found (needs 1.8)', color=C.DIM)
        elif not st['bad']:
            c and var('cur', {})
            tw(s.t1, text='Installed: Default (original)', color=C.TXT)
        else:
            n = c['n'] if c else 'Custom font'
            tw(s.t1, text='Installed: ' + n + (f'   ({c["r"]})' if c else ''), color=C.GOOD)

    def fsel(s):
        ad, z = 'Sources', ''
        if s.si is not None:
            a = allsrc()[s.si]
            d = cget(a)
            ad += ' > ' + nm(a)
            z = f'{len(s.fl)} fonts - pulled {ago(d["t"])}' if d else 'not loaded'
        if s.fi is not None and s.fi < len(s.fl):
            ad += ' > ' + basename(s.fl[s.fi]['p'])
            z += f'   -   {s.fl[s.fi]["s"] // 1024} KB'
        tw(s.ad, text=ad)
        tw(s.t2, text=z or 'No source selected')

    def scan(s):
        s.st = None
        mt = bam()
        r = s.sr = dict(done=False, v=None)

        def go():
            try:
                r['v'] = font_state(mt)
            except Exception:
                r['v'] = dict(total=0, bad=0)
            r['done'] = True
        Thread(target=go, daemon=True).start()
        s.sm = tuck(0.1, s.scan_tick, repeat=True)
        s.fcur()

    def scan_tick(s):
        if not s.p.exists():
            s.sm = None
            return
        if s.sr['done']:
            s.sm = None
            s.st = s.sr['v']
            c = var('cur')
            s.fcur()
            var('cur') and s.ffont()
            c and s.st['total'] and s.st['bad'] < c.get('k', 1) and s.lost(c)

    def lost(s, c):
        s.st['bad'] and var('cur', dict(c, k=s.st['bad']))
        d = Dialog(title='Font reset', text=f'Your installed font ({c["n"]}) was reset,\nprobably by a game update.\nApply it again to bring it back.',
                   action_label='OK', cancel_label=None)
        cw(d.root, on_cancel_call=d.dismiss)

    def pick(s, i):
        s.si = i
        s.fi = None
        snd('deek')
        for j, k in enumerate(s.kids[0]):
            tw(k, color=s.scol(j))
            iw(s.bands[0][j], opacity=1.0 if j == i else 0.0)
        s.fbtn()
        s.ffont()
        s.fsel()
        s.pv_req()

    def fpick(s, i):
        s.fi = i
        snd('deek')
        for j, b in enumerate(s.bands[1]):
            iw(b, opacity=1.0 if j == i else 0.0)
        s.fsel()
        s.pv_req()

    def tst(s, m, ok=True):
        if not m:
            return
        try:
            s.tt and not s.tt.transitioning_out and s.tt.dismiss()
            p = s.ov.root if s.ov and not s.ov.closed else s.p
            s.tt = Toast(parent=p, text=m, duration=2.6, color=(
                0.05, 0.3, 0.1) if ok else (0.45, 0.1, 0.1))
        except Exception:
            SM(m, color=C.TXT if ok else (1, 0.4, 0.4))

    def blk(s, m=None):
        snd('block')
        m and s.tst(m, False)

    def loaded(s):
        s.fi = None
        for j, k in enumerate(s.kids[0]):
            tw(k, color=s.scol(j))
        s.fbtn()
        s.ffont()
        s.fsel()
        s.pv_req()

    def load(s):
        if s.busy or s.ov:
            return
        if s.si is None:
            return s.blk('Pick a source first.')
        a = allsrc()[s.si]
        s.run('Loading ' + nm(a), lambda t: do_list(t, a), s.loaded)

    def load_all(s):
        if s.busy or s.ov:
            return
        todo = [a for a in allsrc() if cget(a) is None]
        if not todo:
            return s.blk('Every source is cached. Pick one and press Re-pull for fresh data.')
        s.run(f'Loading {len(todo)} sources', lambda t: do_list_all(t, todo), s.loaded)

    def apply(s):
        if s.busy or s.ov:
            return
        if s.si is None or s.fi is None:
            return s.blk('Pick a font first.')
        a = allsrc()[s.si]
        it = s.fl[s.fi]
        mt = bam()
        s.run('Applying ' + basename(it['p']), lambda t: do_apply(t, a, it, mt), s.scan)

    def reset(s):
        if s.busy or s.ov:
            return
        mt = bam()
        s.run('Resetting font', lambda t: do_reset(t, mt), s.scan)

    def rm(s):
        if s.busy or s.ov:
            return
        if s.si is None:
            return s.blk('Pick a source first.')
        if s.si < len(SRC):
            return s.blk("Built-in sources can't be removed.")
        a = allsrc()[s.si]

        def go():
            u = list(var('src') or [])
            u.pop(s.si - len(SRC))
            var('src', u)
            cdel(a)
            s.si = s.fi = None
            snd('laser')
            s.pv_req()
            s.fsrc()
            s.ffont()
            s.fsel()
        d = Dialog(title='Remove source', text=f'Remove {nm(a)} and its cached list?',
                   action_label='Remove', action_callback=go, cancel_label='Cancel')
        cw(d.root, on_cancel_call=d.dismiss)
        snd('powerup01')

    def add(s):
        if s.busy or s.ov:
            return
        m = s.M
        rx, ry = res()
        w, h = min(rx * 0.8, 640), 196
        f = s.ov = Frame(w, h, 'Add source', s.add_close, outside=True)
        win = f.win
        txt(win, 'owner/repo[/path][@ref] or a GitHub URL', m,
            h - TH - 32, w - 2 * m, 24, scale=0.75, color=C.DIM)
        box = TextBox(parent=win, position=(m, h - TH - 32 - 48),
                      size=(w - 2 * m, 42), hint='JetBrains/JetBrainsMono/fonts/ttf')

        def ok():
            a = parse(box.text or '')
            if not a:
                return s.blk('Invalid source.')
            if nm(a) in [nm(_) for _ in allsrc()]:
                return s.blk('Already in the list.')
            var('src', list(var('src') or []) + [a])
            s.add_close(quiet=True)
            s.fsrc()
            s.pick(len(allsrc()) - 1)
        half = (w - 2 * m) / 2
        button(win, 'Cancel', s.add_close, m, m, half, 40)
        button(win, 'Add', ok, m + half, m, half, 40, color=C.OKB)
        cw(f.root, selected_child=box.button)
        snd('powerup01')
        teck(0.3, lambda: not f.closed and box.root.exists() and box.press())

    def add_close(s, quiet=False):
        f = s.ov
        if not f or s.busy:
            return
        quiet or snd('laser')
        f.close()
        s.ov = None

    def run(s, title, fn, then):
        s.busy = t = Task()
        s.fin = 0
        s.then = then
        m = s.M
        rx, ry = res()
        w = min(rx * 0.85, 760)
        h = min(ry * 0.9, TH + 2 * m + 20 * s.NL + 118)
        s.nl = nl = max(2, int((h - TH - 2 * m - 118) // 20))
        f = s.ov = Frame(w, h, title, s.ov_back)
        win = f.win
        s.ol = [txt(win, '', m + 6, h - TH - m - 20 * (i + 1), w - 2 *
                    m - 12, 20, scale=0.6, color=C.DIM) for i in range(nl)]
        s.pb = PBar(win, (m + 6, 62), (w - 2 * m - 12, 16))
        s.bpc = txt(win, '', m, 84, w - 2 * m, 22, scale=0.65, align='center')
        s.ob = button(win, 'Cancel', s.ovx, (w - 200) / 2, m, 200, 40)
        cw(f.root, selected_child=s.ob.button)
        s.tm = tuck(0.05, s.tick, repeat=True)
        Thread(target=s.work, args=(fn, t), daemon=True).start()
        snd('powerup01')

    def work(s, fn, t):
        try:
            t.res = fn(t)
        except Stop:
            t.res = 'Cancelled'
            t.log('Cancelled')
        except Exception as e:
            t.res = f'Failed: {e}'
            t.ok = False
            t.log(format_exc().strip().split('\n')[-1])
        t.done = True

    def tick(s):
        t = s.busy
        if not t or not s.ov or not s.ov.root.exists():
            s.tm = None
            return
        L = t.l[-s.nl:]
        for i, w in enumerate(s.ol):
            tw(w, text=L[i] if i < len(L) else '')
        p = t.p
        if t.done:
            p = 1.0 if t.ok else (p or 0)
        s.pb.set(p)
        tw(s.bpc, text='' if p is None else f'{int(p * 100)}%')
        if t.done and not s.fin:
            s.fin = 1
            buw(s.ob.button, label='OK')
            s.pb.tint(C.GOOD if t.ok else (0.8, 0.2, 0.2))
            tw(s.bpc, text=t.res, color=C.TXT if t.ok else C.BAD)
            snd('gunCocking' if t.ok else 'block')

    def ov_back(s):
        t = s.busy
        if t and t.done:
            return s.ovx()
        s.blk('Still working. Press Cancel to stop it.')

    def ovx(s):
        t = s.busy
        if not t:
            return
        if not t.done:
            t.stop = True
            return
        s.tm = None
        s.pb.kill()
        snd('laser')
        s.ov.close()
        s.ov = s.busy = None
        t.cur is not None and var('cur', t.cur)
        s.tst(t.res, t.ok)
        t.rl and rld(t.rl == 2)
        s.then()

    def get_main_window_state(s):
        cls = type(s)
        return BasicMainWindowState(create_call=lambda transition, origin_widget: cls(origin_widget, transition))

    def on_main_window_close(s):
        s.pv_free()
        s.then = s.sm = s.tm = s.bl = s.ob = s.tt = None

    def bye(s):
        if s.busy or s.ov:
            return s.blk()
        s.pv_free()
        s.then = s.sm = s.tm = None
        s.main_window_back()
        snd('laser')

    def relayout(s):
        ph, ly, x0, rw = s.ph, s.ly, s.px[1], s.pw[1]
        lh = int(ph * 0.44) if s.pvon else ph
        s.lh[1] = lh
        iw(s.dk[1], size=(rw, lh), position=(x0, ly + ph - lh))
        sw(s.sc[1], size=(rw, lh), position=(x0, ly + ph - lh))
        s.pv_free()
        if s.pvon:
            s.pv_build(x0, ly, rw, ph - lh - s.M)
        s.ffont()

    def pv_toggle(s, v):
        var('prev', bool(v))
        s.pvon = bool(v)
        s.relayout()
        s.pv_req()

    def pv_build(s, x0, y0, w, h):
        b = s.pvbox = cw(parent=s.p, position=(x0, y0), size=(w, h), background=False)
        rect(b, 0, 0, w, h, C.PANE)
        rect(b, 0, h - 24, w, 24, C.BAR)
        txt(b, 'Preview', 8, h - 24, 90, 24, scale=0.8)
        s.pst = txt(b, '', 96, h - 24, w - 104, 24, scale=0.65, align='right', color=C.DIM)
        s.pc = cw(parent=b, position=(0, 0), size=(w, h - 24), background=False)
        s.pa = (w - 16, max(10, h - 24 - 30))
        s.pool = [rect(s.pc, 0, 0, 1, 1, C.TXT, 0.0) for _ in range(PV_POOL)]
        s.gpool = [rect(s.pc, 0, 0, 1, 1, C.GUIDE, 0.0) for _ in range(PV_GUIDES)]
        s.pbw = w
        tw(s.pst, text='Pick a font to preview')

    def pv_free(s):
        s.ptok = None
        s.pt = s.pn = s.pvs = None
        if s.pk and not s.pk.done:
            s.pk.stop = True
        s.pk = None
        if s.pbar:
            s.pbar.kill()
        s.pbar = None
        if s.pvbox:
            try:
                s.pvbox.delete()
            except Exception:
                pass
        s.pvbox = s.pc = None
        s.pool, s.gpool = [], []

    def pv_stop(s):
        s.ptok = None
        if s.pk and not s.pk.done:
            s.pk.stop = True
        s.pk = s.pt = s.pn = None
        if s.pbar:
            s.pbar.kill()
        s.pbar = None
        v, s.pvs = s.pvs, None
        v and s.pv_clear(v)

    def pv_req(s):
        if not s.pvon or not s.pc or not s.pc.exists():
            return
        s.pv_stop()
        if s.si is None or s.fi is None or s.fi >= len(s.fl):
            return tw(s.pst, text='Pick a font to preview', color=C.DIM)
        a, it = allsrc()[s.si], s.fl[s.fi]
        key = (tfile(a, it), s.pa)
        if key in PCACHE:
            return s.pv_play(PCACHE[key])
        tw(s.pst, text='Waiting...', color=C.DIM)
        tok = s.ptok = object()
        teck(0.35, lambda: s.pv_go(tok, a, it, key))

    def pv_go(s, tok, a, it, key):
        if tok is not s.ptok or not s.pvon or not s.pc or not s.pc.exists():
            return
        s.pkey = key
        s.pk = t = Task()

        def work():
            try:
                do_preview(t, a, it, s.pa)
            except Stop:
                t.res = 'Cancelled'
            except Exception as e:
                t.res = f'Failed: {e}'
                t.ok = False
            t.done = True
        Thread(target=work, daemon=True).start()
        s.pt = tuck(0.1, s.pv_poll, repeat=True)

    def pv_poll(s):
        t = s.pk
        if not t or not s.pc or not s.pc.exists():
            s.pt = None
            return
        if not t.done:
            tw(s.pst, text=t.l[-1] if t.l else 'Working...', color=C.DIM)
            if not s.pbar:
                s.pbar = PBar(s.pc, (12, 8), (s.pbw - 24, 14))
            s.pbar.set(t.p)
            return
        s.pt = None
        s.pk = None
        s.pbar and s.pbar.kill()
        s.pbar = None
        if t.ok and t.out:
            len(PCACHE) > 8 and PCACHE.pop(next(iter(PCACHE)))
            PCACHE[s.pkey] = t.out
            s.pv_play(t.out)
        else:
            tw(s.pst, text=t.res if t.res != 'ok' else 'Nothing to show', color=C.BAD)

    def pv_play(s, frames):
        s.pvs = dict(f=frames, i=0, ph='in', k=0, shown=0, g=0)
        s.pn = tuck(0.08, s.pv_tick, repeat=True)

    def pv_at(s, fr):
        return (s.pw[1] - fr['w']) / 2, 30 + (s.pa[1] - fr['h']) / 2

    def pv_clear(s, v):
        if not s.pc or not s.pc.exists():
            return
        for j in range(v['shown']):
            iw(s.pool[j], opacity=0.0)
        for j in range(v['g']):
            iw(s.gpool[j], opacity=0.0)
        v['shown'] = v['g'] = 0

    def pv_tick(s):
        v = s.pvs
        if not v or not s.pc or not s.pc.exists():
            s.pn = None
            return
        fr = v['f'][v['i']]
        if v['ph'] == 'in':
            ox, oy = s.pv_at(fr)
            if v['k'] == 0:
                for j, (x, y, w, h) in enumerate(fr['g']):
                    iw(s.gpool[j], position=(ox + x, oy + fr['h'] - y - h),
                       size=(w, h), opacity=0.9)
                v['g'] = len(fr['g'])
                tw(s.pst, text=f'{v["i"] + 1}/{len(v["f"])}   {fr["t"]}', color=C.DIM)
            n = len(fr['runs'])
            tgt = n if v['k'] + 1 >= PV_STEPS else n * (v['k'] + 1) // PV_STEPS
            for j in range(v['shown'], tgt):
                x, y, w, h = fr['runs'][j]
                iw(s.pool[j], position=(ox + x, oy + fr['h'] - y - h), size=(w, h), opacity=1.0)
            v['shown'] = tgt
            v['k'] += 1
            if v['k'] >= PV_STEPS:
                v['ph'], v['k'] = 'hold', 0
        elif v['ph'] == 'hold':
            v['k'] += 1
            if v['k'] >= PV_HOLD:
                v['ph'] = 'out'
        else:
            s.pv_clear(v)
            v['i'] = (v['i'] + 1) % len(v['f'])
            v['ph'], v['k'] = 'in', 0

# ba_meta require api 9
# ba_meta export babase.Plugin


class byBordd(Plugin):
    def __init__(s): return makedirs(cdir(), exist_ok=True)
    def on_app_running(s): return teck(0.1, s.kang)
    def post_reload(s): return None
    def on_reload(s): return None

    def kang(s):
        from typing import override
        from bacommon.docui.routes import PressSound
        from bacommon.langstr import LangStrSpecValue
        from bacommon.docui.v2 import ButtonRowLayout, Local
        from bauiv1lib.settings import allsettingsdocui as sd
        ACT = 'fontman'
        FM_SCALE = 2.8
        Base = sd.AllSettingsController

        class FontManSettingsController(Base):
            @override
            def fulfill_route(self, route):
                resp = super().fulfill_route(route)
                row = resp.page.rows[0]
                if app.ui_v1.uiscale is not UIScale.SMALL:
                    row.layout = ButtonRowLayout.FIXED
                t = row.buttons[-1]
                icon, label = t.decorations[0], t.decorations[-1]
                lit = LangStrSpecValue.literal
                row.buttons.append(replace(
                    t,
                    widget_id=ACT,
                    selected=False,
                    action=Local(immediate_local_action=ACT),
                    decorations=[
                        replace(label, shadow=1, text=lit('FM'), big=True, position=icon.position, size=icon.size,
                                scale=FM_SCALE, flatness=-2.0, color=(0, 1.5, 1.5, 1.0)),
                        replace(label, text=lit('Font Manager')),
                    ]
                ))
                return resp

            @override
            def get_local_action_press_sound(self, name):
                if name == ACT:
                    return PressSound.NONE
                return super().get_local_action_press_sound(name)

            @override
            def local_action(self, action):
                if action.name != ACT:
                    return super().local_action(action)
                w = action.window
                if not w.main_window_has_control():
                    return
                w.main_window_replace(lambda: FontMan(action.widget))
        sd.AllSettingsController = FontManSettingsController
