import dataclasses
import hashlib
import json
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch
from PIL import Image,ImageDraw
from app import report_settings,proof_package
from app.project_store import write_json,shot_key
from app.dedup.processor import ProcessingCancelled


class ReportingTests(unittest.TestCase):
    def test_owned_marks_and_config_validation_and_report_refresh(self):
        from app.cost_report.delivery import export_cost_png
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);paper=root/'stamp.jpg';im=Image.new('RGB',(180,100),'white');ImageDraw.Draw(im).rectangle((30,25,150,75),fill='red');im.save(paper)
            with patch('app.report_settings.directory',return_value=root/'settings'):
                mark=report_settings.import_mark(paper,'seal');paper.unlink()
                with Image.open(mark) as cleaned:
                    self.assertEqual(cleaned.mode,'RGBA');self.assertLess(cleaned.width,180)
                values=dict(report_settings.DEFAULTS,institution='测试机构',investment_wan='100.50',actor_pay_percent='30',seal=mark)
                report_settings.save(values);self.assertEqual(report_settings.load()['investment_wan'],'100.5')
                first=export_cost_png(root,root,'测试作品','12',120,None,lambda:False,report_profile=report_settings.snapshot())
                values['institution']='新的测试机构';report_settings.save(values)
                second=export_cost_png(root,root,'测试作品','12',120,None,lambda:False,report_profile=report_settings.snapshot())
                self.assertNotEqual(first,second)
                with Image.open(second) as rendered:self.assertEqual(rendered.size,(1472,2082))
                for key,value in [('actor_pay_percent','101'),('investment_wan','NaN'),('investment_wan','-1'),('report_date','明天')]:
                    with self.subTest(key=key,value=value),self.assertRaises(ValueError):report_settings.validate(dict(values,**{key:value}))


    def test_word_table_uses_configured_financial_fields(self):
        from app.cost_report.word_export import export_work_summary
        from docx import Document
        with tempfile.TemporaryDirectory() as d:
            profile=dict(report_settings.DEFAULTS,institution='机构',investment_wan='100',actor_pay_percent='30')
            path=export_work_summary(Path(d)/'report.docx','作品',3,360,report_profile=profile)
            cells=[c.text for c in Document(path).tables[0].rows[1].cells]
            self.assertEqual(cells[-2:],['100 万元','30 %'])


class ProofTests(unittest.TestCase):
    def fixture(self,out):
        root=out/'AI分镜工程图';root.mkdir()
        Image.new('RGB',(100,60),'blue').save(root/'preview.jpg')
        Image.new('RGB',(100,60),'red').save(root/'reference.jpg')
        episode=dict(episode=1,sourcePath='原片.mp4',sourceFingerprint='f'*64,shots=[dict(index=1,startMs=0,endMs=2000,previewPath='preview.jpg',referencePaths=['reference.jpg'],analysisStatus='complete',analysis=dict(prompt='旧提示词',api_key='SECRET-RAW'),analysisRoute={'model':'model-test','api_key':'SECRET-ROUTE'})])
        write_json(root/'episode-0001.json',episode)
        write_json(out/'.workbench-edits.json',{shot_key(episode,episode['shots'][0]):dict(prompt='=人工新提示词 sk-123456789abc',updatedAt='today')})
        write_json(out/'ai_config.json',{'api_key':'NEVER-PACK'})
        write_json(out/'.delivery-state.json',{'request':{},'steps':{'poster':{'status':'failed','label':'海报','kind':'poster','error':'api_key=privatevalue'}}})
        return root

    def test_snapshot_contains_actual_edits_hashes_and_no_keys(self):
        with tempfile.TemporaryDirectory() as d:
            out=Path(d);self.fixture(out)
            for name in ['成本配置_old.png','成本配置_current.png']:Image.new('RGB',(10,10)).save(out/name)
            write_json(out/'.cost-report-state.json',{'file':'成本配置_current.png'})
            target=proof_package.build_proof(out)
            self.assertTrue(proof_package.verify_proof(target))
            with zipfile.ZipFile(target) as z:
                names=z.namelist()
                self.assertIn('files/AI分镜工程图/reference.jpg',names)
                self.assertIn('files/成本配置_current.png',names)
                self.assertNotIn('files/成本配置_old.png',names)
                self.assertFalse(any('ai_config' in n or 'delivery-state' in n for n in names))
                text=z.read('project.json').decode();self.assertNotIn('SECRET',text);self.assertNotIn('privatevalue',text);self.assertNotIn('sk-123',text)
                data=json.loads(text);self.assertIn('人工新提示词',data['episodes'][0]['shots'][0]['analysis']['prompt'])
                self.assertEqual(len(data['incompleteSteps']),1)
                self.assertIn("'=人工",z.read('shots.csv').decode('utf-8-sig'))
                page=z.read('index.html').decode()
                self.assertIn('资产与参考',page);self.assertIn('成本配置_current.png',page)
                self.assertIn('未完成项与未归档素材',page);self.assertNotIn('privatevalue',page)
                entries=json.loads(z.read('manifest.json'))['files']
                for row in entries:self.assertEqual(hashlib.sha256(z.read(row['path'])).hexdigest(),row['sha256'])

    def test_escape_and_cancel_do_not_replace_previous_package(self):
        with tempfile.TemporaryDirectory() as d:
            out=Path(d)/'out';out.mkdir();root=self.fixture(out)
            target=proof_package.build_proof(out);before=target.read_bytes()
            with self.assertRaises(ProcessingCancelled):proof_package.build_proof(out,should_stop=lambda:True)
            self.assertEqual(target.read_bytes(),before)
            data=json.loads((root/'episode-0001.json').read_text());data['shots'][0]['previewPath']='../../outside.jpg';write_json(root/'episode-0001.json',data)
            Image.new('RGB',(10,10)).save(Path(d)/'outside.jpg')
            with self.assertRaises(ValueError):proof_package.build_proof(out)
            self.assertEqual(target.read_bytes(),before)

    def test_tampered_archive_is_rejected(self):
        with tempfile.TemporaryDirectory() as d:
            out=Path(d);self.fixture(out);target=proof_package.build_proof(out)
            with zipfile.ZipFile(target) as z:content={n:z.read(n) for n in z.namelist()}
            content['shots.csv']=b'tampered'
            with zipfile.ZipFile(target,'w') as z:
                for n,b in content.items():z.writestr(n,b)
            with self.assertRaises(ValueError):proof_package.verify_proof(target)


    def test_missing_media_is_listed_without_discarding_other_evidence(self):
        with tempfile.TemporaryDirectory() as d:
            out=Path(d);root=self.fixture(out);(root/'reference.jpg').unlink()
            write_json(out/'AI资产库/assets.json',{'assets':[dict(id='asset-1',name='缺失的设定图',status='failed',imagePath='AI资产库/missing.png')],'references':[]})
            target=proof_package.build_proof(out)
            with zipfile.ZipFile(target) as archive:
                data=json.loads(archive.read('project.json'))
                self.assertEqual(len(data['omissions']),2)
                self.assertEqual(data['episodes'][0]['shots'][0]['referencePaths'],[])
                self.assertEqual(data['assets'][0]['mediaStatus'],'missing_or_omitted')
                self.assertIn('files/AI分镜工程图/preview.jpg',archive.namelist())
                self.assertNotIn('files/AI分镜工程图/reference.jpg',archive.namelist())
                self.assertIn('素材缺失',archive.read('index.html').decode())
            self.assertTrue(proof_package.verify_proof(target))
