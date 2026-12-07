import unittest,random
from app.video_slicer import plan_segments
from app.dedup.processor import VideoSettings

class TailTests(unittest.TestCase):
    def test_short_tail_joins_previous_segment(self):
        self.assertEqual(plan_segments(1500,600,600),[(0,600),(600,900)])
        self.assertEqual(plan_segments(1230,600,600),[(0,600),(600,630)])
        self.assertEqual(plan_segments(601,600,600),[(0,601)])
    def test_small_custom_minimum_and_boundary(self):
        self.assertEqual(plan_segments(1500,600,120),[(0,600),(600,600),(1200,300)])
        self.assertEqual(plan_segments(1320,600,120)[-1],(1200,120))
        self.assertEqual(plan_segments(1200,600,600),[(0,600),(600,600)])
        self.assertEqual(plan_segments(300,600,600),[(0,300)])
    def test_ranges_cover_whole_video_without_gaps_or_overlap(self):
        rng=random.Random(7)
        for _ in range(200):
            duration=rng.uniform(.5,10000);target=rng.uniform(120,1000);minimum=rng.uniform(1,target)
            spans=plan_segments(duration,target,minimum)
            self.assertEqual(spans[0][0],0)
            self.assertAlmostEqual(sum(length for _,length in spans),duration)
            for (start,length),(next_start,_) in zip(spans,spans[1:]):self.assertAlmostEqual(start+length,next_start)
            if len(spans)>1:self.assertGreaterEqual(spans[-1][1]+1e-7,minimum)
    def test_old_settings_default_and_invalid_limit(self):
        settings=VideoSettings()
        self.assertEqual(settings.long_video_segment_minutes,2)
        settings.validate();self.assertEqual(settings.long_video_min_tail_minutes,2)
        with self.assertRaises(ValueError):VideoSettings(long_video_segment_minutes=2,long_video_min_tail_minutes=3).validate()
        with self.assertRaises(ValueError):plan_segments(1000,600,601)
