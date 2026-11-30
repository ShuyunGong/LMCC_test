import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from q3.config import Client
from settings import PROJECT_ROOT, credentials_file, model_directory


class PortableSettingsTests(unittest.TestCase):
    def test_model_path_is_project_relative_even_from_other_directory(self):
        previous = Path.cwd()
        with tempfile.TemporaryDirectory() as directory:
            try:
                os.chdir(directory)
                with patch.dict(os.environ, {'LMCC_MODEL_DIR': 'external models/qwen'}):
                    self.assertEqual(model_directory(), PROJECT_ROOT / 'external models/qwen')
            finally:
                os.chdir(previous)

    def test_default_paths_do_not_require_original_drive(self):
        with patch.dict(os.environ, {}, clear=True):
            self.assertEqual(model_directory(), PROJECT_ROOT / 'models/Qwen3-0.6B')
            self.assertEqual(credentials_file(), PROJECT_ROOT / 'key.env')

    def test_environment_credentials_work_without_key_file(self):
        with patch.dict(os.environ, {
            'LMCC_KEY_FILE': 'nonexistent-test-key-file.env',
            'LMCC_API_BASE_URL': 'https://example.invalid/v1',
            'LMCC_API_MODEL': 'Qwen/Qwen3.5-35B-A3B',
            'LMCC_API_KEY': 'unit-only-placeholder-key',
        }, clear=True):
            client = Client()
            self.assertEqual(client.base, 'https://example.invalid/v1')
            self.assertNotIn('unit-only-placeholder-key', client.clean('key=unit-only-placeholder-key'))

    def test_explicit_credentials_file_isolated_from_environment(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'key.env'
            path.write_text('Base URL=https://file.example.invalid/v1\nModel=Qwen/Qwen3.5-35B-A3B\nKey=file-only-placeholder\n', encoding='utf-8')
            with patch.dict(os.environ, {'LMCC_API_KEY': 'environment-only-placeholder'}):
                client = Client(path)
                self.assertEqual(client.base, 'https://file.example.invalid/v1')
                self.assertNotIn('file-only-placeholder', client.clean('file-only-placeholder'))


if __name__ == '__main__':
    unittest.main()
