"""Steps 2 and 4: cut a single pre-composed recording (e.g. OBS).

The speech step extracts only the speech audio, so the audio step can clean it before any video
is encoded. The encode step then encodes the video straight from the source through the
same speech-interval timeline, muxing in the processed audio (and BGM) in one
pass. No trimmed intermediate video is ever written.

Both steps cut with the same select expression over a 1/30 s grid: intervals
are snapped to video frames and the audio is chunked into frame-sized blocks,
so each speech interval keeps exactly the same length in both streams and the
cuts cannot drift apart. (The concat demuxer was tried here and dropped: its
inpoint seeks land on the previous keyframe, which on OBS's 4 s GOP leaked the
lead-in into the output and shifted every cut.)

Ranges listed in the project's cuts.txt (bad takes) are removed from the speech
intervals before snapping, so they are cut by this same encode.

With --relight, the encode step on Colab splits into decode -> face relight -> encode on
the VM (see colab.py and remote/relight.py); the cut, audio mix, BGM and inline
QC are the same.
"""

import hashlib
import subprocess
from pathlib import Path

from video_editing.utils import VideoQCCollector, print_info, print_warning, run_ffmpeg_with_progress
from video_editing.trim_silences import drop_speech_islands, get_silence_trim_expressions, get_speech_intervals

from projects.pipeline.colab import ColabUnavailable, RelightFailed
from projects.pipeline.common import PipelineError, is_valid_file, part_path, promote, remove_quietly, require_output
from projects.pipeline.context import TARGET_SIZE, PipelineContext
from projects.pipeline.cuts import subtract_cuts
from projects.pipeline.ffmpeg import AAC_ARGS, KEYFRAME_INTERVAL, X264_ARGS, ffmpeg_cmd, resolve_bgm_path
from projects.pipeline.state import file_fingerprint
from projects.pipeline.summary import VideoFlag
from shared.audio_filters import MONO_TO_STEREO, TRUE_PEAK_LIMITER
from shared.jsonio import read_json
from shared.hwenc import (
    VAAPI_UPLOAD, gpu_frames_input_args, gpu_frames_ok, vaapi_input_args, vaapi_ok, vaapi_video_args,
)

FPS = 30
AUDIO_RATE = 48000
SAMPLES_PER_FRAME = AUDIO_RATE // FPS
# Leads final.mp4's comment tag: "phantom-encode/relit=0|1/video=<codec>/bgm=0|1" (read by qc/checks.py).
# No spaces or shell characters: on Colab the argv goes through `colab ssh`.
ENCODE_STAMP = "phantom-encode"

# Black-frame QC branch split off the encode's filtergraph. 320px wide is
# plenty for blackdetect's luminance math and costs almost nothing.
# Freeze detection is deliberately absent: this branch sees the encoder's
# *input*, where static screen recordings look frozen. Real encoder stalls are
# caught on the finished file by the verify step.
BLACKDETECT = "blackdetect=d=0.1:pic_th=0.98:pix_th=0.10"
INLINE_QC_FILTER = f"scale=320:-2:flags=fast_bilinear,{BLACKDETECT}"
# The same on frames that live on the iGPU: shrunk there, so only the small ones are downloaded.
GPU_QC_FILTER = f"scale_vaapi=w=320:h=-2,hwdownload,format=nv12,{BLACKDETECT}"

# h264_vaapi's constant QP for final.mp4. On a real recording, against a lossless encode
# of the same cut: x264 veryfast CRF 20 scored VMAF 92.0 / SSIM 0.9916, qp 22 scored
# 93.8 / 0.9923 at 1.5x the file size (qp 23 fell just under x264's SSIM).
VAAPI_QP = 22

# The face relight is tuned for (and only tested on) 1080p frames.
RELIGHT_SIZE = TARGET_SIZE
# The relight works in BT.709 limited range; tag both its raw frames and the output so.
BT709_TAGS = ["-color_range", "tv", "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709"]


def bgm_audio_filter(volume: float, voice: str, music: str, out: str) -> str:
    """Filtergraph mixing the processed voice (input label ``voice``) with looped BGM (``music``) at ``volume`` %.

    The voice keeps its level: normalize=0 (amix's default halved it, render-issues A6), on both channels at
    unity (a plain upmix is -3 dB per side), and a true-peak limiter with no make-up gain or delay guards the sum
    (shared/audio_filters.py). Both go stereo so the mono voice doesn't collapse the music's stereo image.
    """
    return (f"[{voice}]aresample={AUDIO_RATE},{MONO_TO_STEREO}[main_a];"
            f"[{music}]aresample={AUDIO_RATE},volume={volume}/100,aformat=channel_layouts=stereo[music];"
            "[main_a][music]amix=inputs=2:duration=first:dropout_transition=0:normalize=0,"
            f"{TRUE_PEAK_LIMITER}[{out}]")


def _detect_speech(ctx: PipelineContext) -> list[tuple[float, float]]:
    """Silero VAD speech intervals minus the manual cuts and stray blips, snapped to the 1/30 s video frame grid.

    Islands are dropped after the cuts are subtracted: a cut can also leave a stray sliver behind.
    """
    kept, dropped = drop_speech_islands(subtract_cuts(get_speech_intervals(ctx.main_video), ctx.cuts))
    for start, end in dropped:
        print_warning(f"Dropped a {end - start:.2f}s isolated VAD blip at {start:.2f}s (not speech; it would be a jump cut).")
    snapped = []
    for start, end in kept:
        first, last = round(start * FPS), round(end * FPS)
        if last > first:
            snapped.append((first / FPS, last / FPS))
    if ctx.cuts and not snapped:
        raise PipelineError(f"{ctx.cuts_file.name} removes all of the speech")
    return snapped


def _speech_duration(intervals: list[tuple[float, float]]) -> float:
    return get_silence_trim_expressions(intervals)[2]


def _select_expr(intervals: list[tuple[float, float]]) -> str:
    """Select expression keeping the grid frames inside ``intervals``.

    Bounds sit half a frame early, so a frame starting exactly on an interval
    edge is never ambiguous: frames ``start*FPS`` up to ``end*FPS - 1`` pass.
    """
    half = 0.5 / FPS
    return get_silence_trim_expressions([(s - half, e - half) for s, e in intervals])[0]


def _cuts_hash(cuts: list[tuple[float, float]]) -> str:
    """Hash of the merged cut ranges; no cuts.txt hashes the same as an empty one."""
    return hashlib.sha1(repr([(round(s, 3), round(e, 3)) for s, e in cuts]).encode()).hexdigest()


def _legacy_cuts_hash_file(ctx: PipelineContext) -> Path:
    """Where runs from before .pipeline-state.json recorded the cuts raw-audio.wav was made with."""
    return ctx.outputs.raw_audio.with_name(f"{ctx.outputs.raw_audio.stem}.cuts-hash")


def _run_ffmpeg(cmd: list[str], duration: float, description: str, **kwargs) -> None:
    """run_ffmpeg_with_progress, with a failure raised as PipelineError (so the run reports it)."""
    try:
        run_ffmpeg_with_progress(cmd, duration, description, raise_on_error=True, **kwargs)
    except subprocess.CalledProcessError as e:
        raise PipelineError(f"ffmpeg ({description}) exited with code {e.returncode}", e.returncode) from e


# ----- what each step is made from (see state.py) -----

def raw_inputs(ctx: PipelineContext) -> dict:
    return {"raw": file_fingerprint(ctx.main_video)}


def speech_inputs(ctx: PipelineContext) -> dict:
    return {**raw_inputs(ctx), "cuts": _cuts_hash(ctx.cuts)}


def encode_inputs(ctx: PipelineContext) -> dict:
    bgm = resolve_bgm_path(ctx.args.bgm) if ctx.args.bgm else None
    return {
        **speech_inputs(ctx),
        "bgm": file_fingerprint(bgm),
        "volume": ctx.args.volume if bgm is not None else None,
        "encoder": ctx.args.encoder,
        "relight": bool(ctx.args.relight),
    }


def speech_legacy_complete(ctx: PipelineContext) -> bool:
    """Before .pipeline-state.json, a finished speech step wrote the cuts hash after raw-audio.wav.

    Adopt raw-audio.wav only with that hash, for the current cuts, and no older than the
    file (a later, interrupted rewrite of raw-audio.wav would be newer than its hash).
    """
    hash_file = _legacy_cuts_hash_file(ctx)
    try:
        return (hash_file.read_text().strip() == _cuts_hash(ctx.cuts)
                and ctx.outputs.raw_audio.stat().st_mtime <= hash_file.stat().st_mtime)
    except OSError:
        return False


def _saved_speech_intervals(ctx: PipelineContext) -> list[tuple[float, float]] | None:
    """The speech intervals the speech step recorded, if they belong to the current raw video and cuts."""
    record = ctx.state.get("speech") or {}
    intervals = record.get("speech_intervals")
    if record.get("inputs") != speech_inputs(ctx) or not isinstance(intervals, list):
        return None
    try:
        return [(float(start), float(end)) for start, end in intervals]
    except (TypeError, ValueError):
        return None


def extract_speech(ctx: PipelineContext) -> None:
    """The speech step: detect speech with Silero VAD and extract just that audio (no video decode)."""
    print_info("Analyzing audio for speech intervals with Silero VAD...")
    intervals = _detect_speech(ctx)
    ctx.speech_intervals = intervals
    print_info(f"Detected {len(intervals)} speech intervals.")
    if ctx.cuts:
        print_info(f"Removed {len(ctx.cuts)} manual cut(s) from {ctx.cuts_file.name}.")
    if not intervals:
        print_warning("No speech detected. Extracting the full audio track.")

    duration = _speech_duration(intervals)
    output = ctx.outputs.raw_audio
    output.parent.mkdir(parents=True, exist_ok=True)
    # Written under a .part name and renamed once complete: a raw-audio.wav cut short
    # by Ctrl-C or a crash must never be taken for a finished one.
    partial = part_path(output)

    # async fills any timestamp gaps first, so the frame-sized chunks stay on
    # the same 1/30 s grid that the encode step cuts the video on.
    audio_filter = f"aresample={AUDIO_RATE}:async=1:first_pts=0"
    if intervals:
        audio_filter += (
            f",asetnsamples=n={SAMPLES_PER_FRAME}:p=0"
            f",aselect='{_select_expr(intervals)}',asetpts=N/SR/TB"
        )
    cmd = [
        *ffmpeg_cmd(), "-i", str(ctx.main_video),
        "-vn", "-map", "0:a:0", "-af", audio_filter,
        "-c:a", "pcm_s16le", "-ar", str(AUDIO_RATE), "-ac", "1",
    ]
    if duration > 0:
        cmd += ["-t", f"{duration:.3f}"]
    cmd.append(str(partial))

    try:
        _run_ffmpeg(cmd, duration, "Speech Audio Extraction")
        promote(partial, output)
    finally:
        remove_quietly(partial)
    # .pipeline-state.json replaces it; a stale one must not vouch for this file later.
    remove_quietly(_legacy_cuts_hash_file(ctx))
    ctx.step_data["speech"] = {"speech_intervals": [list(interval) for interval in intervals]}
    if ctx.colab is not None:
        ctx.colab.provide_intervals(intervals)


def speech_joins(ctx: PipelineContext) -> list[float]:
    """Where the cut video joins one speech interval to the next (times in final.mp4): natural pauses."""
    intervals = ctx.speech_intervals if ctx.speech_intervals is not None else _saved_speech_intervals(ctx)
    joins, t = [], 0.0
    for start, end in (intervals or [])[:-1]:
        t += end - start
        joins.append(t)
    return joins


def speech_skipped(ctx: PipelineContext) -> None:
    """The speech step is up to date: its recorded intervals can start the (precut) Colab upload right away."""
    if ctx.colab is not None:
        ctx.colab.provide_intervals(_saved_speech_intervals(ctx))


def _drop_stale_face_copy(ctx: PipelineContext) -> None:
    """Delete final-face.mp4 once final.mp4 has been re-encoded.

    The excalidraw-broll skill replaces final.mp4 with its B-roll cut and keeps
    the face-only original as final-face.mp4. A fresh encode makes final.mp4
    face-only again, so that copy belongs to a cut that no longer exists and
    would otherwise be used as the face source of the next B-roll build.
    """
    face_copy = ctx.outputs.final.with_name("final-face.mp4")
    if face_copy.is_file():
        face_copy.unlink()
        print_info(f"Removed {face_copy.name}: it was the face-only copy of the previous {ctx.outputs.final.name}.")
    # The same for a clip put in with `phantom edit insert-clip`: the fresh encode doesn't have it.
    clips = ctx.video_dir / "clips.json"
    if clips.is_file():
        names = ", ".join(c.get("file", "?") for c in (read_json(clips, default=None) or {}).get("clips", []))
        for old in (clips, ctx.video_dir / "final-before-clip.mp4"):
            old.unlink(missing_ok=True)
        print_warning(f"This new {ctx.outputs.final.name} no longer has the inserted clip ({names}): run `phantom edit insert-clip` again.")


def _encode_on_colab(ctx: PipelineContext, build_cmd, relight_cmds, bgm_file: Path | None, duration: float,
                     description: str) -> VideoQCCollector | None:
    """Run the encode on the Colab T4. Returns its QC collector, or None to encode locally.

    Under --relight an unusable Colab raises PipelineError instead: a local encode can't relight.

    With ``relight_cmds`` it first tries the face relight; if that fails it retries
    as a plain Colab encode, with a fresh QC collector so no partial flags leak in.
    """
    if ctx.colab is None:
        return None
    extra_inputs = [ctx.outputs.processed_audio] + ([bgm_file] if bgm_file is not None else [])
    try:
        if relight_cmds is not None:
            qc = VideoQCCollector()
            try:
                ctx.colab.encode(build_cmd, extra_inputs, ctx.outputs.final, duration, description, qc.handle_line,
                                 relight_cmds=relight_cmds)
                ctx.summary.encoder = ctx.colab.label
                return qc
            except RelightFailed as e:
                print_warning(f"Face relight failed ({e}); encoding on Colab without it.")
        qc = VideoQCCollector()
        ctx.colab.encode(build_cmd, extra_inputs, ctx.outputs.final, duration, description, qc.handle_line)
    except ColabUnavailable as e:
        ctx.colab.stop()
        if relight_cmds is not None:
            # --relight only runs on the T4; a silent local encode would drop it.
            raise PipelineError(f"Colab encode failed ({e}), so the face relight can't run. Re-run to try "
                                "Colab again, or drop --relight to accept a local x264 encode.") from e
        print_warning(f"Colab encode unavailable ({e}); encoding locally instead.")
        return None
    ctx.summary.encoder = ctx.colab.label
    return qc


def encode_final(ctx: PipelineContext) -> None:
    """The encode step: encode the trimmed video and mux the processed audio (+ BGM) in one pass."""
    if not is_valid_file(ctx.outputs.processed_audio):
        raise PipelineError(f"processed audio missing at '{ctx.outputs.processed_audio}'")
    bgm_file = resolve_bgm_path(ctx.args.bgm) if ctx.args.bgm else None

    intervals = ctx.speech_intervals
    if intervals is None:
        # The speech step was skipped on this run: reuse the intervals it recorded.
        intervals = _saved_speech_intervals(ctx)
    if intervals is None:
        print_info("Re-running Silero VAD to rebuild the speech timeline...")
        intervals = _detect_speech(ctx)
    duration = _speech_duration(intervals)

    info = ctx.video_info
    out_size = ctx.output_size

    def make_video_filter(kept: list[tuple[float, float]], on_gpu: bool = False) -> str:
        # fps first puts the frames on the grid the select expression assumes.
        vf = f"fps={FPS}"
        if kept:
            vf += f",select='{_select_expr(kept)}'"
        vf += f",setpts=N/{FPS}/TB"
        if ctx.needs_downscale:
            vf += (f",scale_vaapi=w={out_size[0]}:h={out_size[1]}:mode=hq" if on_gpu
                   else f",scale={out_size[0]}:{out_size[1]}:flags=bicubic")
        return vf

    video_filter = make_video_filter(intervals)
    if ctx.needs_downscale:
        # Only ever down: build_context refused anything that isn't 16:9.
        print_warning(f"Video resolution {info.width}x{info.height} exceeds 1080p; downscaling to "
                      f"{out_size[0]}x{out_size[1]}.")

    if bgm_file is not None:
        # Loop the BGM for the whole video; amix duration=first stops it at the
        # end of the speech (normalize=0 keeps the voice at its level; the limiter
        # guards the sum). Both tracks go stereo first so the mono voice
        # does not collapse the music's stereo image; the voice at unity on both
        # sides, as a player plays the mono no-BGM final (shared/audio_filters.py).
        audio_filter = ";" + bgm_audio_filter(ctx.args.volume, "1:a", "2:a", "out_a")
        audio_map = "[out_a]"
        channels = "2"
    else:
        # The processed voice is mono; upmixing it to identical stereo channels
        # made the AAC encode ~3.4x slower for no audible difference.
        audio_map = "1:a:0"
        channels = "1"
        audio_filter = ""

    def build_cmd(paths: dict[Path, str], output: str, video_args: list[str], main_input_args: list[str],
                  video_input: list[str] | None = None, vf: str = video_filter, hw_upload: bool = False,
                  qc_filter: str = INLINE_QC_FILTER) -> list[str]:
        """The encode's ffmpeg argv, with each local input mapped through ``paths``.

        ``video_input`` replaces the source video input (the relight feeds raw frames on
        stdin, already cut, so it passes ``vf="null"``). ``hw_upload`` uploads the
        encoder's frames to the GPU as the very last filter (for h264_vaapi), after
        the cut has fixed every frame's timestamp.
        """
        # [v_enc] feeds the encoder; [v_qc] runs blackdetect on the same decoded
        # frames, so black-frame QC needs no separate pass over the output.
        enc_branch = f"[v_pre][v_qc];[v_pre]{VAAPI_UPLOAD}[v_enc]" if hw_upload else "[v_enc][v_qc]"
        filter_complex = f"[0:v]{vf},split=2{enc_branch};[v_qc]{qc_filter}[v_qc_out]{audio_filter}"
        # What this encode really does, stamped into final.mp4 so QC can compare it with what was asked for
        # (--relight once fell back to a plain encode while the log still said relight was on: render-issues E2).
        # Only the relight passes its own video_input (raw relit frames on stdin).
        codec = video_args[video_args.index("-c:v") + 1] if "-c:v" in video_args else "?"
        stamp = f"{ENCODE_STAMP}/relit={int(video_input is not None)}/video={codec}/bgm={int(bgm_file is not None)}"
        if video_input is None:
            video_input = ["-i", paths[ctx.main_video]]
        input_args = [*main_input_args, *video_input, "-i", paths[ctx.outputs.processed_audio]]
        if bgm_file is not None:
            input_args += ["-stream_loop", "-1", "-i", paths[bgm_file]]
        # blackdetect reports at info level, so this encode can't use -loglevel error.
        cmd = [
            *ffmpeg_cmd("info"), *input_args,
            "-filter_complex", filter_complex,
            "-map", "[v_enc]", "-map", audio_map,
            "-fps_mode", "cfr", *video_args, *AAC_ARGS, "-ac", channels,
        ]
        if duration > 0:
            cmd += ["-t", f"{duration:.3f}"]
        return cmd + ["-metadata", f"comment={stamp}", "-movflags", "+faststart", output,
                      "-map", "[v_qc_out]", "-f", "null", "-"]

    def relight_cmds(paths: dict[Path, str], output: str, video_args: list[str], vf: str = video_filter):
        """Remote decode (cut timeline -> raw NV12 on stdout) and encode (raw NV12 on stdin) argvs."""
        w, h = out_size
        decode = [
            "ffmpeg", "-hide_banner", "-nostdin", "-loglevel", "error", "-hwaccel", "cuda",
            "-i", paths[ctx.main_video], "-map", "0:v:0", "-vf", vf, "-fps_mode", "passthrough",
        ]
        if duration > 0:
            decode += ["-t", f"{duration:.3f}"]
        decode += ["-f", "rawvideo", "-pix_fmt", "nv12", "-"]
        raw_in = ["-f", "rawvideo", "-pix_fmt", "nv12", "-video_size", f"{w}x{h}", "-framerate", str(FPS),
                  *BT709_TAGS, "-i", "-"]
        encode = build_cmd(paths, output, [*video_args, *BT709_TAGS], [], video_input=raw_in, vf="null")
        return decode, encode, round(duration * FPS), f"{w}x{h}"

    use_relight = bool(getattr(ctx.args, "relight", False))
    if use_relight and out_size != RELIGHT_SIZE:
        print_warning(f"Face relight supports 1920x1080 output only (this is {out_size[0]}x{out_size[1]}); "
                      "encoding without it.")
        use_relight = False

    description = "Final Encode & Multiplex"
    if ctx.colab is not None:
        ctx.colab.provide_intervals(intervals)   # no-op if the speech step already did

        def colab_vf() -> str:
            # The VM holds only the speech spans when the upload was precut; cut on their timeline.
            precut = ctx.colab.precut
            if precut is None:
                return video_filter
            try:
                return make_video_filter(precut.remap(intervals))
            except ValueError as e:  # the upload was cut for other intervals: encode locally instead
                raise ColabUnavailable(f"the uploaded precut doesn't cover this cut ({e})") from e

        def colab_build_cmd(paths, output, video_args, main_input_args):
            return build_cmd(paths, output, video_args, main_input_args, vf=colab_vf())

        def colab_relight_cmds(paths, output, video_args):
            return relight_cmds(paths, output, video_args, vf=colab_vf())
    else:
        colab_build_cmd, colab_relight_cmds = build_cmd, relight_cmds
    qc = _encode_on_colab(ctx, colab_build_cmd, colab_relight_cmds if use_relight else None, bgm_file, duration,
                          description)
    if qc is None:
        local_paths = {p: str(p) for p in (ctx.main_video, ctx.outputs.processed_audio, bgm_file) if p is not None}
        use_vaapi = ctx.args.encoder != "local" and vaapi_ok()
        # Encoded beside final.mp4 and renamed when ffmpeg exits cleanly: a crash or power loss never leaves a
        # truncated final.mp4 that a later run (or the uploader) could take for a finished one (render-issues A3/A10).
        partial = part_path(ctx.outputs.final)
        remove_quietly(partial)
        cmds = []   # best first; the next one runs if ffmpeg fails
        if use_vaapi:
            gpu_args = vaapi_video_args(VAAPI_QP, KEYFRAME_INTERVAL)
            if gpu_frames_ok(str(ctx.main_video)):
                cmds.append(build_cmd(local_paths, str(partial), gpu_args, gpu_frames_input_args(),
                                      vf=make_video_filter(intervals, on_gpu=True), qc_filter=GPU_QC_FILTER))
            cmds.append(build_cmd(local_paths, str(partial), gpu_args, vaapi_input_args(), hw_upload=True))
        else:
            if ctx.args.encoder == "vaapi":
                print_warning("The iGPU (VAAPI) encoder is unavailable; encoding with x264 instead.")
            cmds.append(build_cmd(local_paths, str(partial), X264_ARGS, []))
        if use_relight:
            print_warning("Face relight needs the Colab T4; this local encode is not relit.")
        for i, cmd in enumerate(cmds):
            qc = VideoQCCollector()
            print(f"Executing: {' '.join(cmd)}")
            try:
                _run_ffmpeg(cmd, duration, description, stderr_line_callback=qc.handle_line)
                break
            except PipelineError as e:
                if i + 1 == len(cmds):
                    raise
                print_warning(f"{e}; decoding on the CPU instead.")
        promote(partial, ctx.outputs.final)
        ctx.summary.encoder = f"local iGPU (h264_vaapi qp {VAAPI_QP})" if use_vaapi else "local (libx264)"
    qc.finalize(duration)
    require_output(ctx.outputs.final)
    _drop_stale_face_copy(ctx)

    ctx.summary.video_flags = [VideoFlag.from_json(g["type"], g) for g in qc.glitches]
    ctx.summary.inline_video_qc = True
    if bgm_file is not None:
        print_info(f"Mixed in BGM: {bgm_file.name}")
