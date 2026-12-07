import hashlib
import json
import subprocess
import sys
import time
from contextlib import contextmanager
from pathlib import Path

import pytest

from autokaraoke import steps
from autokaraoke.export.ass import AssStyle, project_style
from autokaraoke.project import PROJECT_FILE, Project
from autokaraoke.render import render
from test_video_render import ffmpeg, probe, source, tone_at


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


@pytest.fixture
def legacy_project(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    clip = source(tmp_path / "original.mp4", video_length=.4, audio_length=.4)
    created = steps.create_project(clip.name, tmp_path / "projects")
    data = created.to_dict()
    data.pop("source_file")
    data["render"] = {}
    (created.path / PROJECT_FILE).write_text(json.dumps(data), encoding="utf-8")
    return Project.load(created.path), clip


def test_unresolved_source_rejects_existing_outputs_before_ffmpeg(legacy_project, tmp_path, monkeypatch):
    project, clip = legacy_project
    previous = tmp_path / "previous.mkv"
    previous.write_bytes(b"previous output")
    originals = {path: digest(path) for path in (clip, previous)}
    assert project.local_source() is None

    def ffmpeg_must_not_start():
        pytest.fail("Output protection must run before checking or invoking FFmpeg")

    monkeypatch.setattr("autokaraoke.render.require_ffmpeg", ffmpeg_must_not_start)
    for target in originals:
        with pytest.raises(FileExistsError, match="Choose a new output file or reconnect"):
            render(project, target)
    # Choosing a secondary background does not identify the original source.
    with pytest.raises(FileExistsError, match="original source file"):
        render(project, previous, style=AssStyle(background_mode="video", background_video=str(clip)))
    assert {path: digest(path) for path in originals} == originals
    assert not list(tmp_path.glob(".render-*"))


def test_unresolved_source_can_render_to_a_new_file(legacy_project, tmp_path):
    project, clip = legacy_project
    before = digest(clip)
    output = render(project, tmp_path / "fresh.mkv", style=AssStyle(width=160, height=90))
    video = probe(output, "-select_streams", "v:0", "-show_streams")["streams"][0]
    assert video["codec_name"] == "h264" and video["r_frame_rate"] == "25/1"
    assert digest(clip) == before


def test_unresolved_source_does_not_replace_output_created_during_render(
    legacy_project, tmp_path, monkeypatch,
):
    from autokaraoke import render as renderer

    project, clip = legacy_project
    output = tmp_path / "fresh.mkv"
    before = digest(clip)
    real_render = renderer._render
    other_output = b"output from another process"

    def publish_other_output(*args):
        real_render(*args)
        output.write_bytes(other_output)

    monkeypatch.setattr(renderer, "_render", publish_other_output)
    with pytest.raises(FileExistsError, match="Choose a new output file"):
        render(project, output, style=AssStyle(width=160, height=90))
    assert output.read_bytes() == other_output and digest(clip) == before
    assert not list(tmp_path.glob(".render-*"))


@pytest.mark.parametrize("reference", ["legacy absolute", "explicit relink", "new project"])
def test_identified_original_protects_aliases_and_permits_normal_export(reference, legacy_project, tmp_path):
    project, clip = legacy_project
    if reference == "legacy absolute":
        project.source = str(clip)
    elif reference == "explicit relink":
        project.render.update(background_mode="original", original_video=str(clip))
    else:
        project = steps.create_project(str(clip), tmp_path / "new-projects")
    project.save()
    project = Project.load(project.path)
    st = project_style(project)
    st.width, st.height = 160, 90

    alias = tmp_path / "source-alias.mkv"
    alias.hardlink_to(clip)
    nested = tmp_path / "nested"
    nested.mkdir()
    targets = [clip, nested / ".." / clip.name, alias]
    upper = clip.with_name(clip.name.upper())
    if upper.is_file():  # case-insensitive Windows volumes
        targets.append(upper)
    before = digest(clip)
    for target in targets:
        with pytest.raises(ValueError, match="Cannot overwrite input or project resource"):
            render(project, target, style=st)

    output = tmp_path / "safe-to-replace.mkv"
    output.write_bytes(b"older export")
    render(project, output, style=st)
    assert probe(output, "-select_streams", "v:0", "-show_streams")["streams"][0]["codec_name"] == "h264"
    assert digest(clip) == before == digest(alias)


@pytest.fixture
def audio_sources(tmp_path):
    paths = [tmp_path / name for name in ("a.wav", "b.wav")]
    for path, frequency in zip(paths, (440, 880)):
        ffmpeg("-f", "lavfi", "-i", f"sine=frequency={frequency}:d=0.5", path)
    original = list(map(digest, paths))
    yield paths
    assert list(map(digest, paths)) == original


IMPORT_WORKER = """
import sys
import time
from pathlib import Path
from autokaraoke.steps import create_project

source, projects, title, ready, go = sys.argv[1:]

def log(message):
    if message == "Converting audio" and ready:
        Path(ready).touch()
        deadline = time.monotonic() + 20
        while not Path(go).exists():
            if time.monotonic() >= deadline:
                raise TimeoutError("Parent did not release the importer")
            time.sleep(.01)

try:
    create_project(source, Path(projects), title=title, log=log)
except FileExistsError as error:
    print(error)
    sys.exit(2)
"""


@contextmanager
def importer(source, projects, title, ready=None, go=None):
    args = [source, projects, title, ready or "", go or ""]
    with subprocess.Popen([sys.executable, "-B", "-c", IMPORT_WORKER, *map(str, args)],
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True) as proc:
        try:
            yield proc
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.communicate()


def wait_for_importer(proc, ready):
    deadline = time.monotonic() + 15
    while not ready.is_file():
        if proc.poll() is not None:
            pytest.fail(f"Importer exited before conversion: {proc.communicate()}")
        if time.monotonic() >= deadline:
            pytest.fail("Importer did not reach conversion")
        time.sleep(.01)


def assert_import_result(proc, status):
    stdout, stderr = proc.communicate(timeout=15)
    assert proc.returncode == status, (stdout, stderr)
    if status == 2:
        assert "Project already exists" in stdout


def test_same_name_imports_across_processes_never_overwrite(audio_sources, tmp_path):
    first, second = audio_sources
    projects = tmp_path / "projects"
    ready, go = tmp_path / "ready", tmp_path / "go"
    target = projects / "same"
    with importer(first, projects, "same", ready, go) as winner:
        wait_for_importer(winner, ready)
        with importer(second, projects, "same") as loser:
            assert winner.pid != loser.pid
            assert_import_result(loser, 2)
        assert target.is_dir() and not list(target.iterdir())
        go.touch()
        assert_import_result(winner, 0)

    project = Project.load(target)
    manifest, full = target / PROJECT_FILE, target / project.audio_full
    before = digest(manifest), digest(full)
    assert project.source == str(first) and project.local_source() == first
    assert tone_at(full, 0, .05) == pytest.approx(440, abs=5)
    with importer(second, projects, "same") as loser:
        assert_import_result(loser, 2)
    assert (digest(manifest), digest(full)) == before
    assert sorted(p.name for p in target.iterdir()) == [project.audio_full, PROJECT_FILE]


def test_different_names_import_concurrently(audio_sources, tmp_path):
    first, second = audio_sources
    projects = tmp_path / "projects"
    ready_a, ready_b, go = (tmp_path / name for name in ("ready-a", "ready-b", "go"))
    with importer(first, projects, "first", ready_a, go) as a, importer(second, projects, "second", ready_b, go) as b:
        wait_for_importer(a, ready_a)
        wait_for_importer(b, ready_b)
        go.touch()
        assert_import_result(a, 0)
        assert_import_result(b, 0)
    for name, src, frequency in (("first", first, 440), ("second", second, 880)):
        project = Project.load(projects / name)
        assert project.local_source() == src
        assert tone_at(project.path / project.audio_full, 0, .05) == pytest.approx(frequency, abs=5)


@pytest.mark.parametrize("phase", ["conversion", "manifest"])
def test_failed_first_import_cleans_its_work_and_allows_retry(audio_sources, tmp_path, monkeypatch, phase):
    first, second = audio_sources
    projects = tmp_path / "projects"
    other = steps.create_project(str(first), projects, title="survivor")
    paths = [other.path / f for f in (PROJECT_FILE, other.audio_full)]
    intact = list(map(digest, paths))
    target = projects / "retry"

    def save_failure(project, directory=None):
        assert directory == target
        assert tone_at(target / project.audio_full, 0, .05) == pytest.approx(880, abs=5)
        raise OSError("Could not save project")

    def conversion_failure(src, dst, *, audio_stream):
        assert src == second
        dst.write_bytes(b"incomplete WAV")
        raise OSError("Could not convert audio")

    with monkeypatch.context() as m:
        if phase == "conversion":
            m.setattr(steps, "to_wav", conversion_failure)
        else:
            m.setattr(Project, "save", save_failure)
        with pytest.raises(OSError, match="Could not"):
            steps.create_project(str(second), projects, title="retry")
    assert not target.exists()
    assert list(map(digest, paths)) == intact
    retried = steps.create_project(str(second), projects, title="retry")
    assert Project.load(retried.path).source == str(second)
    assert list(map(digest, paths)) == intact
