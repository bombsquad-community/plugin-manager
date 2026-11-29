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
from zlib import decompress
from base64 import b64decode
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

try: from _babase import reload_changed_media
except ImportError: reload_changed_media = None
try: from _babase import reload_media
except ImportError: reload_media = None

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
plat = lambda: str(getattr(app.env, 'platform', 'unknown'))
pvk = lambda i: i[0] if i else BC7 if tprof() == 'desktop_v1' and plat() not in MOB else 43

def tprof():
    try: return preferred_texture_profile()
    except Exception: return 'fallback_v1'

def b7p(a, b, x):
    if x[0] > 7: a, b, x = b, a, [15 - i for i in x]
    v = 64 | CL | a >> 1 << 49 | b >> 1 << 56 | (a & 1) << 63 | (b & 1) << 64 | x[0] << 65
    for i, q in enumerate(x[1:]): v |= q << 68 + 4 * i
    return v.to_bytes(16, 'little')

def b7k(v):
    if v not in B7C: B7C[v] = b7p(v & ~1, v | 1, [15 if v & 1 else 0] * 16)
    return B7C[v]

def b7b(v):
    lo, hi = min(v), max(v)
    if lo == hi: return b7k(lo)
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
    b = pack('<IIIIII', 0, 2 | 40 << 16, 134 | 1 << 8 | 2 << 16, 3 | 3 << 8, 16, 0) + pack('<HBBIII', 0, 127, 0, 0, 0, 0xFFFFFFFF)
    return pack('<I', 4 + len(b)) + b

def bc7_size(W, H, n):
    t = 0
    for i in range(n): t += -(-max(1, W >> i) // 4) * -(-max(1, H >> i) // 4) * 16
    return 12 + 68 + 24 * n + 44 + t

def write_ktx2_bc7(alpha, S, nlevels=None, pad_to=None):
    W, H = S if isinstance(S, tuple) else (S, S)
    lv = [bc7_encode_level(m, max(1, W >> i), max(1, H >> i)) for i, m in enumerate(_mips(alpha, W, H, nlevels))]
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

_COUNTS = [258, 158, 130, 152, 283, 157, 138, 4]

_BLOB = (
    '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'
)

def load_metrics():
    raw = decompress(b64decode(''.join(_BLOB)))
    flat = unpack('<%df' % (len(raw) // 4), raw)
    pages, i = {}, 0
    for p, n in enumerate(_COUNTS):
        pages[p] = [list(flat[i + 9 * j:i + 9 * j + 9]) for j in range(n)]
        i += 9 * n
    return Metrics(pages)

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

cdir = lambda: join(app.env.cache_directory, 'FontMan')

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
        try: wr(f, dumps(FMT).encode())
        except Exception: pass
    elif isfile(f) and not FMT:
        try: FMT.update(load(open(f)))
        except Exception: pass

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
        log(f'  {what}, {canon} bytes, {time() - t1:.1f}s')
        pg((j + 1) / len(jobs))
    log(f'Wrote {wrote} blobs in {time() - t0:.0f}s')
    return wrote

cs = lambda c: c.value
_snake = lambda n: sub(r'(?<=[a-z0-9])(?=[A-Z])', '_', n).lower()
def _find(kind, name):
    n = _snake(splitext(name)[0])
    for w in (_CMA, _UIA, _CLA):
        g = getattr(w, kind, None)
        h = getattr(g, n, None) if g is not None else None
        if h is not None and callable(getattr(h, 'get', None)): return h
def gt(n):
    h = _find('textures', n)
    if h is None: raise KeyError(f'No texture asset named {n!r}')
    return h.get()
def gs(n):
    h = _find('audio', n)
    if h is None: raise KeyError(f'No sound asset named {n!r}')
    return h.get()
def snd(n, d=0.16):
    l = gs(n)
    l.play()
    d and teck(d, l.stop)
    return l

def var(k, v=None):
    c = app.config; k = 'fnm_' + k
    if v is None: return c.get(k)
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
nm = lambda s: s['r'] + ('/' + s['p'] if s['p'] else '') + ('@' + s['f'] if s['f'] != 'HEAD' else '')
allsrc = lambda: SRC + list(var('src') or [])
slug = lambda s: sub(r'[^\w.\-]+', '_', s)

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
    try: remove(sfile(src))
    except OSError: pass

def tfile(src, it):
    return join(cdir(), 'fonts', slug(src['r'].replace('/', '-') + '-' + it['p'].replace('/', '-')))

def tpurge(src):
    d = join(cdir(), 'fonts')
    p = slug(src['r'].replace('/', '-') + '-')
    try:
        for f in listdir(d):
            if f.startswith(p):
                try: remove(join(d, f))
                except OSError: pass
    except OSError: pass

def ago(t):
    s = max(0, int(time() - t))
    for n, u in ((86400, 'd'), (3600, 'h'), (60, 'm')):
        if s >= n: return f'{s // n}{u} ago'
    return 'just now'

def parse(t):
    t = t.strip().rstrip('/')
    if m := match(r'https?://github\.com/([^/\s]+)/([^/\s]+?)(?:\.git)?(?:/tree/([^/\s]+)(?:/(\S*))?)?$', t):
        o, r, f, p = m.groups()
        return dict(r=f'{o}/{r}', p=(p or '').strip('/'), f=f or 'HEAD')
    f = 'HEAD'
    if '@' in t: t, f = t.rsplit('@', 1)
    q = [_ for _ in t.split('/') if _]
    q = [_.removesuffix('.git') if i == 1 else _ for i, _ in enumerate(q)]
    if len(q) < 2 or not all(fullmatch(r'[\w.\-]+', _) for _ in q[:2]): return None
    return dict(r='/'.join(q[:2]), p='/'.join(q[2:]), f=f.strip() or 'HEAD')

class Stop(Exception): pass

def rld():
    try: reload_changed_media and reload_changed_media()
    except Exception: pass
    reload_media and teck(1.5, reload_media)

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
        if s.stop: raise Stop

def get(u, t=None, pg=None):
    try: r = urlopen(Request(u, headers=UA), timeout=30)
    except HTTPError as e:
        if e.code == 403 and e.headers.get('x-ratelimit-remaining') == '0':
            raise RuntimeError('GitHub rate limit hit, resets ' + strftime('%H:%M', localtime(int(e.headers.get('x-ratelimit-reset', 0)))))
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
        except HTTPError as e: t.log(f'HTTP {e.code}')
    if not d: raise RuntimeError('Could not list ' + nm(src))
    its = []
    for e in d['tree']:
        q = e['path']
        if e['type'] != 'blob' or not q.lower().endswith('.ttf'): continue
        if rel: q = p + '/' + q
        elif p and not q.startswith(p + '/'): continue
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
        except Stop: raise
        except Exception as e:
            bad += 1
            t.log(f'  failed: {e}')
            if 'rate limit' in str(e): break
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
        install(dst, ents, t.log, lambda f: t.pg(0.1 + f * 0.9), t.chk)
    except Stop: raise
    except Exception:
        try: remove(dst)
        except OSError: pass
        raise
    t.cur = dict(n=fn, r=nm(src))
    t.ok = t.rl = True
    return f'Installed {fn}. Reloading fonts...'

def do_reset(t, mt):
    A = _ctx()
    jobs = font_jobs(mt)
    if not jobs: raise RuntimeError('Game font pages not found (needs 1.8)')
    t.log(f'Checking {len(jobs)} font files')
    bad = []
    for i, (h, (n, v)) in enumerate(jobs.items()):
        t.chk()
        if blob_state(h) == 'custom': bad.append((h, v[0]))
        t.pg((i + 1) / len(jobs) * 0.5)
    t.cur = {}
    if not bad:
        t.ok = True
        t.log('All font files are original')
        return 'Already using the original font.'
    for i, (h, canon) in enumerate(bad):
        t.chk()
        remove(A._writable_blob_path(h))
        t.log(f'Dropped {h[:8]}, ' + ('bundled copy takes over' if bundled_cas_blob_size(h) == canon else 'game re-downloads it'))
        t.pg(0.5 + (i + 1) / len(bad) * 0.5)
    t.ok = t.rl = True
    return f'Reset {len(bad)} files. Reloading fonts...'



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
        s.border = iw(parent=s.root, size=size, position=(0, 0), texture=gt('white'), color=s.border_color)
        s.button = buw(parent=s.root, size=s.button_size, position=(pad_x, pad_y), label=s.label, enable_sound=False, texture=gt('white'), color=s.color, textcolor=s.textcolor, on_activate_call=s.on_activate_call)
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
        s.cap_l = iw(parent=s.root, texture=gt('circle'), position=(0, 0), size=(height, height), color=s.color, opacity=0.0)
        s.cap_r = iw(parent=s.root, texture=gt('circle'), position=(width - height, 0), size=(height, height), color=s.color, opacity=0.0)
        s.body_widget_bg = iw(parent=s.root, texture=gt('white'), color=s.color, position=(height / 2, 0), size=(width - height, height), opacity=0.0)
        s.text_col = (1, 1, 1)
        s.text_widget = tw(parent=s.root, position=(0, 0), size=size, text=text, h_align='center', v_align='center', maxwidth=max(1.0, width - pad_x * 2), color=(*s.text_col, 0.0))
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
        iw(parent=s.root, texture=gt('circle'), position=(size[0] - size[1], 0), size=(size[1], size[1]), color=col)
        iw(parent=s.root, texture=gt('white'), color=col, position=(size[1] / 2, s.bleed), size=(size[0] - size[1], size[1] - s.bleed * 2.0))
        s.wear()
        s.button = buw(parent=s.root, texture=gt('empty'), enable_sound=False, label='', size=size, position=(0, 0), on_activate_call=s.toggle)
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
        s.capsule_l = iw(parent=s.root, texture=gt('circle'), position=(rim, rim), size=(chunk_h, chunk_h), color=juice)
        s.capsule_r = iw(parent=s.root, texture=gt('circle'), position=(pize[0] - pize[1] + rim, rim), size=(chunk_h, chunk_h), color=juice)
        s.capsule_bar = iw(parent=s.root, texture=gt('white'), color=juice, position=(pize[1] / 2, rim + s.bg_bleed), size=(bar_w, chunk_h - s.bg_bleed * 2.0))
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
        s.thumb = iw(parent=s.root, texture=gt('circle'), position=(nub_x, nub_y), size=(blob_size, blob_size), color=blob)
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
            d = iw(parent=s.root, texture=gt('circle'), position=(dx, dy), size=(dot, dot), color=juice, opacity=s.anim_t)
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
        iw(parent=s.root, texture=gt('circle'), position=(0, 0), size=(pize[1], pize[1]), color=border_col)
        iw(parent=s.root, texture=gt('circle'), position=(pize[0] - pize[1], 0), size=(pize[1], pize[1]), color=border_col)
        iw(parent=s.root, texture=gt('white'), color=border_col, position=(pize[1] / 2, 0), size=(pize[0] - pize[1], pize[1]))
        rim = pize[1] * 0.12
        chunk = (pize[0] - rim * 2, pize[1] - rim * 2)
        chunk_y = rim
        empty_col = (0.55, 0.55, 0.55)
        iw(parent=s.root, texture=gt('circle'), position=(rim, chunk_y), size=(chunk[1], chunk[1]), color=empty_col)
        iw(parent=s.root, texture=gt('circle'), position=(rim + chunk[0] - chunk[1], chunk_y), size=(chunk[1], chunk[1]), color=empty_col)
        s.track = iw(parent=s.root, texture=gt('white'), color=empty_col, position=(rim + chunk[1] / 2, chunk_y), size=(chunk[0] - chunk[1], chunk[1]))
        s.rim = rim
        s.chunk = chunk
        s.chunk_y = chunk_y
        s.cap_l = iw(parent=s.root, texture=gt('circle'), position=(rim, chunk_y), size=(chunk[1], chunk[1]), color=s.color, opacity=0.0 if s.indeterminate else 1.0)
        chunk_t = 0.0 if s.indeterminate else s.value
        s.fill = iw(parent=s.root, texture=gt('white'), color=s.color, position=(rim + chunk[1] / 2, chunk_y), size=(max(0.0, chunk[0] * chunk_t - chunk[1] / 2), chunk[1]))
        s.wave_l = None
        s.wave_r = None
        s.wave_h = None
        if s.indeterminate:
            s.wave_l = iw(parent=s.root, texture=gt('circle'), position=(rim, chunk_y), size=(chunk[1], chunk[1]), color=s.color, opacity=1.0)
            s.wave_r = iw(parent=s.root, texture=gt('circle'), position=(rim + chunk[0] - chunk[1], chunk_y), size=(chunk[1], chunk[1]), color=s.color, opacity=0.0)
            s.wave_h = iw(parent=s.root, texture=gt('circle'), position=(rim, chunk_y), size=(chunk[1], chunk[1]), color=s.color, opacity=0.0)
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
        s.bg_widget = iw(parent=s.root, texture=gt('white'), size=pize, position=(0, 0), color=s.color, opacity=0.0)
        s.border_widget = iw(parent=s.root, texture=gt('white'), size=(pize[0] + 2, pize[1] + 2), position=(-1, -1), color=(0.6, 0.6, 0.6), opacity=0.0)
        s.border_fill_widget = iw(parent=s.root, texture=gt('white'), size=pize, position=(0, 0), color=s.color, opacity=0.0)
        titlebar_y = pize[1] - titlebar_h
        s.titlebar_widget = iw(parent=s.root, texture=gt('white'), size=(pize[0], titlebar_h), position=(0, titlebar_y), color=(0.88, 0.88, 0.88), opacity=0.0)
        icon_head_x = margin * 0.5
        icon_head_y = titlebar_y + (titlebar_h - icon_size) / 2
        s.icon_head_widget = iw(parent=s.root, texture=gt('white'), size=(icon_size, icon_size), position=(icon_head_x, icon_head_y), color=(0.5, 0.5, 0.5), opacity=0.0)
        eye_size = icon_size * 0.16
        eye_y = icon_head_y + icon_size * 0.58
        eye_l_x = icon_head_x + icon_size * 0.22
        eye_r_x = icon_head_x + icon_size * 0.62
        s.icon_eye_l_widget = iw(parent=s.root, texture=gt('white'), size=(eye_size, eye_size), position=(eye_l_x, eye_y), color=s.color, opacity=0.0)
        s.icon_eye_r_widget = iw(parent=s.root, texture=gt('white'), size=(eye_size, eye_size), position=(eye_r_x, eye_y), color=s.color, opacity=0.0)
        mouth_w = icon_size * 0.55
        mouth_h = icon_size * 0.09
        mouth_x = icon_head_x + (icon_size - mouth_w) / 2
        mouth_y = icon_head_y + icon_size * 0.2
        s.icon_mouth_widget = iw(parent=s.root, texture=gt('white'), size=(mouth_w, mouth_h), position=(mouth_x, mouth_y), color=s.color, opacity=0.0)
        title_x = icon_head_x * 2 + icon_size - margin
        title_w = pize[0] - title_x - margin - titlebar_h
        s.title_col = (0.1, 0.1, 0.1)
        s.title_widget = tw(parent=s.root, position=(title_x, titlebar_y), size=(title_w, titlebar_h), text=title, v_align='center', maxwidth=title_w - 8, scale=0.85, color=(*s.title_col, 0.0))
        close_size = titlebar_h * 0.9
        close_inset = (titlebar_h - close_size) / 2
        s.close_textcol = (0.1, 0.1, 0.1)
        s.close_btn = buw(parent=s.root, texture=gt('white'), color=(0.88, 0.88, 0.88), textcolor=(*s.close_textcol, 0.0), enable_sound=False, size=(close_size, close_size), position=(pize[0] - close_size - close_inset, titlebar_y + close_inset), label=SpecialChar.CLOSE.value, on_activate_call=s.dismiss, opacity=0.0)
        body_top = titlebar_y
        body_bottom = btn_size[1] + margin * 2
        s.body_col = (0.15, 0.15, 0.15)
        s.body_widget = tw(parent=s.root, position=(margin, body_bottom), size=(pize[0] - margin * 2, body_top - body_bottom), text=text, h_align='left', v_align='center', maxwidth=pize[0] - margin * 2, color=(*s.body_col, 0.0))
        btn_y = margin
        rip = pize[0] - margin
        s.cancel_btn = None
        if cancel_label:
            cancel_x = rip - btn_size[0]
            s.cancel_textcol = (1, 1, 1)
            s.cancel_btn = buw(parent=s.root, texture=gt('white'), color=(0.45, 0.45, 0.45), textcolor=(*s.cancel_textcol, 0.0), enable_sound=False, size=btn_size, position=(cancel_x, btn_y), label=cancel_label, on_activate_call=CallPartial(s.press, cancel_callback), opacity=0.0)
            action_x = cancel_x - btn_gap - btn_size[0]
        else:
            action_x = rip - btn_size[0]
        s.action_textcol = (1, 1, 1)
        s.action_btn = buw(parent=s.root, texture=gt('white'), color=(0.0, 0.0, 0.0), textcolor=(*s.action_textcol, 0.0), enable_sound=False, size=btn_size, position=(action_x, btn_y), label=action_label, on_activate_call=CallPartial(s.press, action_callback), opacity=0.0)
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
        text_x = s.pad_left + (s.scale - 1.0) * (s.max_text_w / 2.0) if s.scale != 1.0 else s.pad_left
        s.text_x = text_x
        cursor_h = size[1] * 0.52
        s.cursor_y = (size[1] - cursor_h) / 2.0
        s.cursor_h = cursor_h
        s.root = cw(parent=parent, size=size, background=False, position=position)
        s.border = iw(parent=s.root, texture=gt('white'), size=size, position=(0, 0), color=(0.0, 0.0, 0.0))
        s.bg = iw(parent=s.root, texture=gt('white'), size=(size[0] - s.border_thick * 2.0, size[1] - s.border_thick * 2.0), position=(s.border_thick, s.border_thick), color=(1.0, 1.0, 1.0))
        s.button = buw(parent=s.root, texture=gt('empty'), enable_sound=False, label='', size=size, position=(0, 0), on_activate_call=s.press, on_select_call=s.focus)
        s.engine = tw(parent=s.root, size=(0, 0), position=(-999, -999), text=s.text, editable=True)
        s.hint_widget = tw(parent=s.root, position=(s.text_x, 0), size=(s.max_text_w, size[1]), text=s.hint, v_align='center', h_align='left', scale=s.scale, color=(0.55, 0.55, 0.55, 0.0 if s.text else 0.5), maxwidth=s.max_text_w)
        s.label_widget = tw(parent=s.root, position=(s.text_x, 0), size=(s.max_text_w, size[1]), text=s.text, v_align='center', h_align='left', scale=s.scale, color=(0.1, 0.1, 0.1), maxwidth=s.max_text_w)
        s.blinker = iw(parent=s.root, texture=gt('white'), size=(1.8, s.cursor_h), position=(s.pad_left, s.cursor_y), color=(0.1, 0.1, 0.1), opacity=0.0)
        s.clear_btn = buw(parent=s.root, texture=gt('white'), enable_sound=False, size=(clear_sz, clear_sz), position=(clear_x, clear_y), color=(0.88, 0.88, 0.88), textcolor=(0.45, 0.45, 0.45), label=SpecialChar.CLOSE.value, on_activate_call=s.clear)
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
PV_SAMPLES = ('Hamburgefonstiv 0123', 'The quick brown fox', 'Pack my box with five', '!?@#$%&*()[]{}<>+=/')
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
                    while x < fw and r[x]: x += 1
                    cur.add((x0, x - x0))
                else: x += 1
        for k in list(op):
            if k not in cur: out.append(tuple(op.pop(k)))
        for k in cur:
            if k in op: op[k][3] += 1
            else: op[k] = [k[0], y, k[1], 1]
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
                if not 0 <= y < fh: continue
                iy0 = int(top + j * chp / dh)
                iy1 = max(iy0 + 1, int(ceil(top + (j + 1) * chp / dh)))
                for i in range(dw):
                    x = dx0 + i
                    if not 0 <= x < fw: continue
                    ix0 = int(left + i * cwp / dw)
                    ix1 = max(ix0 + 1, int(ceil(left + (i + 1) * cwp / dw)))
                    tot = n = 0
                    for yy in range(max(iy0, 0), min(iy1, H)):
                        o = yy * W
                        for xx in range(max(ix0, 0), min(ix1, W)):
                            tot += A[o + xx]
                            n += 1
                    if n and tot / n >= 100: rows[y][x] = 1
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
        if not gl: continue
        ink = [g for _, g in gl if g[3] > 0 and g[4] > 0]
        top_u = max([g[1] + g[4] for g in ink] or [0.7])
        bot_u = min([g[1] for g in ink] or [-0.2])
        adv = sum(g[2] for _, g in gl)
        P = min(PV_PMAX, (aw - 6) / max(adv, 0.1), (ah - 6) / max(top_u - bot_u, 0.1))
        while True:
            fr = _layout(A, W, H, gl, P, top_u, bot_u)
            if len(fr['runs']) <= PV_POOL or P < 6: break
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
    try: font = TTF(open(dst, 'rb').read())
    except Stop: raise
    except Exception:
        try: remove(dst)
        except OSError: pass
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
        buw(parent=s.root, label='', texture=gt('empty'), size=(rx, ry), position=(0, 0), enable_sound=False)
        px, py = (rx - w) / 2, (ry - h) / 2
        s.win = cw(parent=s.root, size=(w, h), position=(px, py), background=False)
        chrome(s.win, w, h, title, on_close)
    def close(s):
        if s.closed: return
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
            s.bar = ProgressBar(parent=s.p, size=s.sz, position=s.pos, value=0.0, indeterminate=(m == 'i'), color=s.co)
        if m == 'd': s.bar.set_value(max(0.0, min(1.0, v)))
    def tint(s, c):
        try:
            iw(s.bar.fill, color=c)
            iw(s.bar.cap_l, color=c)
        except Exception: pass
    def kill(s):
        try: s.bar and s.bar.delete()
        except Exception: pass
        s.bar = s.mode = None

class FontMan(MainWindow):
    main_window_should_preserve_selection = lambda s: False
    M = 10
    NL = 8
    def __init__(s, src):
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
        s.p = cw(background=False, toolbar_visibility='no_menu_minimal', size=s.size, on_cancel_call=s.bye)
        super().__init__(root_widget=s.p, transition='in_scale', origin_widget=src)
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
        Switch(parent=s.p, size=(60, 34), position=(g3 + 6, by + (bh - 34) / 2), value=s.pvon, on_value_change=s.pv_toggle)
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
            s.hc.append(txt(s.p, '', s.px[i] + 100, hy, s.pw[i] - 108, hh, scale=0.65, align='right', color=C.DIM))
            s.dk.append(rect(s.p, s.px[i], s.ly, s.pw[i], s.ph, C.PANE))
            s.lh[i] = s.ph
            s.sc[i] = sw(parent=s.p, color=C.TXT, size=(s.pw[i], s.ph), position=(s.px[i], s.ly), border_opacity=0)
            s.cs[i] = cw(parent=s.sc[i], size=(s.pw[i], s.ph), background=False)
        s.fsrc()
        s.relayout()
        s.fstat()
        s.scan()
        snd('powerup01')
    def fill(s, i, rows):
        for _ in s.kids[i] + s.bands[i]: _.delete()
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
            if tag: txt(s.cs[i], tag[0], w - 90, y0, 84, 30, scale=0.65, align='right', color=tag[1])
    def scol(s, i):
        a = allsrc()
        if i == s.si: return C.TXT
        c = C.WARN if i >= len(SRC) else C.TXT
        return c if cget(a[i]) else tuple(_ * 0.5 for _ in c)
    def fsrc(s):
        a = allsrc()
        s.fill(0, [dict(tx=nm(_), co=s.scol(i), cb=CallPartial(s.pick, i), sel=(i == s.si)) for i, _ in enumerate(a)])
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
        if st is None: return tw(s.t1, text='Checking installed font...', color=C.DIM)
        c = var('cur')
        if not st['total']: tw(s.t1, text='Game font pages not found (needs 1.8)', color=C.DIM)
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
            try: r['v'] = font_state(mt)
            except Exception: r['v'] = dict(total=0, bad=0)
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
            s.fcur()
            var('cur') and s.ffont()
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
        for j, b in enumerate(s.bands[1]): iw(b, opacity=1.0 if j == i else 0.0)
        s.fsel()
        s.pv_req()
    def tst(s, m, ok=True):
        if not m: return
        try:
            s.tt and not s.tt.transitioning_out and s.tt.dismiss()
            p = s.ov.root if s.ov and not s.ov.closed else s.p
            s.tt = Toast(parent=p, text=m, duration=2.6, color=(0.05, 0.3, 0.1) if ok else (0.45, 0.1, 0.1))
        except Exception:
            SM(m, color=C.TXT if ok else (1, 0.4, 0.4))
    def blk(s, m=None):
        snd('block')
        m and s.tst(m, False)
    def loaded(s):
        s.fi = None
        for j, k in enumerate(s.kids[0]): tw(k, color=s.scol(j))
        s.fbtn()
        s.ffont()
        s.fsel()
        s.pv_req()
    def load(s):
        if s.busy or s.ov: return
        if s.si is None: return s.blk('Pick a source first.')
        a = allsrc()[s.si]
        s.run('Loading ' + nm(a), lambda t: do_list(t, a), s.loaded)
    def load_all(s):
        if s.busy or s.ov: return
        todo = [a for a in allsrc() if cget(a) is None]
        if not todo: return s.blk('Every source is cached. Pick one and press Re-pull for fresh data.')
        s.run(f'Loading {len(todo)} sources', lambda t: do_list_all(t, todo), s.loaded)
    def apply(s):
        if s.busy or s.ov: return
        if s.si is None or s.fi is None: return s.blk('Pick a font first.')
        a = allsrc()[s.si]
        it = s.fl[s.fi]
        mt = bam()
        s.run('Applying ' + basename(it['p']), lambda t: do_apply(t, a, it, mt), s.scan)
    def reset(s):
        if s.busy or s.ov: return
        mt = bam()
        s.run('Resetting font', lambda t: do_reset(t, mt), s.scan)
    def rm(s):
        if s.busy or s.ov: return
        if s.si is None: return s.blk('Pick a source first.')
        if s.si < len(SRC): return s.blk("Built-in sources can't be removed.")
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
        if s.busy or s.ov: return
        m = s.M
        rx, ry = res()
        w, h = min(rx * 0.8, 640), 196
        f = s.ov = Frame(w, h, 'Add source', s.add_close, outside=True)
        win = f.win
        txt(win, 'owner/repo[/path][@ref] or a GitHub URL', m, h - TH - 32, w - 2 * m, 24, scale=0.75, color=C.DIM)
        box = TextBox(parent=win, position=(m, h - TH - 32 - 48), size=(w - 2 * m, 42), hint='JetBrains/JetBrainsMono/fonts/ttf')
        def ok():
            a = parse(box.text or '')
            if not a: return s.blk('Invalid source.')
            if nm(a) in [nm(_) for _ in allsrc()]: return s.blk('Already in the list.')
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
        if not f or s.busy: return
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
        s.ol = [txt(win, '', m + 6, h - TH - m - 20 * (i + 1), w - 2 * m - 12, 20, scale=0.6, color=C.DIM) for i in range(nl)]
        s.pb = PBar(win, (m + 6, 62), (w - 2 * m - 12, 16))
        s.bpc = txt(win, '', m, 84, w - 2 * m, 22, scale=0.65, align='center')
        s.ob = button(win, 'Cancel', s.ovx, (w - 200) / 2, m, 200, 40)
        cw(f.root, selected_child=s.ob.button)
        s.tm = tuck(0.05, s.tick, repeat=True)
        Thread(target=s.work, args=(fn, t), daemon=True).start()
        snd('powerup01')
    def work(s, fn, t):
        try: t.res = fn(t)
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
        for i, w in enumerate(s.ol): tw(w, text=L[i] if i < len(L) else '')
        p = t.p
        if t.done: p = 1.0 if t.ok else (p or 0)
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
        if t and t.done: return s.ovx()
        s.blk('Still working. Press Cancel to stop it.')
    def ovx(s):
        t = s.busy
        if not t: return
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
        t.rl and rld()
        s.then()
    def bye(s):
        if s.busy or s.ov: return s.blk()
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
        if s.pvon: s.pv_build(x0, ly, rw, ph - lh - s.M)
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
        if s.pk and not s.pk.done: s.pk.stop = True
        s.pk = None
        if s.pbar: s.pbar.kill()
        s.pbar = None
        if s.pvbox:
            try: s.pvbox.delete()
            except Exception: pass
        s.pvbox = s.pc = None
        s.pool, s.gpool = [], []
    def pv_stop(s):
        s.ptok = None
        if s.pk and not s.pk.done: s.pk.stop = True
        s.pk = s.pt = s.pn = None
        if s.pbar: s.pbar.kill()
        s.pbar = None
        v, s.pvs = s.pvs, None
        v and s.pv_clear(v)
    def pv_req(s):
        if not s.pvon or not s.pc or not s.pc.exists(): return
        s.pv_stop()
        if s.si is None or s.fi is None or s.fi >= len(s.fl):
            return tw(s.pst, text='Pick a font to preview', color=C.DIM)
        a, it = allsrc()[s.si], s.fl[s.fi]
        key = (tfile(a, it), s.pa)
        if key in PCACHE: return s.pv_play(PCACHE[key])
        tw(s.pst, text='Waiting...', color=C.DIM)
        tok = s.ptok = object()
        teck(0.35, lambda: s.pv_go(tok, a, it, key))
    def pv_go(s, tok, a, it, key):
        if tok is not s.ptok or not s.pvon or not s.pc or not s.pc.exists(): return
        s.pkey = key
        s.pk = t = Task()
        def work():
            try: do_preview(t, a, it, s.pa)
            except Stop: t.res = 'Cancelled'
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
            if not s.pbar: s.pbar = PBar(s.pc, (12, 8), (s.pbw - 24, 14))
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
        else: tw(s.pst, text=t.res if t.res != 'ok' else 'Nothing to show', color=C.BAD)
    def pv_play(s, frames):
        s.pvs = dict(f=frames, i=0, ph='in', k=0, shown=0, g=0)
        s.pn = tuck(0.08, s.pv_tick, repeat=True)
    def pv_at(s, fr):
        return (s.pw[1] - fr['w']) / 2, 30 + (s.pa[1] - fr['h']) / 2
    def pv_clear(s, v):
        if not s.pc or not s.pc.exists(): return
        for j in range(v['shown']): iw(s.pool[j], opacity=0.0)
        for j in range(v['g']): iw(s.gpool[j], opacity=0.0)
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
                    iw(s.gpool[j], position=(ox + x, oy + fr['h'] - y - h), size=(w, h), opacity=0.9)
                v['g'] = len(fr['g'])
                tw(s.pst, text=f'{v["i"] + 1}/{len(v["f"])}   {fr["t"]}', color=C.DIM)
            n = len(fr['runs'])
            tgt = n if v['k'] + 1 >= PV_STEPS else n * (v['k'] + 1) // PV_STEPS
            for j in range(v['shown'], tgt):
                x, y, w, h = fr['runs'][j]
                iw(s.pool[j], position=(ox + x, oy + fr['h'] - y - h), size=(w, h), opacity=1.0)
            v['shown'] = tgt
            v['k'] += 1
            if v['k'] >= PV_STEPS: v['ph'], v['k'] = 'hold', 0
        elif v['ph'] == 'hold':
            v['k'] += 1
            if v['k'] >= PV_HOLD: v['ph'] = 'out'
        else:
            s.pv_clear(v)
            v['i'] = (v['i'] + 1) % len(v['f'])
            v['ph'], v['k'] = 'in', 0

# ba_meta require api 9
# ba_meta export babase.Plugin
class byBordd(Plugin):
    __init__ = lambda s: makedirs(cdir(), exist_ok=True)
    on_app_running = lambda s: teck(0.1, s.kang)
    post_reload = lambda s: None
    on_reload = lambda s: None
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
                if name == ACT: return PressSound.NONE
                return super().get_local_action_press_sound(name)
            @override
            def local_action(self, action):
                if action.name != ACT: return super().local_action(action)
                w = action.window
                if not w.main_window_has_control(): return
                w.main_window_replace(lambda: FontMan(action.widget))
        sd.AllSettingsController = FontManSettingsController
