"""Versioned per-user presets. Only common controls are serialized."""
from dataclasses import asdict, dataclass
import json
import os
from pathlib import Path
from tempfile import NamedTemporaryFile

from batch import Settings


def preset_path():
    if os.name == 'nt':
        base = os.environ.get('APPDATA') or Path.home() / 'AppData' / 'Roaming'
    else:
        base = os.environ.get('XDG_CONFIG_HOME') or Path.home() / '.config'
    return Path(base) / 'GridToGIF' / 'presets.json'


@dataclass(frozen=True)
class Preset:
    settings: Settings
    trim: bool

    def __post_init__(self):
        s = self.settings
        numbers = (s.rows, s.cols, s.outer, s.gutter, s.duration, s.max_side, s.limit)
        flags = (s.column_first, s.reverse, s.pingpong, s.infinite, self.trim)
        if not (all(type(n) is int for n in numbers) and all(type(b) is bool for b in flags)
                and 1 <= s.rows <= 12 and 1 <= s.cols <= 12
                and 0 <= s.outer <= 2000 and 0 <= s.gutter <= 2000
                and 20 <= s.duration <= 10000 and s.duration % 10 == 0
                and 0 <= s.max_side <= 8192 and 0 <= s.limit <= s.rows * s.cols
                and s.measured is None and s.background in ('white', 'black')):
            raise ValueError('프리셋 설정값이 올바르지 않습니다.')


def validate_name(name):
    if not name.strip() or not name.isprintable() or len(name) > 60:
        raise ValueError('프리셋 이름은 줄바꿈 없이 1~60자로 입력하세요.')


def load_presets(path):
    try:
        raw = path.read_text(encoding='utf-8')
    except FileNotFoundError:
        return {}
    try:
        doc = json.loads(raw)
        if (not isinstance(doc, dict) or type(doc.get('version')) is not int
                or doc['version'] != 1 or not isinstance(doc.get('presets'), dict)):
            raise ValueError
        result = {}
        for name, entry in doc['presets'].items():
            validate_name(name)
            result[name] = Preset(Settings(**entry['settings']), entry['trim'])
        return result
    except (ValueError, TypeError, KeyError, RecursionError) as exc:
        raise ValueError('손상되었거나 지원하지 않는 프리셋 파일입니다.') from exc


def save_preset(path, name, preset):
    validate_name(name)
    # Read again before writing so a damaged or newer file is never replaced.
    values = load_presets(path)
    values[name] = preset
    data = {'version': 1, 'presets': {key: asdict(value) for key, value in values.items()}}
    for entry in data['presets'].values():
        entry['settings'].pop('measured')
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = None
    try:
        with NamedTemporaryFile(mode='w', encoding='utf-8', dir=path.parent,
                                suffix='.tmp', delete=False) as stream:
            temp = Path(stream.name)
            json.dump(data, stream, ensure_ascii=False, indent=2)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp, path)
    finally:
        if temp is not None:
            temp.unlink(missing_ok=True)
    return values
