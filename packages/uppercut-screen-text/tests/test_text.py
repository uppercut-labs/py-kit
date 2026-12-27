"""Patterns, tiles and measurements on plain data: no models and no ffmpeg."""
import numpy as np
import pytest

from uppercut_screen_text import Reader, cap_height, compile_patterns, matches, merge, punch_in, spans
from uppercut_screen_text.reader import Line


TAILNET = "ts" + ".net"  # joined, so no scanner takes this file for a real host


def found(text, *expressions):
    return [m["pattern"] for m in matches([Line(text, (0, 0, 10, 10), 1.0)], compile_patterns(expressions))]


@pytest.mark.parametrize("text", [
    "http://localhost:5173", "Iocalhost", "127.0.0.1:8080", "0.0.0.0", "[::1]:3000", "10.1.2.3", "192.168.1.42",
    "172.31.0.9", "169.254.10.1", "100.101.102.103", "192. 168,1 .4", "box.tail4f2a." + TAILNET, "boxtail4f2a.tsnet"])
def test_private_network_text_is_found(text):
    assert found(text)


@pytest.mark.parametrize("text", [
    "https://example.com", "8.8.8.8", "version 10.0.26300", "1.10.2.3.4", "100.200.1.1", "172.32.0.1",
    "events.network", "12,500 views"])
def test_public_text_passes(text):
    assert not found(text)


def test_a_listed_phrase_matches_without_its_spaces_and_across_two_lines():
    assert found("Runofshow: part 4", "Run of show") == ["Run of show"]
    lines = [Line("Run of", (0, 0, 10, 10), 1.0), Line("show", (20, 0, 40, 10), 1.0)]
    (match,) = matches(lines, compile_patterns(["Run of show"]))
    assert match["box"] == [0, 0, 40, 10]


def test_a_bad_expression_is_named():
    with pytest.raises(ValueError, match="bad regular expression '\\('"):
        compile_patterns(["("])


@pytest.mark.parametrize("size", [640, 1080, 1920, 2160, 3840])
def test_tiles_cover_the_frame_and_overlap(size):
    tiles = spans(size, 570, 60)
    assert tiles[0][0] == 0 and tiles[-1][0] + tiles[-1][1] == size
    assert all(a + la - b >= 60 for (a, la), (b, _) in zip(tiles, tiles[1:]))


def test_an_unchanged_tile_is_not_read_again_and_a_changed_one_is():
    calls = []
    reader = Reader(engine=lambda tile: calls.append(1) or [])
    frame = np.zeros((1080, 1920), np.uint8)
    frame[10:30, 10:200] = 255
    frame[700:720, 1500:1700] = 255
    reader(frame)
    first = len(calls)
    reader(frame.copy())
    assert len(calls) == first
    frame = frame.copy()
    frame[900:920, 1500:1700] = 200
    reader(frame)
    assert len(calls) == first + 1


def test_cap_height_and_the_punch_in_that_reaches_the_floor():
    frame = np.full((200, 400), 20, np.uint8)
    frame[50:80, 100:104] = 230  # an ascender 30 px tall
    frame[62:80, 110:160] = 230  # the body of the word
    frame[80:88, 130:133] = 230  # a descender
    assert cap_height(frame, (90, 40, 170, 95)) == 30
    x, y, w, h = punch_in((1400, 500, 2100, 550), 26, 28, 1024, (3840, 2160))
    assert 26 * 1024 / w >= 28 and x <= 1400 and x + w >= 2100 and abs(w / h - 16 / 9) < 0.02
    assert punch_in((1400, 500, 2400, 550), 26, 28, 1024, (3840, 2160)) is None  # the words would be cut
    assert punch_in((1400, 500, 2100, 550), 10, 28, 1024, (3840, 2160)) is None  # past 1.5 times


def test_merge_joins_touching_windows():
    assert merge([(3, 4), (1, 2), (1.5, 2.5)]) == [[1, 2.5], [3, 4]]


def test_a_pattern_file_saved_with_a_byte_order_mark_keeps_its_first_word(tmp_path):
    from uppercut_screen_text import load_patterns

    path = tmp_path / "privacy.txt"
    path.write_text("Zebra Street\nSecond Name\n", encoding="utf-8-sig")
    assert [c.name for c in load_patterns(path, private_network=False)][0] == "Zebra Street"
