''' python -m schemstudio [file.schem ...]        (each file in its own tab)
    python -m schemstudio export file.schem out.png [--dpi 300] [--max-px 2000] [--transparent] [--svg-backend svg]
    python -m schemstudio export file.schem out.svg --print-pt 7
    python -m schemstudio export file.schem           (update the figure the drawing is linked to)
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
    e.add_argument('output', nargs='?',
                   help='output file; format from the extension (png, svg, pdf, eps, jpg, tif). '
                        'Leave it out to update the figure the drawing is linked to, with the '
                        'options saved in the drawing')
    e.add_argument('--dpi', type=float, default=300)
    e.add_argument('--transparent', action='store_true')
    e.add_argument('--max-px', type=int, default=None,
                   help='PNG/JPG/TIFF: lower the resolution so the longest side is at most this many pixels')
    e.add_argument('--svg-backend', choices=('matplotlib', 'svg'), default='matplotlib')
    e.add_argument('--print-pt', type=float, default=None,
                   help="SVG: set the printed size so the drawing's font is this many points "
                        '(use one value for all figures and insert them without a width)')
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
        if args.output:
            if args.print_pt and not args.output.lower().endswith('.svg'):
                print('warning: --print-pt applies to SVG only', file=sys.stderr)
            out = args.output
            report = build.export_file(doc, out, dpi=args.dpi, transparent=args.transparent,
                                       svg_backend=args.svg_backend, max_px=args.max_px,
                                       print_pt=args.print_pt)
        elif doc.export:
            out, report = build.export_linked(doc, args.schematic)
        else:
            print(f'error: {args.schematic} is not linked to a figure; give an output file',
                  file=sys.stderr)
            return 2
        for k, v in report.errors.items():
            print(f'warning: {k} left out: {v}', file=sys.stderr)
        for w in report.warnings:
            print(f'warning: {w}', file=sys.stderr)
        print(f'wrote {out}')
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
