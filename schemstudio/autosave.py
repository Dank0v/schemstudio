''' Autosave and recovery.

Every minute, each drawing with unsaved changes is copied into this window's session
folder (ROOT/session-...). The folder is locked while the window is open and removed when
it closes normally. A folder that is still there and no longer locked therefore belongs to
a SchemStudio that crashed or was killed; the next start offers to recover its drawings.
'''
from __future__ import annotations

import contextlib
import datetime
import json
import os
import shutil
import uuid
from dataclasses import dataclass
from typing import Optional

from PySide6.QtCore import QLockFile

from . import fileio

ROOT = os.path.join(os.path.expanduser('~'), '.schemstudio', 'autosave')
INTERVAL_MS = 60_000
LOCK = 'lock'


def _lock(folder: str) -> QLockFile:
    lock = QLockFile(os.path.join(folder, LOCK))
    lock.setStaleLockTime(0)        # stale only when the process that holds it has ended
    return lock


class Session:
    ''' The autosave folder of one window; created with its first autosave '''

    def __init__(self, root: Optional[str] = None) -> None:
        stamp = datetime.datetime.now().strftime('%Y%m%d-%H%M%S')
        self.dir = os.path.join(root or ROOT, f'session-{stamp}-{os.getpid()}-{uuid.uuid4().hex[:6]}')
        self._lock: Optional[QLockFile] = None

    def write(self, key: str, text: str, path: Optional[str], title: str) -> None:
        ''' Keep a copy of a drawing: key.schem (the drawing itself, which also opens like any
            drawing) and key.json (where it belongs)
        '''
        if self._lock is None:
            os.makedirs(self.dir, exist_ok=True)
            lock = _lock(self.dir)
            if not lock.tryLock(0):
                raise OSError(f'cannot lock {self.dir}')
            self._lock = lock
        meta = {'path': os.path.abspath(path) if path else None, 'title': title,
                'time': datetime.datetime.now().isoformat(timespec='seconds')}
        fileio.write_text(os.path.join(self.dir, key + '.json'), json.dumps(meta, indent=1))
        fileio.write_text(os.path.join(self.dir, key + '.schem'), text)

    def remove(self, key: str) -> None:
        ''' The drawing was saved or closed: its copy is not needed any more '''
        for ext in ('.schem', '.json'):
            with contextlib.suppress(OSError):
                os.remove(os.path.join(self.dir, key + ext))

    def close(self) -> None:
        ''' The window closed normally: nothing to recover '''
        if self._lock is not None:
            self._lock.unlock()
            self._lock = None
        shutil.rmtree(self.dir, ignore_errors=True)


@dataclass
class Item:
    ''' A drawing found in the folder of a session that ended without closing '''
    file: str                  # the autosaved copy (.schem)
    path: Optional[str]        # the drawing's own file, if it had one
    title: str
    time: str                  # when it was autosaved (ISO, seconds)


class Orphans:
    ''' Sessions of windows that ended without closing. Their folders stay locked by this
        object until recover/discard/keep, so two windows never recover the same drawing.
    '''

    def __init__(self, root: Optional[str] = None, skip: Optional[str] = None) -> None:
        self.items: list[Item] = []
        self._folders: list[tuple[str, QLockFile]] = []
        root = root or ROOT
        if not os.path.isdir(root):
            return
        for name in sorted(os.listdir(root)):
            folder = os.path.join(root, name)
            if not name.startswith('session-') or folder == skip or not os.path.isdir(folder):
                continue
            lock = _lock(folder)
            if not lock.tryLock(0):
                continue                        # that window is still open
            items = self._read(folder)
            if items:
                self.items.extend(items)
                self._folders.append((folder, lock))
            else:                               # closed before anything was autosaved
                lock.unlock()
                shutil.rmtree(folder, ignore_errors=True)
        self.items.sort(key=lambda it: it.time)

    @staticmethod
    def _read(folder: str) -> list[Item]:
        out = []
        for fn in sorted(os.listdir(folder)):
            if fn.startswith('.') or not fn.endswith('.schem'):    # .x.saving-...: unfinished
                continue
            file = os.path.join(folder, fn)
            meta: dict = {}
            with contextlib.suppress(OSError, ValueError):
                with open(os.path.splitext(file)[0] + '.json', encoding='utf-8') as f:
                    meta = json.load(f)
            if not isinstance(meta, dict):
                meta = {}
            time = meta.get('time') or datetime.datetime.fromtimestamp(
                os.path.getmtime(file)).isoformat(timespec='seconds')
            out.append(Item(file, meta.get('path') or None, str(meta.get('title') or 'untitled'),
                            str(time)))
        return out

    def discard(self) -> None:
        ''' Delete the folders (after recovering, or when the drawings are not wanted) '''
        for folder, lock in self._folders:
            lock.unlock()
            shutil.rmtree(folder, ignore_errors=True)
        self._folders = []

    def keep(self) -> None:
        ''' Leave them for the next start '''
        for _folder, lock in self._folders:
            lock.unlock()
        self._folders = []
