# SchemStudio

An LTspice/OrCAD-style schematic editor for [schemdraw](https://schemdraw.readthedocs.io/).
Place parts, draw wires, and export PNG / SVG / PDF / EPS / JPG / TIFF. Every part is a real
schemdraw element, so the export is drawn by schemdraw itself. You can also export the
drawing as a schemdraw Python script.

## Install and run

Requires Python 3.10 or newer.

```
pip install -r requirements.txt
python run.py
python run.py a.schem b.schem    (open files, one tab each)
```

Command-line export, without the GUI:

```
python run.py export my.schem out.png --dpi 300 [--max-px 2000] [--transparent] [--svg-backend svg]
python run.py export my.schem out.svg --print-pt 7      (font at 7 pt on paper, see below)
python run.py export my.schem                           (update the figure the drawing is linked to)
python run.py code my.schem out.py
```

## What it covers

* **All 274 schemdraw 0.23 elements**: electrical, ICs, connectors, compound, two-ports, tubes,
  outlets, logic gates, K-maps, truth tables, timing diagrams, bit fields, DSP blocks, flowcharts
  and pictorial parts. The palette is built by introspecting schemdraw, so new schemdraw
  versions add their elements automatically.
* **Every element option**: the Properties panel is generated from each element's constructor
  signature, docstring and `defaults` (e.g. opamp `sign`/`leads`, BJT `circle`, IC pins,
  `arrowwidth`...), plus placement (`theta`, `flip`, `reverse`, `anchor`, `scale`, `length`,
  `shift`, `dot`/`idot`), any number of labels (`loc`, `ofst`, alignment, `rotate`, size,
  color, font, list labels like `+;$v$;-`) and style (`color`, `fill`, `gradient_fill`,
  `linewidth`, `linestyle`, `zorder`).
* **Annotations**: `CurrentLabel`, `CurrentLabelInline`, `VoltageLabelArc`, `ZLabel`
  (attached to a part), `LoopCurrent` (4 parts, ordered automatically), `Encircle`,
  `EncircleBox`.
* **Drawing settings**: themes, IEEE/IEC symbol style, unit, inches-per-unit, fonts, math
  font, line width/style, fill, background, margin, label offset.
* **Export**: through schemdraw's matplotlib backend (looks exactly like the canvas) or its SVG
  backend. Copy the image to the clipboard (PNG + SVG) to paste into Word or PowerPoint. Figures
  for a thesis or paper can share one print size and stay linked to their drawing (below).
* **Tabs**: open several drawings at once; each has its own undo history, properties and code
  panel and grid.

## Editing

| Keys | Action |
|---|---|
| Ctrl+N / Ctrl+O | new drawing / open drawings, each in its own tab |
| Ctrl+W, middle-click a tab | close the drawing |
| Ctrl+Tab / Ctrl+Shift+Tab | next / previous drawing (also Ctrl+PgDown / Ctrl+PgUp) |
| W / F3 | wire (Space flips the corner, Backspace removes a point, right-click finishes) |
| R C L D V I G O Q M T | resistor, capacitor, inductor, diode, V source, I source, ground, opamp, NPN, NMOS, text |
| F2 | search the palette |
| Ctrl+R / Ctrl+Shift+R | rotate CCW / CW (while placing or on the selection) |
| Ctrl+E / Ctrl+F | mirror left-right / flip up-down |
| Del, Ctrl+C/X/V/D, Ctrl+Z/Y | edit |
| arrows (Shift: ×4, Alt: ¼) | nudge the selection by one grid step |
| [ / ] | finer / coarser grid |
| hold Alt | snap to a quarter of the grid while dragging, placing or drawing wires |
| Ctrl+Shift+G | snap to grid on / off |
| wheel, middle-drag, F | zoom, pan, fit |

* **Grid**: the Grid box in the status bar takes a preset (1.5, 1, 0.5, 0.25, 0.125) or any
  typed value; `[` and `]` step through the presets. The grid is saved with the drawing (it is
  not part of undo), and new drawings start with the last grid you used. The finer steps halve
  rather than go decimal because schemdraw sizes come in halves, quarters and eighths (opamp
  inputs sit 0.625 from the output, FET gates 0.75 from source and drain): on a 0.1 grid those
  pins never line up.
* Parts snap to the grid, and a part's pins snap onto nearby pins and wire ends, both when placing
  and when moving, so parts can be chained directly the way schemdraw scripts do.
* schemdraw symbols are defined by anchors, not on a grid (a FET gate sits 1.37 from its
  drain-source line, an opamp output 2.17 from its inputs), so some pins fall between grid points.
  Wires snap to pins, and a dragged part or wire point also lines up with the x or y of a nearby
  pin, shown by a dashed purple guide. While drawing a wire the cursor locks to the previous
  point's x/y, so wires leaving an off-grid pin stay straight.
* Moving or rotating a part drags the ends of its wires along and keeps them orthogonal. Dragging a
  selected wire moves the segment sideways; dragging a corner handle moves the corner;
  Shift+drag moves the whole wire.
* **Connection check**: problems are marked on the sheet while you draw: loose wire ends (red ×),
  near misses where a wire end or pin stops just short of a pin or wire (orange rings), unconnected
  pins of two-terminal parts (red squares) and parts connected to nothing (dashed red box).
  Drawing → Check Connections lists them, shows each one on click, and *Close gaps* moves the parts
  or wire ends so they really touch (one undo step). A near miss looks connected in the export but
  is not one net.
* Selecting a wire highlights its whole net and lists the connected pins in the status bar.
* Lead length of two-terminal parts (resistors, diodes, capacitors...): select the part and drag
  the square handle at either end, or set Length / Start lead / End lead in Properties. The body
  stays in place; this becomes schemdraw's `.length()` and `.shift()`.
* Junction dots are added automatically where 3 or more connections meet. Click a dot and press
  Del (or double-click it) to remove it; it stays removed (saved in the file, left out of exports
  and code). The spot keeps a faint dashed ring on screen: double-click it to restore the dot, or
  use "Restore all" in the drawing settings.
* View → Show Anchor Names shows schemdraw's anchor names for the selection.
* **Math in labels**: `$R_1$`, `$V_{out}$`, `10k$\Omega$`. While the math has an error (a
  missing `}`, an unknown `\command`), the label field in Properties is red and its tooltip says
  why. The sheet and every export show such a label as plain text, and the export names the part,
  so one typo no longer stops a whole figure from exporting. The same check covers every other
  text a part draws (IC pin names, for example).

## Figures for documents

* **Print size** (File → Export Image, SVG): scales the figure so the drawing's font comes out at
  the size you choose, e.g. 7 pt. Export every figure with the same value and insert them without
  a width (Typst `image("fig.svg")`, LaTeX `\includegraphics{fig}`): fonts, line widths and symbols
  then match from figure to figure. Scaling each figure to its own width instead gives every
  figure a different font size.
* **Linked figure**: tick *Export this file again every time the drawing is saved* and the figure
  is kept up to date by Ctrl+S. The file name and options are stored in the drawing; *Save As*
  makes an unlinked copy, so a variant never overwrites the original's figure.
  `python run.py export my.schem` updates a linked figure from the command line.
## Files

`.schem` files are JSON (document settings, components, wires). Examples are in
`schemstudio/examples` (File → Open Example).

* **Safe saving**: a drawing, and an exported figure, is written next to the old file under a
  temporary name and then takes its place in one step. A crash, a full disk or a failed export
  never leaves half a file; the previous version stays as it was. Symbolic links and file
  permissions are kept.
* **Autosave**: every minute, each drawing with unsaved changes is copied to
  `~/.schemstudio/autosave/`. The copies are deleted when you save or close normally. After a
  crash or a power cut, the next start lists what was autosaved and offers to open it again;
  a recovered drawing still has to be saved (Ctrl+S writes it to its own file).
* If another program changes an open `.schem` file, SchemStudio reloads it (keeping zoom and
  position), or asks first when you have unsaved changes.

## Layout

| Module | Role |
|---|---|
| `catalog.py` | introspects schemdraw: element list, categories, editable parameters |
| `model.py` | document data model, JSON, undo history (no Qt, no schemdraw) |
| `build.py` | model → schemdraw "recipes" that are both executed (canvas, export) and printed as Python code; junctions; export |
| `qtfigure.py` | a schemdraw Figure backend that records Qt paths, with matplotlib's text engine for `$math$` |
| `render.py` | cached per-component building for the canvas, thumbnails |
| `editor.py` | editing operations (add, move with wire rubber-banding, rotate, copy/paste, undo, files) |
| `fileio.py`, `autosave.py` | replacing files in one step; autosave copies and crash recovery |
| `connect.py` | nets (which pins and wires touch), connection problems and gap fixes |
| `geom.py` | wire geometry, snap and alignment lookups |
| `canvas.py` | the interactive QGraphicsView |
| `panels.py` | palette, properties inspector, code view |
| `dialogs.py`, `app.py` | export dialog, help, main window with one tab per drawing |

## Tests

```
python -m unittest
```

They run without a display (Qt's offscreen platform) and keep their settings and autosave
copies in a temporary folder, so your own settings are never touched.

## If something goes wrong

The GUI has no console. Python errors are shown in the status bar and appended to
`~/.schemstudio/error.log` (`%USERPROFILE%\.schemstudio\error.log` on Windows). A hard crash
writes a stack trace to `crash.log` in the same folder.

## Known schemdraw quirks

schemdraw applies `TimingDiagram` clip boxes in drawing coordinates, so a timing diagram not at
the origin loses its waveforms. SchemStudio corrects this in the canvas and its exports. The
generated Python script contains a note about it, because plain schemdraw still has the problem.

When ziamath is installed, schemdraw measures every text with it, whatever the export format, and
ziamath fails on an `&` outside math (`S&H`, `R&D`). SchemStudio measures such texts another way,
and in schemdraw's own SVG output writes the `&` so that it draws correctly.
