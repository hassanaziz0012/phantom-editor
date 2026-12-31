"""Did the AAC encode damage the sound? Compares an encoded file with the uncompressed mix it was made from, frame by
frame (1024 samples, an AAC frame). ffmpeg's encoder once blew single frames up into pops (render-issues A12): after the
limiter, too short for a loudness check, and mostly too quiet for the true-peak one. Used by qc.py (the B-roll cut) and
by the repo's qc/ (`final.encoded_sound`). Standard library and ffmpeg only, like the rest of the kit."""
import os
import re
import subprocess
import tempfile

FRAME, RATE = 1024, 48000
ERR_DB = -37.0      # a damaged frame differs from its source by more than this (healthy: at most -42; damaged: -33 to -13)
REL_DB = -20.0      # ... and by more than this against the source's own level there
APART_DB = -45.0    # median difference above this: not the same sound (another cut, or shifted), nothing to compare


def _levels(path):
    return [-200.0 if v in ('-inf', 'nan') else float(v) for v in re.findall(r'RMS_level=(\S+)', open(path).read())]


def damaged(video, source):
    """Times (s) of the damaged frames of ``video`` against ``source``; None when the two aren't the same sound."""
    with tempfile.TemporaryDirectory() as d:
        diff, src = os.path.join(d, 'diff.txt'), os.path.join(d, 'src.txt')
        one = 'pan=mono|c0=c0,aresample=%d,aformat=sample_fmts=fltp' % RATE
        tell = ('asetnsamples=n=%d:p=0,astats=metadata=1:reset=1:measure_perchannel=none:measure_overall=RMS_level,'
                'ametadata=print:key=lavfi.astats.Overall.RMS_level:file=%%s' % FRAME)
        graph = ('[0:a]%s[v];[1:a]%s,asplit[s][s2];[s]pan=mono|c0=-1*c0[inv];'
                 '[v][inv]amix=inputs=2:normalize=0:duration=shortest,%s[o1];'
                 '[s2]%s[o2]' % (one, one, tell % 'diff.txt', tell % 'src.txt'))
        r = subprocess.run(['ffmpeg', '-v', 'error', '-nostdin', '-vn', '-i', os.path.abspath(video), '-i', os.path.abspath(source),
                            '-filter_complex', graph, '-map', '[o1]', '-f', 'null', '-', '-map', '[o2]', '-f', 'null', '-'],
                           cwd=d, capture_output=True, text=True)
        if r.returncode:
            raise RuntimeError('comparing the sound failed: ' + r.stderr[-300:])
        e, s = _levels(diff), _levels(src)
    n = min(len(e), len(s))
    if not n or sorted(e[:n])[n // 2] > APART_DB:
        return None
    return [round(i * FRAME / RATE, 2) for i in range(n) if e[i] > ERR_DB and e[i] > s[i] + REL_DB]


def mix_of(cut):
    """The uncompressed mix assemble.py keeps next to a cut: renders/broll.mp4 -> renders/broll.mix.flac."""
    return os.path.splitext(cut)[0] + '.mix.flac'
