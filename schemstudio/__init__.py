''' SchemStudio - an interactive schematic editor built on schemdraw. '''

__version__ = '0.1.0'


def _use_agg() -> None:
    ''' schemdraw's matplotlib backend calls plt.figure(); keep it off-screen '''
    import matplotlib
    matplotlib.use('Agg')


_use_agg()
