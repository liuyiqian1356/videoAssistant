import json,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
from app.video_requirements import episode_stem,normalized_title,inspect_episode,audit_outputs,rename_episode,MAX_BYTES
from app.delivery_repair import Journal

class VideoRequirementsTests(unittest.TestCase):
    def good(self):return dict(width=720,height=1280,bit_rate=4_000_000,video_duration=60,duration=60.04)
    def test_title_and_episode_naming(self):
        self.assertEqual(episode_stem('我的中国梦',1),'我的中国梦 - 第1集')
        self.assertEqual(episode_stem(' 《我的中国梦》 ',10),'我的中国梦 - 第10集')
        self.assertEqual(normalized_title('***测试？'),'测试')
        with self.assertRaises(ValueError):episode_stem('作品',0)
    def test_boundaries_and_video_bitrate_not_container_total(self):
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/'我的中国梦 - 第1集.mp4'
            with path.open('wb') as stream:stream.truncate(MAX_BYTES)
            self.assertTrue(inspect_episode(path,'我的中国梦',1,metadata=self.good())['passed'])
            with path.open('ab') as stream:stream.write(b'x')
            meta=dict(self.good(),width=719,height=1279,video_duration=59.999,bit_rate=3_999_999,format_bit_rate=6_000_000)
            row=inspect_episode(path,'我的中国梦',1,metadata=meta)
            self.assertEqual(len(row['issues']),4);self.assertFalse(row['passed'])
            self.assertGreater(row['suggestedMaxSegmentSeconds'],0)
    def test_522_mbps_is_qualified_and_legacy_name_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/'作品 - 第1集.mp4';path.write_bytes(b'fixture')
            meta=dict(self.good(),bit_rate=5_220_000)
            self.assertTrue(inspect_episode(path,'作品',1,metadata=meta)['passed'])
            old=path.rename(path.with_name('作品-第01集.mp4'))
            self.assertTrue(any('文件名' in i for i in inspect_episode(old,'作品',1,metadata=meta)['issues']))
    def test_migration_updates_journal_and_never_overwrites_collision(self):
        with tempfile.TemporaryDirectory() as tmp:
            out=Path(tmp);old=out/'作品_分段001.mp4';old.write_bytes(b'fixture')
            old.with_suffix('.dedup-report.json').write_text('{}',encoding='utf-8')
            journal=Journal(out/'.delivery-state.json',{},resume=True)
            journal.record('video:full-series-segments','video','分段',pieces=[old],outputs=[old])
            step=journal.data['steps']['video:full-series-segments']
            new=rename_episode(old,'作品',1,journal)
            self.assertTrue(new.with_suffix('.dedup-report.json').is_file())
            self.assertEqual(new.name,'作品 - 第1集.mp4');self.assertEqual(step['pieces'],[str(new.resolve())])
            self.assertTrue(journal.reusable('video:full-series-segments'))
            other=out/'other.mp4';other.write_bytes(b'other')
            with self.assertRaises(FileExistsError):rename_episode(other,'作品',1,journal)
            self.assertEqual(new.read_bytes(),b'fixture');self.assertTrue(other.exists())
    def test_failed_probe_does_not_block_other_episode_and_report_is_written(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);paths=[root/f'作品 - 第{i}集.mp4' for i in (1,2)]
            for path in paths:path.write_bytes(b'fixture')
            with patch('app.dedup.processor.probe',side_effect=[RuntimeError('解码错误'),self.good()]):
                report=audit_outputs(root,'作品',list(enumerate(paths,1)))
            self.assertFalse(report['episodes'][0]['passed']);self.assertTrue(report['episodes'][1]['passed'])
            self.assertIn('解码错误',(root/'成片提审检查.txt').read_text(encoding='utf-8'))
            self.assertEqual(len(json.loads((root/'成片提审检查.json').read_text(encoding='utf-8'))['episodes']),2)
