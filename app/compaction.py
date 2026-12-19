"""Short-lived Responses context. Never serialize provider items into a library."""
from collections import OrderedDict
from dataclasses import dataclass
import hashlib
import json
import uuid


def _digest(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True).encode()).digest()


def _prefix(messages, count):
    return _digest([(m["id"], m["role"], m["text"]) for m in messages[:count]])


@dataclass
class _Checkpoint:
    scope: bytes
    count: int
    prefix: bytes
    items: list


class CompactionCache:
    """Access under ReadingLab.lock. A change of connection invalidates every topic."""
    def __init__(self):
        self.entries = OrderedDict()
        self.reset()

    def reset(self):
        self.view = uuid.uuid4().hex
        self.entries.clear()

    def begin(self, key, data, provider, topic):
        if data.get("compact") is not True:
            self.entries.pop(key, None)
            return None
        if provider not in ("chatgpt", "api") or data.get("compactionView") != self.view:
            raise ValueError("接続先が変わりました。対話オプションで履歴の圧縮を選び直してください。")
        return Replay(self, key, (provider, topic["model"], topic["effort"]))


class Replay:
    def __init__(self, cache, key, model):
        self.cache, self.key, self.model = cache, key, model
        self.view = cache.view
        self.items = []
        self.output = None

    def prepare(self, messages, context, instructions, material, images):
        # Include the current source, file IDs, references and instructions.
        # A change must not bring excluded material back through an opaque item.
        image_keys = [(p.name, hashlib.sha256(p.read_bytes()).hexdigest()) for p in images]
        self.scope = _digest((self.model, context, instructions, material, image_keys))
        saved = self.cache.entries.get(self.key)
        if saved:
            if (saved.scope == self.scope and saved.count <= len(messages)
                    and _prefix(messages, saved.count) == saved.prefix):
                self.items = saved.items
                self.cache.entries.move_to_end(self.key)
                return messages[saved.count:]
            self.cache.entries.pop(self.key)
        return messages

    def finish(self, messages):
        # Only publish the new checkpoint after the matching answer is on disk.
        if not self.output or self.cache.view != self.view:
            return
        if len(json.dumps(self.output).encode()) > 2 * 1024**2:
            return
        done = [m for m in messages if m["status"] == "done"]
        entries = self.cache.entries
        entries[self.key] = _Checkpoint(self.scope, len(done), _prefix(done, len(done)), self.output)
        entries.move_to_end(self.key)
        while len(entries) > 8:
            entries.popitem(last=False)
