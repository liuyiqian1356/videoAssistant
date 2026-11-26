import unittest
import numpy as np
from app.subtitle_erase.temporal import TemporalStabilizer

class TemporalTests(unittest.TestCase):
    def frames(self):
        original=np.full((100,240,3),120,np.uint8)
        mask=np.zeros((100,240),np.uint8);mask[55:75,40:190]=255
        old=original.copy();old[mask>0]=80
        new=original.copy();new[mask>0]=140
        return original,mask,old,new

    def test_stable_background_reduces_flicker_without_touching_other_pixels(self):
        original,mask,old,new=self.frames();engine=TemporalStabilizer()
        engine.apply(original,old,mask,('字幕',))
        result=engine.apply(original,new,mask,('字幕',))
        self.assertTrue(engine.last_used)
        self.assertLess(abs(int(result[65,100,0])-80),abs(140-80))
        np.testing.assert_array_equal(result[mask==0],new[mask==0])

    def test_scene_cut_does_not_reuse_old_repair(self):
        original,mask,old,new=self.frames();engine=TemporalStabilizer()
        engine.apply(original,old,mask,('字幕',))
        result=engine.apply(np.full_like(original,230),new,mask,('字幕',))
        self.assertFalse(engine.last_used)
        np.testing.assert_array_equal(result,new)

    def test_changed_subtitle_resets_temporal_history(self):
        original,mask,old,new=self.frames();engine=TemporalStabilizer()
        engine.apply(original,old,mask,('上一句',))
        result=engine.apply(original,new,mask,('下一句',))
        self.assertFalse(engine.last_used);np.testing.assert_array_equal(result,new)
        engine.reset();self.assertIsNone(engine.previous)

    def test_text_detected_after_temporal_blend_reverts_to_clean_single_frame(self):
        from types import SimpleNamespace
        from unittest.mock import Mock
        from app.subtitle_erase.engine import repair_frame
        frame=np.full((240,320,3),120,dtype=np.uint8)
        row=SimpleNamespace(txts=['字幕内容'],boxes=[np.array([[50,35],[180,35],[180,55],[50,55]])],scores=[.99])
        empty=SimpleNamespace(txts=None)
        class Model:
            def __init__(self):self.calls=0
            def run(self,*args):
                self.calls+=1
                return [np.full((1,3,512,512),80 if self.calls==1 else 140,dtype=np.float32)]
        model=Model();temporal=TemporalStabilizer()
        repair_frame(frame,model,Mock(side_effect=[row,empty]),60,98,temporal)
        result,_,residual=repair_frame(frame,model,Mock(side_effect=[row,empty,row]),60,98,temporal)
        self.assertEqual(residual,[])
        self.assertFalse(temporal.last_used)
        self.assertEqual(temporal.blended_frames,0)
        self.assertEqual(int(result[190,100,0]),140)
