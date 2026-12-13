import dataclasses
import tempfile
import unittest
from pathlib import Path
from app import processing_schemes as schemes
from app.dedup.processor import VideoSettings,SMART

class SchemeTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup);self.root=Path(self.temp.name)
        self.store=schemes.Store(self.root/'schemes.db')
        self.value=dict(schema=schemes.SCHEMA,name='两集成一集',mode=SMART,settings=dataclasses.asdict(VideoSettings()),options={'merge_episodes':2,'deliver_report':True})
    def test_roundtrip_portable_and_shared_store(self):
        key=self.store.save(self.value);path=self.store.export_file(key,self.root/'方案.json')
        other=schemes.Store(self.root/'another.db');imported=other.import_file(path)
        self.assertEqual(other.get(imported),self.value)
        self.assertEqual(schemes.Store(self.store.path).get(key),self.value)
    def test_update_conflict_delete_and_failed_import_preserve_existing(self):
        key=self.store.save(self.value)
        with self.assertRaisesRegex(ValueError,'同名'):self.store.save(self.value)
        self.value['name']='已改名';self.store.save(self.value,key=key)
        self.assertEqual(self.store.get(key)['name'],'已改名')
        path=self.root/'bad.json';path.write_text('{',encoding='utf-8')
        with self.assertRaises(ValueError):self.store.import_file(path)
        self.assertEqual(len(self.store.list()),1);self.store.delete(key);self.assertEqual(self.store.list(),[])
    def test_refuses_credentials_and_incompatible_or_malformed_fields(self):
        for key,value in [('api_key','secret'),('input_dir','/private')]:
            payload=dict(self.value,**{key:value})
            with self.assertRaises(ValueError):self.store.save(payload)
        self.value['settings']['speed']=True
        with self.assertRaisesRegex(ValueError,'类型'):self.store.save(self.value)
        self.value['settings']['speed']=float('nan')
        with self.assertRaises(ValueError):self.store.save(self.value)
    def test_rejects_conflicting_merge_and_transcript_dependencies(self):
        self.value['settings']['merge_full_series']=True
        with self.assertRaisesRegex(ValueError,'同时'):self.store.save(self.value)
        self.value['settings']['merge_full_series']=False;self.value['options']['rail_transcript']=True
        with self.assertRaisesRegex(ValueError,'分轨'):self.store.save(self.value)
    def test_export_cannot_destroy_live_store(self):
        key=self.store.save(self.value)
        with self.assertRaises(ValueError):self.store.export_file(key,self.store.path)
        self.assertEqual(self.store.get(key)['name'],self.value['name'])

    def test_builtin_recipes_are_visible_without_creating_or_overwriting_user_records(self):
        rows=self.store.list(include_builtins=True);self.assertEqual(len(rows),4)
        self.assertEqual(self.store.list(),[])
        for row in rows:self.assertEqual(schemes.validate(self.store.get(row['id'])),self.store.get(row['id']))
        series=self.store.get('builtin:series');self.assertTrue(series['settings']['merge_full_series']);self.assertEqual(series['settings']['long_video_segment_minutes'],2)
        standard=self.store.get('builtin:standard');self.assertTrue(standard['options']['deliver_workbench']);self.assertFalse(standard['options']['deliver_demo_video']);self.assertFalse(standard['options']['deliver_clips']);self.assertFalse(standard['options']['deliver_report'])
        with self.assertRaises(ValueError):self.store.delete('builtin:standard')
        with self.assertRaises(ValueError):self.store.save(standard,key='builtin:standard')
        standard['name']='我的标准交付';key=self.store.save(standard)
        self.assertEqual(len(self.store.list(include_builtins=True)),5);self.assertEqual(self.store.get(key)['name'],'我的标准交付')
