from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from zipfile import ZipFile

import package_windows


class PackageIntegrityTests(unittest.TestCase):
    def test_modified_archive_rejected_before_extraction(self):
        with TemporaryDirectory() as tmp:
            archive = Path(tmp)/'GridToGIF-Windows-x64.zip'
            archive.write_bytes(b'original')
            digest = sha256(archive.read_bytes()).hexdigest()
            archive.with_suffix('.sha256').write_text(f'{digest}  {archive.name}\n', encoding='ascii')
            archive.write_bytes(b'changed')
            with patch.object(package_windows, 'ARCHIVE', archive), patch('package_windows.ZipFile') as read:
                with self.assertRaisesRegex(RuntimeError, 'SHA-256'):
                    package_windows.verify()
                read.assert_not_called()

    def test_missing_instructions_block_verification(self):
        with TemporaryDirectory() as tmp:
            archive = Path(tmp)/'GridToGIF-Windows-x64.zip'
            with ZipFile(archive, 'w') as bundle:
                bundle.writestr('GridToGIF/GridToGIF.exe', b'placeholder')
            digest = sha256(archive.read_bytes()).hexdigest()
            archive.with_suffix('.sha256').write_text(f'{digest}  {archive.name}\n', encoding='ascii')
            with patch.object(package_windows, 'ARCHIVE', archive):
                with self.assertRaisesRegex(RuntimeError, 'guide'):
                    package_windows.verify()
