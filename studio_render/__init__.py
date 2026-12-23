import os

import pcbnew
import wx


class StudioRender(pcbnew.ActionPlugin):
    def defaults(self):
        self.name = "Render Studio"
        self.category = "Render"
        self.description = "Render the board at any size with camera and light controls"
        self.show_toolbar_button = True
        self.icon_file_name = os.path.join(os.path.dirname(__file__), "icon.png")
        self.window = None

    def Run(self):
        from .window import StudioWindow

        path = pcbnew.GetBoard().GetFileName()
        if not path or not os.path.isfile(path):
            wx.MessageBox("Save the board first, then open Render Studio.", "Render Studio")
            return
        if self.window and self.window.board == path:
            self.window.launched()
            self.window.Raise()
            return
        if self.window:
            self.window.Close()
        parent = next((w for w in wx.GetTopLevelWindows() if w.GetName() == "PcbFrame"), None)
        self.window = StudioWindow(parent, path, pcbnew.SETTINGS_MANAGER.GetUserSettingsPath(),
                                   lambda: pcbnew.GetBoard().GetTimeStamp())
        self.window.launched()
        self.window.Bind(wx.EVT_WINDOW_DESTROY, self._gone)
        self.window.Show()

    def _gone(self, event):
        if event.GetEventObject() is self.window:
            self.window = None
        event.Skip()


StudioRender().register()
