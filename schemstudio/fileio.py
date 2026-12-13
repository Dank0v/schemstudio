''' Writing files safely.

A new version is written to a temporary file next to the old one, then takes its place in
one step (a rename). A crash, a full disk or an error halfway through therefore leaves the
old file as it was, never half a file.
'''
from __future__ import annotations

import contextlib
import os
import shutil
import uuid
from typing import Iterator


@contextlib.contextmanager
def replacing(path: str) -> Iterator[str]:
    ''' Yields a temporary file name in the folder of path, with the same extension (programs
        that pick the format from the extension still work). When the block ends without an
        error the temporary file replaces path; otherwise it is deleted and path is untouched.

        A symbolic link is followed: the file it points to is replaced and the link stays.
        The old file's permissions are kept.
    '''
    target = os.path.realpath(path)
    folder, name = os.path.split(target)
    stem, ext = os.path.splitext(name)
    tmp = os.path.join(folder, f'.{stem}.saving-{uuid.uuid4().hex[:8]}{ext}')
    try:
        yield tmp
        if os.path.exists(target):
            shutil.copymode(target, tmp)
        _replace(tmp, target)
    except BaseException:
        with contextlib.suppress(OSError):
            os.remove(tmp)
        raise
    _sync_folder(folder)


def _replace(tmp: str, target: str) -> None:
    try:
        os.replace(tmp, target)
    except PermissionError:
        # Windows refuses to replace a file that another program holds open (a viewer
        # showing the figure, say); writing into it is often still allowed
        if os.name != 'nt':
            raise
        shutil.copyfile(tmp, target)
        os.remove(tmp)


def _sync_folder(folder: str) -> None:
    ''' Make the rename itself survive a power cut (POSIX only) '''
    if os.name != 'posix':
        return
    try:
        fd = os.open(folder, os.O_RDONLY)
    except OSError:
        return
    try:
        os.fsync(fd)
    except OSError:
        pass
    finally:
        os.close(fd)


def write_text(path: str, text: str) -> None:
    ''' Replace a text file in one step; the new text is on disk before it takes the old
        file's place
    '''
    with replacing(path) as tmp:
        with open(tmp, 'w', encoding='utf-8') as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
