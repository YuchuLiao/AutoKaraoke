"""Render settings: font, colours, layout, ball, background, with a live preview."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QFont
from PySide6.QtWidgets import (
    QCheckBox,
    QColorDialog,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFontComboBox,
    QFormLayout,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QSlider,
    QSpinBox,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from autokaraoke.export.ass import AssStyle, save_default_style
from autokaraoke.gui.lyrics_panel import fmt_time
from autokaraoke.gui.preview import KaraokePreview
from autokaraoke.project import Project

COLORS = (
    ("sung_color", "Sung"),
    ("unsung_color", "To sing"),
    ("next_color", "Next line"),
    ("backing_color", "Backing vocals"),
    ("outline_color", "Outline"),
    ("background_color", "Background"),
    ("ball_color", "Ball"),
)
RESOLUTIONS = (("720p (1280×720)", 1280, 720), ("1080p (1920×1080)", 1920, 1080))
VIDEO_FILES = "Video (*.mp4 *.mkv *.mov *.webm *.avi *.m4v);;All files (*)"


def _combo(items, value) -> QComboBox:
    widget = QComboBox()
    for label, data in items:
        widget.addItem(label, data)
        if data == value:
            widget.setCurrentIndex(widget.count() - 1)
    return widget


def _spin(value: int, maximum: int, suffix: str) -> QSpinBox:
    widget = QSpinBox()
    widget.setRange(0, maximum)
    widget.setValue(value)
    widget.setSuffix(suffix)
    return widget


class ColorButton(QPushButton):
    def __init__(self, color: str, on_change, parent=None):
        super().__init__(parent)
        self._on_change = on_change
        self.setFixedWidth(90)
        self.clicked.connect(self._pick)
        self.set_color(color)

    def set_color(self, color: str) -> None:
        self.color = QColor(color).name().upper()
        c = QColor(self.color)
        text = "#000" if 0.299 * c.red() + 0.587 * c.green() + 0.114 * c.blue() > 140 else "#fff"
        self.setText(self.color)
        self.setStyleSheet(f"background: {self.color}; color: {text}")

    def _pick(self) -> None:
        c = QColorDialog.getColor(QColor(self.color), self, "Choose colour")
        if c.isValid():
            self.set_color(c.name())
            self._on_change()


class RenderDialog(QDialog):
    def __init__(self, project: Project, style: AssStyle, output: Path, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Render video")
        self.project = project
        self._style = AssStyle.from_dict(style.to_dict())
        st = self._style
        v = QVBoxLayout(self)

        self.preview = KaraokePreview(full_frame=True)
        self.preview.setMinimumHeight(200)
        self.preview.set_project(project)
        v.addWidget(self.preview, 1)
        self.time = QSlider(Qt.Orientation.Horizontal)
        self.time.setRange(0, int(max(project.duration, 1.0) * 10))
        first = next((sp[0] for ln in project.lines if (sp := ln.span())), 0.0)
        self.time.setValue(int((first + 1.0) * 10))
        self.time_label = QLabel()
        row = QHBoxLayout()
        row.addWidget(QLabel("Preview at"))
        row.addWidget(self.time, 1)
        row.addWidget(self.time_label)
        v.addLayout(row)

        tabs = QTabWidget()
        style_page = QWidget()
        cols = QHBoxLayout(style_page)
        tabs.addTab(style_page, "Style")
        text_box = QGroupBox("Text")
        form = QFormLayout(text_box)
        self.font = QFontComboBox()
        self.font.setCurrentFont(QFont(st.font))
        self.size = QSpinBox()
        self.size.setRange(30, 160)
        self.size.setValue(st.size)
        self.size.setSuffix(" px")
        self.size.setToolTip("Font size at 1080p")
        self.bold = QCheckBox("Bold")
        self.bold.setChecked(st.bold)
        self.outline = QSpinBox()
        self.outline.setRange(0, 12)
        self.outline.setValue(round(st.outline))
        self.outline.setSuffix(" px")
        self.layout_ = QComboBox()
        self.layout_.addItem("Two lines taking turns", "alternate")
        self.layout_.addItem("Current line on top, next below", "scroll")
        self.layout_.setCurrentIndex(max(0, self.layout_.findData(st.layout)))
        self.layout_.setToolTip("Taking turns: the upper line is sung, then the lower one, while the "
                                "upper is replaced by the next line, so the text is always on screen")
        self.ball = QCheckBox("Bouncing ball over the syllables")
        self.ball.setChecked(st.ball)
        self.countdown = QCheckBox("Countdown dots after long pauses")
        self.countdown.setChecked(st.countdown)
        self.lyrics_position = _combo(
            (("Bottom", "bottom"), ("Top", "top"), ("Center", "center"), ("Custom", "custom")),
            st.lyrics_position)
        self.lyrics_offset = _spin(st.lyrics_offset, 100, "%")
        self.lyrics_offset.setToolTip("0% is highest and 100% is lowest within the safe area")
        position_row = QHBoxLayout()
        position_row.addWidget(self.lyrics_position)
        position_row.addWidget(self.lyrics_offset)
        form.addRow("Font", self.font)
        size_row = QHBoxLayout()
        size_row.addWidget(self.size)
        size_row.addWidget(self.bold)
        size_row.addWidget(QLabel("Outline"))
        size_row.addWidget(self.outline)
        form.addRow("Size", size_row)
        form.addRow("Layout", self.layout_)
        form.addRow("Position", position_row)
        form.addRow(self.ball)
        form.addRow(self.countdown)
        cols.addWidget(text_box, 3)

        color_box = QGroupBox("Colours")
        grid = QGridLayout(color_box)
        self.colors: dict[str, ColorButton] = {}
        for k, (key, label) in enumerate(COLORS):
            btn = ColorButton(getattr(st, key), self._changed)
            self.colors[key] = btn
            grid.addWidget(QLabel(label), k % 4, (k // 4) * 2)
            grid.addWidget(btn, k % 4, (k // 4) * 2 + 1)
        cols.addWidget(color_box, 2)
        plate_page = QWidget()
        plate_form = QFormLayout(plate_page)
        tabs.addTab(plate_page, "Lyrics background")
        self.lyrics_background = QCheckBox("Show lyrics background")
        self.lyrics_background.setChecked(st.lyrics_background)
        self.lyrics_background_color = ColorButton(st.lyrics_background_color, self._changed)
        self.lyrics_opacity = _spin(st.lyrics_opacity, 100, "%")
        self.lyrics_padding_x = _spin(st.lyrics_padding_x, 120, " px")
        self.lyrics_padding_y = _spin(st.lyrics_padding_y, 120, " px")
        self.lyrics_background_width = _combo(
            (("Lyrics area", "lyrics"), ("Full width", "full")), st.lyrics_background_width)
        self.lyrics_background_timing = _combo(
            (("During lyrics", "during"), ("Always", "always")), st.lyrics_background_timing)
        plate_form.addRow(self.lyrics_background)
        plate_form.addRow("Colour", self.lyrics_background_color)
        plate_form.addRow("Opacity", self.lyrics_opacity)
        plate_form.addRow("Horizontal padding", self.lyrics_padding_x)
        plate_form.addRow("Vertical padding", self.lyrics_padding_y)
        plate_form.addRow("Coverage", self.lyrics_background_width)
        plate_form.addRow("Display", self.lyrics_background_timing)
        v.addWidget(tabs)

        out_box = QGroupBox("Video")
        form = QFormLayout(out_box)
        self.background_mode = _combo(
            (("Solid color", "solid"), ("Static image", "image"),
             ("Original MV", "original"), ("Other video", "video")), st.background_kind)
        form.addRow("Background", self.background_mode)
        original = project.local_source()
        self._original_path = str(original) if original else ""
        self.background = QLineEdit(st.background_image)
        self.original_video = QLineEdit(st.original_video or self._original_path)
        self.background_video = QLineEdit(st.background_video)
        self.original_video.setPlaceholderText("Select the original MV file")
        self._video_form = form
        self._background_rows = {}
        for mode, label, field, file_filter in (
            ("image", "Background image", self.background, "Images (*.png *.jpg *.jpeg *.webp)"),
            ("original", "Original video", self.original_video, VIDEO_FILES),
            ("video", "Background video", self.background_video, VIDEO_FILES),
        ):
            row = QHBoxLayout()
            row.addWidget(field, 1)
            browse = QPushButton("Browse…")
            browse.clicked.connect(lambda checked=False, f=field, title=label, types=file_filter:
                                   self._browse_background(f, title, types))
            row.addWidget(browse)
            form.addRow(label, row)
            self._background_rows[mode] = row
            field.textChanged.connect(self._changed)
        self.media_status = QLabel()
        self.media_status.setWordWrap(True)
        form.addRow(self.media_status)
        self.resolution = _combo(
            ((label, (w, h)) for label, w, h in RESOLUTIONS),
            (1920, 1080) if st.height >= 1080 else (1280, 720))
        form.addRow("Resolution", self.resolution)
        self.output = QLineEdit(str(output))
        out_row = QHBoxLayout()
        out_row.addWidget(self.output, 1)
        browse = QPushButton("Browse…")
        browse.clicked.connect(self._browse_output)
        out_row.addWidget(browse)
        form.addRow("Output file", out_row)
        v.addWidget(out_box)

        buttons = QDialogButtonBox()
        self.btn_default = buttons.addButton("Save as default", QDialogButtonBox.ButtonRole.ResetRole)
        self.btn_default.setToolTip("Use this style for new projects (and projects without their own style)")
        self.btn_default.clicked.connect(self._save_default)
        self.btn_save = buttons.addButton("Save style", QDialogButtonBox.ButtonRole.ApplyRole)
        self.btn_save.setToolTip("Keep this style in the project without rendering")
        self.btn_save.clicked.connect(lambda: self.done(2))
        buttons.addButton("Render", QDialogButtonBox.ButtonRole.AcceptRole)
        buttons.addButton(QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        v.addWidget(buttons)

        self.font.currentFontChanged.connect(self._changed)
        for w in (self.size, self.outline, self.lyrics_offset, self.lyrics_opacity,
                  self.lyrics_padding_x, self.lyrics_padding_y):
            w.valueChanged.connect(self._changed)
        for w in (self.bold, self.ball, self.countdown, self.lyrics_background):
            w.toggled.connect(self._changed)
        for w in (self.layout_, self.resolution, self.background_mode, self.lyrics_position,
                  self.lyrics_background_width, self.lyrics_background_timing):
            w.currentIndexChanged.connect(self._changed)
        self.time.valueChanged.connect(self._time_changed)
        self._changed()
        self._time_changed()
        self.resize(900, 720)

    # ---- values -----------------------------------------------------------

    def style(self) -> AssStyle:
        st = AssStyle.from_dict(self._style.to_dict())
        st.font = self.font.currentFont().family()
        st.size = self.size.value()
        st.bold = self.bold.isChecked()
        st.outline = float(self.outline.value())
        st.shadow = min(st.shadow, st.outline) if st.outline else 0.0
        st.layout = self.layout_.currentData()
        st.ball = self.ball.isChecked()
        st.countdown = self.countdown.isChecked()
        for key, btn in self.colors.items():
            setattr(st, key, btn.color)
        st.background_image = self.background.text().strip()
        mode = self.background_mode.currentData()
        if self._style.background_mode != "auto" or mode != self._style.background_kind:
            st.background_mode = mode
        original = self.original_video.text().strip()
        st.original_video = original if original != self._original_path else ""
        st.background_video = self.background_video.text().strip()
        st.lyrics_position = self.lyrics_position.currentData()
        st.lyrics_offset = self.lyrics_offset.value()
        st.lyrics_background = self.lyrics_background.isChecked()
        st.lyrics_background_color = self.lyrics_background_color.color
        st.lyrics_opacity = self.lyrics_opacity.value()
        st.lyrics_padding_x = self.lyrics_padding_x.value()
        st.lyrics_padding_y = self.lyrics_padding_y.value()
        st.lyrics_background_width = self.lyrics_background_width.currentData()
        st.lyrics_background_timing = self.lyrics_background_timing.currentData()
        st.width, st.height = self.resolution.currentData()
        return st

    def output_path(self) -> Path:
        return Path(self.output.text().strip())

    def accept(self) -> None:
        if self.media_status.text():
            QMessageBox.warning(self, "Render video", self.media_status.text())
            return
        super().accept()

    # ---- slots ------------------------------------------------------------

    def _changed(self, *_args) -> None:
        st = self.style()
        for mode, row in self._background_rows.items():
            self._video_form.setRowVisible(row, mode == st.background_kind)
        self.colors["background_color"].setEnabled(st.background_kind == "solid")
        self.lyrics_offset.setEnabled(st.lyrics_position == "custom")
        for widget in (self.lyrics_background_color, self.lyrics_opacity, self.lyrics_padding_x,
                       self.lyrics_padding_y, self.lyrics_background_width, self.lyrics_background_timing):
            widget.setEnabled(st.lyrics_background)
        text = ""
        if st.background_kind in ("original", "video"):
            path = Path((st.original_video or self._original_path)
                        if st.background_kind == "original" else st.background_video)
            if not path.is_absolute() or not path.is_file():
                text = "Video unavailable. Use Browse to select the file."
        self.media_status.setText(text)
        self.media_status.setVisible(bool(text))
        self.preview.set_style(st)

    def _time_changed(self) -> None:
        t = self.time.value() / 10
        self.time_label.setText(fmt_time(t))
        self.preview.set_time(t)

    def _browse_background(self, field: QLineEdit, title: str, file_filter: str) -> None:
        f, _ = QFileDialog.getOpenFileName(self, title, field.text(), file_filter)
        if f:
            field.setText(f)

    def _browse_output(self) -> None:
        f, _ = QFileDialog.getSaveFileName(self, "Render video", self.output.text(), "Video (*.mkv *.mp4)")
        if f:
            self.output.setText(f)

    def _save_default(self) -> None:
        st = self.style()
        path = save_default_style(st)
        self.btn_default.setText("Saved as default ✓")
        self.btn_default.setToolTip(str(path))
