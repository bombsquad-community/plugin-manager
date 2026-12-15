# -*- coding: utf-8 -*-
# ba_meta require api 9
"""
AdvancedPartyWindow (Modernized for Ballistica API 9+)
Originally by Mr.Smoothy / Plasma Boson.
for bs 1.8
"""

from __future__ import annotations

import codecs
import concurrent.futures
import datetime
import errno
import json
import logging
import math
import os
import shutil
import socket
import sys
import threading
import time
from typing import TYPE_CHECKING, Any, Sequence, cast

import _babase
import babase
from babase._net import get_ip_address_type
import bacommon.depiction as bdep
import bacommon.docui.v2 as dui2
import bacommon.hostui as hui
from bacommon.hostui import HOST_UI_MIN_BUILD
import bascenev1 as bs
import bauiv1 as bui
from bauiv1 import _builtinassets, _classicassets, _commonassets
from bauiv1lib.colorpicker import ColorPickerExact
from bauiv1lib.confirm import ConfirmWindow
from bauiv1lib.hostdocui import (
    REQUEST_TIMEOUT,
    button_label,
    show_host_docui_page,
    vet_response,
)
import bauiv1lib.party as bascenev1lib_party
from bauiv1lib.popup import PopupMenuWindow
from efro.dataclassio import dataclass_to_json

if TYPE_CHECKING:
    import bacommon.docui.v2
    from bacommon.langstr import LangStrSpec

plugman = dict(
    plugin_name='advanced_party_window',
    description='Advanced party window with legacy/depiction toggle, 1-click docui kick vote, aliases, quick replies, ping, and native settings.',
    external_url='https://www.youtube.com/watch?v=QrES1jQGXF0',
    authors=[
        {
            'name': 'Mr.Smoothy',
            'email': '',
            'discord': 'mr.smoothy',
            'github': 'imayushsaini',
        },
    ],
    version='3.0.0',
)

# ---------------------------------------------------------------------------
# Config Keys & Defaults
# ---------------------------------------------------------------------------

CFG_ROSTER_MODE = 'APW_Roster_Mode'  # 'depiction' | 'profile' | 'alias' | 'account'
CFG_SHOW_PING = 'APW_Show_Ping'
CFG_ALWAYS_SHOW_CHAT = 'APW_Always_Show_Chat'
CFG_CHAT_LOGGER = 'APW_Chat_Logger'
CFG_MAIN_COLOR = 'PartyWindow_Main_Color'
CFG_PLAYERS_NICK = 'players nick'

DEFAULT_BG_COLOR = (0.40, 0.55, 0.20)
ROSTER_MODES = ('depiction', 'profile', 'alias', 'account')
ROSTER_MODE_LABELS = {
    'depiction': 'Depiction (New)',
    'profile': 'Profile Name (Legacy)',
    'alias': 'Saved Alias',
    'account': 'Account ID',
}
ROSTER_MODE_SHORT = {
    'depiction': 'DEP',
    'profile': 'PRO',
    'alias': 'ALI',
    'account': 'ACC',
}

ICON_SHORTCUTS = {
    '\\d': '\ue048',
    '\\c': '\ue043',
    '\\h': '\ue049',
    '\\s': '\ue046',
    '\\n': '\ue04b',
    '\\f': '\ue04f',
    '\\g': '\ue027',
    '\\i': '\ue03a',
    '\\m': '\ue04d',
    '\\t': '\ue01f',
    '\\bs': '\ue01e',
    '\\j': '\ue010',
    '\\e': '\ue045',
    '\\l': '\ue047',
    '\\a': '\ue020',
    '\\b': '\ue00c',
}

# ---------------------------------------------------------------------------
# Global Runtime State
# ---------------------------------------------------------------------------

_orig_connect_to_party = bs.connect_to_party
ip_add = '127.0.0.1'
p_port = 43210
current_ping = 0.0
unmuted_names: list[str] = []
_cache_chat: list[str] = []
_exceptions_logged: set[str] = set()

RecordFilesDir = os.path.join(
    _babase.env()['python_directory_user'], 'Configs' + os.sep
)
if not os.path.exists(RecordFilesDir):
    os.makedirs(RecordFilesDir, exist_ok=True)

SystemEncode = sys.getfilesystemencoding()
if not isinstance(SystemEncode, str):
    SystemEncode = 'utf-8'


def _print_exception(
    message: str = 'Error in advanced_party_window', once: bool = False
) -> None:
    if once:
        if message in _exceptions_logged:
            return
        _exceptions_logged.add(message)
    logging.exception(message)


def _get_cfg(key: str, default: Any) -> Any:
    return babase.app.config.get(key, default)


def _set_cfg(key: str, value: Any, commit: bool = True) -> None:
    babase.app.config[key] = value
    if commit:
        babase.app.config.commit()


def _get_bg_color() -> tuple[float, float, float]:
    col = _get_cfg(CFG_MAIN_COLOR, DEFAULT_BG_COLOR)
    if isinstance(col, (list, tuple)) and len(col) == 3:
        return (float(col[0]), float(col[1]), float(col[2]))
    return DEFAULT_BG_COLOR


def _get_roster_mode() -> str:
    mode = _get_cfg(CFG_ROSTER_MODE, 'depiction')
    return mode if mode in ROSTER_MODES else 'depiction'


def _popup_scale() -> float:
    uiscale = bui.app.ui_v1.uiscale
    return (
        2.3
        if uiscale is bui.UIScale.SMALL
        else 1.65 if uiscale is bui.UIScale.MEDIUM else 1.23
    )


def _play_error_sound() -> None:
    try:
        _builtinassets.audio.error.get().play()
    except Exception:
        pass


def _lstr(text: str) -> bui.Lstr:
    return bui.Lstr(value=text)


def _lstr_list(items: Sequence[str]) -> list[bui.Lstr]:
    return [bui.Lstr(value=item) for item in items]


# ---------------------------------------------------------------------------
# Connection Hook & Ping Thread
# ---------------------------------------------------------------------------


def newconnect_to_party(
    address: str | Sequence[str], port: int = 43210, print_progress: bool = False
) -> None:
    global ip_add, p_port
    if isinstance(address, str):
        primary = address
    else:
        address = tuple(address)
        primary = address[0] if address else ip_add

    info = bs.get_connection_to_host_info_2()
    if info is not None:
        bs.disconnect_from_host()

    ip_add = primary
    p_port = port
    _orig_connect_to_party(address, port, print_progress)


class PingThread(threading.Thread):
    """Background UDP ping thread for the current party host."""

    def __init__(self) -> None:
        super().__init__(daemon=True)

    def run(self) -> None:
        while True:
            self._ping()
            time.sleep(4.0)

    def _ping(self) -> None:
        global current_ping, ip_add, p_port
        # Sync target with active connection info if available.
        try:
            info = bs.get_connection_to_host_info_2()
            if info is not None and getattr(info, 'address', None):
                ip_add = info.address
                if getattr(info, 'port', None):
                    p_port = int(info.port)
        except Exception:
            pass

        if p_port <= 0 or not ip_add:
            return

        classic = bui.app.classic
        if classic is not None:
            classic.ping_thread_count += 1
        sock: socket.socket | None = None
        try:
            socket_type = get_ip_address_type(ip_add)
            sock = socket.socket(socket_type, socket.SOCK_DGRAM)
            sock.connect((ip_add, p_port))
            starttime = time.time()
            sock.settimeout(1.0)
            for _ in range(3):
                sock.send(b'\x0b')
                try:
                    result = sock.recv(10)
                except Exception:
                    result = None
                if result == b'\x0c':
                    break
                time.sleep(1.0)
            current_ping = round((time.time() - starttime) * 1000.0, 2)
        except ConnectionRefusedError:
            pass
        except OSError as exc:
            if exc.errno in {
                errno.EHOSTUNREACH,
                errno.ENETUNREACH,
                errno.EINVAL,
                errno.EPERM,
                errno.EACCES,
                10022,
                10051,
            }:
                pass
            elif exc.errno == errno.EADDRNOTAVAIL:
                if p_port != 0:
                    _print_exception(
                        f'EADDRNOTAVAIL on ping for {ip_add}:{p_port}',
                        once=True,
                    )
            else:
                _print_exception(f'Error on ping (errno={exc.errno})', once=True)
        except Exception:
            _print_exception('Error on ping', once=True)
        finally:
            if sock is not None:
                try:
                    sock.close()
                except Exception:
                    pass
            if classic is not None:
                classic.ping_thread_count -= 1


# ---------------------------------------------------------------------------
# Background Chat Logger & Unmuted-Chat Watcher
# ---------------------------------------------------------------------------


class ChatLoggerService:
    """Periodically writes new chat messages to Chat logged.txt when enabled."""

    def __init__(self) -> None:
        self._saved_msgs: list[str] = []
        self._timer: babase.AppTimer | None = None

    def sync(self) -> None:
        enabled = bool(_get_cfg(CFG_CHAT_LOGGER, False))
        if enabled and self._timer is None:
            self._timer = babase.AppTimer(
                5.0, babase.CallStrict(self._tick), repeat=True
            )
        elif not enabled and self._timer is not None:
            self._timer = None

    def _tick(self) -> None:
        if not _get_cfg(CFG_CHAT_LOGGER, False):
            self._timer = None
            return
        try:
            chats = bs.get_chat_messages()
        except Exception:
            return
        log_path = os.path.join(
            _babase.env()['python_directory_user'], 'Chat logged.txt'
        )
        for msg in chats:
            if msg in self._saved_msgs:
                continue
            try:
                ts = str(datetime.datetime.now())
                with open(log_path, 'a+', encoding='utf-8') as f:
                    f.write(f'{ts} : {msg}\n')
            except Exception:
                _print_exception('Failed writing chat log', once=True)
            self._saved_msgs.append(msg)
            if len(self._saved_msgs) > 45:
                self._saved_msgs.pop(0)


class CustomChatWatcher:
    """Shows messages from specifically unmuted senders when global chat is muted."""

    def __init__(self) -> None:
        self._timer: babase.AppTimer | None = None
        try:
            _cache_chat.extend(bs.get_chat_messages())
        except Exception:
            pass

    def start(self) -> None:
        if self._timer is None:
            self._timer = babase.AppTimer(
                3.0, babase.CallStrict(self._tick), repeat=True
            )

    def _tick(self) -> None:
        if not babase.app.config.resolve('Chat Muted'):
            return
        try:
            chats = bs.get_chat_messages()
        except Exception:
            chats = []
        for msg in chats:
            if msg in _cache_chat:
                continue
            sender_prefix = msg.split(':', 1)[0]
            if sender_prefix in unmuted_names:
                bs.broadcastmessage(msg, color=(0.6, 0.9, 0.6))
            _cache_chat.append(msg)
            if len(_cache_chat) > 60:
                _cache_chat.pop(0)


_chat_logger = ChatLoggerService()
_custom_chat_watcher = CustomChatWatcher()


# ---------------------------------------------------------------------------
# DocUI Helpers (1-Click Kick Vote)
# ---------------------------------------------------------------------------


def _eval_langstr(
    spec: LangStrSpec | None, packages: Sequence[Any]
) -> str:
    if spec is None:
        return ''
    try:
        return babase.LangStr(
            dataclass_to_json(spec), packages=list(packages)
        ).evaluate()
    except Exception:
        return str(spec)


def _submit_host_request_sync(
    request: dui2.Request,
) -> dui2.Response | None:
    """Submit a host docui request from a worker thread and vet the response."""
    classic = bui.app.classic
    if classic is None:
        return None
    future: concurrent.futures.Future[dui2.Response | bytes | None] = (
        concurrent.futures.Future()
    )
    bui.pushcall(
        bui.CallStrict(classic.host_ui.submit_request, request, future),
        from_other_thread=True,
    )
    try:
        result = future.result(timeout=REQUEST_TIMEOUT)
    except concurrent.futures.TimeoutError:
        future.cancel()
        return None
    if result is None:
        return None
    if isinstance(result, dui2.Response):
        return result
    try:
        response = hui.decode_response(result)
    except Exception:
        _print_exception('Invalid host docui response during kick vote')
        return None
    if not isinstance(response, dui2.Response) or not vet_response(response):
        return None
    return response


def _find_action_request(response: dui2.Response) -> dui2.Request | None:
    """Find the primary action request (e.g. Start Kick Vote) on a docui page."""
    for row in response.page.rows:
        buttons = getattr(row, 'buttons', None)
        if not buttons:
            continue
        for btn in buttons:
            action = getattr(btn, 'action', None)
            if isinstance(action, (dui2.Replace, dui2.Browse)):
                return action.request
    return None


def _extract_page_summary(
    response: dui2.Response,
) -> tuple[str, tuple[float, float, float]]:
    """Extract readable status text and color from a kick-vote docui response."""
    parts: list[str] = []
    pkgs = response.packages
    for row in response.page.rows:
        title = _eval_langstr(getattr(row, 'title', None), pkgs).strip()
        subtitle = _eval_langstr(getattr(row, 'subtitle', None), pkgs).strip()
        footnote = _eval_langstr(getattr(row, 'footnote', None), pkgs).strip()
        for piece in (title, subtitle, footnote):
            if piece and piece not in parts:
                parts.append(piece)

    text = ' | '.join(parts) if parts else 'Kick vote request processed.'
    lower = text.lower()
    if any(
        w in lower
        for w in (
            'cannot',
            "can't",
            'disabled',
            'wait',
            'cooldown',
            'not enough',
            'already',
            'failed',
            'admin',
            'not present',
            'no longer',
        )
    ):
        color = (1.0, 0.35, 0.35)
    elif 'kicked' in lower or 'vote' in lower or 'needed' in lower:
        color = (0.35, 1.0, 0.45)
    else:
        color = (1.0, 0.85, 0.35)
    return text, color


def _run_docui_kick_flow(initial_request: dui2.Request) -> None:
    """Background worker that completes the multi-step kick-vote docui."""
    step1 = _submit_host_request_sync(initial_request)
    if step1 is None:
        bui.pushcall(
            bui.CallStrict(
                bui.screenmessage,
                'Kick vote request timed out or failed.',
                color=(1.0, 0.35, 0.35),
            ),
            from_other_thread=True,
        )
        return

    next_req = _find_action_request(step1)
    if next_req is None:
        # Host already returned a refusal or terminal message on step 1.
        msg, color = _extract_page_summary(step1)
        bui.pushcall(
            bui.CallStrict(bui.screenmessage, msg, color=color),
            from_other_thread=True,
        )
        return

    step2 = _submit_host_request_sync(next_req)
    if step2 is None:
        bui.pushcall(
            bui.CallStrict(
                bui.screenmessage,
                'Failed to start kick vote (no response from host).',
                color=(1.0, 0.35, 0.35),
            ),
            from_other_thread=True,
        )
        return

    msg, color = _extract_page_summary(step2)
    bui.pushcall(
        bui.CallStrict(bui.screenmessage, msg, color=color),
        from_other_thread=True,
    )


# ---------------------------------------------------------------------------
# Native Plugin Settings Window
# ---------------------------------------------------------------------------


class AdvancedPartySettingsWindow(bui.Window):
    """Native settings UI accessible from Settings > Advanced > Plugins."""

    def __init__(
        self,
        origin_widget: bui.Widget | None = None,
        on_close_callback: Any = None,
    ) -> None:
        self._on_close_callback = on_close_callback
        self._width = 560.0
        self._height = 420.0
        uiscale = bui.app.ui_v1.uiscale
        scale = (
            1.65
            if uiscale is bui.UIScale.SMALL
            else 1.25 if uiscale is bui.UIScale.MEDIUM else 1.0
        )
        origin = (
            origin_widget.get_screen_space_center()
            if origin_widget is not None
            else (0.0, 0.0)
        )
        super().__init__(
            root_widget=bui.containerwidget(
                size=(self._width, self._height),
                transition='in_scale',
                parent=bui.get_special_widget('overlay_stack'),
                on_outside_click_call=self.close_with_sound,
                scale_origin_stack_offset=origin,
                scale=scale,
                darken_behind=True,
            ),
            prevent_main_window_auto_recreate=False,
        )

        close_btn = bui.buttonwidget(
            parent=self._root_widget,
            position=(28, self._height - 54),
            size=(42, 42),
            label=bui.SpecialChar.CLOSE.value,
            on_activate_call=self.close_with_sound,
            autoselect=True,
            color=(0.6, 0.25, 0.25),
        )
        bui.containerwidget(edit=self._root_widget, cancel_button=close_btn)

        bui.textwidget(
            parent=self._root_widget,
            position=(self._width * 0.5, self._height - 34),
            size=(0, 0),
            h_align='center',
            v_align='center',
            scale=1.0,
            text='Advanced Party Window Settings',
            color=(0.8, 1.0, 0.8),
        )

        y = self._height - 95

        # 1. Roster Display Mode
        bui.textwidget(
            parent=self._root_widget,
            position=(45, y),
            size=(0, 0),
            h_align='left',
            v_align='center',
            scale=0.75,
            text='Party Roster Display:',
        )
        self._mode_btn = bui.buttonwidget(
            parent=self._root_widget,
            position=(270, y - 18),
            size=(245, 36),
            label=ROSTER_MODE_LABELS[_get_roster_mode()],
            on_activate_call=self._cycle_roster_mode,
            autoselect=True,
        )

        y -= 52
        # 2. Show Live Ping
        self._ping_cb = bui.checkboxwidget(
            parent=self._root_widget,
            position=(45, y - 15),
            size=(460, 35),
            text='Show Live Ping in Party Window',
            value=bool(_get_cfg(CFG_SHOW_PING, True)),
            on_value_change_call=self._on_ping_changed,
            autoselect=True,
        )

        y -= 48
        # 3. Always Show Chat
        self._chat_cb = bui.checkboxwidget(
            parent=self._root_widget,
            position=(45, y - 15),
            size=(460, 35),
            text='Always Show Chat (Even When Muted)',
            value=bool(_get_cfg(CFG_ALWAYS_SHOW_CHAT, True)),
            on_value_change_call=self._on_always_chat_changed,
            autoselect=True,
        )

        y -= 48
        # 4. Chat Logger
        self._logger_cb = bui.checkboxwidget(
            parent=self._root_widget,
            position=(45, y - 15),
            size=(460, 35),
            text='Enable Chat Logger (Chat logged.txt)',
            value=bool(_get_cfg(CFG_CHAT_LOGGER, False)),
            on_value_change_call=self._on_logger_changed,
            autoselect=True,
        )

        y -= 58
        # 5. Window Color
        bui.textwidget(
            parent=self._root_widget,
            position=(45, y),
            size=(0, 0),
            h_align='left',
            v_align='center',
            scale=0.75,
            text='Party Window Color:',
        )
        self._color_btn = bui.buttonwidget(
            parent=self._root_widget,
            position=(270, y - 18),
            size=(130, 36),
            label='Pick Color',
            color=_get_bg_color(),
            on_activate_call=self._open_color_picker,
            autoselect=True,
        )
        bui.buttonwidget(
            parent=self._root_widget,
            position=(412, y - 18),
            size=(103, 36),
            label='Reset',
            on_activate_call=self._reset_color,
            autoselect=True,
        )

        # Done button
        bui.buttonwidget(
            parent=self._root_widget,
            position=(self._width * 0.5 - 70, 22),
            size=(140, 42),
            label='Done',
            on_activate_call=self.close_with_sound,
            autoselect=True,
        )

    def _cycle_roster_mode(self) -> None:
        cur = _get_roster_mode()
        nxt = ROSTER_MODES[(ROSTER_MODES.index(cur) + 1) % len(ROSTER_MODES)]
        _set_cfg(CFG_ROSTER_MODE, nxt)
        bui.buttonwidget(edit=self._mode_btn, label=ROSTER_MODE_LABELS[nxt])

    def _on_ping_changed(self, val: bool) -> None:
        _set_cfg(CFG_SHOW_PING, bool(val))

    def _on_always_chat_changed(self, val: bool) -> None:
        _set_cfg(CFG_ALWAYS_SHOW_CHAT, bool(val))

    def _on_logger_changed(self, val: bool) -> None:
        _set_cfg(CFG_CHAT_LOGGER, bool(val))
        _chat_logger.sync()

    def _open_color_picker(self) -> None:
        ColorPickerExact(
            parent=self._root_widget,
            position=self._color_btn.get_screen_space_center(),
            initial_color=_get_bg_color(),
            delegate=self,
            tag='apw_color',
        )

    def color_picker_selected_color(
        self, picker: ColorPickerExact, color: Sequence[float]
    ) -> None:
        del picker
        rgb = (float(color[0]), float(color[1]), float(color[2]))
        _set_cfg(CFG_MAIN_COLOR, list(rgb), commit=False)
        bui.buttonwidget(edit=self._color_btn, color=rgb)

    def color_picker_closing(self, picker: ColorPickerExact) -> None:
        del picker
        babase.app.config.commit()

    def _reset_color(self) -> None:
        _set_cfg(CFG_MAIN_COLOR, list(DEFAULT_BG_COLOR))
        bui.buttonwidget(edit=self._color_btn, color=DEFAULT_BG_COLOR)

    def close_with_sound(self) -> None:
        if not self._root_widget or self._root_widget.transitioning_out:
            return
        bui.play_swish()
        bui.containerwidget(edit=self._root_widget, transition='out_scale')
        if callable(self._on_close_callback):
            self._on_close_callback()


# ---------------------------------------------------------------------------
# Modernized Party Window
# ---------------------------------------------------------------------------


class ModifiedPartyWindow(bascenev1lib_party.PartyWindow):
    """Modernized PartyWindow preserving vanilla DocUI/Depiction & classic mod tools."""

    def __init__(self, origin: Sequence[float] = (0, 0)):
        self._uiopenstate = bui.UIOpenState('classicparty')
        self._popup_type: str | None = None
        self._popup_party_member_client_id: int | None = None
        self._popup_party_member_is_host: bool | None = None
        self._popup_chat_msg: str | None = None
        self._popup_chat_browse: bacommon.docui.v2.Browse | None = None
        self._msg_user_selected: str = ''
        self._caches: dict[str, Any] = {}

        self._width = 500
        assert bui.app.classic is not None
        uiscale = bui.app.ui_v1.uiscale
        self._height = (
            365
            if uiscale is bui.UIScale.SMALL
            else 480 if uiscale is bui.UIScale.MEDIUM else 600
        )
        self._idprefix = bui.app.ui_v1.new_id_prefix('party')
        self._display_old_msgs = True
        self._bg_color = _get_bg_color()
        self._roster_mode = _get_roster_mode()
        self._last_rendered_mode = self._roster_mode
        self.full_chat_mode = False
        self._last_full_chat_mode = False

        bui.Window.__init__(
            self,
            root_widget=bui.containerwidget(
                size=(self._width, self._height),
                transition='in_scale',
                color=self._bg_color,
                parent=bui.get_special_widget('overlay_stack'),
                on_outside_click_call=self.close_with_sound,
                scale_origin_stack_offset=origin,
                scale=(
                    1.8
                    if uiscale is bui.UIScale.SMALL
                    else 1.3 if uiscale is bui.UIScale.MEDIUM else 0.9
                ),
                stack_offset=(
                    (200, -10)
                    if uiscale is bui.UIScale.SMALL
                    else (
                        (260, 0) if uiscale is bui.UIScale.MEDIUM else (370, 60)
                    )
                ),
                darken_behind=True,
            ),
            prevent_main_window_auto_recreate=False,
        )

        self._cancel_button = bui.buttonwidget(
            parent=self._root_widget,
            id=f'{self._idprefix}|cancel',
            scale=0.7,
            position=(30, self._height - 47),
            size=(50, 50),
            on_activate_call=self.close,
            autoselect=True,
            color=(0.45, 0.63, 0.15),
            label=bui.SpecialChar.CLOSE.value,
        )
        bui.containerwidget(
            edit=self._root_widget, cancel_button=self._cancel_button
        )

        # Quick mode-cycle button (Depiction <-> Profile <-> Alias <-> Account ID)
        self._mode_toggle_button = bui.buttonwidget(
            parent=self._root_widget,
            scale=0.55,
            position=(72, self._height - 42),
            size=(68, 44),
            label=ROSTER_MODE_SHORT[self._roster_mode],
            on_activate_call=self._cycle_roster_mode,
            autoselect=True,
            color=(0.45, 0.63, 0.15),
        )

        self._menu_button = bui.buttonwidget(
            parent=self._root_widget,
            id=f'{self._idprefix}|menu',
            scale=0.7,
            position=(self._width - 60, self._height - 47),
            size=(50, 50),
            label='...',
            autoselect=True,
            button_type='square',
            on_activate_call=bui.WeakCallStrict(self._on_menu_button_press),
            color=(0.55, 0.73, 0.25),
            iconscale=1.2,
        )
        self._menu_popup: PopupMenuWindow | None = None
        self._menu_host_buttons: list[hui.Button] = []

        self._menu_flash_timer = bui.AppTimer(
            0.05, bui.WeakCallStrict(self._update_menu_flash), repeat=True
        )
        self._menu_flashing = False

        info = bs.get_connection_to_host_info_2()
        if info is not None and info.name != '':
            title: bui.LangStr | bui.Lstr = bui.LangStr.from_text(info.name)
        else:
            title = _classicassets.strings.party.title

        self._title_text = bui.textwidget(
            parent=self._root_widget,
            scale=0.9,
            color=(0.5, 0.7, 0.5),
            text=title,
            size=(140, 24),
            position=(self._width * 0.5 - 70, self._height - 41),
            on_select_call=self._toggle_full_chat_mode,
            selectable=True,
            maxwidth=self._width * 0.5,
            h_align='center',
            v_align='center',
        )

        self._empty_str = bui.textwidget(
            parent=self._root_widget,
            scale=0.6,
            size=(0, 0),
            shadow=0.3,
            position=(self._width * 0.5, self._height - 57),
            maxwidth=self._width * 0.85,
            h_align='center',
            v_align='center',
        )
        self._empty_str_2 = bui.textwidget(
            parent=self._root_widget,
            scale=0.5,
            size=(0, 0),
            color=(0.5, 1.0, 0.5),
            shadow=0.1,
            position=(self._width * 0.5, self._height - 75),
            maxwidth=self._width * 0.85,
            h_align='center',
            v_align='center',
        )

        self._scroll_width = self._width - 50
        self._scrollwidget = bui.scrollwidget(
            parent=self._root_widget,
            id=f'{self._idprefix}|scroll',
            size=(self._scroll_width, self._height - 200),
            position=(30, 80),
            color=(0.4, 0.6, 0.3),
            border_opacity=0.6,
        )
        self._columnwidget = bui.columnwidget(
            parent=self._scrollwidget,
            id=f'{self._idprefix}|column',
            border=2,
            left_border=-200,
            margin=0,
        )
        bui.widget(edit=self._menu_button, down_widget=self._columnwidget)

        self._muted_text = bui.textwidget(
            parent=self._root_widget,
            position=(self._width * 0.5, self._height * 0.5),
            size=(0, 0),
            h_align='center',
            v_align='center',
            text=_classicassets.strings.party.chat_muted,
        )
        self._chat_texts: list[bui.Widget] = []

        self.ping_widget = bui.textwidget(
            parent=self._root_widget,
            scale=0.55,
            size=(0, 0),
            color=(0.7, 0.9, 0.5),
            position=(self._width * 0.5, 72),
            text='',
            h_align='center',
            v_align='center',
        )

        self._quick_button = bui.buttonwidget(
            parent=self._root_widget,
            size=(52, 35),
            label='Quick',
            button_type='square',
            autoselect=True,
            position=(30, 35),
            on_activate_call=self._on_quick_press,
        )

        self._text_field = txt = bui.textwidget(
            parent=self._root_widget,
            id=f'{self._idprefix}|messagetext',
            editable=True,
            size=(340, 40),
            position=(90, 39),
            text='',
            maxwidth=325,
            shadow=0.3,
            flatness=1.0,
            description=_classicassets.strings.party.chat_message,
            autoselect=True,
            v_align='center',
            corner_scale=0.7,
            string_edit_kind=bui.StringEditKind.CHAT.value,
        )

        bui.widget(
            edit=self._scrollwidget,
            autoselect=True,
            left_widget=self._cancel_button,
            up_widget=self._cancel_button,
            down_widget=self._text_field,
        )
        bui.widget(
            edit=self._columnwidget,
            autoselect=True,
            up_widget=self._cancel_button,
            down_widget=self._text_field,
        )
        bui.containerwidget(edit=self._root_widget, selected_child=txt)

        btn = bui.buttonwidget(
            parent=self._root_widget,
            id=f'{self._idprefix}|send',
            size=(50, 35),
            label=_commonassets.strings.actions.send,
            button_type='square',
            autoselect=True,
            position=(self._width - 70, 35),
            on_activate_call=self._send_chat_message,
        )

        bui.textwidget(edit=txt, on_submit_call=btn.activate)
        bui.widget(edit=txt, down_widget=btn)
        self._name_widgets: list[bui.Widget] = []
        self._roster: list[dict[str, Any]] | None = None
        self._update_timer = bui.AppTimer(
            1.0, bui.WeakCallStrict(self._update), repeat=True
        )
        self._update()

    # ------------------------------------------------------------------
    # Mode & Display Toggles
    # ------------------------------------------------------------------

    def _cycle_roster_mode(self) -> None:
        idx = ROSTER_MODES.index(self._roster_mode)
        self._roster_mode = ROSTER_MODES[(idx + 1) % len(ROSTER_MODES)]
        _set_cfg(CFG_ROSTER_MODE, self._roster_mode)
        bui.buttonwidget(
            edit=self._mode_toggle_button,
            label=ROSTER_MODE_SHORT[self._roster_mode],
        )
        bui.screenmessage(
            f'Roster mode: {ROSTER_MODE_LABELS[self._roster_mode]}',
            color=(0.6, 0.9, 0.6),
        )
        self._update()

    def _toggle_full_chat_mode(self) -> None:
        self.full_chat_mode = not self.full_chat_mode
        self._update()

    def _refresh_from_settings(self) -> None:
        if not self._root_widget:
            return
        self._bg_color = _get_bg_color()
        bui.containerwidget(edit=self._root_widget, color=self._bg_color)
        self._roster_mode = _get_roster_mode()
        bui.buttonwidget(
            edit=self._mode_toggle_button,
            label=ROSTER_MODE_SHORT[self._roster_mode],
        )
        self._display_old_msgs = True
        self._update()

    # ------------------------------------------------------------------
    # Chat Handling
    # ------------------------------------------------------------------

    def on_chat_message(self, msg: str) -> None:
        always_show = bool(_get_cfg(CFG_ALWAYS_SHOW_CHAT, True))
        if always_show or not bui.app.config.resolve('Chat Muted'):
            senders = bs.get_chat_message_senders()
            self._add_msg(msg, senders[-1] if senders else None)

    def _add_msg(self, msg: str, sender: str | None = None) -> None:
        txt = bui.textwidget(
            parent=self._columnwidget,
            h_align='left',
            v_align='center',
            scale=0.55,
            size=(900, 13),
            text=msg,
            literal=True,
            autoselect=True,
            maxwidth=self._scroll_width * 0.94,
            shadow=0.3,
            flatness=1.0,
            selectable=True,
        )
        bui.textwidget(
            edit=txt,
            on_activate_call=bui.CallStrict(
                self._on_chat_msg_press, msg, sender, txt
            ),
        )
        self._chat_texts.append(txt)
        while len(self._chat_texts) > 40:
            self._chat_texts.pop(0).delete()
        bui.containerwidget(edit=self._columnwidget, visible_child=txt)

    def _on_chat_msg_press(
        self, msg: str, sender: str | None, widget: bui.Widget
    ) -> None:
        is_muted = bool(bui.app.config.resolve('Chat Muted'))
        client_id = (
            None
            if sender is None
            else bascenev1lib_party._sender_client_id(sender)
        )
        browse = (
            None if client_id is None else self._client_page_browse(client_id)
        )

        choices: list[str] = ['copy']
        choices_display: list[bui.Lstr | bui.LangStr] = [
            _commonassets.strings.actions.copy
        ]
        if client_id is not None and browse is not None:
            name = bs.get_party_member_names().get(client_id, sender)
            choices.append('view')
            choices_display.append(
                _classicassets.strings.party.view_member(name=name or '?')
            )
        if is_muted:
            sender_key = msg.split(':', 1)[0]
            if sender_key in unmuted_names:
                choices.append('mute_sender')
                choices_display.append(_lstr('Mute this sender'))
            else:
                choices.append('unmute_sender')
                choices_display.append(_lstr('Unmute this sender'))

        if len(choices) == 1:
            self._copy_msg(msg)
            return

        self._menu_popup = PopupMenuWindow(
            position=widget.get_screen_space_center(),
            scale=_popup_scale(),
            choices=choices,
            choices_display=choices_display,
            current_choice=choices[0],
            delegate=self,
        )
        self._popup_type = 'chatMessagePress'
        self._popup_chat_msg = msg
        self._msg_user_selected = msg
        self._popup_chat_browse = browse

    def _send_chat_message(self) -> None:
        sendtext = cast(str, bui.textwidget(query=self._text_field))
        if sendtext == '.ip':
            bs.chatmessage(f'IP {ip_add} PORT {p_port}')
            bui.textwidget(edit=self._text_field, text='')
            return
        if sendtext == '.info':
            info = bs.get_connection_to_host_info_2()
            s_build = 0 if info is None else info.build_number
            if s_build <= 14365:
                s_v = '1.4.148 or below'
            elif s_build <= 14377:
                s_v = '1.4.148 < x <= 1.4.155'
            elif 20001 <= s_build < 20308:
                s_v = '1.5'
            elif 20308 <= s_build < 20591:
                s_v = '1.6'
            else:
                s_v = '1.7+'
            bs.chatmessage(f'script version {s_v} - build {s_build}')
            bui.textwidget(edit=self._text_field, text='')
            return
        if sendtext == '.ping':
            bs.chatmessage(f'My ping: {current_ping} ms')
            bui.textwidget(edit=self._text_field, text='')
            return
        if sendtext == '.save':
            info = bs.get_connection_to_host_info_2()
            if info is not None and info.name:
                self._add_to_favorites(
                    name=info.name,
                    address=info.address,
                    port_num=info.port,
                )
                bui.textwidget(edit=self._text_field, text='')
                return

        if '\\' in sendtext:
            for k, v in ICON_SHORTCUTS.items():
                sendtext = sendtext.replace(k, v)

        text = sendtext.strip()
        if not text:
            return

        words = text.split(' ')
        if len(words) > 11:
            half = len(words) // 2
            bs.chatmessage(' '.join(words[:half]))
            bs.chatmessage(' '.join(words[half:]))
        else:
            bs.chatmessage(text)
        bui.textwidget(edit=self._text_field, text='')

    def _edit_text_msg_box(self, text: str, mode: str = 'add') -> None:
        if mode == 'add':
            cur = cast(str, bui.textwidget(query=self._text_field))
            sep = '' if (not cur or cur.endswith(' ')) else ' '
            bui.textwidget(edit=self._text_field, text=cur + sep + text)
        else:
            bui.textwidget(edit=self._text_field, text=text)

    # ------------------------------------------------------------------
    # Quick Replies
    # ------------------------------------------------------------------

    def _quick_file_path(self) -> str:
        return os.path.join(RecordFilesDir, 'Quickmessage.txt')

    def _get_quick_responds(self) -> list[str]:
        try:
            os.makedirs(RecordFilesDir, exist_ok=True)
            path = self._quick_file_path()
            if not os.path.isfile(path):
                with open(path, 'w', encoding='utf-8') as f:
                    f.write('Thats Amazing !\nGG!\nNice one!')
            mtime = os.path.getmtime(path)
            if mtime != self._caches.get('quick_mtime'):
                with open(path, 'r', encoding='utf-8') as f:
                    raw = f.read().lstrip(codecs.BOM_UTF8.decode('utf-8'))
                if '\\n' in raw and '\n' not in raw:
                    items = [x for x in raw.split('\\n') if x]
                else:
                    items = [x for x in raw.splitlines() if x]
                self._caches['quick_list'] = items
                self._caches['quick_mtime'] = mtime
            return list(self._caches.get('quick_list', []))
        except Exception:
            _print_exception('Error reading quick replies')
            return []

    def _write_quick_responds(self, data: list[str]) -> None:
        try:
            with open(self._quick_file_path(), 'w', encoding='utf-8') as f:
                f.write('\n'.join(data))
            self._caches['quick_mtime'] = None
        except Exception:
            _print_exception('Error writing quick replies')

    def _on_quick_press(self) -> None:
        replies = self._get_quick_responds()
        if not replies:
            bui.screenmessage('No quick replies saved.', color=(1.0, 0.7, 0.2))
            return
        self._menu_popup = PopupMenuWindow(
            position=self._quick_button.get_screen_space_center(),
            scale=_popup_scale(),
            choices=replies,
            choices_display=_lstr_list(replies),
            current_choice=replies[0],
            delegate=self,
        )
        self._popup_type = 'QuickMessageSelect'

    # ------------------------------------------------------------------
    # Nicknames / Aliases
    # ------------------------------------------------------------------

    def _get_nick(self, account: str) -> str:
        nicks = _get_cfg(CFG_PLAYERS_NICK, {})
        if isinstance(nicks, dict) and account in nicks:
            return str(nicks[account])
        return ''

    def _open_nick_rename_dialog(self, account: str) -> None:
        c_width = 560
        c_height = 240
        uiscale = bui.app.ui_v1.uiscale
        self._nick_rename_window = cnt = bui.containerwidget(
            parent=bui.get_special_widget('overlay_stack'),
            scale=(
                1.7
                if uiscale is bui.UIScale.SMALL
                else 1.4 if uiscale is bui.UIScale.MEDIUM else 1.0
            ),
            size=(c_width, c_height),
            transition='in_scale',
            darken_behind=True,
        )
        bui.textwidget(
            parent=cnt,
            size=(0, 0),
            h_align='center',
            v_align='center',
            text=f'Set alias for {account}',
            maxwidth=c_width * 0.85,
            position=(c_width * 0.5, c_height - 55),
        )
        cur_nick = self._get_nick(account)
        self._player_nick_text = txt = bui.textwidget(
            parent=cnt,
            size=(c_width * 0.8, 40),
            h_align='left',
            v_align='center',
            text=cur_nick,
            editable=True,
            description='Player alias',
            position=(c_width * 0.1, c_height - 130),
            autoselect=True,
            maxwidth=c_width * 0.75,
            max_chars=200,
        )
        cbtn = bui.buttonwidget(
            parent=cnt,
            label=_commonassets.strings.actions.cancel,
            on_activate_call=bui.CallPartial(
                lambda c: bui.containerwidget(edit=c, transition='out_scale'),
                cnt,
            ),
            size=(160, 50),
            position=(40, 28),
            autoselect=True,
        )
        okb = bui.buttonwidget(
            parent=cnt,
            label='Save',
            size=(160, 50),
            position=(c_width - 200, 28),
            on_activate_call=bui.CallPartial(self._save_nick, account),
            autoselect=True,
        )
        bui.widget(edit=cbtn, right_widget=okb)
        bui.widget(edit=okb, left_widget=cbtn)
        bui.textwidget(edit=txt, on_submit_call=okb.activate)
        bui.containerwidget(edit=cnt, cancel_button=cbtn, start_button=okb)

    def _save_nick(self, account: str) -> None:
        new_nick = cast(str, bui.textwidget(query=self._player_nick_text)).strip()
        nicks = _get_cfg(CFG_PLAYERS_NICK, {})
        if not isinstance(nicks, dict):
            nicks = {}
        if new_nick:
            nicks[account] = new_nick
        else:
            nicks.pop(account, None)
        _set_cfg(CFG_PLAYERS_NICK, nicks)
        bui.containerwidget(edit=self._nick_rename_window, transition='out_scale')
        self._roster = None
        self._update()

    # ------------------------------------------------------------------
    # Roster Update & Rendering
    # ------------------------------------------------------------------

    def _update(self) -> None:
        # Update live ping text
        if _get_cfg(CFG_SHOW_PING, True):
            bui.textwidget(
                edit=self.ping_widget, text=f'Ping: {current_ping} ms'
            )
        else:
            bui.textwidget(edit=self.ping_widget, text='')

        always_show = bool(_get_cfg(CFG_ALWAYS_SHOW_CHAT, True))
        if bui.app.config.resolve('Chat Muted') and not always_show:
            bui.textwidget(edit=self._muted_text, color=(1, 1, 1, 0.3))
            while self._chat_texts:
                self._chat_texts.pop().delete()
        else:
            bui.textwidget(edit=self._muted_text, color=(1, 1, 1, 0.0))
            if self._display_old_msgs:
                msgs = bs.get_chat_messages()
                senders = bs.get_chat_message_senders()
                for i, msg in enumerate(msgs):
                    self._add_msg(
                        msg,
                        senders[i] if len(senders) == len(msgs) else None,
                    )
                self._display_old_msgs = False

        roster = bs.get_game_roster()
        if (
            roster != self._roster
            or self._roster_mode != self._last_rendered_mode
            or self.full_chat_mode != self._last_full_chat_mode
        ):
            self._roster = roster
            self._last_rendered_mode = self._roster_mode
            self._last_full_chat_mode = self.full_chat_mode

            for widget in self._name_widgets:
                widget.delete()
            self._name_widgets = []

            if not any(e['client_id'] != -1 for e in self._roster):
                top_section_height = 60
                bui.textwidget(
                    edit=self._empty_str,
                    text=_classicassets.strings.party.empty,
                )
                bui.textwidget(
                    edit=self._empty_str_2,
                    text=_classicassets.strings.gather.description_short,
                )
                bui.scrollwidget(
                    edit=self._scrollwidget,
                    size=(
                        self._width - 50,
                        self._height - top_section_height - 110,
                    ),
                    position=(30, 88),
                )
            elif self.full_chat_mode:
                top_section_height = 60
                bui.textwidget(edit=self._empty_str, text='')
                bui.textwidget(edit=self._empty_str_2, text='')
                bui.scrollwidget(
                    edit=self._scrollwidget,
                    size=(
                        self._width - 50,
                        self._height - top_section_height - 78,
                    ),
                    position=(30, 88),
                )
            else:
                columns = (
                    1
                    if len(self._roster) == 1
                    else 2 if len(self._roster) == 2 else 3
                )
                rows = int(math.ceil(float(len(self._roster)) / columns))
                c_width = (self._width * 0.9) / max(3, columns)
                c_width_total = c_width * columns
                c_height = 24
                c_height_total = c_height * rows
                for y in range(rows):
                    for x in range(columns):
                        index = y * columns + x
                        if index < len(self._roster):
                            self._add_roster_entry(
                                index,
                                pos=(
                                    self._width * 0.5
                                    - c_width_total * 0.5
                                    + c_width * x,
                                    self._height - 65 - c_height * y,
                                ),
                                c_width=c_width,
                            )
                bui.textwidget(edit=self._empty_str, text='')
                bui.textwidget(edit=self._empty_str_2, text='')
                bui.scrollwidget(
                    edit=self._scrollwidget,
                    size=(
                        self._width - 50,
                        max(100, self._height - 147 - c_height_total),
                    ),
                    position=(30, 88),
                )

    def _entry_label(self, entry: dict[str, Any], mode: str) -> str:
        account_str = str(entry.get('display_string', '???'))
        players = entry.get('players') or []
        if mode == 'profile' and players:
            if len(players) == 1:
                return str(players[0].get('name_full') or players[0].get('name', account_str))
            joined = '/'.join(str(p.get('name', '?')) for p in players)
            return joined[:25] + '...' if len(joined) > 25 else joined
        if mode == 'alias':
            nick = self._get_nick(account_str)
            if nick:
                return nick
            if players:
                return str(players[0].get('name_full') or account_str)
        return account_str

    def _add_roster_entry(
        self, index: int, *, pos: tuple[float, float], c_width: float
    ) -> None:
        entry = self._roster[index] if self._roster is not None else None
        assert entry is not None

        client_id = entry['client_id']
        is_host = client_id == -1 if client_id is not None else index == 0
        height = 22.0
        width = c_width * 0.85

        if self._roster_mode == 'depiction':
            depiction = entry.get('account_name_depiction')
            if not isinstance(depiction, str):
                try:
                    p_str = bui.app.lang.remove_custom_unicode_chars(
                        bs.get_party_member_names().get(
                            client_id, entry['display_string']
                        )
                    )
                except Exception:
                    _print_exception('Error calcing client name str.')
                    p_str = '???'
                depiction = dataclass_to_json(
                    bdep.NameDepiction(bs.plain_name_json(p_str))
                )
            widget = bui.buttonwidget(
                parent=self._root_widget,
                position=(
                    pos[0] + (c_width - width) * 0.5,
                    pos[1] - height * 0.5,
                ),
                size=(width, height),
                label='',
                autoselect=True,
                depiction=depiction,
                depiction_h_align='center',
                depiction_hit_area=True,
            )
            bui.buttonwidget(
                edit=widget,
                on_activate_call=bui.CallStrict(
                    self._on_party_member_press, client_id, is_host, widget
                ),
            )
            self._name_widgets.append(widget)
        else:
            p_str = self._entry_label(entry, self._roster_mode)
            t_scale = 0.65
            widget = bui.textwidget(
                parent=self._root_widget,
                position=(
                    pos[0] + (c_width - width) * 0.5,
                    pos[1] - 15.0,
                ),
                scale=t_scale,
                size=(width, 30),
                maxwidth=width,
                color=(0.65, 1.0, 0.65) if is_host else (1.0, 1.0, 1.0),
                selectable=True,
                autoselect=True,
                click_activate=True,
                text=babase.Lstr(value=p_str),
                h_align='left',
                v_align='center',
            )
            bui.textwidget(
                edit=widget,
                on_activate_call=bui.CallStrict(
                    self._on_party_member_press, client_id, is_host, widget
                ),
            )
            self._name_widgets.append(widget)

    # ------------------------------------------------------------------
    # Member Click Custom Popup & Actions
    # ------------------------------------------------------------------

    def _roster_entry_by_id(self, client_id: int | None) -> dict[str, Any] | None:
        if self._roster is None or client_id is None:
            return None
        for entry in self._roster:
            if entry.get('client_id') == client_id:
                return entry
        return None

    def _on_party_member_press(
        self, client_id: int, is_host: bool, widget: bui.Widget
    ) -> None:
        if bs.get_foreground_host_session() is not None:
            kick_str: bui.Lstr | bui.LangStr = _classicassets.strings.ui.kick
        else:
            kick_str = _classicassets.strings.party.kick_vote

        choices = ['kick', 'mention', 'info', 'adminkick']
        choices_display: list[bui.Lstr | bui.LangStr] = [
            kick_str,
            _lstr('Mention / Alias'),
            _lstr('Info'),
            _lstr(f'Kick ID:{client_id}'),
        ]

        custom_actions = self._get_custom_actions()
        if custom_actions:
            choices.append('customAction')
            choices_display.append(_lstr('Custom Action'))

        self._menu_popup = PopupMenuWindow(
            position=widget.get_screen_space_center(),
            scale=_popup_scale(),
            choices=choices,
            choices_display=choices_display,
            current_choice='mention',
            delegate=self,
        )
        self._popup_type = 'partyMemberPress'
        self._popup_party_member_client_id = client_id
        self._popup_party_member_is_host = is_host
        self._popup_member_widget = widget

    def _get_custom_actions(self) -> dict[str, str]:
        try:
            path = os.path.join(RecordFilesDir, 'Settings.json')
            if os.path.isfile(path):
                with open(path, 'r', encoding='utf-8') as f:
                    data = json.load(f)
                sets = data.get('Custom_PartyWindow_Sets', {})
                actions = sets.get('partyMemberPress_Custom', {})
                if isinstance(actions, dict):
                    return actions
        except Exception:
            pass
        return {}

    def _start_kick_or_vote(self) -> None:
        client_id = self._popup_party_member_client_id
        if self._popup_party_member_is_host or client_id == -1:
            _play_error_sound()
            bui.screenmessage(
                _classicassets.strings.party.cant_kick_host, color=(1, 0, 0)
            )
            return
        if client_id is None:
            return

        # Host directly kicks with ban time selector.
        if bs.get_foreground_host_session() is not None:
            self._popup_type = 'banTimePress'
            times = [0, 30, 60, 120, 300, 600, 900, 1800, 3600, 7200, 99999999]
            self._menu_popup = PopupMenuWindow(
                position=self._root_widget.get_screen_space_center(),
                scale=_popup_scale(),
                choices=[str(t) for t in times],
                choices_display=_lstr_list([f'Ban for {t} second(s).' for t in times]),
                current_choice='300',
                delegate=self,
            )
            return

        # Client: check for new Host DocUI kick vote request.
        kick_req = self._kick_request(client_id)
        if kick_req is not None:
            bui.screenmessage('Starting kick vote...', color=(0.8, 0.9, 1.0))
            threading.Thread(
                target=_run_docui_kick_flow,
                args=(kick_req,),
                daemon=True,
            ).start()
            return

        # Legacy fallback for older hosts without host_ui kick page.
        info = bs.get_connection_to_host_info_2()
        if info is None or info.build_number < 14248 or info.build_number >= HOST_UI_MIN_BUILD:
            _play_error_sound()
            bui.screenmessage(
                _commonassets.strings.status.not_available, color=(1, 0, 0)
            )
            return
        if not bs.disconnect_client(client_id, ban_time=5 * 60):
            _play_error_sound()
            bui.screenmessage(
                _commonassets.strings.status.not_available, color=(1, 0, 0)
            )

    def _open_mention_popup(self, popup_window: PopupMenuWindow) -> None:
        entry = self._roster_entry_by_id(self._popup_party_member_client_id)
        if entry is None:
            bui.screenmessage('Player no longer in party.', color=(1, 0, 0))
            return

        account = str(entry.get('display_string', ''))
        display_items: list[str] = []
        choice_codes: list[str] = []

        if account:
            display_items.append(f'ID: {account}')
            choice_codes.append(f'mention:{account}')

        for p in entry.get('players') or []:
            pname = str(p.get('name_full') or p.get('name') or '')
            if pname and f'mention:{pname}' not in choice_codes:
                display_items.append(f'Name: {pname}')
                choice_codes.append(f'mention:{pname}')

        nick = self._get_nick(account)
        if nick:
            display_items.append(f'Alias: {nick}')
            choice_codes.append(f'mention:{nick}')

        display_items.append('Set / Edit Alias...')
        choice_codes.append(f'set_alias:{account}')

        self._menu_popup = PopupMenuWindow(
            position=popup_window.root_widget.get_screen_space_center(),
            scale=_popup_scale(),
            choices=choice_codes,
            choices_display=_lstr_list(display_items),
            current_choice=choice_codes[0],
            delegate=self,
        )
        self._popup_type = 'mentionSelect'

    def _open_member_docui_info(self) -> None:
        browse = self._client_page_browse(self._popup_party_member_client_id)
        if browse is None:
            _play_error_sound()
            bui.screenmessage(
                'Member info page is not available on this host.',
                color=(1.0, 0.4, 0.4),
            )
            return
        origin_w = getattr(self, '_popup_member_widget', None) or self._root_widget
        show_host_docui_page(browse, origin_widget=origin_w)
        self.close()

    # ------------------------------------------------------------------
    # Party Menu ('...' Button)
    # ------------------------------------------------------------------

    def _on_menu_button_press(self) -> None:
        is_muted = bool(bui.app.config.resolve('Chat Muted'))
        is_logging = bool(_get_cfg(CFG_CHAT_LOGGER, False))

        choices: list[str] = ['unmute' if is_muted else 'mute']
        choices_display: list[bui.Lstr | bui.LangStr] = [
            _classicassets.strings.party.unmute_chat
            if is_muted
            else _classicassets.strings.party.mute_chat
        ]

        assert bui.app.classic is not None
        host_buttons = bui.app.classic.host_ui.get_shown_buttons(
            hui.ButtonPlacement.PARTY_MENU
        )
        for i, button in enumerate(host_buttons):
            choices.append(f'host{i}')
            choices_display.append(button_label(button))
        self._menu_host_buttons = host_buttons

        server_info = bs.get_connection_to_host_info_2()
        if server_info is not None and server_info.allow_favorites:
            choices.append('add_to_favorites')
            choices_display.append(_classicassets.strings.party.add_to_favorites)

        choices.extend(
            [
                'addQuickReply',
                'removeQuickReply',
                'chatlogger',
                'resetGameRecord',
                'apw_settings',
                'credits',
            ]
        )
        choices_display.extend(
            [
                _lstr('Add a Quick Reply'),
                _lstr('Remove a Quick Reply'),
                _lstr(
                    'Turn off Chat Logger'
                    if is_logging
                    else 'Turn on Chat Logger'
                ),
                _lstr('Save Recording'),
                _lstr('Plugin Settings'),
                _lstr('Credits'),
            ]
        )

        self._menu_popup = PopupMenuWindow(
            position=self._menu_button.get_screen_space_center(),
            scale=_popup_scale(),
            choices=choices,
            choices_display=choices_display,
            current_choice='unmute' if is_muted else 'mute',
            delegate=self,
        )
        self._popup_type = 'menu'

    def _reset_game_record(self) -> None:
        try:
            dir_path = _babase.get_replays_dir()
            cur_file = os.path.join(dir_path, '__lastReplay.brp')
            stamp = datetime.datetime.now().strftime('%Y_%m_%d_%H_%M_%S')
            default_name = babase.Lstr(resource='replayNameDefaultText').evaluate()
            new_name = f'{default_name} ({stamp}).brp'
            new_file = os.path.join(dir_path, new_name)
            shutil.copyfile(cur_file, new_file)
            bui.screenmessage(f'Game replay {new_name} is saved.', color=(0.5, 1, 0.5))
        except Exception as exc:
            _print_exception('Failed to save replay')
            bui.screenmessage(f'Error saving replay: {exc}', color=(1, 0, 0))

    # ------------------------------------------------------------------
    # Popup Selection Router
    # ------------------------------------------------------------------

    def popup_menu_selected_choice(
        self, popup_window: PopupMenuWindow, choice: str
    ) -> None:
        if self._popup_type == 'banTimePress':
            if not _babase.disconnect_client(
                self._popup_party_member_client_id, ban_time=int(choice)
            ):
                _play_error_sound()
                bui.screenmessage(
                    _commonassets.strings.status.not_available, color=(1, 0, 0)
                )

        elif self._popup_type == 'chatMessagePress':
            if choice == 'mute_sender':
                sender_key = self._msg_user_selected.split(':', 1)[0]
                if sender_key in unmuted_names:
                    unmuted_names.remove(sender_key)
            elif choice == 'unmute_sender':
                sender_key = self._msg_user_selected.split(':', 1)[0]
                if sender_key not in unmuted_names:
                    unmuted_names.append(sender_key)
            else:
                self._on_chat_popup_choice(
                    choice, popup_window.get_choice_widget(choice)
                )

        elif self._popup_type == 'partyMemberPress':
            if choice == 'kick':
                self._start_kick_or_vote()
            elif choice == 'mention':
                self._open_mention_popup(popup_window)
            elif choice == 'info':
                self._open_member_docui_info()
            elif choice == 'adminkick':
                entry = self._roster_entry_by_id(self._popup_party_member_client_id)
                who = (
                    entry.get('display_string', '')
                    if entry is not None
                    else str(self._popup_party_member_client_id)
                )
                ConfirmWindow(
                    text=f'Are you sure to use admin command to kick {who}?',
                    action=bui.CallStrict(
                        bs.chatmessage,
                        f'/kick {self._popup_party_member_client_id}',
                    ),
                    cancel_button=True,
                    cancel_is_selected=True,
                    color=self._bg_color,
                    origin_widget=self.get_root_widget(),
                )
            elif choice == 'customAction':
                actions = self._get_custom_actions()
                if actions:
                    keys = list(actions.keys())
                    vals = list(actions.values())
                    self._menu_popup = PopupMenuWindow(
                        position=popup_window.root_widget.get_screen_space_center(),
                        scale=_popup_scale(),
                        choices=vals,
                        choices_display=_lstr_list(keys),
                        current_choice=vals[0],
                        delegate=self,
                    )
                    self._popup_type = 'customActionExec'

        elif self._popup_type == 'mentionSelect':
            if choice.startswith('mention:'):
                self._edit_text_msg_box(choice[len('mention:'):], 'add')
            elif choice.startswith('set_alias:'):
                self._open_nick_rename_dialog(choice[len('set_alias:'):])

        elif self._popup_type == 'customActionExec':
            try:
                exec(choice)
            except Exception as exc:
                bui.screenmessage(repr(exc), color=(1, 0, 0))

        elif self._popup_type == 'QuickMessageSelect':
            self._edit_text_msg_box(choice, 'add')

        elif self._popup_type == 'removeQuickReplySelect':
            data = self._get_quick_responds()
            if choice in data:
                data.remove(choice)
                self._write_quick_responds(data)
                bui.screenmessage(f"'{choice}' is removed.", color=(1, 0.3, 0.3))

        elif self._popup_type == 'menu':
            if choice in ('mute', 'unmute'):
                cfg = bui.app.config
                cfg['Chat Muted'] = choice == 'mute'
                cfg.apply_and_commit()
                self._display_old_msgs = True
                self._update()
            elif choice.startswith('host'):
                try:
                    button = self._menu_host_buttons[int(choice[4:])]
                except (ValueError, IndexError):
                    button = None
                if button is not None:
                    self.close()
                    bascenev1lib_party.show_host_docui_window(button)
            elif choice == 'add_to_favorites':
                info = bs.get_connection_to_host_info_2()
                if info is not None:
                    self._add_to_favorites(
                        name=info.name,
                        address=info.address,
                        port_num=info.port,
                    )
            elif choice == 'addQuickReply':
                new_reply = cast(
                    str, bui.textwidget(query=self._text_field)
                ).strip()
                if new_reply:
                    data = self._get_quick_responds()
                    data.append(new_reply)
                    self._write_quick_responds(data)
                    bui.screenmessage(
                        f"'{new_reply}' is added.", color=(0, 1, 0)
                    )
                else:
                    bui.screenmessage(
                        'Type a message first to add as quick reply.',
                        color=(1, 0.7, 0.2),
                    )
            elif choice == 'removeQuickReply':
                replies = self._get_quick_responds()
                if replies:
                    self._menu_popup = PopupMenuWindow(
                        position=self._text_field.get_screen_space_center(),
                        scale=_popup_scale(),
                        choices=replies,
                        choices_display=_lstr_list(replies),
                        current_choice=replies[0],
                        delegate=self,
                    )
                    self._popup_type = 'removeQuickReplySelect'
            elif choice == 'chatlogger':
                new_val = not bool(_get_cfg(CFG_CHAT_LOGGER, False))
                _set_cfg(CFG_CHAT_LOGGER, new_val)
                _chat_logger.sync()
                bui.screenmessage(
                    f"Chat logger turned {'ON' if new_val else 'OFF'}",
                    color=(0.6, 0.9, 0.6),
                )
            elif choice == 'resetGameRecord':
                ConfirmWindow(
                    text='Save a copy of the latest replay?',
                    action=self._reset_game_record,
                    cancel_button=True,
                    cancel_is_selected=True,
                    color=self._bg_color,
                    origin_widget=self.get_root_widget(),
                )
            elif choice == 'apw_settings':
                AdvancedPartySettingsWindow(
                    origin_widget=self._menu_button,
                    on_close_callback=self._refresh_from_settings,
                )
            elif choice == 'credits':
                ConfirmWindow(
                    text=(
                        'AdvancedPartyWindow v3.0.0\n'
                        'By Mr.Smoothy & Plasma Boson\n'
                        'Modernized for Ballistica API 9+'
                    ),
                    action=bui.CallStrict(
                        bui.open_url, 'https://discord.gg/ucyaesh'
                    ),
                    width=420,
                    height=180,
                    cancel_button=True,
                    color=self._bg_color,
                    ok_text='More mods >',
                    origin_widget=self.get_root_widget(),
                )


# ---------------------------------------------------------------------------
# Plugin Entrypoint
# ---------------------------------------------------------------------------

# ba_meta export babase.Plugin


class bySmoothy(babase.Plugin):
    """AdvancedPartyWindow plugin."""

    def __init__(self) -> None:
        bs.connect_to_party = newconnect_to_party
        bascenev1lib_party.PartyWindow = ModifiedPartyWindow
        PingThread().start()
        _chat_logger.sync()
        _custom_chat_watcher.start()

    def has_settings_ui(self) -> bool:
        return True

    def show_settings_ui(self, source_widget: Any | None) -> None:
        AdvancedPartySettingsWindow(origin_widget=source_widget)
