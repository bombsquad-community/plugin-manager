# Copyright 2025 - Solely by BrotherBoard
# Intended for personal use only
# Bug? Feedback? Telegram >> @BroBordd

"""
Replay v4.0.1 - Simple replay player

Adds a Replay tab to the watch window and a Replay button to the pause menu.

Features:
- Pause/play, seek, speed (x0.125 to x8)
- Tap or drag progress bar to seek anywhere
- Free camera with pad, zoom and focus panel
- Instant start with progressive duration scan
- Stream-like buffering, plays while loading
- Auto-fading UI, show/hide, cinema mode
- Threaded scan, built-in BRP parser
"""

from babase import Plugin
import bauiv1 as bui
from bauiv1 import CallPartial
import bascenev1 as bs
import _babase as _ba
import os
from math import asin, atan2, cos, log, radians, sin, sqrt, tan
from time import strftime, gmtime, time
from textwrap import wrap
from threading import Thread
from struct import unpack
import logging
from bacommon.depiction import CharacterViewerDepiction, Depiction, DepictionTypeID
from efro.dataclassio import dataclass_from_json, dataclass_to_json

plugman = dict(
    plugin_name="replay",
    description=(
        "Adds a button to pause menu and watch menu. "
        "To see features, read the source, or just try it!"
    ),
    external_url="https://BroBordd.github.io/byBordd",
    authors=[
        {
            "name": "BrotherBoard",
            "email": "brobordd@gmail.com",
            "discord": "BrotherBoard",
            "github": "BroBordd"
        },
    ],
    version='4.0.1',
)

VER = '4.0.1'


SEEK_KEY = 'replayseek'
SEEK_MARK = '__replayseek__'


def _seek_type_id():
    return DepictionTypeID.CHARACTER_VIEWER.value


class SeekViewer(bui.Viewer):
    def __init__(self):
        self.sv = bs.SceneViewer(256, 256)
        with self.sv.context:
            bs.newnode('globals')
        self.player = None

    @property
    def source(self):
        return self.sv.source

    def shutdown(self):
        self.player = None
        self.sv.shutdown()

    def wants_presses(self):
        return True

    def handle_press(self, x, y):
        if self.player is not None:
            self.player.touch_down(x, y)

    def handle_drag(self, x, y):
        if self.player is not None:
            self.player.touch_move(x, y)

    def handle_release(self):
        if self.player is not None:
            self.player.touch_up()


_seek_hooked = None


def _seek_hook():
    global _seek_hooked
    ui = bui.app.ui_v1
    tid = _seek_type_id()
    cur = ui.live_depictions.get(tid)
    if cur is not None and cur is _seek_hooked:
        return

    def maker(key, js):
        try:
            d = dataclass_from_json(Depiction, js)
            if isinstance(d, CharacterViewerDepiction) and d.spaz == SEEK_MARK:
                v = ui.viewers.get(key, SeekViewer)
                if v is None:
                    v = SeekViewer()
                    ui.viewers.add(key, v)
                return v
        except Exception:
            logging.exception('replay: seek viewer maker failed')
        return cur(key, js) if cur is not None else None

    _seek_hooked = maker
    ui.live_depictions[tid] = maker


class Player:
    TICK = 0.01
    BAR_X = 30
    BAR_Y = 85
    HIDE_AFTER = 3.5
    FADE = 0.15
    BOTTOM_BAR = 127
    PAD_GREY = (0.6, 0.6, 0.6)
    COL0 = (0.5, 0, 0)
    COL1 = (1, 0, 0)
    COL2 = (0.5, 0.5, 0)
    COL3 = (1, 1, 0)
    COL4 = (0, 0.5, 0)
    COL5 = (0, 1, 0)
    COL6 = (0, 0.5, 0.5)
    COL7 = (0, 1, 1)
    COL8 = (0.6, 0.6, 0.6)
    COL9 = (8, 0, 0)
    COL10 = (0.5, 0.25, 0)
    COL11 = (1, 0.5, 0)
    COL12 = (0.5, 0.25, 0.5)
    COL13 = (1, 0.5, 1)
    COL14 = (0.32, 0.32, 0.32)
    COL15 = (1, 1, 1)
    COL16 = (0.1, 0.2, 0.4)
    COL17 = (1, 1.7, 2)
    COL18 = (0.45, 0.45, 0.45)
    COL19 = (1, 0.8, 0)

    ESTIMATE_MIN_SCAN = 0.05

    def __init__(self, path, duration):
        self.path = path
        self.duration_ms = duration
        self.duration_sec = None if duration is None else duration / 1000
        self.scanning = duration is None
        self.scan_progress = [0, 1]
        self.estimated_duration = 10.0
        self.estimate_ready = duration is not None
        self.confirmed_duration_sec = 0
        self.paused = self.cinema_mode = self.manual_zoom = False
        self.camera_look = None
        self.replay_time = self.start_time = self.progress_val = 0
        self.camera_zoom = 1
        self.scrubbing = False
        self.scrub_frac = 0.0
        self.touch_ring = None
        self.seek_vid = None
        self.ui_visible = self.in_cinema = self.moved = False
        self.fade_timer = None
        self.cam_on = False
        self.cam_man = False
        self.cam_pr = None
        self.pad_active = False
        self.pad_v = None
        self.pad_base = self.pad_thumb = None
        self.cam_timer = None
        self.tap_show = False
        self.cam_icons = []
        self.cam_widgets = []
        self.glyph_rects = []
        self.scrub_widgets = []
        self.focus_widgets = []
        self.focus_active = False
        self.focus_frac = 0.5
        self.ring_ok = False
        self.press = self.last_tap = self.tap_timer = self.idle_timer = None
        self.last_poke = time()
        self.cur_label = format_time(0)
        self.dur_label = 'Scan 0%' if self.scanning else format_time(self.duration_sec)
        [setattr(self, attr, []) for attr in ['ui_widgets', 'cinema_widgets', 'cinema_ui_widgets']]

        self.protocol = None
        try:
            with open(path, 'rb') as f:
                self.protocol = _brp_header(f)[2]
        except Exception:
            pass
        self.can_seek = self.protocol is None or self.protocol >= 44

        bs.new_replay_session(path)

        self.speed = 1
        self.seen = False
        self.waited = 0.0
        self.watch_timer = bui.AppTimer(0.1, self.watch, repeat=True)

    def build(self):
        width, height = bui.get_virtual_screen_size()
        self.screen_size = (width, height)
        self.parent = bui.containerwidget(
            parent=get_overlay_stack(),
            size=(width, height),
            position=(0, 0),
            background=False
        )
        self.create_surface()
        self.create_ui()
        self.start_focus()
        self.play()
        self.idle_timer = bui.AppTimer(0.5, self.idle_check, repeat=True)

        if self.scanning:
            self.huffman = _Huffman()
            self.scan_cycle = 0
            Thread(target=self.calculate_duration).start()
            self.scan_timer = bui.AppTimer(0.1, self.update_scan_progress, repeat=True)

    def watch(self):
        running = bs.is_in_replay()
        if not self.seen:
            if running:
                self.seen = True
                self.build()
            else:
                self.waited += 0.1
                if self.waited > 30:
                    self.teardown()
            return
        if not running:
            self.teardown()

    def teardown(self):
        self.watch_timer = None
        self.scan_timer = None
        self.exit_timer = None
        self.idle_timer = None
        self.tap_timer = None
        self.cam_timer = None
        self.stop()
        self.stop_focus()
        _ba.set_camera_manual(False)
        self.scrubbing = False
        self.ring_kill()
        self.scrub_clear()
        if self.seek_vid is not None:
            try:
                bui.app.ui_v1.viewers.remove(self.seek_vid)
            except Exception:
                pass
            self.seek_vid = None
        parent = getattr(self, 'parent', None)
        if parent is not None and parent.exists():
            parent.delete()

    def calculate_duration(self):
        import time as pytime

        try:
            total_ms = 0
            last_yield = pytime.time()

            with open(self.path, 'rb') as f:
                f.seek(0, 2)
                file_size = f.tell()
                self.scan_progress[1] = file_size
                f.seek(0)
                compact = _brp_header(f)[0]

                while True:
                    current_pos = f.tell()
                    self.scan_progress[0] = current_pos

                    current_time = pytime.time()
                    if current_time - last_yield > 0.01:
                        pytime.sleep(0.005)
                        last_yield = current_time

                    b_data = f.read(1)
                    if not b_data:
                        break

                    b1, comp_len = b_data[0], 0
                    if b1 < 254:
                        comp_len = b1
                    elif b1 == 254:
                        comp_len = int.from_bytes(f.read(2), 'little')
                    else:
                        comp_len = int.from_bytes(f.read(4), 'little')

                    if comp_len == 0:
                        continue

                    raw_msg = self.huffman.decompress(f.read(comp_len))

                    if not raw_msg or raw_msg[0] != 1:
                        continue

                    total_ms += _brp_scan_ms(raw_msg, compact)

                    self.confirmed_duration_sec = total_ms / 1000

                    if current_pos > 1000:
                        progress_percent = current_pos / file_size
                        if progress_percent > 0:
                            estimated_total_ms = total_ms / progress_percent
                            self.estimated_duration = max(10.0, estimated_total_ms / 1000)
                            if progress_percent >= self.ESTIMATE_MIN_SCAN:
                                self.estimate_ready = True

            self.scan_progress[0] = self.scan_progress[1]
            self.duration_ms = total_ms
            self.duration_sec = total_ms / 1000

        except Exception as e:
            self.duration_ms = 0
            self.duration_sec = 0
        finally:
            self.estimate_ready = True
            self.scanning = False

    def update_scan_progress(self):
        if not self.scanning:
            self.scan_timer = None
            self.dur_label = format_time(self.duration_sec or 0)
            if self.ui_visible:
                bui.imagewidget(self.loading_bar, opacity=0)
                bui.imagewidget(self.main_bar, opacity=0.6)
            self.refresh_time()
            return
        current, total = self.scan_progress
        if total <= 0:
            return
        self.scan_cycle += 1
        if (self.scan_cycle // 10) % 2 == 0 or not self.estimate_ready:
            self.dur_label = f'Scan {int(current / total * 100)}%'
        else:
            self.dur_label = format_time(self.estimated_duration)
        self.refresh_time()
        if self.ui_visible:
            bui.imagewidget(self.loading_bar, size=(current / total * self.progress_width, 6))

    def refresh_time(self):
        if self.ui_visible:
            bui.textwidget(self.time_text, text=f'{self.cur_label} / {self.dur_label}')

    def poke(self):
        self.last_poke = time()

    def idle_check(self):
        busy = self.paused or self.in_cinema or self.scrubbing or self.press is not None
        if self.ui_visible and not busy and time() - self.last_poke > self.HIDE_AFTER:
            self.fade_ui()

    def fade_ui(self):
        if self.fade_timer is not None:
            return
        self.fade_base = {id(self.main_bar): 0.2 if self.scanning else 0.6,
                          id(self.loading_bar): 0.5 if self.scanning else 0,
                          id(self.played_bar): 0.9, id(self.nub): 0.4}
        for bar in self.pause_bars:
            self.fade_base[id(bar)] = 0 if self.paused else 1
        for w, o in zip(self.cam_icons, self.cam_icon_ops()):
            self.fade_base[id(w)] = o
        for w in self.glyph_rects:
            self.fade_base[id(w)] = 0.5
        if self.cam_on:
            for w, o in zip(self.focus_widgets, (0.6, 0.4, 0.9)):
                self.fade_base[id(w)] = o
        self.fade_t0 = time()
        self.fade_timer = bui.AppTimer(0.02, self.fade_step, repeat=True)

    def fade_step(self):
        f = 1 - (time() - self.fade_t0) / self.FADE
        if f <= 0:
            self.finish_fade()
            return
        for w in self.ui_widgets:
            if not w.exists():
                continue
            if w.get_widget_type() == 'text':
                bui.textwidget(w, color=(1, 1, 1, f))
            elif w.get_widget_type() == 'button':
                bui.buttonwidget(
                    w, opacity=f * (1 if (w is not self.cam_btn or self.cam_on) else 0.5), textcolor=(*self.COL15, f))
            else:
                b = self.fade_base.get(id(w), 0.5 if w in self.shades else 1)
                bui.imagewidget(w, opacity=b * f)

    def finish_fade(self):
        self.fade_timer = None
        self.destroy_ui()

    def cancel_fade(self):
        self.fade_timer = None
        self.destroy_ui()
        self.create_ui()

    def create_surface(self):
        width, height = self.screen_size
        _seek_hook()
        self.seek_vid = f'{SEEK_KEY}{id(self)}|{_seek_type_id()}'
        seek_viewer = SeekViewer()
        seek_viewer.player = self
        bui.app.ui_v1.viewers.add(self.seek_vid, seek_viewer)
        bui.imagewidget(
            parent=self.parent,
            position=(0, 0),
            size=(width, height),
            opacity=0.002,
            depiction_key=f'{SEEK_KEY}{id(self)}',
            depiction_take_input=True,
            depiction_backing_color=(0, 0, 0, 0),
            depiction=dataclass_to_json(CharacterViewerDepiction(spaz=SEEK_MARK))
        )

    def glyph_button(self, pos, color, text_color, char, oac, text_scale, repeat=False):
        self.ui_widgets.append(self.create_button(
            p=self.parent, pos=pos, size=(50, 50), color=color, oac=oac, repeat=repeat
        ))
        white = bui.gettexture('white')
        bx, by = pos
        t = 5
        two = len(char) > 1

        def rect(x, y, w, h):
            r = bui.imagewidget(
                parent=self.parent, texture=white, color=text_color, opacity=0.5,
                position=(bx + x, by + y), size=(w, h))
            self.ui_widgets.append(r)
            self.glyph_rects.append(r)

        sign = 14 if two else 26
        total = sign + (t + 3 * t if two else 0)
        x0 = (50 - total) / 2
        rect(x0, 25 - t / 2, sign, t)
        if char[0] == '+':
            half = (sign - t) / 2
            rect(x0 + sign / 2 - t / 2, 25 + t / 2, t, half)
            rect(x0 + sign / 2 - t / 2, 25 - t / 2 - half, t, half)
        if two:
            dx = x0 + sign + t
            def row(r): return 25 + 2.5 * t - t * (r + 1)
            rect(dx, row(0), 3 * t, t)
            rect(dx, row(1), t, t)
            rect(dx, row(2), 3 * t, t)
            rect(dx + 2 * t, row(3), t, t)
            rect(dx, row(4), 3 * t, t)

    def image_button(self, pos, color, texture, tint, inset, size, oac):
        btn = self.create_button(
            p=self.parent, pos=pos, size=(50, 50), color=color, oac=oac
        )
        self.ui_widgets.append(btn)
        self.ui_widgets.append(bui.imagewidget(
            parent=self.parent,
            texture=bui.gettexture(texture),
            color=tint,
            position=(pos[0] + inset, pos[1] + inset),
            size=(size, size)
        ))
        return btn

    def create_ui(self):
        self.ui_visible = True
        self.poke()
        widgets = self.ui_widgets.append
        width, height = self.screen_size
        parent = self.parent
        black = bui.gettexture('black')
        white = bui.gettexture('white')
        row = 12
        self.progress_width = width - 2 * self.BAR_X

        self.shades = [
            bui.imagewidget(parent=parent, texture=black, position=(
                0, height - 70), size=(width, 72), opacity=0.5),
            bui.imagewidget(parent=parent, texture=black, position=(
                0, -2), size=(width, 127), opacity=0.5)
        ]
        [widgets(w) for w in self.shades]
        widgets(bui.textwidget(
            parent=parent,
            position=(self.BAR_X + (1.1 - 1) / 2 * (width - 190), height - 60),
            size=(width - 190, 50),
            h_align='left',
            v_align='center',
            text=os.path.basename(self.path),
            color=self.COL15,
            scale=1.1,
            maxwidth=width - 190
        ))

        widgets(self.create_button(
            p=parent,
            pos=(width - 80, height - 60),
            size=(50, 50),
            color=self.COL14,
            textcolor=self.COL15,
            label=bui.SpecialChar.CLOSE.value,
            oac=self.exit
        ))
        [widgets(w) for w in self.cam_button()]
        if self.cam_on:
            [widgets(w) for w in self.focus_panel()]

        self.main_bar = bui.imagewidget(
            parent=parent,
            texture=white,
            size=(self.progress_width, 6),
            position=(self.BAR_X, self.BAR_Y),
            opacity=0.2 if self.scanning else 0.6,
            color=self.COL8
        )
        widgets(self.main_bar)
        scanned = self.scan_progress[0] / self.scan_progress[1] * \
            self.progress_width if self.scanning else 0
        self.loading_bar = bui.imagewidget(
            parent=parent,
            texture=white,
            size=(scanned, 6),
            position=(self.BAR_X, self.BAR_Y),
            opacity=0.5 if self.scanning else 0,
            color=self.COL18
        )
        widgets(self.loading_bar)
        self.played_bar = bui.imagewidget(
            parent=parent,
            texture=white,
            size=(0, 6),
            position=(self.BAR_X, self.BAR_Y),
            opacity=0.9,
            color=self.COL15
        )
        widgets(self.played_bar)
        self.nub_pos = (self.BAR_X - 25, self.BAR_Y - 22)
        self.nub = bui.imagewidget(
            parent=parent,
            texture=bui.gettexture('circle'),
            size=(50, 50),
            position=self.nub_pos,
            opacity=0.4,
            color=self.COL15
        )
        widgets(self.nub)

        pos = (self.BAR_X, row)
        self.pause_btn = self.create_button(
            p=parent, pos=pos, size=(50, 50), color=self.COL14, textcolor=self.COL15,
            text_scale=1.2, oac=self.toggle_pause
        )
        widgets(self.pause_btn)
        self.pause_bars = []
        for dx in (17, 28):
            bar = bui.imagewidget(
                parent=parent, texture=white, color=self.COL15,
                position=(pos[0] + dx, pos[1] + 15), size=(6, 20)
            )
            self.pause_bars.append(bar)
            widgets(bar)

        for i, (txt, direction) in enumerate([('-5', -1), ('+5', 1)]):
            self.glyph_button(
                (self.BAR_X + 60 + 60 * i, row), self.COL14, self.COL15,
                txt, CallPartial(self.seek, direction), 1.0, repeat=True
            )

        self.time_text = bui.textwidget(
            parent=parent,
            position=(215, row),
            size=(235, 50),
            h_align='left',
            v_align='center',
            color=self.COL15,
            text=f'{self.cur_label} / {self.dur_label}',
            maxwidth=235
        )
        widgets(self.time_text)

        for x, txt, direction in [(width - 200, '-', -1), (width - 80, '+', 1)]:
            self.glyph_button(
                (x, row), self.COL14, self.COL15,
                txt, CallPartial(self.change_speed, direction), 1.5, repeat=True
            )
        self.speed_text = bui.textwidget(
            parent=parent,
            position=(width - 150, row),
            size=(70, 50),
            h_align='center',
            v_align='center',
            color=self.COL15,
            text=f'{self.speed:g}x',
            maxwidth=60
        )
        widgets(self.speed_text)

        self.toggle_pause(dry=True)
        self.update_progress_ui()

    def look(self):
        self.destroy_ui()
        self.in_cinema = True
        self.look_backup = self.camera_look
        self.pos_backup = _ba.get_camera_position()
        self.manual_backup = self.manual_zoom
        self.create_cinema_sensors()
        self.create_cinema_ui()
        self.create_cinema_button()
        self.create_cinema_indicator()

    def update_look(self, dx, dy):
        origin = self.camera_look or _ba.get_camera_target()
        scale = 0.7 * self.camera_zoom
        self.camera_look = new_look = (origin[0] + dx * scale, origin[1] + dy * scale, origin[2])
        0 if self.cinema_mode else bui.textwidget(self.cinema_text, text=str(round_tuple(new_look)))
        self.camera_pos = _ba.get_camera_position()
        if self.camera_zoom != 1:
            self.manual_zoom = True
        self.camera_zoom = 1

    def start_focus(self):
        self.focus_timer = bui.AppTimer(0.01, self.focus, repeat=True)

    def focus(self):
        _ba.set_camera_target(*self.camera_look) if self.camera_look else 0

    def stop_focus(self):
        self.focus_timer = None

    def save_cinema(self):
        self.exit_cinema()

    def exit_cinema(self):
        self.destroy_cinema()
        self.in_cinema = False
        self.create_ui()

    def create_cinema_sensors(self):
        width, height = bui.get_virtual_screen_size()
        tile = 50
        cols = int(width / tile)
        rows = int(height / tile)
        half_cols = cols / 2
        half_rows = rows / 2
        [self.cinema_widgets.append(bui.buttonwidget(
            parent=self.parent,
            size=(tile, tile),
            position=(i * tile, j * tile),
            texture=bui.gettexture('empty'),
            enable_sound=False,
            on_activate_call=CallPartial(self.update_look, i - half_cols, j - half_rows),
            label='',
            repeat=True
        ))
            for i in range(cols)
            for j in range(rows)]

    def create_cinema_ui(self):
        widgets = self.cinema_ui_widgets.append
        widgets(bui.imagewidget(
            parent=self.parent,
            position=(0, 3),
            color=self.COL14,
            opacity=0.4,
            texture=bui.gettexture('white'),
            size=(232, 190)
        ))

        widgets(self.create_button(
            p=self.parent,
            pos=(14, 50),
            size=(204, 30),
            label='Target Players',
            color=self.COL14,
            textcolor=self.COL15,
            oac=self.target_players
        ))
        widgets(self.create_button(
            p=self.parent,
            pos=(10, 90),
            color=self.COL14,
            label='Cancel',
            size=(99, 30),
            textcolor=self.COL15,
            oac=self.cancel_cinema
        ))
        widgets(self.create_button(
            p=self.parent,
            pos=(123, 90),
            color=self.COL14,
            label='Save',
            size=(99, 30),
            textcolor=self.COL15,
            oac=self.save_cinema
        ))

        widgets(bui.textwidget(
            parent=self.parent,
            position=(90, 160),
            color=self.COL15,
            text='Currently looking at:',
            h_align='center',
            maxwidth=220
        ))
        self.cinema_text = bui.textwidget(
            parent=self.parent,
            position=(90, 130),
            color=self.COL14,
            h_align='center',
            text=str(round_tuple(self.camera_look) if self.camera_look else 'players')
        )
        widgets(self.cinema_text)

        widgets(bui.imagewidget(
            parent=self.parent,
            position=(0, 200),
            color=self.COL14,
            opacity=0.4,
            texture=bui.gettexture('white'),
            size=(232, 110)
        ))
        widgets(bui.textwidget(
            parent=self.parent,
            position=(90, 240),
            text='Longpress anywhere\nto look around. Tap on \nsomething to look at it.\nPause for calmer control!',
            h_align='center',
            v_align='center',
            maxwidth=225,
            max_height=105
        ))

        width, height = bui.get_virtual_screen_size()
        crosshair = 20
        [widgets(bui.imagewidget(
            parent=self.parent,
            position=(width / 2, height / 2 - crosshair / 2 + crosshair *
                      0.1) if i else (width / 2 - crosshair / 2, height / 2 + crosshair * 0.1),
            size=(3, crosshair * 1.15) if i else (crosshair * 1.15, 3),
            color=self.COL1,
            texture=bui.gettexture('white')
        )) for i in [0, 1]]

        offset = 60
        for j in range(2):
            widgets(bui.imagewidget(
                parent=self.parent,
                texture=bui.gettexture('white'),
                color=self.COL1,
                position=(width / 2 + [-offset, offset - crosshair][j], height / 2 + offset),
                size=(crosshair * 1.1, 3)
            ))

        for j in range(2):
            widgets(bui.imagewidget(
                parent=self.parent,
                texture=bui.gettexture('white'),
                color=self.COL1,
                position=(width / 2 + offset, height / 2 +
                          [offset - crosshair, -offset + crosshair * 0.3][j]),
                size=(3, crosshair * +1.1)
            ))

        for j in range(2):
            widgets(bui.imagewidget(
                parent=self.parent,
                texture=bui.gettexture('white'),
                color=self.COL1,
                position=(width / 2 + [-offset, offset - crosshair][j],
                          height / 2 - crosshair / 2 - offset + crosshair * 0.8),
                size=(crosshair * 1.1, 3)
            ))

        for j in range(2):
            widgets(bui.imagewidget(
                parent=self.parent,
                texture=bui.gettexture('white'),
                color=self.COL1,
                position=(width / 2 - offset, height / 2 +
                          [offset - crosshair, -offset + crosshair * 0.3][j]),
                size=(3, crosshair * 1.1)
            ))

    def destroy_cinema_ui(self):
        [w.delete() for w in self.cinema_ui_widgets]

    def toggle_cinema_hide(self):
        if getattr(self, 'cinema_busy', 0):
            return
        self.cinema_mode = not self.cinema_mode
        self.cinema_busy = True
        if self.cinema_mode:
            self.animate_cinema(204, 14, -1)
            bui.buttonwidget(self.cinema_button, label='Show')
            self.destroy_cinema_ui()
        else:
            bui.buttonwidget(self.cinema_button, texture=bui.gettexture('white'))
            self.animate_cinema(36, 7, 1)
            bui.imagewidget(self.cinema_indicator, opacity=0)

    def create_cinema_indicator(self):
        self.cinema_indicator = bui.imagewidget(
            parent=self.parent,
            position=(7, 8),
            color=self.COL14,
            opacity=0,
            size=(36, 33),
            texture=bui.gettexture('white')
        )
        self.cinema_widgets.append(self.cinema_indicator)

    def create_cinema_button(self):
        self.cinema_button = self.create_button(
            p=self.parent,
            pos=(14, 10),
            color=self.COL14,
            label='Cinema Mode',
            size=(204, 30),
            textcolor=self.COL15,
            oac=self.toggle_cinema_hide
        )
        self.cinema_widgets.append(self.cinema_button)

    def animate_cinema(self, width_val, x_val, direction):
        width_val += (163 / 35) * direction
        x_val += 0.2 * direction
        bui.buttonwidget(self.cinema_button, size=(width_val, 30), position=(x_val, 10))
        if not (14 >= x_val >= 7):
            self.cinema_busy = False
            if self.cinema_mode:
                bui.buttonwidget(self.cinema_button, texture=bui.gettexture('empty'))
                bui.imagewidget(self.cinema_indicator, opacity=0.4)
            else:
                self.create_cinema_ui()
                self.cinema_button.delete()
                self.create_cinema_button()
                bui.buttonwidget(self.cinema_button, label='Cinema Mode')
            return
        bui.apptimer(0.004, CallPartial(self.animate_cinema, width_val, x_val, direction))

    def destroy_cinema(self):
        self.destroy_cinema_ui()
        [w.delete() for w in self.cinema_widgets]

    def target_players(self):
        self.camera_look = None
        bui.textwidget(self.cinema_text, text='players')
        if self.camera_zoom != 1 or self.manual_zoom:
            self.camera_zoom = 1
            self.manual_zoom = False
            _ba.set_camera_manual(False)

    def cancel_cinema(self):
        self.camera_look = self.look_backup
        self.camera_pos = self.pos_backup
        self.manual_zoom = self.manual_backup
        if self.camera_zoom != 1 or self.manual_zoom:
            _ba.set_camera_manual(True)
            _ba.set_camera_position(*self.camera_pos)
        self.exit_cinema()

    def destroy_ui(self):
        self.fade_timer = None
        self.ui_visible = False
        [w.delete() for w in self.get_deletable_widgets()]
        self.ui_widgets.clear()
        self.glyph_rects.clear()

    def get_deletable_widgets(self):
        return self.ui_widgets

    def toggle_pause(self, dry=False, silent=False):
        if not dry:
            self.paused = not self.paused
        if self.ui_visible:
            bui.buttonwidget(
                self.pause_btn, label=bui.SpecialChar.PLAY_BUTTON.value if self.paused else '')
            for bar in self.pause_bars:
                bui.imagewidget(bar, opacity=0 if self.paused else 1)
        if not dry:
            if self.paused:
                self.stop()
                bs.pause_replay()
            else:
                self.play()
                bs.resume_replay()
            self.poke()

    def fix_pause(self):
        if not self.paused:
            return
        self.toggle_pause(silent=True)
        bui.apptimer(0.02, CallPartial(self.toggle_pause, silent=True))

    def update_clock(self):
        current = time()
        elapsed = current - self.real_time
        self.real_time = current
        self.replay_time += elapsed * self.speed

    def change_speed(self, direction):
        bs.set_replay_speed_exponent(bs.get_replay_speed_exponent() + direction)
        new_exp = bs.get_replay_speed_exponent()
        self.speed = 2 ** new_exp
        if self.ui_visible:
            bui.textwidget(self.speed_text, text=f'{self.speed:g}x')
        label = 'Snail Mode' if self.speed <= 0.125 else 'Slow Motion' if self.speed < 1 else 'Quake Pro' if self.speed >= 8 else 'Fast Motion' if self.speed > 1 else 'Normal Speed'

    def play(self):
        self.real_time = time()
        self.update_clock()
        self.start_progress_timer()
        self.clock_timer = bui.AppTimer(self.TICK, self.update_clock, repeat=True)

    def stop(self):
        self.clock_timer = None
        self.stop_progress_timer()

    def stop_progress_timer(self):
        self.progress_timer = None

    def start_progress_timer(self):
        self.progress_timer = bui.AppTimer(self.TICK, self.update_progress_ui, repeat=True)

    def seek(self, direction):
        if not self.check_can_seek():
            return
        label = ['Forward by', 'Rewind by'][direction == -1]
        amount = direction * 5

        new_time = (self.replay_time - self.start_time) + amount

        if not self.scanning:
            max_duration = self.duration_sec
        else:
            max_duration = self.estimated_duration if self.estimate_ready else None

        if (max_duration is not None and new_time >= max_duration) or (new_time <= 0):
            self.loop()
        else:
            self.start_time = self.replay_time - new_time
            self.reset_replay()
            bs.seek_replay(new_time)

        self.real_time = time()
        self.fix_pause()
        amount = abs(round(amount, 2))

    def check_can_seek(self):
        if self.can_seek:
            return True
        show_warning(
            f"Can't seek: this replay is from an older version (protocol {self.protocol}) and BombSquad 1.8 can't seek it")
        return False

    RING_SIZE = 90
    FOV = 40.0
    PAD_D = 84.0
    PAD_C = (60.0, 183.0)
    PAD_TRAVEL = 0.3 * 84.0

    RING = 44.0
    RT = 0.18
    LONG = 0.5
    rg = None
    rt = None

    def ring_down(self, x, y):
        width, height = self.screen_size
        c = (min(max(x, 0.0), 1.0) * width, min(max(y, 0.0), 1.0) * height)
        r = self.rg
        if r is None:
            self.rg = {'c': list(c), 'g': c, 'a': 0.0, 'd': 1, 'w': None, 's': 1.0}
        else:
            r.update(g=c, d=1, s=1.0)
        if self.rt is None:
            self.rt = bui.AppTimer(1 / 60, self.ring_step, repeat=True)

    def ring_move(self, x, y):
        r = self.rg
        if r is not None and r['d'] > 0:
            width, height = self.screen_size
            r['g'] = (min(max(x, 0.0), 1.0) * width, min(max(y, 0.0), 1.0) * height)

    def ring_up(self):
        if self.rg is not None:
            self.rg['d'] = -1

    def ring_kill(self):
        self.rt = None
        r, self.rg = self.rg, None
        w = r and r['w']
        if w is not None and w.exists():
            w.delete()

    def ring_step(self):
        r = self.rg
        if r is None:
            self.ring_kill()
            return
        r['a'] = min(1.0, max(0.0, r['a'] + r['d'] / 60.0 / self.RT))
        if r['d'] < 0 and r['a'] <= 0.0:
            self.ring_kill()
            return
        c, g = r['c'], r['g']
        c[0] += (g[0] - c[0]) * 0.35
        c[1] += (g[1] - c[1]) * 0.35
        pr = self.cam_pr
        if r['d'] > 0 and pr and not pr['drag']:
            p = min(1.0, (time() - pr['t']) / self.LONG)
            e = p * p * (3.0 - 2.0 * p)
            r['s'] += (1.0 - 0.45 * e - r['s']) * 0.35
        else:
            r['s'] += (1.0 - r['s']) * 0.25
        e = 1.0 - (1.0 - r['a']) ** 3
        sz = self.RING * r['s'] * (1.3 - 0.3 * e)
        pos = (c[0] - sz / 2, c[1] - sz / 2)
        w = r['w']
        if w is not None and w.exists():
            bui.imagewidget(w, position=pos, size=(sz, sz), opacity=0.9 * e)
        elif self.parent.exists():
            r['w'] = bui.imagewidget(
                parent=self.parent, texture=bui.gettexture('circleOutline'),
                position=pos, size=(sz, sz), color=(1.0, 1.0, 1.0), opacity=0.9 * e)

    def cam_icon_ops(self):
        return (0.9, 0.8) if self.cam_on else (0.45, 0.4)

    CAM_Y = 132

    def cam_button(self):
        width = self.screen_size[0]
        cx, cy = width - 80, self.CAM_Y
        self.cam_btn = self.create_button(
            p=self.parent, pos=(cx, cy), size=(50, 50), color=self.COL14,
            opacity=1 if self.cam_on else 0.5, oac=self.toggle_cam
        )
        bo, to = self.cam_icon_ops()
        tex = bui.gettexture('circle')
        self.cam_icons = []
        for d, col, o in ((34, self.PAD_GREY, bo), (17, (0, 0, 0), to)):
            self.cam_icons.append(bui.imagewidget(
                parent=self.parent, texture=tex, color=col, opacity=o,
                position=(cx + 25 - d / 2, cy + 25 - d / 2), size=(d, d)))
        self.cam_widgets = [self.cam_btn, *self.cam_icons]
        return self.cam_widgets

    def focus_geom(self):
        width, height = self.screen_size
        y0 = self.CAM_Y + 54
        return width - 80, y0, min(130, height - 64 - y0)

    def focus_span(self):
        x0, y0, h = self.focus_geom()
        return y0 + 24, y0 + h - 12

    def focus_panel(self):
        x0, y0, h = self.focus_geom()
        white = bui.gettexture('white')
        if self.cam_man:
            d = sqrt(sum((self.gt[i] - self.gp[i]) ** 2 for i in range(3)))
        else:
            p, t = _ba.get_camera_position(), _ba.get_camera_target()
            d = sqrt(sum((t[i] - p[i]) ** 2 for i in range(3)))
        self.focus_frac = min(max(log(max(d, 2.0) / 2.0) / log(40.0), 0.0), 1.0)
        bg = bui.imagewidget(parent=self.parent, texture=white, color=self.COL14,
                             opacity=0.6, position=(x0, y0), size=(50, h))
        lo, hi = self.focus_span()
        track = bui.imagewidget(parent=self.parent, texture=white, color=self.COL15,
                                opacity=0.4, position=(x0 + 23.5, lo), size=(3, hi - lo))
        label = bui.textwidget(parent=self.parent, position=(x0, y0), size=(50, 24),
                               h_align='center', v_align='center', scale=0.5,
                               color=self.COL15, text='Focus', maxwidth=46)
        self.focus_knob = bui.imagewidget(parent=self.parent, texture=bui.gettexture('circle'),
                                          color=self.COL15, opacity=0.9,
                                          position=(x0 + 15, 0), size=(20, 20))
        self.focus_widgets = [bg, track, self.focus_knob, label]
        self.focus_draw()
        return self.focus_widgets

    def focus_draw(self):
        if self.focus_knob.exists():
            lo, hi = self.focus_span()
            bui.imagewidget(self.focus_knob, position=(
                self.focus_geom()[0] + 15, lo + self.focus_frac * (hi - lo) - 10))

    def focus_hit(self, x, y):
        width, height = self.screen_size
        x0, y0, h = self.focus_geom()
        px, py = x * width, y * height
        return x0 <= px <= x0 + 50 and y0 <= py <= y0 + h

    def focus_set(self, y):
        lo, hi = self.focus_span()
        self.focus_frac = min(max((y * self.screen_size[1] - lo) / (hi - lo), 0.0), 1.0)
        dist = 2.0 * 40.0 ** self.focus_frac
        f = self._n([self.gt[i] - self.gp[i] for i in range(3)])
        self.gt = [self.gp[i] + f[i] * dist for i in range(3)]
        self.focus_draw()

    def cam_reset(self):
        self.cam_man = False
        self.cam_timer = None
        self.camera_look = None
        self.cam_pr = None
        self.focus_active = False
        _ba.set_camera_manual(False)

    def toggle_cam(self):
        self.cam_on = not self.cam_on
        old = self.cam_widgets + self.focus_widgets
        ids = {id(w) for w in old}
        self.ui_widgets[:] = [w for w in self.ui_widgets if id(w) not in ids]
        for w in old:
            if w.exists():
                w.delete()
        self.cam_widgets, self.focus_widgets = [], []
        if self.cam_on:
            self.pad_make()
        else:
            self.pad_kill()
            self.ring_kill()
            self.cam_reset()
        if self.ui_visible:
            self.ui_widgets.extend(self.cam_button())
            if self.cam_on:
                self.ui_widgets.extend(self.focus_panel())

    def ring_allowed(self, x, y):
        if not self.cam_on:
            return False
        if self.ui_visible and self.fade_timer is None:
            py = y * self.screen_size[1]
            return self.BOTTOM_BAR <= py <= self.screen_size[1] - 70
        return True

    def cam_start(self):
        if self.cam_man:
            return
        self.cam_man = True
        self.camera_look = None
        _ba.set_camera_manual(True)
        self.cp = list(_ba.get_camera_position())
        self.ct = list(_ba.get_camera_target())
        self.gp, self.gt = list(self.cp), list(self.ct)
        self.cam_timer = bui.AppTimer(1 / 60, self.cam_step, repeat=True)

    @staticmethod
    def _n(v):
        l = sqrt(v[0] * v[0] + v[1] * v[1] + v[2] * v[2]) or 1.0
        return [v[0] / l, v[1] / l, v[2] / l]

    def cam_step(self):
        v = self.pad_v
        if v and v[0] * v[0] + v[1] * v[1] >= 1e-4:
            f = self._n([self.gt[i] - self.gp[i] for i in range(3)])
            r = self._n([-f[2], 0.0, f[0]])
            k = 8.4 / 60.0
            mv = [(f[i] * v[1] + r[i] * v[0]) * k for i in range(3)]
            self.gp = [self.gp[i] + mv[i] for i in range(3)]
            self.gt = [self.gt[i] + mv[i] for i in range(3)]
        moved = False
        for cur, goal in ((self.cp, self.gp), (self.ct, self.gt)):
            for i in range(3):
                d = goal[i] - cur[i]
                if abs(d) > 1e-4:
                    cur[i] += d * 0.18
                    moved = True
        if moved:
            _ba.set_camera_position(*self.cp)
            _ba.set_camera_target(*self.ct)

    def cam_press(self, x, y):
        self.cam_start()
        d = [self.gt[i] - self.gp[i] for i in range(3)]
        dist = sqrt(sum(c * c for c in d)) or 1.0
        self.cam_pr = {
            'x': x, 'y': y, 't': time(), 'drag': False, 'dist': dist,
            'yaw': atan2(d[0], d[2]),
            'pitch': asin(max(-1.0, min(1.0, d[1] / dist))),
        }

    def cam_drag(self, x, y):
        pr = self.cam_pr
        if not pr:
            return
        dx, dy = x - pr['x'], y - pr['y']
        if not pr['drag']:
            if dx * dx + dy * dy < 0.0004:
                return
            pr['drag'] = True
        width, height = self.screen_size
        half = tan(radians(self.FOV) / 2)
        hf = 2 * atan2(half * width / height, 1.0)
        vf = radians(self.FOV)
        yaw = pr['yaw'] + dx * hf
        pitch = max(-1.4, min(1.4, pr['pitch'] - dy * vf))
        d = pr['dist']
        self.gt = [
            self.gp[0] + d * sin(yaw) * cos(pitch),
            self.gp[1] + d * sin(pitch),
            self.gp[2] + d * cos(yaw) * cos(pitch),
        ]

    def pad_make(self):
        if self.pad_base is not None and self.pad_base.exists():
            return
        tex = bui.gettexture('circle')
        D, (cx, cy) = self.PAD_D, self.PAD_C
        self.pad_base = bui.imagewidget(
            parent=self.parent, texture=tex, color=self.PAD_GREY, opacity=0.35,
            position=(cx - D / 2, cy - D / 2), size=(D, D))
        self.pad_thumb = bui.imagewidget(
            parent=self.parent, texture=tex, color=(0, 0, 0), opacity=0.35,
            position=(cx - D / 4, cy - D / 4), size=(D / 2, D / 2))

    def pad_kill(self):
        self.pad_active = False
        self.pad_v = None
        for w in (self.pad_base, self.pad_thumb):
            if w is not None and w.exists():
                w.delete()
        self.pad_base = self.pad_thumb = None

    def pad_hit(self, x, y):
        width, height = self.screen_size
        cx, cy = self.PAD_C
        return ((x * width - cx) ** 2 + (y * height - cy) ** 2) ** 0.5 <= self.PAD_D / 2 + 4.0

    def pad_set(self, x, y):
        width, height = self.screen_size
        cx, cy = self.PAD_C
        sx = (x * width - cx) / self.PAD_TRAVEL
        sy = (y * height - cy) / self.PAD_TRAVEL
        n = (sx * sx + sy * sy) ** 0.5
        if n > 1.0:
            sx, sy = sx / n, sy / n
        self.pad_v = (sx, sy)
        self.pad_draw(sx, sy)

    def pad_draw(self, sx, sy):
        w = self.pad_thumb
        if w is not None and w.exists():
            r = self.PAD_D / 4
            bui.imagewidget(w, position=(self.PAD_C[0] + sx * self.PAD_TRAVEL - r,
                                         self.PAD_C[1] + sy * self.PAD_TRAVEL - r))

    def pad_end(self):
        self.pad_active = False
        self.pad_v = None
        self.pad_draw(0.0, 0.0)

    def touch_down(self, x, y):
        self.poke()
        if self.cam_on and self.ui_visible and self.focus_hit(x, y):
            self.focus_active = True
            self.cam_start()
            self.focus_set(y)
            return
        cam = self.ring_allowed(x, y)
        self.tap_show = not self.ui_visible
        if cam:
            if self.ui_visible and self.fade_timer is None:
                self.fade_ui()
        elif self.fade_timer is not None:
            self.cancel_fade()
        self.ring_ok = cam
        if cam and self.pad_hit(x, y):
            self.ring_ok = False
            self.pad_active = True
            self.cam_start()
            self.pad_set(x, y)
            return
        if cam:
            self.ring_down(x, y)
            self.cam_press(x, y)
        self.press = (x, y, time())
        self.moved = False
        self.scrub_press(x, y)

    def tap(self, x):
        self.single_tap()

    def single_tap(self):
        self.tap_timer = None
        if self.in_cinema:
            return
        if self.cam_on and self.ring_ok and not self.tap_show:
            return
        if self.ui_visible and self.fade_timer is None:
            self.fade_ui()
        else:
            self.cancel_fade() if self.fade_timer is not None else self.create_ui()

    def touch_move(self, x, y):
        self.poke()
        if self.focus_active:
            self.focus_set(y)
            return
        if self.pad_active:
            self.pad_set(x, y)
            return
        if self.ring_ok and self.cam_on:
            self.ring_move(x, y)
            self.cam_drag(x, y)
        self.scrub_drag(x, y)
        if self.press is not None:
            width, height = self.screen_size
            if abs(x - self.press[0]) * width > 20 or abs(y - self.press[1]) * height > 20:
                self.moved = True

    def touch_up(self):
        self.ring_up()
        self.cam_pr = None
        if self.focus_active:
            self.focus_active = False
            self.poke()
            return
        if self.pad_active:
            self.pad_end()
            self.press = None
            self.poke()
            return
        was_scrubbing = self.scrubbing
        self.scrub_release()
        press, self.press = self.press, None
        self.poke()
        if press is not None and not was_scrubbing and not self.moved and time() - press[2] < 0.4:
            self.tap(press[0])

    def scrub_basis(self):
        if self.scanning:
            return self.estimated_duration if self.estimate_ready else None
        return self.duration_sec or None

    def scrub_press(self, x, y):
        if not self.ui_visible:
            return
        width, height = self.screen_size
        px, py = x * width, y * height
        if not (self.BAR_X - 20 <= px <= self.BAR_X + self.progress_width + 20 and 60 <= py <= 118):
            return
        if not self.check_can_seek():
            return
        if self.scrub_basis() is None:
            return
        self.scrubbing = True
        white = bui.gettexture('black')
        self.scrub_widgets = [
            bui.imagewidget(parent=self.parent, texture=white,
                            opacity=0.6, size=(84, 24), position=(0, 114)),
            bui.textwidget(parent=self.parent, h_align='center', v_align='center', color=self.COL15,
                           scale=0.8, maxwidth=80, position=(0, 114), size=(84, 24), text=''),
        ]
        self.scrub_drag(x, y)

    def scrub_drag(self, x, y):
        if not self.scrubbing:
            return
        frac = min(max((x * self.screen_size[0] - self.BAR_X) / self.progress_width, 0.0), 1.0)
        self.scrub_frac = frac
        self.cur_label = format_time(frac * self.scrub_basis())
        if self.scrub_widgets:
            cx = min(max(self.BAR_X + frac * self.progress_width, 42), self.screen_size[0] - 42)
            bui.imagewidget(self.scrub_widgets[0], position=(cx - 42, 114))
            bui.textwidget(self.scrub_widgets[1], position=(cx - 42, 114), text=self.cur_label)
        try:
            self.set_progress(frac)
            bui.imagewidget(self.nub, opacity=0.8)
            self.refresh_time()
        except ReferenceError:
            pass

    def set_progress(self, frac):
        width = frac * self.progress_width
        bui.imagewidget(self.nub, position=(self.nub_pos[0] + width, self.nub_pos[1]))
        bui.imagewidget(self.played_bar, size=(width, 6))

    def scrub_release(self):
        if not self.scrubbing:
            return
        self.scrubbing = False
        self.scrub_clear()
        try:
            bui.imagewidget(self.nub, opacity=0.4)
        except ReferenceError:
            pass
        self.jump(self.scrub_frac)

    def scrub_clear(self):
        for w in self.scrub_widgets:
            if w.exists():
                w.delete()
        self.scrub_widgets = []

    def jump(self, percent):
        if not self.check_can_seek():
            return
        if self.scanning and not self.estimate_ready:
            return
        if self.scanning:
            target_time = self.estimated_duration * percent
        else:
            target_time = self.duration_sec * percent

        self.start_time = self.replay_time - target_time
        self.reset_replay()
        bs.seek_replay(target_time)
        self.real_time = time()
        self.fix_pause()

    def exit(self):
        self.confirm_exit()

    def confirm_exit(self):
        bui.fade_screen(0, time=0.75, endcall=CallPartial(bui.fade_screen, 1, time=0.75))
        bui.getsound('deek').play()
        return_to_menu()
        self.stop()
        self.stop_focus()
        self.exit_timer = None
        _ba.set_camera_manual(False)

    def update_progress_ui(self):
        if self.scrubbing:
            return
        elapsed = self.replay_time - self.start_time
        basis = self.scrub_basis()
        if basis and elapsed >= basis:
            self.loop()
            elapsed = 0
        if not self.ui_visible:
            return
        self.cur_label = format_time(max(elapsed, 0))
        try:
            self.set_progress(max(min(elapsed / basis, 1.0), 0.0) if basis else 0.0)
            self.refresh_time()
        except ReferenceError:
            pass

    def reset_replay(self):
        bs.seek_replay(-10 ** 10)

    def loop(self):
        self.start_time = self.replay_time = 0
        self.reset_replay()

    def create_button(self, label='', p=None, oac=None, pos=None, texture='white', **kwargs):
        return bui.buttonwidget(
            parent=p,
            on_activate_call=lambda: (self.poke(), oac()),
            position=pos,
            label=label,
            texture=bui.gettexture(texture),
            enable_sound=False,
            **kwargs
        )


def return_to_menu(): return bui.app.classic.return_to_main_menu_session_gracefully(reset_ui=False)
def show_warning(text): return (bui.getsound('block').play()
                                or 1) and bui.screenmessage(text, color=(1, 1, 0))


def format_time(seconds): return strftime('%H:%M:%S', gmtime(seconds))
def get_overlay_stack(): return bui.get_special_widget('overlay_stack')
def round_tuple(tup): return type(tup)([round(val, 1) for val in tup])


# pybrp
def Z(_): return [0]*_


def G_FREQS(): return [
    101342, 9667, 3497, 1072, 0, 3793, *Z(2), 2815, 5235, *Z(3), 3570, *Z(3),
    1383, *Z(3), 2970, *Z(2), 2857, *Z(8), 1199, *Z(30),
    1494, 1974, *Z(12), 1351, *Z(122), 1475, *Z(65)
]


class _Huffman:
    class _N:
        def __init__(self):
            self.l, self.r, self.p, self.f = -1, -1, 0, 0

    def __init__(self):
        self.nodes = [self._N()for _ in range(511)]
        gf = G_FREQS()
        for i in range(256):
            self.nodes[i].f = gf[i]
        nc = 256
        while nc < 511:
            s1, s2 = -1, -1
            i = 0
            while self.nodes[i].p != 0:
                i += 1
            s1 = i
            i += 1
            while self.nodes[i].p != 0:
                i += 1
            s2 = i
            i += 1
            while i < nc:
                if self.nodes[i].p == 0:
                    if self.nodes[s1].f > self.nodes[s2].f:
                        if self.nodes[i].f < self.nodes[s1].f:
                            s1 = i
                    elif self.nodes[i].f < self.nodes[s2].f:
                        s2 = i
                i += 1
            self.nodes[nc].f = self.nodes[s1].f+self.nodes[s2].f
            self.nodes[s1].p = self.nodes[s2].p = nc-255
            self.nodes[nc].r, self.nodes[nc].l = s1, s2
            nc += 1
    _T = None

    def _tables(self):
        T = type(self)._T
        if T is not None:
            return T
        nodes = self.nodes

        def one(w, pos):
            if pos >= 16:
                return None
            if (w >> pos) & 1:
                n, q = 510, pos + 1
                while n >= 256:
                    if q >= 16:
                        return None
                    n = nodes[n].l if not (w >> q) & 1 else nodes[n].r
                    q += 1
                return n, q
            if pos + 9 > 16:
                return None
            return (w >> (pos + 1)) & 255, pos + 9
        M, ML = [b''] * 65536, [0] * 65536
        for w in range(65536):
            pos, syms = 0, bytearray()
            while True:
                r = one(w, pos)
                if r is None:
                    break
                syms.append(r[0])
                pos = r[1]
            M[w], ML[w] = bytes(syms), pos
        type(self)._T = T = (M, ML)
        return T

    def decompress(self, src):
        if not src:
            return b''
        rem, comp = src[0] & 15, src[0] >> 7
        if not comp:
            return src
        bl = (len(src) - 1) * 8 - rem
        p = src[1:] + b'\0\0\0'
        M, ML = self._tables()
        out = bytearray()
        bit = 0
        lim = bl - 16
        while bit <= lim:
            bi = bit >> 3
            w = ((p[bi] | p[bi+1] << 8 | p[bi+2] << 16) >> (bit & 7)) & 0xFFFF
            out += M[w]
            bit += ML[w]
        nodes = self.nodes
        while bit < bl:
            if (p[bit >> 3] >> (bit & 7)) & 1:
                bit += 1
                n = 510
                while n >= 256:
                    if bit >= bl:
                        raise ValueError("Incomplete Huffman code")
                    n = nodes[n].l if not (p[bit >> 3] >> (bit & 7)) & 1 else nodes[n].r
                    bit += 1
                out.append(n)
            else:
                bit += 1
                if bit + 8 > bl:
                    break
                bi, bb = bit >> 3, bit & 7
                out.append((p[bi] if bb == 0 else (p[bi] >> bb) | (p[bi+1] << (8 - bb))) & 255)
                bit += 8
        return bytes(out)


def _brp_header(f):
    head = f.read(6)
    if len(head) < 6 or unpack('<I', head[:4])[0] != 83749:
        raise ValueError('not a brp file')
    version = unpack('<H', head[4:])[0]
    if version < 24 or 38 <= version <= 55:
        raise ValueError(f'unsupported replay protocol {version}')
    if version >= 39:
        d = f.read(4)
        if len(d) < 4:
            raise ValueError('truncated brp header')
        for _ in range(unpack('<I', d)[0]):
            d = f.read(4)
            if len(d) < 4:
                raise ValueError('truncated brp header')
            f.seek(unpack('<I', d)[0], 1)
    return version >= 44, f.tell(), version


def _brp_varint(b, p):
    v = shift = 0
    while True:
        x = b[p]
        p += 1
        v |= (x & 0x7f) << shift
        if not x & 0x80:
            return v, p
        shift += 7


def _brp_zz(b, p):
    v, p = _brp_varint(b, p)
    return (v >> 1) ^ -(v & 1), p


def _brp_commands(raw, compact):
    off = 1
    while off < len(raw):
        try:
            if compact:
                size, off = _brp_varint(raw, off)
            else:
                if off + 2 > len(raw):
                    return
                size = unpack('<H', raw[off:off+2])[0]
                off += 2
        except IndexError:
            return
        if off + size > len(raw):
            return
        if size:
            yield raw[off:off+size]
        off += size


def _brp_step_ms(cmd, compact):
    try:
        c = cmd[0]
        if c == 0:
            return _brp_zz(cmd, 1)[0] if compact else unpack('<i', cmd[1:5])[0]
        if compact and c == 65:
            return _brp_zz(cmd, _brp_zz(cmd, 1)[1])[0]
        if compact and c == 67:
            pre, p = _brp_zz(cmd, 1)
            return pre + _brp_zz(cmd, _brp_zz(cmd, p)[1])[0]
    except Exception:
        pass
    return 0


def _brp_scan_ms(raw, compact):
    total, off, n = 0, 1, len(raw)
    while off < n:
        if compact:
            b = raw[off]
            if b < 128:
                size = b
                off += 1
            else:
                try:
                    size, off = _brp_varint(raw, off)
                except IndexError:
                    return total
        else:
            if off + 2 > n:
                return total
            size = raw[off] | raw[off+1] << 8
            off += 2
        if off + size > n:
            return total
        if size:
            c = raw[off]
            if c == 0 or (compact and (c == 65 or c == 67)):
                total += _brp_step_ms(raw[off:off+size], compact)
        off += size
    return total


def get_replay_duration(_h, brp_path, progress):
    total_ms = 0
    with open(brp_path, 'rb') as f:
        f.seek(0, 2)
        progress[1] = f.tell()
        f.seek(0)
        compact = _brp_header(f)[0]
        while True:
            progress[0] = f.tell()
            b_data = f.read(1)
            if not b_data:
                break
            b1, comp_len = b_data[0], 0
            if b1 < 254:
                comp_len = b1
            elif b1 == 254:
                comp_len = int.from_bytes(f.read(2), 'little')
            else:
                comp_len = int.from_bytes(f.read(4), 'little')
            if comp_len == 0:
                continue
            raw_msg = _h.decompress(f.read(comp_len))
            if not raw_msg or raw_msg[0] != 1:
                continue
            total_ms += _brp_scan_ms(raw_msg, compact)
    progress[0] = progress[1]
    return total_ms


class TabId:
    value = 'replay'


class View:
    BUTTON = (0.6, 0.53, 0.63)
    BUTTON_TEXT = (0.75, 0.7, 0.8)
    PATH = (0.75, 0.75, 0.85)
    EMPTY = (0.6, 0.6, 0.6)
    LAST = (1.0, 1.0, 0.4)
    WHITE = (1, 1, 1)

    def __init__(self, window):
        self.dir = bui.get_replays_dir()
        try:
            self.names = sorted(
                (n for n in os.listdir(self.dir) if n.endswith('.brp')),
                key=str.lower
            )
        except Exception:
            self.names = []
        self.selected = None
        prefix = window.main_window_id_prefix
        width = window._scroll_width
        height = window._scroll_height - 20
        margin = 20
        list_width = width * 0.42
        left = margin * 2 + list_width
        panel = width - left - margin
        center = left + panel * 0.5
        t_scale = 1.4
        tab_button = window._tab_row.tabs[TabId].button
        window._tab_container = root = bui.containerwidget(
            parent=window._root_widget,
            size=(width, height),
            position=((window._width - width) * 0.5, window._scroll_y + 10),
            background=False,
            selection_loops_to_parent=True
        )
        scroll = bui.scrollwidget(
            parent=root,
            position=(margin, margin),
            size=(list_width, height - margin * 2)
        )
        column = bui.columnwidget(
            parent=scroll,
            id=f'{prefix}|replay_column',
            left_border=10,
            border=2,
            margin=0
        )
        self.name_text = bui.textwidget(
            parent=root,
            position=(left, height * 0.52),
            size=(panel, height * 0.2),
            h_align='center',
            v_align='center',
            scale=1.5,
            maxwidth=panel,
            color=self.WHITE,
            text=''
        )
        self.play_button = bui.buttonwidget(
            parent=root,
            id=f'{prefix}|replay_play',
            position=(center - panel * 0.25, height * 0.34),
            size=(panel * 0.5, 64),
            button_type='square',
            color=self.BUTTON,
            textcolor=self.BUTTON_TEXT,
            text_scale=1.4,
            label='Play',
            icon=bui.gettexture('nextLevelIcon'),
            iconscale=1.2,
            autoselect=True,
            on_activate_call=self.play
        )
        self.path_text = bui.textwidget(
            parent=root,
            position=(left, margin),
            size=(panel, 80),
            h_align='center',
            v_align='center',
            scale=0.7,
            maxwidth=panel,
            color=self.PATH,
            text=''
        )
        rows = []
        for i, name in enumerate(self.names):
            rows.append(bui.textwidget(
                parent=column,
                id=f'{prefix}|replay{i}',
                size=(list_width / t_scale, 30),
                selectable=True,
                always_highlight=True,
                color=self.LAST if name == '__lastReplay.brp' else self.WHITE,
                on_select_call=bui.CallStrict(self.select, name),
                on_activate_call=self.play,
                text=name,
                h_align='left',
                v_align='center',
                corner_scale=t_scale,
                maxwidth=(list_width / t_scale) * 0.93
            ))
        if rows:
            bui.widget(edit=rows[0], up_widget=tab_button)
            self.select(self.names[0])
        else:
            bui.textwidget(
                edit=self.name_text,
                text='No replays',
                color=self.EMPTY
            )
        bui.widget(
            edit=scroll,
            autoselect=True,
            up_widget=tab_button,
            right_widget=self.play_button
        )
        bui.widget(
            edit=self.play_button,
            up_widget=tab_button,
            left_widget=scroll
        )
        bui.widget(edit=tab_button, down_widget=scroll)
        if bui.app.ui_v1.uiscale is bui.UIScale.SMALL:
            bui.widget(
                edit=scroll,
                left_widget=bui.get_special_widget('back_button')
            )
        bui.containerwidget(edit=root, selected_child=scroll)

    def select(self, name):
        self.selected = name
        bui.textwidget(edit=self.name_text, text=name, color=self.WHITE)
        bui.textwidget(
            edit=self.path_text,
            text='\n'.join(wrap(
                os.path.join(self.dir, name),
                44,
                break_long_words=True,
                break_on_hyphens=False
            ))
        )

    def play(self):
        if self.selected is None:
            show_warning('Select a replay!')
            return
        if bs.is_in_replay():
            show_warning('A replay is already running!')
            return
        bui.getsound('deek').play()
        bs.set_replay_speed_exponent(0)
        bui.fade_screen(1)
        Player(
            path=os.path.join(self.dir, self.selected),
            duration=None
        )


def _unpatch(fn, name, var, seen=None):
    seen = set() if seen is None else seen
    code = getattr(fn, '__code__', None)
    if code is None or fn in seen:
        return fn
    seen.add(fn)
    cells = dict(zip(code.co_freevars, fn.__closure__ or ()))
    if code.co_name == name and var in cells:
        return _unpatch(cells[var].cell_contents, name, var, seen)
    for cell in cells.values():
        inner = cell.cell_contents
        if hasattr(inner, '__code__'):
            cell.cell_contents = _unpatch(inner, name, var, seen)
    return fn


def open_watch(*_):
    from bauiv1lib.watch import WatchWindow
    window = bui.app.ui_v1.get_main_window()
    if window is None:
        return
    bui.app.config['Watch Tab'] = TabId.value
    window.main_window_replace(lambda: WatchWindow())


# brobord collide grass
# ba_meta require api 9
# ba_meta export babase.Plugin
class byBordd(Plugin):
    def has_settings_ui(c=0): return True
    def show_settings_ui(c=0, w=None): return open_watch()

    def __init__(self):
        from bauiv1lib.ingamemenu import InGameMenuWindow
        from bauiv1lib.tabs import TabRow
        from bauiv1lib.watch import WatchWindow

        entries = InGameMenuWindow._get_custom_menu_entries
        InGameMenuWindow._get_custom_menu_entries = lambda window: [
            *(e for e in entries(window) if e.get('label') != 'Replay'),
            {'label': 'Replay', 'call': open_watch, 'resume_on_call': False}
        ]

        row_init = _unpatch(TabRow.__init__, 'tab_row_init', 'row_init')

        def tab_row_init(row, parent, tabdefs, pos, size, **kwargs):
            if tabdefs and tabdefs[0][0] == WatchWindow.TabID.MY_REPLAYS:
                tabdefs = [t for t in tabdefs if t[1] != 'Replay']
                width = size[0] / len(tabdefs) * (len(tabdefs) + 1)
                pos = (pos[0] - (width - size[0]) * 0.5, pos[1])
                size = (width, size[1])
                tabdefs = (*tabdefs, (TabId, 'Replay'))
            row_init(row, parent, tabdefs, pos, size, **kwargs)

        TabRow.__init__ = tab_row_init

        set_tab = _unpatch(WatchWindow._set_tab, 'watch_set_tab', 'set_tab')

        def watch_set_tab(window, tab_id):
            previous = window._current_tab
            set_tab(window, tab_id)
            if tab_id is TabId and previous is not TabId:
                View(window)

        WatchWindow._set_tab = watch_set_tab

        watch_init = _unpatch(
            WatchWindow.__init__, 'watch_init_tab', 'watch_init'
        )

        def watch_init_tab(window, *args, **kwargs):
            wanted = bui.app.config.get('Watch Tab') == TabId.value
            watch_init(window, *args, **kwargs)
            if wanted:
                window._set_tab(TabId)

        WatchWindow.__init__ = watch_init_tab
