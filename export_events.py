"""Keep Tk responsive under bursts of frame and batch notifications."""
from collections import deque
from threading import Lock
from time import monotonic

from batch import Update, process, run_jobs


def _progress(event):
    if isinstance(event, Update):
        return bool(event.frame)
    return event[0] == 'progress' or (event[0] == 'auto' and bool(event[1].frame))


class ExportEvents:
    def __init__(self):
        self.pending = deque()
        self.lock = Lock()

    def put(self, event):
        with self.lock:
            # One export worker at a time. Never discard state transitions.
            if self.pending and _progress(event) and _progress(self.pending[-1]):
                self.pending[-1] = event
            else:
                self.pending.append(event)

    def drain(self, limit=100, seconds=.010):
        deadline = monotonic() + seconds
        for _ in range(limit):
            with self.lock:
                if not self.pending:
                    return
                event = self.pending.popleft()
            yield event
            if monotonic() >= deadline:
                return

    def automatic(self, job, decisions):
        try:
            result = process(job, lambda u: self.put(('auto', u)), decisions=decisions)
        except Exception as exc:
            result = Update(job, '실패', error=f'{type(exc).__name__} {exc}')
        self.put(('auto', result))

    def batch(self, jobs, stop, decisions):
        failure = '작업 스레드가 예기치 않게 종료되었습니다.'
        try:
            run_jobs(jobs, self.put, stop, decisions=decisions)
            failure = None
        except Exception as exc:
            failure = f'{type(exc).__name__} {exc}'
        finally:
            self.put(('finished', failure))
