''' Start SchemStudio.

    python run.py                  open the editor
    python run.py my.schem         open a schematic
    python run.py export my.schem out.png [--dpi 300] [--transparent]
    python run.py code my.schem [out.py]
'''
import sys

from schemstudio.__main__ import cli

if __name__ == '__main__':
    sys.exit(cli())
