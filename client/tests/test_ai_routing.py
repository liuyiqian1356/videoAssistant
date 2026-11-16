import unittest
from unittest.mock import patch
from app.ai_storyboard import routing
from app.ai_storyboard.providers import ProviderError, ChatClient, VolcengineImageClient

class RoutingTests(unittest.TestCase):
    def test_personal_text_key_never_calls_relay(self):
        with patch.object(routing, 'server_models', side_effect=AssertionError('must not use built-in')):
            client = routing.chat_client({'provider': 'deepseek', 'model': 'test', 'api_key': 'personal'})
            self.assertIsInstance(client, ChatClient)
            with self.assertRaises(ProviderError):
                routing.chat_client({'provider': 'deepseek', 'api_key': 'personal'})

    def test_independent_image_settings_and_legacy_migration(self):
        with patch.object(routing, 'server_models', side_effect=AssertionError('must not use built-in')):
            client = routing.image_client({'provider': 'deepseek', 'api_key': 'text', 'image_api_key': 'image', 'image_model': 'im'})
            self.assertIsInstance(client, VolcengineImageClient)
            self.assertEqual(client.api_key, 'image')
            legacy = routing.image_client({'provider': 'volcengine', 'api_key': 'legacy', 'image_model': 'im'})
            self.assertEqual(legacy.api_key, 'legacy')
            with self.assertRaises(ProviderError):
                routing.image_client({'image_api_key': 'image'})

    def test_blank_keys_get_server_config_per_capability(self):
        with patch.object(routing, 'server_models', return_value={'text': {'enabled': True}, 'image': {'enabled': True}}):
            self.assertIsInstance(routing.chat_client({}), routing.ServerChatClient)
            self.assertIsInstance(routing.image_client({'provider': 'deepseek', 'api_key': 'text'}), routing.ServerImageClient)
            self.assertIsInstance(routing.image_client({'provider':'volcengine','api_key':'','image_api_key':''}),routing.ServerImageClient)
        with patch.object(routing, 'server_models', return_value={'text': {'enabled': False}}):
            with self.assertRaises(ProviderError): routing.chat_client({})

    def test_saved_provider_without_personal_key_does_not_enable_server_image(self):
        with patch.object(routing, 'server_models', return_value={'image': {'enabled': False, 'provider': 'volcengine'}}):
            with self.assertRaisesRegex(ProviderError, '后台尚未启用内置海报模型') as caught:
                routing.image_client({'schema_version': 2, 'image_provider': 'minimax'})
            self.assertIn('保存服务商 Key 不等于启用图片模型', str(caught.exception))

    def test_personal_failure_not_retried_on_server(self):
        client = routing.chat_client({'provider':'deepseek','model':'test','api_key':'key'})
        with patch.object(client,'_post',side_effect=ProviderError('bad key')), patch.object(routing,'_relay',side_effect=AssertionError('no fallback')):
            with self.assertRaises(ProviderError): client.complete('system','user')

if __name__ == '__main__': unittest.main()

class MetadataCacheTests(unittest.TestCase):
    def setUp(self):
        routing._models_cache = None

    def tearDown(self):
        routing._models_cache = None

    def test_cache_separates_tokens_and_force_refreshes(self):
        with patch.object(routing.store, 'load', return_value={'token': 'one'}) as identity, patch.object(routing.hwid, 'get_machine_id', return_value='machine'), patch.object(routing, '_relay', return_value={'text': {'enabled': True}}) as relay:
            first = routing.server_models()
            first['text']['enabled'] = False
            self.assertTrue(routing.server_models()['text']['enabled'])
            self.assertEqual(relay.call_count, 1)
            routing.server_models(refresh=True)
            self.assertEqual(relay.call_count, 2)
            identity.return_value = {'token': 'two'}
            routing.server_models()
            self.assertEqual(relay.call_count, 3)
            relay.assert_called_with('/api/ai/config', timeout=12)

    def test_failed_config_is_not_cached(self):
        with patch.object(routing.store, 'load', return_value={'token': 'one'}), patch.object(routing.hwid, 'get_machine_id', return_value='machine'), patch.object(routing, '_relay', side_effect=ProviderError('forbidden')) as relay:
            for _ in range(2):
                with self.assertRaises(ProviderError): routing.server_models()
            self.assertEqual(relay.call_count, 2)

class ProvenanceTests(unittest.TestCase):
    def test_personal_image_and_vision_errors_never_fall_back(self):
        cfg=routing.config.settings({});cfg['image_provider']=cfg['vision_provider']='volcengine'
        cfg['providers']['volcengine'].update(api_key='private-key',image_model='doubao-seedream-5-0-flash-260915',vision_model='doubao-seed-2-1-lite-260915')
        with patch.object(routing,'server_models',side_effect=AssertionError('must not load built-in')),patch.object(routing,'_relay',side_effect=AssertionError('must not fall back')):
            image=routing.image_client(cfg);vision=routing.vision_client(cfg)
            self.assertEqual(image.route_info['source'],'personal');self.assertEqual(vision.route_info['provider'],'volcengine')
            self.assertNotIn('private-key',routing.route_label(image));self.assertIn('个人 Key',routing.route_label(image))
            with patch.object(image.client,'_post',side_effect=ProviderError('404')):
                with self.assertRaises(ProviderError):image.generate('poster')
            with patch.object(vision,'_post',side_effect=ProviderError('timeout')):
                with self.assertRaises(ProviderError):vision.describe('system','prompt',[])

    def test_builtin_provenance_is_explicit(self):
        with patch.object(routing,'server_models',return_value={'image':{'enabled':True,'provider':'minimax','model':'image-01'}}):
            client=routing.image_client({});self.assertEqual(client.route_info['source'],'builtin');self.assertIn('MiniMax',routing.route_label(client))
