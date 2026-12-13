''' Start SchemStudio.

    python run.py                  open the editor
    python run.py a.schem b.schem  open schematics, one tab each
    python run.py export my.schem out.png [--dpi 300] [--transparent]
    python run.py export my.schem out.svg --print-pt 7
    python run.py export my.schem            (update the figure the drawing is linked to)
    python run.py code my.schem [out.py]
'''
import sys

from schemstudio.__main__ import cli

if __name__ == '__main__':
    sys.exit(cli())
