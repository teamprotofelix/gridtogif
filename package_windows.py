"""Build a Windows x64 folder bundle or validate the extracted ZIP in isolation."""
import argparse
from hashlib import sha256
from importlib.metadata import distribution
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import time
from zipfile import ZipFile

NAME = 'GridToGIF'
ARCHIVE = Path('dist') / f'{NAME}-Windows-x64.zip'


def build():
    if sys.platform != 'win32' or sys.maxsize <= 2**32 or os.environ.get('PROCESSOR_ARCHITECTURE') != 'AMD64':
        raise SystemExit('Build with x64 Python on Windows x64.')
    with TemporaryDirectory() as tmp:
        staging = Path(tmp)
        subprocess.run([sys.executable, '-m', 'PyInstaller', '--clean', '--onedir', '--windowed',
                        '--noupx', '--name', NAME, '--distpath', str(staging/'dist'),
                        '--workpath', str(staging/'build'), '--specpath', tmp,
                        str(Path('windows_entry.py').resolve())], check=True)
        bundle = staging/'dist'/NAME
        shutil.copy('README.md', bundle)
        shutil.copy('QUICKSTART-ko.txt', bundle)
        licenses = bundle/'licenses'
        licenses.mkdir()
        shutil.copy(Path(sys.base_prefix)/'LICENSE.txt', licenses/'Python.txt')
        for file in (Path(sys.base_prefix)/'tcl').glob('*/license.terms'):
            shutil.copy(file, licenses/(file.parent.name+'.txt'))
        for package in ('pillow', 'pyinstaller'):
            dist = distribution(package)
            for file in dist.files:
                if '.dist-info/' in str(file) and 'license' in str(file).lower():
                    target = licenses/package/Path(*file.parts[1:])
                    target.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy(dist.locate_file(file), target)
        ARCHIVE.parent.mkdir(exist_ok=True)
        shutil.make_archive(str(ARCHIVE.with_suffix('')), 'zip', bundle.parent, NAME)
        digest = sha256(ARCHIVE.read_bytes()).hexdigest()
        ARCHIVE.with_suffix('.sha256').write_text(f'{digest}  {ARCHIVE.name}\n', encoding='ascii')


def verify():
    result = dict(archive_bytes=ARCHIVE.stat().st_size, sha256=sha256(ARCHIVE.read_bytes()).hexdigest())
    expected = ARCHIVE.with_suffix('.sha256').read_text(encoding='ascii').split()
    if expected != [result['sha256'], ARCHIVE.name]:
        raise RuntimeError('Archive SHA-256 mismatch')
    with TemporaryDirectory(prefix='새 환경 ') as tmp:
        base = Path(tmp)
        with ZipFile(ARCHIVE) as archive:
            result['installed_bytes'] = sum(item.file_size for item in archive.infolist())
            archive.extractall(base)
        exe = base/NAME/'GridToGIF.exe'
        if not (exe.parent/'QUICKSTART-ko.txt').is_file():
            raise RuntimeError('Missing quick start guide')
        windows = Path(os.environ['SystemRoot'])
        env = {k: v for k, v in os.environ.items()
               if not k.upper().startswith(('PYTHON', 'TCL_', 'TK_', 'VIRTUAL_ENV'))}
        env['PATH'] = os.pathsep.join(map(str, (windows/'System32', windows)))
        for scale in (100, 125, 150):
            work = base/f'처음 실행 {scale}'
            work.mkdir()
            env.update(APPDATA=str(work), LOCALAPPDATA=str(work))
            start = time.time()
            proc = subprocess.run([str(exe), '--check-package', str(scale)], cwd=work, env=env, timeout=100)
            if proc.returncode:
                error = work/'check-error.txt'
                raise RuntimeError(error.read_text(encoding='utf-8') if error.exists() else proc.returncode)
            check = json.loads((work/'check.json').read_text(encoding='utf-8'))
            if (check['scale'] != scale or check['tabs'] != 4 or check['outputs'] != 7
                    or check['frame_ms'] != 200 or not all(check[k] for k in
                    ('recovery', 'pixels', 'tk_scale_switch'))):
                raise RuntimeError(check)
            check['ready_ms'] = round((check.pop('ready')-start)*1000)
            result[str(scale)] = check
    report = json.dumps(result, indent=2)
    print(report)
    ARCHIVE.with_suffix('.json').write_text(report, encoding='utf-8')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--verify-only', action='store_true')
    parser.add_argument('--build-only', action='store_true')
    args = parser.parse_args()
    if not args.verify_only:
        build()
    if not args.build_only:
        verify()
