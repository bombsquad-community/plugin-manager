# Copyright 2026 - Solely by BrotherBoard
# Intended for personal use only
# Bug? Feedback? Discord >> @BrotherBoard

"""
Flashback v1.1.0 - Clip That!

Adds a Flashback button to the pause menu for viewing, trimming and exporting
clips from your replays.

Features:
- Supposedly friendly interface, making use of bauiv1x.
- Works on any saved replay, with __lastReplay.brp as default for live clips.
- Supports 1.8 modern replays, and 1.7 legacy ones aswell.
- Has a live preview before exporting
- Clip any part range timestamp, to be exported as a new brp.
- Preview has tap and swipe camera controls, and chat captions.
- Exported clips can have chat built-in optionally.
- Optional spaz key input and analog info, exported as well.
- Uses latest fastest pybrp release, with caching and threads.
"""

from efro.dataclassio import dataclass_from_json, dataclass_to_json
from bauiv1 import _commonassets
from bauiv1lib.ingamemenu import InGameMenuWindow
from bauiv1 import (
    CallPartial, SpecialChar, Viewer as Base, buttonwidget,
    columnwidget, containerwidget, get_special_widget, get_string_height,
    get_string_width, get_virtual_screen_size, getsound,
    gettexture, imagewidget, screenmessage, textwidget,
)
from bauiv1 import getmesh as uimesh
from bauiv1 import apmeshget as uiapmesh, aptextureget as uiaptex
from bascenev1 import getsound as ssound, gettexture as stex
from bascenev1 import (
    Material, SceneViewer, SpazDef, Timer, get_chat_messages,
    getcollisionmesh, getmesh, newnode, time,
)
from bacommon.depiction import (
    CharacterViewerDepiction, Depiction, DepictionTypeID,
)
from babase import AppTimer, LangStr, Plugin, app, apptimer, get_replays_dir, pushcall
from _bascenev1 import (
    apcollisionmeshget, apmeshget, apsoundget, aptextureget,
)
from _babase import get_asset_package_bucket_paths
import bauiv1 as bui
from threading import Event, Lock, Thread
from time import monotonic, strftime
from struct import error as struct_error, pack as spack, unpack_from
from random import random
from os.path import basename, exists, getmtime, getsize, join
from os import listdir, remove
from hashlib import blake2b
from json import loads as jloads
from math import asin, atan2, cos, degrees, floor, radians, sin, sqrt, tan
from logging import exception
from collections import Counter
from collections.abc import Callable
from bisect import bisect_left, bisect_right
from array import array
try:
    from bauiv1 import warm_up_string_measure
except ImportError:
    warm_up_string_measure = None
plugman = dict(
    plugin_name="flashback",
    description=(
        "Adds a pause menu button to view, trim and export clips from your games."
    ),
    external_url="https://BroBordd.github.io/byBordd",
    authors=[
        {
            "name": "BrotherBoard",
            "email": "brobordd@gmail.com",
            "discord": "BrotherBoard",
            "github": "BroBordd",
        },
    ],
    version='1.1.0',
    min_engine_build=23068,
)


MAXB = 96 << 20
MARK = '__brp_recap__'
KEY = 'brp_recap'
SMARK = '__brp_strip__'
SKEY = 'brp_strip'


NT = {
    0: ('null', ()),
    1: ('globals', ('real_time', 'time', 'step', 'debris_friction', 'floor_reflection', 'debris_kill_height', 'camera_mode', 'happy_thoughts_mode', 'shadow_scale', 'area_of_interest_bounds', 'shadow_range', 'shadow_offset', 'shadow_ortho', 'tint', 'vr_overlay_center', 'vr_overlay_center_enabled', 'ambient_color', 'vignette_outer', 'vignette_inner', 'allow_kick_idle_players', 'slow_motion', 'paused', 'vr_camera_offset', 'use_fixed_vr_overlay', 'vr_near_clip', 'music_continuous', 'music', 'music_count', 'gravity', 'legacy_spaz_limbs')),
    2: ('sessionglobals', ('real_time', 'time', 'step')),
    3: ('prop', ('is_area_of_interest', 'reflection_scale', 'reflection', 'color_texture', 'mesh', 'light_mesh', 'sticky', 'shadow_size', 'stick_to_owner', 'mesh_scale', 'flashing', 'owner', 'materials', 'velocity', 'position', 'density', 'damping', 'body_scale', 'max_speed', 'extra_acceleration', 'gravity_scale', 'body', 'rotate', 'stickiness', 'opacity')),
    4: ('flag', ('is_area_of_interest', 'position', 'color_texture', 'lightWeight', 'color', 'materials')),
    5: ('bomb', ('is_area_of_interest', 'reflection_scale', 'reflection', 'color_texture', 'mesh', 'light_mesh', 'sticky', 'shadow_size', 'stick_to_owner', 'mesh_scale', 'flashing', 'owner', 'materials', 'velocity', 'position', 'density', 'damping', 'body_scale', 'max_speed', 'extra_acceleration', 'gravity_scale', 'body', 'fuse_length', 'rotate', 'stickiness', 'opacity')),
    6: ('explosion', ('position', 'velocity', 'radius', 'color', 'big')),
    7: ('shield', ('position', 'radius', 'hurt', 'color', 'always_show_health_bar', 'health_bar_display')),
    8: ('light', ('position', 'intensity', 'volume_intensity_scale', 'color', 'radius', 'lights_volumes', 'height_attenuated')),
    9: ('text', ('opacity', 'trail_opacity', 'project_scale', 'scale', 'position', 'text', 'big', 'trail', 'color', 'trailcolor', 'trail_project_scale', 'opacity_scales_shadow', 'h_align', 'v_align', 'h_attach', 'v_attach', 'in_world', 'tilt_translate', 'maxwidth', 'shadow', 'flatness', 'client_only', 'host_only', 'vr_depth', 'rotate', 'front')),
    10: ('animcurve', ('in', 'loop', 'times', 'values', 'offset', 'out')),
    11: ('image', ('scale', 'position', 'opacity', 'color', 'tint_color', 'tint2_color', 'fill_screen', 'has_alpha_channel', 'absolute_scale', 'tilt_translate', 'rotate', 'premultiplied', 'attach', 'texture', 'tint_texture', 'mask_texture', 'mesh_opaque', 'mesh_transparent', 'vr_depth', 'host_only', 'front', 'in_world', 'flash', 'tint3_color')),
    12: ('terrain', ('visible_in_reflections', 'affect_bg_dynamics', 'bumper', 'background', 'overlay', 'opacity', 'opacity_in_low_or_medium_quality', 'reflection', 'reflection_scale', 'lighting', 'color', 'mesh', 'color_texture', 'collision_mesh', 'materials', 'vr_only', 'position', 'rotate')),
    13: ('math', ('output', 'input1', 'input2', 'operation')),
    14: ('locator', ('position', 'visibility', 'size', 'color', 'opacity', 'draw_beauty', 'drawShadow', 'shape', 'additive')),
    15: ('player', ('position', 'playerID')),
    16: ('combine', ('input0', 'input1', 'input2', 'input3', 'output', 'size')),
    17: ('sound', ('position', 'volume', 'positional', 'music', 'loop', 'sound', 'play_group', 'play_group_cap', 'priority')),
    18: ('spaz', ('fly', 'hockey', 'roller_materials', 'extras_material', 'punch_materials', 'pickup_materials', 'materials', 'area_of_interest_radius', 'name', 'counter_text', 'mini_billboard_1_texture', 'mini_billboard_2_texture', 'mini_billboard_3_texture', 'mini_billboard_1_start_time', 'mini_billboard_1_end_time', 'mini_billboard_2_start_time', 'mini_billboard_2_end_time', 'mini_billboard_3_start_time', 'mini_billboard_3_end_time', 'billboard_texture', 'billboard_opacity', 'counter_texture', 'invincible', 'name_color', 'highlight', 'color', 'hurt', 'boxing_gloves_flashing', 'source_player', 'frozen', 'boxing_gloves', 'curse_death_time', 'shattered', 'dead', 'style', 'knockout', 'punch_power', 'punch_momentum_angular', 'punch_momentum_linear', 'damage', 'damage_smoothed', 'punch_velocity', 'is_area_of_interest', 'velocity', 'position_forward', 'position_center', 'punch_position', 'torso_position', 'position', 'hold_body', 'hold_node', 'jump_sounds', 'attack_sounds', 'impact_sounds', 'death_sounds', 'pickup_sounds', 'fall_sounds', 'color_texture', 'color_mask_texture', 'head_mesh', 'torso_mesh', 'pelvis_mesh', 'upper_arm_mesh', 'forearm_mesh', 'hand_mesh', 'upper_leg_mesh', 'lower_leg_mesh', 'toes_mesh', 'billboard_cross_out', 'jump_pressed', 'punch_pressed', 'bomb_pressed', 'run', 'fly_pressed', 'pickup_pressed', 'hold_position_pressed', 'move_left_right', 'move_up_down', 'demo_mode', 'behavior_version', 'pickup_before_hitbox', 'pickup_release_time_ms', 'spaz_def', 'use_spaz_def_color', 'use_spaz_def_highlight', 'boxing_gloves_mesh', 'boxing_gloves_color_texture', 'boxing_gloves_color', 'boxing_gloves_scale', 'team_coloring')),
    19: ('region', ('position', 'scale', 'materials', 'type')),
    20: ('scorch', ('position', 'presence', 'size', 'big', 'color')),
    21: ('flash', ('position', 'size', 'color')),
    22: ('texture_sequence', ('rate', 'input_textures', 'output_texture')),
    23: ('timedisplay', ('output', 'time2', 'time1', 'timemin', 'timemax', 'showsubseconds')),
    24: ('localdisplay', ('config', 'visible')),
    25: ('depictiondisplay', ('depiction', 'position', 'scale', 'opacity', 'attach', 'h_align', 'v_align', 'vr_depth', 'host_only', 'front', 'color_override', 'use_color_override', 'brightness', 'suffix', 'team_coloring', 'color_multiply')),
}


TIMED = {
    ('animcurve', 'offset'),
    ('spaz', 'curse_death_time'),
    ('spaz', 'mini_billboard_1_start_time'),
    ('spaz', 'mini_billboard_1_end_time'),
    ('spaz', 'mini_billboard_2_start_time'),
    ('spaz', 'mini_billboard_2_end_time'),
    ('spaz', 'mini_billboard_3_start_time'),
    ('spaz', 'mini_billboard_3_end_time'),
}


SLID = tuple(n for t, n in TIMED if t == 'spaz')
SKT = {'null', 'sessionglobals', 'localdisplay', 'player'}
SKIP = object()


BTNK = 0.925

SWK = [
    {'suppress_warning': True, 'suppress_logic_thread_warning': True},
    {'suppress_warning': True},
]


def sw(text):
    while True:
        try:
            return get_string_width(text, **SWK[0])
        except TypeError:
            if len(SWK) > 1:
                SWK.pop(0)
                continue
        except Exception:
            pass
        return len(text) * 9.0


def shh(text):
    kw = SWK[0]
    try:
        return get_string_height(text, **kw)
    except Exception:
        try:
            return get_string_height(text, suppress_warning=True)
        except Exception:
            return 28.0


def bfit(x, w):
    return x + w * (1 - BTNK) / 2, w * BTNK


def tree():
    table = {
        0: 101342, 1: 9667, 2: 3497, 3: 1072, 5: 3793, 8: 2815, 9: 5235,
        13: 3570, 17: 1383, 21: 2970, 24: 2857, 33: 1199, 63: 1494, 64: 1974,
        77: 1351, 191: 1475,
    }
    fq = [0] * 511
    pr = [0] * 511
    lf = [-1] * 511
    rt = [-1] * 511
    for i, v in table.items():
        fq[i] = v
    n = 256
    while n < 511:
        i = 0
        while pr[i] != 0:
            i += 1
        a = i
        i += 1
        while pr[i] != 0:
            i += 1
        b = i
        i += 1
        while i < n:
            if pr[i] == 0:
                if fq[a] > fq[b]:
                    if fq[i] < fq[a]:
                        a = i
                elif fq[i] < fq[b]:
                    b = i
            i += 1
        fq[n] = fq[a] + fq[b]
        pr[a] = pr[b] = n - 255
        rt[n] = a
        lf[n] = b
        n += 1
    return lf, rt


L, R = tree()


def decode(s):
    if not s:
        return b''
    if not s[0] >> 7:
        return bytes(s)
    nb = (len(s) - 1) * 8 - (s[0] & 0x0F)
    if nb < 0:
        raise ValueError('invalid huffman data')
    p = s[1:] + b'\0\0'
    o = bytearray()
    t = 0
    try:
        while t < nb:
            fl = (p[t >> 3] >> (t & 7)) & 1
            t += 1
            if fl:
                n = 510
                while True:
                    if not (p[t >> 3] >> (t & 7)) & 1:
                        if L[n] == -1:
                            break
                        n = L[n]
                    else:
                        if R[n] == -1:
                            break
                        n = R[n]
                    t += 1
                    if L[n] == -1 and R[n] == -1:
                        break
                    if t > nb:
                        raise ValueError('huffman bit overrun')
                o.append(n)
            else:
                lo = t & 7
                b = p[t >> 3]
                if lo:
                    b = (b >> lo) | (p[(t >> 3) + 1] << (8 - lo))
                o.append(b & 255)
                t += 8
    except IndexError as e:
        raise ValueError('truncated huffman data') from e
    return bytes(o)


def varint(v):
    o = bytearray()
    while v >= 0x80:
        o.append((v & 0x7F) | 0x80)
        v >>= 7
    o.append(v)
    return bytes(o)


def unvarint(b, p):
    v = sh = 0
    while True:
        x = b[p]
        p += 1
        v |= (x & 0x7F) << sh
        if not x & 0x80:
            return v, p
        sh += 7


def zz(v):
    return varint(((v << 1) ^ (v >> 31)) & 0xFFFFFFFF)


def unzz(b, p):
    v, p = unvarint(b, p)
    return (v >> 1) ^ -(v & 1), p


def header(d):
    if len(d) < 6 or unpack_from('<I', d, 0)[0] != 83749:
        raise ValueError('not a brp file')
    v = unpack_from('<H', d, 4)[0]
    if v < 44:
        raise ValueError(f'replay protocol {v} is not supported (24-37 or 44+)')
    p = 6
    pk = []
    (c,) = unpack_from('<I', d, p)
    p += 4
    for _ in range(c):
        (n,) = unpack_from('<I', d, p)
        pk.append(bytes(d[p + 4: p + 4 + n]).decode('utf-8', 'replace'))
        p += 4 + n
    if p > len(d):
        raise ValueError('truncated brp header')
    return v, True, p, pk


def records(d, p, mark=None):
    n = len(d)
    while p < n:
        l = d[p]
        q = p + 1
        if l == 254:
            if q + 2 > n:
                return
            l = unpack_from('<H', d, q)[0]
            q += 2
        elif l == 255:
            if q + 4 > n:
                return
            l = unpack_from('<I', d, q)[0]
            q += 4
        if q + l > n:
            return
        if mark is not None:
            mark[0] = q + l
        yield d[q: q + l]
        p = q + l


def nrec(d, p):
    return sum(1 for _ in records(d, p))


def step(prog, frac, done, total, stage):
    prog[1] = done
    prog[2] = total
    prog[3] = stage
    prog[0] = frac


def cmds(raw):
    o = 1
    n = len(raw)
    while o < n:
        sz, o = unvarint(raw, o)
        if sz == 0 or o + sz > n:
            return
        yield bytes(raw[o: o + sz])
        o += sz


LEG_MIN, LEG_MAX = 24, 37
LOUT = 56

LLAY = {
    0: 'i', 1: 'i', 2: 'ii', 3: 'i', 4: 'iii', 5: 'i', 6: 'i', 7: 'i',
    8: 'ii', 9: 'i', 10: 'iiB', 11: 'iis', 12: 'i', 13: 'iis', 14: 'i',
    15: 'iis', 16: 'i', 17: 'iis', 18: 'i', 19: 'iiii', 20: 'iiB',
    21: 'iif', 22: 'iii', 23: 'iii', 24: 'iiiF', 25: 'iiiI', 26: 'iis',
    27: 'iii', 28: 'ii', 29: 'iiiI', 32: 'iiiI', 33: 'iii', 34: 'ii',
    35: 'iiiI', 36: 'iii', 37: 'ii', 38: 'iiiI', 39: 'iii', 40: 'ii',
    41: 'iiiI', 42: 'iii', 43: 'ii', 44: 'iiiI', 45: 'iffff', 46: 'if',
    47: 'iiii' + 'f' * 8, 48: '', 50: 'sfff', 51: 'iis' + 'f' * 9,
    54: 'f',
}


def lcmd(c):
    op = c[0]
    lay = LLAY.get(op)
    if lay is None:
        raise ValueError(f'unsupported legacy command {op}')
    o = bytearray([op])
    p = 1
    n = len(c)
    last = 0

    def need(k):
        if k < 0 or p + k > n:
            raise ValueError('truncated legacy command')

    for t in lay:
        if t == 'i':
            need(4)
            last = unpack_from('<i', c, p)[0]
            p += 4
            o += zz(last)
        elif t == 'f':
            need(4)
            o += c[p:p + 4]
            p += 4
        elif t == 's':
            need(4)
            k = unpack_from('<i', c, p)[0]
            p += 4
            need(k)
            o += zz(k) + c[p:p + k]
            p += k
        elif t == 'B':
            need(last)
            o += c[p:p + last]
            p += last
        elif t == 'F':
            need(4 * last)
            o += c[p:p + 4 * last]
            p += 4 * last
        elif t == 'I':
            need(4 * last)
            for q in range(last):
                o += zz(unpack_from('<i', c, p + 4 * q)[0])
            p += 4 * last
    if p != n:
        raise ValueError(f'legacy command {op}: {n - p} trailing bytes')
    if op == 51:
        o += spack('<fff', 1.0, 1.0, 1.0)
    return bytes(o)


def lquat(q):
    big = 0
    for i in range(1, 4):
        if abs(q[i]) > abs(q[big]):
            big = i
    sign = -1.0 if q[big] < 0 else 1.0
    packed = big
    sh = 2
    for i in range(4):
        if i == big:
            continue
        v = max(-0.70710678, min(0.70710678, q[i] * sign))
        bits = int(floor((v / 0.70710678 * 0.5 + 0.5) * 1023.0 + 0.5))
        packed |= (bits & 0x3FF) << sh
        sh += 10
    return packed


def lbody(b, p):
    fl = b[p]
    p += 1
    pos = unpack_from('<3f', b, p)
    p += 12
    q = [unpack_from('>e', b, p + 2 * i)[0] for i in range(4)]
    p += 8
    o = bytearray([fl & 0x7F])
    for v in pos:
        mm = max(-0x800000, min(0x7FFFFF, int(floor(v * 1000.0 + 0.5))))
        o += spack('<I', mm & 0xFFFFFF)[:3]
    o += spack('<I', lquat(q))
    for i in range(3):
        if fl & (1 << i):
            o += bytes((b[p + 1], b[p]))
            p += 2
        if fl & (1 << (3 + i)):
            o += bytes((b[p + 1], b[p]))
            p += 2
    return bytes(o), p


def lcorr(m):
    if len(m) < 4:
        raise ValueError('short legacy correction')
    o = bytearray([2, m[1]])
    p = 2
    nc = unpack_from('<H', m, p)[0]
    p += 2
    o += varint(nc)
    for _ in range(nc):
        nid = unpack_from('<I', m, p)[0]
        p += 4
        nb = m[p]
        p += 1
        o += varint(nid) + bytes([nb])
        for _ in range(nb):
            bid = m[p]
            ln = unpack_from('<H', m, p + 1)[0]
            p += 3
            body, e = lbody(m, p)
            if e - p != ln:
                raise ValueError('legacy body length mismatch')
            p = e
            o += bytes([bid]) + body
        cl = unpack_from('<H', m, p)[0]
        p += 2
        if p + cl > len(m):
            raise ValueError('truncated legacy correction')
        o += varint(cl) + m[p:p + cl]
        p += cl
    if p != len(m):
        raise ValueError('legacy correction trailing bytes')
    return bytes(o)


def lmsg(m):
    if not m:
        return m
    if m[0] == 1:
        o = bytearray([1])
        p = 1
        while p < len(m):
            if p + 2 > len(m):
                raise ValueError('bad legacy message')
            n = unpack_from('<H', m, p)[0]
            p += 2
            if p + n > len(m):
                raise ValueError('bad legacy message')
            c = lcmd(m[p:p + n])
            o += varint(len(c)) + c
            p += n
        return bytes(o)
    if m[0] == 2:
        return lcorr(m)
    return bytes(m)


LEG = {}
LEGLOCK = Lock()
LEGSHARE = 0.72


def lconv(d, path, prog=None, ev=None):
    C = LEG.get('c')
    if (C is None or C['path'] != path or C['pos'] > len(d)
            or C['fp'] != fprint(d, C['pos'])):
        LEG.clear()
        C = LEG['c'] = {'path': path, 'pos': 6, 'n': 0, 'fp': fprint(d, 6),
                        'out': bytearray(spack('<IHI', 83749, LOUT, 0))}
    start = C['pos']
    total = max(1, len(d) - start)
    mark = [start]
    it = records(d, start, mark)
    num = C['n'] + nrec(d, start) if prog is not None else 0
    cut = False
    for r in it:
        if ev is not None and ev.is_set():
            cut = True
            break
        end = mark[0]
        try:
            C['out'] += frame(lmsg(decode(r)))
        except (ValueError, IndexError, struct_error) as e:
            if next(it, None) is not None:
                raise ValueError(f'legacy replay record {C["n"]}: {e}') from e
            break
        C['pos'] = end
        C['n'] += 1
        if prog is not None:
            step(prog, LEGSHARE * (end - start) / total, C['n'], num, 'Converting old replay')
    C['fp'] = fprint(d, C['pos'])
    return None if cut else bytes(C['out'])


def ld(path, size=None, cap=None, prog=None, ev=None):
    with open(path, 'rb') as f:
        d = f.read(cap) if cap else f.read()
    if (len(d) >= 6 and unpack_from('<I', d, 0)[0] == 83749
            and LEG_MIN <= unpack_from('<H', d, 4)[0] <= LEG_MAX):
        with LEGLOCK:
            d = lconv(d, path, prog, ev)
        if d is None:
            return None
    return d[:size] if size else d


class Span:
    def __init__(s, prog):
        s.prog = prog
        s.lo = prog[0]

    def __setitem__(s, i, v):
        s.prog[i] = s.lo + (1.0 - s.lo) * v if i == 0 else v


def legjson(v):
    if v[:1] != '{':
        return False
    try:
        return isinstance(jloads(v), dict)
    except Exception:
        return False


def verlabel(v):
    if LEG_MIN <= v <= LEG_MAX:
        if v >= 37:
            b = 'build 22837+ (1.7.62+)'
        elif v == 36:
            b = 'build 22772+ (1.7.61+)'
        elif v == 35:
            b = 'build 21599+ (1.7.28+)'
        else:
            b = 'build not pinned'
        return f'1.7 legacy | protocol {v} | {b}'
    if v == 56:
        return f'1.8 | protocol {v} | build 23058+ (1.8.0+)'
    if v == 57:
        return f'1.8 | protocol {v} | build 23079+ (1.8.5+)'
    if v > 57:
        return f'1.8+ | protocol {v} | newer than this table'
    return f'protocol {v} | unsupported'


def vinfo(path):
    try:
        with open(path, 'rb') as f:
            h = f.read(6)
        if len(h) == 6 and unpack_from('<I', h, 0)[0] == 83749:
            return verlabel(unpack_from('<H', h, 4)[0])
    except Exception:
        pass
    return ''


class Cur:
    __slots__ = ('b', 'p')

    def __init__(s, b, p=0):
        s.b = b
        s.p = p

    def i(s):
        v, s.p = unzz(s.b, s.p)
        return v

    def f(s):
        v = unpack_from('<f', s.b, s.p)[0]
        s.p += 4
        return v

    def fs(s, n):
        v = unpack_from(f'<{n}f', s.b, s.p)
        s.p += 4 * n
        return v

    def s(s):
        n = s.i()
        if n < 0 or s.p + n > len(s.b):
            raise ValueError('bad string')
        v = bytes(s.b[s.p: s.p + n]).decode('utf-8', 'replace')
        s.p += n
        return v


ATTR = {
    21: ('f', None), 22: ('i', 'int'), 23: ('i', 'bool'), 24: ('fs', None),
    25: ('is', None), 26: ('s', None), 27: ('i', 'node'), 28: ('null', 'node'),
    29: ('ids', 'node'), 32: ('ids', 'mat'), 33: ('i', 'tex'),
    34: ('null', 'tex'), 35: ('ids', 'tex'), 36: ('i', 'snd'),
    37: ('null', 'snd'), 38: ('ids', 'snd'), 39: ('i', 'mesh'),
    40: ('null', 'mesh'), 41: ('ids', 'mesh'), 42: ('i', 'cm'),
    43: ('null', 'cm'), 44: ('ids', 'cm'), 63: ('i', 'spaz'),
    64: ('null', 'spaz'), 71: ('i', 'dep'), 72: ('null', 'dep'),
}

INTS = {
    0: 1, 1: 1, 2: 2, 3: 1, 4: 3, 5: 1, 6: 1, 7: 1, 8: 2, 9: 1, 12: 1,
    14: 1, 16: 1, 18: 1, 19: 4, 56: 4, 57: 4, 58: 4, 59: 4, 62: 1, 65: 2, 70: 1,
}


def parse(c):
    op = c[0]
    r = Cur(c, 1)
    k = ATTR.get(op)
    if k:
        node = r.i()
        at = r.i()
        shape, ref = k
        if shape == 'f':
            v = r.f()
        elif shape == 'i':
            v = r.i()
        elif shape == 'fs':
            v = r.fs(r.i())
        elif shape in ('is', 'ids'):
            v = tuple(r.i() for _ in range(r.i()))
        elif shape == 's':
            v = r.s()
        else:
            v = None
        return op, (node, at, shape, ref, v)
    if op in INTS:
        return op, tuple(r.i() for _ in range(INTS[op]))
    if op == 49:
        if len(c) < 2:
            raise ValueError('short correction')
        return op, (c[1], bytes(c[2:]))
    if op in (10, 20):
        a = r.i()
        n = r.i()
        if n < 1 or n > 10000 or r.p + n > len(c):
            raise ValueError('bad blob')
        return op, (a, bytes(c[r.p: r.p + n]))
    if op in (11, 13, 15, 17, 55, 61, 69):
        a = r.i()
        b = r.i()
        return op, (a, b, r.s())
    if op == 66:
        h = [r.i() for _ in range(12)]
        n = h[11]
        if n < 0 or n > 10000:
            raise ValueError('bad curve')
        times = [r.i() for _ in range(n)]
        return op, (h, times, list(r.fs(n)))
    return op, None


def skipv(cmd, r):
    r.i()
    shape = ATTR[cmd][0]
    if shape == 'f':
        r.p += 4
    elif shape in ('i',):
        r.i()
    elif shape == 'fs':
        n = r.i()
        r.p += 4 * n
    elif shape in ('is', 'ids'):
        for _ in range(r.i()):
            r.i()
    elif shape == 's':
        n = r.i()
        r.p += n


def expand(c):
    r = Cur(c, 1)
    if c[0] == 67:
        pre, sc, post = r.i(), r.i(), r.i()
        yield b'\x00' + zz(pre)
        yield b'\x41' + zz(sc) + zz(post)
        return
    sc, ty, i, cnt = r.i(), r.i(), r.i(), r.i()
    if cnt < 0 or cnt > 1000:
        raise ValueError('corrupt packed command')
    yield b'\x04' + zz(sc) + zz(ty) + zz(i)
    for _ in range(cnt):
        cmd = c[r.p]
        r.p += 1
        st = r.p
        skipv(cmd, r)
        yield bytes([cmd]) + zz(i) + c[st: r.p]
    if r.p != len(c):
        raise ValueError('corrupt packed command')
    yield b'\x05' + zz(i)


CAR = {
    0: 0, 1: 0, 8: 0, 9: 0, 10: 0, 11: 0, 16: 0, 17: 0, 18: 0, 19: 0,
    2: 1, 3: 1, 12: 1, 13: 1, 14: 1, 15: 1,
    4: 1, 5: 1, 6: 2, 7: 2,
}

CNM = {
    2: 'they_have_material', 3: 'they_dont_have_material',
    10: 'they_are_same_node_as_us', 11: 'they_are_different_node_than_us',
    12: 'we_are_younger_than', 13: 'we_are_older_than',
    14: 'they_are_younger_than', 15: 'they_are_older_than',
    18: 'eval_colliding', 19: 'eval_not_colliding',
}
OPMODE = {1: 'and', 2: 'or', 3: 'xor'}
PAT = {
    0: 'collide', 1: 'use_node_collide', 2: 'physical', 3: 'friction',
    4: 'stiffness', 5: 'damping', 6: 'bounce',
}


MSG = {
    0: ('flash', ''), 1: ('celebrate', 'i'), 2: ('celebrate_l', 'i'),
    3: ('celebrate_r', 'i'), 4: ('impulse', 'fffffffffifff'),
    5: ('kick_back', 'fffffff'), 6: ('knockout', 'f'),
    7: ('hurt_sound', ''), 8: ('picked_up', ''), 9: ('jump_sound', ''),
    10: ('attack_sound', ''), 11: ('scream_sound', ''),
    12: ('stand', 'ffff'), 13: ('footing', 'c'),
}


def cnd(b, p, mat):
    om = unpack_from('b', b, p)[0]
    p += 1
    if om == 0:
        cd = unpack_from('b', b, p)[0]
        p += 1
        argc = CAR.get(cd)
        if argc is None:
            raise ValueError(f'unknown condition {cd}')
        vals = []
        for _ in range(argc):
            vals.append(unpack_from('>i', b, p)[0])
            p += 4
        nm = CNM.get(cd)
        if nm is None:
            raise ValueError(f'condition {cd} has no python form')
        if cd in (2, 3):
            m = mat(vals[0])
            if m is None:
                raise KeyError(f'material {vals[0]}')
            return (nm, m), p
        return (nm, *vals), p
    if om not in OPMODE:
        raise ValueError(f'bad condition opmode {om}')
    left, p = cnd(b, p, mat)
    right, p = cnd(b, p, mat)
    return (left, OPMODE[om], right), p


def dmsg(b, p=0):
    t = unpack_from('B', b, p)[0]
    p += 1
    if t not in MSG:
        raise ValueError(f'unknown node message {t}')
    name, fmt = MSG[t]
    args = []
    for f in fmt:
        if f == 'I':
            args.append(unpack_from('>i', b, p)[0])
            p += 4
        elif f == 'i':
            args.append(unpack_from('>h', b, p)[0])
            p += 2
        elif f in 'cb':
            args.append(unpack_from('b', b, p)[0])
            p += 1
        elif f == 'F':
            args.append(unpack_from('<f', b, p)[0])
            p += 4
        elif f == 'f':
            args.append(unpack_from('>e', b, p)[0])
            p += 2
        else:
            raise ValueError(f'bad message format {f}')
    return name, tuple(args), p


def dcomp(b, mat):
    p = 0
    cond = None
    if b[p]:
        cond, p = cnd(b, p + 1, mat)
    else:
        p += 1
    n = unpack_from('>i', b, p)[0]
    p += 4
    if n < 0 or n > 1000:
        raise ValueError('bad action count')
    acts = []
    for _ in range(n):
        t = unpack_from('b', b, p)[0]
        p += 1
        if t == 0:
            flags = b[p]
            p += 1
            size = unpack_from('>i', b, p)[0]
            p += 4
            if size < 1 or p + size > len(b):
                raise ValueError('bad message action')
            name, args, ex = dmsg(bytes(b[p:p + size]))
            p += size
            acts.append((
                'message',
                'their_node' if flags & 1 else 'our_node',
                'at_disconnect' if flags & 2 else 'at_connect',
                name, *args,
            ))
        elif t == 3:
            p += 4 + 2
        elif t == 4:
            c = b[p]
            p += 1 + 4 * c + 2 + 2
        elif t in (5, 6):
            p += 4 + 2 + 2
        elif t == 7:
            a = unpack_from('b', b, p)[0]
            v = unpack_from('<f', b, p + 1)[0]
            p += 5
            if a != 0:
                raise ValueError(f'bad node attr {a}')
            acts.append(('modify_node_collision', 'collide', v))
        elif t == 8:
            a = unpack_from('b', b, p)[0]
            v = unpack_from('<f', b, p + 1)[0]
            p += 5
            if a not in PAT:
                raise ValueError(f'bad part attr {a}')
            acts.append(('modify_part_collision', PAT[a], v))
        else:
            raise ValueError(f'unknown action type {t}')
    if p > len(b):
        raise ValueError('component overrun')
    return cond, acts


TORSO = 1
STAND = 1.8
DROP = 0.7
NEAR = 0.25
FAR = 3.0
LEAD = 0.06
UPMIN = 0.6
HOLD = 0.12


def cuelen(text):
    return int(min(8.0, max(3.0, 2.0 + len(text) * 0.06)) * 125)


def vint(b, p):
    v = sh = 0
    while True:
        x = b[p]
        p += 1
        v |= (x & 0x7F) << sh
        if not x & 0x80:
            return v, p
        sh += 7


def u24(b, p):
    u = b[p] | (b[p + 1] << 8) | (b[p + 2] << 16)
    return u - 0x1000000 if u & 0x800000 else u


def quat(packed):
    big = packed & 3
    q = [0.0] * 4
    sh = 2
    ss = 0.0
    for i in range(4):
        if i == big:
            continue
        bits = (packed >> sh) & 0x3FF
        v = (bits / 1023.0 * 2.0 - 1.0) * 0.70710678
        q[i] = v
        ss += v * v
        sh += 10
    q[big] = sqrt(max(0.0, 1.0 - ss))
    return q


def dcorr(b):
    out = []
    p = 0
    count, p = vint(b, p)
    for _ in range(count):
        nid, p = vint(b, p)
        nb = b[p]
        p += 1
        bodies = {}
        for _ in range(nb):
            bid = b[p]
            p += 1
            flags = b[p]
            p += 1
            pos = []
            for _ in range(3):
                pos.append(u24(b, p) / 1000.0)
                p += 3
            packed = unpack_from('<I', b, p)[0]
            p += 4
            lv = [0.0, 0.0, 0.0]
            for i in range(3):
                if flags & (1 << i):
                    lv[i] = unpack_from('<e', b, p)[0]
                    p += 2
                if flags & (1 << (3 + i)):
                    p += 2
            bodies[bid] = (pos, quat(packed), lv, bool(flags & 64))
        ln, p = vint(b, p)
        p += ln
        out.append((nid, bodies))
    if p != len(b):
        raise ValueError('bad correction length')
    return out


CHATCAP = 4000
FLUSHCAP = 30000
CHATW = 10.0


class Chat:
    ev = []
    fs = []
    sv = None
    sz = -1
    path = None
    timer = None


def added(a, b):
    if a == b:
        return []
    for k in range(min(len(a), len(b)), 0, -1):
        if a[-k:] == b[:k]:
            return b[k:]
    return list(b)


def warm(text):
    if warm_up_string_measure is not None:
        try:
            warm_up_string_measure(text)
        except Exception:
            pass


def chatpoll():
    now = monotonic()
    try:
        ch = list(get_chat_messages())
    except Exception:
        ch = None
    if ch is not None:
        if Chat.sv is None:
            Chat.sv = ch
        else:
            new = added(Chat.sv, ch)
            Chat.sv = ch
            for t in new:
                Chat.ev.append((now, t))
                warm(t)
            if len(Chat.ev) > CHATCAP:
                del Chat.ev[:len(Chat.ev) - CHATCAP]
    try:
        if Chat.path is None:
            Chat.path = join(get_replays_dir(), '__lastReplay.brp')
        z = getsize(Chat.path)
    except Exception:
        z = -1
    if z != Chat.sz:
        if z < Chat.sz:
            del Chat.fs[:]
        if z > 0:
            Chat.fs.append((now, z))
            if len(Chat.fs) > FLUSHCAP:
                del Chat.fs[:len(Chat.fs) - FLUSHCAP]
        Chat.sz = z


def chatmap(S, ntot, t0, ms):
    ev = list(Chat.ev)
    if not ev or S.get('tr') is None:
        return []
    co, ck = S['co'], S['ct']
    pts = [(S['tr'], S['t'])]
    for m, z in list(Chat.fs):
        if z > ntot:
            continue
        j = bisect_right(co, z) - 1
        if j >= 0:
            pts.append((m, ck[j]))
    pts.sort()
    wl = [p[0] for p in pts]
    off = [p[0] * 1000.0 - p[1] for p in pts]
    out = []
    for m, text in ev:
        lo = bisect_left(wl, m - CHATW)
        hi = bisect_right(wl, m + CHATW)
        if hi > lo:
            o = min(off[lo:hi])
        else:
            j = bisect_left(wl, m)
            c = [x for x in (j - 1, j) if 0 <= x < len(pts)]
            o = off[min(c, key=lambda x: abs(wl[x] - m))]
        rel = m * 1000.0 - o - t0
        if -300.0 <= rel <= ms + 300.0:
            out.append((min(max(rel, 0.0), float(ms)), text))
    out.sort(key=lambda x: x[0])
    return out


def nsteps(ops, sid):
    return sum(1 for o, x in ops if o in (1, 65) and x[0] == sid)


class Clip:
    def __init__(s):
        s.tr = None
        s.tabs = 0
        s.chat = []
        s.cum = [0]
        s.ver = 0
        s.frames = []
        s.ts = []
        s.ms = 0
        s.scene = None
        s.hpk = []
        s.seen = Counter()
        s.bad = 0
        s.partial = True
        s.size = 0
        s.acts = []
        s.act = None
        s.ss = None


class Act:
    __slots__ = ('sid', 'off', 't0', 'dur', 'cur', 'nth', 'ss', 'pre')

    def __init__(s, sid, off, t0, dur, cur, nth, ss=None, pre=()):
        s.nth = nth
        s.ss = ss
        s.pre = pre
        s.sid = sid
        s.off = off
        s.t0 = t0
        s.dur = dur
        s.cur = cur


def sid_of(c):
    try:
        return Cur(c, 1).i()
    except Exception:
        return None


def fprint(d, pos):
    return blake2b(bytes(d[:4096]) + bytes(d[max(0, pos - 4096):pos]), digest_size=16).digest()


def okst(S, d):
    return S is not None and S['pos'] <= len(d) and S.get('fp') == fprint(d, S['pos'])


def newscan(p):
    return {'pos': p, 'live': {}, 'count': Counter(), 'lives': [],
            'fg': None, 'lad': None, 't': 0, 'dead': False,
            'co': array('q'), 'ct': array('q'), 'tr': None,
            'ss': None, 'sres': {}}


def scan(d, S, prog=None, ev=None):
    total = max(1, len(d))
    prev = S['pos']
    mark = [prev]
    live, count, lives = S['live'], S['count'], S['lives']
    fg, lad, t = S['fg'], S['lad'], S['t']
    co, ck = S['co'], S['ct']
    cut = False
    num = nrec(d, prev) if prog is not None else 0
    for idx, s in enumerate(() if S['dead'] else records(d, prev, mark), 1):
        if ev is not None and ev.is_set():
            cut = True
            break
        st = prev
        prev = mark[0]
        if not ck or t - ck[-1] >= 50:
            co.append(st)
            ck.append(t)
        if prog is not None:
            step(prog, 0.9 * mark[0] / total, idx, num, 'Scanning replay')
        try:
            raw = decode(s)
        except ValueError:
            S['dead'] = True
            break
        if not raw or raw[0] != 1:
            continue
        for c in cmds(raw):
            o = c[0]
            if o not in (0, 1, 2, 3, 6, 65, 67) and o not in RADD and o not in RREM:
                continue
            try:
                r = Cur(c, 1)
                if o in RADD:
                    if r.i() == S['ss']:
                        S['sres'][(RADD[o], r.i())] = bytes(c)
                elif o in RREM:
                    S['sres'].pop((RREM[o], r.i()), None)
                elif o == 0:
                    t += r.i()
                elif o in (1, 65, 67):
                    pre = r.i() if o == 67 else 0
                    t += pre
                    e = live.get(r.i())
                    if e is not None and not e[6]:
                        e[2], e[6] = t, True
                    if o != 1:
                        t += r.i()
                else:
                    sid = r.i()
                    if o == 2:
                        count[sid] += 1
                        if S['ss'] is None:
                            S['ss'] = sid
                        lad = [sid, st, t, None, count[sid], False, False,
                               tuple(S['sres'].values())]
                        live[sid] = lad
                        lives.append(lad)
                    elif o == 3:
                        e = live.pop(sid, None)
                        if e is not None:
                            e[3] = t
                    else:
                        e = live.get(sid)
                        if e is not None:
                            e[5] = True
                            fg = e
            except Exception:
                continue
    if not ck or ck[-1] != t:
        co.append(prev)
        ck.append(t)
    S.update(pos=prev, fg=fg, lad=lad, t=t, fp=fprint(d, prev))
    if cut:
        return None
    f = fg if fg is not None else lad
    out = []
    for e in lives:
        sid, off, t0, t1, nth, was, _, pre = e
        dur = (t1 if t1 is not None else t) - t0
        if e is f or (was and dur >= 1000):
            out.append(Act(sid, off, t0, dur, e is f, nth, S['ss'], pre))
    out.sort(key=lambda x: (x.t0, x.off))
    return out


class Tagger:
    def __init__(s):
        s.t = {}
        s.p = {}
        s.x = {}
        s.f = []
        s.n = 6000
        s.c = 0

    def alloc(s, k):
        r = []
        while len(r) < k:
            if s.f:
                r.append(s.f.pop())
            elif s.n < 10000:
                r.append(s.n)
                s.n += 1
            else:
                s.f += r
                return None
        return r

    def textures(s, sc, o):
        if sc not in s.t:
            u = set(s.t.values())
            k = 0
            while 999 - 5 * k in u:
                k += 1
            b = 999 - 5 * k
            s.t[sc] = b
            names = ('buttonJump', 'buttonBomb', 'buttonPickUp', 'buttonPunch', 'circle')
            for j, nm in enumerate(names):
                o.append(tcmd(11, sc, b - j, len(nm)) + nm.encode())
        return s.t[sc]

    def build(s, sc, sp):
        if sp in s.x:
            return []
        d = s.alloc(19)
        if not d:
            return []
        o = []
        b = s.textures(sc, o)
        r, c, m, a, n = d[:5]
        p = d[5:9]
        i = d[9:13]
        j = d[13:17]
        nb, nu = d[17:19]
        k = []

        def math(q, op, v1=None, v2=None):
            o.append(tcmd(4, sc, 13, q))
            if v1:
                o.append(tflt(q, 1, v1))
            if v2:
                o.append(tflt(q, 2, v2))
            o.append(tstr(q, 3, op))
            o.append(tcmd(5, q))

        def image(q, t, col, op):
            o.append(tcmd(4, sc, 11, q))
            for z in (21, 8, 7):
                o.append(tcmd(23, q, z, 1))
            o.extend(
                [
                    tflt(
                        q,
                        0,
                        (0.24, 0.24) if t < 4 else (0.44 if q == nb else 0.22,) * 2,
                    ),
                    tflt(q, 3, col),
                    tnum(q, 2, op),
                    tcmd(33, q, 13, b - t),
                    tcmd(5, q),
                ]
            )

        def combine(q):
            o.append(tcmd(4, sc, 16, q))
            o.append(tcmd(22, q, 5, 3))
            o.append(tcmd(5, q))

        math(r, 'add', (0.0, 1.5, 0.0))
        math(a, 'add', (-0.4, 0.0, 0.0))
        math(m, 'multiply', None, (0.132, 0.132, 0.0))
        math(n, 'add')
        combine(c)
        k += [(sp, 47, r, 2), (r, 0, a, 2)]
        k += [(sp, 76, c, 0), (sp, 77, c, 1), (sp, 76, c, 2)]
        k += [(c, 4, m, 1), (m, 0, n, 1), (a, 0, n, 2)]
        keys = (
            (69, 0, (0.2, 0.6, 0.2), (0.4, 1.0, 0.4), (0.35, -0.2, 0.0)),
            (71, 1, (0.6, 0.0, 0.0), (1.0, 0.0, 0.0), (0.55, 0.0, 0.0)),
            (74, 2, (0.2, 0.6, 0.6), (0.4, 1.0, 1.0), (0.35, 0.2, 0.0)),
            (70, 3, (0.6, 0.6, 0.2), (1.0, 1.0, 0.4), (0.15, 0.0, 0.0)),
        )
        for q in range(4):
            at, t, c0, c1, off = keys[q]
            math(p[q], 'add', off)
            image(i[q], t, c0, 0.35)
            image(j[q], t, c1, 0.0)
            k += [(r, 0, p[q], 2), (p[q], 0, i[q], 1), (p[q], 0, j[q], 1)]
            k.append((sp, at, j[q], 2))
        image(nb, 4, (0.5, 0.3, 0.8), 0.35)
        image(nu, 4, (0.0, 0.0, 0.0), 0.35)
        k += [(a, 0, nb, 1), (n, 0, nu, 1)]
        o += [tcmd(19, *z) for z in k]
        s.x[sp] = (sc, d)
        s.c += 1
        return o

    def remove(s, sp):
        sc, d = s.x.pop(sp)
        s.f += d
        return [tcmd(7, q) for q in reversed(d)]

    def drop(s, sc):
        o = []
        for sp in [q for q, v in s.x.items() if v[0] == sc]:
            o += s.remove(sp)
        for q in [q for q, v in s.p.items() if v == sc]:
            del s.p[q]
        b = s.t.pop(sc, None)
        if b is not None:
            o += [tcmd(12, b - j) for j in range(5)]
        return o

    def scan(s, raw):
        bf = []
        af = []
        for c in cmds(raw):
            o = c[0]
            try:
                if o in (4, 68):
                    r = Cur(c, 1)
                    sc, ty, q = r.i(), r.i(), r.i()
                    if ty == 18:
                        if o == 68:
                            af += s.build(sc, q)
                        else:
                            s.p[q] = sc
                elif o == 5:
                    q = Cur(c, 1).i()
                    if q in s.p:
                        af += s.build(s.p.pop(q), q)
                elif o == 7:
                    q = Cur(c, 1).i()
                    s.p.pop(q, None)
                    if q in s.x:
                        bf += s.remove(q)
                elif o == 3:
                    bf += s.drop(Cur(c, 1).i())
            except (IndexError, ValueError):
                continue
        return bf, af


def tcmd(c, *a):
    return bytes([c]) + b''.join(zz(i) for i in a)


def tflt(n, a, v):
    return tcmd(24, n, a, len(v)) + spack(f'<{len(v)}f', *v)


def tstr(n, a, t):
    b = t.encode()
    return tcmd(26, n, a, len(b)) + b


def tnum(n, a, v):
    return tcmd(21, n, a) + spack('<f', v)


def inj(cur, cs):
    for b in cs:
        try:
            op, a = parse(b)
        except Exception:
            continue
        if a is not None:
            cur.append((op, a))


def newpart(act, p):
    start = act.off if act is not None else p
    cur = []
    if act is not None:
        inj(cur, act.pre)
    return {'pos': start, 'start': start, 'cur': cur,
            'ss': act.ss if act is not None else None, 't': 0, 'lad': None,
            'scene': None, 'frames': [], 'ts': [], 'seen': Counter(), 'bad': 0,
            'skip': act.sid if act is not None else None,
            'sid': act.sid if act is not None else None,
            'run': act is None,
            'stop': act.sid if act is not None and not act.cur else None,
            'ended': False, 'tag': Tagger()}


def ingest(d, P, prog=None, ev=None, base=0.0):
    if P['ended']:
        return True
    start = P['start']
    total = max(1, len(d) - start)
    prev = P['pos']
    mark = [prev]
    cur, t, lad, scene = P['cur'], P['t'], P['lad'], P['scene']
    skip, stop, bad = P['skip'], P['stop'], P['bad']
    seen, frames, ts, tag = P['seen'], P['frames'], P['ts'], P['tag']
    sid, run = P['sid'], P['run']
    ended = cut = False
    num = nrec(d, prev) if prog is not None else 0
    for idx, s in enumerate(records(d, prev, mark), 1):
        if ev is not None and ev.is_set():
            cut = True
            break
        prev = mark[0]
        if prog is not None:
            step(prog, base + (1.0 - base) * (mark[0] -
                 start) / total, idx, num, 'Loading activity')
        try:
            raw = decode(s)
        except ValueError:
            ended = True
            break
        if raw and raw[0] == 2:
            if len(raw) >= 2:
                seen[49] += 1
                cur.append((49, (raw[1], bytes(raw[2:]))))
            continue
        if not raw or raw[0] != 1:
            continue
        bf, af = tag.scan(raw)
        if skip is None:
            inj(cur, bf)
        for c in cmds(raw):
            if skip is not None:
                if c[0] != 2 or sid_of(c) != skip:
                    continue
                skip = None
            if stop is not None and c[0] == 3 and sid_of(c) == stop:
                ended = True
                break
            try:
                cl = list(expand(c)) if c[0] in (67, 68) else [c]
            except Exception:
                bad += 1
                continue
            for cc in cl:
                seen[cc[0]] += 1
                try:
                    op, a = parse(cc)
                except Exception:
                    bad += 1
                    continue
                if a is None:
                    continue
                if op == 2 and P['ss'] is None:
                    P['ss'] = a[0]
                if op == 6:
                    scene = a[0]
                elif op == 2:
                    lad = a[0]
                if not run and op in (1, 65) and a[0] == sid:
                    run = True
                cur.append((op, a))
                if run and op in (0, 65):
                    frames.append((t, cur))
                    ts.append(t)
                    cur = []
                    t += a[0] if op == 0 else a[1]
        if ended:
            break
        if skip is None:
            inj(cur, af)
    P.update(pos=prev, cur=cur, t=t, lad=lad, scene=scene, skip=skip, run=run,
             bad=bad, ended=ended, fp=fprint(d, prev))
    return not cut


def build(P, d, hdr, acts, act, cap):
    clip = Clip()
    clip.ver, _, _, clip.hpk = hdr
    clip.size = len(d)
    clip.acts = acts or []
    clip.act = act
    clip.ss = P['ss']
    clip.frames = list(P['frames'])
    clip.ts = list(P['ts'])
    if P['cur']:
        clip.frames.append((P['t'], list(P['cur'])))
        clip.ts.append(P['t'])
    clip.ms = P['t']
    clip.seen = Counter(P['seen'])
    clip.bad = P['bad']
    clip.partial = len(d) >= cap
    if act is not None:
        clip.scene = act.sid
    else:
        clip.scene = P['scene'] if P['scene'] is not None else P['lad']
    sid = clip.scene
    cum = P.get('cum')
    if cum is None or P.get('csid') != sid:
        cum = P['cum'] = [0]
        P['csid'] = sid
    fr = P['frames']
    for i in range(len(cum) - 1, len(fr)):
        cum.append(cum[-1] + nsteps(fr[i][1], sid))
    c = list(cum)
    if P['cur']:
        c.append(c[-1] + nsteps(P['cur'], sid))
    clip.cum = c
    return clip


RET = {}
LOCK = Lock()


def rd(path, cap=MAXB, prog=None, act=None, jump=True, ev=None):
    with LOCK:
        if ev is not None and ev.is_set():
            return None
        if RET.get('path') != path:
            RET.clear()
            RET['path'] = path
        return rdl(path, cap, prog, act, jump, ev)


def rdl(path, cap, prog, act, jump, ev):
    d = ld(path, cap=cap, prog=prog, ev=ev)
    if d is None:
        return None
    top = prog
    if prog is not None:
        prog = Span(prog)
    tread = monotonic()
    hdr = header(d)
    p = hdr[2]
    acts = None
    base = 0.0
    if act is None and jump:
        S = RET.get('S')
        if not okst(S, d):
            RET.clear()
            RET['path'] = path
            S = RET['S'] = newscan(p)
        acts = scan(d, S, prog, ev)
        if acts is None:
            return None
        S['tr'] = tread
        act = next((x for x in acts if x.cur), None)
        base = 0.9
    key = (act.sid, act.off) if act is not None else None
    parts = RET.setdefault('parts', {})
    P = parts.get(key)
    if P is not None and not (okst(P, d) and P['stop'] == (
            None if act is None or act.cur else act.sid)):
        P = None
    if P is None:
        P = parts[key] = newpart(act, p)
    if not ingest(d, P, prog, ev, base):
        return None
    clip = build(P, d, hdr, acts, act, cap)
    if act is not None and act.cur and P['start'] != p and not clip.frames:
        return rdl(path, cap, top, None, False, ev)
    S = RET.get('S')
    if S is not None and S.get('tr') is not None:
        clip.tr, clip.tabs = S['tr'], S['t']
        try:
            clip.chat = chatmap(S, len(d), act.t0 if act is not None else 0, clip.ms)
        except Exception:
            exception('chat')
    if prog is not None:
        prog[0] = 1.0
    return clip


PKK = {'tex': 'textures', 'mesh': 'meshes', 'snd': 'audio', 'cm': 'constant'}
APG = {
    'tex': aptextureget, 'mesh': apmeshget,
    'snd': apsoundget, 'cm': apcollisionmeshget,
}
NMG = {
    'tex': stex, 'mesh': getmesh,
    'snd': ssound, 'cm': getcollisionmesh,
}


def cut(clip, a, b=None):
    n = len(clip.ts)
    fi = bisect_left(clip.ts, max(0, a))
    fe = n if b is None or b >= clip.ms else bisect_left(clip.ts, b)
    fe = max(fe, min(n, fi + 1))
    return fi, (clip.ts[fi] if fi < n else clip.ms), fe, (clip.ts[fe] if fe < n else clip.ms)


def frame(b):
    n = len(b)
    if n < 254:
        return bytes([n]) + b
    if n < 65536:
        return b'\xfe' + spack('<H', n) + b
    return b'\xff' + spack('<I', n) + b


KEEP = {2, 3, 6, 8, 9, 10, 11, 12, 13, 14, 15, 16, 17, 18, 55, 56, 57, 58, 59, 61, 62, 69, 70}


RADD = {8: 8, 61: 61, 69: 69, 11: 11, 56: 11, 13: 13, 57: 13, 15: 15,
        58: 15, 17: 17, 59: 17}
RREM = {9: 8, 62: 61, 70: 69, 12: 11, 14: 13, 16: 15, 18: 17}


def refs(a):
    if a[3] != 'node':
        return ()
    return (a[4],) if a[2] == 'i' else (a[4] if a[2] == 'ids' else ())


XTS = 1.0
XPAD = 15.6
XPADY = 7.8
XGAP = 6.7
XBASE = 70.0
XMAXW = 900.0
XTEX = 960
XIDS = list(range(9999, 9899, -1))


def subplan(chat, t0):
    lh = shh('A') * XTS
    lim = (XMAXW - 2 * XPAD) / XTS
    plan = []
    for rel, text in chat[:300]:
        lines = balance(text, lim)
        if not lines:
            continue
        lw = [sw(x) for x in lines]
        a = rel + t0
        plan.append({
            'a': a, 'b': a + cuelen(text) * 8.0, 'lines': lines, 'lw': lw, 'lh': lh,
            'bw': max(lw) * XTS + 2 * XPAD, 'h': len(lines) * lh + 2 * XPADY,
        })
    return plan


def subev(plan, sid, ms):
    ev = []
    for c in plan:
        if c['b'] <= ms:
            continue
        ev.append((max(c['a'], ms), 1, c))
        ev.append((c['b'], 0, c))
    ev.sort(key=lambda x: (x[0], x[1]))
    pool = list(XIDS)
    live = []
    out = []
    if ev:
        out.append((ms, [tcmd(11, sid, XTEX, 5) + b'white']))
    for t, on, c in ev:
        if not on:
            if 'ids' in c:
                out.append((t, [tcmd(7, i) for i in c['ids']]))
                pool = c['ids'][::-1] + pool
                live.remove(c)
            continue
        need = 1 + len(c['lines'])
        if len(pool) < need:
            continue
        c['ids'] = [pool.pop(0) for _ in range(need)]
        y = 0.0
        for o in live:
            y = max(y, o['y'] + o['h'] + XGAP)
        c['y'] = y
        live.append(c)
        i0 = c['ids'][0]
        cs = [
            tcmd(4, sid, 11, i0), tcmd(23, i0, 8, 1),
            tflt(i0, 0, (c['bw'], c['h'])), tflt(i0, 1, (0.0, XBASE + y + c['h'] / 2)),
            tflt(i0, 3, (0.03, 0.03, 0.03)), tnum(i0, 2, 0.75),
            tstr(i0, 12, 'bottomCenter'), tcmd(33, i0, 13, XTEX), tcmd(5, i0),
        ]
        n = len(c['lines'])
        for k, (line, w) in enumerate(zip(c['lines'], c['lw'])):
            q = c['ids'][1 + k]
            cy = XBASE + y + XPADY + (n - 1 - k + 0.5) * c['lh']
            cs += [
                tcmd(4, sid, 9, q), tstr(q, 5, '\x01' + line), tflt(q, 8, (1.0, 1.0, 1.0, 1.0)),
                tnum(q, 3, XTS), tflt(q, 4, (0.0, cy, 0.0)), tstr(q, 12, 'center'),
                tstr(q, 13, 'center'), tstr(q, 14, 'center'), tstr(q, 15, 'bottom'),
                tnum(q, 18, w + 16), tnum(q, 19, 0.0), tnum(q, 20, 1.0), tcmd(5, q),
            ]
        out.append((t, cs))
    return out


def solo(its, tl, sid=None, only=None):
    if only is None:
        cnt = Counter()
        now = {}
        for k, _, op, a, _ in its:
            if k != 1 or a is None:
                continue
            if op == 2:
                cnt[a[0]] += 1
                now[a[0]] = cnt[a[0]]
            elif op == 6 and (sid is None or a[0] == sid):
                only = (a[0], now.get(a[0]))
    if only is None:
        return its, tl
    cnt = Counter()
    first = None
    sc = {}
    nodes = {}
    res = {}
    hide = False
    out = []
    times = []
    for x, t in zip(its, tl):
        k, rc, op, a, pre = x
        if k != 1:
            out.append(x)
            times.append(t)
            continue
        drop = False
        add = None
        r = Cur(rc, 1)
        try:
            if op == 2:
                cnt[a[0]] += 1
                me = (a[0], cnt[a[0]])
                first = first or me
                drop = sc[a[0]] = me != first and me != only
                if me == only:
                    add = b'\x06' + zz(a[0])
            elif op == 3:
                drop = sc.pop(a[0], False)
            elif op == 6:
                hide = sc.get(a[0], False)
                drop = hide or (a[0], cnt[a[0]]) == only
            elif op == 1:
                drop = sc.get(a[0], False)
            elif op == 65:
                if sc.get(a[0], False):
                    x = (1, b'\x00' + zz(a[1]), 0, (a[1],), pre)
            elif op == 4:
                drop = nodes[a[2]] = sc.get(a[0], False)
            elif op == 66:
                drop = nodes[a[0][2]] = sc.get(a[0][0], False)
            elif op in RADD:
                drop = res[(RADD[op], a[1])] = sc.get(a[0], False)
            elif op in RREM:
                drop = res.pop((RREM[op], a[0]), False)
            elif op == 10:
                drop = res.get((8, a[0]), False)
            elif op == 7:
                drop = nodes.pop(a[0], False)
            elif op == 19:
                drop = nodes.get(a[0], False) or nodes.get(a[2], False)
            elif op in (5, 20) or op in ATTR:
                drop = nodes.get(a[0] if a is not None else r.i(), False)
            elif op in (45, 46):
                drop = res.get((15, r.i()), False)
            elif op in (47, 54):
                drop = hide
            elif op == 51:
                tex = (r.i(), r.i())
                drop = any(res.get((11, i), False) for i in tex)
        except (IndexError, TypeError, ValueError):
            pass
        if not drop:
            out.append(x)
            times.append(t)
        if add:
            out.append((1, add, 6, (only[0],), pre))
            times.append(t)
    return out, times


def xport(src, out, ms, size=None, cancel=None, until=None, endms=None, plan=None, sid=None, keys=True, only=None, prog=None):
    d = ld(src, size, prog=prog)
    p = header(d)[2]
    its = []
    tl = []
    t = 0
    fin = False
    seen = 0
    tag = Tagger()
    num = nrec(d, p) if prog is not None else 0
    lo = prog[0] if prog is not None else 0.0
    for idx, r in enumerate(records(d, p), 1):
        if cancel is not None and cancel.is_set():
            raise InterruptedError
        if prog is not None:
            step(prog, lo + (0.7 - lo) * idx / max(1, num), idx, num, 'Reading records')
        try:
            raw = decode(r)
        except ValueError:
            break
        if not raw:
            continue
        if raw[0] == 1:
            bf, af = tag.scan(raw) if keys else ((), ())
            for c in list(bf) + list(cmds(raw)) + list(af):
                for cc in expand(c) if c[0] in (67, 68) else (c,):
                    try:
                        op, a = parse(cc)
                    except Exception:
                        op, a = cc[0], None
                    if until is not None and a is not None and op in (2, 3) and a[0] == until[0]:
                        if op == 2:
                            seen += 1
                        elif seen == until[1]:
                            fin = True
                            break
                    its.append((1, bytes(cc), op, a, t < ms))
                    tl.append(t)
                    if op in (0, 65):
                        t += a[0] if op == 0 else a[1]
                        if endms is not None and t >= endms:
                            fin = True
                            break
                if fin:
                    break
        else:
            its.append((2, bytes(r), raw, None, t < ms))
            tl.append(t)
        if fin:
            break
    its, tl = solo(its, tl, sid, only)
    cut = next((i for i, x in enumerate(its) if not x[4]), len(its))
    cur = {}
    scur = {}
    nscene = {}
    rscene = {k: {} for k in RADD.values()}
    cnt = 0
    need = [None] * cut
    last = {}
    for i in range(cut):
        k, rc, op, a, _ = its[i]
        if k == 1:
            if op == 2:
                cnt += 1
                scur[a[0]] = cnt
                need[i] = (cnt,)
            elif op == 3:
                scur.pop(a[0], None)
            elif op in (1, 65, 6):
                need[i] = (scur.get(a[0]),)
            elif op in RADD:
                rscene[RADD[op]][a[1]] = scur.get(a[0])
                need[i] = (scur.get(a[0]),)
            elif op in RREM:
                need[i] = (rscene[RREM[op]].pop(a[0], None),)
            elif op == 10:
                need[i] = (rscene[8].get(a[0]),)
            elif op == 4:
                cnt += 1
                cur[a[2]] = cnt
                nscene[cnt] = scur.get(a[0])
                need[i] = (cnt,)
            elif op == 66:
                cnt += 1
                cur[a[0][2]] = cnt
                nscene[cnt] = scur.get(a[0][0])
                need[i] = (cnt, cur.get(a[0][3]), cur.get(a[0][7]))
            elif op == 7:
                cur.pop(a[0], None)
            elif op == 5:
                need[i] = (cur.get(a[0]),)
            elif op in ATTR:
                need[i] = (cur.get(a[0]),) + tuple(
                    cur.get(x) for x in refs(a)
                )
            elif op == 19:
                need[i] = (cur.get(a[0]), cur.get(a[2]))
            elif op == 20:
                need[i] = (cur.get(a[0]),)
        elif op[0] == 2:
            try:
                for n, _ in dcorr(op[2:]):
                    last[n] = i
            except Exception:
                pass
    alive_sc = set(scur.values())
    liveset = set(alive_sc)
    liveset.update(n for n in cur.values() if nscene.get(n) in alive_sc)
    live = {i for i, n in cur.items() if n in liveset}
    cur0 = {i: n for i, n in cur.items() if n in liveset}

    def alive(i):
        nd = need[i]
        return nd is not None and all(x in liveset for x in nd)

    keep = {last[n] for n in live if n in last}
    base, upd, conn, steps, corr, head, ctor, made = [], {}, [], [], [], [], {}, set()
    for i in range(cut):
        k, rc, op, a, _ = its[i]
        if prog is not None:
            step(prog, 0.7 + 0.15 * (i + 1) / cut, i + 1, cut, 'Preparing commands')
        if k == 2:
            if op[0] == 2:
                if i in keep:
                    corr.append(rc)
            else:
                head.append(rc)
        elif op == 0:
            continue
        elif op in (1, 65):
            if alive(i):
                steps.append(b'\x01' + zz(a[0]))
        elif op == 3:
            continue
        elif op in (2, 6, 10) or op in RADD or op in RREM:
            if alive(i):
                base.append(rc)
        elif op == 4:
            if alive(i):
                base.append(rc)
        elif op == 5:
            if alive(i):
                n = need[i][0]
                base.extend(ctor.pop(n, {}).values())
                base.append(rc)
                made.add(n)
        elif op in ATTR:
            if alive(i):
                n = need[i][0]
                if n in made:
                    upd.pop((n, a[1]), 0)
                    upd[(n, a[1])] = rc
                else:
                    ctor.setdefault(n, {})[a[1]] = rc
        elif op == 19:
            if alive(i):
                conn.append(rc)
        elif op == 20:
            if alive(i) and a[1][0] == 13:
                conn.append(rc)
        elif op == 66:
            if alive(i):
                base.append(rc)
        elif op in KEEP:
            base.append(rc)
    o = bytearray(d[:p])

    def put(cs):
        w = bytearray(b'\x01')
        for c in cs:
            e = varint(len(c)) + c
            if len(w) + len(e) > 24000 and len(w) > 1:
                o.extend(frame(bytes(w)))
                w = bytearray(b'\x01')
            w += e
        if len(w) > 1:
            o.extend(frame(bytes(w)))

    for r in head:
        o += frame(r)
    put(base + list(upd.values()) + conn)
    put(steps)
    for r in corr:
        o += frame(r)
    w = []
    sev = subev(plan, sid, ms) if plan and sid is not None else []
    si = 0
    ready = sid in scur
    gone = False
    for ix, x in enumerate(its[cut:], cut):
        if prog is not None:
            done, num = ix - cut + 1, len(its) - cut
            step(prog, 0.85 + 0.15 * done / num, done, num, 'Writing commands')
        if x[0] == 1:
            while ready and not gone and si < len(sev) and sev[si][0] <= tl[ix]:
                w.extend(sev[si][1])
                si += 1
            if x[3] is not None and x[2] in (2, 3) and x[3][0] == sid:
                if x[2] == 2:
                    ready, gone = True, False
                else:
                    gone = True
            if x[2] == 5 and cur0.get(x[3][0]) in ctor:
                w.extend(ctor.pop(cur0[x[3][0]]).values())
            w.append(x[1])
        else:
            put(w)
            w = []
            o += frame(x[1])
    put(w)
    if cancel is not None and cancel.is_set():
        raise InterruptedError
    with open(out, 'wb') as f:
        f.write(o)
    return t


SW, SH = 1280.0, 720.0

TXT0 = {
    'text': '', 'position': (0.0, 0.0, 0.0), 'scale': 1.0,
    'color': (1.0, 1.0, 1.0, 1.0), 'opacity': 1.0, 'shadow': 0.0,
    'flatness': 0.0, 'big': False, 'h_align': 'left', 'v_align': 'none',
    'h_attach': 'center', 'v_attach': 'center', 'maxwidth': 0.0,
    'rotate': 0.0,
}
IMG0 = {
    'position': (0.0, 0.0), 'scale': (1.0, 1.0), 'color': (1.0, 1.0, 1.0),
    'tint_color': (1.0, 1.0, 1.0), 'tint2_color': (1.0, 1.0, 1.0),
    'tint3_color': (1.0, 1.0, 1.0), 'opacity': 1.0, 'attach': 'center',
    'absolute_scale': True, 'fill_screen': False, 'rotate': 0.0,
    'texture': None, 'tint_texture': None, 'mask_texture': None,
    'mesh_opaque': None, 'mesh_transparent': None,
    'has_alpha_channel': True, 'flash': False,
}
DEP0 = {
    'depiction': None, 'position': (0.0, 0.0), 'scale': (100.0, 100.0),
    'opacity': 1.0, 'attach': 'center', 'h_align': 'center',
    'v_align': 'center', 'suffix': '', 'color_override': None,
    'use_color_override': False, 'color_multiply': None,
}
IMGATT = {
    'center': ('c', 'c'), 'topLeft': ('l', 't'), 'topCenter': ('c', 't'),
    'topRight': ('r', 't'), 'centerRight': ('r', 'c'),
    'bottomRight': ('r', 'b'), 'bottomCenter': ('c', 'b'),
    'bottomLeft': ('l', 'b'), 'centerLeft': ('l', 'c'),
}


class AS:
    __slots__ = ('k', 'sp')

    def __init__(s, k, sp):
        s.k = k
        s.sp = sp

    def __eq__(s, o):
        return isinstance(o, AS) and s.k == o.k and s.sp == o.sp

    def __hash__(s):
        return hash((s.k, s.sp))


class LS(str):
    __slots__ = ()


def _fl(v, d=0.0):
    try:
        return float(v)
    except Exception:
        return d


def _tup(v, n, d):
    if not isinstance(v, (list, tuple)):
        v = (v,)
    v = [_fl(x, 0.0) for x in v]
    while len(v) < n:
        v.append(d if len(v) >= 3 else v[-1] if v else d)
    return tuple(v[:n])


class Ovl:

    def __init__(s, kind, attrs):
        d = s.__dict__
        d['_k'] = kind
        d['_a'] = dict({'text': TXT0, 'image': IMG0}.get(kind, DEP0))
        d['_a'].update(attrs)
        d['_w'] = None
        d['_l'] = []
        d['_last'] = None
        d['_gone'] = False

    def __setattr__(s, k, v):
        s._a[k] = v

    def __getattr__(s, k):
        if k[:1] == '_':
            raise AttributeError(k)
        return s._a.get(k)

    def exists(s):
        return not s._gone

    def handlemessage(s, *a):
        pass

    def link(s, dn, src, sn):
        s.__dict__['_l'] = [x for x in s._l if x[0] != dn] + [(dn, src, sn)]

    def pull(s):
        keep = []
        for dn, src, sn in s._l:
            try:
                ok = src.exists()
            except Exception:
                ok = False
            if not ok:
                continue
            keep.append((dn, src, sn))
            try:
                v = getattr(src, sn)
            except Exception:
                continue
            s._a[dn] = tuple(v) if isinstance(v, list) else v
        s.__dict__['_l'] = keep

    def drop(s):
        w = s._w
        s.__dict__['_w'] = None
        s.__dict__['_last'] = None
        if w is not None and w.exists():
            w.delete()

    def delete(s, ignore_missing=False):
        s.__dict__['_gone'] = True
        s.drop()

    def paint(s, pl, root):
        if s._gone:
            return
        text = s._k == 'text'
        if text:
            kw, hid = s.textkw()
        elif s._k == 'image':
            kw, hid = s.imgkw(pl)
        else:
            kw, hid = s.depkw()
        fn = textwidget if text else imagewidget
        w = s._w
        if w is None or not w.exists():
            if hid:
                return
            s.__dict__['_w'] = fn(parent=root, **kw)
            s.__dict__['_last'] = kw
        elif kw != s._last:
            fn(edit=w, **kw)
            s.__dict__['_last'] = kw

    def textkw(s):
        a = s._a
        txt = a.get('text')
        txt = '' if txt is None else txt
        pos = _tup(a['position'], 2, 0.0)
        ha, va = a['h_attach'], a['v_attach']
        x = pos[0] + (SW if ha == 'right' else SW / 2 if ha == 'center' else 0.0)
        y = pos[1] + (SH if va == 'top' else SH / 2 if va == 'center' else 0.0)
        c = _tup(a['color'], 4, 1.0)
        al = c[3] * _fl(a['opacity'], 1.0)
        hid = (
            not str(txt)
            or al <= 0.004
            or not (-4.0 <= x <= SW + 4.0 and -4.0 <= y <= SH + 4.0)
        )
        k = VW / SW
        ky = VH / SH
        big = bool(a['big'])
        ps = 1.0
        if big:
            ps = max(0.0, _fl(a.get('project_scale'), 1.0))
            x = SW / 2 + 7.0 + ps * (x - SW / 2)
            y = SH / 2 + 35.0 + ps * (y - SH / 2 + 70.0)
        wx, wy = VX + x * k, SY + y * ky
        ns = _fl(a['scale'], 1.0)
        sc = max(0.01, ns * ps * k * (3.5 if big else 1.0))
        mw = _fl(a['maxwidth'])
        if mw > 0.0:
            mw *= k * (ps if big else ns)
        hal = a['h_align'] if a['h_align'] in ('left', 'center', 'right') else 'left'
        left, right = wx - VX, VX + VW - wx
        av = right if hal == 'left' else left if hal == 'right' else 2 * min(left, right)
        mw = max(1.0, min(mw, av) if mw > 0.0 else av)
        val = a['v_align']
        val = val if val in ('top', 'center') else 'bottom'
        kw = dict(
            position=(wx, wy), size=(0, 0), text=str(txt), h_align=hal,
            v_align=val, scale=sc, color=(c[0], c[1], c[2], 0.0 if hid else al),
            maxwidth=mw, shadow=_fl(a['shadow']), flatness=_fl(a['flatness']),
            big=big, rotate=_fl(a['rotate']),
            literal=not isinstance(txt, LS),
        )
        return kw, hid

    def depkw(s):
        a = s._a
        w, h = _tup(a['scale'], 2, 100.0)
        x, y = _tup(a['position'], 2, 0.0)
        hh, vv = IMGATT.get(a['attach'], ('c', 'c'))
        x += SW if hh == 'r' else SW / 2 if hh == 'c' else 0.0
        y += SH if vv == 't' else SH / 2 if vv == 'c' else 0.0
        w, h = abs(w), abs(h)
        op = _fl(a['opacity'], 1.0)
        hid = (
            not a['depiction']
            or op <= 0.004
            or w <= 0.0
            or h <= 0.0
            or not (0.0 <= x <= SW and 0.0 <= y <= SH)
        )
        k = VW / SW
        ky = VH / SH
        kw = dict(
            position=(VX + (x - w / 2) * k, SY + (y - h / 2) * ky),
            size=(max(0.5, w * k), max(0.5, h * ky)),
            opacity=0.0 if hid else op,
        )
        if a['depiction']:
            kw['depiction'] = a['depiction']
            kw['depiction_h_align'] = a['h_align']
            kw['depiction_v_align'] = a['v_align']
            kw['depiction_suffix'] = str(a['suffix'] or '')
            kw['depiction_use_color_override'] = bool(a['use_color_override'])
            for key in ('color_override', 'color_multiply'):
                if a[key] is not None:
                    kw['depiction_' + key] = _tup(a[key], 3, 1.0)
        return kw, hid

    def imgkw(s, pl):
        a = s._a
        sc = a['scale']
        two = isinstance(sc, (list, tuple)) and len(sc) > 1
        sc = _tup(sc, 2, 0.0)
        w0, h0 = sc[0], (sc[1] if two else sc[0])
        pos = _tup(a['position'], 2, 0.0)
        if a['absolute_scale']:
            w, h, tx, ty = w0, h0, pos[0], pos[1]
        else:
            w, h, tx, ty = SH * w0, SH * h0, pos[0] * SW, pos[1] * SH
        hh, vv = IMGATT.get(a['attach'], ('c', 'c'))
        cx = tx + (SW if hh == 'r' else SW / 2 if hh == 'c' else 0.0)
        cy = ty + (SH if vv == 't' else SH / 2 if vv == 'c' else 0.0)
        w, h = abs(w), abs(h)
        if a['fill_screen']:
            x0, y0, x1, y1 = 0.0, 0.0, SW, SH
        else:
            x0, x1, y0, y1 = cx - w / 2, cx + w / 2, cy - h / 2, cy + h / 2
        area = (x1 - x0) * (y1 - y0)
        ix0, ix1, iy0, iy1 = max(x0, 0.0), min(x1, SW), max(y0, 0.0), min(y1, SH)
        vis = (ix1 - ix0) * (iy1 - iy0) if ix1 > ix0 and iy1 > iy0 else 0.0
        hid = area <= 0.0 or vis < 0.5 * area
        op = _fl(a['opacity'], 1.0)
        if op <= 0.004:
            hid = True
        if a['flash'] and int(monotonic() * 10) % 2 == 0:
            hid = True
        tex = pl.uia(a['texture'])
        if a['texture'] is not None and tex is None:
            hid = True
        k = VW / SW
        ky = VH / SH
        kw = dict(
            position=(VX + ix0 * k, SY + iy0 * ky),
            size=(max(0.5, (ix1 - ix0) * k), max(0.5, (iy1 - iy0) * ky)),
            opacity=0.0 if hid else op,
            color=_tup(a['color'], 3, 1.0),
            tint_color=_tup(a['tint_color'], 3, 1.0),
            tint2_color=_tup(a['tint2_color'], 3, 1.0),
            tint3_color=_tup(a['tint3_color'], 3, 1.0),
            rotate=_fl(a['rotate']),
            has_alpha_channel=bool(a['has_alpha_channel']),
            texture=tex if tex is not None else gettexture('white'),
        )
        for key in ('tint_texture', 'mask_texture', 'mesh_opaque',
                    'mesh_transparent'):
            o = pl.uia(a[key])
            if o is not None:
                kw[key] = o
        return kw, hid


class Player:

    TICK = 8

    def __init__(s, viewer, clip, a=0, b=None, seek=0):
        s.v = viewer
        s.clip = clip
        s.S = clip.scene
        s.SS = clip.ss
        s.deps = {}
        s.nodes = {}
        s.tagsc = {}
        s.pend = {}
        s.types = {}
        s.skip = set()
        s.mats = {}
        s.spaz = {}
        s.assets = {'tex': {}, 'mesh': {}, 'snd': {}, 'cm': {}}
        s.aspec = {'tex': {}, 'mesh': {}}
        s.uic = {}
        s.live = False
        s.otimer = None
        s.pkgs = list(clip.hpk)
        s.pk = False
        s.paths = {}
        s.errs = Counter()
        s.ok = 0
        s.flat = 0
        fi, s.cutms, fe, s.endms = cut(clip, a, b)
        S0 = s.S
        s.fsteps = [sum(1 for o, x in fr if o in (1, 65) and x[0] == S0)
                    for _, fr in clip.frames[fi:fe]]
        s.fi = fi
        s.fe = fe
        s.cues = []
        cm = clip.cum
        if clip.chat and len(cm) == len(clip.frames) + 1:
            base = cm[min(fi, len(cm) - 1)]
            for rel, text in clip.chat:
                k = min(max(bisect_right(clip.ts, rel) - 1, 0), len(cm) - 1)
                s.cues.append((cm[k] - base, text))
            s.cues.sort(key=lambda c: c[0])
        s.paused = False
        s.zg = {}
        s.pin = {}
        s.yaw = {}
        s.ptimer = None
        s.pt0 = 0.0
        fj = min(fe, fi + max(0, seek))
        s.pre = [o for _, fr in clip.frames[:fj] for o in fr]
        s.ops = [o for _, fr in clip.frames[fj:fe] for o in fr]
        s.nff = sum(1 for o, x in s.pre if o in (1, 65) and x[0] == s.S)
        npl = sum(s.fsteps)
        s.speed = min(1.0, 8.0 * npl / max(1, s.endms - s.cutms))
        s.np = npl
        s.sd = sum(s.fsteps[:max(0, seek)])
        s.ffwd = False
        s.fc = {}
        s.cq = []
        s.fq = []
        s.pos = 0
        s.clock = 0
        s.dn = 0
        s.dsum = 0.0
        s.dmax = 0.0
        s.shift = 0
        s.done = False
        s.timer = None
        s.H = {
            2: s.h2, 4: s.h4, 5: s.h5, 7: s.h7, 8: s.h8, 9: s.h9, 19: s.h19,
            11: s.hnamed('tex'), 13: s.hnamed('mesh'),
            15: s.hnamed('snd'), 17: s.hnamed('cm'),
            12: s.hdrop('tex'), 14: s.hdrop('mesh'),
            16: s.hdrop('snd'), 18: s.hdrop('cm'),
            56: s.hidx('tex'), 57: s.hidx('mesh'),
            58: s.hidx('snd'), 59: s.hidx('cm'),
            55: s.h55, 61: s.h61, 62: s.h62, 66: s.h66,
            10: s.h10, 20: s.h20, 49: s.h49,
            69: s.h69, 70: s.h70,
        }
        s.placed = set()
        s.resyncs = 0
        s.terr = Counter()
        s.cam = None
        s.man = False
        s.auto = None
        s.ctimer = None
        s.cp = s.ct = s.gp = s.gt = None
        s.pr = None
        s.follow = None
        s.fpos = None
        s.padv = None
        s.ltap = None
        s.flashed = set()
        s.camera(None)

    def start(s):
        with s.v.context:
            s.ffwd = True
            for op, a in s.pre:
                if op == 0:
                    s.clock += a[0]
                elif op in (1, 65):
                    if op == 65:
                        s.clock += a[1]
                elif op == 20:
                    if a[1][0] == 13:
                        s.fq.append(a)
                else:
                    s.run(op, a)
            s.ffwd = False
            for i in list(s.pend):
                s.make(i)
            for c in s.cq:
                if c[0] in s.nodes and c[2] in s.nodes:
                    s.h19(*c)
            s.cq.clear()
            for a in s.fq:
                if a[0] in s.nodes:
                    s.run(20, a)
            s.fq.clear()
            for i in sorted(s.fc):
                s.corr(i, s.fc[i], True)
            s.fc.clear()
            s.timer = Timer(s.TICK / 1000.0, s.tick, repeat=True)
            s.tick()

    def seekframe(s, frac):
        t = max(0.0, min(1.0, frac)) * s.np
        c = 0
        for j, n in enumerate(s.fsteps):
            if c + n > t:
                return j
            c += n
        return max(0, len(s.fsteps) - 1)

    def stop(s):
        s.timer = None
        s.ctimer = None
        s.ptimer = None
        s.done = True
        s.oclear()

    def active(s):
        sd = s.sd
        out = []
        for i, (st, text) in enumerate(s.cues):
            if st > sd:
                break
            if sd < st + cuelen(text):
                out.append(i)
        return out

    def pause(s):
        if s.paused or s.done:
            return
        s.paused = True
        with s.v.context:
            s.pt0 = time() * 1000.0
        s.calm()
        s.freeze()
        s.ptimer = AppTimer(1 / 30, s.hold, repeat=True)

    def freeze(s):
        s.zg.clear()
        s.pin.clear()
        with s.v.context:
            for i, n in list(s.nodes.items()):
                ty = s.types.get(i)
                if ty is None or isinstance(n, Ovl):
                    continue
                name = NT[ty][0]
                try:
                    if not n.exists():
                        continue
                    if name == 'globals':
                        g = tuple(n.gravity)
                        n.gravity = (0.0, 0.0, 0.0)
                        s.zg[i] = g
                    elif name in ('prop', 'bomb'):
                        n.velocity = (0.0, 0.0, 0.0)
                    elif name == 'spaz':
                        yaw = s.yaw.get(i)
                        if yaw is None or n.dead or n.knockout > 0.1:
                            continue
                        hn = n.hold_node
                        if hn is not None and hn.exists():
                            continue
                        s.pin[i] = (tuple(n.torso_position), yaw)
                except Exception as e:
                    s.err('freeze', e)
        s.hold()

    def hold(s):
        if not s.paused:
            s.ptimer = None
            return
        with s.v.context:
            for i, (tp, yaw) in list(s.pin.items()):
                n = s.nodes.get(i)
                try:
                    if n is None or not n.exists():
                        s.pin.pop(i, None)
                        continue
                    c = n.torso_position
                    if (c[0] - tp[0]) ** 2 + (c[1] - tp[1]) ** 2 + (c[2] - tp[2]) ** 2 > HOLD * HOLD:
                        n.handlemessage('stand', tp[0], tp[1] - STAND + DROP, tp[2], yaw)
                except Exception as e:
                    s.err('hold', e)

    def resume(s):
        if not s.paused:
            return
        s.paused = False
        s.ptimer = None
        s.pin.clear()
        with s.v.context:
            for i, g in s.zg.items():
                n = s.nodes.get(i)
                try:
                    if n is not None and n.exists():
                        n.gravity = g
                except Exception as e:
                    s.err('thaw', e)
            dl = int(round(time() * 1000.0 - s.pt0))
        s.zg.clear()
        if dl > 0:
            s.slide(dl)

    def slide(s, dl):
        s.shift += dl
        with s.v.context:
            for i, n in list(s.nodes.items()):
                ty = s.types.get(i)
                if ty is None or isinstance(n, Ovl):
                    continue
                name = NT[ty][0]
                try:
                    if name == 'animcurve':
                        n.offset = float(n.offset) + dl
                    elif name == 'spaz':
                        for k in SLID:
                            v = getattr(n, k)
                            if isinstance(v, int) and not isinstance(v, bool) and v != 0:
                                setattr(n, k, v + dl)
                except Exception as e:
                    s.err('slide', e)

    def golive(s):
        s.live = True
        s.otimer = AppTimer(1 / 30, s.osync, repeat=True)

    def oclear(s):
        s.live = False
        s.otimer = None
        for n in list(s.nodes.values()):
            if isinstance(n, Ovl):
                n.drop()

    def osync(s):
        if not s.live:
            return
        root = St.root
        if root is None or not root.exists():
            s.live = False
            s.otimer = None
            return
        ovs = [n for n in s.nodes.values() if isinstance(n, Ovl)]
        if not ovs:
            return
        if not s.paused:
            with s.v.context:
                for n in ovs:
                    n.pull()
        fresh = False
        for n in ovs:
            try:
                if fresh:
                    n.drop()
                new = n._w is None
                n.paint(s, root)
                fresh = fresh or (new and n._w is not None)
            except Exception as e:
                s.err('overlay', e)

    def uia(s, v):
        if not isinstance(v, AS):
            return v
        key = (v.k, v.sp)
        if key not in s.uic:
            o = None
            try:
                if v.sp[0] == 'n':
                    o = (gettexture if v.k == 'tex' else uimesh)(v.sp[1])
                else:
                    o = (uiaptex if v.k == 'tex' else uiapmesh)(v.sp[1], v.sp[2])
            except Exception as e:
                s.err(f'ui {v.k}', e)
            s.uic[key] = o
        return s.uic[key]

    def calm(s):
        with s.v.context:
            for i, n in list(s.nodes.items()):
                try:
                    if NT[s.types[i]][0] != 'spaz' or not n.exists():
                        continue
                    n.move_left_right = 0.0
                    n.move_up_down = 0.0
                    n.run = 0.0
                    for a in ('jump_pressed', 'punch_pressed', 'bomb_pressed',
                              'pickup_pressed', 'fly_pressed',
                              'hold_position_pressed'):
                        setattr(n, a, False)
                except Exception as e:
                    s.err('calm', e)

    def tick(s):
        if s.done or s.paused:
            return
        ops = s.ops
        n = len(ops)
        while s.pos < n:
            op, a = ops[s.pos]
            s.pos += 1
            if op == 0:
                s.clock += a[0]
            elif op in (1, 65):
                if op == 65:
                    s.clock += a[1]
                if a[0] == s.S:
                    s.sd += 1
                    break
            else:
                s.run(op, a)
        if s.pos >= n:
            s.done = True
            s.timer = None

    def status(s):
        bad = sum(s.errs.values())
        a = f'{"Finished" if s.done else "Paused" if s.paused else "Playing"} {s.sd * 0.008:.1f}s of {s.np * 0.008:.1f}s'
        if s.speed < 0.95:
            a += f'  (recorded in slow motion, {s.speed:.2f}x)'
        if s.flat:
            a += f'  ({s.flat} 2D overlaid)'
        return a + f'\ndrift {s.davg():.2f}/{s.dmax:.2f} | {s.resyncs} resyncs | {bad} failed'

    def davg(s):
        return s.dsum / s.dn if s.dn else 0.0

    def tope(s, n=4):
        return [f'{k} x{v}' for k, v in s.errs.most_common(n)]

    def err(s, what, e=None):
        s.errs[f'{what}: {type(e).__name__}' if e else what] += 1

    def run(s, op, a):
        try:
            if op in ATTR:
                s.attr(a)
            else:
                h = s.H.get(op)
                if h:
                    h(*a)
        except Exception as e:
            s.err(f'op{op}', e)

    def h2(s, sc, start):
        if sc != s.S:
            return
        with s.v.context:
            now = int(round(time() * 1000.0))
        s.shift = now - int(start) - 8 * s.nff

    def retime(s, tname, name, v):
        if not s.shift or (tname, name) not in TIMED:
            return v
        if isinstance(v, bool) or not isinstance(v, (int, float)):
            return v
        if tname == 'animcurve':

            return float(v) + s.shift
        if isinstance(v, int) and v != 0:
            return v + s.shift
        return v

    def h4(s, sc, ty, i):
        if (
            sc not in (s.S, s.SS)
            or not 0 <= ty < len(NT)
            or NT[ty][0] in SKT
        ):
            s.skip.add(i)
            return
        s.types[i] = ty
        s.pend[i] = {}

    def h5(s, i):
        if not s.ffwd:
            s.make(i)

    def tags(s):
        for i, v in s.tagsc.items():
            n = s.nodes.get(i)
            if n is not None and n.exists():
                s.setat(n, 'image', 'scale', v if St.ov else (0.0, 0.0))

    def make(s, i):
        if i in s.nodes:
            return s.nodes[i]
        at = s.pend.pop(i, None)
        if at is None:
            return None
        name = NT[s.types[i]][0]
        ui = name == 'depictiondisplay' or (
            name in ('image', 'text')
            and not at.get('in_world', (0, 0, 0))[2]
        )
        attrs = {}
        for k, (shape, ref, val) in at.items():
            v = s.conv(shape, ref, val, ui, name == 'text')
            if v is not SKIP:
                attrs[k] = s.retime(name, k, v)
        s.tagsc.pop(i, None)
        if 6000 <= i < 10000 and name == 'image' and 'scale' in attrs:
            s.tagsc[i] = attrs['scale']
            if not St.ov:
                attrs['scale'] = (0.0, 0.0)
        if ui:
            n = Ovl(name, attrs)
            s.nodes[i] = n
            s.flat += 1
            s.ok += 1
            return n
        with s.v.context:
            try:
                n = newnode(name, attrs=attrs)
            except Exception as e:
                s.err(f'newnode {name} w/ attrs', e)
                try:
                    n = newnode(name)
                except Exception as e2:
                    s.err(f'newnode {name}', e2)
                    s.skip.add(i)
                    return None
                for k, v in attrs.items():
                    s.setat(n, name, k, v)
        s.nodes[i] = n
        s.ok += 1
        if name == 'terrain':
            if attrs.get('collision_mesh') is not None:
                s.terr['with collision'] += 1
            else:
                s.terr['NO collision mesh'] += 1
        if name == 'globals' and 'area_of_interest_bounds' in attrs:
            s.camera(attrs['area_of_interest_bounds'])
        return n

    def getn(s, i):
        return s.nodes.get(i) or s.make(i)

    def h7(s, i):
        n = s.nodes.pop(i, None)
        s.pend.pop(i, None)
        s.fc.pop(i, None)
        s.yaw.pop(i, None)
        s.pin.pop(i, None)
        s.skip.discard(i)
        s.types.pop(i, None)
        if s.cq:
            s.cq = [c for c in s.cq if c[0] != i and c[2] != i]
        if s.fq:
            s.fq = [c for c in s.fq if c[0] != i]
        if isinstance(n, Ovl):
            n.delete(ignore_missing=True)
        elif n is not None:
            with s.v.context:
                n.delete(ignore_missing=True)

    def setat(s, node, tname, name, v):
        try:
            setattr(node, name, v)
            s.ok += 1
        except Exception as e:
            s.err(f'set {tname}.{name}', e)
            return
        if tname == 'globals' and name == 'area_of_interest_bounds':
            s.camera(v)

    def attr(s, a):
        i, at, shape, ref, val = a
        if i in s.skip:
            return
        ty = s.types.get(i)
        if ty is None:
            return
        try:
            name = NT[ty][1][at]
        except IndexError:
            s.err(f'attr index {NT[ty][0]}[{at}]')
            return
        if i in s.pend:
            s.pend[i][name] = (shape, ref, val)
            return
        n = s.nodes.get(i)
        if n is None:
            return
        v = s.conv(shape, ref, val, isinstance(n, Ovl), NT[ty][0] == 'text')
        if v is SKIP:
            return
        v = s.retime(NT[ty][0], name, v)
        with s.v.context:
            s.setat(n, NT[ty][0], name, v)

    def conv(s, shape, ref, val, ui=False, lj=False):
        if shape == 'null':
            return None
        if shape in ('f', 'fs', 'is'):
            return val
        if shape == 's':
            if val[:1] in ('\x01', '\x02', '\x03'):
                if val[0] == '\x01':
                    return val[1:]
                if val[0] == '\x02' and lj:
                    return LS(val[1:])
                if val[0] == '\x03' and lj:
                    try:
                        return LangStr(val[1:], packages=[int(x) for x in s.pkgs]).evaluate()
                    except Exception as e:
                        s.err('langstr', e)
                return SKIP
            if lj and legjson(val):
                return LS(val)
            return val
        if shape == 'i':
            if ref == 'int':
                return int(val)
            if ref == 'bool':
                return bool(val)
            o = s.uiref(ref, val) if ui and ref in s.aspec else s.look(ref, val)
            if o is None:
                s.err(f'unresolved {ref}')
                return SKIP
            return o
        objs = [s.look(ref, x) for x in val]
        if any(o is None for o in objs):
            s.err(f'unresolved {ref} in list')
        return [o for o in objs if o is not None]

    def uiref(s, ref, i):
        sp = s.aspec[ref].get(i)
        return None if sp is None else AS(ref, sp)

    def look(s, ref, i):
        if ref == 'node':
            return s.getn(i)
        if ref == 'mat':
            return s.mats.get(i)
        if ref == 'spaz':
            return s.spaz.get(i)
        if ref == 'dep':
            return s.deps.get(i)
        if ref in s.assets:
            return s.assets[ref].get(i)
        return None

    def h19(s, a, aa, b, bb):
        if s.ffwd:
            s.cq.append((a, aa, b, bb))
            return
        src = s.getn(a)
        dst = s.getn(b)
        if src is None or dst is None:
            return
        try:
            sn = NT[s.types[a]][1][aa]
            dn = NT[s.types[b]][1][bb]
            if isinstance(dst, Ovl):
                if not isinstance(src, Ovl):
                    dst.link(dn, src, sn)
            elif not isinstance(src, Ovl):
                with s.v.context:
                    src.connectattr(sn, dst, dn)
        except Exception as e:
            s.err(f'connect {a}.{aa} -> {b}.{bb}', e)
            return
        s.ok += 1

    def h66(s, h, times, vals):
        sc, ty, cid, gn, ga, ci, co, tn, ta, off, loop, _ = h
        if sc not in (s.S, s.SS):
            s.skip.add(cid)
            return
        if sc != s.S:
            gn = next((i for i, v in s.types.items() if NT[v][0] == 'globals'), None)
            if gn is None:
                return
        g = s.getn(gn)
        t = s.getn(tn)
        if g is None or t is None:
            if gn not in s.skip and tn not in s.skip:
                s.err('animcurve target missing')
            return
        with s.v.context:
            c = newnode(
                'animcurve',
                attrs={
                    'times': list(times),
                    'offset': off + s.shift if sc == s.S else int(round(time() * 1000.0)),
                    'values': list(vals),
                    'loop': bool(loop),
                },
            )
            s.nodes[cid] = c
            s.types[cid] = ty
            gname = NT[s.types[gn]][1][ga]
            cin = NT[ty][1][ci]
            cout = NT[ty][1][co]
            tname = NT[s.types[tn]][1][ta]
            if not isinstance(g, Ovl):
                g.connectattr(gname, c, cin)
            if isinstance(t, Ovl):
                t.link(tname, c, cout)
            else:
                c.connectattr(cout, t, tname)
        s.ok += 1

    def h8(s, sc, i):
        if sc == s.S:
            with s.v.context:
                s.mats[i] = Material()

    def h9(s, i):
        s.mats.pop(i, None)

    def h10(s, mid, blob):
        m = s.mats.get(mid)
        if m is None:

            return
        cond, acts = dcomp(blob, s.mats.get)
        if not acts:
            return
        with s.v.context:
            acts = acts[0] if len(acts) == 1 else tuple(acts)
            if cond is None:
                m.add_actions(actions=acts)
            else:
                m.add_actions(actions=acts, conditions=cond)
        s.ok += 1

    def busy(s, n, up):
        if up < UPMIN:
            return True
        try:
            with s.v.context:
                if n.dead:
                    return True
                hn = n.hold_node
                if hn is not None and hn.exists():
                    return True
        except Exception:
            pass
        return False

    def h49(s, blend, blob):
        for nid, bodies in dcorr(blob):
            if nid in s.skip or nid not in s.types:
                continue
            if s.ffwd:
                s.fc[nid] = bodies
            else:
                s.corr(nid, bodies, False)

    def corr(s, nid, bodies, force):
        ty = NT[s.types[nid]][0]
        if ty == 'spaz':
            t = bodies.get(TORSO)
            if t is None:
                return
            n = s.getn(nid)
            if n is None:
                return
            (x, y, z), (w, qx, qy, qz), lv = t[0], t[1], t[2]
            up = 1.0 - 2.0 * (qx * qx + qz * qz)
            yaw = degrees(atan2(2 * (w * qy + qx * qz),
                                1 - 2 * (qy * qy + qx * qx)))
            s.yaw[nid] = yaw
            if not force and nid in s.placed:
                try:
                    with s.v.context:
                        c = n.torso_position
                    e2 = (c[0] - x) ** 2 + (c[1] - y) ** 2 + (c[2] - z) ** 2
                except Exception:
                    return
                d = sqrt(e2)
                s.dn += 1
                s.dsum += d
                if d > s.dmax:
                    s.dmax = d
                if e2 <= NEAR ** 2:
                    return
                if e2 <= FAR ** 2 and s.busy(n, up):
                    return
            lead = 0.0 if force else LEAD
            with s.v.context:
                n.handlemessage(
                    'stand',
                    x + lv[0] * lead,
                    y - STAND + DROP,
                    z + lv[2] * lead,
                    yaw,
                )
            s.placed.add(nid)
            s.resyncs += 1
            s.ok += 1
        elif ty in ('prop', 'bomb', 'flag'):
            b0 = bodies.get(0)
            if b0 is None:
                return
            n = s.getn(nid)
            if n is None:
                return
            with s.v.context:
                n.position = tuple(b0[0])
                if ty != 'flag':
                    n.velocity = tuple(b0[2])
            s.ok += 1

    def h20(s, i, blob):
        if i in s.skip:
            return
        n = s.getn(i)
        if n is None:
            return
        name, args, ex = dmsg(blob)
        with s.v.context:
            n.handlemessage(name, *args)
        s.ok += 1

    def h61(s, sc, i, js):
        if sc == s.S:
            with s.v.context:
                s.spaz[i] = SpazDef(js)

    def h62(s, i):
        s.spaz.pop(i, None)

    def h69(s, sc, i, js):
        if sc in (s.S, s.SS):
            s.deps[i] = js

    def h70(s, i):
        s.deps.pop(i, None)

    def hnamed(s, kind):
        def f(sc, i, name):
            if sc not in (s.S, s.SS):
                return
            if kind in s.aspec:
                s.aspec[kind][i] = ('n', name)
            with s.v.context:
                try:
                    s.assets[kind][i] = NMG[kind](name)
                except Exception as e:
                    s.err(f'load {kind} {name}', e)

        return f

    def hdrop(s, kind):
        def f(i):
            s.assets[kind].pop(i, None)
            if kind in s.aspec:
                s.aspec[kind].pop(i, None)

        return f

    def h55(s, index, total, apv):
        if index == 0:
            s.pkgs = []
        s.pkgs.append(apv)

    def hidx(s, kind):
        def f(sc, i, pkg, idx):
            if sc not in (s.S, s.SS):
                return
            try:
                apv = int(s.pkgs[pkg])
                key = (apv, kind)
                if key not in s.paths:
                    s.paths[key] = get_asset_package_bucket_paths(
                        apv, PKK[kind]
                    )
                name = s.paths[key][idx]
                if kind in s.aspec:
                    s.aspec[kind][i] = ('p', apv, name)
                with s.v.context:
                    s.assets[kind][i] = APG[kind](apv, name)
            except Exception as e:
                s.err(f'load {kind}[{pkg}:{idx}]', e)

        return f

    FOV = 40.0
    ASP = 528.0 / 333.0

    def camera(s, b):
        if b is None or len(b) != 6:
            b = (-6.0, -3.0, -6.0, 6.0, 10.0, 6.0)
        s.cam = tuple(b)
        cx = (b[0] + b[3]) / 2
        cy = (b[1] + b[4]) / 2
        cz = (b[2] + b[5]) / 2
        span = max(b[3] - b[0], b[5] - b[2], 6.0)
        s.auto = ((cx, cy + span * 0.8, cz + span * 1.1), (cx, cy * 0.4, cz))
        if not s.man:
            s.put(*s.auto)

    def put(s, pos, tgt):
        try:
            s.v.set_camera(
                position=tuple(pos),
                target=tuple(tgt),
                field_of_view=s.FOV,
                near_clip=0.5,
                far_clip=400.0,
                min_horizontal_field_of_view=20.0,
            )
        except Exception as e:
            s.err('set_camera', e)

    def cstart(s):
        if s.man or s.auto is None:
            return
        s.man = True
        s.cp, s.ct = list(s.auto[0]), list(s.auto[1])
        s.gp, s.gt = list(s.cp), list(s.ct)
        s.ctimer = AppTimer(1 / 60, s.cstep, repeat=True)

    def camsave(s):
        if not s.man or s.cp is None:
            return None
        return {
            'cp': list(s.cp), 'ct': list(s.ct),
            'gp': list(s.gp), 'gt': list(s.gt),
            'follow': s.follow,
            'fpos': tuple(s.fpos) if s.fpos is not None else None,
        }

    def camrestore(s, st):
        if not st:
            return
        s.man = True
        s.cp, s.ct = list(st['cp']), list(st['ct'])
        s.gp, s.gt = list(st['gp']), list(st['gt'])
        i, fo = st['follow'], st['fpos']
        if i is not None:
            c = None
            n = s.nodes.get(i)
            try:
                with s.v.context:
                    if n is not None and not isinstance(n, Ovl) and n.exists():
                        c = tuple(n.position_center)
            except Exception:
                c = None
            if c is None or fo is None:
                St.note = ''
                notice('Stopped following (spaz not there).')
            else:
                dl = [c[k] - fo[k] for k in range(3)]
                for v in (s.cp, s.ct, s.gp, s.gt):
                    for k in range(3):
                        v[k] += dl[k]
                s.follow = i
                s.fpos = c
        s.ctimer = AppTimer(1 / 60, s.cstep, repeat=True)
        s.put(s.cp, s.ct)

    LONG = 0.5

    on_long = None

    def hold_check(s):
        pr = s.pr
        if not pr or pr['drag'] or pr['lp']:
            return
        if monotonic() - pr['t'] <= s.LONG:
            return
        pr['lp'] = True
        try:
            s.long_press(pr)
        except Exception as e:
            s.err('long_press', e)
        cb = s.on_long
        if cb is not None:
            try:
                cb()
            except Exception as e:
                s.err('on_long', e)

    def cstep(s):
        if not s.man:
            return
        s.hold_check()
        try:
            s.padstep()
            s.fstep()
        except Exception as e:
            s.err('cam move', e)
        k = 0.18
        moved = False
        for cur, goal in ((s.cp, s.gp), (s.ct, s.gt)):
            for i in range(3):
                d = goal[i] - cur[i]
                if abs(d) > 1e-4:
                    cur[i] += d * k
                    moved = True
        if moved:
            s.put(s.cp, s.ct)

    @staticmethod
    def _n(v):
        l = sqrt(v[0] * v[0] + v[1] * v[1] + v[2] * v[2]) or 1.0
        return [v[0] / l, v[1] / l, v[2] / l]

    def ray(s, x, y):
        p, t = s.cp, s.ct
        f = s._n([t[0] - p[0], t[1] - p[1], t[2] - p[2]])
        r = s._n([-f[2], 0.0, f[0]])
        u = [r[1] * f[2] - r[2] * f[1], r[2] * f[0] - r[0] * f[2],
             r[0] * f[1] - r[1] * f[0]]
        th = tan(radians(s.FOV) / 2)
        nx = (x - 0.5) * 2 * th * s.ASP
        ny = (y - 0.5) * 2 * th
        return s._n([f[i] + r[i] * nx + u[i] * ny for i in range(3)])

    def press(s, x, y):
        s.cstart()
        if not s.man:
            return
        d = [s.gt[i] - s.gp[i] for i in range(3)]
        dist = sqrt(sum(c * c for c in d)) or 1.0
        s.pr = {
            'x': x, 'y': y, 't': monotonic(), 'drag': False, 'lp': False,
            'dist': dist,
            'yaw': atan2(d[0], d[2]), 'pitch': asin(max(-1.0, min(1.0, d[1] / dist))),
        }

    def drag(s, x, y):
        pr = s.pr
        if not pr or pr['lp']:
            return
        dx, dy = x - pr['x'], y - pr['y']
        if not pr['drag']:
            if dx * dx + dy * dy < 0.0004:
                return
            pr['drag'] = True
            if s.follow is not None:
                s.unfollow('Stopped following (camera moved).')
        hf = 2 * atan2(tan(radians(s.FOV) / 2) * s.ASP, 1.0)
        vf = radians(s.FOV)
        sg = 1.0 if St.inv else -1.0
        yaw = pr['yaw'] + sg * dx * hf
        pitch = max(-1.4, min(1.4, pr['pitch'] - sg * dy * vf))
        d = pr['dist']
        s.gt = [
            s.gp[0] + d * sin(yaw) * cos(pitch),
            s.gp[1] + d * sin(pitch),
            s.gp[2] + d * cos(yaw) * cos(pitch),
        ]

    def release(s):
        pr, s.pr = s.pr, None
        if not pr or pr['drag'] or pr['lp']:
            return
        now = monotonic()
        lt = s.ltap
        if (lt and now - lt['t'] < 0.45
                and abs(lt['x'] - pr['x']) < 0.06
                and abs(lt['y'] - pr['y']) < 0.06):
            s.ltap = None
            s.jump(pr)
        else:
            s.ltap = {'t': now, 'x': pr['x'], 'y': pr['y']}

    def jump(s, pr):
        d = s.ray(pr['x'], pr['y'])
        p = s.cp
        gy = s.ct[1]
        if d[1] < -1e-3 and p[1] > gy:
            k = (gy - p[1]) / d[1]
        else:
            k = sqrt(sum((s.ct[i] - p[i]) ** 2 for i in range(3)))
        b = s.cam or (-6.0, -3.0, -6.0, 6.0, 10.0, 6.0)
        c = ((b[0] + b[3]) / 2, (b[1] + b[4]) / 2, (b[2] + b[5]) / 2)
        span = max(b[3] - b[0], b[5] - b[2], 6.0)
        dc = sqrt(sum((p[i] - c[i]) ** 2 for i in range(3)))
        f = min(1.0, max(0.05, dc / (span * 1.36)))
        mv = [d[i] * k * 0.175 * f for i in range(3)]
        s.gp = [s.gp[i] + mv[i] for i in range(3)]
        s.gt = [s.gt[i] + mv[i] for i in range(3)]
        if s.follow is not None:
            s.unfollow('Stopped following (jumped).')

    def padstep(s):
        v = s.padv
        if not v or v[0] * v[0] + v[1] * v[1] < 1e-4:
            return
        f = s._n([s.gt[i] - s.gp[i] for i in range(3)])
        r = s._n([-f[2], 0.0, f[0]])
        b = s.cam or (-6.0, -3.0, -6.0, 6.0, 10.0, 6.0)
        span = max(b[3] - b[0], b[5] - b[2], 6.0)
        k = max(6.0, span * 0.7) / 60.0
        mv = [(f[i] * v[1] + r[i] * v[0]) * k for i in range(3)]
        lo = (b[0] - span * 2, b[1] - span * 0.5, b[2] - span * 2)
        hi = (b[3] + span * 2, b[4] + span * 3, b[5] + span * 2)
        new = [min(max(s.gp[i] + mv[i], lo[i]), hi[i]) for i in range(3)]
        if s.follow is not None:
            dn = [new[i] - s.gt[i] for i in range(3)]
            dl = sqrt(dn[0] * dn[0] + dn[1] * dn[1] + dn[2] * dn[2])
            if dl < 1.5:
                if dl < 1e-6:
                    return
                new = [s.gt[i] + dn[i] / dl * 1.5 for i in range(3)]
            s.gp = new
            return
        got = [new[i] - s.gp[i] for i in range(3)]
        s.gp = new
        s.gt = [s.gt[i] + got[i] for i in range(3)]

    PICK_MIN = 2.5
    PICK_SLOPE = 0.15

    def spaz_at(s, x, y):
        d = s.ray(x, y)
        p = s.cp
        best, bo = None, 1e9
        with s.v.context:
            for i, n in list(s.nodes.items()):
                ty = s.types.get(i)
                if ty is None or NT[ty][0] != 'spaz' or isinstance(n, Ovl):
                    continue
                try:
                    if not n.exists():
                        continue
                    c = n.position_center
                except Exception:
                    continue
                for dy in (0.45, 0.0, -0.4):
                    v = (c[0] - p[0], c[1] + dy - p[1], c[2] - p[2])
                    t = v[0] * d[0] + v[1] * d[1] + v[2] * d[2]
                    if t <= 0.0:
                        continue
                    o = [v[j] - d[j] * t for j in range(3)]
                    off = sqrt(o[0] * o[0] + o[1] * o[1] + o[2] * o[2])
                    if off < max(s.PICK_MIN, s.PICK_SLOPE * t) and off < bo:
                        best, bo = i, off
        return best

    def long_press(s, pr):
        i = s.spaz_at(pr['x'], pr['y'])
        if i is None:
            if s.follow is not None:
                s.unfollow('Stopped following.')
            return
        s.start_follow(i)

    def start_follow(s, i):
        n = s.nodes.get(i)
        name = ''
        with s.v.context:
            c = tuple(n.position_center)
            try:
                name = str(n.name or '')
            except Exception:
                pass
        d = s._n([s.gt[k] - s.gp[k] for k in range(3)])
        dist = max(1.5, sqrt(sum((c[k] - s.gp[k]) ** 2 for k in range(3))))
        s.gt = list(c)
        s.gp = [c[k] - d[k] * dist for k in range(3)]
        s.follow = i
        s.fpos = c
        s.flash(i)
        try:
            _commonassets.audio.gun_cocking.get().play()
        except Exception:
            try:
                getsound('gunCocking').play()
            except Exception:
                pass
        St.note = f'Now following {name or "that spaz"}'
        notice(St.note)

    def unfollow(s, msg=''):
        s.follow = s.fpos = None
        if St.note.startswith('Now following'):
            St.note = ''
        notice(msg or 'Stopped following.')

    def fstep(s):
        i = s.follow
        if i is None:
            return
        try:
            n = s.nodes.get(i)
            with s.v.context:
                if n is None or isinstance(n, Ovl) or not n.exists():
                    raise ValueError('gone')
                c = tuple(n.position_center)
        except Exception:
            s.unfollow('Lost the spaz.')
            return
        f = s.fpos
        dl = [c[k] - f[k] for k in range(3)]
        s.gp = [s.gp[k] + dl[k] for k in range(3)]
        s.gt = [s.gt[k] + dl[k] for k in range(3)]
        s.fpos = c

    def flash(s, i):
        n = s.nodes.get(i)
        if n is None or i in s.flashed:
            return
        try:
            with s.v.context:
                orig = (tuple(n.color), tuple(n.highlight),
                        n.use_spaz_def_color, n.use_spaz_def_highlight)
        except Exception as e:
            s.err('flash read', e)
            return
        s.flashed.add(i)

        def put(on, last=False):
            nn = s.nodes.get(i)
            try:
                if nn is not None and nn.exists():
                    with s.v.context:
                        if on:
                            nn.use_spaz_def_color = False
                            nn.use_spaz_def_highlight = False
                            nn.color = (2.0, 2.0, 2.0)
                            nn.highlight = (2.0, 2.0, 2.0)
                        else:
                            nn.use_spaz_def_color = orig[2]
                            nn.use_spaz_def_highlight = orig[3]
                            nn.color = orig[0]
                            nn.highlight = orig[1]
            except Exception as e:
                s.err('flash', e)
            if last:
                s.flashed.discard(i)

        for j in range(4):
            apptimer(0.12 * (2 * j), lambda: put(True))
            apptimer(0.12 * (2 * j + 1), lambda l=(j == 3): put(False, l))


class Widget:
    canvas = None

    def __init__(self):
        self.transitioning_out = False
        self.fx = []

    def fimg(self, **kw):
        w = imagewidget(parent=self.root if self.canvas is None else self.canvas, **kw)
        self.fx.append([w, 'i', kw.get('opacity', 1.0)])
        return w

    def ftxt(self, **kw):
        w = textwidget(parent=self.root if self.canvas is None else self.canvas, **kw)
        self.fx.append([w, 't', kw.get('color', (1.0, 1.0, 1.0, 1.0))])
        return w

    def fbtn(self, **kw):
        w = buttonwidget(parent=self.root if self.canvas is None else self.canvas, **kw)
        self.fx.append([w, 'b', kw.get('textcolor', (1.0, 1.0, 1.0, 1.0)),
                        kw.get('opacity', 1.0)])
        return w

    def rebase(self, w, color):
        for e in self.fx:
            if e[0] is w:
                e[2] = color

    def fade(self, f):
        for e in self.fx:
            w, k, b = e[0], e[1], e[2]
            if not w.exists():
                continue
            if k == 'i':
                imagewidget(edit=w, opacity=b * f)
            elif k == 'b':
                a = b[3] if len(b) > 3 else 1.0
                buttonwidget(edit=w, opacity=(e[3] if len(e) > 3 else 1.0) * f,
                             textcolor=(b[0], b[1], b[2], a * f))
            else:
                a = b[3] if len(b) > 3 else 1.0
                textwidget(edit=w, color=(b[0], b[1], b[2], a * f))

    def __bool__(self):
        return self.root.exists() and (not getattr(self.parent, 'transitioning_out', False))

    def exists(self):
        return bool(self)

    @staticmethod
    def lerp(a, b, t):
        return a + (b - a) * t

    @staticmethod
    def ease_out(t):
        return 1 - (1 - t) ** 3


class Dropdown(Widget):

    def __init__(
        self,
        parent: bui.Widget,
        choices: list[str],
        selected_index: int = 0,
        position: tuple[float, float] = (0, 0),
        size: tuple[float, float] = (300, 40),
        color: tuple[float, float, float] = (1.0, 1.0, 1.0),
        textcolor: tuple[float, float, float] = (0.1, 0.1, 0.1),
        accent_color: tuple[float, float, float] = (0.0, 0.47, 0.84),
        on_value_change: 'Callable[[int, str], None] | None' = None,
        max_h: float = 240.0
    ):
        super().__init__()
        self.parent = parent
        self.choices = choices or ['']
        self.selected_index = max(0, min(selected_index, len(self.choices) - 1))
        self.position = position
        self.size = size
        self.color = color
        self.textcolor = textcolor
        self.accent_color = accent_color
        self.on_value_change = on_value_change

        self.is_open = False
        self.anim_t = 0.0
        self.anim_timer = None
        self.flyout = None
        self.max_h = max_h
        self.menu_h = 0.0

        self.border_col = (0.65, 0.65, 0.65)
        self.border_thick = 1.2
        self.item_h = max(28.0, size[1] * 0.9)
        self.total_menu_h = self.item_h * len(self.choices)

        self.root = bui.containerwidget(
            parent=parent,
            size=size,
            background=False,
            position=position
        )
        self.header_border = bui.imagewidget(
            parent=self.root,
            texture=bui.gettexture('white'),
            size=size,
            position=(0, 0),
            color=self.border_col
        )
        self.header_bg = bui.imagewidget(
            parent=self.root,
            texture=bui.gettexture('white'),
            size=(size[0] - self.border_thick * 2, size[1] - self.border_thick * 2),
            position=(self.border_thick, self.border_thick),
            color=self.color
        )
        self.header_accent_line = bui.imagewidget(
            parent=self.root,
            texture=bui.gettexture('white'),
            size=(size[0], 2.0),
            position=(0, 0),
            color=self.border_col
        )
        self.header_label = bui.textwidget(
            parent=self.root,
            position=(14, 0),
            size=(size[0] - 50, size[1]),
            text=self.choices[self.selected_index],
            literal=True,
            v_align='center',
            h_align='left',
            color=self.textcolor,
            maxwidth=size[0] - 50
        )
        self.header_arrow = bui.textwidget(
            parent=self.root,
            position=(size[0] - 32, 0),
            size=(24, size[1]),
            text=bui.SpecialChar.DOWN_ARROW.value,
            color=(0.3, 0.3, 0.3),
            scale=0.75,
            v_align='center',
            h_align='center'
        )
        self.header_btn = bui.buttonwidget(
            parent=self.root,
            texture=bui.gettexture('empty'),
            enable_sound=False,
            label='',
            size=size,
            position=(0, 0),
            on_activate_call=self.toggle
        )

        self.item_bgs = []
        self.item_bars = []
        self.item_texts = []
        self.item_btns = []

        self.life_timer = bui.AppTimer(
            0.01, lambda: (
                not self and self.delete(hard=False)
            ), repeat=True
        )

    @staticmethod
    def lerp_col(a, b, t):
        return tuple(Widget.lerp(a[i], b[i], t) for i in range(3))

    def build_flyout(self):
        self.kill_flyout()

        pad = 4.0
        width = self.size[0]
        inner = width - 12.0
        view = min(self.total_menu_h, self.max_h)
        self.menu_h = view + pad * 2

        self.flyout = bui.containerwidget(
            parent=self.parent,
            size=(width, self.menu_h),
            position=(self.position[0], self.position[1] - self.menu_h),
            background=False
        )
        self.menu_border = bui.imagewidget(
            parent=self.flyout,
            texture=bui.gettexture('white'),
            size=(width, 0),
            position=(0, self.menu_h),
            color=self.border_col,
            opacity=0.0
        )
        self.menu_bg = bui.imagewidget(
            parent=self.flyout,
            texture=bui.gettexture('white'),
            size=(width - self.border_thick * 2, 0),
            position=(self.border_thick, self.menu_h),
            color=self.color,
            opacity=0.0
        )
        scroll = bui.scrollwidget(
            parent=self.flyout,
            position=(-6.0, pad - 7.0),
            size=(width + 4.0, view + 14.0),
            border_opacity=0.0,
            highlight=False,
            color=self.accent_color,
            simple_culling_v=4.0
        )
        menu = bui.containerwidget(
            parent=scroll,
            size=(inner, self.total_menu_h),
            background=False
        )

        self.item_bgs = []
        self.item_bars = []
        self.item_texts = []
        self.item_btns = []

        for i, text in enumerate(self.choices):
            item_y = self.total_menu_h - (i + 1) * self.item_h
            tint = bui.imagewidget(
                parent=menu,
                texture=bui.gettexture('white'),
                size=(inner - self.border_thick, self.item_h),
                position=(self.border_thick, item_y),
                color=(0.88, 0.88, 0.88),
                opacity=0.0
            )
            self.item_bgs.append(tint)
            bar = bui.imagewidget(
                parent=menu,
                texture=bui.gettexture('white'),
                size=(3.5, self.item_h * 0.55),
                position=(self.border_thick + 2, item_y + self.item_h * 0.225),
                color=self.accent_color,
                opacity=0.0
            )
            self.item_bars.append(bar)
            txt = bui.textwidget(
                parent=menu,
                position=(16, item_y),
                size=(inner - 24, self.item_h),
                text=text,
                literal=True,
                v_align='center',
                h_align='left',
                color=(*self.textcolor, 0.0),
                maxwidth=inner - 24
            )
            self.item_texts.append(txt)
            btn = bui.buttonwidget(
                parent=menu,
                texture=bui.gettexture('empty'),
                enable_sound=False,
                label='',
                size=(inner, self.item_h),
                position=(0, item_y),
                on_activate_call=bui.CallPartial(self.select, i)
            )
            self.item_btns.append(btn)

        bui.containerwidget(
            edit=menu, visible_child=self.item_btns[self.selected_index])

    def kill_flyout(self):
        if self.flyout and self.flyout.exists():
            self.flyout.delete()
        self.flyout = None
        self.item_bgs = []
        self.item_bars = []
        self.item_texts = []
        self.item_btns = []

    def toggle(self):
        bui.getsound('deek').play()
        self.is_open = not self.is_open
        if self.is_open and (self.flyout is None or not self.flyout.exists()):
            self.build_flyout()

        self.anim_start = self.anim_t
        self.anim_end = 1.0 if self.is_open else 0.0
        self.anim_fire()

    def select(self, index: int):
        if not self.is_open or self.transitioning_out:
            return
        bui.getsound('deek').play()
        self.selected_index = index
        bui.textwidget(self.header_label, text=self.choices[index])
        if self.on_value_change:
            self.on_value_change(index, self.choices[index])
        self.toggle()

    def anim_fire(self):
        self.anim_duration = 10
        self.anim_indx = 0
        self.anim_timer = bui.AppTimer(
            1 / 60, self.anim_step, repeat=True
        )

    def anim_step(self):
        if not self:
            return
        self.anim_indx += 1
        if self.anim_indx > self.anim_duration:
            self.anim_timer = None
            self.anim_t = self.anim_end
            self.anim_apply()
            if not self.is_open:
                self.kill_flyout()
            return

        t = self.anim_indx / self.anim_duration
        eased_t = self.ease_out(t)
        self.anim_t = self.lerp(self.anim_start, self.anim_end, eased_t)
        self.anim_apply()

    def anim_apply(self):
        accent_col = self.lerp_col(self.border_col, self.accent_color, self.anim_t)
        bui.imagewidget(self.header_accent_line, color=accent_col)

        if not self.flyout or not self.flyout.exists():
            return

        curr_h = self.menu_h * self.anim_t
        bg_y = self.menu_h - curr_h

        bui.imagewidget(
            self.menu_border,
            size=(self.size[0], curr_h),
            position=(0, bg_y),
            opacity=self.anim_t
        )
        bui.imagewidget(
            self.menu_bg,
            size=(self.size[0] - self.border_thick * 2, max(0.0, curr_h - self.border_thick)),
            position=(self.border_thick, bg_y),
            opacity=self.anim_t
        )

        alpha = self.anim_t * self.anim_t
        for i in range(len(self.item_texts)):
            picked = i == self.selected_index
            bui.textwidget(self.item_texts[i], color=(*self.textcolor, alpha))
            bui.imagewidget(self.item_bgs[i], opacity=alpha * 0.45 if picked else 0.0)
            bui.imagewidget(self.item_bars[i], opacity=alpha if picked else 0.0)

    def delete(self, hard=True):
        self.anim_timer = None
        self.life_timer = None
        if not hard:
            return
        self.kill_flyout()
        self.root.delete()


class ActPicker(Dropdown):

    def __init__(self, parent, choices, room, **kw):
        super().__init__(parent, choices, max_h=room, **kw)
        self.life_timer = bui.AppTimer(1 / 30, self.watch, repeat=True)

    def set(self, choices, index):
        self.shut_menu()
        self.choices = choices
        self.selected_index = index
        self.total_menu_h = self.item_h * len(choices)
        bui.textwidget(edit=self.header_label, text=choices[index])

    def kill_flyout(self):
        if (self.flyout and self.flyout.exists()
                and self.parent.get_selected_child() == self.flyout):
            bui.containerwidget(edit=self.parent, selected_child=self.root)
        super().kill_flyout()

    def shut_menu(self):
        self.is_open = False
        self.anim_timer = None
        self.anim_t = 0.0
        self.kill_flyout()
        self.anim_apply()

    def watch(self):
        if not self:
            self.delete(hard=False)
        elif self.is_open and self.parent.get_selected_child() not in (
            self.root, self.flyout
        ):
            self.toggle()

    def fade(self, f):
        if self.transitioning_out:
            self.shut_menu()
        for w in (self.header_border, self.header_bg, self.header_accent_line):
            bui.imagewidget(edit=w, opacity=f)
        bui.textwidget(edit=self.header_label, color=(*self.textcolor, f))
        bui.textwidget(edit=self.header_arrow, color=(0.3, 0.3, 0.3, f))


LASTREP = '__lastReplay.brp'
NOREP = 'No replays found'


def replist():
    d = get_replays_dir()
    found = []
    try:
        for n in listdir(d):
            if n.lower().endswith('.brp'):
                try:
                    found.append((n != LASTREP, -getmtime(join(d, n)), n))
                except OSError:
                    pass
    except OSError:
        exception('replist')
    return [x[2] for x in sorted(found)]


class RepPicker(ActPicker):

    def __init__(self, parent, room, **kw):
        super().__init__(parent, replist() or [NOREP], room, **kw)

    def toggle(self):
        if not self.is_open:
            cur = self.choices[self.selected_index]
            names = replist() or [NOREP]
            self.set(names, names.index(cur) if cur in names else 0)
        super().toggle()


class TextBox(Widget):

    def __init__(self, parent, text='', hint='Write Something...', position=(0, 0), size=(300, 40), scale=1.0, clearable=True):
        super().__init__()
        self.parent = parent
        self.text = text
        self.hint = hint
        self.size = size
        self.scale = scale
        self.fv = 1.0
        self.focused = False
        self.blink_state = False
        self.border_thick = 1.2
        self.pad_left = 14.0
        clear_sz = size[1] - 12.0
        clear_x = size[0] - clear_sz - 6.0
        clear_y = 6.0
        self.max_text_w = clear_x - self.pad_left - \
            8.0 if clearable else size[0] - self.pad_left * 2
        self.text_x = self.pad_left + (self.scale - 1.0) * \
            (self.max_text_w / 2.0) if self.scale != 1.0 else self.pad_left
        self.cursor_h = size[1] * 0.52
        self.cursor_y = (size[1] - self.cursor_h) / 2.0
        self.root = containerwidget(parent=parent, size=size, background=False, position=position)
        self.border = imagewidget(parent=self.root, texture=gettexture(
            'white'), size=size, position=(0, 0), color=(0.0, 0.0, 0.0))
        self.bg = imagewidget(parent=self.root, texture=gettexture('white'), size=(
            size[0] - self.border_thick * 2.0, size[1] - self.border_thick * 2.0), position=(self.border_thick, self.border_thick), color=(1.0, 1.0, 1.0))
        self.button = buttonwidget(parent=self.root, texture=gettexture('empty'), enable_sound=False,
                                   label='', size=size, position=(0, 0), on_activate_call=self.press, on_select_call=self.focus)
        self.engine = textwidget(parent=self.root, size=(
            0, 0), position=(-999, -999), text=self.text, editable=True)
        self.hint_widget = textwidget(parent=self.root, position=(self.text_x, 0), size=(
            self.max_text_w, size[1]), text=self.hint, v_align='center', h_align='left', scale=self.scale, color=(0.55, 0.55, 0.55, 0.5), maxwidth=self.max_text_w)
        self.label_widget = textwidget(parent=self.root, position=(self.text_x, 0), size=(
            self.max_text_w, size[1]), text=self.text, v_align='center', h_align='left', scale=self.scale, color=(0.1, 0.1, 0.1, 1.0), maxwidth=self.max_text_w)
        self.blinker = imagewidget(parent=self.root, texture=gettexture('white'), size=(
            1.8, self.cursor_h), position=(self.pad_left, self.cursor_y), color=(0.1, 0.1, 0.1), opacity=0.0)
        self.clear_btn = None if not clearable else buttonwidget(parent=self.root, texture=gettexture('white'), enable_sound=False, size=(clear_sz, clear_sz), position=(
            clear_x, clear_y), color=(0.88, 0.88, 0.88), textcolor=(0.45, 0.45, 0.45, 1.0), label=SpecialChar.CLOSE.value, on_activate_call=self.clear)
        self.blink_timer = None
        self.update_blinker_pos()
        self.paint()
        self.poll_timer = AppTimer(1 / 60, self.poll, repeat=True)

    def paint(self):
        f = self.fv
        imagewidget(edit=self.border, opacity=f)
        imagewidget(edit=self.bg, opacity=f)
        ha = 0.0 if (self.focused or self.text) else 0.5
        textwidget(edit=self.hint_widget, color=(0.55, 0.55, 0.55, ha * f))
        textwidget(edit=self.label_widget, color=(0.1, 0.1, 0.1, f))
        imagewidget(edit=self.blinker, opacity=(1.0 if self.blink_state else 0.0) * f)
        if self.clear_btn is not None:
            buttonwidget(edit=self.clear_btn, opacity=f, textcolor=(0.45, 0.45, 0.45, f))

    def fade(self, f):
        self.fv = f
        if self.root.exists():
            self.paint()

    def focus(self):
        if self.focused:
            return
        self.focused = True
        self.update_blinker_pos()
        self.reset_blink()

    def unfocus(self):
        if not self.focused:
            return
        self.focused = False
        self.stop_blink()

    def press(self):
        getsound('deek').play()
        self.engine.activate()
        self.focus()

    def clear(self):
        getsound('deek').play()
        self.text = ''
        textwidget(edit=self.engine, text='')
        textwidget(edit=self.label_widget, text='')
        self.update_blinker_pos()
        if self.focused:
            self.reset_blink()
        else:
            self.stop_blink()

    def value(self):
        return textwidget(query=self.engine) if self.root.exists() else self.text

    def update_blinker_pos(self):
        text_w = sw(self.text) * self.scale if self.text else 0.0
        max_visual_w = self.max_text_w * self.scale
        cx = min(self.pad_left + text_w + 1.5, self.pad_left + max_visual_w)
        imagewidget(edit=self.blinker, position=(cx, self.cursor_y))

    def reset_blink(self):
        self.blink_state = True
        self.paint()
        self.blink_timer = AppTimer(0.45, self.toggle_blink, repeat=True)

    def stop_blink(self):
        self.blink_timer = None
        self.blink_state = False
        if self.root.exists():
            self.paint()

    def toggle_blink(self):
        if not self.root.exists() or self.transitioning_out or not self.focused:
            self.stop_blink()
            return
        self.blink_state = not self.blink_state
        self.paint()

    def poll(self):
        if not self.root.exists() or self.transitioning_out:
            self.poll_timer = None
            self.blink_timer = None
            return
        if self.focused and self.parent.get_selected_child() != self.root:
            self.unfocus()
        current = textwidget(query=self.engine)
        if current != self.text:
            self.text = current
            textwidget(edit=self.label_widget, text=self.text)
            self.update_blinker_pos()
            if self.focused:
                self.reset_blink()
            else:
                self.stop_blink()
            self.paint()

    def delete(self):
        self.poll_timer = None
        self.blink_timer = None
        if self.root.exists():
            self.root.delete()


class Dialog(Widget):
    BMN = 0.85
    BMX = 1.0

    def __init__(self, parent=None, title='Dialog', text='', alab='OK', acall=None, clab='Cancel', ccall=None, color=(0.94, 0.94, 0.94), size=(420, 240), keep=False, rect=None, tscale=1.0, zoom=1.0, onx=None, elab=None, ecall=None, cstay=False):
        pize = size
        margin = 16
        tbh = 36
        bgap = 16
        nb = bool(alab) + bool(clab) + bool(elab)
        bsz = ((pize[0] - margin * 2 - bgap * (nb - 1)) / nb, 32)
        isz = tbh * 0.7
        super().__init__()
        self.parent = parent or get_special_widget('overlay_stack')
        self.size = pize
        self.color = color
        self.keep = keep
        self.onx = onx
        self.root = containerwidget(parent=self.parent, transition='none',
                                    size=pize, scale=zoom, background=False)
        self.bgp = pize
        self.catch = buttonwidget(parent=self.root, texture=gettexture(
            'empty'), enable_sound=False, label='', size=pize, position=(0, 0))
        self.bgwid = imagewidget(parent=self.root, texture=gettexture(
            'white'), size=pize, position=(0, 0), color=self.color, opacity=0.0)
        self.bord = imagewidget(parent=self.root, texture=gettexture('white'), size=(
            pize[0] + 2, pize[1] + 2), position=(-1, -1), color=(0.6, 0.6, 0.6), opacity=0.0)
        self.bfill = imagewidget(parent=self.root, texture=gettexture(
            'white'), size=pize, position=(0, 0), color=self.color, opacity=0.0)
        tby = pize[1] - tbh
        self.tbw = imagewidget(parent=self.root, texture=gettexture('white'), size=(
            pize[0], tbh), position=(0, tby), color=(0.88, 0.88, 0.88), opacity=0.0)
        ihx = margin * 0.5
        ihy = tby + (tbh - isz) / 2
        self.ihd = imagewidget(parent=self.root, texture=gettexture('white'), size=(
            isz, isz), position=(ihx, ihy), color=(0.5, 0.5, 0.5), opacity=0.0)
        esz = isz * 0.16
        ey = ihy + isz * 0.58
        elx = ihx + isz * 0.22
        erx = ihx + isz * 0.62
        self.iel = imagewidget(parent=self.root, texture=gettexture('white'), size=(
            esz, esz), position=(elx, ey), color=self.color, opacity=0.0)
        self.ier = imagewidget(parent=self.root, texture=gettexture('white'), size=(
            esz, esz), position=(erx, ey), color=self.color, opacity=0.0)
        mow = isz * 0.55
        moh = isz * 0.09
        mox = ihx + (isz - mow) / 2
        moy = ihy + isz * 0.2
        self.imw = imagewidget(parent=self.root, texture=gettexture('white'), size=(
            mow, moh), position=(mox, moy), color=self.color, opacity=0.0)
        tx = ihx + isz + 10
        tw = pize[0] - tx - margin - tbh
        self.tcol = (0.1, 0.1, 0.1)
        self.twid = textwidget(parent=self.root, position=(tx, tby + tbh / 2), size=(0, 0), text=title,
                               h_align='left', v_align='center', maxwidth=tw - 8, scale=0.85, color=(*self.tcol, 0.0))
        xsz = tbh * 0.9
        xins = (tbh - xsz) / 2
        self.xtc = (0.1, 0.1, 0.1)
        self.xbtn = buttonwidget(parent=self.root, texture=gettexture('white'), color=(0.88, 0.88, 0.88), textcolor=(*self.xtc, 0.0), enable_sound=False, size=(
            xsz, xsz), position=(pize[0] - xsz - xins, tby + xins), label=SpecialChar.CLOSE.value, on_activate_call=self.dismiss, opacity=0.0)
        btop = tby
        bbot = bsz[1] + margin * 2
        brect = rect or (margin, bbot, pize[0] - margin * 2, btop - bbot)
        self.bcol = (0.15, 0.15, 0.15)
        self.bodyw = textwidget(parent=self.root, position=(brect[0] + brect[2] / 2, brect[1] + brect[3] / 2), size=(
            0, 0), text=text, scale=tscale, h_align='center', v_align='center', maxwidth=brect[2], color=(*self.bcol, 0.0))
        self.margin = margin
        self.bgap = bgap
        self.fval = 0.0
        self.cbtn = self.act = self.ebtn = None
        self.cstay = cstay
        self.mkbtns(alab, acall, clab, ccall, elab, ecall)
        containerwidget(edit=self.root, cancel_button=self.xbtn)
        self.kids = []
        self.life = AppTimer(0.01, lambda: not self and self.delete(), repeat=True)
        self.atimer = None
        self.ain()

    def mkbtns(self, alab, acall, clab, ccall, elab, ecall):
        for b in (self.cbtn, self.act, self.ebtn):
            if b is not None and b.exists():
                b.delete()
        pize = self.size
        margin = self.margin
        bgap = self.bgap
        fv = self.fval
        nb = bool(alab) + bool(clab) + bool(elab)
        bsz = ((pize[0] - margin * 2 - bgap * (max(1, nb) - 1)) / max(1, nb), 32)
        bty = margin
        rip = pize[0] - margin
        self.cbtn = None
        if clab:
            cx = rip - bsz[0]
            self.ctc = (1, 1, 1)
            fx_, fw_ = bfit(cx, bsz[0])
            self.cbtn = buttonwidget(parent=self.root, texture=gettexture('white'), color=(0.45, 0.45, 0.45), textcolor=(
                *self.ctc, fv), enable_sound=False, size=(fw_, bsz[1]), position=(fx_, bty), label=clab, text_scale=0.8, on_activate_call=CallPartial(self.press, ccall, self.cstay), opacity=fv)
            ax = cx - bgap - bsz[0]
        else:
            ax = rip - bsz[0]
        self.atc = (1, 1, 1)
        self.act = None
        if alab:
            fx_, fw_ = bfit(ax, bsz[0])
            self.act = buttonwidget(parent=self.root, texture=gettexture('white'), color=(0.0, 0.0, 0.0), textcolor=(*self.atc, fv), enable_sound=False, size=(
                fw_, bsz[1]), position=(fx_, bty), label=alab, text_scale=0.8, on_activate_call=CallPartial(self.press, acall, self.keep), opacity=fv)
        else:
            ax += bsz[0] + bgap
        self.ebtn = None
        if elab:
            self.etc = (1, 1, 1)
            fx_, fw_ = bfit(ax - bgap - bsz[0], bsz[0])
            self.ebtn = buttonwidget(parent=self.root, texture=gettexture('white'), color=(0.3, 0.3, 0.3), textcolor=(*self.etc, fv), enable_sound=False, size=(
                fw_, bsz[1]), position=(fx_, bty), label=elab, text_scale=0.8, on_activate_call=CallPartial(self.press, ecall, True), opacity=fv)

    def ain(self):
        self.astart = self.BMN
        self.aend = self.BMX
        self.aply(self.astart)
        self.afire()

    def aout(self):
        self.astart = self.BMX
        self.aend = self.BMN
        self.afire()

    def afire(self):
        self.adur = 10
        self.aidx = 0
        self.atimer = AppTimer(1 / 60, self.astep, repeat=True)

    def astep(self):
        if not self.root.exists():
            self.atimer = None
            return
        self.aidx += 1
        if self.aidx > self.adur:
            self.atimer = None
            self.aply(self.aend)
            if self.transitioning_out:
                self.delete()
            return
        t = self.aidx / self.adur
        et = self.ease_out(t)
        value = self.lerp(self.astart, self.aend, et)
        self.aply(value)

    def aply(self, t):
        span = self.BMX - self.BMN
        fade = (t - self.BMN) / span if span else 1.0
        fade = max(0.0, min(1.0, fade))
        self.fval = fade
        bgw = self.bgp[0] * t
        bgh = self.bgp[1] * t
        exx = self.bgp[0] - bgw
        exy = self.bgp[1] - bgh
        imagewidget(self.bgwid, size=(bgw, bgh), position=(exx / 2, exy / 2), opacity=fade)
        imagewidget(self.bord, opacity=fade)
        imagewidget(self.bfill, opacity=fade)
        imagewidget(self.tbw, opacity=fade)
        imagewidget(self.ihd, opacity=fade)
        imagewidget(self.iel, opacity=fade)
        imagewidget(self.ier, opacity=fade)
        imagewidget(self.imw, opacity=fade)
        textwidget(self.twid, color=(*self.tcol, fade))
        textwidget(self.bodyw, color=(*self.bcol, fade))
        buttonwidget(self.xbtn, opacity=fade, textcolor=(*self.xtc, fade))
        if self.cbtn:
            buttonwidget(self.cbtn, opacity=fade, textcolor=(*self.ctc, fade))
        if self.act:
            buttonwidget(self.act, opacity=fade, textcolor=(*self.atc, fade))
        if self.ebtn:
            buttonwidget(self.ebtn, opacity=fade, textcolor=(*self.etc, fade))
        self.fade(fade)
        for k in self.kids:
            k.fade(fade)

    def press(self, callback, stay=False):
        getsound('deek').play()
        if callback:
            callback()
        if not stay:
            self.dismiss()

    def dismiss(self):
        if self.transitioning_out:
            return
        getsound('deek').play()
        self.transitioning_out = True
        for k in self.kids:
            k.transitioning_out = True
        if self.onx:
            self.onx()
        self.aout()

    def delete(self):
        self.atimer = None
        self.life = None
        self.root.delete()


class Trim(Widget):

    HW = 12.0
    HT = 30.0
    CR = 4.0
    FL = 2.0
    MIN = 500.0
    OP = 0.7
    HC = (0.96, 0.96, 0.96)
    HOT = (0.45, 0.78, 1.0)
    GC = (0.2, 0.2, 0.2)
    RAIL = (0.2, 0.2, 0.2)
    BUF = (0.5, 0.5, 0.5)
    SEL = (0.0, 0.27, 0.5)

    def __init__(self, parent, size, position, color):
        super().__init__()
        self.parent = parent
        self.size = size
        self.ox = position[0]
        self.color = color
        self.use = size[0] - 2 * self.HW
        self.T = self.a = self.b = 0.0
        self.val = 0.0
        self.bufv = 0.0
        self.hold = False
        self.act = None
        self.grab = 0.0
        self.tipon = False
        self.root = containerwidget(parent=parent, size=size, background=False, position=position)
        tex = gettexture('white')

        def seg(c, op=self.OP):
            return self.fimg(texture=tex, position=(0, 0), size=(0, 0), color=c, opacity=op)

        self.ld = seg(self.RAIL)
        self.lg = seg(self.BUF)
        self.rd = seg(self.RAIL)
        self.rg = seg(self.BUF)
        self.sel = seg(self.SEL)
        self.fill = seg(color)
        self.top = seg(self.HC)
        self.bot = seg(self.HC)
        self.head = seg((1, 1, 1))
        self.hl = self.mkhandle()
        self.hr = self.mkhandle()
        self.tbg = self.fimg(texture=tex, position=(
            0, 0), size=(0, 0), color=(0, 0, 0), opacity=0.75)
        self.ttx = self.ftxt(position=(0, 0), size=(0, 0), text='', h_align='center',
                             v_align='center', maxwidth=56, scale=0.7, color=(1, 1, 1))
        self.layout()

    def mkhandle(self):
        tex = gettexture('white')
        kw = dict(texture=tex, position=(0, 0), size=(0, 0), opacity=self.OP)
        return [
            self.fimg(color=self.HC, **kw),
            self.fimg(color=self.HC, **kw),
            self.fimg(color=self.HC, **kw),
            self.fimg(color=self.GC, **kw),
        ]

    def tx(self, ms):
        return self.HW + ms / self.T * self.use

    def place(self, h, x0, left, col):
        w, t, r = self.HW, self.HT, self.CR
        e = 1.5
        if left:
            ax, bx, cx = x0 + r, x0 + e, x0
        else:
            ax, bx, cx = x0, x0 + w - r, x0 + w - e
        imagewidget(edit=h[0], position=(ax, 0), size=(w - r, t), color=col)
        imagewidget(edit=h[1], position=(bx, 1), size=(r - e, t - 2), color=col)
        imagewidget(edit=h[2], position=(cx, r), size=(e, t - 2 * r), color=col)
        imagewidget(edit=h[3], position=(x0 + w / 2 - 1, (t - 14) / 2), size=(2, 14))

    def hide(self):
        for w in (self.sel, self.fill, self.top, self.bot, self.head, *self.hl, *self.hr):
            imagewidget(edit=w, size=(0, 0))

    def seg(self, g, d, rg, bx):
        f = self.FL
        h = self.HT - 2 * f
        a, b = rg if rg is not None else (0.0, 0.0)
        m = max(a, min(b, bx))
        for w, x0, x1 in ((g, a, m), (d, m, b)):
            if rg is not None and x1 - x0 > 0.5:
                imagewidget(edit=w, position=(x0, f), size=(x1 - x0, h))
            else:
                imagewidget(edit=w, size=(0, 0))

    def layout(self):
        end = self.HW + self.use
        bx = self.HW + self.use * self.bufv
        if self.T > 0:
            xa, xb = self.tx(self.a), self.tx(self.b)
            left, right = (self.HW, xa - self.HW), (xb + self.HW, end)
        else:
            left, right = (self.HW, end), None
        self.seg(self.lg, self.ld, left, bx)
        self.seg(self.rg, self.rd, right, bx)

    def setrange(self, T, a, b):
        self.T = float(T)
        self.a = float(a)
        self.b = float(b)
        self.redraw()

    def redraw(self):
        self.layout()
        if self.T <= 0:
            self.hide()
            return
        xa, xb = self.tx(self.a), self.tx(self.b)
        f, t = self.FL, self.HT
        imagewidget(edit=self.top, position=(xa, t - f), size=(xb - xa, f))
        imagewidget(edit=self.bot, position=(xa, 0), size=(xb - xa, f))
        self.place(self.hl, xa - self.HW, True, self.HOT if self.act == 'a' else self.HC)
        self.place(self.hr, xb, False, self.HOT if self.act == 'b' else self.HC)
        self.drawval()

    def drawval(self):
        if self.T <= 0:
            return None
        xa, xb = self.tx(self.a), self.tx(self.b)
        px = xa + (xb - xa) * max(0.0, min(1.0, self.val))
        f, t = self.FL, self.HT
        h = t - 2 * f
        if px - xa > 0.5:
            imagewidget(edit=self.fill, position=(xa, f), size=(px - xa, h))
        else:
            imagewidget(edit=self.fill, size=(0, 0))
        if xb - px > 0.5:
            imagewidget(edit=self.sel, position=(px, f), size=(xb - px, h))
        else:
            imagewidget(edit=self.sel, size=(0, 0))
        if self.val > 0.0:
            imagewidget(edit=self.head, position=(px - 1, 3), size=(2, t - 6))
        else:
            imagewidget(edit=self.head, size=(0, 0))
        return px

    def setval(self, value):
        self.val = value
        if not self.hold:
            self.drawval()

    def setpos(self, value):
        self.val = value
        return self.drawval()

    def setbuf(self, value):
        self.bufv = max(0.0, min(1.0, value))
        self.layout()

    def hit(self, px):
        if self.T <= 0:
            return None
        lx = px - self.ox
        xa, xb = self.tx(self.a), self.tx(self.b)
        ca, cb = xa - self.HW / 2, xb + self.HW / 2
        da, db = abs(lx - ca), abs(lx - cb)
        if min(da, db) <= self.HW / 2 + 14:
            if da <= db:
                self.grab = lx - ca
                return 'a'
            self.grab = lx - cb
            return 'b'
        if xa <= lx <= xb:
            return 'seek'
        return None

    def drag(self, mode, px):
        lx = px - self.ox - self.grab
        mn = min(self.MIN, self.T / 2)
        if mode == 'a':
            t = (lx + self.HW / 2 - self.HW) / self.use * self.T
            self.a = max(0.0, min(t, self.b - mn))
            t, cx = self.a, self.tx(self.a) - self.HW / 2
        else:
            t = (lx - self.HW / 2 - self.HW) / self.use * self.T
            self.b = min(self.T, max(t, self.a + mn))
            t, cx = self.b, self.tx(self.b) + self.HW / 2
        self.redraw()
        return t, cx

    def tipat(self, cx, text):
        tw, th = 58, 18
        cy = self.HT + 4 + th / 2
        imagewidget(edit=self.tbg, position=(cx - tw / 2, cy - th / 2), size=(tw, th))
        textwidget(edit=self.ttx, position=(cx, cy), text=text)
        self.tipon = True

    def tipoff(self):
        if self.tipon:
            self.tipon = False
            imagewidget(edit=self.tbg, size=(0, 0))
            textwidget(edit=self.ttx, text='')


BH = 36
WW, HH = 560, 577 + BH
VX, VY, VW, VH = 16, 90, 528, 297 + BH
SY = VY + BH

PAD_D = 84.0
PAD_C = (VX + 18 + PAD_D / 2, SY + 14 + PAD_D / 2)
PAD_TRAVEL = 0.3 * PAD_D


class Strip(Base):

    def __init__(s):
        s.sv = SceneViewer(32, 32)
        s.scrub = None
        s.sx = 0.0

    @property
    def source(s):
        return s.sv.source

    def shutdown(s):
        s.sv.shutdown()

    def wants_presses(s):
        return True

    def handle_press(s, x, y):
        blur()
        s.scrub = trimdown(x)
        s.sx = x

    def handle_drag(s, x, y):
        if s.scrub is not None:
            s.sx = x
            trimmove(s.scrub, x)

    def handle_release(s):
        m, s.scrub = s.scrub, None
        if m is not None:
            trimup(m, s.sx)


class Vwr(Base):
    def __init__(s, clip, a, b, seek=0):
        s.sv = SceneViewer(256, 256)
        s.scrub = None
        s.sx = 0.0
        s.player = Player(s.sv, clip, a, b, seek)
        s.player.on_long = s.ring_long
        s.player.start()

    @property
    def source(s):
        return s.sv.source

    def shutdown(s):
        s.ring_kill()
        s.pad = None
        for w in (s.pad_base, s.pad_thumb):
            try:
                if w is not None and w.exists():
                    w.delete()
            except Exception:
                pass
        s.pad_base = s.pad_thumb = None
        s.player.stop()
        s.sv.shutdown()

    RING = 44.0
    RT = 0.18

    rg = None
    rt = None
    pad = None
    pad_base = None
    pad_thumb = None

    def pad_make(s):
        tex = gettexture('circle')
        s.pad_base = imagewidget(
            parent=St.stage,
            texture=tex,
            position=(PAD_C[0] - PAD_D / 2, PAD_C[1] - PAD_D / 2),
            size=(PAD_D, PAD_D),
            color=(0.5, 0.3, 0.8),
            opacity=0.35,
        )
        s.pad_thumb = imagewidget(
            parent=St.stage,
            texture=tex,
            position=(PAD_C[0] - PAD_D / 4, PAD_C[1] - PAD_D / 4),
            size=(PAD_D / 2, PAD_D / 2),
            color=(0.0, 0.0, 0.0),
            opacity=0.35,
        )

    @staticmethod
    def pad_hit(cx, cy):
        return ((cx - PAD_C[0]) ** 2 + (cy - PAD_C[1]) ** 2) ** 0.5 <= PAD_D / 2 + 4.0

    def pad_set(s, cx, cy):
        sx = (cx - PAD_C[0]) / PAD_TRAVEL
        sy = (cy - PAD_C[1]) / PAD_TRAVEL
        n = (sx * sx + sy * sy) ** 0.5
        if n > 1.0:
            sx, sy = sx / n, sy / n
        s.player.padv = (sx, sy)
        s.pad_draw(sx, sy)

    def pad_draw(s, sx, sy):
        w = s.pad_thumb
        if w is not None and w.exists():
            r = PAD_D / 4
            imagewidget(
                edit=w,
                position=(PAD_C[0] + sx * PAD_TRAVEL - r,
                          PAD_C[1] + sy * PAD_TRAVEL - r),
            )

    def pad_end(s):
        s.pad = None
        s.player.padv = None
        s.pad_draw(0.0, 0.0)

    def pad_show(s, on):
        if not on:
            s.pad_end()
        for w, o in ((s.pad_base, 0.35), (s.pad_thumb, 0.35)):
            try:
                if w is not None and w.exists():
                    imagewidget(edit=w, opacity=o if on else 0.0)
            except Exception:
                pass

    def ring_down(s, x, y):
        c = (VX + min(max(x, 0.0), 1.0) * VW, SY + min(max(y, 0.0), 1.0) * VH)
        r = s.rg
        if r is None:
            s.rg = {'c': list(c), 'g': c, 'a': 0.0, 'd': 1, 'w': None,
                    's': 1.0, 'v': 0.0, 'spring': False}
        else:
            r.update(g=c, d=1, s=1.0, v=0.0, spring=False)
        if s.rt is None:
            s.rt = AppTimer(1 / 60, s.ring_step, repeat=True)

    def ring_move(s, x, y):
        r = s.rg
        if r is not None and r['d'] > 0:
            r['g'] = (VX + min(max(x, 0.0), 1.0) * VW,
                      SY + min(max(y, 0.0), 1.0) * VH)

    def ring_up(s):
        if s.rg is not None:
            s.rg['d'] = -1

    def ring_long(s):
        if s.rg is not None:
            s.rg['spring'] = True
            s.rg['v'] = 0.0

    def ring_kill(s):
        s.rt = None
        r, s.rg = s.rg, None
        w = r and r['w']
        if w is not None and w.exists():
            w.delete()

    def ring_step(s):
        r = s.rg
        if r is None or flashing():
            s.ring_kill()
            return
        r['a'] = min(1.0, max(0.0, r['a'] + r['d'] / 60.0 / s.RT))
        if r['d'] < 0 and r['a'] <= 0.0:
            s.ring_kill()
            return
        c, g = r['c'], r['g']
        c[0] += (g[0] - c[0]) * 0.35
        c[1] += (g[1] - c[1]) * 0.35
        pr = s.player.pr
        if r['spring']:
            r['v'] = (r['v'] + (1.0 - r['s']) * 0.16) * 0.8
            r['s'] += r['v']
        elif r['d'] > 0 and pr and not pr['drag'] and not pr['lp']:
            p = min(1.0, (monotonic() - pr['t']) / s.player.LONG)
            e = p * p * (3.0 - 2.0 * p)
            r['s'] += (1.0 - 0.45 * e - r['s']) * 0.35
        else:
            r['s'] += (1.0 - r['s']) * 0.25
        e = 1.0 - (1.0 - r['a']) ** 3
        sz = s.RING * r['s'] * (1.3 - 0.3 * e)
        pos = (c[0] - sz / 2, c[1] - sz / 2)
        w = r['w']
        if w is not None and w.exists():
            imagewidget(edit=w, position=pos, size=(sz, sz), opacity=0.9 * e)
        elif St.root is not None and St.root.exists():
            r['w'] = imagewidget(
                parent=St.stage,
                texture=gettexture('circleOutline'),
                position=pos,
                size=(sz, sz),
                color=(1.0, 1.0, 1.0),
                opacity=0.9 * e,
            )

    def wants_presses(s):
        return True

    def handle_press(s, x, y):
        blur()
        if flashing():
            return
        cx, cy = VX + x * VW, SY + y * VH
        if St.tops and cx >= LKX - 4 and cy >= TOPY - 4:
            return
        if s.pad_hit(cx, cy):
            s.player.cstart()
            if s.player.man:
                s.pad = True
                s.pad_set(cx, cy)
                return
        try:
            s.ring_down(x, y)
        except Exception:
            exception('ring')
        s.player.press(x, y)

    def handle_drag(s, x, y):
        if s.scrub is not None:
            s.sx = x
            trimmove(s.scrub, x)
            return
        if s.pad:
            s.pad_set(VX + x * VW, SY + y * VH)
            return
        if flashing():
            return
        s.ring_move(x, y)
        s.player.drag(x, y)

    def handle_release(s):
        if s.scrub is not None:
            m, s.scrub = s.scrub, None
            trimup(m, s.sx)
            return
        if s.pad:
            s.pad_end()
            return
        if flashing():
            return
        s.ring_up()
        s.player.release()


def blur():
    if St.dlg is not None and St.root is not None and St.root.exists():
        containerwidget(edit=St.root, selected_child=St.dlg.catch)


def flashing():
    return St.pic is None or not St.pic.exists() or St.over


class St:
    closing = False
    dlg = None
    root = None
    stage = None
    token = 0
    status = None
    timer = None
    vid = None
    clip = None
    player = None
    pic = None
    ta = 0.0
    tb = 0.0
    t0 = (0.0, 0.0)
    vlab = None
    path = None
    note = ''
    evt = None
    vwr = None
    cam0 = None
    bar = None
    tlab = None
    sq = []
    snow = None
    over = False
    wait = 0
    prog = None
    scant = None
    xdlg = None
    xev = None
    xtimer = None
    xrun = False
    zoom = 1.0
    spic = None
    sid = None
    btn = None
    stopic = []
    seekj = 0
    strip = []
    playing = False
    fin = False
    acts = []
    actidx = 0
    cache = {}
    ev = None
    astep = None
    size = 0
    paused = False
    cc = True
    ccb = None
    ov = True
    ovb = None
    inv = True
    mlb = None
    mli = []
    tops = []
    subw = []
    subk = None


def tyid():
    return DepictionTypeID.CHARACTER_VIEWER.value


def hook():
    ui = app.ui_v1
    tid = tyid()
    cur = ui.live_depictions.get(tid)
    if cur is None or getattr(cur, 'rcp', False):
        return

    def maker(key, js):
        try:
            d = dataclass_from_json(Depiction, js)
            if isinstance(d, CharacterViewerDepiction) and d.spaz == SMARK:
                v = ui.viewers.get(key, Strip)
                if v is None and St.root is not None:
                    v = Strip()
                    ui.viewers.add(key, v)
                return v
            if isinstance(d, CharacterViewerDepiction) and d.spaz == MARK:
                v = ui.viewers.get(key, Vwr)
                if v is None and St.clip is not None and St.root is not None:
                    v = Vwr(St.clip, St.ta, St.tb, St.seekj)
                    St.player = v.player
                    ui.viewers.add(key, v)
                return v
        except Exception:
            exception('x')
        return cur(key, js)

    maker.rcp = True
    ui.live_depictions[tid] = maker


def clk(ms):
    return f'{int(ms // 60000)}:{int(ms // 1000 % 60):02d}'


def drop():
    St.timer = None
    if St.player is not None:
        St.player.stop()
        St.player = None
    St.vwr = None
    if St.vid:
        St.closing = True
        try:
            app.ui_v1.viewers.remove(St.vid)
        except Exception:
            pass
        St.closing = False
        St.vid = None
    if St.pic is not None and St.pic.exists():
        St.pic.delete()
    St.pic = None
    St.over = False
    St.fin = False
    St.playing = False
    St.paused = False
    St.wait = 0
    subclear()
    St.subk = None
    if St.bar is not None and St.bar.exists():
        St.bar.setval(0.0)
    if St.tlab is not None and St.tlab.exists():
        textwidget(edit=St.tlab, text='0:00 / 0:00')


def shut(*_):
    St.token += 1
    if St.ev is not None:
        St.ev.set()
    x = St.xdlg
    if x is not None and not x.transitioning_out:
        x.dismiss()
    if St.pic is not None and St.pic.exists():
        St.pic.delete()
    St.pic = None
    drop()
    d, St.dlg = St.dlg, None
    St.snow = None
    St.scant = None
    if St.spic is not None and St.spic.exists():
        St.spic.delete()
    St.spic = None
    if St.sid is not None:
        try:
            app.ui_v1.viewers.remove(St.sid)
        except Exception:
            pass
        St.sid = None
    St.root = St.stage = St.status = St.vlab = St.bar = St.tlab = None
    St.clip = None
    St.cache = {}
    St.acts = []
    St.strip = []
    St.btn = St.astep = None
    St.stopic = []
    St.tops = []
    St.subw = []
    St.subk = None
    St.ccb = None
    St.paused = False
    St.playing = St.fin = False
    if d is not None and not d.transitioning_out:
        d.dismiss()


HINT = 'Drag: look. Analog: fly. Long press a spaz: follow it (elsewhere: stop). Double tap: jump.'


def say(text=''):
    if St.status is not None and St.status.exists():
        textwidget(edit=St.status, text=f'{HINT}\n{text}')


def notice(msg, secs=3.0):
    St.evt = (msg, monotonic() + secs)
    say(msg)


BOP = 0.7
ICO = 0.9
CCON = (0.0, 0.47, 0.84)
CCOFF = (0.2, 0.2, 0.2)
TOPY = SY + VH - 6 - 28
XBX = VX + VW - 6 - 28
CCX = XBX - 4 - 28
LKW = 28
OVX = CCX - 4 - 28
LKX = OVX - 4 - LKW

SUBS = 0.75
SUBX = VX + VW / 2
SUBY = SY + 8
SUBW = VW - 2 * (PAD_D + 26)
SUBPX = 7.0
SUBPY = 3.0
SUBGAP = 4.0
SUBMAX = 3
SUBH = 120.0


def setbtn(on):
    show = on and not St.paused
    b = St.btn
    if b is not None and b.exists():
        buttonwidget(edit=b, label='' if show else SpecialChar.PLAY_BUTTON.value)
    for q in St.stopic:
        if q.exists():
            imagewidget(edit=q, opacity=ICO if show else 0.0)
            if St.dlg is not None:
                St.dlg.rebase(q, ICO if show else 0.0)


BX = VX + 40
BW = VW - 40 - 100
BT = Trim.HT
BY = VY + (BH - BT) / 2


def ctl():
    d = St.dlg
    if d is None or St.root is None or not St.root.exists():
        return
    old = list(St.strip)
    for w in old:
        if w.exists():
            w.delete()
    if St.bar is not None:
        if St.bar in d.kids:
            d.kids.remove(St.bar)
        if St.bar.root.exists():
            St.bar.root.delete()
        old.extend(e[0] for e in St.bar.fx)
    d.fx = [e for e in d.fx if e[0] not in old]
    bg = d.fimg(texture=gettexture('white'), position=(VX, VY),
                size=(VW, BH), color=(0.04, 0.04, 0.06), opacity=1.0)
    St.btn = d.fbtn(texture=gettexture('white'), color=(0.2, 0.2, 0.2), textcolor=(1, 1, 1, 1), enable_sound=False, size=(
        28, 28), position=(VX + 6, VY + 4), label=SpecialChar.PLAY_BUTTON.value, text_scale=0.8, on_activate_call=toggle, opacity=BOP)
    St.stopic = [
        d.fimg(texture=gettexture('white'), position=(VX + 15, VY + 12),
               size=(4, 12), color=(1, 1, 1), opacity=0.0),
        d.fimg(texture=gettexture('white'), position=(VX + 21, VY + 12),
               size=(4, 12), color=(1, 1, 1), opacity=0.0),
    ]
    St.bar = Trim(parent=St.stage, position=(BX, BY), size=(BW, BT), color=(0.0, 0.47, 0.84))
    d.kids.append(St.bar)
    St.tlab = d.ftxt(position=(VX + VW - 8, VY + BH / 2), size=(0, 0), text='0:00 / 0:00',
                     h_align='right', v_align='center', maxwidth=84, scale=0.7, color=(1, 1, 1))
    St.strip = [bg, St.btn, *St.stopic, St.tlab]
    p = St.player
    if St.clip is not None:
        St.bar.setrange(St.clip.ms, St.ta, St.tb)
    if p is not None and St.pic is not None and St.pic.exists():
        St.bar.setval(1.0 if St.over else min(1.0, p.sd / max(1, p.np)))
        textwidget(edit=St.tlab, text=f'{clk(p.sd * 8)} / {clk(p.np * 8)}')
    St.bar.setbuf(1.0 if St.clip is not None else St.prog[0] if St.prog else 0.0)
    St.bar.fade(d.fval)
    setbtn(St.playing)
    topbar()


def topbar():
    d = St.dlg
    old = St.tops
    St.tops = []
    St.ccb = None
    St.ovb = None
    St.mlb = None
    St.mli = []
    for w in old:
        if w.exists():
            w.delete()
    if old and d is not None:
        d.fx = [e for e in d.fx if e[0] not in old]
    if (d is None or St.root is None or not St.root.exists() or St.pic is None
            or not St.pic.exists() or St.over):
        return
    tc = (1, 1, 1, 1.0 if St.cc else 0.6)
    St.ccb = d.fbtn(texture=gettexture('white'), color=CCON if St.cc else CCOFF, textcolor=tc,
                    enable_sound=False, size=(28, 28), position=(CCX, TOPY), label='CC',
                    text_scale=0.7, on_activate_call=ccflip, opacity=BOP)
    St.ovb = d.fbtn(texture=gettexture('white'), color=CCON if St.ov else CCOFF,
                    textcolor=(1, 1, 1, 1.0 if St.ov else 0.6), enable_sound=False,
                    size=(28, 28), position=(OVX, TOPY), label='HUD', text_scale=0.55,
                    on_activate_call=ovflip, opacity=BOP)
    St.mlb = d.fbtn(texture=gettexture('white'), color=CCON if St.inv else CCOFF, textcolor=(1, 1, 1, 1),
                    enable_sound=False, size=(LKW, 28), position=(LKX, TOPY), label='',
                    on_activate_call=camflip, opacity=BOP)
    St.mli = lookicon(d, LKX + LKW / 2, TOPY + 14, ICO if St.inv else ICO * 0.65)
    xb = d.fbtn(texture=gettexture('white'), color=(0.2, 0.2, 0.2), textcolor=(1, 1, 1, 1),
                enable_sound=False, size=(28, 28), position=(XBX, TOPY),
                label=SpecialChar.CLOSE.value, text_scale=0.8, on_activate_call=stopclip,
                opacity=BOP)
    St.tops = [St.mlb, *St.mli, St.ovb, St.ccb, xb]


def ovload():
    try:
        return bool(app.config.get('Flashback Overlays', True))
    except Exception:
        return True


def ovflip():
    St.ov = not St.ov
    try:
        app.config['Flashback Overlays'] = St.ov
        app.config.commit()
    except Exception:
        pass
    b = St.ovb
    if b is not None and b.exists():
        tc = (1, 1, 1, 1.0 if St.ov else 0.6)
        buttonwidget(edit=b, color=CCON if St.ov else CCOFF, textcolor=tc)
        if St.dlg is not None:
            St.dlg.rebase(b, tc)
    if St.player is not None:
        St.player.tags()
    notice('Overlays shown.' if St.ov else 'Overlays hidden.', 1.5)


def ccload():
    try:
        return bool(app.config.get('Flashback Subtitles', True))
    except Exception:
        return True


def ccflip():
    St.cc = not St.cc
    try:
        app.config['Flashback Subtitles'] = St.cc
        app.config.commit()
    except Exception:
        pass
    b = St.ccb
    if b is not None and b.exists():
        tc = (1, 1, 1, 1.0 if St.cc else 0.6)
        buttonwidget(edit=b, color=CCON if St.cc else CCOFF, textcolor=tc)
        if St.dlg is not None:
            St.dlg.rebase(b, tc)
    St.subk = None
    subs()
    notice('Subtitles on.' if St.cc else 'Subtitles off.', 1.5)


def camload():
    try:
        return bool(app.config.get('Flashback Camera Inverted', True))
    except Exception:
        return True


def lookicon(d, cx, cy, o):
    return [d.fimg(texture=gettexture('circleOutline'), position=(cx - 9, cy - 9),
                   size=(18, 18), color=(1, 1, 1), opacity=o)]


def camflip():
    St.inv = not St.inv
    try:
        app.config['Flashback Camera Inverted'] = St.inv
        app.config.commit()
    except Exception:
        pass
    b = St.mlb
    if b is not None and b.exists():
        buttonwidget(edit=b, color=CCON if St.inv else CCOFF)
    o = ICO if St.inv else ICO * 0.65
    for w in St.mli:
        if w.exists():
            imagewidget(edit=w, opacity=o)
            if St.dlg is not None:
                St.dlg.rebase(w, o)
    notice('Camera control: Inverted' if St.inv else 'Camera control: Direct', 1.5)


def stopclip():
    if St.playing:
        halt()


def subclear():
    old = St.subw
    St.subw = []
    for w in old:
        if w.exists():
            w.delete()
    d = St.dlg
    if old and d is not None:
        d.fx = [e for e in d.fx if e[0] not in old]


def subcut(word, lim):
    out = []
    cur = ''
    for ch in word:
        if cur and sw(cur + ch) > lim:
            out.append(cur)
            cur = ch
        else:
            cur += ch
    if cur:
        out.append(cur)
    return out


def subfill(words, ws, sp, lim):
    lines = []
    cur = []
    cw = 0.0
    for w, x in zip(words, ws):
        if cur and cw + sp + x > lim:
            lines.append(cur)
            cur = [w]
            cw = x
        else:
            cw += x if not cur else sp + x
            cur.append(w)
    if cur:
        lines.append(cur)
    return lines


def balance(text, lim):
    words = []
    for w in text[:220].split():
        words += [w] if sw(w) <= lim else subcut(w, lim)
    if not words:
        return []
    ws = [sw(w) for w in words]
    sp = max(2.0, sw('a a') - sw('aa'))
    if sum(ws) + sp * (len(words) - 1) <= lim:
        return [' '.join(words)]
    n = len(subfill(words, ws, sp, lim))
    lo, hi = max(ws), lim
    for _ in range(14):
        mid = (lo + hi) / 2
        if len(subfill(words, ws, sp, mid)) <= n:
            hi = mid
        else:
            lo = mid
    return [' '.join(x) for x in subfill(words, ws, sp, hi)]


def subdraw(texts):
    d = St.dlg
    if d is None:
        return
    lh = shh('A') * SUBS
    lim = (SUBW - 2 * SUBPX) / SUBS
    cues = []
    tot = 0.0
    for text in reversed(texts):
        lines = balance(text, lim)
        if not lines:
            continue
        h = len(lines) * lh + 2 * SUBPY
        if cues and tot + h + SUBGAP > SUBH:
            break
        cues.append((lines, h))
        tot += h + SUBGAP
    y = SUBY
    for lines, h in cues:
        lw = [sw(x) * SUBS for x in lines]
        bw = max(lw) + 2 * SUBPX
        St.subw.append(d.fimg(texture=gettexture('white'), position=(SUBX - bw / 2, y),
                              size=(bw, h), color=(0.03, 0.03, 0.03), opacity=0.75))
        for i, x in enumerate(lines):
            cy = y + SUBPY + (len(lines) - 1 - i + 0.5) * lh
            St.subw.append(d.ftxt(position=(SUBX, cy), size=(0, 0), text=x, h_align='center',
                                  v_align='center', maxwidth=lw[i] + 12, scale=SUBS,
                                  color=(1, 1, 1, 1), shadow=0.0, literal=True))
        y += h + SUBGAP


def subs():
    p = St.player
    want = ()
    if (St.cc and p is not None and p.cues and not St.over and St.dlg is not None
            and St.pic is not None and St.pic.exists()):
        want = tuple(p.active()[-SUBMAX:])
    if want == St.subk:
        return
    St.subk = want
    subclear()
    if want:
        try:
            subdraw([p.cues[i][1] for i in want])
        except Exception:
            exception('subs')


def clkt(ms):
    ms = max(0, int(ms))
    return f'{ms // 60000}:{ms // 1000 % 60:02d}.{ms // 100 % 10}'


def rlabel():
    if St.clip is not None:
        notice(f'Selected clip: {clkt(St.ta)} - {clkt(St.tb)} ({(St.tb - St.ta) / 1000:.1f}s)')


def scrubfrac(x):
    b = St.bar
    if b is None or b.T <= 0:
        return 0.0
    lx = VX + x * VW - b.ox
    xa, xb = b.tx(b.a), b.tx(b.b)
    return max(0.0, min(1.0, (lx - xa) / max(1e-6, xb - xa)))


def scrubto(x):
    f = scrubfrac(x)
    p = St.player
    if St.bar is None or p is None:
        return
    St.bar.hold = True
    St.bar.tipat(St.bar.setpos(f), clk(f * p.np * 8))


def trimdown(x):
    b = St.bar
    if b is None or St.clip is None:
        return 'none'
    m = b.hit(VX + x * VW)
    if m in ('a', 'b'):
        St.t0 = (St.ta, St.tb)
        b.act = m
        b.hold = True
        b.redraw()
        trimmove(m, x)
    elif m == 'seek':
        scrubto(x)
    return m or 'none'


def trimmove(m, x):
    b = St.bar
    if b is None:
        return
    if m in ('a', 'b'):
        t, cx = b.drag(m, VX + x * VW)
        St.ta, St.tb = b.a, b.b
        rlabel()
        b.tipat(cx, clkt(t))
    elif m == 'seek':
        scrubto(x)


def trimup(m, x):
    b = St.bar
    if b is None:
        return
    b.hold = False
    b.tipoff()
    if m == 'seek':
        seekgo(scrubfrac(x))
        return
    if m not in ('a', 'b'):
        return
    b.act = None
    b.redraw()
    if (St.ta, St.tb) == St.t0:
        return
    St.seekj = 0
    p = St.player
    if St.playing and p is not None and St.clip is not None:
        St.cam0 = p.camsave()
        rlabel()
        apptimer(0.05, CallPartial(show, St.clip, St.token))
    else:
        b.setval(0.0)
        if St.tlab is not None and St.tlab.exists():
            textwidget(edit=St.tlab, text=f'0:00 / {clk(St.tb - St.ta)}')


def seekgo(frac):
    p = St.player
    if p is None or St.clip is None or St.root is None or not St.root.exists():
        return
    St.seekj = p.seekframe(frac)
    St.cam0 = p.camsave()
    notice('Seeking ...', 1.0)
    apptimer(0.05, CallPartial(show, St.clip, St.token))


def over(msg='Finished.'):
    St.over = True
    St.playing = False
    setbtn(False)
    if St.pic is not None and St.pic.exists():
        imagewidget(edit=St.pic, opacity=0.0)
    if St.player is not None:
        St.player.oclear()
    if St.vwr is not None:
        St.vwr.pad_show(False)
    St.paused = False
    St.bar.setval(1.0)
    St.snow = AppTimer(1 / 30, snow, repeat=True)
    subclear()
    St.subk = None
    apptimer(0.0, topbar)
    say(msg)


def halt():
    if St.player is not None:
        St.player.stop()
    St.bar.setval(min(1.0, (St.player.sd / max(1, St.player.np)) if St.player else 0.0))
    over('Stopped.')


def toggle():
    if not St.playing:
        go()
    elif St.paused:
        resume()
    else:
        pause()


def pause():
    p = St.player
    if p is None or not St.playing or St.paused or St.over or St.fin:
        return
    St.paused = True
    p.pause()
    setbtn(True)
    St.evt = None
    say('Paused.')


def resume():
    p = St.player
    if p is None or not St.paused:
        return
    St.paused = False
    p.resume()
    setbtn(True)
    St.evt = None
    say('')


def poll():
    if St.root is None or not St.root.exists():
        St.timer = None
        return
    p = St.player
    if p is None or St.over or St.fin:
        return
    a, b = p.status().split('\n')
    e = p.tope(1)
    ev = St.evt
    if p.done:
        pass
    elif ev is not None and monotonic() < ev[1]:
        say(ev[0])
    elif St.paused:
        say('Paused.')
    else:
        say(St.note or (e[0] if e else b))
    St.bar.setval(min(1.0, p.sd / max(1, p.np)))
    textwidget(edit=St.tlab, text=f'{clk(p.sd * 8)} / {clk(p.np * 8)}')
    subs()
    if p.done:
        if St.wait == 0:
            p.calm()
        St.wait += 1
        if St.wait > 5:
            St.fin = True
            St.seekj = 0
            St.cam0 = p.camsave()
            apptimer(0.05, CallPartial(show, St.clip, St.token))


def scanpoll():
    if St.root is None or not St.root.exists() or St.bar is None:
        St.scant = None
        return
    St.bar.setbuf(St.prog[0])
    _, done, total, stage = St.prog
    if total:
        say(f'{stage}: {done} of {total} records')


def go():
    if St.root is None or not St.root.exists():
        return
    if St.clip is None:
        say('Still reading the replay ...')
        return
    St.seekj = 0
    St.cam0 = None
    say('Getting the scene ready ...')
    apptimer(0.1, CallPartial(show, St.clip, St.token))


def fname(raw, default):
    n = ''.join(c for c in (raw or '') if c not in '\\/:*?"<>|' and ord(c)
                >= 32).strip().rstrip('.').strip()
    if n.lower().endswith('.brp'):
        n = n[:-4].rstrip()
    n = n or default
    out = f'{n}.brp'
    i = 2
    while exists(join(get_replays_dir(), out)):
        out = f'{n} ({i}).brp'
        i += 1
    return out


def exp():
    if St.root is None or not St.root.exists() or St.xdlg is not None:
        return
    if St.clip is None:
        say('still reading the replay ...')
        return
    a, b = St.ta, St.tb
    clip = St.clip
    act = St.acts[St.actidx] if St.acts and St.actidx < len(St.acts) else None
    default = f'Flashback {round((b - a) / 1000)}s {strftime("%m-%d %H.%M.%S")}'
    xd = Dialog(
        title='Export',
        text='',
        alab='Export',
        acall=CallPartial(xgo, a, b, default, clip, act),
        clab='Cancel',
        size=(400, 280),
        keep=True,
        tscale=0.7,
        zoom=St.zoom,
        onx=xgone,
    )
    St.xdlg = xd
    ink = (0.15, 0.15, 0.15)
    xd.s1 = [
        xd.ftxt(position=(16, 230), size=(0, 0), text='File name', h_align='left',
                v_align='center', maxwidth=200, scale=0.8, color=ink),
        xd.ftxt(position=(16, 160), size=(0, 0), text='.brp is added automatically',
                h_align='left', v_align='center', maxwidth=368, scale=0.5, color=(0.4, 0.4, 0.4)),
    ]
    has = bool(clip.chat)
    xd.cap = has
    tex = gettexture('white')
    xd.keys = True
    xd.s1 += [
        xd.fimg(texture=tex, position=(16, 120), size=(22, 22), color=(0.4, 0.4, 0.4)),
        xd.fimg(texture=tex, position=(18, 122), size=(18, 18), color=(1, 1, 1)),
        xd.fimg(texture=tex, position=(16, 84), size=(22, 22), color=(0.4, 0.4, 0.4)),
        xd.fimg(texture=tex, position=(18, 86), size=(18, 18), color=(1, 1, 1)),
    ]
    chk = xd.fimg(texture=tex, position=(22, 126), size=(10, 10), color=(0.0, 0.0, 0.0),
                  opacity=1.0 if has else 0.0)
    kchk = xd.fimg(texture=tex, position=(22, 90), size=(10, 10), color=(0.0, 0.0, 0.0),
                   opacity=1.0)
    xd.s1 += [
        chk,
        kchk,
        xd.ftxt(position=(46, 131), size=(0, 0),
                text='Include captions' if has else 'Include captions (no chat in this clip)',
                h_align='left', v_align='center', maxwidth=338, scale=0.8,
                color=ink if has else (0.5, 0.5, 0.5)),
        xd.ftxt(position=(46, 95), size=(0, 0),
                text='Include key press overlay (above players)',
                h_align='left', v_align='center', maxwidth=338, scale=0.8, color=ink),
        xd.fbtn(texture=gettexture('empty'), enable_sound=False, label='', size=(368, 30),
                position=(16, 116), on_activate_call=CallPartial(capflip, xd, chk)),
        xd.fbtn(texture=gettexture('empty'), enable_sound=False, label='', size=(368, 30),
                position=(16, 80), on_activate_call=CallPartial(keyflip, xd, kchk)),
    ]
    xd.tb = TextBox(xd.root, text=default, hint='File name',
                    position=(16, 174), size=(368, 40), scale=0.9)
    xd.kids.append(xd.tb)
    xd.tb.fade(xd.fval)


def capflip(xd, chk):
    if not clip_has_chat():
        return
    getsound('deek').play()
    xd.cap = not xd.cap
    o = 1.0 if xd.cap else 0.0
    if chk.exists():
        imagewidget(edit=chk, opacity=o)
        xd.rebase(chk, o)


def keyflip(xd, chk):
    getsound('deek').play()
    xd.keys = not xd.keys
    o = 1.0 if xd.keys else 0.0
    if chk.exists():
        imagewidget(edit=chk, opacity=o)
        xd.rebase(chk, o)


def clip_has_chat():
    return St.clip is not None and bool(St.clip.chat)


def xgo(a, b, default, clip, act):
    xd = St.xdlg
    if xd is None or St.xrun or not xd.root.exists():
        return
    name = fname(xd.tb.value(), default)
    out = join(get_replays_dir(), name)
    xd.kids.remove(xd.tb)
    xd.tb.delete()
    for w in xd.s1:
        if w.exists():
            w.delete()
    textwidget(edit=xd.bodyw,
               text=f'Exporting {clkt(a)} - {clkt(b)} ({(b - a) / 1000:.1f}s) ...\n{name}')
    xd.mkbtns(None, None, 'Cancel', None, None, None)
    ev = Event()
    St.xev = ev
    St.xrun = True
    t0 = act.t0 if act is not None else 0
    fi, cm, fe, em = cut(clip, a, b)
    ms = cm + t0
    end = em + t0 if fe < len(clip.ts) else None
    until = (act.sid, act.nth) if act is not None and not act.cur else None
    only = (act.sid, act.nth) if act is not None else None
    plan = None
    if getattr(xd, 'cap', False) and clip.chat:
        try:
            plan = subplan(clip.chat, t0)
        except Exception:
            exception('subplan')
    keys = bool(getattr(xd, 'keys', True))
    prog = [0.0, 0, 0, '']
    tex = gettexture('white')
    xd.pw = [
        xd.fimg(texture=tex, position=(32, 96), size=(336, 12), color=(0.75, 0.75, 0.75)),
        xd.fimg(texture=tex, position=(32, 96), size=(1, 12), color=(0.2, 0.6, 0.3)),
        xd.ftxt(position=(200, 76), size=(0, 0), text='Opening replay ...', h_align='center',
                v_align='center', maxwidth=336, scale=0.6, color=(0.3, 0.3, 0.3)),
    ]
    St.xtimer = AppTimer(1 / 20, CallPartial(xpoll, xd, prog), repeat=True)
    Thread(target=xwork, args=(St.path, out, ms, clip.size, ev, St.token,
           until, end, plan, clip.scene, keys, only, prog), daemon=True).start()


def xpoll(xd, prog):
    if St.xdlg is not xd or not St.xrun or not xd.root.exists():
        St.xtimer = None
        return
    frac, done, total, stage = prog
    _, fill, label = xd.pw
    if total and fill.exists() and label.exists():
        imagewidget(edit=fill, size=(max(1.0, 336 * min(1.0, frac)), 12))
        textwidget(edit=label, text=f'{stage}: {done} of {total} ({int(100 * min(1.0, frac))}%)')


def xgone():
    if St.xrun and St.xev is not None:
        St.xev.set()
        say('export cancelled')
    St.xrun = False
    St.xtimer = None
    St.xdlg = None
    St.xev = None


def xwork(src, out, ms, size, ev, tok, until=None, end=None, plan=None, sid=None, keys=True, only=None, prog=None):
    try:
        xport(src, out, ms, size, ev, until, end, plan, sid, keys, only, prog)
        if ev.is_set():
            try:
                remove(out)
            except OSError:
                pass
            return
        r = ('ok', basename(out), getsize(out) // 1024 + 1)
    except InterruptedError:
        return
    except Exception as e:
        r = ('err', f'{type(e).__name__}: {e}')
    pushcall(lambda: xfin(tok, ev, r), from_other_thread=True)


def xfin(tok, ev, r):
    xd = St.xdlg
    if tok != St.token or ev.is_set() or xd is None or St.xev is not ev:
        return
    St.xrun = False
    St.xtimer = None
    for w in xd.pw:
        if w.exists():
            w.delete()
    if r[0] == 'ok':
        name = r[1]
        St.note = f'saved {name} ({r[2]} KB)'
        textwidget(edit=xd.bodyw, text=f'Saved\n{name}\n({r[2]} KB)')
        xd.mkbtns('Show', CallPartial(watch, name), 'OK', None, None, None)
    else:
        St.note = f'export failed: {r[1]}'
        textwidget(edit=xd.bodyw, text=f'Export failed:\n{r[1]}')
        xd.mkbtns(None, None, 'OK', None, None, None)
    say(St.note)


def watch(name):
    xd = St.xdlg

    def fail(msg):
        say(msg)
        if xd is not None and xd.root.exists():
            textwidget(edit=xd.bodyw, text=msg)

    try:
        from bauiv1lib.watch import WatchWindow
        ui = app.ui_v1
        mw = ui.get_main_window()
        if mw is not None:
            win = mw.main_window_replace(lambda: WatchWindow())
        else:
            win = WatchWindow(transition='in_scale')
            ui.set_main_window(
                win,
                is_top_level=True,
                back_state=None,
                suppress_warning=True,
                restore_shared_state=False,
            )
        if win is None:
            fail('Could not open the Watch window from here.')
            return
        shut()
        pickrep(win, name)
        apptimer(0.1, CallPartial(pickrep, win, name))
    except Exception as e:
        exception('x')
        fail(f'Could not open Watch: {type(e).__name__}')


def pickrep(win, name):
    try:
        from bauiv1lib.watch import WatchWindow
        if not win._root_widget.exists():
            return
        tab = WatchWindow.TabID.MY_REPLAYS
        if win._current_tab != tab:
            win._set_tab(tab)
        col = win._columnwidget
        disp = name[:-4] if name.endswith('.brp') else name
        for ch in col.get_children():
            if textwidget(query=ch) == disp:
                win._my_replay_selected = name
                containerwidget(edit=win._root_widget, selected_child=win._tab_container)
                containerwidget(edit=win._tab_container, selected_child=win._scrollwidget)
                columnwidget(edit=col, selected_child=ch, visible_child=ch)
                break
    except Exception:
        exception('x')


def snow():
    if St.root is None or not St.root.exists():
        St.snow = None
        return
    for w in St.sq:
        g = random()
        imagewidget(edit=w, color=(g, g, g))


def tv(dlg):
    St.sq = []
    cw = VW / 22
    ch = VH / 12
    for r in range(12):
        for c in range(22):
            g = random()
            St.sq.append(dlg.fimg(texture=gettexture('white'), position=(
                VX + c * cw, SY + r * ch), size=(cw - 1, ch - 1), color=(g, g, g)))
    cx = VX + VW / 2
    cy = SY + VH / 2
    dlg.fimg(texture=gettexture('white'), position=(cx - 220, cy - 56),
             size=(440, 112), color=(0, 0, 0), opacity=0.75)
    dlg.fimg(texture=gettexture('tv'), position=(cx - 200, cy - 36), size=(72, 72))
    dlg.ftxt(position=(cx - 112, cy), size=(0, 0), text='FLASHBACK', big=True,
             h_align='left', v_align='center', maxwidth=312, scale=4.0, color=(1, 1, 1))


def opn(*_):
    try:
        shut()
        hook()
        St.token += 1
        vw, vh = get_virtual_screen_size()
        St.zoom = max(0.4, min(1.6, vw * 0.92 / WW, vh * 0.9 / HH))
        dlg = Dialog(
            title='Flashback',
            text='Reading replay ...',
            alab=None,
            elab='Export BRP',
            ecall=exp,
            clab='Sync',
            ccall=sync,
            cstay=True,
            size=(WW, HH),
            keep=True,
            rect=(16, 52, WW - 32, 34),
            tscale=0.6,
            zoom=max(0.4, min(1.6, vw * 0.92 / WW, vh * 0.9 / HH)),
            onx=shut,
        )
        St.dlg = dlg
        St.root = dlg.root
        St.status = dlg.bodyw
        St.stage = containerwidget(parent=dlg.root, size=(
            WW, HH), position=(0, 0), background=False)
        dlg.canvas = St.stage
        y = HH - 36 - 12 - 44
        ya = y - 52
        ink = (0.15, 0.15, 0.15)
        dlg.ftxt(position=(16, y + 22), size=(0, 0), text='Replay', h_align='left',
                 v_align='center', maxwidth=150, scale=0.9, color=ink)
        picker = RepPicker(dlg.root, min(320.0, y - 8),
                           position=(170, y), size=(WW - 186, 44), on_value_change=repfile)
        dlg.kids.append(picker)
        dlg.ftxt(position=(16, ya + 22), size=(0, 0), text='Activity', h_align='left',
                 v_align='center', maxwidth=150, scale=0.9, color=ink)
        St.astep = ActPicker(dlg.root, ['Reading ...'], ya - 8,
                             position=(170, ya), size=(WW - 186, 44), on_value_change=pickact)
        dlg.kids.append(St.astep)
        tv(dlg)
        St.sid = f'{SKEY}|{tyid()}'
        app.ui_v1.viewers.add(St.sid, Strip())
        St.spic = imagewidget(
            parent=St.stage,
            position=(VX, VY),
            size=(VW, BH),
            depiction_key=SKEY,
            depiction_take_input=True,
            depiction_small_placeholder=True,
            depiction_overlay=True,
            depiction_backing_color=(0.0, 0.0, 0.0, 0.0),
            depiction=dataclass_to_json(CharacterViewerDepiction(spaz=SMARK)),
        )
        St.snow = AppTimer(1 / 30, snow, repeat=True)
        St.strip = []
        St.bar = St.btn = St.tlab = None
        St.stopic = []
        St.tops = []
        St.subw = []
        St.subk = None
        St.ccb = None
        St.paused = False
        St.cc = ccload()
        St.ov = ovload()
        St.inv = camload()
        St.seekj = 0
        St.over = False
        name = picker.choices[picker.selected_index]
        St.path = join(get_replays_dir(), LASTREP if name == NOREP else name)
        St.note = ''
        St.vlab = dlg.ftxt(position=(WW - 46, HH - 18), size=(0, 0), text=vinfo(St.path),
                           h_align='right', v_align='center', maxwidth=WW - 190, scale=0.6,
                           color=(0.35, 0.35, 0.35))
        St.evt = None
        St.cam0 = None
        St.clip = None
        St.ta = St.tb = 0.0
        St.acts = []
        St.actidx = 0
        St.cache = {}
        St.size = 0
        St.prog = [0.0, 0, 0, '']
        ctl()
        readrep()
    except Exception:
        exception('x')
        screenmessage('Flashback failed (see log)', color=(1, 0.3, 0.3))


def readrep():
    St.prog = [0.0, 0, 0, '']
    St.ev = Event()
    St.scant = AppTimer(1 / 20, scanpoll, repeat=True)
    Thread(target=work, args=(St.path, St.token, St.prog, St.ev), daemon=True).start()


def repfile(_, name):
    if name == NOREP or St.root is None or not St.root.exists():
        return
    path = join(get_replays_dir(), name)
    if path == St.path:
        return
    reload(path)


def sync(*_):
    if St.root is None or not St.root.exists():
        return
    try:
        pk = next((k for k in St.dlg.kids if isinstance(k, RepPicker)), None)
        name = LASTREP
        if pk is not None:
            cur = pk.choices[pk.selected_index]
            names = replist() or [NOREP]
            pk.set(names, names.index(cur) if cur in names else 0)
            name = pk.choices[pk.selected_index]
            if name == NOREP:
                name = LASTREP
        reload(join(get_replays_dir(), name))
    except Exception:
        exception('x')
        screenmessage('Sync failed (see log)', color=(1, 0.3, 0.3))


def reload(path):
    St.token += 1
    if St.ev is not None:
        St.ev.set()
    x = St.xdlg
    if x is not None and not x.transitioning_out:
        x.dismiss()
    drop()
    St.path = path
    St.clip = None
    St.ta = St.tb = 0.0
    St.t0 = (0.0, 0.0)
    St.acts = []
    St.actidx = 0
    St.cache = {}
    St.size = 0
    St.seekj = 0
    St.cam0 = None
    St.evt = None
    St.note = ''
    if St.astep is not None:
        St.astep.set(['Reading ...'], 0)
    St.bar.setrange(0, 0, 0)
    St.bar.setbuf(0.0)
    setbtn(False)
    topbar()
    St.snow = AppTimer(1 / 30, snow, repeat=True)
    if St.vlab is not None and St.vlab.exists():
        textwidget(edit=St.vlab, text=vinfo(path))
    say('Reading replay ...')
    readrep()


def work(path, tok, prog, ev):
    try:
        c = rd(path, prog=prog, ev=ev)
        res = ('cut', None) if c is None else ('ok', c)
    except Exception as e:
        res = ('err', f'{type(e).__name__}: {e}')
    pushcall(lambda: fin(tok, res), from_other_thread=True)


def fin(tok, res):
    if tok != St.token or St.root is None or not St.root.exists():
        return
    St.scant = None
    if res[0] == 'cut':
        return
    if res[0] == 'err':
        St.astep.set(['Unavailable'], 0)
        say(f'Could not read replay: {res[1]}')
        return
    St.bar.setbuf(1.0)
    clip = res[1]
    if not clip.frames or clip.scene is None:
        St.astep.set(['Unavailable'], 0)
        say('Nothing to show: this replay has no action in it.')
        return
    St.acts = clip.acts
    St.size = clip.size
    ci = 0
    if St.acts:
        ci = next(i for i, a in enumerate(St.acts) if a.cur)
        St.actidx = ci
        St.astep.set([lab(a, i) for i, a in enumerate(St.acts)], ci)
    else:
        St.astep.set(['Current - ' + clk(clip.ms)], 0)
    St.cache[ci] = clip
    useclip(clip, 'of replay found')


def lab(a, i):
    return ('Current' if a.cur else f'Activity {i + 1}') + ' - ' + clk(a.dur)


def useclip(clip, what):
    St.clip = clip
    St.seekj = 0
    St.ta, St.tb = 0.0, float(clip.ms)
    St.bar.setrange(clip.ms, St.ta, St.tb)
    St.bar.setval(0.0)
    textwidget(edit=St.tlab, text=f'0:00 / {clk(clip.ms)}')
    St.evt = None
    say(f'{max(1, int(clip.ms / 1000))}s {what}. Drag the handles to trim, then press play.')


def pickact(idx, _):
    ast = St.astep
    if ast is None or not St.acts or idx == St.actidx:
        return
    if St.playing:
        halt()
    St.ev.set()
    St.actidx = idx
    c = St.cache.get(idx)
    if c is not None:
        St.scant = None
        useclip(c, 'in this activity')
        return
    St.clip = None
    St.ta = St.tb = 0.0
    St.bar.setrange(0, 0, 0)
    St.evt = None
    St.prog = [0.0, 0, 0, '']
    St.bar.setbuf(0.0)
    St.scant = AppTimer(1 / 20, scanpoll, repeat=True)
    say('Reading this activity ...')
    St.ev = Event()
    Thread(target=awork, args=(St.path, St.size, St.acts[idx], idx,
           St.token, St.prog, St.ev), daemon=True).start()


def awork(path, size, act, idx, tok, prog, ev):
    try:
        c = rd(path, size, prog, act, ev=ev)
        res = ('cut', None) if c is None else ('ok', c)
    except Exception as e:
        res = ('err', f'{type(e).__name__}: {e}')
    pushcall(lambda: afin(tok, idx, res), from_other_thread=True)


def afin(tok, idx, res):
    if tok != St.token or St.root is None or not St.root.exists():
        return
    if res[0] == 'cut':
        return
    ok = res[0] == 'ok' and res[1].frames and res[1].scene is not None
    if ok:
        St.cache[idx] = res[1]
    if idx != St.actidx:
        return
    St.scant = None
    if res[0] == 'err':
        say(f'Could not read activity: {res[1]}')
        return
    St.bar.setbuf(1.0)
    if not ok:
        say('Nothing to show in this activity.')
        return
    useclip(res[1], 'in this activity')


def show(clip, tok):
    if tok != St.token or St.root is None or not St.root.exists():
        return
    try:
        keep = St.paused and St.playing
        drop()
        St.snow = None
        viewer = Vwr(clip, St.ta, St.tb, St.seekj)
        St.player = viewer.player
        St.vid = f'{KEY}|{tyid()}'
        app.ui_v1.viewers.add(St.vid, viewer)
        St.pic = imagewidget(
            parent=St.stage,
            position=(VX, SY),
            size=(VW, VH),
            depiction_key=KEY,
            depiction_take_input=True,
            depiction_small_placeholder=True,
            depiction_overlay=True,
            depiction_backing_color=(0.04, 0.04, 0.06, 1.0),
            depiction=dataclass_to_json(
                CharacterViewerDepiction(spaz=MARK)
            ),
        )
        viewer.pad_make()
        St.vwr = viewer
        cs, St.cam0 = St.cam0, None
        if cs:
            viewer.player.camrestore(cs)
        ctl()
        viewer.player.golive()
        St.timer = AppTimer(0.1, poll, repeat=True)
        St.playing = True
        St.fin = False
        if keep:
            St.paused = True
            viewer.player.pause()
        setbtn(True)
    except Exception as e:
        exception('x')
        say(f'Failed: {type(e).__name__}: {e}')


def patch():
    cls = InGameMenuWindow
    o = cls._get_custom_menu_entries
    if getattr(o, 'rcp', False):
        return

    def entries(self):
        r = list(o(self))
        r.append({'label': 'Flashback', 'call': opn})
        return r

    entries.rcp = True
    cls._get_custom_menu_entries = entries


# brobord collide grass
# ba_meta require api 9
# ba_meta export babase.Plugin
class byBordd(Plugin):
    def has_settings_ui(s): return True
    def show_settings_ui(s, w): return opn()

    def on_app_running(s):
        patch()
        if Chat.timer is None:
            Chat.timer = AppTimer(0.2, chatpoll, repeat=True)
