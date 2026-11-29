import json,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
import test_project_workbench as fixtures
from app import asset_library

class AssetQualityTests(unittest.TestCase):
    def test_grouped_prop_never_uses_single_item_instructions(self):
        asset=dict(kind='object',name='墙面悬挂成品古琴',description='多架古琴横向排列在墙上')
        contract=asset_library.generation_contract(asset,dict(generationScope='single_object'))
        self.assertEqual(contract['scope'],'scene_group')
        prompt=asset_library.asset_prompt(asset,contract)
        self.assertIn('不得变成单件物品特写',prompt)
        self.assertNotIn('只提取该道具',prompt)
        self.assertNotIn('用简单中性背景',prompt)

    def test_real_single_item_stays_single_and_character_stays_character(self):
        self.assertEqual(asset_library.generation_contract(dict(kind='object',name='手机',description='黑色手持手机'))['scope'],'single_object')
        self.assertEqual(asset_library.generation_contract(dict(kind='character',name='主角',description='白衣女子'),{'generationScope':'scene_group'})['scope'],'character')

    def test_rejected_composition_feedback_changes_next_prompt(self):
        class Vision(fixtures.Vision):
            checks=0
            def describe(self,system,prompt,frames):
                if '返回 referenceId' in prompt:
                    return json.dumps(dict(referenceId='e1-s1',generationScope='scene_group',composition='多架古琴横向挂在墙上',mustKeep=['多架横向悬挂','保留墙面陈列']))
                if 'verified(bool)' in prompt:
                    self.checks+=1
                    self.assertions=prompt
                    return json.dumps(dict(verified=self.checks>1,reason='生成图错误地变成单架直立古琴，需要多架横挂' if self.checks==1 else '组合一致'))
                return super().describe(system,prompt,frames)
        class Images(fixtures.ImageClient):
            def __init__(self):self.prompts=[]
            def generate(self,prompt,reference_image=None):
                self.prompts.append(prompt)
                return super().generate(prompt,reference_image)
        with tempfile.TemporaryDirectory() as tmp:
            out=Path(tmp);fixtures.ProjectTests().prepare(out)
            with patch('app.ai_storyboard.routing.vision_client',return_value=fixtures.Vision()):
                data=asset_library.identify_assets(out)
            a=data['assets'][0];a.update(kind='object',name='墙面悬挂成品古琴',description='多架横向悬挂古琴')
            asset_library.save_catalog(out,data)
            vision=Vision();images=Images()
            with patch('app.ai_storyboard.routing.vision_client',return_value=vision),patch('app.ai_storyboard.routing.image_client',return_value=images),patch('app.ai_storyboard.retry._wait_retry',return_value=True):
                result=asset_library.generate_asset(out,a['id'])
            self.assertEqual(result['status'],'complete');self.assertEqual(len(images.prompts),2)
            self.assertNotIn('本次重点修正',images.prompts[0])
            self.assertIn('需要多架横挂',images.prompts[1])
            self.assertEqual(result['generationContract']['scope'],'scene_group')
            self.assertEqual(len(result['generationHistory']),2)
            self.assertNotIn('verificationFeedback',result)
            self.assertIn('不要仅因未要求的标签',vision.assertions)

    def test_retry_after_failed_run_carries_previous_feedback(self):
        asset=dict(kind='object',name='古琴',description='原片古琴')
        prompt=asset_library.asset_prompt(asset,asset_library.generation_contract(asset),'琴体颜色错误，应保留深色漆面')
        self.assertIn('保留深色漆面',prompt)
