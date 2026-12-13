import copy
import dataclasses
import json
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch
from PIL import Image,ImageDraw
from app import report_templates as templates,report_settings,batch_queue,task_center,works
from app.cost_report.delivery import export_cost_png


class ReportTemplateTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup);self.root=Path(self.temp.name)
        self.store=templates.Store(self.root/'library')
        self.source=self.root/'blank.png';Image.new('RGB',(1000,1400),'white').save(self.source)
        self.key=self.store.import_file(self.source,'标准底稿')
        self.first=Path(self.store.list()[0]['path'])
        self.fields=[templates.field('title',x=.1,y=.15,width=.8,height=.1),templates.field('institution',x=.15,y=.6,width=.7,height=.05)]
        self.path=self.store.save(self.key,self.fields)
    def test_calibration_versions_are_immutable_and_detect_tampered_background(self):
        before=templates.sha(self.path)
        edited=copy.deepcopy(self.fields);edited[0]['y']=.2
        later=self.store.save(self.key,edited)
        self.assertNotEqual(later,self.path);self.assertEqual(templates.sha(self.path),before)
        self.assertEqual(templates.load(self.path)['fields'][0]['y'],.15)
        self.assertEqual(templates.load(later)['fields'][0]['y'],.2)
        (later.parent/'page-0001.png').write_bytes(b'corrupt')
        with self.assertRaisesRegex(ValueError,'变化'):templates.load(later)
    def test_verified_template_pack_roundtrip_and_traversal_rejected(self):
        target=self.root/'portable.zip';self.store.export(self.key,target)
        other=templates.Store(self.root/'other');key=other.import_file(target,'另一台电脑')
        value=templates.load(other.list()[0]['path']);self.assertEqual(value['fields'],self.fields)
        bad=self.root/'bad.zip'
        with zipfile.ZipFile(bad,'w') as z:z.writestr('../outside','no')
        with self.assertRaisesRegex(ValueError,'路径'):other.import_file(bad,'不可导入')
        self.assertFalse((self.root/'outside').exists());self.assertEqual(len(other.list()),1)
    def test_managed_png_cost_delivery_does_not_require_office(self):
        out=self.root/'out';out.mkdir();source=self.root/'source';source.mkdir()
        profile=report_settings.validate({'institution':'测试制作机构','cost_template':str(self.path)})
        with patch('app.cost_report.delivery.shutil.which',return_value=None):
            result=export_cost_png(source,out,'测试剧名',12,1440,None,lambda:False,report_profile=profile)
            with Image.open(result) as image:
                self.assertEqual(image.size,(1000,1400))
                self.assertIsNotNone(image.crop((100,210,900,350)).convert('L').point(lambda p:255-p).getbbox())
            self.assertEqual(result,export_cost_png(source,out,'测试剧名',12,1440,None,lambda:False,report_profile=profile))
    def test_pdf_import_preserves_all_pages_and_recovers_field_suggestions(self):
        import fitz
        pdf=self.root/'two.pdf'
        with fitz.open() as doc:
            for text in ('作品名称','报审机构'):
                page=doc.new_page();page.insert_text((50,100),text,fontname='china-s',fontsize=14)
            doc.save(pdf)
        key=self.store.import_file(pdf,'两页表单');row=next(r for r in self.store.list() if r['id']==key)
        data=templates.load(row['path']);self.assertEqual(len(data['pages']),2)
        self.assertEqual({f['key'] for f in data['fields']},{'title','institution'})
        images=templates.render_pages(row['path'],'新作品',2,240,{'institution':'机构名称'},preview=True)
        self.assertEqual(len(images),2)
    def test_invalid_geometry_and_overflow_never_replace_old_delivery(self):
        fields=copy.deepcopy(self.fields);fields[0]['x']=.95
        with self.assertRaisesRegex(ValueError,'超出'):self.store.save(self.key,fields)
        output=self.root/'old.png';output.write_bytes(b'previous')
        fields=copy.deepcopy(self.fields);fields[0].update(width=.003,height=.001)
        path=self.store.save(self.key,fields)
        with self.assertRaises(ValueError):templates.render(path,output,'长标题'*500,1,60,{})
        self.assertEqual(output.read_bytes(),b'previous')
    def test_batch_freezes_selected_template_version_before_processing(self):
        src=self.root/'video';src.mkdir();(src/'episode.mp4').write_bytes(b'fixture')
        profile=report_settings.validate({'cost_template':str(self.path)})
        registry=task_center.Registry(self.root/'tasks.db')
        req=works.WorkRequest(src,self.root/'out','作品',deliver_cost=True,mode=works.MODE_NORMAL,generated_synopsis='简介')
        with patch('app.works._report_snapshot',return_value=profile):batch=batch_queue.enqueue([req],registry=registry)
        updated=copy.deepcopy(self.fields);updated[0]['x']=.2;latest=self.store.save(self.key,updated)
        data=batch_queue.get(batch,registry=registry)['tasks'][0]
        self.assertEqual(registry.get(data['id'])['request']['report_profile']['cost_template'],str(self.path))
        self.assertNotEqual(str(latest),str(self.path))
        with patch('app.works.run_work',return_value=(1,0)) as run:batch_queue.run(batch,registry=registry)
        self.assertEqual(run.call_args.args[0].report_profile['cost_template'],str(self.path))
