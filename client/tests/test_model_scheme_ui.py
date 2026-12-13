import copy,tempfile,tkinter as tk,unittest
from pathlib import Path
from unittest.mock import patch
from app.ui import theme
from app.ui.ai_config_dialog import AIConfigDialog
from app.ui.scheme_dialog import manage_schemes
from app.ai_storyboard import config
from app import processing_schemes

class ModelSchemeUITests(unittest.TestCase):
    def root(self):
        root=tk.Tk();root.withdraw();theme.apply(root);self.addCleanup(root.destroy);return root
    def test_models_use_authoritative_list_and_domestic_ui_keeps_credentials(self):
        root=self.root();data=config.settings({});data['providers']['volcengine'].update(api_key='fixture-key',model='old-model',vision_model='old-model')
        with patch.object(AIConfigDialog,'refresh_models'):
            dialog=AIConfigDialog(root,data)
        self.assertNotIn('openai',dialog.pages)
        self.assertIn('vision',dialog.model_widgets['deepseek'])
        signature=dialog._model_signature('volcengine');request=object();dialog.model_requests['volcengine']=(request,signature)
        dialog._apply_models('volcengine',request,signature,{'text':(['new-model'],['new-model']),'vision':([],[])},[])
        self.assertEqual(dialog.model_widgets['volcengine']['text'].cget('values'),('new-model',))
        self.assertFalse(dialog.model_widgets['volcengine']['vision'].cget('values'))
        self.assertEqual(dialog.profiles['volcengine']['api_key'].get(),'fixture-key')
        self.assertEqual(data['providers']['volcengine']['model'],'old-model')

    def test_new_scheme_library_contains_ready_recipes_and_applies_selection(self):
        root=self.root();captured=[];errors=[]
        with tempfile.TemporaryDirectory() as tmp:
            store=processing_schemes.Store(Path(tmp)/'schemes.db')
            def descendants(widget):
                for child in widget.winfo_children():yield child;yield from descendants(child)
            def operate():
                top=next(w for w in root.winfo_children() if isinstance(w,tk.Toplevel))
                try:
                    widgets=list(descendants(top));tree=next(w for w in widgets if w.winfo_class()=='Treeview')
                    self.assertEqual(len(tree.get_children()),4)
                    tree.selection_set('builtin:series');tree.event_generate('<<TreeviewSelect>>');root.update_idletasks()
                    next(w for w in widgets if w.winfo_class()=='TButton' and w.cget('text')=='应用选中方案').invoke()
                except BaseException as e:errors.append(e)
                finally:
                    if top.winfo_exists():top.destroy()
            root.after(50,operate)
            with patch('app.ui.scheme_dialog.processing_schemes.Store',return_value=store):manage_schemes(root,lambda:None,captured.append)
        if errors:raise errors[0]
        self.assertTrue(captured[0]['settings']['merge_full_series']);self.assertEqual(captured[0]['settings']['long_video_segment_minutes'],2)
