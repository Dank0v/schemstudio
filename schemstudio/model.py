''' Document model: pure data, JSON serialisable, no Qt and no schemdraw. '''
from __future__ import annotations

import copy
import json
import re
from dataclasses import asdict, dataclass, field, fields
from typing import Any, Optional

FILE_VERSION = 1
FILE_SUFFIX = '.schem'

# Snap grid choices (drawing units). schemdraw sizes come in halves, quarters and eighths
# (opamp inputs 0.625 from the output, FET gates 0.75 from source and drain), so the finer
# steps halve the grid instead of going decimal: on a 0.1 grid those pins never line up.
GRID_PRESETS = (1.5, 1.0, 0.5, 0.25, 0.125)
DEFAULT_GRID = 0.5

# schemdraw.theme() colors: name -> (line color, background)
THEMES: dict[str, tuple[str, str]] = {
    'default': ('black', 'white'),
    'dark': ('white', 'black'),
    'solarizedd': ('#657b83', '#002b36'),
    'solarizedl': ('#073642', '#eee8d5'),
    'onedork': ('#899ab8', '#373e4b'),
    'oceans16': ('#CDD2E9', '#384151'),
    'monokai': ('#BBBBBB', '#232323'),
    'gruvboxl': ('#3c3836', '#ebdbb2'),
    'gruvboxd': ('#d5c4a1', '#1d2021'),
    'grade3': ('#3f3d46', '#ffffff'),
    'chesterish': ('#92A2BD', '#323A48'),
}


def _from_dict(cls, d: dict):
    names = {f.name for f in fields(cls)}
    return cls(**{k: copy.deepcopy(v) for k, v in d.items() if k in names})


@dataclass
class Settings:
    ''' Drawing-wide configuration (schemdraw.config / Drawing.config / theme / style) '''
    unit: float = 3.0
    inches_per_unit: float = 0.5
    fontsize: float = 14.0
    font: str = 'sans-serif'
    mathfont: Optional[str] = None
    color: str = 'black'
    lw: float = 2.0
    ls: str = '-'
    fill: Optional[str] = None
    bgcolor: Optional[str] = None
    margin: float = 0.1
    lblofst: float = 0.1
    theme: str = 'default'
    style: str = 'default'          # 'default', 'IEEE' or 'IEC'
    auto_dots: bool = True          # junction dots where 3+ connections meet
    label_style: str = 'math'       # auto labels: 'math' ($R_1$), 'plain' (R1), 'none'

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict) -> 'Settings':
        return _from_dict(cls, d)


@dataclass
class Component:
    ''' A placed schemdraw element '''
    id: str
    type: str                                   # catalog key, e.g. 'elm.Resistor'
    name: str = ''                              # variable name in generated code
    x: float = 0.0                              # placement point (reference anchor)
    y: float = 0.0
    rot: float = 0.0                            # direction in degrees
    flip: bool = False
    reverse: bool = False
    anchor: Optional[str] = None                # reference anchor placed at (x, y)
    params: dict = field(default_factory=dict)  # constructor / default overrides
    style: dict = field(default_factory=dict)   # color, fill, lw, ls, zorder, scale, gradient
    labels: list = field(default_factory=list)  # list of label dicts
    length: Optional[float] = None              # two-terminal total length
    shift: float = 0.0                          # two-terminal shift within its leads
    dot: Optional[str] = None                   # two-terminal end dot: 'filled' / 'open'
    idot: Optional[str] = None                  # two-terminal start dot
    x2: Optional[float] = None                  # end point for two-point elements
    y2: Optional[float] = None
    targets: list = field(default_factory=list)  # component ids for attached annotations

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict) -> 'Component':
        return _from_dict(cls, d)


@dataclass
class Wire:
    ''' An orthogonal (or free) polyline connection '''
    id: str
    points: list = field(default_factory=list)   # [[x, y], ...]
    color: Optional[str] = None
    lw: Optional[float] = None
    ls: Optional[str] = None
    arrow: Optional[str] = None                  # e.g. '->', '<->', '-o'

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict) -> 'Wire':
        return _from_dict(cls, d)


def new_label(text: str = '', **kw) -> dict:
    lbl = {'text': text, 'loc': None, 'ofst': None, 'halign': None, 'valign': None,
           'rotate': False, 'fontsize': None, 'font': None, 'color': None}
    lbl.update(kw)
    return lbl


class Document:
    ''' The schematic being edited '''

    def __init__(self) -> None:
        self.settings = Settings()
        self.components: list[Component] = []
        self.wires: list[Wire] = []
        self.hidden_dots: list = []      # [[x, y], ...] automatic junction dots the user removed
        self.grid: float = DEFAULT_GRID  # snap grid: saved with the drawing, not part of undo
        # linked figure, re-exported on every save: {'path': ..., 'print_pt': ..., 'dpi': ...}
        # (export_file options).  Saved with the drawing, not part of undo.
        self.export: Optional[dict] = None
        self._counter = 0

    # --- ids and names
    def new_id(self, prefix: str = 'c') -> str:
        existing = {c.id for c in self.components} | {w.id for w in self.wires}
        while True:
            self._counter += 1
            cid = f'{prefix}{self._counter}'
            if cid not in existing:
                return cid

    def used_names(self) -> set[str]:
        return {c.name for c in self.components if c.name}

    def next_name(self, prefix: str) -> str:
        used = self.used_names()
        rx = re.compile(rf'^{re.escape(prefix)}(\d+)$')
        n = 1 + max([int(m.group(1)) for m in (rx.match(u) for u in used) if m] or [0])
        return f'{prefix}{n}'

    # --- lookup
    def component(self, cid: str) -> Optional[Component]:
        for c in self.components:
            if c.id == cid:
                return c
        return None

    def wire(self, wid: str) -> Optional[Wire]:
        for w in self.wires:
            if w.id == wid:
                return w
        return None

    def item(self, iid: str):
        return self.component(iid) or self.wire(iid)

    # --- serialisation
    def to_dict(self) -> dict:
        d = {
            'app': 'schemstudio',
            'version': FILE_VERSION,
            'grid': self.grid,
            'settings': self.settings.to_dict(),
            'components': [c.to_dict() for c in self.components],
            'wires': [w.to_dict() for w in self.wires],
            'hidden_dots': [list(p) for p in self.hidden_dots],
        }
        if self.export:
            d['export'] = copy.deepcopy(self.export)
        return d

    def to_json(self) -> str:
        return json.dumps(self.to_dict(), indent=1)

    @classmethod
    def from_dict(cls, d: dict) -> 'Document':
        doc = cls()
        try:
            grid = float(d.get('grid', DEFAULT_GRID))
        except (TypeError, ValueError):
            grid = DEFAULT_GRID
        doc.grid = grid if grid > 0 else DEFAULT_GRID
        link = d.get('export')
        doc.export = copy.deepcopy(link) if isinstance(link, dict) and link.get('path') else None
        doc.settings = Settings.from_dict(d.get('settings', {}))
        doc.components = [Component.from_dict(c) for c in d.get('components', [])]
        doc.wires = [Wire.from_dict(w) for w in d.get('wires', [])]
        doc.hidden_dots = [[float(p[0]), float(p[1])] for p in d.get('hidden_dots', [])]
        nums = [int(m.group(1)) for m in
                (re.match(r'^[a-z]+(\d+)$', i.id) for i in doc.components + doc.wires) if m]
        doc._counter = max(nums or [0])
        return doc

    @classmethod
    def from_json(cls, text: str) -> 'Document':
        return cls.from_dict(json.loads(text))

    def snapshot(self) -> str:
        ''' Undo state. The grid and the linked figure are left out: they are file settings,
            so undo never changes them. '''
        d = self.to_dict()
        d.pop('grid', None)
        d.pop('export', None)
        return json.dumps(d, sort_keys=True)

    def restore(self, snap: str) -> None:
        other = Document.from_json(snap)
        self.settings, self.components, self.wires = other.settings, other.components, other.wires
        self.hidden_dots = other.hidden_dots
        self._counter = max(self._counter, other._counter)


class History:
    ''' Snapshot based undo/redo '''

    def __init__(self, limit: int = 200) -> None:
        self.limit = limit
        self.undo_stack: list[tuple[str, str]] = []   # (label, snapshot)
        self.redo_stack: list[tuple[str, str]] = []
        self.current: Optional[str] = None

    def reset(self, snap: str) -> None:
        self.undo_stack.clear()
        self.redo_stack.clear()
        self.current = snap

    def push(self, label: str, snap: str) -> bool:
        if snap == self.current:
            return False
        if self.current is not None:
            self.undo_stack.append((label, self.current))
            if len(self.undo_stack) > self.limit:
                self.undo_stack.pop(0)
        self.redo_stack.clear()
        self.current = snap
        return True

    def can_undo(self) -> bool:
        return bool(self.undo_stack)

    def can_redo(self) -> bool:
        return bool(self.redo_stack)

    def undo(self) -> Optional[tuple[str, str]]:
        if not self.undo_stack:
            return None
        label, snap = self.undo_stack.pop()
        self.redo_stack.append((label, self.current))
        self.current = snap
        return label, snap

    def redo(self) -> Optional[tuple[str, str]]:
        if not self.redo_stack:
            return None
        label, snap = self.redo_stack.pop()
        self.undo_stack.append((label, self.current))
        self.current = snap
        return label, snap

    def undo_label(self) -> str:
        return self.undo_stack[-1][0] if self.undo_stack else ''

    def redo_label(self) -> str:
        return self.redo_stack[-1][0] if self.redo_stack else ''
