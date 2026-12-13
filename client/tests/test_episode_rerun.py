import copy
import dataclasses
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from app import episode_rerun,task_center,works
from app.delivery_repair import Journal,IncompleteDelivery,repair_pending,save_analysis
from app.dedup.processor import VideoSettings
from app.storyboard.models import VideoAnalysis


class EpisodeRerunTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup);self.root=Path(self.temp.name)
        self.source=self.root/'source';self.source.mkdir();self.out=self.root/'out'/'测试';self.out.mkdir(parents=True)
        self.videos=[]
        self.req=works.WorkRequest(self.source,self.root/'out','测试',mode=works.MODE_NORMAL,generated_synopsis='简介',deliver_report=False,deliver_storyboard=False,deliver_engineering=False,deliver_clips=False)
        self.journal=Journal(self.out/'.delivery-state.json',self.req)
        for n in (1,2):
            video=self.source/f'{n}.mp4';video.write_bytes(f'source{n}'.encode());target=self.out/f'测试 - 第{n}集.mp4';target.write_bytes(f'old{n}'.encode());self.videos.append(video)
            self.journal.record(f'video:{n}','video',f'第{n}集视频',number=n,video=video,target=target,outputs=[target])
        self.options=dict(video=True,delivery=False,mode=works.MODE_SMART_DEDUP,settings=dataclasses.asdict(VideoSettings(bitrate_mbps=8,speed=1.04,auto_quality=False)))

    def test_only_selected_episode_and_its_parameters_change(self):
        other=copy.deepcopy(self.journal.data['steps']['video:1']);old=(self.out/'测试 - 第1集.mp4').read_bytes()
        def process(source,out,mode,settings,stop,**kwargs):
            self.assertEqual(source,self.videos[1].resolve());self.assertEqual(mode,works.MODE_SMART_DEDUP);self.assertEqual(settings.bitrate_mbps,8)
            target=Path(out)/kwargs['filename'];target.write_bytes(b'new-selected');return target
        with patch.object(works,'process_video',side_effect=process) as render,patch('app.ai_storyboard.routing.vision_client',side_effect=AssertionError('no global AI')):
            episode_rerun.start_episode(self.journal,2,self.options,lambda *_:None)
        self.assertEqual(render.call_count,1);self.assertEqual((self.out/'测试 - 第1集.mp4').read_bytes(),old)
        self.assertEqual(self.journal.data['steps']['video:1'],other)
        self.assertEqual(self.journal.data['episode_overrides']['2']['settings']['bitrate_mbps'],8)
        self.assertEqual(self.journal.data['steps']['episode-rerun:2']['status'],'complete')

    def test_failed_video_keeps_old_output_and_report_can_finish_then_repair_uses_exact_settings(self):
        req=dataclasses.replace(self.req,deliver_report=True);self.journal.data['request']=works.dataclasses.asdict(req)
        # Store JSON-compatible snapshot just as a normal task would.
        from app.delivery_repair import _json_value
        self.journal.data['request']=_json_value(req);self.journal.save()
        cache=self.out/'.delivery-cache'/'analysis-0002.json';save_analysis(VideoAnalysis(self.videos[1],10,[],[]),cache)
        options=dict(self.options,delivery=True)
        def report(analysis,path,**kwargs):path.write_bytes(b'docx');return path
        old=(self.out/'测试 - 第2集.mp4').read_bytes()
        with patch.object(works,'process_video',side_effect=RuntimeError('encoder fixture')),patch.object(works,'export_analysis_docx',side_effect=report) as reports:
            with self.assertRaises(IncompleteDelivery):episode_rerun.start_episode(self.journal,2,options,lambda *_:None)
        self.assertEqual((self.out/'测试 - 第2集.mp4').read_bytes(),old);self.assertEqual(reports.call_count,1)
        self.assertEqual(self.journal.data['steps']['report:2']['status'],'complete')
        def process(source,out,mode,settings,stop,**kwargs):
            self.assertEqual(settings.bitrate_mbps,8);self.assertEqual(settings.speed,1.04)
            target=Path(out)/kwargs['filename'];target.write_bytes(b'repaired');return target
        with patch.object(works,'process_video',side_effect=process),patch.object(works,'analyze_video',return_value=VideoAnalysis(self.out/'测试 - 第2集.mp4',10,[],[])),patch.object(works,'export_analysis_docx',side_effect=report) as new_report:
            self.assertEqual(repair_pending(self.journal.path,lambda *_:None),0)
            self.assertEqual(new_report.call_count,1)  # video changed; refresh dependent report
        self.assertEqual(Journal(self.journal.path).data['steps']['episode-rerun:2']['status'],'complete')

    def full_series(self,count=2):
        req=dataclasses.replace(self.req,video_settings=VideoSettings(merge_full_series=True));self.journal=Journal(self.journal.path,req)
        mother=self.out/'全剧.mp4';mother.write_bytes(b'mother')
        pieces=[]
        for n in range(1,count+1):
            p=self.out/f'测试 - 第{n}集.mp4';p.write_bytes(f'original-piece{n}'.encode());pieces.append(p)
        self.journal.record('video:1','video','母片',number=1,video=self.videos[0],target=mother,outputs=[mother])
        self.journal.record('video:full-series-segments','video','分段',video=mother,pieces=pieces,outputs=pieces)
        return mother,pieces

    def test_final_segment_mapping_and_repeated_tuning_use_original_segment(self):
        mother,pieces=self.full_series();before=copy.deepcopy(self.journal.data['steps']['video:1']);original=pieces[1].read_bytes()
        rows=episode_rerun.episodes(self.journal);self.assertEqual(len(rows),2);self.assertEqual(Path(rows[1]['target']),pieces[1].resolve())
        unsafe=dict(self.options)
        with self.assertRaisesRegex(ValueError,'普通转码'):episode_rerun.start_episode(self.journal,2,unsafe,lambda *_:None)
        options=dict(video=True,delivery=False,mode=works.MODE_NORMAL,settings=dataclasses.asdict(VideoSettings(auto_quality=False,sharpen=.5)))
        def process(source,out,mode,settings,stop,**kwargs):
            self.assertEqual(source.read_bytes(),original);self.assertEqual(settings.speed,1);self.assertEqual(mode,works.MODE_NORMAL)
            target=Path(out)/kwargs['filename'];target.write_bytes(original+b'-adjusted');return target
        with patch.object(works,'process_video',side_effect=process):
            episode_rerun.start_episode(self.journal,2,options,lambda *_:None)
            episode_rerun.start_episode(self.journal,2,options,lambda *_:None)
        self.assertEqual(self.journal.data['steps']['video:1'],before)
        self.assertEqual(mother.read_bytes(),b'mother');self.assertEqual(pieces[0].read_bytes(),b'original-piece1')

    def test_engineering_eight_episode_limit_is_respected(self):
        self.full_series(10);self.journal.data['request']['deliver_engineering']=True;self.journal.save()
        options=dict(video=False,delivery=True,mode=works.MODE_NORMAL,settings=dataclasses.asdict(VideoSettings(auto_quality=False)),fresh_vision=True)
        with patch('app.ai_storyboard.routing.vision_client',side_effect=AssertionError('episode10 must not call vision')):
            episode_rerun.start_episode(self.journal,10,options,lambda *_:None)
        self.assertNotIn('engineering:10',self.journal.data['steps'])

    def test_registry_guards_source_snapshot_and_directory_lock(self):
        registry=task_center.Registry(self.root/'tasks.db');task=registry.enqueue(self.req,journal=self.journal.path)
        (self.source/'1.mp4').write_bytes(b'changed')
        with self.assertRaisesRegex(ValueError,'输入视频已'):task_center.execute(task,registry=registry,kind='episode',episode=2,episode_options=self.options)
        replacement=registry.enqueue(self.req,journal=self.journal.path);other=registry.enqueue(self.req);registry.claim(other,'new')
        with self.assertRaisesRegex(ValueError,'已有任务'):task_center.execute(replacement,registry=registry,kind='episode',episode=2,episode_options=self.options)
        self.assertNotIn('episode-rerun:2',self.journal.data['steps'])

    def test_full_work_resume_keeps_selected_episode_override_after_corruption(self):
        def process(source,out,mode,settings,stop,**kwargs):
            self.assertEqual(settings.bitrate_mbps,8);self.assertEqual(mode,works.MODE_SMART_DEDUP)
            target=Path(out)/kwargs['filename'];target.write_bytes(b'encoded');return target
        with patch.object(works,'process_video',side_effect=process):episode_rerun.start_episode(self.journal,2,self.options,lambda *_:None)
        target=self.out/'测试 - 第2集.mp4';target.write_bytes(b'corrupt')
        resumed=Journal(self.journal.path,resume=True)
        with patch.object(works,'process_video',side_effect=process) as render:
            works._run_video_output(self.req,self.videos,self.out,lambda *_:None,lambda:False,lambda *_:None,journal=resumed)
        self.assertEqual(render.call_count,1)

    def test_existing_rail_is_updated_only_for_selected_episode(self):
        rail=self.out/'分轨长图'/'分轨清单.json';rail.parent.mkdir();rail.write_text(json.dumps({'episodes':{'2':{'files':[]}}}),encoding='utf-8')
        with patch('app.rail_delivery.export_rails',return_value={'ok':1,'failed':0,'manifest':rail}) as export:
            episode_rerun.start_episode(self.journal,2,dict(self.options,video=False,delivery=True),lambda *_:None)
        self.assertEqual(export.call_args.kwargs['selected'],[2])

    def test_full_series_recovery_reapplies_custom_quality_only_to_regenerated_piece(self):
        mother,pieces=self.full_series();original=pieces[1].read_bytes()
        settings=VideoSettings(auto_quality=False,sharpen=.7,bitrate_mbps=9)
        options=dict(video=True,delivery=False,mode=works.MODE_NORMAL,settings=dataclasses.asdict(settings))
        def process(source,out,mode,custom,stop,**kwargs):
            self.assertEqual(source.read_bytes(),original);self.assertEqual(custom.sharpen,.7)
            target=Path(out)/kwargs['filename'];target.write_bytes(b'customized');return target
        with patch.object(works,'process_video',side_effect=process):episode_rerun.start_episode(self.journal,2,options,lambda *_:None)
        valid_first=pieces[0].read_bytes();pieces[1].write_bytes(b'corrupt')
        resumed=Journal(self.journal.path,resume=True)
        numbers=episode_rerun.segment_overrides_needing_restore(resumed,resumed.data['steps']['video:full-series-segments'])
        self.assertEqual(numbers,[2])
        pieces[1].write_bytes(original)  # simulate slice_video regenerating only corrupt piece from mother
        with patch.object(works,'process_video',side_effect=process) as render:
            self.assertEqual(episode_rerun.restore_segment_overrides(resumed,pieces,numbers,lambda *_:None),0)
        self.assertEqual(render.call_count,1);self.assertEqual(pieces[0].read_bytes(),valid_first);self.assertEqual(pieces[1].read_bytes(),b'customized')
        segment=dict(resumed.data['steps']['video:full-series-segments']);resumed.record('video:full-series-segments','video','segments',pieces=pieces,video=mother,outputs=pieces)
        self.assertEqual(episode_rerun.segment_overrides_needing_restore(resumed,resumed.data['steps']['video:full-series-segments']),[])

    def test_failed_segment_quality_restore_keeps_clean_piece_and_repairable_plan(self):
        mother,pieces=self.full_series();self.journal.data['episode_overrides']={'2':dict(mode=works.MODE_NORMAL,settings=dataclasses.asdict(VideoSettings(auto_quality=False,sharpen=.7)))};self.journal.save()
        with patch('app.episode_rerun._base_segment',side_effect=OSError('disk fixture')):
            self.assertEqual(episode_rerun.restore_segment_overrides(self.journal,pieces,[2],lambda *_:None),1)
        step=self.journal.data['steps']['episode-rerun:2'];self.assertEqual(step['status'],'failed');self.assertTrue(step['plan']['prepareBase'])
        self.assertEqual(pieces[1].read_bytes(),b'original-piece2')
        def process(source,out,mode,settings,stop,**kwargs):
            self.assertEqual(settings.sharpen,.7);target=Path(out)/kwargs['filename'];target.write_bytes(b'restored');return target
        with patch.object(works,'process_video',side_effect=process):episode_rerun.repair_episode(self.journal,'episode-rerun:2',step,lambda *_:None)
        self.assertEqual(pieces[1].read_bytes(),b'restored');self.assertEqual(self.journal.data['steps']['episode-rerun:2']['status'],'complete')
