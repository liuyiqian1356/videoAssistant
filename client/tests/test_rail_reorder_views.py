import tempfile
import tkinter as tk
import unittest
from pathlib import Path
from app.ui import theme
from app.ui.rail_panel import RailPanel
from app.ui.reorder_panel import ReorderPanel


class RailReorderViewsTests(unittest.TestCase):
    def test_reorder_moves_are_manual_and_both_pages_shutdown_cleanly(self):
        root=tk.Tk();root.withdraw();theme.apply(root)
        rail=RailPanel(root);reorder=ReorderPanel(root)
        try:
            reorder.plan=dict(schema=1,sources=[dict(episode=1,path='/tmp/a.mp4',fingerprint='a'*64,duration=3,summary='依据一'),dict(episode=2,path='/tmp/b.mp4',fingerprint='b'*64,duration=4,summary='依据二')],order=[1,2],dependencies=[],reasons={},origin='manual')
            reorder.refresh(1);reorder.move(1)
            self.assertEqual(reorder.plan['order'],[2,1]);self.assertEqual(reorder.plan['origin'],'manual-edited')
            reorder.reset();self.assertEqual(reorder.plan['order'],[1,2])
            self.assertEqual(rail.seconds.get(),'120');self.assertFalse(rail.running)
            root.update_idletasks()
        finally:rail.shutdown();reorder.shutdown();root.destroy()
