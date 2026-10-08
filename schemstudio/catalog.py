''' Catalog of every schemdraw element, with the metadata the GUI needs.

The catalog is built by introspecting schemdraw itself (module contents,
constructor signatures, docstrings and per-class ``defaults``), so every
element of the installed schemdraw version is available.
'''
from __future__ import annotations

import inspect
import re
import sys
import typing
from dataclasses import dataclass, field
from typing import Any, Optional

import schemdraw.elements as elm
import schemdraw.logic as logic
import schemdraw.flow as flow
import schemdraw.dsp as dsp
from schemdraw import pictorial
from schemdraw.elements import Element, Element2Term

# prefix -> (module, package of classes defined there, import line for generated code)
MODULES: dict[str, tuple[Any, str, str]] = {
    'elm': (elm, 'schemdraw.elements', 'import schemdraw.elements as elm'),
    'logic': (logic, 'schemdraw.logic', 'import schemdraw.logic as logic'),
    'flow': (flow, 'schemdraw.flow', 'import schemdraw.flow as flow'),
    'dsp': (dsp, 'schemdraw.dsp', 'import schemdraw.dsp as dsp'),
    'pictorial': (pictorial, 'schemdraw.pictorial', 'from schemdraw import pictorial'),
}

EXCLUDE = {'Element', 'ElementDrawing', 'ElementImage', 'Element2Term', 'Container',
           'ElementCompound', 'ElementTwoport', 'ElementPictorial', 'FritzingPart'}

# Element kinds
NORMAL = 'normal'        # placed at a point, rotatable
TWOPOINT = 'twopoint'    # placed by start and end point (.at().to())
RECT = 'rect'            # Rect: two corners given as constructor args
ATTACH = 'attach'        # attached to one existing element (.at(element))
ATTACH_LIST = 'attachlist'   # built from a list of existing elements

TWOPOINT_TYPES = {'elm.Line', 'elm.Arrow', 'elm.DataBusLine', 'elm.Gap', 'elm.BusLine',
                  'elm.Wire', 'elm.Arc2', 'elm.Arc3', 'elm.ArcZ', 'elm.ArcN', 'elm.ArcLoop',
                  'elm.Annotate', 'elm.OrthoLines', 'elm.RightLines'}
ATTACH_TYPES = {'elm.CurrentLabel', 'elm.CurrentLabelInline', 'elm.VoltageLabelArc', 'elm.ZLabel'}
ATTACH_LIST_TYPES = {'elm.LoopCurrent': 4, 'elm.Encircle': 1, 'elm.EncircleBox': 1}

# Anchors that are not connection points
NONPIN = {'center', 'istart', 'iend', 'xy', 'mid', 'ctrl', 'ctrl1', 'ctrl2', 'label', 'name',
          'display', 'case_center', 'icollector', 'iemitter', 'isource', 'idrain', 'head', 'tail'}
COMPASS = {'N', 'S', 'E', 'W', 'NE', 'NW', 'SE', 'SW', 'NNE', 'NNW', 'ENE', 'ESE',
           'SSE', 'SSW', 'WNW', 'WSW'}

# Constructor arguments handled by dedicated GUI controls
HANDLED_ELSEWHERE = {'color', 'fill', 'lw', 'ls', 'zorder', 'elm_list', 'theta', 'd'}

# Element defaults that are placement/bookkeeping, not user parameters
HIDDEN_DEFAULTS = {'theta', 'anchor', 'drop', 'move_cur', 'zorder', 'lw', 'ls', 'color', 'fill',
                   'at', 'to', 'l', 'd', 'endpts', 'lblofost', 'minsize'}

TWOTERM_GROUPS = [
    ('Resistors', re.compile(r'^(Resistor|RBox|Pot|Photoresistor|Thermistor|Rshunt|Memristor)')),
    ('Capacitors & Inductors', re.compile(r'^(Capacitor|Inductor|Crystal)')),
    ('Diodes & Thyristors', re.compile(r'^(Diode|Schottky|Zener|Varactor|LED|Photodiode|Diac|Triac|SCR)')),
]

SUBMODULE_CATEGORY = {
    'oneterm': 'Ground & Supply',
    'sources': 'Sources & Meters',
    'switches': 'Switches & Relays',
    'transistors': 'Transistors',
    'opamp': 'Amplifiers & Two-ports',
    'twoports': 'Amplifiers & Two-ports',
    'misc': 'Audio & Misc',
    'xform': 'Transformers & Cables',
    'cables': 'Transformers & Cables',
    'intcircuits': 'Integrated Circuits',
    'lines': 'Lines, Labels & Annotations',
    'connectors': 'Connectors',
    'compound': 'Compound',
    'outlets': 'Outlets',
    'tubes': 'Vacuum Tubes',
    'logic': 'Logic Gates',
    'kmap': 'Logic: Kmap, Tables & Timing',
    'table': 'Logic: Kmap, Tables & Timing',
    'timing': 'Logic: Kmap, Tables & Timing',
    'bitfield': 'Logic: Kmap, Tables & Timing',
    'flow': 'Flowchart',
    'dsp': 'Signal Processing',
    'pictorial': 'Pictorial',
    'fritz': 'Pictorial',
}

CATEGORY_ORDER = [
    'Common', 'Resistors', 'Capacitors & Inductors', 'Diodes & Thyristors', 'Other Two-terminal',
    'Sources & Meters', 'Ground & Supply', 'Transistors', 'Amplifiers & Two-ports',
    'Switches & Relays', 'Transformers & Cables', 'Integrated Circuits', 'Compound',
    'Connectors', 'Lines, Labels & Annotations', 'Logic Gates', 'Logic: Kmap, Tables & Timing',
    'Signal Processing', 'Flowchart', 'Audio & Misc', 'Vacuum Tubes', 'Outlets', 'Pictorial',
]

COMMON = ['elm.Resistor', 'elm.Capacitor', 'elm.Inductor2', 'elm.Diode', 'elm.LED',
          'elm.SourceV', 'elm.SourceI', 'elm.SourceSin', 'elm.Battery', 'elm.Ground',
          'elm.Vdd', 'elm.Vss', 'elm.Opamp', 'elm.BjtNpn', 'elm.BjtPnp', 'elm.NMos', 'elm.PMos',
          'elm.AnalogNFet', 'elm.AnalogPFet', 'elm.Switch', 'elm.Transformer', 'elm.Dot',
          'elm.Label', 'elm.Tag', 'elm.Line', 'elm.Arrow', 'elm.CurrentLabel',
          'elm.CurrentLabelInline', 'elm.Ic', 'logic.And', 'flow.Box']

# Reference designator prefix, matched against the class name
REFDES = [
    (re.compile(r'^(Resistor|RBox|Pot|Photoresistor|Thermistor|Rshunt|Memristor)'), 'R'),
    (re.compile(r'^Capacitor'), 'C'),
    (re.compile(r'^Inductor'), 'L'),
    (re.compile(r'^(Diode|Schottky|Zener|Varactor|LED|Photodiode|Diac)'), 'D'),
    (re.compile(r'^(Triac|SCR)'), 'Q'),
    (re.compile(r'^JFet'), 'J'),
    (re.compile(r'^(NFet|PFet|NMos|PMos|AnalogNFet|AnalogPFet|AnalogBiasedFet|Hemt)'), 'M'),
    (re.compile(r'^(Bjt|Npn|Pnp|Igbt)'), 'Q'),
    (re.compile(r'^(Opamp|Ic|Multiplexer|VoltageRegulator|DFlipFlop|JKFlipFlop|SevenSegment|'
                r'And|Or|Buf|Not|NotNot|Tristate|Tgate|Schmitt|SchmittNot|SchmittAnd)$'), 'U'),
    (re.compile(r'^(SourceI|SourceControlledI)$'), 'I'),
    (re.compile(r'^(Source|Battery|Solar)'), 'V'),
    (re.compile(r'^(Switch|Button)'), 'S'),
    (re.compile(r'^Transformer'), 'T'),
    (re.compile(r'^Relay'), 'K'),
    (re.compile(r'^Fuse'), 'F'),
    (re.compile(r'^Crystal'), 'Y'),
    (re.compile(r'^Motor'), 'MOT'),
    (re.compile(r'^Lamp'), 'LP'),
    (re.compile(r'^(Meter)'), 'MTR'),
    (re.compile(r'^Speaker'), 'LS'),
    (re.compile(r'^Mic'), 'MK'),
    (re.compile(r'^(Optocoupler)'), 'OK'),
]

# Constructor values that make data-driven elements render out of the box
SAMPLE_PARAMS: dict[str, dict] = {
    'elm.Ic': {'pins': [{'name': 'IN', 'side': 'left'}, {'name': 'EN', 'side': 'left'},
                        {'name': 'OUT', 'side': 'right'}]},
    'logic.Table': {'table': '| A | B | Y |\n|---|---|---|\n| 0 | 0 | 0 |\n| 0 | 1 | 1 |\n'
                             '| 1 | 0 | 1 |\n| 1 | 1 | 0 |'},
    'logic.TimingDiagram': {'waved': {'signal': [
        {'name': 'clk', 'wave': 'P.......'},
        {'name': 'data', 'wave': 'x.345x..', 'data': ['a', 'b', 'c']},
        {'name': 'ready', 'wave': '0.1..0..'}]}},
    'logic.BitField': {'reg': {'reg': [{'name': 'IPO', 'bits': 8, 'attr': 'RO'},
                                       {'bits': 7},
                                       {'name': 'BRK', 'bits': 5, 'attr': 'RW', 'type': 4},
                                       {'name': 'CPK', 'bits': 1},
                                       {'bits': 11}]}},
}
# Default labels for elements that are mostly used with text
SAMPLE_LABELS: dict[str, str] = {
    'elm.Label': 'Text', 'elm.Tag': 'NET', 'flow.Box': 'Process', 'flow.RoundBox': 'Process',
    'flow.Subroutine': 'Subroutine', 'flow.Data': 'Data', 'flow.Start': 'Start',
    'flow.Ellipse': 'Ellipse', 'flow.Decision': 'Decision?', 'flow.Connect': 'A',
    'flow.Process': 'Process', 'flow.RoundProcess': 'Process', 'flow.Terminal': 'End',
    'flow.Circle': '1', 'flow.State': 'S0', 'flow.StateEnd': 'S1',
    'elm.CurrentLabel': '$i$', 'elm.CurrentLabelInline': '$i$', 'elm.VoltageLabelArc': '$v$',
    'elm.ZLabel': '$Z$', 'elm.LoopCurrent': '$I_1$', 'elm.LoopArrow': '$I$',
    'elm.Annotate': 'note',
}
# Parameters that deserve a multi-line editor
MULTILINE = {'logic.Table.table', 'logic.TimingDiagram.waved', 'logic.BitField.reg',
             'logic.Kmap.truthtable', 'logic.Kmap.groups', 'elm.Ic.pins', 'elm.Multiplexer.pins'}


@dataclass
class ParamSpec:
    ''' One editable element parameter '''
    name: str
    kind: str                 # bool, int, float, str, color, choice, literal
    default: Any = None       # effective default value (for display)
    choices: Optional[list] = None
    doc: str = ''
    source: str = 'ctor'      # 'ctor' = constructor argument, 'defaults' = Element.defaults
    multiline: bool = False
    positional: bool = False  # passed positionally in generated code


@dataclass
class ElementSpec:
    key: str                  # e.g. 'elm.Resistor'
    prefix: str               # 'elm', 'logic', ...
    name: str                 # class name
    cls: type
    category: str
    kind: str
    doc: str = ''
    params: list[ParamSpec] = field(default_factory=list)
    advanced: list[ParamSpec] = field(default_factory=list)
    twoterm: bool = False
    default_theta: float = 0.0
    nattach: int = 0
    refdes: Optional[str] = None

    @property
    def code_ctor(self) -> str:
        return f'{self.prefix}.{self.name}'

    @property
    def rotatable(self) -> bool:
        return self.kind in (NORMAL,)

    def param(self, name: str) -> Optional[ParamSpec]:
        for p in self.params + self.advanced:
            if p.name == name:
                return p
        return None


# ---------------------------------------------------------------------------

def _doc_summary(cls) -> str:
    doc = inspect.getdoc(cls) or ''
    return doc.split('\n\n')[0].strip()


def _arg_docs(cls) -> dict[str, str]:
    ''' Parse "Args:" / "Keyword Args:" sections of the docstrings in the MRO '''
    out: dict[str, str] = {}
    for c in reversed(cls.__mro__):
        doc = inspect.getdoc(c) or ''
        cur = None
        in_args = False
        for line in doc.splitlines():
            s = line.strip()
            if re.match(r'^(Args|Keyword Args|Parameters|Anchors)\s*:', s):
                in_args = s.startswith(('Args', 'Keyword', 'Parameters'))
                cur = None
                continue
            if not in_args:
                continue
            m = re.match(r'^(\w+)\s*(\([^)]*\))?\s*:\s*(.*)$', s)
            if m and line.startswith(' ' * 4) and not line.startswith(' ' * 16):
                cur = m.group(1)
                out[cur] = m.group(3)
            elif cur and s:
                out[cur] += ' ' + s
            elif not s:
                cur = None
    return {k: v.replace('\\|', '|') for k, v in out.items()}


def _eval_annotation(annot, cls) -> Any:
    if not isinstance(annot, str):
        return annot
    ns = dict(vars(sys.modules[cls.__module__]))
    ns.update(vars(typing))
    try:
        return eval(annot, ns)  # noqa: S307 - annotations of the installed schemdraw
    except Exception:
        return annot


def _flatten(tp) -> list:
    origin = typing.get_origin(tp)
    if origin is typing.Union or (origin is not None and str(origin) == "<class 'types.UnionType'>"):
        out = []
        for a in typing.get_args(tp):
            out.extend(_flatten(a))
        return out
    return [tp]


def _classify(annot, default, pname: str) -> tuple[str, Optional[list]]:
    ''' Map a type annotation / default value to an editor kind '''
    types = [t for t in _flatten(annot) if t is not type(None)] if annot is not inspect.Parameter.empty else []
    literal: list = []
    others: list = []
    for t in types:
        if typing.get_origin(t) is typing.Literal:
            literal.extend(typing.get_args(t))
        else:
            others.append(t)
    if 'color' in pname.lower() or pname in ('fill', 'boxfill', 'fillinner', 'pinfill'):
        return 'color', None
    if literal and not others and all(isinstance(v, str) for v in literal):
        return 'choice', list(dict.fromkeys(literal))
    if others:
        if all(t is bool for t in others):
            return 'bool', None
        if all(t is int for t in others):
            return 'int', None
        if all(t in (int, float) for t in others):
            return 'float', None
        if all(t is str for t in others):
            return ('choice', list(dict.fromkeys(literal)) + ['']) if literal else ('str', None)
    # Fall back to the default value
    if isinstance(default, bool):
        return 'bool', None
    if isinstance(default, int):
        return 'int', None
    if isinstance(default, float):
        return 'float', None
    if isinstance(default, str):
        return 'str', None
    return 'literal', None


def _build_params(spec: ElementSpec) -> None:
    cls = spec.cls
    docs = _arg_docs(cls)
    try:
        sig = inspect.signature(cls.__init__)
    except (TypeError, ValueError):
        sig = None
    seen = set()
    if sig is not None:
        for i, (name, p) in enumerate(sig.parameters.items()):
            if name == 'self' or p.kind in (p.VAR_POSITIONAL, p.VAR_KEYWORD):
                continue
            if name in HANDLED_ELSEWHERE:
                seen.add(name)
                continue
            if spec.kind == RECT and name in ('corner1', 'corner2'):
                continue
            default = None if p.default is inspect.Parameter.empty else p.default
            if default is None:
                default = cls.defaults.get(name, SAMPLE_PARAMS.get(spec.key, {}).get(name))
            annot = _eval_annotation(p.annotation, cls)
            kind, choices = _classify(annot, default, name)
            if 'IcPin' in str(p.annotation):
                kind = 'literal'
            ps = ParamSpec(name, kind, default, choices, docs.get(name, ''), 'ctor',
                           multiline=f'{spec.key}.{name}' in MULTILINE,
                           positional=(p.kind == p.POSITIONAL_OR_KEYWORD and p.default is inspect.Parameter.empty))
            spec.params.append(ps)
            seen.add(name)
    for name, value in cls.defaults.items():
        if name in seen or name in HIDDEN_DEFAULTS:
            continue
        kind, choices = _classify(inspect.Parameter.empty, value, name)
        spec.advanced.append(ParamSpec(name, kind, value, choices, docs.get(name, ''), 'defaults'))


def _category(prefix: str, cls) -> str:
    sub = cls.__module__.split('.')[-1]
    if sub == 'twoterm':
        for cat, rx in TWOTERM_GROUPS:
            if rx.match(cls.__name__):
                return cat
        return 'Other Two-terminal'
    if prefix == 'elm' and cls.__name__ in ('Relay',):
        return 'Switches & Relays'
    return SUBMODULE_CATEGORY.get(sub, 'Other')


def _refdes(name: str) -> Optional[str]:
    for rx, prefix in REFDES:
        if rx.match(name):
            return prefix
    return None


def _build_catalog() -> dict[str, ElementSpec]:
    cat: dict[str, ElementSpec] = {}
    for prefix, (mod, pkg, _imp) in MODULES.items():
        names = getattr(mod, '__all__', None) or [n for n in dir(mod) if not n.startswith('_')]
        for n in names:
            c = getattr(mod, n, None)
            if not (inspect.isclass(c) and issubclass(c, Element)):
                continue
            if n in EXCLUDE or not c.__module__.startswith(pkg):
                continue
            key = f'{prefix}.{n}'
            if key in cat:
                continue
            kind = NORMAL
            if key in TWOPOINT_TYPES:
                kind = TWOPOINT
            elif key == 'elm.Rect':
                kind = RECT
            elif key in ATTACH_TYPES:
                kind = ATTACH
            elif key in ATTACH_LIST_TYPES:
                kind = ATTACH_LIST
            theta = c.defaults.get('theta', 0)
            spec = ElementSpec(
                key=key, prefix=prefix, name=n, cls=c, category=_category(prefix, c), kind=kind,
                doc=_doc_summary(c), twoterm=issubclass(c, Element2Term) and kind == NORMAL,
                default_theta=float(theta) if isinstance(theta, (int, float)) else 0.0,
                nattach=ATTACH_LIST_TYPES.get(key, 1 if kind == ATTACH else 0),
                refdes=_refdes(n))
            _build_params(spec)
            cat[key] = spec
    return cat


CATALOG: dict[str, ElementSpec] = _build_catalog()


def get(key: str) -> ElementSpec:
    return CATALOG[key]


def categories() -> list[tuple[str, list[ElementSpec]]]:
    ''' Palette categories in display order '''
    groups: dict[str, list[ElementSpec]] = {}
    for spec in CATALOG.values():
        groups.setdefault(spec.category, []).append(spec)
    out = [('Common', [CATALOG[k] for k in COMMON if k in CATALOG])]
    for name in CATEGORY_ORDER[1:]:
        if name in groups:
            out.append((name, groups.pop(name)))
    for name, specs in sorted(groups.items()):
        out.append((name, specs))
    return out


def is_pin(name: str) -> bool:
    return name not in NONPIN and name not in COMPASS and '.' not in name


def pin_rank(name: str) -> int:
    ''' Preference when several anchors share one position (lower is better) '''
    if re.match(r'^in[LRTB]\d+$', name):
        return 3
    if name in COMPASS:
        return 2
    if name in NONPIN or '.' in name:
        return 4
    return 0
