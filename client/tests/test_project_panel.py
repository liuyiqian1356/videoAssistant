import tempfile,tkinter as tk,unittest
from pathlib import Path
from unittest.mock import patch
from PIL import Image
import test_project_workbench as fixtures
from app import asset_library
from app.ui.project_panel import ProjectPanel

class PanelTests(unittest.TestCase):
    def test_loading_binding_dialog_and_clean_shutdown(self):
        root=tk.Tk();root.withdraw();errors=[]
        root.report_callback_exception=lambda *args:errors.append(args)
        panel=ProjectPanel(root);panel.pack(fill='both',expand=True)
        try:
            with tempfile.TemporaryDirectory() as tmp:
                out=Path(tmp);fixtures.ProjectTests().prepare(out)
                source=out/'r.png';Image.new('RGB',(80,80),'blue').save(source)
                asset=asset_library.import_asset(out,source,'character','主人公')
                panel.folder.set(str(out));panel.reload();root.update()
                self.assertEqual(panel.current,(1,1))
                self.assertTrue(panel.import_btn.winfo_exists());self.assertTrue(panel.bind_btn.winfo_exists())
                panel.bind_assets();root.update()
                dialog=next(w for w in panel.winfo_children() if isinstance(w,tk.Toplevel))
                tree=next(w for w in dialog.winfo_children() if w.winfo_class()=='Treeview')
                tree.selection_set(asset['id'])
                button=next(w for w in dialog.winfo_children() if w.winfo_class()=='TButton')
                button.invoke();root.update()
                self.assertIn('主人公',panel.bound_label.cget('text'))
                with patch('app.ui.project_panel.filedialog.askopenfilename',return_value=str(source)):
                    panel.import_reference();root.update()
                dialog=next(w for w in panel.winfo_children() if isinstance(w,tk.Toplevel))
                dialog.destroy()
                panel.shutdown();root.update()
                self.assertEqual(errors,[])
        finally:
            if not panel.closed:panel.shutdown()
            root.destroy()
