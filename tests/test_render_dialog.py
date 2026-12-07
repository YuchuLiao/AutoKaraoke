import json

from PySide6.QtCore import QSettings

from autokaraoke.export.ass import (
    AssStyle, default_style, default_style_path, project_style, save_default_style,
)
from autokaraoke.project import Project


def test_render_dialog_controls_and_style_roundtrip(tmp_path, monkeypatch):
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication

    from autokaraoke.gui.render_dialog import RenderDialog

    app = QApplication.instance() or QApplication([])
    clip = tmp_path / "original.mp4"
    project = Project(path=tmp_path, source_file=str(clip), render={"background_mode": "original"})
    dialog = RenderDialog(project, project_style(project), tmp_path / "output.mkv")
    dialog.show()
    app.processEvents()
    assert dialog.preview.full_frame and dialog.preview.grab().width() > 0
    assert dialog.style().background_kind == "original"
    assert dialog.original_video.isVisible() and dialog.original_video.text() == str(clip)
    assert dialog.media_status.isVisible()
    assert not dialog.background_video.isVisible() and not dialog.background.isVisible()
    assert (dialog.style().width, dialog.style().height) == (1280, 720)
    dialog.resolution.setCurrentIndex(1)
    assert dialog.style().height == 1080
    dialog.background_mode.setCurrentIndex(dialog.background_mode.findData("video"))
    assert dialog.background_video.isVisible() and not dialog.original_video.isVisible()
    dialog.background_video.setText(str(tmp_path / "other.mp4"))
    dialog.background_mode.setCurrentIndex(dialog.background_mode.findData("image"))
    assert dialog.background.isVisible() and not dialog.background_video.isVisible()
    dialog.background_mode.setCurrentIndex(dialog.background_mode.findData("solid"))
    assert not dialog.background.isVisible() and dialog.colors["background_color"].isEnabled()
    dialog.background_mode.setCurrentIndex(dialog.background_mode.findData("original"))
    dialog.original_video.setText(str(tmp_path / "replacement.mp4"))
    assert not dialog.lyrics_offset.isEnabled() and not dialog.lyrics_opacity.isEnabled()
    dialog.lyrics_position.setCurrentIndex(dialog.lyrics_position.findData("custom"))
    dialog.lyrics_offset.setValue(37)
    dialog.lyrics_background.setChecked(True)
    assert dialog.lyrics_offset.isEnabled() and dialog.lyrics_opacity.isEnabled()
    dialog.lyrics_opacity.setValue(75)
    dialog.lyrics_padding_x.setValue(25)
    dialog.lyrics_padding_y.setValue(35)
    dialog.lyrics_background_width.setCurrentIndex(dialog.lyrics_background_width.findData("full"))
    dialog.lyrics_background_timing.setCurrentIndex(dialog.lyrics_background_timing.findData("always"))
    project.render = dialog.style().to_dict()
    project.save()
    st = project_style(Project.load(tmp_path))
    assert st.to_dict() == project.render
    assert (st.lyrics_position, st.lyrics_offset, st.lyrics_opacity) == ("custom", 37, 75)
    assert (st.lyrics_background_width, st.lyrics_background_timing) == ("full", "always")
    assert st.original_video == str(tmp_path / "replacement.mp4")
    assert st.background_video == str(tmp_path / "other.mp4")
    dialog._save_default()
    assert default_style().background_kind == "solid" and default_style().height == 1080
    assert default_style().lyrics_opacity == 75
    data = json.loads(default_style_path().read_text())
    assert not (data["original_video"] or data["background_video"] or data["background_image"])
    dialog.close()


def test_global_defaults_do_not_import_a_video_path():
    st = AssStyle(background_mode="video", background_image="photo.png",
                  original_video="original.mp4", background_video="other.mp4")
    save_default_style(st)
    assert not default_style().original_video and not default_style().background_video
    assert default_style().background_kind == "solid"
    assert st.background_kind == "video"


def test_main_window_offscreen(tmp_path, monkeypatch):
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication

    from autokaraoke.gui.main_window import MainWindow

    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr("autokaraoke.gui.main_window.QSettings",
                        lambda *_: QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat))
    window = MainWindow()
    window.show()
    app.processEvents()
    assert window.isVisible() and "AutoKaraoke" in window.windowTitle()
    window.close()
