"""Share high-confidence geometry only. Never cache an image or an export plan here."""
from collections import OrderedDict
from dataclasses import replace
from hashlib import sha256
from threading import Lock

from guides import Confidence


def pixel_digest(image):
    """Fingerprint the exact oriented RGBA pixels without copying the full sheet."""
    digest = sha256(f'{image.width}x{image.height}:{image.mode}'.encode())
    step = max(1, 1_048_576 // image.width)
    for top in range(0, image.height, step):
        with image.crop((0, top, image.width, min(top+step, image.height))) as strip:
            digest.update(strip.tobytes())
    return digest.digest()


def protect_preview(job, current, visual_key, digest):
    if (job.automatic and job.id == current and digest
            and visual_key and job.collage == visual_key.collage):
        return replace(job, review_digest=digest)
    return job


class DecisionCache:
    """One per window. The preview thread writes, preview and export threads read."""

    def __init__(self, capacity=32):
        if capacity < 1:
            raise ValueError('capacity must be positive')
        self.capacity = capacity
        self.entries = OrderedDict()
        self.lock = Lock()

    def remember(self, identity, mode, digest, assessment):
        if not digest or assessment.confidence is not Confidence.HIGH or assessment.grid is None:
            return
        key = identity, mode
        with self.lock:
            self.entries[key] = digest, assessment
            self.entries.move_to_end(key)
            if len(self.entries) > self.capacity:
                self.entries.popitem(last=False)

    def lookup(self, identity, mode, image, digest=None):
        key = identity, mode
        with self.lock:
            entry = self.entries.get(key)
            if not entry:
                return None
            self.entries.move_to_end(key)
        # Never trust metadata alone. Hash outside the lock and only on a hit.
        expected, assessment = entry
        if (digest or pixel_digest(image)) == expected:
            return assessment, expected
        return None
