import re

import pytest

from autokaraoke.export.ass import (
    PLAY_H, PLAY_W, AssStyle, build_ass, line_ball, lyrics_plates, schedule, slot_y,
)
from autokaraoke.project import Line, Project, Syllable, Word


class Measure:
    def width(self, text):
        return 75 * len(text)


def lyrics():
    lines = [
        Line(text=text, words=[Word(text, [Syllable(text, start, end)])])
        for text, start, end in (
            ("ABCDEFGHIJKLMNOP" * 4, 7.0, 8.0),
            ("很长的中文歌词" * 20, 8.0, 9.0),
            ("Third", 10.0, 10.8),
        )
    ]
    return Project(lines=lines, duration=12.0)


@pytest.mark.parametrize("layout", ["alternate", "scroll"])
def test_lyrics_positions_and_bounds(layout):
    measure = Measure()
    project = lyrics()
    anchors = {}
    for position in ("top", "center", "bottom", "custom"):
        st = AssStyle(layout=layout, lyrics_position=position, lyrics_offset=0, size=160,
                      outline=12, lyrics_background=True, lyrics_padding_x=120, lyrics_padding_y=70)
        anchors[position] = slot_y(st, 0)
        places = schedule(project, st)
        ass = build_ass(project, st, measure)
        assert "\\kf" in ass and "\\fscx" in ass and ",Countdown," in ass
        moves = re.findall(r"\\move\(([\d.]+),([\d.]+),([\d.]+),([\d.]+)\)", ass)
        assert moves
        for placement in places:
            if placement.active < placement.end:
                keys, y = line_ball(project.lines[placement.line], measure, placement, st)
                assert all(0 <= x <= PLAY_W and 0 <= y + dy <= PLAY_H for _, x, dy in keys)
        for plate in lyrics_plates(project, places, st, measure):
            left, top, right, bottom = plate.box
            assert 0 <= left < right <= PLAY_W and 0 <= top < bottom <= PLAY_H
    assert anchors["top"] == anchors["custom"] < anchors["center"] < anchors["bottom"]
    st.lyrics_offset = 100
    assert slot_y(st, 0) > anchors["bottom"]


def test_plate_structure_layers_and_timing():
    m = Measure()
    project = lyrics()
    st = AssStyle(lyrics_background=False)
    assert "\\an7\\pos(0,0)" not in build_ass(project, st, m)
    st.lyrics_background = True
    st.lyrics_opacity = 0
    assert "\\an7\\pos(0,0)" not in build_ass(project, st, m)
    st.lyrics_opacity = 50
    st.lyrics_background_color = "#123456"
    places = schedule(project, st)
    plates = lyrics_plates(project, places, st, m)
    assert plates[0].start > 0 and plates[-1].end < 1200
    assert all(a.end <= b.start for a, b in zip(plates, plates[1:]))
    before = max(p.box[3] - p.box[1] for p in plates)
    st.lyrics_padding_y += 20
    plates = lyrics_plates(project, places, st, m)
    assert max(p.box[3] - p.box[1] for p in plates) == before + 40
    ass = build_ass(project, st, m)
    assert "\\1a&H80&\\1c&H563412&\\p1" in ass
    assert re.search(r"Dialogue: 1,[^\n]+\\kf", ass)
    st.lyrics_opacity = 100
    st.lyrics_background_width = "full"
    st.lyrics_background_timing = "always"
    plate, = lyrics_plates(project, places, st, m)
    assert (plate.start, plate.end, plate.box[0], plate.box[2]) == (0, 1200, 0, 1920)
    ass = build_ass(project, st, m)
    assert "\\1a&H00&\\1c&H563412&\\p1" in ass
    st.lyrics_background_width = "lyrics"
    room = lyrics_plates(project, places, st, m)[0].box[0]
    st.lyrics_padding_x += 10
    assert lyrics_plates(project, places, st, m)[0].box[0] == room - 10
