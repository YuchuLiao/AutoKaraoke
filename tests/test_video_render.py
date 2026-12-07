import hashlib
import json
import subprocess

import numpy as np
import pytest

from autokaraoke.audio import probe_streams
from autokaraoke.export.ass import AssStyle, project_style
from autokaraoke.project import Line, Project, Syllable, Word
from autokaraoke.render import FPS, render, video_background
from autokaraoke.steps import create_project


def ffmpeg(*args):
    return subprocess.run(["ffmpeg", "-hide_banner", "-v", "error", "-y", *map(str, args)],
                          check=True, capture_output=True).stdout


def probe(path, *args):
    result = subprocess.run(["ffprobe", "-v", "error", "-of", "json", *args, str(path)],
                            check=True, capture_output=True)
    return json.loads(result.stdout)


def frame(path, t, width=160, height=90):
    data = ffmpeg("-ss", t, "-i", path, "-frames:v", 1, "-pix_fmt", "rgb24", "-f", "rawvideo", "pipe:1")
    return np.frombuffer(data, dtype=np.uint8).reshape(height, width, 3)


def colour_at(path, t, x=80, y=10):
    return int(np.argmax(frame(path, t)[y, x]))


def tone_at(path, track, t):
    data = ffmpeg("-ss", t, "-i", path, "-map", f"0:a:{track}", "-t", .16, "-ar", 8000,
                  "-ac", 1, "-f", "f32le", "pipe:1")
    samples = np.frombuffer(data, dtype="<f4")
    spectrum = np.abs(np.fft.rfft(samples * np.hanning(len(samples))))
    return 8000 * np.argmax(spectrum) / len(samples)


def source(path, video_start=0, audio_start=0, video_length=4, audio_length=4, rate=30,
           size="160x90", sar="1/1", marks=(1, 2), video_tracks=1, audio_marks=None):
    video = (f"color=red:s={size}:r={rate}:d={video_length},setsar={sar},"
             f"drawbox=color=lime:t=fill:enable='gte(t,{marks[0]})',"
             f"drawbox=color=blue:t=fill:enable='gte(t,{marks[1]})'")
    first, second = audio_marks or marks
    audio = (f"aevalsrc='0.3*sin(2*PI*t*if(lt(t,{first}),440,if(lt(t,{second}),660,880)))'"
             f":s=44100:d={audio_length}")
    cmd = ["-itsoffset", video_start, "-f", "lavfi", "-i", video,
           "-itsoffset", audio_start, "-f", "lavfi", "-i", audio]
    if video_tracks > 1:
        cmd += ["-f", "lavfi", "-i", f"color=magenta:s={size}:r={rate}:d={video_length}"]
    cmd += ["-map", "0:v"]
    if video_tracks > 1:
        cmd += ["-map", "2:v"]
    ffmpeg(*cmd, "-map", "1:a", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", path)
    return path


def stem(project, attr, frequency, duration):
    path = project.path / f"{attr}.wav"
    ffmpeg("-f", "lavfi", "-i", f"sine=frequency={frequency}:d={duration}", "-ac", 2, path)
    setattr(project, attr, path.name)
    return path


def test_import_video_and_audio_projects(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    for ext in (".mp4", ".mkv"):
        path = source(tmp_path / ("素材" + ext), video_length=.32, audio_length=.32)
        project = create_project(path.name, tmp_path / ext[1:])
        loaded = Project.load(project.path)
        assert loaded.source == path.name and loaded.local_source() == path
        assert project_style(loaded).background_kind == "original"
        assert {p.name for p in project.path.iterdir()} == {"full.wav", "project.akp.json"}

    wav = tmp_path / "audio.wav"
    ffmpeg("-f", "lavfi", "-i", "sine=d=0.3", wav)
    cover = tmp_path / "cover.jpg"
    ffmpeg("-f", "lavfi", "-i", "color=red:s=32x32", "-frames:v", 1, "-update", 1, cover)
    tagged = tmp_path / "tagged.mp3"
    ffmpeg("-i", wav, "-i", cover, "-map", "0:a", "-map", "1:v", "-c:v", "copy",
           "-disposition:v:0", "attached_pic", tagged)
    assert probe(tagged, "-show_streams")["streams"][1]["disposition"]["attached_pic"] == 1
    for path in (wav, tagged):
        project = create_project(str(path), tmp_path / "audio")
        assert project.local_source() == path
        assert project_style(project).background_kind == "solid"
    assert probe_streams(cover)[0] is None


def test_old_project_original_fallback_and_missing_video(tmp_path):
    clip = source(tmp_path / "sample.mp4", video_length=.3, audio_length=.3)
    project_file = tmp_path / "old.json"
    project_file.write_text(json.dumps({"source": str(clip), "render": {"width": 1920, "height": 1080}}))
    project = Project.load(project_file)
    assert project_style(project).background_kind == "solid"
    assert project_style(project).height == 1080
    style = AssStyle(background_mode="original")
    assert video_background(project, style)[0] == clip
    project.source = clip.name
    with pytest.raises(ValueError, match="full file path"):
        video_background(project, style)
    style.original_video = str(tmp_path / "missing.mp4")
    with pytest.raises(ValueError, match="missing or inaccessible"):
        render(project, tmp_path / "out.mkv", style=style)
    style.original_video = str(clip)
    assert video_background(project, style)[0] == clip


@pytest.mark.parametrize(("video_start", "audio_start", "video_length", "audio_length"), [
    (0, 0, 4, 4), (.6, 0, 3, 4.4), (0, .6, 4.8, 3.4), (.8, .3, 2.8, 4),
])
def test_original_sync_and_short_stem(tmp_path, video_start, audio_start, video_length, audio_length):
    offset = video_start - audio_start
    clip = source(tmp_path / "原始 MV.mp4", video_start, audio_start, video_length, audio_length,
                  audio_marks=(1 + offset, 2 + offset), video_tracks=2)
    original_hash = hashlib.sha256(clip.read_bytes()).digest()
    project = create_project(str(clip), tmp_path / "项目")
    stem(project, "audio_instrumental", 330, .7)
    stem(project, "audio_vocals", 990, audio_length)
    style = AssStyle(width=160, height=90, background_mode="original")
    result = render(project, project.path / "输出.mkv", style=style)
    streams = probe(result, "-show_streams")["streams"]
    assert [s["codec_name"] for s in streams] == ["h264", "aac", "aac", "aac"]
    assert streams[0]["r_frame_rate"] == "25/1"
    assert [s["tags"]["title"] for s in streams[1:]] == ["Instrumental", "Original", "Vocals only"]
    assert [s["disposition"]["default"] for s in streams[1:]] == [1, 0, 0]
    starts = [float(s["start_time"]) for s in streams]
    assert max(starts) - min(starts) < .04
    assert float(probe(result, "-show_format")["format"]["duration"]) == pytest.approx(audio_length, abs=.08)
    for t, colour, frequency in ((.08, 0, 440), (1 + offset + .13, 1, 660),
                                 (2 + offset - .23, 1, 660), (audio_length - .23, 2, 880)):
        assert colour_at(result, t) == colour
        assert tone_at(result, 1, t) == pytest.approx(frequency, abs=10)
    if offset > 0:
        assert colour_at(result, 1 + offset - .15) == 0
        assert np.array_equal(frame(result, .08)[:20], frame(result, .4)[:20])
    assert tone_at(result, 0, .16) == pytest.approx(330, abs=10)
    quiet = ffmpeg("-ss", 2.8, "-i", result, "-map", "0:a:0", "-t", .16,
                   "-ar", 8000, "-ac", 1, "-f", "f32le", "pipe:1")
    samples = np.frombuffer(quiet, dtype="<f4")
    assert abs(len(samples) - 1280) <= 2 and np.abs(samples).max() < .001
    assert tone_at(result, 2, .16) == pytest.approx(990, abs=10)
    assert hashlib.sha256(clip.read_bytes()).digest() == original_hash


def test_long_cfr_other_video_uses_its_first_frame(tmp_path):
    length = 86
    marks = (41, 82)
    clip = source(tmp_path / "background.mp4", .7, 0, length, length, "24000/1001", marks=marks)
    project = Project(path=tmp_path, duration=length, audio_full="audio_full.wav")
    ffmpeg("-i", clip, "-map", "0:a", "-ac", 2, tmp_path / project.audio_full)
    result = render(project, tmp_path / "out.mp4", style=AssStyle(
        background_mode="video", background_video=str(clip), width=160, height=90))
    timestamps = probe(result, "-select_streams", "v:0", "-show_frames",
                       "-show_entries", "frame=best_effort_timestamp_time")["frames"]
    assert len(timestamps) == length * FPS
    for second in (0, 41, 82, 85):
        assert float(timestamps[second * FPS]["best_effort_timestamp_time"]) == second
    for second, before, after in ((41, 0, 1), (82, 1, 2)):
        assert colour_at(result, second - .12) == before
        assert colour_at(result, second + .12) == after
    assert [tone_at(result, 0, t) for t in (.2, 40.75, 41.13, 81.75, 82.13, 85)] == pytest.approx(
        [440, 440, 660, 660, 880, 880], abs=10)


@pytest.mark.parametrize(("size", "sar", "rotation", "bar_xy", "picture_xy"), [
    ("120x90", "1/1", 0, (8, 45), (24, 45)),
    ("90x160", "1/1", 0, (35, 45), (65, 45)),
    ("120x90", "4/3", 0, (0, 0), (5, 45)),
    ("120x90", "1/1", 90, (30, 45), (65, 45)),
])
def test_display_aspect_rotation_and_sar(tmp_path, size, sar, rotation, bar_xy, picture_xy):
    clip = source(tmp_path / "clip.mp4", video_length=.8, audio_length=.8, size=size, sar=sar)
    if rotation:
        rotated = tmp_path / "rotated.mp4"
        ffmpeg("-display_rotation:v:0", rotation, "-i", clip, "-map", "0", "-c", "copy", rotated)
        clip = rotated
        assert probe(clip, "-show_streams")["streams"][0]["side_data_list"][0]["rotation"] == rotation
    project = create_project(str(clip), tmp_path / "projects")
    result = render(project, tmp_path / "out.mp4", style=AssStyle(
        width=160, height=90, background_mode="original"))
    pixels = frame(result, .2)
    if sar == "1/1":
        x, y = bar_xy
        assert pixels[y, x].max() < 8
    else:
        assert pixels[0, 0, 0] > 220
    x, y = picture_xy
    assert pixels[y, x, 0] > 220
    video = probe(result, "-show_streams")["streams"][0]
    assert (video["width"], video["height"], video["sample_aspect_ratio"]) == (160, 90, "1:1")
    assert all("rotation" not in item for item in video.get("side_data_list", []))


def test_static_solid_and_dynamic_output_presets(tmp_path):
    clip = source(tmp_path / "clip.mp4", video_length=.32, audio_length=.32)
    image = tmp_path / "cover.png"
    ffmpeg("-i", clip, "-frames:v", 1, "-update", 1, image)
    project = create_project(str(clip), tmp_path / "projects")
    for mode, w, h in (("original", 1280, 720), ("original", 1920, 1080),
                       ("image", 1280, 720), ("solid", 1280, 720)):
        out = render(project, tmp_path / "preset.mkv", style=AssStyle(
            width=w, height=h, background_mode=mode, background_image=str(image)))
        video = probe(out, "-show_streams")["streams"][0]
        assert (video["width"], video["height"], video["r_frame_rate"]) == (w, h, "25/1")


def test_mux_backing_and_video_audio_isolation(tmp_path):
    clip = source(tmp_path / "clip.mp4", video_length=1.6, audio_length=1.6)
    bg = source(tmp_path / "other.mp4", video_length=.5, audio_length=.5)
    project = create_project(str(clip), tmp_path / "projects")
    stem(project, "audio_instrumental", 330, 1.6)
    stem(project, "audio_vocals", 990, 1.6)
    project.lines = [Line(text="Oh", backing=True, words=[Word("Oh", [Syllable("Oh", .58, 1.28)])])]
    for ext in ("mkv", "mp4"):
        out = render(project, tmp_path / ("result." + ext), style=AssStyle(
            width=160, height=90, background_mode="video", background_video=str(bg)))
        audio = probe(out, "-select_streams", "a", "-show_streams")["streams"]
        assert len(audio) == 4 and {s["codec_name"] for s in audio} == {"aac"}
        assert [s["disposition"]["default"] for s in audio] == [1, 0, 0, 0]
        if ext == "mkv":
            assert [s["tags"]["title"] for s in audio] == [
                "Karaoke (with backing vocals)", "Instrumental", "Original", "Vocals only"]
        assert [tone_at(out, i, .2) for i in range(4)] == pytest.approx([330, 330, 440, 990], abs=10)
        original = ffmpeg("-ss", .84, "-i", out, "-map", "0:a:0", "-t", .16,
                          "-ar", 8000, "-ac", 1, "-f", "f32le", "pipe:1")
        samples = np.frombuffer(original, dtype="<f4")
        spectrum = np.abs(np.fft.rfft(samples * np.hanning(len(samples))))
        assert spectrum[53] > 5 and spectrum[158] > 5
        assert colour_at(out, 1.4) == 0  # short external background's last frame


def test_render_protects_input_and_project_resources(tmp_path):
    clip = source(tmp_path / "clip.mp4", video_length=.32, audio_length=.32)
    project = create_project(str(clip), tmp_path / "projects")
    protected = [clip, project.path / "full.wav", project.path / "project.akp.json"]
    for i, path in enumerate(protected):
        original = path.read_bytes()
        alias = tmp_path / f"alias-{i}.mkv"
        alias.hardlink_to(path)
        with pytest.raises(ValueError, match="Cannot overwrite"):
            render(project, alias)
        assert path.read_bytes() == original
    with pytest.raises(ValueError, match="Cannot overwrite"):
        render(project, tmp_path / "projects" / ".." / clip.name)
    other = source(tmp_path / "other.mp4", video_length=.32, audio_length=.32)
    with pytest.raises(ValueError, match="Cannot overwrite"):
        render(project, other, style=AssStyle(background_mode="video", background_video=str(other)))
    assert not list(project.path.glob(".render-*"))
    assert not list(tmp_path.glob(".render-*"))


@pytest.mark.parametrize(("font", "unit"), [("Arial", "WORDS"), ("Microsoft YaHei", "中文歌词")])
def test_large_long_lyrics_remain_in_frame(tmp_path, font, unit):
    project = Project(path=tmp_path, duration=2, audio_full="audio_full.wav")
    ffmpeg("-f", "lavfi", "-i", "sine=d=2", tmp_path / project.audio_full)
    text = " ".join([unit] * 9)
    project.lines = [Line(text=text, words=[Word(text, [Syllable(text, .5, 1.6)])])]
    style = AssStyle(font=font, size=160, outline=12, background_color="#000000",
                     unsung_color="#FFFFFF", sung_color="#FFFFFF", lyrics_position="top", ball=False)
    path = render(project, tmp_path / "long.mkv", style=style)
    y, x = np.nonzero(frame(path, 1, 1280, 720)[:, :, 0] > 160)
    assert len(x) > 100 and x.min() > 12 and x.max() < 1267
    assert y.min() > 3 and y.max() < 360


def test_burned_highlight_and_backplate_pixels(tmp_path):
    clip = tmp_path / "white.mp4"
    ffmpeg("-f", "lavfi", "-i", "color=white:s=320x180:r=24:d=4", "-f", "lavfi",
           "-i", "sine=d=4", "-c:v", "libx264", "-c:a", "aac", clip)
    project = create_project(str(clip), tmp_path / "projects")
    project.lines = [
        Line(text="HELLO", words=[Word("HELLO", [Syllable("HEL", 1.5, 2.0), Syllable("LO", 2.0, 2.5)])]),
        Line(text="WORLD", words=[Word("WORLD", [Syllable("WORLD", 2.6, 2.8)])]),
    ]
    style = AssStyle(background_mode="original", width=320, height=180, font="Arial",
                     lead=.6, tail=.3, ball=False, sung_color="#FF0000", lyrics_background=True,
                     lyrics_background_width="full", lyrics_padding_x=30, lyrics_padding_y=30)
    for opacity in (0, 50, 100):
        style.lyrics_opacity = opacity
        out = render(project, tmp_path / "plate.mkv", style=style)
        before, during, after = (frame(out, t, 320, 180) for t in (.4, 2.2, 3.6))
        # Both lyric slots are visible at 2.2s. The whole rectangle has one alpha.
        for row in (130, 142, 149):
            assert int(during[row, 10, 0]) == pytest.approx({0: 255, 50: 128, 100: 0}[opacity], abs=4)
        assert during[15, 10].min() > 250
        assert before[142, 10].min() > 250 and after[142, 10].min() > 250
        if opacity == 100:
            def red(t):
                pixels = frame(out, t, 320, 180).astype(int)
                return (pixels[:, :, 0] > 125) & (pixels[:, :, 0] - pixels[:, :, 1] > 70)

            counts = [red(t).sum() for t in (1.35, 1.8, 2.3)]
            assert counts[0] == 0 < counts[1] < counts[2]
            assert np.nonzero(red(2.3))[0].min() > 100
    style.lyrics_background_timing = "always"
    style.lyrics_background_width = "lyrics"
    style.lyrics_background_color = "#0000FF"
    out = render(project, tmp_path / "always.mkv", style=style)
    before, after = (frame(out, t, 320, 180) for t in (.4, 3.6))
    assert before[142, 10].min() > 250 and after[142, 10].min() > 250
    assert before[142, 160].tolist() == pytest.approx([0, 0, 255], abs=16)
    assert after[142, 160].tolist() == pytest.approx([0, 0, 255], abs=16)
