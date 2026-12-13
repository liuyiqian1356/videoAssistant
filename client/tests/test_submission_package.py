import json
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch
from app import submission_package as package
from app.project_store import write_json
from app.proof_package import verify_proof
from app.dedup.processor import ProcessingCancelled


class SubmissionTests(unittest.TestCase):
    def fixture(self,root):
        (root/'作品-第1集.mp4').write_bytes(b'video1')
        for name in ('简介.txt','集数.txt','海报.jpg','成本配置_old.png','成本配置_current.png','AI分镜_作品.md','工程演示视频.mp4'):
            (root/name).write_bytes(name.encode())
        write_json(root/'.cost-report-state.json',{'file':'成本配置_current.png'})
        write_json(root/'private-model-config.json',{'api_key':'NEVER-PACK'})
        cache=root/'.delivery-cache';cache.mkdir();(cache/'private.mp4').write_bytes(b'cache')

    def test_archive_has_final_materials_only_and_verifiable_manifest(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);self.fixture(root)
            result=package.inspect_materials(root)
            self.assertEqual(result['videoCount'],1)
            # Fake MP4 bytes must now fail the actual media preflight.
            self.assertFalse(result['videoChecks'][0]['passed'])
            self.assertTrue(any('无法完成成片检查' in issue for issue in result['issues']))
            target=package.build_submission(root);self.assertTrue(verify_proof(target))
            with zipfile.ZipFile(target) as archive:
                names=archive.namelist()
                self.assertIn('交付文件/作品-第1集.mp4',names)
                self.assertIn('交付文件/成本配置_current.png',names)
                self.assertNotIn('交付文件/成本配置_old.png',names)
                self.assertFalse(any('private' in name for name in names))
                self.assertEqual(archive.getinfo('交付文件/作品-第1集.mp4').compress_type,zipfile.ZIP_STORED)
            target=package.build_submission(root,False)
            with zipfile.ZipFile(target) as archive:
                self.assertNotIn('交付文件/作品-第1集.mp4',archive.namelist())
                self.assertTrue(any('未归档成片' in text for text in json.loads(archive.read('报审检查.json'))['issues']))

    def test_full_series_uses_final_segments_not_mother_or_stale_episodes(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);self.fixture(root);mother=root/'作品-全剧.mp4';mother.write_bytes(b'mother')
            segment=root/'长剧分段'/'作品#分段001.mp4';segment.parent.mkdir();segment.write_bytes(b'final segment')
            write_json(root/'.delivery-state.json',{'request':{},'steps':{'video:full-series-segments':dict(status='complete',kind='video',video=str(mother),pieces=[str(segment)])}})
            report=package.inspect_materials(root)
            self.assertEqual([r['path'] for r in report['files'] if r['category']=='成片'],['长剧分段/作品#分段001.mp4'])
            with zipfile.ZipFile(package.build_submission(root)) as archive:
                self.assertIn('%23',archive.read('index.html').decode())
                self.assertNotIn('交付文件/作品-全剧.mp4',archive.namelist())

    def test_failed_current_video_does_not_include_stale_output(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);self.fixture(root)
            write_json(root/'.delivery-state.json',{'request':{'report_profile':{}},'steps':{'video:1':dict(status='failed',kind='video',number=1,label='第1集',error='fixture error sk-123456789abc')}})
            report=package.inspect_materials(root)
            self.assertEqual(report['videoCount'],0)
            self.assertFalse(any(row['category']=='成片' for row in report['files']))
            self.assertNotIn('sk-123',str(report['issues']))
            self.assertTrue(any('报审机构' in issue for issue in report['issues']))

    def test_stop_disk_shortage_and_changed_files_preserve_previous_archive(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);self.fixture(root);target=package.build_submission(root);original=target.read_bytes()
            with self.assertRaises(ProcessingCancelled):package.build_submission(root,should_stop=lambda:True)
            with patch.object(package.shutil,'disk_usage',return_value=type('Usage',(),{'free':0})()):
                with self.assertRaisesRegex(ValueError,'磁盘空间不足'):package.build_submission(root)
            inspect=package.inspect_materials
            def changed(*args):
                report=inspect(*args);(root/'简介.txt').write_bytes(b'changed since check');return report
            with patch.object(package,'inspect_materials',side_effect=changed):
                with self.assertRaisesRegex(ValueError,'文件已变化'):package.build_submission(root)
            self.assertEqual(target.read_bytes(),original)

    def test_escape_and_empty_folder_are_explicit(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d)/'out';root.mkdir()
            with self.assertRaisesRegex(ValueError,'没有可打包'):package.build_submission(root)
            outside=Path(d)/'outside.mp4';outside.write_bytes(b'fixture')
            write_json(root/'.delivery-state.json',{'steps':{'video:full-series-segments':dict(status='complete',pieces=[str(outside)])}})
            with self.assertRaisesRegex(ValueError,'超出作品目录'):package.inspect_materials(root)
