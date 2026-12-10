"""ffmpeg audio filter snippets shared by every mix (pipeline BGM, add-bgm, Shorts, B-roll assemble).

Each one exists because the obvious spelling has a measured defect (see docs/render-issues.md A6-A8):

* ``alimiter`` defaults to ``level=1``, an auto make-up gain of 1/limit (+0.45 dB at limit 0.95) on the
  whole mix, and to ``latency=0``, which delays the audio by its 5 ms look-ahead (and drops the last 5 ms).
  It also limits sample peaks at the working rate, so inter-sample (true) peaks still pass 0 dBFS.
* ``aformat=channel_layouts=stereo`` upmixes mono at -3 dB per channel, so a mono voice mixed with stereo
  music played 3 dB quieter than the same voice in a mono (no-music) file.
"""

# Brick-wall limiter on true peaks: 4x oversampled, no make-up gain, delay compensated. Ceiling -1.5 dBFS,
# the same as process_audio.sh's fast loudness, so the AAC encode stays under -1 dBTP.
TRUE_PEAK_LIMITER = "aresample=192000,alimiter=limit=0.84:level=false:latency=1,aresample=48000"

# A mono signal on both channels at unity gain (what a player does with a mono file).
MONO_TO_STEREO = "aformat=channel_layouts=mono,pan=stereo|c0=c0|c1=c0"
