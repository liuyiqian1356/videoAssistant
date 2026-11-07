import hashlib
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import zipfile

from tools import sync_windows_artifact as sync


class ArtifactSyncTests(unittest.TestCase):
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


if __name__ == '__main__':
    unittest.main()
