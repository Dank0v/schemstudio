''' python -m schemstudio [file.schem]
    python -m schemstudio export file.schem out.png [--dpi 300] [--max-px 2000] [--transparent] [--svg-backend svg]
    python -m schemstudio code file.schem [out.py]
'''
from __future__ import annotations

import argparse
import os
import sys


def cli(argv=None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if not argv or argv[0] not in ('export', 'code'):
        from .app import main
        return main([sys.argv[0]] + list(argv))

    p = argparse.ArgumentParser(prog='schemstudio')
    sub = p.add_subparsers(dest='cmd', required=True)
    e = sub.add_parser('export', help='export a schematic to an image')
    e.add_argument('schematic')
    e.add_argument('output', help='output file; format from the extension (png, svg, pdf, eps, jpg, tif)')
    e.add_argument('--dpi', type=float, default=300)
    e.add_argument('--transparent', action='store_true')
    e.add_argument('--max-px', type=int, default=None,
                   help='PNG/JPG/TIFF: lower the resolution so the longest side is at most this many pixels')
    e.add_argument('--svg-backend', choices=('matplotlib', 'svg'), default='matplotlib')
    c = sub.add_parser('code', help='print the schemdraw Python code for a schematic')
    c.add_argument('schematic')
    c.add_argument('output', nargs='?')
    args = p.parse_args(argv)

    os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
    from .model import Document
    from . import build
    with open(args.schematic, encoding='utf-8') as f:
        doc = Document.from_json(f.read())
    if args.cmd == 'export':
        errors = build.export_file(doc, args.output, dpi=args.dpi, transparent=args.transparent,
                                   svg_backend=args.svg_backend, max_px=args.max_px)
        for k, v in errors.items():
            print(f'warning: {k}: {v}', file=sys.stderr)
        print(f'wrote {args.output}')
    else:
        code = build.generate_code(doc, file=os.path.splitext(args.output)[0] + '.svg' if args.output else None)
        if args.output:
            with open(args.output, 'w', encoding='utf-8') as f:
                f.write(code)
            print(f'wrote {args.output}')
        else:
            print(code)
    return 0


if __name__ == '__main__':
    sys.exit(cli())
