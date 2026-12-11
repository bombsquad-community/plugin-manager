# ba_meta require api 9
"""Always fails when its button is clicked.

The UI crawl installs this next to the catalog's plugins. If its error is missing
from the result, the crawl can't be trusted to find other errors either.
"""

import babase
import bauiv1 as bui


def fail():
    # The same text as CANARY_MESSAGE in report.py.
    raise RuntimeError("ui-crawl canary")


# ba_meta export babase.Plugin
class Canary(babase.Plugin):
    def has_settings_ui(self):
        return True

    def show_settings_ui(self, source_widget):
        root = bui.containerwidget(
            parent=bui.get_special_widget("overlay_stack"), size=(300, 200))
        bui.buttonwidget(parent=root, position=(50, 50), size=(200, 60), label="Canary",
                         on_activate_call=fail)
