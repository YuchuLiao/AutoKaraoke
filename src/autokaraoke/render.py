"""Render the karaoke video with ffmpeg + libass, muxing one audio track per mix."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

from autokaraoke.audio import probe_duration, probe_streams, require_ffmpeg
from autokaraoke.export.ass import AssStyle, project_style, write_ass
from autokaraoke.mix import MIX_FILE, karaoke_mix
from autokaraoke.project import Project, protect_file
from autokaraoke.steps import is_url

FPS = 25


def video_background(project: Project, style: AssStyle) -> tuple[Path, int, float]:
    original = style.background_kind == "original"
    path = ((Path(style.original_video) if style.original_video else project.local_source())
            if original else Path(style.background_video))
    if not path or not path.is_absolute():
        raise ValueError("Select the background video again using its full file path.")
    path = path.resolve()
    video, audio = probe_streams(path)
    if video is None:
        raise ValueError(f"No moving-picture video stream: {path}")
    offset = 0.0
    if original:
        if audio is None or audio.start is None or video.start is None:
            raise ValueError(f"Cannot establish the original audio/video offset: {path}. "
                             "Select the original file again or use Other video.")
        offset = video.start - audio.start
    return path, video.index, offset


def render(
    project: Project,
    output: Path,
    background: Path | None = None,
    background_color: str | None = None,
    style: AssStyle | None = None,
) -> Path:
    st = style or project_style(project)
    assert project.path is not None
    if output.suffix.lower() not in (".mkv", ".mp4"):
        raise ValueError("Choose an .mkv or .mp4 output file.")
    source = project.local_source()
    original = Path(st.original_video) if st.original_video else None
    source_identified = any(p and p.is_absolute() and p.is_file() for p in (source, original))
    new_output_only = not source_identified and not is_url(project.source)
    overwrite_error = (f"Cannot replace {output}: the original source file could not be identified. "
                       "Choose a new output file or reconnect the original file under Original MV.")
    if new_output_only and (output.exists() or output.is_symlink()):
        raise FileExistsError(overwrite_error)

    require_ffmpeg()
    dynamic = None
    if background is None:
        if st.background_kind in ("original", "video"):
            dynamic = video_background(project, st)
        elif st.background_kind == "image" and (st.background_image or st.background_mode == "image"):
            image = Path(st.background_image)
            if image.is_file() or st.background_mode == "image":
                background = image
    if background is not None and not background.is_file():
        raise ValueError(f"Background image is missing or inaccessible: {background}")
    protected = [source, original, background, dynamic[0] if dynamic else None]
    protected += [Path(p) for p in (st.background_video, st.background_image) if p]
    protected += [project.abspath(p) for p in (
        project.audio_full, project.audio_instrumental, project.audio_vocals,
    )]
    protected += [p for p in project.path.iterdir() if p.is_file() and p.suffix.lower() not in (".mkv", ".mp4")]
    resolved = protect_file(output, *protected)
    # Keep the final directory entry for no-replace publishing, even if a
    # link appeared after the preflight check.
    output = output.parent.resolve() / output.name if new_output_only else resolved
    output.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix=".render-", dir=output.parent) as directory:
        work = Path(directory)
        staged = work / f"video{output.suffix}"
        _render(project, staged, background, background_color, st, dynamic, work)
        if new_output_only:
            try:
                if os.name == "nt":
                    staged.rename(output)
                else:
                    output.hardlink_to(staged)
            except FileExistsError as exc:
                raise FileExistsError(overwrite_error) from exc
        else:
            staged.replace(protect_file(output, *protected))
    return output


def _render(project: Project, output: Path, background: Path | None, background_color: str | None,
            st: AssStyle, dynamic: tuple[Path, int, float] | None, directory: Path) -> None:
    color = background_color or st.background_color
    if color.startswith("#"):
        color = "0x" + color[1:]

    # (file, track title); the first available one becomes the default track.
    # With backing lines the default is the instrumental plus those vocals.
    mix = karaoke_mix(project, directory / MIX_FILE)
    tracks = [
        (mix, "Karaoke (with backing vocals)"),
        (project.abspath(project.audio_instrumental), "Instrumental"),
        (project.abspath(project.audio_full), "Original"),
        (project.abspath(project.audio_vocals), "Vocals only"),
    ]
    tracks = [(p, title) for p, title in tracks if p and p.exists()]
    if not tracks:
        raise RuntimeError("project has no audio")
    full = project.abspath(project.audio_full)
    duration = project.duration or probe_duration(full if full and full.is_file() else tracks[0][0])
    ass_path = write_ass(project, directory / "lyrics.ass", st, duration=duration)
    size = f"{st.width}x{st.height}"

    cmd = ["ffmpeg", "-y", "-v", "error", "-stats"]
    video_map = "0:v:0"
    if dynamic:
        path, index, offset = dynamic
        cmd += ["-i", str(path)]
        video_map = f"0:{index}"
        # First relate video PTS to the decoded WAV's zero. CFR fills any leading
        # gap with the first frame and trims pre-audio frames. Clone the tail
        # before CFR so even a clip ending before audio zero has a usable frame.
        filters = (
            f"scale={st.width}:{st.height}:force_original_aspect_ratio=decrease:"
            f"force_divisible_by=2:reset_sar=1,pad={st.width}:{st.height}:(ow-iw)/2:(oh-ih)/2,"
            f"setpts=PTS-STARTPTS+({offset:.9f})/TB,"
            f"tpad=stop_mode=clone:stop=-1,fps={FPS}:start_time=0,"
        )
    elif background:
        cmd += ["-loop", "1", "-framerate", str(FPS), "-i", str(background.resolve())]
        filters = (
            f"scale={size.replace('x', ':')}:force_original_aspect_ratio=increase,"
            f"crop={size.replace('x', ':')},"
        )
    else:
        cmd += ["-f", "lavfi", "-i", f"color=c={color}:s={size}:r={FPS}"]
        filters = ""
    for p, _ in tracks:
        cmd += ["-i", str(p.resolve())]

    # A relative ASS filename avoids drive-letter and filtergraph escaping.
    cmd += ["-vf", f"{filters}ass={ass_path.name}", "-map", video_map]
    for i in range(len(tracks)):
        cmd += ["-map", f"{i + 1}:a:0"]
    cmd += ["-c:v", "libx264", "-preset", "medium", "-crf", "20"]
    if not dynamic:
        cmd += ["-tune", "stillimage"]
    cmd += ["-pix_fmt", "yuv420p", "-af", "apad", "-c:a", "aac", "-b:a", "192k",
            "-t", f"{duration:.6f}"]
    for i, (_, title) in enumerate(tracks):
        cmd += [f"-metadata:s:a:{i}", f"title={title}",
                f"-disposition:a:{i}", "default" if i == 0 else "0"]
    cmd += ["-metadata", f"title={project.artist} - {project.title}"]
    cmd.append(str(output))
    subprocess.run(cmd, check=True, cwd=directory)
