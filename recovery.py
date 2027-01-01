"""One opt-in, local snapshot. Decode fully before replacing any live list."""
from collections import Counter
from dataclasses import asdict, dataclass, replace
import json
import os
from pathlib import Path

from batch import Job, Settings
from gif_grid import staged_output
from presets import Preset
from review_files import decode_override
from sequence import Sequence
from thumbnails import Thumbnail, Result
from worklist import GridOverride, Item, WorkList, file_stamp

MAX_BYTES = 64 * 1024 * 1024
CHANGED = '원본 변경 또는 누락 · 파일을 확인하세요.'
MISSING = '저장 결과 누락 · 기존 파일을 확인하세요.'


def _path(value):
    if not isinstance(value, str) or '\0' in value or not Path(value).is_absolute():
        raise ValueError
    return Path(value)


def _optional(value):
    return None if value is None else _path(value)


def _flag(value):
    if type(value) is not bool:
        raise ValueError
    return value


def _text(value):
    if not isinstance(value, str) or '\0' in value:
        raise ValueError
    return value


def _digest(value):
    if value is None:
        return None
    result = bytes.fromhex(value)
    if len(result) != 32:
        raise ValueError
    return result


def _settings(data):
    values = dict(data)
    measured = values.pop('measured')
    settings = Settings(**values)
    # Automatic jobs and custom rectangles can exceed the manual row × column count.
    if type(settings.limit) is not int or not 0 <= settings.limit <= 144:
        raise ValueError
    Preset(replace(settings, limit=0), True)
    if measured:
        rows, cols = (None, None) if 'boxes' in measured else (settings.rows, settings.cols)
        grid = decode_override(dict(rows=rows, cols=cols, outer=0, gutter=0, measured=measured))
        settings = replace(settings, measured=grid.measured)
    elif measured is not None:
        raise ValueError
    return settings


def _row(item, pending):
    job = item.job
    return dict(path=item.path, stamp=item.stamp, state=item.state, checked=item.checked,
                result=item.result, photos=item.photo_paths, error=item.error, note=item.auto_note,
                override=asdict(item.override) if item.override else None,
                digest=item.review_digest, pending=item.id in pending,
                job=None if not job else dict(settings=asdict(job.settings), folder=job.folder,
                    automatic=job.automatic, collage=job.collage, digest=job.review_digest))


def capture(app):
    seq, thumb = app.sequence, app.thumbnails
    pending = {i.id for i in app.pending_batch_items()}
    items = list(app.work.items.values())
    if not (items or seq.paths or thumb.paths):
        raise ValueError('저장할 이미지 목록이 없습니다.')
    return dict(version=1, task=app.task.get(), controls={k: v.get() for k, v in app.vars.items()},
                flags={k: getattr(app, k).get() for k in ('reverse', 'pingpong', 'trim')},
                split=app.split_mode.get(), detection=app.detection.get(),
                folder=app.folder, current=app.work.items[app.current].path if app.current in app.work.items else None,
                rows=[_row(i, pending) for i in items],
                sequence=asdict(seq.sequence()), stamps=[file_stamp(p) for p in seq.paths],
                thumbnail=asdict(thumb.settings()), thumb_folder=thumb.folder,
                batch=asdict(thumb.batch_settings) if thumb.batch_settings else None,
                thumbs=[dict(path=p, stamp=thumb.stamps.get(p), result=asdict(thumb.results[p])
                             if p in thumb.results else None) for p in thumb.paths])


def _encode(value):
    if isinstance(value, Path):
        return str(value.absolute())
    if isinstance(value, bytes):
        return value.hex()
    raise TypeError


def save(path, data):
    raw = json.dumps(data, ensure_ascii=False, default=_encode).encode()
    if len(raw) > MAX_BYTES:
        raise ValueError('작업 기록이 64MB를 초과합니다.')
    decode(raw, verify=False)
    path.parent.mkdir(parents=True, exist_ok=True)
    with staged_output(path.parent) as temp:
        with temp.open('wb') as stream:
            stream.write(raw)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp, path)


def load(path):
    with path.open('rb') as stream:
        return decode(stream.read(MAX_BYTES+1))


def _changed(path, stamp, verify):
    if stamp is not None and (len(stamp) != 4 or any(type(n) is not int for n in stamp)):
        raise ValueError
    return verify and (stamp is None or file_stamp(path) != tuple(stamp))


def _item(row, verify):
    item = Item(_path(row['path']), checked=_flag(row['checked']), state=row['state'],
                result=_optional(row['result']), photo_paths=tuple(map(_path, row['photos'])),
                error=_text(row['error']), auto_note=_text(row['note']), review_digest=_digest(row['digest']))
    if item.state not in ('대기', '완료', '미처리', '실패', '보류', '확인 필요'):
        raise ValueError
    grid = row['override']
    if grid is not None:
        item.override = decode_override(grid) if grid['measured'] is not None else GridOverride(**grid)
    if item.review_digest and not item.override:
        raise ValueError
    job = row['job']
    if job is not None:
        mode = job['collage']
        item.job = Job(item.id, item.path, _settings(job['settings']), _path(job['folder']),
                       _flag(job['automatic']), None if mode is None else _flag(mode), _digest(job['digest']))
    if item.state == '미처리' and not item.job:
        raise ValueError
    changed = _changed(item.path, row['stamp'], verify)
    item.stamp = file_stamp(item.path) if changed else tuple(row['stamp'] or ())
    if changed:
        item.override = item.review_digest = item.job = None
        item.state, item.checked, item.auto_note, item.error = '확인 필요', False, CHANGED, ''
        item.photo_paths = ()
    elif item.state == '완료':
        if not item.result:
            raise ValueError
        outputs = item.photo_paths or (item.result,)
        if verify and not all(p.is_file() for p in outputs):
            # Never retry a partial photo set as if all its outputs were absent.
            item.state, item.checked, item.auto_note = '확인 필요', False, MISSING
            item.photo_paths = ()
    return item


@dataclass
class Restored:
    data: dict
    work: WorkList
    pending: dict
    sequence: Sequence
    thumb_paths: list
    results: dict
    thumbnail: Thumbnail
    batch: Thumbnail | None
    changed_frames: int

    def summary(self):
        def counts(states):
            return ' · '.join(f'{k} {v}' for k, v in Counter(states).items()) or '없음'
        rows = self.work.items.values()
        thumbs = [self.results[p].state if p in self.results else '대기' for p in self.thumb_paths]
        folders = {i.job.folder for i in rows if i.job and i.state == '미처리'}
        folders.update(r.folder for r in self.results.values() if r.state == '미처리')
        destinations = '\n'.join(map(str, sorted(folders)[:3]))
        if len(folders) > 3:
            destinations += f' 외 {len(folders)-3}곳'
        return (f'콜라주 {len(self.work.items)}장 · {counts(i.state for i in rows)}\n'
                f'사진 묶기 {len(self.sequence.paths)}장 · 원본 변경/누락 {self.changed_frames}장\n'
                f'썸네일 {len(thumbs)}장 · {counts(thumbs)}\n'
                f'이어서 저장할 폴더\n{destinations or "없음"}\n\n'
                '네 탭의 목록과 설정을 교체합니다. 이어서 저장은 미처리만 대상으로 합니다.\n'
                '이번 실행 중 일괄 저장 종료·중지 및 앱 종료 시 기록을 갱신합니다.\n'
                '결과 파일은 지금 만들지 않습니다. 불러올까요?')


def _controls(doc):
    controls = doc['controls']
    choices = dict(output=('GIF', '개별 사진'), photo_format=('PNG', 'JPG'),
                   direction=('가로 우선', '세로 우선'), background=('흰색', '검정색'),
                   loop=('무한 반복', '한 번만'))
    numbers = {'rows', 'cols', 'outer', 'gutter', 'duration', 'limit', 'quality', 'max_side'}
    if (controls.keys() != numbers | choices.keys() or doc['flags'].keys() != {'reverse', 'pingpong', 'trim'}
            or doc['task'] not in (controls['output'], '묶기', '썸네일')
            or doc['split'] not in ('자동 인식', '수동 설정')
            or doc['detection'] not in ('자동 판단', '일반 격자', '콜라주')
            or any(controls[k] not in options for k, options in choices.items())):
        raise ValueError
    for flag in doc['flags'].values():
        _flag(flag)
    # Keep draft numeric text. The normal screen validators run before export.
    for name in numbers:
        if len(_text(controls[name])) > 64:
            raise ValueError
    for key in ('folder', 'thumb_folder', 'current'):
        doc[key] = _optional(doc[key])


def decode(raw, verify=True):
    if len(raw) > MAX_BYTES:
        raise ValueError('작업 기록이 64MB를 초과합니다.')
    try:
        doc = json.loads(raw.decode())
        if type(doc['version']) is not int or doc['version'] != 1:
            raise ValueError
        _controls(doc)
        work, pending, seen = WorkList(), {}, set()
        for row in doc['rows']:
            item = _item(row, verify)
            if item.path in seen:
                raise ValueError
            seen.add(item.path)
            work.items[item.id] = item
            if _flag(row['pending']) and item.job and item.state in ('확인 필요', '보류'):
                pending[item.id] = item.job
        seq = doc['sequence']
        seq['paths'] = tuple(map(_path, seq['paths']))
        if seq['fixed_size'] is not None:
            size = tuple(seq['fixed_size'])
            if len(size) != 2 or any(type(n) is not int or not 1 <= n <= 65535 for n in size):
                raise ValueError
            seq['fixed_size'] = size
        sequence = Sequence(**seq)
        _flag(sequence.infinite)
        if (len(doc['stamps']) != len(sequence.paths) or sequence.background not in ('white', 'black')
                or type(sequence.duration) is not int or type(sequence.max_side) is not int):
            raise ValueError
        changed = sum(_changed(p, s, verify) for p, s in zip(sequence.paths, doc['stamps']))
        thumbnail = Thumbnail(**doc['thumbnail'])
        batch = Thumbnail(**doc['batch']) if doc['batch'] is not None else None
        if type(thumbnail.limit) is not int or (batch and type(batch.limit) is not int):
            raise ValueError
        paths, results = [], {}
        for row in doc['thumbs']:
            path = _path(row['path'])
            paths.append(path)
            r = row['result']
            if r is not None:
                result = Result(r['state'], _path(r['folder']), _optional(r['output']), _text(r['note']))
                if (result.state not in ('완료', '미처리', '실패', '확인 필요')
                        or (not batch and result.state != '확인 필요')
                        or (result.state == '완료') != bool(result.output)):
                    raise ValueError
                if verify and result.output and not result.output.is_file():
                    result = Result('실패', result.folder, note=MISSING)
                results[path] = result
            if _changed(path, row['stamp'], verify):
                results[path] = Result('확인 필요', results[path].folder if r else path.parent, note=CHANGED)
        if len(set(paths)) != len(paths):
            raise ValueError
        return Restored(doc, work, pending, sequence, paths, results, thumbnail, batch, changed)
    except (KeyError, AttributeError, TypeError, ValueError, OverflowError, RecursionError) as exc:
        raise ValueError('작업 기록이 손상되었거나 지원하지 않는 형식입니다.') from exc
