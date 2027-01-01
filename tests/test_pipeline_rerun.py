"""phantom projects process, run again: what is redone, when it refuses, and that only one runs at a time (projects/pipeline)."""

from __future__ import annotations

import json
import subprocess
import sys
import threading
from dataclasses import replace
from types import SimpleNamespace

import pytest

from projects.pipeline import cli, colab, precut
from projects.pipeline.common import PipelineError, only_edit
from projects.pipeline.runner import PipelineRunner, plan_steps
from projects.pipeline.steps import build_steps, step_index
from tests.conftest import ffmpeg
from video_editing.utils import get_video_info


@pytest.fixture
def folder(tmp_path):
    ffmpeg("-f", "lavfi", "-i", "color=s=320x180:r=30:d=1", "-c:v", "libx264", str(tmp_path / "raw.mp4"))
    return tmp_path


def context(folder, *options):
    with pytest.MonkeyPatch.context() as m:
        m.setattr(sys, "argv", ["process", str(folder / "raw.mp4"), "-y", *options])
        return cli.build_context(cli.parse_cli_args())


def edit(folder, *options, stop_at=None) -> list[str]:
    """Run the real step list with steps that only write their files. Returns the ones that ran."""
    ctx, ran = context(folder, *options), []
    made = {"speech": "raw-audio.wav", "audio": "processed-audio.wav", "metadata": "metadata.json", "encode": "final.mp4"}

    def work(key):
        def run(ctx):
            ran.append(key)
            if key == stop_at:
                raise PipelineError("stopped")
            if key == "encode":
                (folder / "final.mp4").write_bytes((folder / "raw.mp4").read_bytes())
                (folder / "clips.json").unlink(missing_ok=True)
            elif key == "metadata":
                (folder / "metadata.json").write_text("{}")
            elif key in made:
                (folder / made[key]).write_text("fresh")
        return run
    steps = [replace(s, run=work(s.key), on_skip=None) for s in build_steps(ctx)]
    try:
        PipelineRunner(steps, ctx).run()
    except PipelineError:
        assert stop_at
    return [s.key for s in steps if s.key in ran and s.key in made]


def planned(folder, *options) -> list[str]:
    ctx = context(folder, *options)
    steps = build_steps(ctx)
    plan = plan_steps(steps, ctx)
    return [s.key for s in steps if not plan[s.index].skip and s.key in ("speech", "audio", "metadata", "encode")]


def test_a_finished_edit_has_nothing_to_do(folder):
    assert edit(folder) == ["speech", "audio", "metadata", "encode"]
    assert edit(folder) == planned(folder) == []


@pytest.mark.parametrize("stop_at", ["speech", "audio", "encode"])
def test_after_a_failed_edit_everything_from_the_old_cut_is_redone(folder, stop_at):
    edit(folder)
    (folder / "cuts.txt").write_text("00:00.2-00:00.4\n")
    first = edit(folder, stop_at=stop_at)
    again = edit(folder)
    assert set(first) - {stop_at} | set(again) == {"speech", "audio", "metadata", "encode"}
    assert "encode" in again and ("metadata" in again or stop_at == "encode")


def test_the_raw_audio_may_be_cleaned_up(folder):
    edit(folder)
    (folder / "raw-audio.wav").unlink()
    assert edit(folder) == []
    (folder / "processed-audio.wav").unlink()
    assert edit(folder) == ["speech", "audio", "metadata", "encode"]


def insert_clip(folder):
    """What `phantom edit insert-clip` leaves."""
    (folder / "processed-audio.wav").write_text("fresh, and a clip")
    (folder / "clips.json").write_text(json.dumps({"clips": [{"file": "a.mp4", "at": 0.5, "duration": 1}], "audio_size": 17}))


def test_a_new_film_doesnt_get_the_sound_of_an_inserted_clip(folder):
    edit(folder, "--encoder", "vaapi")
    insert_clip(folder)
    assert edit(folder, "--encoder", "vaapi") == [], "the clip alone is no reason"
    assert planned(folder, "--encoder", "local") == ["audio", "metadata", "encode"]
    assert edit(folder, "--encoder", "local") == ["audio", "metadata", "encode"]
    assert (folder / "processed-audio.wav").read_text() == "fresh"
    insert_clip(folder)
    (folder / "raw-audio.wav").unlink()
    assert edit(folder, "--encoder", "vaapi") == ["speech", "audio", "metadata", "encode"]


def test_an_inserted_clip_and_a_stopped_edit(folder):
    edit(folder, "--encoder", "vaapi")
    insert_clip(folder)
    assert edit(folder, "--encoder", "local", stop_at="audio")[0] == "audio"
    assert edit(folder, "--encoder", "local") == ["audio", "metadata", "encode"]


# ── A finished video ─────────────────────────────────────────────────────────

def run_cli(folder, monkeypatch, *options):
    monkeypatch.setattr(sys, "argv", ["process", str(folder / "raw.mp4"), "-y", *options])
    cli.main()


@pytest.mark.parametrize("made, says", [
    (("final-face.mp4", "x"), "already has its B-roll"),
    (("metadata.json", '{"url": "https://youtu.be/abcdefghij1"}'), "already on YouTube"),
    (("metadata.json", '{"videoId": "abcdefghij1"}'), "already on YouTube"),
])
def test_a_finished_video_isnt_made_again(folder, monkeypatch, capsys, made, says):
    (folder / made[0]).write_text(made[1])
    (folder / "final.mp4").write_text("finished")
    before = {p.name: p.read_bytes() for p in folder.iterdir()}
    started = []
    monkeypatch.setattr(PipelineRunner, "run", lambda self: started.append(1))
    with pytest.raises(SystemExit) as stop:
        run_cli(folder, monkeypatch)
    out = capsys.readouterr()
    assert stop.value.code == 1 and says in out.out + out.err and not started
    assert {p.name: p.read_bytes() for p in folder.iterdir()} == before
    monkeypatch.setattr(cli, "finish_summary", lambda *a, **k: None)
    run_cli(folder, monkeypatch, "-f")
    assert started


def test_a_finished_video_with_nothing_to_encode(folder):
    edit(folder)
    (folder / "final-face.mp4").write_text("x")
    ctx = context(folder)
    steps = build_steps(ctx)
    cli.check_not_finished(ctx, plan_steps(steps, ctx)[step_index(steps, "encode")])


# ── One at a time ────────────────────────────────────────────────────────────

def test_a_second_edit_is_refused_until_the_first_is_gone(folder, monkeypatch, capsys):
    hold = ("import sys, time, pathlib\nfrom projects.pipeline.common import only_edit\n"
            "with only_edit(pathlib.Path(sys.argv[1])):\n    print('held', flush=True)\n    time.sleep(60)")
    other = subprocess.Popen([sys.executable, "-c", hold, str(folder)], stdout=subprocess.PIPE, text=True)
    try:
        assert other.stdout.readline() == "held\n"
        with pytest.raises(SystemExit):
            run_cli(folder, monkeypatch)
        out = capsys.readouterr()
        assert "already being edited" in out.out + out.err
        assert [p.name for p in folder.iterdir()] == ["raw.mp4"]
    finally:
        other.kill()
        other.wait()
    with only_edit(folder):
        pass


# ── Colab ────────────────────────────────────────────────────────────────────

def test_a_vm_that_is_still_starting_is_stopped(tmp_path, monkeypatch):
    calls, starting, go_on = [], threading.Event(), threading.Event()

    def fake(self, *args, **_):
        if args[0] == "new":
            starting.set()
            go_on.wait(10)
        calls.append(args[0])
        return ""
    monkeypatch.setattr(colab.ColabEncoder, "_colab", fake)
    monkeypatch.setattr(colab.ColabEncoder, "_ensure_ssh_key", staticmethod(lambda: None))
    monkeypatch.setattr(colab.shutil, "which", lambda _: "colab")
    vm = colab.ColabEncoder(tmp_path / "raw.mp4", project="p")
    vm.start()
    assert starting.wait(10)
    threading.Timer(0.3, go_on.set).start()
    vm.stop()
    vm._thread.join(10)
    assert calls == ["stop", "new", "stop"] and vm._error == "cancelled"


def test_precut_of_a_name_with_an_apostrophe(tmp_path):
    film = tmp_path / "it's raw.mp4"
    ffmpeg("-f", "lavfi", "-i", "testsrc2=s=160x90:r=30:d=10", "-c:v", "libx264", "-g", "30", "-bf", "0", str(film))
    cut = precut.build_precut(film, [(1.0, 2.0)], 30, tmp_path / "out.mp4")
    assert cut and get_video_info(cut.path).duration == pytest.approx(3, abs=0.1)
