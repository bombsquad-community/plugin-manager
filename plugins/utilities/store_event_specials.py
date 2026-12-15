"""
This is free and unencumbered software released into the public domain.
Anyone is free to copy, modify, publish, use, compile, sell, or
distribute this software, either in source code form or as a compiled
binary, for any purpose, commercial or non-commercial, and by any
means.
In jurisdictions that recognize copyright laws, the author or authors
of this software dedicate any and all copyright interest in the
software to the public domain. We make this dedication for the benefit
of the public at large and to the detriment of our heirs and
successors. We intend this dedication to be an overt act of
relinquishment in perpetuity of all present and future rights to this
software under copyright law.
THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND,
EXPRESS OR IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF
MERCHANTABILITY, FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT.
IN NO EVENT SHALL THE AUTHORS BE LIABLE FOR ANY CLAIM, DAMAGES OR
OTHER LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE,
ARISING FROM, OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR
OTHER DEALINGS IN THE SOFTWARE.
For more information, please refer to <http://unlicense.org/>
"""

# ba_meta require api 9

from typing import List, Dict, Any

import babase
import bauiv1 as bui
# BombSquad 1.8 replaced the classic store browser with a doc-ui store.
try:
    from bauiv1lib.store.browser import StoreBrowserWindow
except ImportError:
    StoreBrowserWindow = None

plugman = dict(
    plugin_name="store_event_specials",
    description="Exposes event-special store items not normally available for purchase",
    external_url="",
    authors=[
        {"name": "Rikko", "email": "rikkolovescats@proton.me",
            "discord": "rikkolovescats", "github": "rikkolovescats"},
    ],
    version="3.0.1",
)
original_get_store_layout = bui.app.classic.store.get_store_layout


def add_special_characters(layout:
                           Dict[str, List[Dict[str, Any]]]) -> Dict[str, List[Dict[str, Any]]]:
    special_characters = [
        'characters.bunny',
        'characters.taobaomascot',
        'characters.santa'
    ]
    for character in special_characters:
        if character not in layout['characters'][0]['items']:
            layout['characters'][0]['items'].append(character)


def add_special_minigames(layout:
                          Dict[str, List[Dict[str, Any]]]) -> Dict[str, List[Dict[str, Any]]]:
    special_minigames = [
        'games.easter_egg_hunt',
    ]
    for minigame in special_minigames:
        if minigame not in layout['minigames'][0]['items']:
            layout['minigames'][0]['items'].append(minigame)


def modified_get_store_layout() -> Dict[str, List[Dict[str, Any]]]:
    layout = original_get_store_layout()
    add_special_characters(layout)
    add_special_minigames(layout)
    return layout


def _show_docui_store(button) -> None:
    """Open the 1.8 store the way the game's own buttons do."""
    import bacommon.docui.routes.classicstore as sroutes
    from bauiv1lib.docui import DocUIWindow
    from bauiv1lib.store import StoreUIController
    from bauiv1lib.account.signin import show_sign_in_prompt
    from bauiv1lib.connectivity import wait_for_connectivity

    if bui.app.plus.accounts.primary is None:
        show_sign_in_prompt()
        return
    wait_for_connectivity(
        on_connected=lambda: bui.app.ui_v1.auxiliary_window_activate(
            win_type=DocUIWindow,
            win_create_call=bui.CallStrict(
                StoreUIController().create_window,
                sroutes.Root(),
                origin_widget=button,
                uiopenstateid='classicstore',
            ),
            win_extra_type_id=StoreUIController.get_window_extra_type_id(),
        )
    )


# ba_meta export babase.Plugin
class Main(babase.Plugin):
    def on_app_running(self) -> None:
        bui.app.classic.store.get_store_layout = modified_get_store_layout

    def has_settings_ui(self):
        return True

    def show_settings_ui(self, button):
        if StoreBrowserWindow is None:
            _show_docui_store(button)
            return
        try:
            main_window = bui.app.ui_v1.get_main_window()
            if main_window:
                main_window.main_window_replace(lambda: StoreBrowserWindow(
                    show_tab=StoreBrowserWindow.TabID.MINIGAMES,
                    origin_widget=button,
                )
                )
            else:
                StoreBrowserWindow(
                    show_tab=StoreBrowserWindow.TabID.MINIGAMES,
                    origin_widget=button,
                )
        except Exception as e:
            print(e)
