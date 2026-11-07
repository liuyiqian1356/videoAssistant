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
