"""Layout problem codes that fail a build. layout.py prints them, and tools.py check, render.sh (before Chrome) and
qc.py (on the delivered cut) stop on them. One list, every user.
    python3 layout_codes.py research/layout.txt    prints the must-fix lines of a layout.py report; exit 1 if any
"""
import sys

HARD = ('off_canvas', 'text_overlap', 'line_on_text', 'ring_cuts_text', 'label_spills', 'never_shown', 'under_face', 'under_captions',
        'under_ui', 'empty_board', 'zoom_cut', 'zoom_under_face')


def hard_lines(lines):
    """The must-fix findings of a layout.py report. A finding line is '<sid> <scene fn> <code> <message>' (the
    summary line and anything else are skipped)."""
    out = []
    for line in lines:
        parts = line.split(None, 3)
        if len(parts) >= 3 and parts[2] in HARD:
            out.append(line.rstrip('\n'))
    return out


if __name__ == '__main__':
    try:
        found = hard_lines(open(sys.argv[1]) if len(sys.argv) > 1 else sys.stdin)
    except OSError as e:
        found = ['cannot read the layout report: %s' % e]
    print('\n'.join(found)) if found else None
    sys.exit(1 if found else 0)
