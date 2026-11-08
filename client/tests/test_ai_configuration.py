import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from PIL import Image
from app.ai_storyboard import config, routing, work_title, model_catalog
from app.ai_storyboard.providers import ChatClient, OpenAIImageClient, ProviderError, list_models, model_choices
import urllib.error
import io
from app import works


class ConfigurationTests(unittest.TestCase):
    def test_generation_error_retains_reason_and_redacts_credential(self):
        response = io.BytesIO(json.dumps({'error': {'code': 'ModelNotOpen', 'message': 'Enable image access; Bearer sk-private'}}).encode())
        error = urllib.error.HTTPError('https://example.com/images/generations', 403, 'Forbidden', {}, response)
        client = ChatClient('https://example.com', 'sk-private', 'image')
        opener = Mock()
        opener.open.side_effect = error
        with patch('app.ai_storyboard.providers.urllib.request.build_opener', return_value=opener):
            with self.assertRaises(ProviderError) as caught:
                client._post('/images/generations', {})
        self.assertIn('ModelNotOpen', str(caught.exception))
        self.assertIn('Enable image access', str(caught.exception))
        self.assertNotIn('sk-private', str(caught.exception))

    def test_bundled_catalog_covers_every_supported_picker_without_key(self):
        for provider in ("deepseek", "volcengine", "openai"):
            kinds = ("text",) if provider == "deepseek" else ("text", "image", "vision")
            for kind in kinds:
                choices = model_catalog.bundled_choices(provider, kind)
                self.assertTrue(choices, (provider, kind))
                self.assertEqual(choices[0], model_catalog.DEFAULTS[provider][kind])
                self.assertEqual(len(choices), len(set(choices)))
        self.assertNotIn("gpt-image-1", model_catalog.all_choices("openai"))
        self.assertNotIn("deepseek-v4-flash", model_catalog.all_choices("deepseek"))

    def test_discovery_does_not_remove_offline_or_existing_custom_models(self):
        choices = model_catalog.merge_choices("openai", "image", [], "custom-model")
        self.assertEqual(choices[0], "custom-model")
        self.assertIn(model_catalog.DEFAULTS["openai"]["image"], choices)
        choices = model_catalog.merge_choices("openai", "text", ["newly-released-model"], "my-endpoint")
        self.assertIn("newly-released-model", choices)
        self.assertIn("my-endpoint", choices)
        self.assertIn(model_catalog.DEFAULTS["openai"]["text"], choices)

    def test_model_list_is_authenticated_read_only_request(self):
        response = Mock()
        response.read.return_value = json.dumps({"data": [{"id": "available"}, {"id": None}, None]}).encode()
        opener = Mock()
        opener.open.return_value.__enter__ = Mock(return_value=response)
        opener.open.return_value.__exit__ = Mock(return_value=False)
        with patch("app.ai_storyboard.providers.urllib.request.build_opener", return_value=opener):
            self.assertEqual(list_models("https://example.com/v1/", " key "), [{"id": "available"}])
        request = opener.open.call_args.args[0]
        self.assertEqual(request.full_url, "https://example.com/v1/models")
        self.assertEqual(request.get_method(), "GET")
        self.assertEqual(request.get_header("Authorization"), "Bearer key")
        self.assertIsNone(request.data)

    def test_model_metadata_takes_priority_over_name_hints(self):
        models = [
            {"id": "unknown-multimodal", "modalities": {"input_modalities": ["text", "image"], "output_modalities": ["text"]}},
            {"id": "custom-poster", "input_modalities": ["text"], "output_modalities": ["image"]},
            {"id": "gpt-4o-text-only", "input_modalities": ["text"], "output_modalities": ["text"]},
            {"id": "gpt-image-example"}, {"id": "text-embedding-example"},
        ]
        self.assertEqual(model_choices(models, "vision"), ["unknown-multimodal"])
        self.assertEqual(model_choices(models, "image"), ["custom-poster", "gpt-image-example"])
        self.assertEqual(model_choices(models, "text"), ["gpt-4o-text-only", "unknown-multimodal"])

    def test_model_list_failures_are_clear_and_do_not_expose_key(self):
        opener = Mock()
        opener.open.side_effect = urllib.error.HTTPError("https://example.com/models", 403, "secret", {}, None)
        with patch("app.ai_storyboard.providers.urllib.request.build_opener", return_value=opener):
            with self.assertRaises(ProviderError) as caught:
                list_models("https://example.com", "secret")
        self.assertIn("403", str(caught.exception))
        self.assertNotIn("secret", str(caught.exception))

    def test_one_key_can_serve_images_but_separate_image_key_wins(self):
        cfg = config.settings({})
        cfg["image_provider"] = "openai"
        profile = cfg["providers"]["openai"]
        profile.update(api_key="shared", image_api_key="", image_model="image")
        with patch.object(routing, "server_models", side_effect=AssertionError("must use personal key")):
            self.assertEqual(routing.image_client(cfg).api_key, "shared")
            profile["image_api_key"] = "separate"
            self.assertEqual(routing.image_client(cfg).api_key, "separate")

    def test_runtime_tuning_is_managed_by_application(self):
        cfg = config.settings({})
        cfg["providers"]["openai"].update(timeout=1, attempts=99, image_timeout=2)
        cfg["vision_concurrency"] = 99
        normalized = config.settings(cfg)
        self.assertEqual(normalized["vision_concurrency"], 3)
        for key, value in config.RUNTIME_DEFAULTS.items():
            self.assertEqual(normalized["providers"]["openai"][key], value)

    def test_profiles_preserve_separate_legacy_keys(self):
        old = {"provider": "volcengine", "model": "text", "api_key": "text-key",
               "image_model": "image", "image_api_key": "image-key"}
        migrated = config.settings(old)
        self.assertEqual(migrated["providers"]["volcengine"]["api_key"], "text-key")
        self.assertEqual(routing.image_settings(migrated), ("image-key", "image"))
        self.assertNotIn("providers", old)
        migrated["providers"]["openai"]["api_key"] = "other-key"
        self.assertEqual(config.settings(migrated)["providers"]["volcengine"]["api_key"], "text-key")

    def test_personal_vision_uses_frames_and_responses_protocol(self):
        cfg = config.settings({})
        cfg["vision_provider"] = "openai"
        cfg["providers"]["openai"].update(api_key="test-key", vision_model="vision-test")
        with patch.object(routing, "server_models", side_effect=AssertionError("must use personal key")):
            client = routing.vision_client(cfg)
        with tempfile.TemporaryDirectory() as folder:
            image = Path(folder) / "frame.jpg"
            Image.new("RGB", (32, 32), "green").save(image)
            response = {"output": [{"type": "message", "content": [{"type": "output_text", "text": "绿色画面"}]}]}
            with patch.object(client, "_post", return_value=response) as request:
                self.assertEqual(client.describe("system", "prompt", [image]), "绿色画面")
            endpoint, body = request.call_args.args
            self.assertEqual(endpoint, "/responses")
            parts = body["input"][0]["content"]
            self.assertEqual(parts[1]["type"], "input_image")
            self.assertTrue(parts[1]["image_url"].startswith("data:image/jpeg;base64,"))

    def test_openai_direct_and_responses_image_outputs(self):
        client = OpenAIImageClient("key", "image-test", base_url="https://api.openai.com/v1")
        with patch.object(client.client, "_post", return_value={"data": [{"b64_json": "aW1hZ2U="}]}) as request:
            self.assertEqual(client.generate("prompt"), b"image")
            self.assertNotIn("response_format", request.call_args.args[1])
        client.response_model = "text-test"
        with patch.object(client.client, "_post", return_value={"output": [{"type": "image_generation_call", "result": "aW1hZ2U="}]}) as request:
            self.assertEqual(client.generate("prompt"), b"image")
            self.assertEqual(request.call_args.args[0], "/responses")

    def test_title_rejects_unchanged_title(self):
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder) / "原剧名"
            source.mkdir()
            (source / "简介.txt").write_text("小厨娘穿越唐朝，凭借厨艺改变人生。", encoding="utf-8")
            client = Mock()
            client.complete.return_value = json.dumps({"title": "原剧名", "synopsis": "剧情简介"}, ensure_ascii=False)
            with patch.object(work_title, "chat_client", return_value=client):
                with self.assertRaises(ProviderError):
                    work_title.generate_work_identity(source, "原剧名", [source / "a.mp4"], lambda: False, lambda *args: None)

    def test_video_entry_uses_one_new_identity_for_every_branch(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            source = root / "原剧名"
            source.mkdir()
            (source / "01.mp4").touch()
            req = works.WorkRequest(source, root / "output", "原剧名", mode=works.MODE_NORMAL)
            requests = []
            def process(request, videos, output, *args, **kwargs):
                requests.append((request.title, request.generated_synopsis, output.name))
                return 1, 0
            with patch.object(works, "generate_work_identity", return_value=("御膳小厨成名记", "凭厨艺赢得新人生")), \
                    patch.object(works, "_run_video_output", side_effect=process), \
                    patch.object(works, "_run_deliverables", side_effect=process):
                self.assertEqual(works.run_work(req, lambda *args: None), (1, 0))
            self.assertEqual(len(requests), 2)
            self.assertEqual(set(requests), {("御膳小厨成名记", "凭厨艺赢得新人生", "御膳小厨成名记")})
            self.assertEqual(req.title, "原剧名")

    def test_title_failure_does_not_publish_under_old_name(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            source = root / "原剧名"
            source.mkdir()
            (source / "01.mp4").touch()
            req = works.WorkRequest(source, root / "output", "原剧名", mode=works.MODE_NORMAL)
            with patch.object(works, "generate_work_identity", side_effect=ProviderError("模型不可用")), \
                    patch.object(works, "process_video") as process:
                self.assertEqual(works.run_work(req, lambda *args: None), (0, 1))
                process.assert_not_called()
            self.assertFalse((req.output_dir / req.title).exists())
            self.assertEqual(works.Journal(works.identity_journal_path(req)).failures[0][1]["kind"], "identity")


if __name__ == "__main__":
    unittest.main()

class ModelIdentifierTests(unittest.TestCase):
    def test_display_name_is_not_offered_as_ark_id(self):
        from app.ai_storyboard.providers import validate_model_identifier
        choices=model_catalog.merge_choices('volcengine','image',['豆包','doubao-seedream-4-0-250828'],'豆包')
        self.assertNotIn('豆包',choices);self.assertIn('doubao-seedream-4-0-250828',choices)
        with self.assertRaises(ProviderError):validate_model_identifier('volcengine','豆包')
        validate_model_identifier('volcengine','ep-20261108-abc')
        self.assertTrue(model_catalog.merge_choices('volcengine','image',[],'custom-model',base_url='https://['))
        self.assertIn('豆包',model_catalog.merge_choices('volcengine','image',[],'豆包',base_url='https://gateway.example/v1'))
