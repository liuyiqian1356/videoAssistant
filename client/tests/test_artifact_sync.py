import hashlib
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import zipfile

from tools import sync_windows_artifact as sync


class ArtifactSyncTests(unittest.TestCase):
    def test_parallel_download_merges_ranges_in_file_order(self):
        content = b'PK archive bytes in a known order'
        def download(command, **kwargs):
            value = command[-1].split('=', 1)[1]
            start, end = map(int, value.split('-'))
            kwargs['stdout'].write(content[start:end + 1])
        with tempfile.TemporaryDirectory() as temporary:
            archive = Path(temporary) / 'archive.zip'
            with patch.object(sync.subprocess, 'run', side_effect=download):
                sync.download_parallel('gh', 'endpoint', archive, len(content), workers=4)
            self.assertEqual(archive.read_bytes(), content)

    def test_latest_run_ignores_other_commits(self):
        runs = [{'databaseId': 99, 'headSha': 'other'}, {'databaseId': 10, 'headSha': 'release'},
                {'databaseId': 11, 'headSha': 'release'}]
        with patch.object(sync, 'gh_json', return_value=runs):
            self.assertEqual(sync.latest_run('gh', 'release'), '11')

    def test_bad_digest_does_not_overwrite_existing_file(self):
        with tempfile.TemporaryDirectory() as temporary:
            folder = Path(temporary)
            archive = folder / 'artifact.zip'
            with zipfile.ZipFile(archive, 'w') as contents:
                contents.writestr('app.exe', b'new')
            existing = folder / 'app.exe'
            existing.write_bytes(b'previous release')
            with self.assertRaises(ValueError):
                sync.extract_verified(archive, folder, ['app.exe'], '0' * 64)
            self.assertEqual(existing.read_bytes(), b'previous release')
            digest = hashlib.sha256(archive.read_bytes()).hexdigest()
            sync.extract_verified(archive, folder, ['app.exe'], digest)
            self.assertEqual(existing.read_bytes(), b'new')

    def test_wrong_release_commit_is_not_downloaded(self):
        run = {'conclusion': 'success', 'head_sha': 'wrong', 'path': '.github/workflows/windows-x64.yml'}
        with patch.object(sync, 'gh_json', return_value=run), patch.object(sync.subprocess, 'run') as command:
            with self.assertRaises(ValueError):
                sync.download_run('gh', '10', '1.0.14', Path('/tmp'), expected_commit='right')
            self.assertEqual(command.call_count, 1)

    def test_cache_is_reused_only_when_remote_digest_matches(self):
        with tempfile.TemporaryDirectory() as temporary:
            home = Path(temporary)
            downloads = home / 'Downloads'
            downloads.mkdir()
            archive = downloads / 'videoAssistant-windows-x64-9.9.9.zip'
            archive.write_bytes(b'complete cached artifact')
            digest = hashlib.sha256(archive.read_bytes()).hexdigest()
            run = {'conclusion': 'success', 'head_sha': 'release', 'path': '.github/workflows/windows-x64.yml'}
            pages = [{'artifacts': [{'id': 1, 'name': 'videoAssistant-windows-x64-9.9.9',
                                     'expired': False, 'digest': 'sha256:' + digest}]}]
            with patch.object(sync, 'gh_json', side_effect=[run, pages]), \
                    patch.object(sync.subprocess, 'run') as command, patch.object(Path, 'home', return_value=home):
                result, actual_digest = sync.download_run('gh', '10', '9.9.9', home, expected_commit='release')
            self.assertEqual(result, archive)
            self.assertEqual(actual_digest, digest)
            self.assertEqual(command.call_count, 1)


if __name__ == '__main__':
    unittest.main()
