"""Headless Qt tests for the tray UI: icon tinting/caching/fallback, the flyout's
multi-agent painting, and TrayApp's state -> icon/tooltip mapping.

`QT_QPA_PLATFORM=offscreen` must be set before PySide6 is ever imported (by this
module or anything it imports), so it happens as the very first thing here, ahead
of even `pytest.importorskip`.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import threading
import time
import types

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest

pytest.importorskip("PySide6")

from PySide6 import QtCore, QtGui, QtWidgets  # noqa: E402

import tintaview.ui.tray as tray_mod  # noqa: E402
import tintaview.ui.workers as workers_mod  # noqa: E402
from tintaview.core import usercmd  # noqa: E402
from tintaview.core.config import Config  # noqa: E402
from tintaview.install import win_identity  # noqa: E402
from tintaview.stats.model import UsageResult, UsageRow  # noqa: E402
from tintaview.ui import console_setup, icons, tray_backend  # noqa: E402
from tintaview.ui.flyout import HEADER_H, Flyout  # noqa: E402
from tintaview.ui.tray import TrayApp  # noqa: E402


@pytest.fixture(scope="module")
def qapp():
    app = QtWidgets.QApplication.instance()
    if app is None:
        app = QtWidgets.QApplication([])
    return app


# --------------------------------------------------------------------------- icons


def test_state_icon_tints_the_mark(qapp):
    icon = icons.state_icon((10, 20, 200), size=64)
    assert not icon.isNull()

    image = icon.pixmap(64, 64).toImage()
    found = False
    for y in range(image.height()):
        for x in range(image.width()):
            color = image.pixelColor(x, y)
            if color.alpha() == 255:
                assert (color.red(), color.green(), color.blue()) == (10, 20, 200)
                found = True
                break
        if found:
            break
    assert found, "expected at least one fully-opaque tinted pixel"


def test_state_icon_is_cached(qapp):
    a = icons.state_icon((1, 2, 3), size=48)
    b = icons.state_icon((1, 2, 3), size=48)
    assert a is b


def test_state_icon_cache_ignores_the_size_argument(qapp):
    """`size` used to be part of the cache key while contributing nothing to the drawing:
    every icon carries all of TRAY_ICON_SIZES, so two calls that differed only in `size`
    rendered the same nine pixmaps twice and stored them twice."""
    assert icons.state_icon((4, 5, 6), size=16) is icons.state_icon((4, 5, 6), size=256)
    assert icons.brand_icon(16) is icons.brand_icon(256)


def test_state_icon_needs_no_asset_on_disk(qapp, monkeypatch, tmp_path):
    """The mark is drawn, not loaded — there is no PNG behind the status icons at all.

    (This replaced a test that monkeypatched `asset_path` to "force the procedural
    fallback": both the silhouette PNGs and the fallback burst it selected are gone, so
    the test was asserting the drawn path either way while claiming otherwise.)
    """
    monkeypatch.setattr(icons, "asset_path", lambda name: tmp_path / "missing" / name)

    icon = icons.state_icon((250, 60, 60), size=77)
    assert not icon.isNull()

    image = icon.pixmap(64, 64).toImage()
    # Spoke 0 points straight up from the centre — sample a point along it, safely
    # between MARK_INNER and MARK_OUTER, and expect it filled with the tint.
    x = 32
    y = int(32 - 64 * (icons.MARK_INNER + icons.MARK_OUTER) / 2)
    color = image.pixelColor(x, y)
    assert color.alpha() > 0
    assert (color.red(), color.green(), color.blue()) == (250, 60, 60)


# --------------------------------------------------------------------------- flyout


def _sample_results() -> dict[str, UsageResult]:
    ok = UsageResult(
        agent="claude",
        header="Your usage limits · Max",
        rows=[
            UsageRow(label="5-hour limit", pct=42.0, right="Resets in 3h",
                     severity="normal", kind="limit"),
            UsageRow(label="Weekly limit", pct=91.0, right="Resets in 2d",
                     severity="critical", kind="limit"),
        ],
    )
    broken = UsageResult(agent="cursor", error="Cursor not signed in.")
    return {"claude": ok, "cursor": broken}


def test_flyout_set_results_resizes_and_paints(qapp):
    flyout = Flyout()
    empty_height = flyout.height()

    flyout.set_results(_sample_results())
    assert flyout.height() > empty_height  # two sections' worth of content added

    pixmap = QtGui.QPixmap(flyout.size())
    flyout.render(pixmap)  # must not raise
    assert not pixmap.isNull()


def test_flyout_row_label_yields_to_the_right_hand_text(qapp):
    """A long label must be elided into the space the right-hand text leaves, not drawn
    over the top of it.

    Both used to be drawn into the same full-width rect, left- and right-aligned, which
    only works while the two are short enough not to meet — translated labels and reset
    times overprinted each other mid-row (Russian's "Сброс через 3 ч 11 мин" is a third
    wider than the English wording).
    """
    flyout = Flyout()
    flyout.set_results({
        "claude": UsageResult(
            agent="claude",
            rows=[UsageRow(label="A label far too long to fit beside its own reset time",
                            pct=50.0, right="Resets in 3 hr 11 min", severity="normal",
                            kind="limit")],
        )
    })
    pixmap = QtGui.QPixmap(flyout.size())
    flyout.render(pixmap)  # must not raise
    assert not pixmap.isNull()


def _estimate_rows():
    return [
        UsageRow(label="Est. 5-hour", pct=0.0, right="152.31M tokens · ~$87.82",
                 show_pct=False, kind="info"),
        UsageRow(label="Est. this week", pct=0.0, right="295.40M tokens · ~$211.72",
                 show_pct=False, kind="info"),
    ]


def test_flyout_draws_the_estimate_under_the_official_rows(qapp):
    """The local estimate is a second block, not a replacement for the first.

    It used to arrive as `rows` only when the endpoint had failed, and since the flyout
    draws the agent's display name rather than the provider's `header`, the sentence
    saying "estimate (official % unavailable)" never reached the screen — a local guess
    and an official percentage looked identical.
    """
    from tintaview.ui.flyout import ESTIMATE_GAP, _rows_height

    flyout = Flyout()
    official = [UsageRow(label="5-hour limit", pct=14.0, right="Resets in 1 hr 24 min",
                          kind="limit")]

    flyout.set_results({"claude": UsageResult(agent="claude", rows=official)})
    without = flyout.height()

    flyout.set_results({"claude": UsageResult(agent="claude", rows=official,
                                               estimate=_estimate_rows())})
    sections, _ = flyout._layout()
    section = sections[0]

    assert flyout.height() == without + int(ESTIMATE_GAP + _rows_height(_estimate_rows()))
    # Below the official block, not interleaved with it.
    assert section.estimate_at >= section.rows_at + _rows_height(official)
    pixmap = QtGui.QPixmap(flyout.size())
    flyout.render(pixmap)
    assert not pixmap.isNull()


def test_flyout_draws_the_burn_rate_under_everything_else(qapp):
    """The projection is a footnote to the rows, not a heading over them — and it
    disappears with them when the section is collapsed, the same as a staleness notice.
    """
    from tintaview.ui.flyout import REASON_LINE_H, TREND_GAP

    flyout = Flyout()
    official = [UsageRow(label="5-hour limit", pct=62.0, kind="limit")]
    flyout.set_results({"claude": UsageResult(agent="claude", rows=official)})
    without = flyout.height()

    trend = "At this pace, 5-hour limit empties in ~40 min."
    flyout.set_results({"claude": UsageResult(agent="claude", rows=official, trend=trend)})
    sections, _ = flyout._layout()
    section = sections[0]

    # Wrapped, not compared line for line: how many lines the sentence takes depends on
    # the platform's default UI font (on Windows it takes two), so what must hold
    # everywhere is that the whole sentence is there and the section grew by exactly the
    # lines it produced.
    assert " ".join(section.trend_lines) == trend
    assert section.trend_at >= section.rows_at
    assert flyout.height() == without + int(
        TREND_GAP + REASON_LINE_H * len(section.trend_lines)
    )
    pixmap = QtGui.QPixmap(flyout.size())
    flyout.render(pixmap)
    assert not pixmap.isNull()

    flyout._collapsed.add("claude")
    flyout.set_results({"claude": UsageResult(agent="claude", rows=official, trend=trend)})
    sections, _ = flyout._layout()
    assert sections[0].trend_lines == []


def test_flyout_shows_an_error_and_the_estimate_at_once(qapp):
    """The case the whole arrangement exists for: the endpoint is unreachable, so the
    percentages are gone, but the local token numbers are still perfectly good. An
    errored section could previously hold only a reason line."""
    flyout = Flyout()
    flyout.set_results({"claude": UsageResult(
        agent="claude",
        error="Not signed in to Claude Code — current usage can't be shown.",
        error_kind="auth",
        estimate=_estimate_rows(),
    )})
    sections, _ = flyout._layout()
    section = sections[0]

    assert section.reason_lines           # the remedy sentence
    assert section.result.estimate        # and the numbers, under it
    assert section.collapsible            # a body worth hiding, where before there was none
    assert section.estimate_at > section.rows_top
    pixmap = QtGui.QPixmap(flyout.size())
    flyout.render(pixmap)
    assert not pixmap.isNull()


def test_collapsing_leaves_only_the_header(qapp):
    """Collapsed is the compact line — the failure reason folds away with the rows, as
    the user asked, so every collapsed card in the panel looks the same."""
    flyout = Flyout()
    flyout.set_results({"claude": UsageResult(
        agent="claude", error="Not signed in.", error_kind="auth",
        estimate=_estimate_rows(),
    )})
    expanded = flyout.height()

    flyout._toggle("claude")
    sections, _ = flyout._layout()

    assert sections[0].collapsed
    assert sections[0].reason_lines == []
    assert sections[0].height == HEADER_H
    assert flyout.height() < expanded


def test_an_error_only_section_can_be_collapsed(qapp):
    """The reported case: a Cursor section holding nothing but "Not signed in" had no
    chevron, so it was the one card that could not be folded to its header."""
    flyout = Flyout()
    flyout.set_results({"cursor": UsageResult(
        agent="cursor", error="Not signed in to Cursor.", error_kind="auth")})
    sections, _ = flyout._layout()
    assert sections[0].collapsible
    assert sections[0].reason_lines

    flyout._toggle("cursor")
    sections, _ = flyout._layout()

    assert sections[0].collapsed
    assert sections[0].height == HEADER_H


def test_an_estimate_only_section_needs_no_error_line(qapp):
    """Codex on API-key auth has no official percentages and nothing has failed — the
    section is the estimate block alone, with no "no usage data" line invented for it."""
    flyout = Flyout()
    flyout.set_results({"codex": UsageResult(agent="codex", source="activity",
                                              estimate=_estimate_rows())})
    sections, _ = flyout._layout()

    assert sections[0].reason_lines == []
    assert sections[0].collapsible
    pixmap = QtGui.QPixmap(flyout.size())
    flyout.render(pixmap)
    assert not pixmap.isNull()


def test_flyout_draws_a_staleness_notice_above_cached_rows(qapp):
    """A cached substitution old enough to mislead says so, in the same muted slot a
    failure reason uses. `source == "cache"` has never been visible anywhere — the
    flyout draws the agent's display name, not the provider's `header` — so day-old
    numbers were pixel-identical to live ones."""
    flyout = Flyout()
    rows = [UsageRow(label="Cursor Models", pct=62.0, right="Resets 20 Sep", kind="limit")]

    flyout.set_results({"cursor": UsageResult(agent="cursor", rows=rows, source="cache")})
    silent = flyout.height()

    flyout.set_results({"cursor": UsageResult(
        agent="cursor", rows=rows, source="cache",
        notice="Couldn't refresh — usage from 30 hr ago.")})
    sections, _ = flyout._layout()

    assert sections[0].reason_lines          # the notice, wrapped like a reason
    assert sections[0].result.rows           # and the real rows still drawn under it
    assert flyout.height() > silent
    pixmap = QtGui.QPixmap(flyout.size())
    flyout.render(pixmap)
    assert not pixmap.isNull()


def test_collapsing_hides_a_staleness_notice_with_its_rows(qapp):
    """A notice qualifies the rows underneath it. Collapsed, those rows are gone and it
    qualifies nothing — and a collapsed section still trailing a line of text looks
    broken beside its collapsed neighbours."""
    flyout = Flyout()
    flyout.set_results({"cursor": UsageResult(
        agent="cursor",
        rows=[UsageRow(label="Cursor Models", pct=62.0, kind="limit")],
        source="cache", notice="Couldn't refresh — usage from 23 hr ago.")})

    flyout._toggle("cursor")
    sections, _ = flyout._layout()

    assert sections[0].collapsed
    assert sections[0].reason_lines == []
    # Nothing below the header at all: a collapsed section is exactly one line.
    assert sections[0].height == HEADER_H


def test_an_error_outranks_a_notice(qapp):
    """Both occupy the one muted line. A result carrying an error has no trustworthy
    rows at all, so its reason is the more urgent of the two."""
    flyout = Flyout()
    flyout.set_results({"cursor": UsageResult(
        agent="cursor", error="Not signed in to Cursor.", notice="Stale.")})
    sections, _ = flyout._layout()

    assert sections[0].reason_lines == ["Not signed in to Cursor."]


def test_flyout_wraps_a_long_failure_reason_onto_extra_lines(qapp):
    """An errored section is sized for however many lines its reason wrapped onto.

    It used to get exactly one, elided — which for the reason that matters most cut
    the remedy off: "Claude Code login expired — current usage can't be shown. Run
    `claude` to sign in again." does not survive 380px on one line, and the half that
    gets lost is the half telling the user how to fix it.
    """
    from tintaview.ui.flyout import REASON_LINE_H

    long_reason = ("Claude Code login expired — current usage can't be shown. "
                    "Run `claude` to sign in again.")
    flyout = Flyout()

    flyout.set_results({"claude": UsageResult(agent="claude", error="Short.")})
    one_line = flyout.height()
    sections, _ = flyout._layout()
    assert len(sections[0].reason_lines) == 1

    flyout.set_results({"claude": UsageResult(agent="claude", error=long_reason)})
    sections, _ = flyout._layout()
    lines = sections[0].reason_lines
    assert len(lines) > 1
    # The card grew by exactly the extra lines, so nothing is drawn past its own
    # section (`_layout` sizes from the same list `paintEvent` draws).
    assert flyout.height() == one_line + int((len(lines) - 1) * REASON_LINE_H)
    # Wrapped on word boundaries, with the whole sentence — remedy included — intact.
    # Deliberately no assertion on *how many* lines that took: it depends on the system
    # font, and pinning it is what made an earlier version of this test pass here and
    # fail on a CI runner whose font fits half as many characters per line.
    assert not any(line.endswith("…") for line in lines)
    assert " ".join(lines) == long_reason
    assert not any(line.startswith("—") for line in lines)  # no dangling em dash

    pixmap = QtGui.QPixmap(flyout.size())
    flyout.render(pixmap)  # must not raise
    assert not pixmap.isNull()


def test_every_locale_auth_message_renders_complete(qapp):
    """The auth reasons are the only ones a user has to *act* on, so an elided one is
    a bug: what gets cut is always the tail, and the tail is the remedy.

    Asserts completeness, never a line count — the line count is a property of the
    system font, and the previous version of this test pinned it and so passed on the
    machine it was written on while clipping "Run `claude` to sign in again" on a CI
    runner. What has to hold everywhere is that the whole sentence is on screen and the
    section was sized for exactly the lines it took.
    """
    from tintaview import i18n
    from tintaview.ui.flyout import REASON_LINE_H, REASON_MAX_CHARS

    keys = ("usage.claude.error.login_expired", "usage.cursor.error.not_signed_in")
    flyout = Flyout()
    try:
        for code in i18n.LANGUAGE_CODES:
            i18n.set_language(code)
            for key in keys:
                reason = i18n.t(key)
                # Short enough that `_truncate_reason` can never touch it — the one
                # thing about these strings that is under the catalogue's control.
                assert len(reason) <= REASON_MAX_CHARS, (code, key, len(reason))

                flyout.set_results({"claude": UsageResult(agent="claude", error=reason)})
                sections, _ = flyout._layout()
                lines = sections[0].reason_lines
                assert not any(line.endswith("…") for line in lines), (code, key, lines)
                assert " ".join(lines) == " ".join(reason.split()), (code, key, lines)
                # Sized for those exact lines, so the last one can't be half-drawn.
                assert sections[0].height == HEADER_H + len(lines) * REASON_LINE_H
                flyout.render(QtGui.QPixmap(flyout.size()))
    finally:
        i18n.set_language("en")


class _WideMetrics:
    """`QFontMetrics` for a font far wider than the one this was developed against.

    Reproduces the condition that broke this in CI: a Windows runner whose default font
    fit ~25 characters into the card's 344px where the development machine's fit ~50.
    `_wrap_reason` takes its metrics as an argument precisely so this is testable
    without a second font installed.
    """

    def __init__(self, px_per_char: float = 14.0) -> None:
        self._px = px_per_char

    def horizontalAdvance(self, text: str) -> int:
        return int(len(text) * self._px)

    def elidedText(self, text: str, _mode, width: int) -> str:
        if self.horizontalAdvance(text) <= width:
            return text
        return text[: max(0, int(width / self._px) - 1)] + "…"


def test_auth_messages_survive_a_font_twice_as_wide(qapp):
    """Every locale's auth reason must arrive complete however wide the system font.

    The regression this pins: with a cap on lines, three lines fitted the English
    sentence at the development machine's metrics and cut it to "Run `claude` to si…"
    at these — losing the remedy in every language on any machine with a wider font.
    Bounding characters instead of lines is what makes the outcome font-independent.
    """
    from tintaview import i18n
    from tintaview.ui.flyout import CARD_W, PAD, _wrap_reason

    width = float(CARD_W - 2 * PAD)
    keys = ("usage.claude.error.login_expired", "usage.cursor.error.not_signed_in")
    try:
        for code in i18n.LANGUAGE_CODES:
            i18n.set_language(code)
            for key in keys:
                reason = i18n.t(key)
                for px_per_char in (7.0, 14.0, 21.0):  # normal, the runner, worse still
                    lines = _wrap_reason(reason, _WideMetrics(px_per_char), width)
                    assert not any(line.endswith("…") for line in lines), (code, key, px_per_char)
                    assert " ".join(lines) == " ".join(reason.split()), (code, key, px_per_char)
                    assert not any(line.startswith("—") for line in lines), (code, key, lines)
    finally:
        i18n.set_language("en")


def test_flyout_truncates_a_runaway_detail_reason(qapp):
    """`…error.unavailable` quotes an exception repr, which has no length bound — so
    the card cannot be allowed to grow with it. That is what `REASON_MAX_CHARS` caps,
    and it is the only thing that gets elided."""
    from tintaview.ui.flyout import REASON_MAX_CHARS

    runaway = "Claude usage unavailable: " + "URLError(TimeoutError('timed out')) " * 60
    assert len(runaway) > 10 * REASON_MAX_CHARS  # the case this guards against

    flyout = Flyout()
    flyout.set_results({"claude": UsageResult(agent="claude", error=runaway)})
    sections, _ = flyout._layout()
    lines = sections[0].reason_lines

    assert lines[-1].endswith("…")
    shown = " ".join(lines)
    assert len(shown) <= REASON_MAX_CHARS + 1  # + the ellipsis
    assert shown.startswith("Claude usage unavailable:")
    flyout.render(QtGui.QPixmap(flyout.size()))


def test_flyout_words_a_rows_reset_time_when_it_paints(qapp, monkeypatch):
    """The paint path must derive the right-hand text from `reset_at`, not read a
    sentence out of `right`.

    This is the wiring, and the wiring is what would silently regress: reverting this
    one line to `row.right` gives back a countdown frozen at fetch time, which looks
    perfectly fine on screen right after a poll and lies from then on.
    """
    from tintaview.stats import format as fmt
    from tintaview.ui import flyout as flyout_mod

    calls: list[tuple[float, str]] = []
    monkeypatch.setattr(flyout_mod.fmt, "reset_row_text",
                         lambda reset_at, style: calls.append((reset_at, style)) or "Resets soon")

    reset_at = time.time() + 3600
    flyout = Flyout()
    flyout.set_results({"claude": UsageResult(agent="claude", rows=[
        UsageRow(label="5-hour limit", pct=42.0, reset_at=reset_at,
                  reset_style=fmt.RESET_RELATIVE, kind="limit"),
        # A row with no instant must not be routed through the reset wording at all.
        UsageRow(label="Other Models", pct=1.5, right="$20.00 included", kind="limit"),
    ])})
    flyout.render(QtGui.QPixmap(flyout.size()))

    assert calls == [(reset_at, fmt.RESET_RELATIVE)]


def test_flyout_paints_in_every_language(qapp):
    """Smoke test: no language may break the paint path (a missing catalogue key renders
    as the key, which is ugly but must never be an exception mid-`paintEvent`)."""
    from tintaview import i18n

    flyout = Flyout()
    try:
        for code in i18n.LANGUAGE_CODES:
            i18n.set_language(code)
            flyout.set_results(_sample_results())
            pixmap = QtGui.QPixmap(flyout.size())
            flyout.render(pixmap)
            assert not pixmap.isNull()
            flyout.set_results({})  # the "No agents enabled." path, also translated
            flyout.render(QtGui.QPixmap(flyout.size()))
    finally:
        i18n.set_language("en")


def test_flyout_handles_empty_results(qapp):
    flyout = Flyout()
    flyout.set_results({})
    pixmap = QtGui.QPixmap(flyout.size())
    flyout.render(pixmap)
    assert not pixmap.isNull()


def test_flyout_show_near_positions_above_the_anchor(qapp):
    flyout = Flyout()
    flyout.set_results(_sample_results())
    anchor = QtCore.QPoint(500, 500)

    flyout.show_near(anchor)

    assert flyout.pos().y() == anchor.y() - flyout.height() - 12
    flyout.hide()


def test_flyout_repositions_immediately_after_collapsing_a_section(qapp):
    """Collapsing/expanding a section changes the card's height; the card must
    re-anchor to the same point immediately rather than only being correctly placed
    the next time it happens to be reopened (see Flyout.show_near)."""
    flyout = Flyout()
    flyout.set_results(_sample_results())
    anchor = QtCore.QPoint(500, 500)
    flyout.show_near(anchor)
    height_before = flyout.height()

    flyout._toggle("claude")

    assert flyout.height() < height_before
    assert flyout.pos().y() == anchor.y() - flyout.height() - 12
    flyout.hide()


# --------------------------------------------------------------------------- tray


class _FakeServer:
    """Stands in for a StatusServer: exposes only what TrayApp actually reads."""

    def __init__(self) -> None:
        self.url = "http://127.0.0.1:0"
        self._payload: dict = {"effective": "none", "agents": {}, "count": 0}

    def set(self, payload: dict) -> None:
        self._payload = payload

    def state_payload(self) -> dict:
        return self._payload


@pytest.fixture
def tray(qapp, monkeypatch, tmp_path):
    # Isolate config.save()'s target file from the developer's real ~/.tintaview.
    monkeypatch.setenv("TINTAVIEW_HOME", str(tmp_path))
    # No real stats fetching here — TrayApp's state handling is what's under test,
    # and a real StatsService would hit disk/network from a background thread with
    # no way to await or clean it up in a synchronous test.
    monkeypatch.setattr(tray_mod.StatsWorker, "fetch", lambda self: None)
    # Same reasoning: the startup update check is real network I/O on a background
    # thread, which every other tray test would otherwise trigger unattended.
    monkeypatch.setattr(workers_mod.UpdateCheckWorker, "fetch", lambda self: None)
    # And the startup hook check, which would read the developer's own agent configs
    # (and on a WSL-split box call wsl.exe). Its worker is exercised directly below.
    monkeypatch.setattr(tray_mod.HookCheckWorker, "fetch", lambda self: None)
    # The live GNOME session would otherwise hand the real panel icon to every
    # anchor test, and the mocked Qt rectangle would never be consulted.
    monkeypatch.setattr(tray_mod, "_shell_tray_geometry", lambda: QtCore.QRect())

    cfg = Config()
    cfg.enabled_agents = ["claude", "codex"]
    server = _FakeServer()
    app_instance = TrayApp(cfg, server, qapp)
    yield app_instance, server
    app_instance.state_timer.stop()
    app_instance.usage_timer.stop()
    app_instance.blink_timer.stop()
    app_instance.anim_timer.stop()
    app_instance.tray.hide()


def test_tray_reflects_idle_working_confirm_none(tray):
    app_instance, server = tray
    confirm_rgb = Config().colors.rgb("confirm")

    server.set({
        "effective": "idle",
        "agents": {"claude": {"effective": "idle", "count": 1},
                   "codex": {"effective": "none", "count": 0}},
        "count": 1,
    })
    app_instance._poll_state()
    idle_icon = app_instance.tray.icon().cacheKey()
    # The tooltip is a single aggregate count, not one line per agent: a per-agent
    # breakdown is unbounded as more agents are enabled (that used to overflow
    # Windows' tray tooltip buffer outright) and duplicates the flyout's per-agent
    # status dots, so it isn't repeated here.
    assert app_instance.tray.toolTip() == "1 active session"
    assert not app_instance.blink_timer.isActive()

    server.set({
        "effective": "working",
        "agents": {"claude": {"effective": "working", "count": 2},
                   "codex": {"effective": "none", "count": 0}},
        "count": 2,
    })
    app_instance._poll_state()
    working_icon = app_instance.tray.icon().cacheKey()
    assert app_instance.tray.toolTip() == "2 active sessions"
    assert working_icon != idle_icon

    server.set({
        "effective": "confirm",
        "agents": {"claude": {"effective": "confirm", "count": 1},
                   "codex": {"effective": "none", "count": 0}},
        "count": 1,
    })
    app_instance._poll_state()
    assert app_instance.tray.toolTip() == "1 active session"
    assert app_instance.blink_timer.isActive()
    assert app_instance.tray.icon().cacheKey() == icons.state_icon(confirm_rgb, 128).cacheKey()
    assert app_instance.tray.icon().cacheKey() != working_icon

    server.set({"effective": "none", "agents": {}, "count": 0})
    app_instance._poll_state()
    assert not app_instance.blink_timer.isActive()
    assert app_instance.tray.toolTip() == "No active sessions"
    # "no session" is the mark in the LOGO's colours, not a fourth status tint: at rest
    # the tray is just the TintaView logo, and any single-colour icon means something is
    # happening. It shares the status icons' geometry exactly, so it still reads as the
    # same mark rather than a different icon.
    assert app_instance.tray.icon().cacheKey() == icons.brand_icon(128).cacheKey()
    none_rgb = app_instance._cfg.colors.rgb("none")
    assert app_instance.tray.icon().cacheKey() != icons.state_icon(none_rgb, 128).cacheKey()


def test_tray_tooltip_stays_a_short_aggregate_regardless_of_enabled_agent_count(tray):
    # A one-line-per-agent tooltip grows with every agent TintaView adds support for
    # (JetBrains and Copilot already joined the original three) and eventually overflows
    # Windows' tray tooltip buffer outright. The aggregate count has no such ceiling:
    # it's the same short string whether one agent is enabled or five.
    app_instance, server = tray
    app_instance._cfg.enabled_agents = ["claude", "codex", "cursor", "jetbrains", "copilot"]
    server.set({
        "effective": "idle",
        "agents": {"claude": {"effective": "idle", "count": 1}},
        "count": 1,
    })
    app_instance._poll_state()
    assert app_instance.tray.toolTip() == "1 active session"


def test_tray_sound_toggle_persists(tray, tmp_path):
    app_instance, _ = tray
    actions = app_instance._menu.actions()
    sound_action = next(a for a in actions if a.text() == "Sound on confirm")
    assert sound_action.isChecked() is False

    sound_action.trigger()  # toggles the checkbox and fires `toggled`

    assert app_instance._cfg.ui.chime_on_confirm is True
    assert (tmp_path / "config.toml").exists()


class _FakeKeepAwake:
    def __init__(self):
        self.calls = []
        self.active = False

    def acquire(self):
        self.calls.append(True)
        self.active = True
        return True

    def release(self):
        self.calls.append(False)
        self.active = False

    def set(self, on):
        self.calls.append(on)
        self.active = on
        return on


def test_keep_awake_shield_follows_the_toggle_in_every_state(tray, monkeypatch):
    """The shield is drawn over whatever the tray shows — logo, pulse or blink — while
    the request is held, and goes away again when it is released."""
    app_instance, server = tray
    fake = _FakeKeepAwake()
    app_instance._keep_awake = fake
    badged: list = []
    real = tray_mod.icons.keep_awake_icon
    monkeypatch.setattr(tray_mod.icons, "keep_awake_icon",
                        lambda icon: badged.append(icon) or real(icon))

    for status in ("idle", "working", "confirm"):
        server.set({"effective": status, "count": 1, "agents": {}})
        app_instance._poll_state()
    assert badged == []  # off: icons exactly as before

    fake.set(True)
    for status in ("idle", "working", "confirm"):
        server.set({"effective": status, "count": 1, "agents": {}})
        app_instance._poll_state()
        if status == "working":
            app_instance._update_anim_icon()
        if status == "confirm":
            app_instance._on_blink()  # the dim half of the blink keeps it too
    assert len(badged) >= 4

    badged.clear()
    fake.set(False)
    server.set({"effective": "idle", "count": 1, "agents": {}})
    app_instance._poll_state()
    assert badged == []


def test_toggling_keep_awake_repaints_the_icon_at_once(tray):
    app_instance, server = tray
    fake = _FakeKeepAwake()
    app_instance._keep_awake = fake
    server.set({"effective": "idle", "count": 1, "agents": {}})
    app_instance._poll_state()
    before = app_instance.tray.icon().cacheKey()

    app_instance._set_keep_awake(True)  # no status change at all

    assert app_instance.tray.icon().cacheKey() != before


def test_tray_keep_awake_toggle_acquires_releases_and_persists(tray, tmp_path):
    from tintaview.core.config import load

    app_instance, _ = tray
    fake = _FakeKeepAwake()
    app_instance._keep_awake = fake
    action = next(
        a for a in app_instance._menu.actions() if a.text() == "Keep awake"
    )
    assert action.isChecked() is False

    action.trigger()
    assert fake.calls == [True]
    assert load(tmp_path / "config.toml").ui.keep_awake is True

    action.trigger()
    assert fake.calls == [True, False]
    assert load(tmp_path / "config.toml").ui.keep_awake is False


def test_tray_keep_awake_is_reapplied_at_startup(qapp, monkeypatch, tmp_path):
    """The toggle is remembered, so a tray started with it on holds the request
    straight away rather than waiting for the menu to be touched."""
    monkeypatch.setenv("TINTAVIEW_HOME", str(tmp_path))
    for worker in (tray_mod.StatsWorker, workers_mod.UpdateCheckWorker, tray_mod.HookCheckWorker):
        monkeypatch.setattr(worker, "fetch", lambda self: None)
    fake = _FakeKeepAwake()
    monkeypatch.setattr(tray_mod, "KeepAwake", lambda: fake)
    cfg = Config()
    cfg.ui.keep_awake = True

    app_instance = TrayApp(cfg, _FakeServer(), qapp)
    try:
        assert fake.calls == [True]
        action = next(
            a for a in app_instance._menu.actions() if a.text() == "Keep awake"
        )
        assert action.isChecked() is True
    finally:
        for timer in ("state_timer", "usage_timer", "blink_timer", "anim_timer"):
            getattr(app_instance, timer).stop()
        app_instance.tray.hide()


# --------------------------------------------------------------------------- update check


def test_update_check_worker_emits_only_when_a_newer_release_exists(qapp, monkeypatch):
    from tintaview.install import update as update_mod

    monkeypatch.setattr(update_mod, "latest_release", lambda **kw: {"tag_name": "v9.9.9"})
    worker = workers_mod.UpdateCheckWorker()
    seen = []
    worker.update_available.connect(lambda tag, current: seen.append((tag, current)))

    worker._run()

    assert len(seen) == 1
    tag, current = seen[0]
    assert tag == "9.9.9"


def test_update_check_worker_silent_when_already_current_or_unreachable(qapp, monkeypatch):
    from tintaview import __version__
    from tintaview.install import update as update_mod

    worker = workers_mod.UpdateCheckWorker()
    seen = []
    worker.update_available.connect(lambda tag, current: seen.append((tag, current)))

    monkeypatch.setattr(update_mod, "latest_release", lambda **kw: {"tag_name": f"v{__version__}"})
    worker._run()
    assert seen == []

    monkeypatch.setattr(update_mod, "latest_release", lambda **kw: None)  # network/rate-limit/no-release
    worker._run()
    assert seen == []


def test_tray_runs_update_check_on_start_only_when_enabled(qapp, monkeypatch, tmp_path):
    monkeypatch.setenv("TINTAVIEW_HOME", str(tmp_path))
    monkeypatch.setattr(tray_mod.StatsWorker, "fetch", lambda self: None)
    monkeypatch.setattr(tray_mod.HookCheckWorker, "fetch", lambda self: None)
    calls = []
    monkeypatch.setattr(workers_mod.UpdateCheckWorker, "fetch", lambda self: calls.append(1))

    cfg = Config()
    cfg.update.check = False
    app_instance = TrayApp(cfg, _FakeServer(), qapp)
    try:
        assert calls == []
    finally:
        app_instance.tray.hide()

    cfg2 = Config()
    cfg2.update.check = True
    app_instance2 = TrayApp(cfg2, _FakeServer(), qapp)
    try:
        assert calls == [1]
    finally:
        app_instance2.tray.hide()


def test_tray_shows_a_balloon_when_an_update_is_found(tray, monkeypatch):
    app_instance, _ = tray
    calls = []
    monkeypatch.setattr(
        QtWidgets.QSystemTrayIcon, "showMessage",
        lambda self, title, message, *a, **k: calls.append((title, message)),
    )

    app_instance._updates.on_update_available("9.9.9", "1.0.0")

    assert len(calls) == 1
    title, message = calls[0]
    assert "9.9.9" in message
    assert "1.0.0" in message


def test_tray_balloons_once_when_engine_note_appears(tray, monkeypatch):
    """Silent G HUB refusals surface via /state's engine.note — balloon once per note.

    The balloon is the *only* place the note is shown: the tray tooltip stays the plain
    aggregate session count, with nothing engine- or agent-specific appended to it.
    """
    app_instance, server = tray
    balloons = []
    monkeypatch.setattr(
        QtWidgets.QSystemTrayIcon, "showMessage",
        lambda self, title, message, *a, **k: balloons.append((title, message)),
    )

    note = "G HUB is ignoring lighting commands — check Integrations"
    payload = {
        "effective": "idle",
        "agents": {"claude": {"effective": "idle", "count": 1},
                   "codex": {"effective": "none", "count": 0}},
        "count": 1,
        "engine": {"name": "ghub", "active": True, "note": note},
    }
    server.set(payload)
    app_instance._poll_state()
    assert len(balloons) == 1
    assert note in balloons[0][1]
    # A pending note must not leak into the tooltip — it is the aggregate count, only.
    assert app_instance.tray.toolTip() == "1 active session"

    # Same note again must not re-balloon; clearing it resets the latch.
    app_instance._poll_state()
    assert len(balloons) == 1

    cleared = dict(payload)
    cleared["engine"] = {"name": "ghub", "active": True, "note": None}
    server.set(cleared)
    app_instance._poll_state()
    assert app_instance.tray.toolTip() == "1 active session"

    server.set(payload)
    app_instance._poll_state()
    assert len(balloons) == 2


def test_mark_is_bold_but_keeps_its_shape(qapp):
    """The icon must read at tray sizes without losing the logo's proportions.

    Both failure modes have happened. The artwork's own capsules are thin enough that at
    16px the status colour reads as a smudge; and emboldening it by fattening the
    capsules turned the burst into a flower — the mark's character is eight *long, slim*
    capsules (4.4x longer than wide in the artwork) around an open centre.
    """
    import math

    from tintaview.ui import icons

    for size in (16, 20, 24, 32):
        img = icons._draw_mark((255, 0, 19), size).toImage()
        painted = sum(
            1 for y in range(img.height()) for x in range(img.width())
            if img.pixelColor(x, y).alpha() > 32
        )
        coverage = painted / (size * size)
        assert 0.20 < coverage < 0.70, f"{size}px coverage {coverage:.0%} — too faint or a blob"

        # The open centre is the mark, not incidental whitespace.
        assert img.pixelColor(size // 2, size // 2).alpha() < 128, f"{size}px: centre closed up"

    # Long and slim, never stubby: this ratio is what separates the burst from a flower.
    length = icons.MARK_OUTER - icons.MARK_INNER
    assert length / icons.MARK_CAPSULE_WIDTH >= 3.0, "capsules got too fat"

    # All eight spokes are capsules; the dot is a NINTH element beyond the ring, not a
    # spoke replaced by a dot.
    assert icons.MARK_SPOKES == 8
    assert icons.MARK_DOT_DISTANCE > icons.MARK_OUTER

    big = icons._draw_mark((255, 255, 255), 256).toImage()
    angle = math.radians(icons.MARK_DOT_ANGLE)

    def alpha_at(fraction: float) -> int:
        x = 128 + math.sin(angle) * 256 * fraction
        y = 128 - math.cos(angle) * 256 * fraction
        return big.pixelColor(int(x), int(y)).alpha()

    assert alpha_at((icons.MARK_INNER + icons.MARK_OUTER) / 2) > 128, "no capsule on the dot's spoke"
    assert alpha_at(icons.MARK_DOT_DISTANCE) > 128, "the accent dot is missing"
    # ...and a clear gap between the capsule's tip and the dot.
    gap = (icons.MARK_OUTER + icons.MARK_DOT_DISTANCE - icons.MARK_DOT_RADIUS) / 2
    assert alpha_at(gap) < 128, "the dot merged into the ring"


def test_brand_mark_shares_the_status_geometry_and_is_multicolour(qapp):
    """The logo mark and the status marks must be the same shape, differing only in colour.

    Loading the gradient PNG for this instead of drawing it is what made the earlier
    attempt look like "a different icon": the artwork's capsules are narrower than
    MARK_CAPSULE_WIDTH, so the idle icon came out visibly thinner than the others.
    """
    from tintaview.ui import icons

    for size in (16, 24, 32):
        brand = icons._draw_mark(None, size, colors=icons.MARK_BRAND_COLORS,
                                 dot_color=icons.MARK_BRAND_DOT).toImage()
        flat = icons._draw_mark((255, 0, 19), size).toImage()

        def opaque(img):
            return {(x, y) for y in range(img.height()) for x in range(img.width())
                    if img.pixelColor(x, y).alpha() > 128}

        # Identical footprint: same capsules, same open centre, same dot.
        assert opaque(brand) == opaque(flat), f"{size}px: brand mark isn't the same shape"

    big = icons._draw_mark(None, 128, colors=icons.MARK_BRAND_COLORS,
                           dot_color=icons.MARK_BRAND_DOT).toImage()
    hues = {
        (c.red(), c.green(), c.blue())
        for y in range(big.height()) for x in range(big.width())
        if (c := big.pixelColor(x, y)).alpha() == 255
    }
    # Three flat zones plus the dot — and each zone must own enough spokes to still be
    # visible at 16px, which is what per-capsule sampled hues failed to do.
    assert icons._BRAND_BLUE in hues
    assert icons._BRAND_GREEN in hues
    assert icons._BRAND_YELLOW in hues
    assert icons.MARK_BRAND_DOT in hues, "the orange accent dot is missing"
    counts = {c: icons.MARK_BRAND_COLORS.count(c) for c in set(icons.MARK_BRAND_COLORS)}
    assert min(counts.values()) >= 2, f"a zone thinner than 2 spokes vanishes at 16px: {counts}"


# --------------------------------------------------------------------------- settings apply


class _FakeController:
    """Only what `TrayApp._apply_settings` and the pause action call on a
    `LightController`."""

    def __init__(self) -> None:
        self.resets = 0
        self.applied: list[str] = []
        self.blinking = False
        self.paused = False

    def reset_engine(self) -> None:
        self.resets += 1

    def apply(self, status: str) -> None:
        self.applied.append(status)

    def set_paused(self, paused: bool) -> None:
        self.paused = paused

    def engine_status(self) -> dict:
        return {"name": "none", "active": False, "note": None, "paused": self.paused}


class _FakeState:
    def __init__(self, effective: str = "idle") -> None:
        self._effective = effective

    def effective(self) -> str:
        return self._effective


@pytest.fixture
def tray_with_controller(tray):
    """The tray fixture's server, plus the controller/state `_apply_settings` refreshes."""
    app_instance, server = tray
    server.controller = _FakeController()
    server.state = _FakeState("working")
    return app_instance, server


def _join_lighting(app_instance, timeout: float = 5.0) -> None:
    """Wait for the engine reset/re-apply `_apply_settings` kicked off.

    That pair is a full engine close + open + paint (a Chroma REST round-trip, an OpenRGB
    snapshot, a G HUB sidecar restart) and no longer runs on the GUI thread, so a test
    asserting on the controller has to wait for it rather than assume it already happened.
    """
    thread = app_instance._lighting_thread
    if thread is not None:
        thread.join(timeout)
        assert not thread.is_alive(), "the lighting refresh thread never finished"


def _accepted_copy(app_instance, **changes) -> Config:
    """A stand-in for what `SettingsDialog.result_cfg` hands back: a deep copy of the
    live config with some fields changed."""
    import copy

    new_cfg = copy.deepcopy(app_instance._cfg)
    for dotted, value in changes.items():
        target = new_cfg
        *path, leaf = dotted.split(".")
        for part in path:
            target = getattr(target, part)
        setattr(target, leaf, value)
    return new_cfg


def test_apply_settings_mirrors_every_field_it_can_write(tray_with_controller):
    """A field that only lands in the dialog's copy is a setting that appears to do
    nothing until the next restart — the exact failure this dialog exists to avoid.

    The list below is hand-written, and that is exactly how `stats.show_estimate`
    slipped through: this test was named "every field" while only ever checking the
    fields someone had remembered to add, so a new dialog control could ship inert and
    still be green. `test_every_stats_field_is_accounted_for` below closes that gap for
    `StatsConfig`, which is where it happened.
    """
    app_instance, _server = tray_with_controller
    new_cfg = _accepted_copy(
        app_instance,
        **{
            "enabled_agents": ["codex"],
            "ui.chime_on_confirm": True,
            "ui.chime_custom": True,
            "ui.chime_sound": "/sounds/ding.ogg",
            "ui.chime_volume": 40,
            "stats.poll_seconds": 90,
            "stats.show_estimate": False,
            "stats.show_trend": False,
            "stats.alert_enabled": False,
            "stats.alert_threshold": 75,
            "stats.alert_command": "notify-send limit",
            "escalation.enabled": False,
            "escalation.after_seconds": 120,
            "escalation.command": "notify-send hi",
            "notify.command": "notify-send done",
            "notify.sound": True,
            "notify.sound_custom": True,
            "notify.sound_file": "/sounds/note.wav",
            "notify.sound_volume": 25,
            "update.check": False,
            "engine.mode": "openrgb",
            "colors.idle": "#010203",
            "colors.device.idle": "#040506",
            "ui.clocks.enabled": True,
            "ui.clocks.clocks": _clock_list(["Europe/Warsaw", "Asia/Kolkata"], False),
            "ui.clocks.format": "12h",
            "ui.network_info": True,
        },
    )

    app_instance._apply_settings(new_cfg)

    cfg = app_instance._cfg
    assert cfg.enabled_agents == ["codex"]
    assert cfg.ui.chime_on_confirm is True
    assert cfg.ui.chime_custom is True
    assert cfg.ui.chime_sound == "/sounds/ding.ogg"
    assert cfg.ui.chime_volume == 40
    assert cfg.stats.poll_seconds == 90
    assert cfg.stats.show_estimate is False
    assert cfg.stats.show_trend is False
    assert cfg.stats.alert_enabled is False
    assert cfg.stats.alert_threshold == 75
    assert cfg.stats.alert_command == "notify-send limit"
    assert cfg.escalation.enabled is False
    assert cfg.escalation.after_seconds == 120
    assert cfg.escalation.command == "notify-send hi"
    assert cfg.notify.command == "notify-send done"
    assert (cfg.notify.sound, cfg.notify.sound_custom) == (True, True)
    assert (cfg.notify.sound_file, cfg.notify.sound_volume) == ("/sounds/note.wav", 25)
    assert cfg.update.check is False
    assert cfg.engine.mode == "openrgb"
    assert cfg.colors.idle == "#010203"
    # The device palette is what the controller actually sends to the hardware.
    assert cfg.colors.device.idle == "#040506"
    assert app_instance.usage_timer.interval() == 90_000
    # The flyout holds this same Config object, so mirroring these is what makes the
    # band appear without a restart.
    assert cfg.ui.clocks.enabled is True
    assert cfg.ui.clocks.format == "12h"
    assert [c.zone for c in cfg.ui.clocks.clocks] == ["Europe/Warsaw", "Asia/Kolkata"]
    assert all(c.show_city is False for c in cfg.ui.clocks.clocks)
    # Copies, not the dialog's own objects — the dialog goes on owning its config.
    assert cfg.ui.clocks.clocks[0] is not new_cfg.ui.clocks.clocks[0]
    assert [c.zone for c in app_instance.flyout._clocks()] == ["Europe/Warsaw", "Asia/Kolkata"]
    assert cfg.ui.network_info is True
    assert app_instance.flyout._cfg.ui.network_info is True


def test_every_stats_field_is_accounted_for():
    """Adding a `StatsConfig` field must break a test until someone decides whether the
    settings dialog writes it — and if it does, mirrors it in `_apply_settings`.

    The mirror is field-by-field because `StatsService`, `StatusServer` and
    `LightController` all hold the live `Config` object, so it cannot simply be
    replaced. That is a reasonable design with one sharp edge: forgetting a line ships
    a control that does nothing. This is the tripwire for that edge.
    """
    from dataclasses import fields

    from tintaview.core.config import StatsConfig

    # Written by SettingsDialog and mirrored in Tray._apply_settings — each is asserted
    # in test_apply_settings_mirrors_every_field_it_can_write above.
    dialog_writes = {"poll_seconds", "show_estimate", "show_trend",
                     "alert_enabled", "alert_threshold", "alert_command"}
    # Not reachable from the dialog at all (config-file only).
    config_file_only = {"enabled"}

    assert {f.name for f in fields(StatsConfig)} == dialog_writes | config_file_only, (
        "StatsConfig changed. If the settings dialog writes the new field, mirror it in "
        "Tray._apply_settings, assert it in the test above and add it to `dialog_writes`; "
        "otherwise add it to `config_file_only`."
    )


def test_every_ui_field_is_accounted_for():
    """The same tripwire for `UIConfig`: the chime fields are read by `_chime` off the
    live config, so one the Sound tab writes but `_apply_settings` forgets would only
    take effect after a restart."""
    from dataclasses import fields

    from tintaview.core.config import UIConfig

    # Written by SettingsDialog and asserted in the mirror test above.
    dialog_writes = {"chime_on_confirm", "chime_custom", "chime_sound", "chime_volume",
                     "language", "clocks", "network_info"}
    # Written by the tray itself (menu toggle, flyout collapse), never by the dialog.
    tray_writes = {"keep_awake", "collapsed_agents"}

    assert {f.name for f in fields(UIConfig)} == dialog_writes | tray_writes, (
        "UIConfig changed. If the settings dialog writes the new field, mirror it in "
        "Tray._apply_settings, assert it in the mirror test and add it to `dialog_writes`."
    )


def test_chime_plays_the_configured_sound(tray, monkeypatch):
    app_instance, _ = tray
    calls = []
    monkeypatch.setattr(tray_mod.sound, "play_chime", lambda *a: calls.append(a))
    ui = app_instance._cfg.ui

    app_instance._chime()  # chime off
    assert calls == []

    ui.chime_on_confirm, ui.chime_custom, ui.chime_sound, ui.chime_volume = (
        True, True, "/s/ding.mp3", 30)
    app_instance._chime()
    assert calls == [(True, "/s/ding.mp3", 30)]


def test_every_escalation_field_is_accounted_for():
    """Same tripwire as `StatsConfig` above, for the escalation settings — and for the
    same reason: every one of them is read off the live `Config` the tray already holds,
    so a field the dialog writes but `_apply_settings` forgets is a control that silently
    does nothing until the next restart."""
    from dataclasses import fields

    from tintaview.core.config import EscalationConfig

    dialog_writes = {"enabled", "after_seconds", "command"}

    assert {f.name for f in fields(EscalationConfig)} == dialog_writes, (
        "EscalationConfig changed. Mirror the new field in Tray._apply_settings, assert "
        "it in test_apply_settings_mirrors_every_field_it_can_write, and list it here."
    )


def test_every_clocks_field_is_accounted_for():
    """The same tripwire as `test_every_stats_field_is_accounted_for`, for
    `ClocksConfig`: every field is written by the dialog's Clocks tab, so adding one
    must fail here until it is also mirrored in `_apply_settings`."""
    from dataclasses import fields

    from tintaview.core.config import ClocksConfig

    # Written by SettingsDialog's Clocks tab and mirrored in Tray._apply_settings —
    # each is asserted in test_apply_settings_mirrors_every_field_it_can_write above.
    dialog_writes = {"enabled", "format", "clocks"}

    assert {f.name for f in fields(ClocksConfig)} == dialog_writes, (
        "ClocksConfig changed. If the settings dialog writes the new field, mirror it in "
        "Tray._apply_settings, assert it in the test above and add it to `dialog_writes`."
    )


def test_every_per_clock_field_is_accounted_for():
    """`ClockConfig` is written a row at a time by `_ClockRow.clock()` and copied whole
    by `_apply_settings`, so a new field reaches the tray for free — but only if the row
    actually sets it. This fails until someone has decided which."""
    from dataclasses import fields

    from tintaview.core.config import ClockConfig

    # Set by SettingsDialog's `_ClockRow` — the country/zone combos and the city box.
    row_writes = {"zone", "show_city"}

    assert {f.name for f in fields(ClockConfig)} == row_writes, (
        "ClockConfig changed. Give `_ClockRow` a control for the new field (and read it "
        "in `_ClockRow.clock()`), then add it to `row_writes`."
    )


def test_apply_settings_switches_the_interface_language(tray_with_controller):
    """A language change has to reach the menu and the tooltip.

    Neither retranslates itself: the menu's action texts were baked in when it was
    built, and the tooltip is only rebuilt on the next state poll — so `_apply_settings`
    rebuilds the menu and re-polls. Without that, picking a language did nothing visible
    until the tray was restarted.
    """
    from tintaview import i18n

    app_instance, _server = tray_with_controller
    try:
        app_instance._apply_settings(_accepted_copy(app_instance, **{"ui.language": "ru"}))

        assert app_instance._cfg.ui.language == "ru"
        assert i18n.current_language() == "ru"
        texts = [a.text() for a in app_instance._menu.actions()]
        assert "Выход" in texts
        assert "Quit" not in texts
        assert app_instance.tray.toolTip() == "Нет активных сессий"
    finally:
        # Global state: the rest of this module asserts English text.
        i18n.set_language("en")


def test_apply_settings_resyncs_the_sound_menu_item(tray_with_controller):
    """The context menu keeps its own check mark for `chime_on_confirm`; left alone it
    starts contradicting the dialog that just changed it."""
    app_instance, _server = tray_with_controller
    assert app_instance._sound_action.isChecked() is False

    app_instance._apply_settings(_accepted_copy(app_instance, **{"ui.chime_on_confirm": True}))

    assert app_instance._sound_action.isChecked() is True


def test_notification_sound_menu_item_saves_and_resyncs(tray_with_controller, monkeypatch):
    """Its own check mark for `notify.sound`: ticking it saves, and the dialog changing
    the same field moves the check mark — without touching the confirm chime."""
    app_instance, _server = tray_with_controller
    saved: list = []
    monkeypatch.setattr("tintaview.core.config.save", lambda cfg: saved.append(cfg.notify.sound))
    action = app_instance._notify_sound_action
    assert action.isChecked() is False
    assert action in app_instance._menu.actions()

    action.setChecked(True)
    assert app_instance._cfg.notify.sound is True
    assert saved == [True]
    assert app_instance._cfg.ui.chime_on_confirm is False

    app_instance._apply_settings(_accepted_copy(app_instance, **{"notify.sound": False}))
    assert action.isChecked() is False
    assert saved == [True]  # the resync itself saves nothing


def test_apply_settings_resync_does_not_resave_config(tray_with_controller, monkeypatch):
    """Setting the check mark must not re-enter `_set_sound` and write the file again."""
    app_instance, _server = tray_with_controller
    saves = []
    monkeypatch.setattr("tintaview.core.config.save", lambda cfg, path=None: saves.append(cfg))

    app_instance._apply_settings(_accepted_copy(app_instance, **{"ui.chime_on_confirm": True}))

    assert saves == []  # the dialog already saved; the tray must not save again


def test_apply_settings_drops_a_disabled_agents_usage_section(tray_with_controller):
    """`_apply_results` merges rather than replaces (a partial fetch must not blank a
    section), so an unticked agent's flyout card has to be dropped here or it lingers
    until the next restart."""
    app_instance, _server = tray_with_controller
    app_instance._apply_results({
        "claude": UsageResult(agent="claude", rows=[UsageRow(label="5-hour", pct=10.0)]),
        "codex": UsageResult(agent="codex", rows=[UsageRow(label="weekly", pct=20.0)]),
    })
    assert set(app_instance._usage_results) == {"claude", "codex"}

    app_instance._apply_settings(_accepted_copy(app_instance, enabled_agents=["claude"]))

    assert set(app_instance._usage_results) == {"claude"}


def test_apply_settings_reorders_the_flyout_sections(tray_with_controller):
    """Dragging an agent up the settings list has to move its flyout card too.

    The flyout renders dict order as section order, and `dict.update` leaves an
    existing key where it already was — so a merge alone kept the *old* order until
    the next restart, which is exactly what the settings list stopped agreeing with.
    """
    app_instance, _server = tray_with_controller
    app_instance._cfg.enabled_agents = ["claude", "codex", "cursor"]
    app_instance._apply_results({
        "claude": UsageResult(agent="claude", rows=[UsageRow(label="5-hour", pct=10.0)]),
        "codex": UsageResult(agent="codex", rows=[UsageRow(label="weekly", pct=20.0)]),
        "cursor": UsageResult(agent="cursor", rows=[UsageRow(label="monthly", pct=30.0)]),
    })
    assert list(app_instance._usage_results) == ["claude", "codex", "cursor"]

    app_instance._apply_settings(
        _accepted_copy(app_instance, enabled_agents=["claude", "cursor", "codex"])
    )

    assert list(app_instance._usage_results) == ["claude", "cursor", "codex"]


def test_apply_results_keeps_the_configured_agent_order(tray_with_controller):
    """A later partial fetch must not append a re-fetched agent to the end."""
    app_instance, _server = tray_with_controller
    app_instance._cfg.enabled_agents = ["claude", "codex"]
    app_instance._apply_results({
        "codex": UsageResult(agent="codex", rows=[UsageRow(label="weekly", pct=20.0)]),
    })
    app_instance._apply_results({
        "claude": UsageResult(agent="claude", rows=[UsageRow(label="5-hour", pct=10.0)]),
    })

    assert list(app_instance._usage_results) == ["claude", "codex"]


def test_apply_settings_reapplies_lighting_after_an_engine_change(tray_with_controller):
    """`reset_engine()` only drops the old engine. Without a re-apply, nothing calls
    `apply()` until the *next* status transition, so a mid-session engine switch leaves
    the lights dark."""
    app_instance, server = tray_with_controller

    app_instance._apply_settings(_accepted_copy(app_instance, **{"engine.mode": "openrgb"}))
    _join_lighting(app_instance)

    assert server.controller.resets == 1
    assert server.controller.applied == ["working"]  # the live effective status


def test_apply_settings_reapplies_lighting_after_a_colour_change(tray_with_controller):
    """Same reason, without an engine change: a new colour has to reach the hardware
    now, not at the next status transition."""
    app_instance, server = tray_with_controller

    app_instance._apply_settings(_accepted_copy(app_instance, **{"colors.device.working": "#ABCDEF"}))
    _join_lighting(app_instance)

    assert server.controller.resets == 0  # engine unchanged — nothing to rebuild
    assert server.controller.applied == ["working"]


def test_apply_settings_survives_a_server_without_a_controller(tray):
    """`TrayApp` is documented as working against any object standing in for a real
    StatusServer, so neither refresh may assume one is there."""
    app_instance, _server = tray

    app_instance._apply_settings(_accepted_copy(app_instance, **{"engine.mode": "none"}))

    assert app_instance._cfg.engine.mode == "none"


# --------------------------------------------------------------------------- menu actions


def _action(app_instance, key: str):
    """The menu action whose text is the English translation of `key`."""
    from tintaview.i18n import t

    label = t(key)
    return next(a for a in app_instance._menu.actions() if a.text() == label)


def test_the_menu_offers_pause_logs_and_diagnostics(tray):
    """The two things a stuck user needs (where the logs are, what `doctor` says) plus
    the one thing a user recording their screen needs."""
    app_instance, _server = tray
    for key in ("tray.menu.pause_lighting", "tray.menu.open_logs", "tray.menu.diagnostics"):
        assert _action(app_instance, key) is not None


def test_pause_action_drives_the_controller(tray_with_controller):
    app_instance, server = tray_with_controller
    app_instance._menu = app_instance._build_menu()  # rebuilt now the controller exists
    action = _action(app_instance, "tray.menu.pause_lighting")
    assert action.isCheckable()
    assert action.isChecked() is False

    action.setChecked(True)
    assert server.controller.paused is True
    action.setChecked(False)
    assert server.controller.paused is False


def test_pause_state_survives_a_menu_rebuild(tray_with_controller):
    """The menu is rebuilt wholesale on a language change, so the check mark has to be
    re-read from the controller rather than remembered by the old menu."""
    from tintaview.i18n import t

    app_instance, server = tray_with_controller
    server.controller.paused = True

    app_instance._menu = app_instance._build_menu()

    assert _action(app_instance, "tray.menu.pause_lighting").isChecked() is True
    assert t("tray.menu.pause_lighting") == "Pause lighting"  # the fixture runs in English


def test_pause_is_a_no_op_without_a_controller(tray):
    """`TrayApp` is documented as working against any stand-in for a StatusServer."""
    app_instance, _server = tray
    app_instance._set_paused(True)  # must not raise


def test_open_logs_reports_a_failure_instead_of_raising(tray, monkeypatch):
    app_instance, _server = tray
    shown: list[str] = []
    monkeypatch.setattr(
        tray_mod.QtGui.QDesktopServices, "openUrl", staticmethod(lambda url: False)
    )
    monkeypatch.setattr(
        tray_mod.QtWidgets.QMessageBox, "information",
        staticmethod(lambda *a, **k: shown.append(a[-1])),
    )

    app_instance._open_logs()

    assert shown and "logs" in shown[0].lower()


def test_diagnostics_shows_a_placeholder_then_the_report(tray, monkeypatch):
    """The dialog opens on "running…" rather than after the run: `doctor` probes the
    daemon, the engine and every agent's hooks over the network, which takes seconds."""
    app_instance, _server = tray
    monkeypatch.setattr(tray_mod.DoctorWorker, "fetch", lambda self: None)

    app_instance._run_diagnostics()
    view = app_instance._doctor_dialog._view
    assert "Running diagnostics" in view.toPlainText()

    app_instance._show_doctor_report("DAEMON  ok\nENGINE  ok")
    assert view.toPlainText() == "DAEMON  ok\nENGINE  ok"
    app_instance._doctor_dialog.close()


def test_diagnostics_says_so_when_the_report_is_empty(tray, monkeypatch):
    app_instance, _server = tray
    monkeypatch.setattr(tray_mod.DoctorWorker, "fetch", lambda self: None)

    app_instance._run_diagnostics()
    app_instance._show_doctor_report("")

    assert "tintaview doctor" in app_instance._doctor_dialog._view.toPlainText()
    app_instance._doctor_dialog.close()


def test_doctor_worker_runs_non_interactively(monkeypatch):
    """The regression behind "Could not run diagnostics": `doctor -v` offers a live
    hook test, and with the daemon reachable — always true from the tray, which *is*
    the daemon — it reached a prompt. Under pythonw `sys.stdin` is None, so that raised;
    from a terminal-launched tray it would have hung instead."""
    seen: dict = {}

    def fake_run_doctor(verbose=False, paint=False, interactive=None):
        seen.update(verbose=verbose, paint=paint, interactive=interactive)
        print("ENGINE  ok")
        return 0

    monkeypatch.setattr("tintaview.install.doctor.run_doctor", fake_run_doctor)
    worker = tray_mod.DoctorWorker()
    reports: list[str] = []
    worker.report_ready.connect(reports.append)

    worker._run()  # synchronous, no thread

    assert seen == {"verbose": True, "paint": False, "interactive": False}
    assert reports == ["ENGINE  ok"]


def test_doctor_worker_reports_what_actually_broke(monkeypatch):
    """A generic "couldn't run it" sends the user to a log they have to find first —
    the same problem the Open logs folder item exists to solve."""
    def boom(**kwargs):
        raise RuntimeError("input(): lost sys.stdin")

    monkeypatch.setattr("tintaview.install.doctor.run_doctor", boom)
    worker = tray_mod.DoctorWorker()
    reports: list[str] = []
    worker.report_ready.connect(reports.append)

    worker._run()

    assert len(reports) == 1
    assert "lost sys.stdin" in reports[0]  # the real cause, not a shrug
    assert "RuntimeError" in reports[0]


def test_doctor_worker_keeps_a_partial_report_when_it_breaks_midway(monkeypatch):
    def half_then_boom(**kwargs):
        print("ENVIRONMENT  ok")
        raise RuntimeError("fell over")

    monkeypatch.setattr("tintaview.install.doctor.run_doctor", half_then_boom)
    worker = tray_mod.DoctorWorker()
    reports: list[str] = []
    worker.report_ready.connect(reports.append)

    worker._run()

    assert "ENVIRONMENT  ok" in reports[0]  # whatever it managed before breaking
    assert "fell over" in reports[0]


# --------------------------------------------------------------------------- second launch


def test_the_server_gets_a_show_hook(tray):
    """A second `tintaview` launch pops this instance's panel rather than exiting in
    silence — from a Start-menu shortcut there is no console to read a message in."""
    app_instance, server = tray
    assert callable(server.on_show)

    server.on_show()  # what StatusServer.request_show() calls, from an HTTP thread
    app_instance.flyout.hide()


def test_show_requested_opens_the_flyout(tray):
    app_instance, _server = tray
    assert not app_instance.flyout.isVisible()

    app_instance._on_show_requested()

    assert app_instance.flyout.isVisible()
    app_instance.flyout.hide()


# --------------------------------------------------------------------------- running tool


def test_state_poll_passes_the_running_tool_to_the_flyout(tray):
    app_instance, server = tray
    server.set({
        "effective": "working",
        "agents": {"claude": {"effective": "working", "count": 1, "tool": "Bash"}},
        "count": 1,
    })

    app_instance._poll_state()

    assert app_instance.flyout._tools == {"claude": "Bash"}


def test_flyout_paints_a_running_tool(qapp):
    """The tool name is drawn beside the title, after the status dot — it must not
    change the section's height, and a long one must not escape the card."""
    flyout = Flyout()
    flyout.set_results(_sample_results())
    height_without = flyout.height()

    flyout.set_status({"claude": "working"}, {"claude": "Bash"})
    assert flyout.height() == height_without
    flyout.render(QtGui.QPixmap(flyout.size()))  # must not raise

    flyout.set_status({"claude": "working"}, {"claude": "A" * 300})
    assert flyout.height() == height_without
    flyout.render(QtGui.QPixmap(flyout.size()))


def test_flyout_set_status_still_accepts_a_status_map_alone(qapp):
    """The tools argument is optional — nothing that only knows about statuses breaks."""
    flyout = Flyout()
    flyout.set_results(_sample_results())
    flyout.set_status({"claude": "idle"})
    assert flyout._tools == {}
    flyout.render(QtGui.QPixmap(flyout.size()))


# --------------------------------------------------------------------------- off the GUI thread


class _RecordingUpdateModule:
    """Stand-in for `tintaview.install.update`, recording which thread called it.

    The whole point of the tests below: `latest_release()` is an HTTPS call with a 10 s
    timeout and `run_update()` on Linux/macOS is a synchronous `sh install.sh` that
    rebuilds the venv. Either one on the GUI thread freezes the tray, the flyout and the
    broker's own Qt callbacks with nothing on screen to explain why.
    """

    CHANNEL_STABLE = "stable"

    def __init__(self, release: dict | None) -> None:
        self._release = release
        self.check_threads: list[threading.Thread] = []
        self.update_threads: list[threading.Thread] = []

    def latest_release(self):
        self.check_threads.append(threading.current_thread())
        return self._release

    def compare_versions(self, a: str, b: str) -> int:
        return -1  # "b is newer", always: the release below is what's under test

    def run_update(self, check_only: bool = False) -> int:
        self.update_threads.append(threading.current_thread())
        return 0


def _install_fake_update_module(monkeypatch, fake) -> None:
    """Make `from tintaview.install import update as update_mod` yield `fake`.

    The tray imports it lazily inside the worker (so a headless build without it still
    starts), so patching the attribute on the package is what the import actually reads.
    """
    import tintaview.install

    monkeypatch.setattr(tintaview.install, "update", fake, raising=False)
    monkeypatch.setitem(sys.modules, "tintaview.install.update", fake)


def test_manual_update_check_never_runs_on_the_calling_thread(qapp, monkeypatch):
    fake = _RecordingUpdateModule({"tag_name": "v9.9.9", "body": "Notes"})
    _install_fake_update_module(monkeypatch, fake)

    worker = workers_mod.ManualUpdateWorker()
    seen: list[tuple] = []
    worker.check_ready.connect(lambda *a: seen.append(a))

    caller = threading.current_thread()
    assert worker.check() is True
    _drain(worker)

    assert fake.check_threads, "latest_release() was never called"
    assert all(t is not caller for t in fake.check_threads), (
        "latest_release() ran on the thread that asked for the check"
    )
    qapp.processEvents()  # the signal is queued across the thread boundary
    assert seen and seen[0][0] == workers_mod.ManualUpdateWorker.OUTCOME_AVAILABLE
    assert seen[0][1] == "9.9.9"


def test_manual_update_install_never_runs_on_the_calling_thread(qapp, monkeypatch):
    fake = _RecordingUpdateModule({"tag_name": "v9.9.9"})
    _install_fake_update_module(monkeypatch, fake)

    worker = workers_mod.ManualUpdateWorker()
    codes: list[int] = []
    worker.install_done.connect(codes.append)

    caller = threading.current_thread()
    assert worker.install() is True
    _drain(worker)

    assert fake.update_threads, "run_update() was never called"
    assert all(t is not caller for t in fake.update_threads), (
        "run_update() ran on the thread that asked for the install"
    )
    qapp.processEvents()
    assert codes == [0]


def test_a_user_asked_update_check_never_balloons(tray, monkeypatch):
    """One click, one notification — the dialog. See the balloon rule in `tray`'s docstring.

    The menu item used to toast "Checking for updates…" on the click, so an instant check
    put a toast and its own answer on screen at once (on Windows in that order: toasts
    are queued, dialogs are not).
    """
    app_instance, _server = tray
    fake = _RecordingUpdateModule({"tag_name": "v9.9.9"})
    _install_fake_update_module(monkeypatch, fake)
    balloons = []
    monkeypatch.setattr(
        QtWidgets.QSystemTrayIcon, "showMessage",
        lambda self, title, message, *a, **k: balloons.append((title, message)),
    )
    dialogs = []
    monkeypatch.setattr(
        QtWidgets.QMessageBox, "question",
        staticmethod(lambda *a, **k: (dialogs.append(a), QtWidgets.QMessageBox.No)[1]),
    )

    app_instance._updates.check()
    _drain(app_instance._updates.manual_worker)
    QtWidgets.QApplication.instance().processEvents()

    assert balloons == []
    assert dialogs, "the check answered nowhere at all"


def test_unattended_and_long_running_update_news_does_balloon(tray, monkeypatch):
    """The other half of the rule: nobody asked for these, or asked minutes ago."""
    app_instance, _server = tray
    balloons = []
    monkeypatch.setattr(
        QtWidgets.QSystemTrayIcon, "showMessage",
        lambda self, title, message, *a, **k: balloons.append((title, message)),
    )
    boxes = []
    for name in ("information", "warning", "question"):
        monkeypatch.setattr(
            QtWidgets.QMessageBox, name,
            staticmethod(lambda *a, **k: boxes.append(a)),
        )

    app_instance._updates.on_update_available("9.9.9", "1.0.0")  # startup check, unattended
    app_instance._updates.on_update_installed(1)  # an install that failed minutes later
    # Success is silent: on Windows 0 means "installer launched", not "installed".
    app_instance._updates.on_update_installed(0)

    assert len(balloons) == 2
    assert all(title == "TintaView" for title, _ in balloons)
    assert boxes == [], "a modal dialog stole focus for news the user wasn't waiting for"


def test_check_updates_menu_item_touches_no_network_on_the_gui_thread(tray, monkeypatch):
    """The menu item itself must return immediately — the whole reason this moved."""
    app_instance, _server = tray
    fake = _RecordingUpdateModule({"tag_name": "v9.9.9"})
    _install_fake_update_module(monkeypatch, fake)
    monkeypatch.setattr(
        QtWidgets.QSystemTrayIcon, "showMessage", lambda self, *a, **k: None
    )
    # The check's reply is a queued signal into `_on_manual_check`, which opens a modal
    # message box. Stub both boxes and flush the queue here, so the dialog can never be
    # delivered (and block on its own nested event loop) inside some later test.
    monkeypatch.setattr(
        QtWidgets.QMessageBox, "information", staticmethod(lambda *a, **k: None)
    )
    monkeypatch.setattr(
        QtWidgets.QMessageBox, "question",
        staticmethod(lambda *a, **k: QtWidgets.QMessageBox.No),
    )

    gui_thread = threading.current_thread()
    app_instance._updates.check()
    _drain(app_instance._updates.manual_worker)
    QtWidgets.QApplication.instance().processEvents()

    assert fake.check_threads
    assert all(t is not gui_thread for t in fake.check_threads)


def _drain(worker, timeout: float = 5.0) -> None:
    """Wait for a `_GuardedWorker`'s in-flight run to finish."""
    assert worker._inflight.acquire(timeout=timeout), "the worker never finished"
    worker._inflight.release()


def test_workers_drop_a_second_request_while_one_is_running(qapp):
    """Repeated "Refresh usage" clicks used to stack a thread — and a Cursor RPC against
    a ~300 MB state.vscdb — each. Two overlapping DoctorWorkers were worse: their
    process-global `redirect_stdout` unwinds in the wrong order and leaves `sys.stdout`
    bound to a StringIO nobody ever reads again."""
    started = threading.Event()
    release = threading.Event()
    runs: list[int] = []

    class _Slow(workers_mod._GuardedWorker):
        def _run(self) -> None:
            runs.append(1)
            started.set()
            release.wait(5.0)

    worker = _Slow()
    worker.fetch()
    assert started.wait(5.0)

    worker.fetch()  # must be a no-op while the first is still running
    worker.fetch()
    assert runs == [1]

    release.set()
    _drain(worker)
    assert runs == [1]

    worker.fetch()  # ...and the guard clears once it finishes
    _drain(worker)
    assert runs == [1, 1]


def test_engine_reset_and_reapply_run_off_the_gui_thread(tray_with_controller):
    """A full engine close + open + paint is seconds of blocking I/O; on the GUI thread
    it froze the tray every time Settings was accepted."""
    app_instance, server = tray_with_controller
    seen: list[threading.Thread] = []
    server.controller.reset_engine = lambda: seen.append(threading.current_thread())

    app_instance._apply_settings(_accepted_copy(app_instance, **{"engine.mode": "openrgb"}))
    _join_lighting(app_instance)

    assert seen and seen[0] is not threading.current_thread()


def test_engine_refresh_does_not_overlap_itself(tray_with_controller):
    app_instance, server = tray_with_controller
    release = threading.Event()
    started = threading.Event()

    def slow_reset() -> None:
        server.controller.resets += 1
        started.set()
        release.wait(5.0)

    server.controller.reset_engine = slow_reset

    app_instance._refresh_lighting(reset=True)
    assert started.wait(5.0)
    app_instance._refresh_lighting(reset=True)  # dropped, not queued
    release.set()
    _join_lighting(app_instance)

    assert server.controller.resets == 1


# --------------------------------------------------------------------------- repaint guards


def test_the_icon_is_not_re_set_on_every_poll(tray, monkeypatch):
    """`_poll_state` runs every 1.5 s; `setIcon` makes the shell rebuild and repaint the
    tray item, so re-setting an identical icon is pure cost for the whole session."""
    app_instance, server = tray
    calls: list[object] = []
    monkeypatch.setattr(
        QtWidgets.QSystemTrayIcon, "setIcon", lambda self, icon: calls.append(icon)
    )
    monkeypatch.setattr(
        QtWidgets.QSystemTrayIcon, "setToolTip", lambda self, text: calls.append(text)
    )

    payload = {
        "effective": "idle",
        "agents": {"claude": {"effective": "idle", "count": 1}},
        "count": 1,
    }
    server.set(payload)
    app_instance._poll_state()
    assert len(calls) == 2  # one icon, one tooltip

    for _ in range(5):
        app_instance._poll_state()
    assert len(calls) == 2, "an unchanged state re-set the icon and tooltip"

    server.set({"effective": "none", "agents": {}, "count": 0})
    app_instance._poll_state()
    assert len(calls) == 4  # a real change does get through


def test_a_colour_change_still_repaints_an_unchanged_status(tray_with_controller):
    """The guard keys on what would be *drawn*, not just on the status name — otherwise
    picking a new idle colour in Settings did nothing until the next session opened."""
    app_instance, server = tray_with_controller
    server.set({
        "effective": "confirm",
        "agents": {"claude": {"effective": "confirm", "count": 1}},
        "count": 1,
    })
    app_instance._poll_state()
    before = app_instance.tray.icon().cacheKey()

    app_instance._apply_settings(_accepted_copy(app_instance, **{"colors.confirm": "#123456"}))
    _join_lighting(app_instance)
    app_instance.blink_timer.stop()
    app_instance._on_blink()

    assert app_instance.tray.icon().cacheKey() != before


def test_flyout_set_status_skips_the_repaint_when_nothing_changed(qapp, monkeypatch):
    flyout = Flyout()
    flyout.set_results(_sample_results())
    repaints: list[int] = []
    monkeypatch.setattr(Flyout, "update", lambda self, *a, **k: repaints.append(1))

    flyout.set_status({"claude": "working"}, {"claude": "Bash"})
    assert repaints == [1]

    flyout.set_status({"claude": "working"}, {"claude": "Bash"})
    flyout.set_status({"claude": "working"}, {"claude": "Bash"})
    assert repaints == [1], "an unchanged status map repainted the whole card"

    flyout.set_status({"claude": "idle"}, {"claude": "Bash"})
    assert repaints == [1, 1]


# --------------------------------------------------------------------------- working pulse


def test_the_pulse_is_quantised_and_cached(qapp):
    """The breathe used to be continuous: every 100 ms tick got a distinct brightness, so
    nothing could be cached and the tray rebuilt nine pixmaps and called `setIcon` ten
    times a second, forever, for as long as an agent was working."""
    steps = {icons.pulse_step(x / 1000.0) for x in range(0, 7000)}  # two full periods
    assert steps == set(range(icons.PULSE_STEPS))

    # Quantised colours land in the one icon cache, so a whole cycle costs PULSE_STEPS
    # renders and not one per tick.
    a = icons.pulse_icon_for_step((0, 200, 0), 5)
    b = icons.pulse_icon_for_step((0, 200, 0), 5)
    assert a is b
    assert icons.pulse_icon_for_step((0, 200, 0), 6) is not a

    # The period is unchanged — the tick got slower, the breathe did not.
    assert icons.PULSE_PERIOD_S == 3.5
    assert tray_mod.ANIM_TICK_MS == 200


def test_the_pulse_skips_seticon_while_the_step_is_unchanged(tray, monkeypatch):
    app_instance, _server = tray
    calls: list[object] = []
    monkeypatch.setattr(
        QtWidgets.QSystemTrayIcon, "setIcon", lambda self, icon: calls.append(icon)
    )
    monkeypatch.setattr(tray_mod.icons, "pulse_step", lambda now: 7)

    app_instance._update_anim_icon()
    app_instance._update_anim_icon()
    app_instance._update_anim_icon()

    assert len(calls) == 1


# --------------------------------------------------------------------------- startup hook check


def test_hook_check_worker_emits_the_shared_helpers_answer(qapp, monkeypatch):
    """The worker is a thin thread around `wsl.missing_hooks` — the WSL-aware resolution
    `doctor` uses — and adds no logic of its own that could disagree with it."""
    import tintaview.install.wsl as wsl_mod

    asked: list = []

    def fake_missing(cfg, env=None, keys=None):
        asked.append(cfg)
        return ["Codex CLI"]

    monkeypatch.setattr(wsl_mod, "missing_hooks", fake_missing)
    refreshed: list = []
    monkeypatch.setattr("tintaview.install.hookscript.refresh_if_outdated", refreshed.append)
    cfg = Config()
    worker = tray_mod.HookCheckWorker(cfg)
    seen: list[list] = []
    worker.missing_ready.connect(seen.append)

    worker._run()

    assert asked == [cfg]
    assert seen == [["Codex CLI"]]
    assert refreshed == [cfg]  # the outdated-script refresh rides on the same startup run


def test_hook_check_worker_still_checks_when_the_refresh_fails(qapp, monkeypatch):
    import tintaview.install.wsl as wsl_mod

    def boom(cfg):
        raise OSError("locked")

    monkeypatch.setattr("tintaview.install.hookscript.refresh_if_outdated", boom)
    monkeypatch.setattr(wsl_mod, "missing_hooks", lambda cfg, env=None, keys=None: ["Cursor"])
    worker = tray_mod.HookCheckWorker(Config())
    seen: list[list] = []
    worker.missing_ready.connect(seen.append)

    worker._run()

    assert seen == [["Cursor"]]


def test_hook_check_worker_stays_silent_when_the_distro_is_unreachable(qapp, monkeypatch):
    """None from the helper means "could not determine", which must never be shown as
    "missing" — that was the false alarm on a working WSL-split machine."""
    import tintaview.install.wsl as wsl_mod

    monkeypatch.setattr(wsl_mod, "missing_hooks", lambda cfg, env=None, keys=None: None)
    monkeypatch.setattr("tintaview.install.hookscript.refresh_if_outdated", lambda cfg: False)
    worker = tray_mod.HookCheckWorker(Config())
    seen: list[list] = []
    worker.missing_ready.connect(seen.append)

    worker._run()

    assert seen == []


def test_hook_check_runs_once_at_startup_and_never_on_a_timer(qapp, monkeypatch, tmp_path):
    monkeypatch.setenv("TINTAVIEW_HOME", str(tmp_path))
    monkeypatch.setattr(tray_mod.StatsWorker, "fetch", lambda self: None)
    monkeypatch.setattr(workers_mod.UpdateCheckWorker, "fetch", lambda self: None)
    calls: list[int] = []
    monkeypatch.setattr(tray_mod.HookCheckWorker, "fetch", lambda self: calls.append(1))

    cfg = Config()
    cfg.update.check = False
    app_instance = TrayApp(cfg, _FakeServer(), qapp)
    try:
        assert calls == [1]
        app_instance.usage_timer.timeout.emit()
        app_instance.state_timer.timeout.emit()
        assert calls == [1]
        # And no menu item for it: the fix lives in Settings.
        labels = [a.text() for a in app_instance._menu.actions()]
        assert not any("hook" in label.lower() for label in labels)
    finally:
        for timer in (app_instance.state_timer, app_instance.usage_timer,
                      app_instance.blink_timer, app_instance.anim_timer):
            timer.stop()
        app_instance.tray.hide()


def test_missing_hooks_balloon_points_at_settings(tray, monkeypatch):
    app_instance, _server = tray
    balloons: list[tuple] = []
    monkeypatch.setattr(
        QtWidgets.QSystemTrayIcon, "showMessage",
        lambda self, title, message, *a, **k: balloons.append((title, message)),
    )

    app_instance._on_hooks_missing([])
    assert balloons == []

    app_instance._on_hooks_missing(["Codex CLI"])
    assert len(balloons) == 1
    assert "Codex CLI" in balloons[0][1]
    assert "Setup" in balloons[0][1]


# --------------------------------------------------------------------------- world clocks


def _clock_cfg(zones, fmt="24h", enabled=True, show_city=True) -> Config:
    """`zones` may be plain ids or `(id, show_city)` pairs."""
    from tintaview.core.config import ClockConfig

    cfg = Config()
    cfg.ui.clocks.enabled = enabled
    cfg.ui.clocks.format = fmt
    cfg.ui.clocks.clocks = [
        ClockConfig(*z) if isinstance(z, tuple) else ClockConfig(z, show_city)
        for z in zones
    ]
    return cfg


def _clock_list(zones, show_city=True):
    from tintaview.core.config import ClockConfig

    return [ClockConfig(z, show_city) for z in zones]


def _label_width(labels, points) -> float:
    """The width `labels` need at `points` — how the clock-label tests size their budget.

    Never a pixel constant. A budget picked against this machine's font is a test that
    fails somewhere else: at a hardcoded 76px, Windows CI (whose offscreen font is much
    wider) could not fit even "Poland" and landed two rungs further down `_FALLBACKS`
    than the assertion expected. Sizing the budget from the very strings the rung is
    supposed to produce makes the assertion mean the same thing in any font.
    """
    font = QtGui.QFont()
    font.setPointSize(points)
    metrics = QtGui.QFontMetricsF(font)
    return max(metrics.horizontalAdvance(label) for label in labels) + 2.0


def _utc(year, month, day, hour, minute=0) -> QtCore.QDateTime:
    return QtCore.QDateTime(QtCore.QDate(year, month, day), QtCore.QTime(hour, minute),
                            QtCore.QTimeZone.utc())


def test_clock_times_follow_each_zones_daylight_saving(qapp):
    """The requirement the whole renderer is shaped around: a clock has to be right in
    January and in July without anything being reconfigured.

    Poland is UTC+1 in winter and UTC+2 in summer; India never shifts. Both are read
    from the same instant here, so a cached offset (or a fixed one taken at startup)
    fails this test rather than going wrong silently six months later.
    """
    from tintaview.ui.flyout import _clock_time

    winter, summer = _utc(2026, 1, 15, 12), _utc(2026, 7, 15, 12)

    assert _clock_time("Europe/Warsaw", "24h", winter) == "13:00"
    assert _clock_time("Europe/Warsaw", "24h", summer) == "14:00"
    # No DST, and a half-hour offset — the other thing a naive renderer gets wrong.
    assert _clock_time("Asia/Kolkata", "24h", winter) == "17:30"
    assert _clock_time("Asia/Kolkata", "24h", summer) == "17:30"


def test_clock_times_render_in_the_chosen_format(qapp):
    from tintaview.ui.flyout import _clock_time

    noon = _utc(2026, 1, 15, 12)

    assert _clock_time("Europe/Warsaw", "24h", noon) == "13:00"
    assert _clock_time("Europe/Warsaw", "12h", noon) == "1:00 PM"
    # Anything but "12h" means 24-hour, so a hand-edited value can't blank the band.
    assert _clock_time("Europe/Warsaw", "nonsense", noon) == "13:00"


def test_an_unknown_zone_draws_no_time(qapp):
    from tintaview.ui.flyout import _clock_time

    assert _clock_time("Mars/Olympus", "24h", _utc(2026, 1, 15, 12)) == ""


def test_clock_labels_name_the_country_and_the_city(qapp):
    """"Poland/Warsaw", not the IANA "Europe/Warsaw": the clock is configured by
    country, so that is the vocabulary the card answers in."""
    from tintaview.ui.flyout import _clock_labels

    labels, _font = _clock_labels(_clock_list(["Europe/Warsaw", "Asia/Kolkata"]),
                                  QtGui.QFont(), 200.0)

    assert labels == ["Poland/Warsaw", "India/Kolkata"]


def test_clock_labels_can_drop_the_city(qapp):
    """The point of the switch: a country on its own is short enough to be spelled out
    in a column where "Country/City" has to fall back to an ISO code."""
    from tintaview.ui.flyout import CLOCK_ZONE_PT, _clock_labels

    zones = ["Europe/Warsaw", "Asia/Kolkata", "America/New_York", "Asia/Tokyo"]
    countries = ["Poland", "India", "United States", "Japan"]
    # Exactly enough room for the country names and no more — so "United States/New
    # York" cannot fit and the city form must give way, in any font.
    width = _label_width(countries, CLOCK_ZONE_PT)

    with_city, _font = _clock_labels(_clock_list(zones, True), QtGui.QFont(), width)
    without_city, _font = _clock_labels(_clock_list(zones, False), QtGui.QFont(), width)

    assert without_city == countries
    # The city form still names a city, whichever of its two variants fitted — so the
    # switch is doing something, without this test depending on which one that was.
    assert all("/" in label for label in with_city)


def test_each_clock_carries_its_own_city_choice(qapp):
    """Per clock, because it is a judgement about the place: two American zones need
    their cities to be told apart, the one in India does not."""
    from tintaview.ui.flyout import _clock_labels

    clocks = [
        ("Asia/Kolkata", False),
        ("America/New_York", True),
        ("America/Los_Angeles", True),
    ]
    flyout = Flyout(cfg=_clock_cfg(clocks))

    labels, _font = _clock_labels(flyout._clocks(), QtGui.QFont(), 200.0)

    assert labels == ["India", "United States/New York", "United States/Los Angeles"]


def test_a_zone_with_no_country_keeps_its_name_without_a_city(qapp):
    """`UTC` has no country to fall back to, so hiding the city cannot blank it."""
    from tintaview.ui.flyout import _clock_labels

    labels, _font = _clock_labels(_clock_list(["UTC"], False), QtGui.QFont(), 200.0)

    assert labels == ["UTC"]


def test_a_city_less_clock_is_not_dragged_down_to_an_iso_code(qapp):
    """The middle rung of `_FALLBACKS`, and the reason there are three.

    Abbreviating the labels that carry a city is what buys the room; shortening "India"
    to "IN" beside them buys nothing, since it was never the label that didn't fit.
    """
    from tintaview.ui.flyout import CLOCK_ZONE_PT, CLOCK_ZONE_PT_MIN, _clock_labels

    flyout = Flyout(cfg=_clock_cfg([
        ("Europe/Warsaw", True), ("Asia/Kolkata", False),
        ("America/New_York", True), ("Asia/Tokyo", False),
    ]))
    middle_rung = ["PL/Warsaw", "India", "US/New York", "Japan"]
    width = _label_width(middle_rung, CLOCK_ZONE_PT)
    # The premise: that budget cannot hold the full form even shrunk to the floor, so
    # the ladder has to step down — and this is the step it must stop on.
    assert width < _label_width(["United States/New York"], CLOCK_ZONE_PT_MIN)

    labels, _font = _clock_labels(flyout._clocks(), QtGui.QFont(), width)

    assert labels == middle_rung


def test_clock_labels_never_mix_two_styles(qapp):
    """A band that cannot fit every full country name switches *all* of its columns to
    the compact form. Mixing them ("Poland/Warsaw" beside "US/New York") reads as two
    different fields, and which columns fit depends on the system font — so per-column
    fitting would look inconsistent in a different way on every machine.
    """
    from tintaview.ui.flyout import _clock_labels

    zones = ["Europe/Warsaw", "Asia/Kolkata", "America/New_York", "America/Los_Angeles"]

    # Swept rather than asserted at one width: which form fits depends on the system
    # font, so the invariant under test is the uniformity, not a particular label. Every
    # clock here shows its city, so all four are the same kind of label and must agree.
    for width in (40.0, 60.0, 76.0, 100.0, 140.0, 200.0):
        labels, _font = _clock_labels(_clock_list(zones), QtGui.QFont(), width)
        compact = {len(label.split("/")[0]) <= 2 for label in labels}
        assert len(compact) == 1, f"mixed label styles at {width}px: {labels}"

    # Narrow enough that no font can fit "United States/New York": every column is on
    # the ISO-code form, and the country is still identifiable.
    labels, _font = _clock_labels(_clock_list(zones), QtGui.QFont(), 40.0)
    assert [label.split("/")[0] for label in labels] == ["PL", "IN", "US", "US"]


def test_a_zone_with_no_country_is_labelled_by_itself(qapp):
    """`UTC` and the deprecated aliases sit in Qt's catch-all territory, named
    "Default" — a label of "Default/UTC" would be worse than none."""
    from tintaview.ui.flyout import _clock_labels

    labels, _font = _clock_labels(_clock_list(["UTC"]), QtGui.QFont(), 200.0)

    assert labels == ["UTC"]


def test_clock_zones_drop_the_unknown_and_the_surplus(qapp):
    """The band renders a `Config` built in code too (tests, the demo), which never went
    through the loader's own trim — and Qt's Windows backend knows fewer zones than the
    IANA database, so a zone valid on Linux can be missing there."""
    from tintaview.core.config import MAX_CLOCKS

    flyout = Flyout(cfg=_clock_cfg([
        "Europe/Warsaw", "Mars/Olympus", "Asia/Kolkata", "America/New_York",
        "Europe/Kyiv", "Asia/Tokyo",
    ]))

    zones = [clock.zone for clock in flyout._clocks()]

    assert "Mars/Olympus" not in zones
    assert len(zones) <= MAX_CLOCKS
    assert zones[0] == "Europe/Warsaw"


def test_the_clocks_band_pushes_the_agent_sections_down(qapp):
    """The band is chrome under the title bar, so every section below it moves — if
    `_layout` kept using the no-band constant the first section would be painted on top
    of the clocks."""
    from tintaview.ui.flyout import CONTENT_TOP

    results = _sample_results()
    without = Flyout(cfg=_clock_cfg([], enabled=False))
    without.set_results(results)
    with_band = Flyout(cfg=_clock_cfg(["Europe/Warsaw", "Asia/Kolkata"]))
    with_band.set_results(results)

    assert without._content_top() == CONTENT_TOP
    assert with_band._content_top() > CONTENT_TOP
    assert with_band._layout()[0][0].header_rect.y() == with_band._content_top()
    assert with_band.height() > without.height()
    pixmap = QtGui.QPixmap(with_band.size())
    with_band.render(pixmap)  # must not raise
    assert not pixmap.isNull()


def test_the_clocks_band_is_closed_off_by_its_own_rule(qapp):
    """The band gets the same divider underneath that the title bar has above it, so it
    reads as its own strip of chrome and not as a heading for the first agent.

    Sampled from the rendered pixels rather than by counting `drawLine` calls: what
    matters is that a line is *visible* at the band's bottom edge, in the colour the
    title bar's rule uses.
    """
    from tintaview.ui.flyout import CARD_BG, TOP_BAR_H, _clock_band_height

    flyout = Flyout(cfg=_clock_cfg(["Europe/Warsaw", "Asia/Kolkata"]))
    flyout.set_results(_sample_results())
    pixmap = QtGui.QPixmap(flyout.size())
    flyout.render(pixmap)
    image = pixmap.toImage()

    x = flyout.width() // 2
    rule_y = int(TOP_BAR_H + _clock_band_height(flyout.font()))
    on_rule = QtGui.QColor(image.pixel(x, rule_y))
    # A few pixels below is plain card, so the rule is a line and not a filled band.
    below = QtGui.QColor(image.pixel(x, rule_y + 4))

    assert on_rule.lightness() > CARD_BG.lightness()
    assert below.lightness() == CARD_BG.lightness()


def test_the_clocks_band_is_drawn_with_no_agents_enabled(qapp):
    """It hangs off the title bar, not off a section, so "No agents enabled." must not
    take the clocks with it."""
    flyout = Flyout(cfg=_clock_cfg(["Europe/Warsaw"]))
    flyout.set_results({})

    assert flyout._content_top() > 0
    assert flyout.height() > Flyout(cfg=_clock_cfg([], enabled=False)).height()
    pixmap = QtGui.QPixmap(flyout.size())
    flyout.render(pixmap)
    assert not pixmap.isNull()


def test_the_bands_height_ignores_how_wide_the_current_times_are(qapp):
    """A 12-hour band is fitted to a smaller font when four columns can't hold
    "11:33 AM" — but its height must not change with it, or the card would resize under
    the cursor as 9:59 became 10:00."""
    zones = ["Europe/Warsaw", "Asia/Kolkata", "America/New_York", "America/Los_Angeles"]
    short = Flyout(cfg=_clock_cfg(zones, fmt="24h"))
    long = Flyout(cfg=_clock_cfg(zones, fmt="12h"))

    assert short._content_top() == long._content_top()


def test_clocks_tick_only_while_the_card_is_on_screen(qapp):
    """The flyout is a transient popup; a clock nobody is looking at must cost nothing.

    Also asserts the timer is a single shot: it is re-armed to each minute boundary
    (`_msecs_to_next_minute`) rather than repeating every second, which is what keeps it
    correct across a suspend/resume.
    """
    flyout = Flyout(cfg=_clock_cfg(["Europe/Warsaw"]))
    assert not flyout._clock_timer.isActive()

    flyout.show_near(QtCore.QPoint(400, 400))
    assert flyout._clock_timer.isActive()
    assert flyout._clock_timer.isSingleShot()
    assert 0 < flyout._clock_timer.interval() <= 60_050

    flyout.hide()
    assert not flyout._clock_timer.isActive()


def test_a_card_with_the_band_switched_off_never_arms_the_tick(qapp):
    flyout = Flyout(cfg=_clock_cfg(["Europe/Warsaw"], enabled=False))

    flyout.show_near(QtCore.QPoint(400, 400))

    assert not flyout._clock_timer.isActive()
    flyout.hide()


# --------------------------------------------------------------------------- network line


def _net_cfg(zones=(), enabled=True) -> Config:
    cfg = _clock_cfg(list(zones), enabled=bool(zones))
    cfg.ui.network_info = enabled
    return cfg


def _wait_for(predicate, timeout=3.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        QtCore.QCoreApplication.processEvents()
        if predicate():
            return True
        time.sleep(0.01)
    return predicate()


def test_the_network_line_sits_under_the_clocks_and_pushes_sections_down(qapp):
    from tintaview.ui.flyout import CONTENT_TOP, NET_BAND_H, TOP_BAR_H, _clock_band_height

    results = _sample_results()
    plain = Flyout(cfg=_net_cfg(enabled=False))
    plain.set_results(results)
    net_only = Flyout(cfg=_net_cfg())
    net_only.set_results(results)
    both = Flyout(cfg=_net_cfg(["Europe/Warsaw"]))
    both.set_results(results)

    assert plain._content_top() == CONTENT_TOP
    assert net_only._content_top() == CONTENT_TOP + NET_BAND_H
    assert net_only._net_band_top() == TOP_BAR_H
    assert both._net_band_top() == TOP_BAR_H + _clock_band_height(both.font())
    assert both._content_top() == both._net_band_top() + NET_BAND_H + plain._content_top() - TOP_BAR_H
    assert net_only._layout()[0][0].header_rect.y() == net_only._content_top()
    assert net_only.height() > plain.height()


def test_opening_the_panel_shows_updating_then_the_address(qapp, monkeypatch):
    from tintaview.core import netinfo

    monkeypatch.setattr(netinfo, "fetch", lambda: netinfo.NetInfo("203.0.113.42", "UA"))
    flyout = Flyout(cfg=_net_cfg())
    flyout.set_results(_sample_results())

    flyout.show_near(QtCore.QPoint(400, 400))
    # The answer is queued to the GUI thread, so until events run the line says
    # "Updating…" — never a previous open's address.
    assert flyout._net_loading and flyout._net is None
    height = flyout.height()

    assert _wait_for(lambda: not flyout._net_loading)
    assert flyout._net == netinfo.NetInfo("203.0.113.42", "UA")
    assert flyout.height() == height  # the answer must not resize the card
    pixmap = QtGui.QPixmap(flyout.size())
    flyout.render(pixmap)  # must not raise
    flyout.hide()

    # Every open asks again: the address may have changed with a VPN in between.
    flyout.show_near(QtCore.QPoint(400, 400))
    assert flyout._net_loading and flyout._net is None
    assert _wait_for(lambda: not flyout._net_loading)
    flyout.hide()


def test_an_answer_to_an_earlier_open_is_ignored(qapp):
    from tintaview.core.netinfo import NetInfo

    flyout = Flyout(cfg=_net_cfg())
    flyout._net_token = 2
    flyout._net_loading = True

    flyout._on_net_info(1, NetInfo("198.51.100.1", "DE"))
    assert flyout._net_loading and flyout._net is None

    flyout._on_net_info(2, NetInfo("203.0.113.42", "PL"))
    assert not flyout._net_loading
    assert flyout._net == NetInfo("203.0.113.42", "PL")


@pytest.mark.parametrize("info", [None, ("203.0.113.42", ""), ("203.0.113.42", "QQ"),
                                  ("203.0.113.42", "PL", "Toruń"),
                                  ("203.0.113.42", "", "Toruń"),
                                  ("203.0.113.42", "DE", "Frankfurt am Main " * 3)])
def test_the_network_line_renders_every_outcome(qapp, info):
    """Failure ("unavailable"), an address the service couldn't place, a code Qt has
    no name for, and a city with, without and too long for its country all have to
    paint without raising."""
    from tintaview.core.netinfo import NetInfo

    flyout = Flyout(cfg=_net_cfg(["Europe/Warsaw"]))
    flyout.set_results({})
    flyout._net_token = 1
    flyout._on_net_info(1, NetInfo(*info) if info else None)

    pixmap = QtGui.QPixmap(flyout.size())
    flyout.render(pixmap)
    assert not pixmap.isNull()


def test_country_names_come_from_the_code(qapp):
    from tintaview.ui.flyout import _country_name

    assert _country_name("UA") == "Ukraine"
    assert _country_name("US") == "United States"
    assert _country_name("QQ") == "QQ"


def test_a_switched_off_network_line_never_fetches(qapp, monkeypatch):
    from tintaview.core import netinfo

    calls: list[int] = []
    monkeypatch.setattr(netinfo, "fetch", lambda: calls.append(1))
    flyout = Flyout(cfg=_net_cfg(enabled=False))

    flyout.show_near(QtCore.QPoint(400, 400))
    QtCore.QCoreApplication.processEvents()
    flyout.hide()

    assert flyout._net_token == 0
    assert calls == []


# --------------------------------------------------------------------------- second launch / quit


def test_the_server_gets_a_quit_hook(tray, monkeypatch):
    """`GET /quit` runs on an HTTP worker thread, so it may only ever *signal* the GUI
    thread — the same rule `/show` follows."""
    app_instance, server = tray
    assert callable(server.on_quit)
    quits: list[int] = []
    monkeypatch.setattr(QtWidgets.QApplication, "quit", lambda self: quits.append(1))

    server.on_quit()  # what StatusServer calls, from an HTTP thread
    QtWidgets.QApplication.instance().processEvents()

    assert quits == [1]


# --------------------------------------------------------------------------- windows identity


def test_brand_png_is_written_for_the_shell(qapp, tmp_path):
    """Windows wants a *file* to put beside a notification; the mark is drawn, not
    bundled, so one has to be rendered. See `tray._register_windows_identity`."""
    path = icons.write_brand_png(tmp_path / "sub" / "notification-icon.png")

    assert path is not None and path.exists()
    image = QtGui.QImage(str(path))
    assert not image.isNull()
    assert image.size() == QtCore.QSize(256, 256)


def test_registering_the_windows_identity_is_a_no_op_elsewhere(qapp, monkeypatch):
    """It must not touch the config directory (or raise) on Linux/macOS.

    The platform is forced rather than inferred from the host: run for real on Windows
    this writes a PNG into the user's config directory and a key into their registry,
    which is not something a test run may do — and on a Windows CI runner it did.
    """
    monkeypatch.setattr(tray_mod.sys, "platform", "linux")
    written: list = []
    monkeypatch.setattr(icons, "write_brand_png", lambda *a, **k: written.append(a))

    tray_mod._register_windows_identity()

    assert written == []


def test_registering_the_windows_identity_names_the_rendered_icon(qapp, monkeypatch):
    """...and on Windows it hands the shell a freshly rendered icon to show."""
    monkeypatch.setattr(tray_mod.sys, "platform", "win32")
    monkeypatch.setattr(icons, "write_brand_png", lambda path, *a, **k: path)
    registered: list = []
    monkeypatch.setattr(
        win_identity, "register_app_identity", lambda icon_path: registered.append(icon_path)
    )

    tray_mod._register_windows_identity()

    assert len(registered) == 1
    assert registered[0].name == "notification-icon.png"


# --------------------------------------------------------------------------- escalation


def _confirm_payload(question: str = "") -> dict:
    return {
        "effective": "confirm",
        "agents": {"claude": {"effective": "confirm", "count": 1, "question": question},
                   "codex": {"effective": "idle", "count": 1, "question": ""}},
        "count": 2,
    }


@pytest.fixture
def escalation_tray(tray, monkeypatch):
    """A tray whose confirm clock is ours to move, with the chime and the balloon
    recorded rather than played."""
    app_instance, server = tray
    app_instance._cfg.ui.chime_on_confirm = True
    clock = {"now": 1000.0}
    monkeypatch.setattr(tray_mod.time, "monotonic", lambda: clock["now"])
    chimes: list[int] = []
    monkeypatch.setattr(tray_mod.TrayApp, "_chime", lambda self: chimes.append(1))
    balloons: list[tuple[str, str]] = []
    monkeypatch.setattr(
        QtWidgets.QSystemTrayIcon, "showMessage",
        lambda self, title, message, *a, **k: balloons.append((title, message)),
    )
    commands: list[tuple[str, str, str]] = []
    monkeypatch.setattr(
        tray_mod.TrayApp, "_run_escalation_command",
        lambda self, waiting, question="", message="", asking=None: commands.append(
            (", ".join(waiting), question, message)
        ),
    )
    return app_instance, server, clock, chimes, balloons, commands


def test_an_unanswered_confirm_nags_once_per_interval(escalation_tray):
    """The whole point: one chime is missed by whoever walked away."""
    app_instance, server, clock, chimes, balloons, commands = escalation_tray
    server.set(_confirm_payload())

    app_instance._poll_state()  # confirm starts: the transition chime, nothing else
    assert (len(chimes), balloons) == (1, [])

    clock["now"] += 59
    app_instance._poll_state()
    assert (len(chimes), balloons) == (1, []), "escalated before the interval was up"

    clock["now"] += 2  # 61 s of unbroken confirm
    app_instance._poll_state()
    assert len(chimes) == 2
    assert len(balloons) == 1
    assert "Claude Code" in balloons[0][1], "the balloon must name who is waiting"
    assert "Codex" not in balloons[0][1], "only agents actually waiting are named"
    assert "1 min" in balloons[0][1]

    clock["now"] += 60
    app_instance._poll_state()
    assert (len(chimes), len(balloons)) == (3, 2)


def test_a_short_interval_is_reported_in_seconds(escalation_tray):
    """A 15 s interval used to make the first three reminders all say "(1 min)" — the
    balloon rounded the wait to whole minutes and floored it at one."""
    app_instance, server, clock, _chimes, balloons, _commands = escalation_tray
    app_instance._cfg.escalation.after_seconds = 15
    server.set(_confirm_payload())
    app_instance._poll_state()

    clock["now"] += 15
    app_instance._poll_state()
    clock["now"] += 15
    app_instance._poll_state()

    assert [m for _t, m in balloons] == [
        "Claude Code — still waiting for your answer (15 s).",
        "Claude Code — still waiting for your answer (30 s).",
    ]


def test_the_balloon_never_quotes_the_question(escalation_tray):
    """The popup says only *that* someone is waiting; the question — a whole command,
    or every option of four questions — goes to the user's command, not onto the
    desktop."""
    app_instance, server, clock, _chimes, balloons, commands = escalation_tray
    server.set(_confirm_payload("Clean build — $ rm -rf build/"))
    app_instance._poll_state()

    clock["now"] += 61
    app_instance._poll_state()

    assert balloons[0][1] == "Claude Code — still waiting for your answer (1 min)."
    _agents, question, message = commands[0]
    assert question == "Clean build — $ rm -rf build/"
    assert message == ("Claude Code — still waiting for your answer (1 min): "
                       "Clean build — $ rm -rf build/")


def test_without_a_question_the_balloon_is_exactly_what_it_was(escalation_tray):
    """The no-question path is every Cursor confirm and any agent whose hook sent
    nothing — it must read as a finished sentence, not as one with a dangling colon."""
    app_instance, server, clock, _chimes, balloons, _commands = escalation_tray
    server.set(_confirm_payload())
    app_instance._poll_state()

    clock["now"] += 61
    app_instance._poll_state()

    assert balloons[0][1] == "Claude Code — still waiting for your answer (1 min)."


def test_the_command_is_handed_the_question_and_the_finished_sentence(escalation_tray):
    app_instance, server, clock, _chimes, _balloons, commands = escalation_tray
    server.set(_confirm_payload("Claude needs your permission to use Bash"))
    app_instance._poll_state()

    clock["now"] += 61
    app_instance._poll_state()

    agents, question, message = commands[0]
    assert agents == "Claude Code"
    assert question == "Claude needs your permission to use Bash"
    assert message.endswith("Claude needs your permission to use Bash")


def test_the_command_is_handed_the_same_agents_whole_request(escalation_tray, monkeypatch):
    """Detail, tool and cwd come from the agent entry the question was taken from, so a
    command never pairs one agent's sentence with another agent's command."""
    app_instance, server, clock, _chimes, _balloons, _commands = escalation_tray
    handed: list[dict | None] = []
    monkeypatch.setattr(
        tray_mod.TrayApp, "_run_escalation_command",
        lambda self, waiting, question="", message="", asking=None: handed.append(asking),
    )
    payload = _confirm_payload("Clean the build dir — $ rm -rf build/")
    payload["agents"]["claude"].update(detail="Clean the build dir — $ rm -rf build/",
                                       request_tool="Bash", cwd="/srv/app")
    payload["agents"]["codex"].update(detail="not this one", request_tool="Edit", cwd="/x")
    server.set(payload)
    app_instance._poll_state()

    clock["now"] += 61
    app_instance._poll_state()

    assert handed[0]["detail"] == "Clean the build dir — $ rm -rf build/"
    assert (handed[0]["request_tool"], handed[0]["cwd"]) == ("Bash", "/srv/app")


def test_the_escalation_command_runs_once_per_confirm(escalation_tray):
    """A command that pushes to a phone must not push once a minute for an hour."""
    app_instance, server, clock, _chimes, _balloons, commands = escalation_tray
    server.set(_confirm_payload())
    app_instance._poll_state()

    for _ in range(3):
        clock["now"] += 60
        app_instance._poll_state()

    assert [agents for agents, _q, _m in commands] == ["Claude Code"]


def test_answering_the_confirm_stops_the_nagging_and_rearms_it(escalation_tray):
    app_instance, server, clock, chimes, balloons, commands = escalation_tray
    server.set(_confirm_payload())
    app_instance._poll_state()
    clock["now"] += 61
    app_instance._poll_state()
    assert len(balloons) == 1

    server.set({"effective": "working",
                "agents": {"claude": {"effective": "working", "count": 1}}, "count": 1})
    clock["now"] += 600
    app_instance._poll_state()
    assert len(balloons) == 1, "escalated after the confirm was answered"

    # A second confirm is a second confirm: it gets its own interval and its own command
    # run, rather than inheriting the first one's spent counters.
    server.set(_confirm_payload())
    app_instance._poll_state()
    clock["now"] += 61
    app_instance._poll_state()
    assert len(balloons) == 2
    assert [agents for agents, _q, _m in commands] == ["Claude Code", "Claude Code"]


def test_a_long_suspend_owes_exactly_one_escalation(escalation_tray):
    """A laptop that slept for an hour must not wake up and fire sixty balloons."""
    app_instance, server, clock, _chimes, balloons, _commands = escalation_tray
    server.set(_confirm_payload())
    app_instance._poll_state()

    clock["now"] += 3600
    app_instance._poll_state()

    assert len(balloons) == 1


def test_escalation_can_be_switched_off(escalation_tray):
    app_instance, server, clock, chimes, balloons, commands = escalation_tray
    app_instance._cfg.escalation.enabled = False
    server.set(_confirm_payload())
    app_instance._poll_state()

    clock["now"] += 600
    app_instance._poll_state()

    assert (len(chimes), balloons, commands) == (1, [], []), "only the transition chime"


def test_the_escalation_command_is_handed_the_state_in_its_environment(tray, monkeypatch):
    """`Popen` with the user's own string, detached, with nothing interpolated into it."""
    app_instance, _server = tray
    app_instance._cfg.escalation.command = "  notify-send 'agent waiting'  "
    calls: list[tuple] = []
    monkeypatch.setattr(
        subprocess, "Popen",
        lambda command, **kwargs: calls.append((command, kwargs)),
    )

    app_instance._run_escalation_command(
        ["Claude Code"], "permission to use Bash", "Claude Code — waiting: permission to use Bash",
        {"detail": "Clean up — $ rm -rf build/ ⏎ ls", "request_tool": "Bash", "cwd": "/srv/app"},
    )

    assert len(calls) == 1
    command, kwargs = calls[0]
    assert command == "notify-send 'agent waiting'"
    assert kwargs["shell"] is True
    assert kwargs["env"]["TINTAVIEW_STATUS"] == "confirm"
    assert kwargs["env"]["TINTAVIEW_AGENTS"] == "Claude Code"
    assert kwargs["env"]["TINTAVIEW_QUESTION"] == "permission to use Bash"
    assert kwargs["env"]["TINTAVIEW_MESSAGE"].endswith("permission to use Bash")
    assert kwargs["env"]["TINTAVIEW_DETAIL"] == "Clean up — $ rm -rf build/ ⏎ ls"
    assert kwargs["env"]["TINTAVIEW_TOOL"] == "Bash"
    assert kwargs["env"]["TINTAVIEW_CWD"] == "/srv/app"


def test_every_command_variable_is_set_even_with_nothing_to_say(tray, monkeypatch):
    """A command must never have to handle a missing variable — empty, never unset."""
    app_instance, _server = tray
    app_instance._cfg.escalation.command = "notify-send hi"
    calls: list[tuple] = []
    monkeypatch.setattr(
        subprocess, "Popen",
        lambda command, **kwargs: calls.append((command, kwargs)),
    )

    app_instance._run_escalation_command(["Cursor"])

    env = calls[0][1]["env"]
    for name in ("TINTAVIEW_QUESTION", "TINTAVIEW_MESSAGE", "TINTAVIEW_DETAIL",
                 "TINTAVIEW_TOOL", "TINTAVIEW_CWD"):
        assert env[name] == "", name
    assert env["TINTAVIEW_AGENTS"] == "Cursor"


def test_an_empty_escalation_command_spawns_nothing(tray, monkeypatch):
    app_instance, _server = tray
    app_instance._cfg.escalation.command = "   "
    calls: list[tuple] = []
    monkeypatch.setattr(subprocess, "Popen", lambda *a, **k: calls.append(a))

    app_instance._run_escalation_command(["Claude Code"])

    assert calls == []


def test_a_broken_escalation_command_never_reaches_the_user(tray, monkeypatch):
    """It is the user's string to fix; a modal at 2am is worse than the log line."""
    app_instance, _server = tray
    app_instance._cfg.escalation.command = "does-not-exist"
    monkeypatch.setattr(
        subprocess, "Popen",
        lambda *a, **k: (_ for _ in ()).throw(OSError("no such file")),
    )
    boxes: list = []
    for name in ("information", "warning", "critical"):
        monkeypatch.setattr(QtWidgets.QMessageBox, name,
                            staticmethod(lambda *a, **k: boxes.append(a)))

    app_instance._run_escalation_command(["Claude Code"])  # must not raise

    assert boxes == []


# --------------------------------------------------------------------------- usage alerts


def _usage_result(agent: str, pct: float, label: str = "5-hour limit") -> UsageResult:
    return UsageResult(agent=agent, rows=[UsageRow(label=label, pct=pct)])


def test_a_usage_window_crossing_the_threshold_alerts_once(tray, monkeypatch):
    app_instance, _server = tray
    balloons: list[tuple[str, str]] = []
    monkeypatch.setattr(
        QtWidgets.QSystemTrayIcon, "showMessage",
        lambda self, title, message, *a, **k: balloons.append((title, message)),
    )

    app_instance._apply_results({"claude": _usage_result("claude", 88)})
    assert balloons == []

    app_instance._apply_results({"claude": _usage_result("claude", 91)})
    assert len(balloons) == 1
    assert "Claude Code" in balloons[0][1] and "91" in balloons[0][1]

    # Still over the line on the next poll: it has already said its piece.
    app_instance._apply_results({"claude": _usage_result("claude", 96)})
    assert len(balloons) == 1

    # Back under (a reset, or a new week) — and over again, which is news a second time.
    app_instance._apply_results({"claude": _usage_result("claude", 4)})
    app_instance._apply_results({"claude": _usage_result("claude", 93)})
    assert len(balloons) == 2


def test_usage_alerts_respect_the_configured_threshold_and_switch(tray, monkeypatch):
    app_instance, _server = tray
    balloons: list = []
    monkeypatch.setattr(QtWidgets.QSystemTrayIcon, "showMessage",
                        lambda self, *a, **k: balloons.append(a))

    app_instance._cfg.stats.alert_threshold = 50
    app_instance._apply_results({"claude": _usage_result("claude", 55)})
    assert len(balloons) == 1

    app_instance._cfg.stats.alert_enabled = False
    app_instance._apply_results({"codex": _usage_result("codex", 99)})
    assert len(balloons) == 1


def _capture_popen(monkeypatch) -> list[tuple]:
    calls: list[tuple] = []
    monkeypatch.setattr(subprocess, "Popen",
                        lambda command, **kwargs: calls.append((command, kwargs)))
    monkeypatch.setattr(QtWidgets.QSystemTrayIcon, "showMessage", lambda self, *a, **k: None)
    return calls


def test_a_usage_alert_runs_the_users_command_once_per_crossing(tray, monkeypatch):
    app_instance, _server = tray
    app_instance._cfg.stats.alert_command = "  notify-send limit  "
    calls = _capture_popen(monkeypatch)

    app_instance._apply_results({"claude": _usage_result("claude", 91)})
    app_instance._apply_results({"claude": _usage_result("claude", 96)})  # still over

    assert len(calls) == 1
    command, kwargs = calls[0]
    assert command == "notify-send limit"
    assert kwargs["shell"] is True
    env = kwargs["env"]
    assert env["TINTAVIEW_STATUS"] == "limit"
    assert env["TINTAVIEW_AGENTS"] == "Claude Code"
    assert env["TINTAVIEW_LIMIT"] == "5-hour limit"
    assert env["TINTAVIEW_PCT"] == "91"
    assert env["TINTAVIEW_MESSAGE"] == "Claude Code: 5-hour limit is at 91%."
    # One script can serve both commands: every confirm variable is there, and empty.
    for name in ("TINTAVIEW_QUESTION", "TINTAVIEW_DETAIL", "TINTAVIEW_TOOL", "TINTAVIEW_CWD"):
        assert env[name] == "", name

    app_instance._apply_results({"claude": _usage_result("claude", 4)})
    app_instance._apply_results({"claude": _usage_result("claude", 92)})
    assert len(calls) == 2


def test_an_agents_notification_balloons_and_runs_the_notify_command(tray, monkeypatch):
    app_instance, server = tray
    app_instance._cfg.notify.command = "  ntfy publish phone  "
    calls: list[tuple] = []
    monkeypatch.setattr(subprocess, "Popen",
                        lambda command, **kwargs: calls.append((command, kwargs)))
    balloons: list[tuple] = []
    monkeypatch.setattr(QtWidgets.QSystemTrayIcon, "showMessage",
                        lambda self, title, message, *a, **k: balloons.append((title, message)))

    # Through the callback `StatusServer.request_notify` calls, not the slot directly:
    # the tray has to have registered itself, the same way as for `/show` and `/quit`.
    # (Same thread here, so the signal is delivered synchronously.)
    server.on_notify("codex", 'Build "green": 3 tests fixed', "/work/app")

    assert balloons == [("Codex CLI", 'Build "green": 3 tests fixed')]
    assert len(calls) == 1
    command, kwargs = calls[0]
    assert command == "ntfy publish phone"
    env = kwargs["env"]
    assert env["TINTAVIEW_STATUS"] == "notify"
    assert env["TINTAVIEW_AGENTS"] == "Codex CLI"
    assert env["TINTAVIEW_MESSAGE"] == usercmd.cmd_safe('Build "green": 3 tests fixed')
    assert env["TINTAVIEW_CWD"] == "/work/app"
    for name in ("TINTAVIEW_QUESTION", "TINTAVIEW_DETAIL", "TINTAVIEW_TOOL"):
        assert env[name] == "", name
    # ...and it is kept for the panel's bell, the same object the card reads.
    entry = app_instance.notify_log.entries[0]
    assert (entry.agent, entry.message, entry.project) == (
        "codex", 'Build "green": 3 tests fixed', "app")
    assert app_instance.notify_log.unread
    assert app_instance.flyout.notify_log is app_instance.notify_log


def test_an_agents_notification_plays_its_own_sound_only_when_on(tray, monkeypatch):
    """`notify.sound*`, not the confirm chime's settings — and nothing while it is off."""
    app_instance, _server = tray
    calls = []
    monkeypatch.setattr(tray_mod.sound, "play_chime", lambda *a: calls.append(a))
    monkeypatch.setattr(QtWidgets.QSystemTrayIcon, "showMessage", lambda self, *a, **k: None)
    cfg = app_instance._cfg
    cfg.ui.chime_on_confirm, cfg.ui.chime_custom, cfg.ui.chime_sound = True, True, "/s/c.wav"

    app_instance._on_notify_requested("claude", "done", "")
    assert calls == []

    cfg.notify.sound, cfg.notify.sound_custom = True, True
    cfg.notify.sound_file, cfg.notify.sound_volume = "/s/note.mp3", 45
    app_instance._on_notify_requested("claude", "done again", "")
    assert calls == [(True, "/s/note.mp3", 45)]


def test_the_tray_shows_a_bubble_while_a_notification_is_unread(tray, monkeypatch):
    """On with the bell's dot, at once rather than on the next poll, in every state —
    and off again when the list is opened or cleared."""
    app_instance, server = tray
    monkeypatch.setattr(QtWidgets.QSystemTrayIcon, "showMessage", lambda self, *a, **k: None)
    bubbled: list = []
    real = tray_mod.icons.notify_icon
    monkeypatch.setattr(tray_mod.icons, "notify_icon",
                        lambda icon: bubbled.append(icon) or real(icon))
    set_icons: list = []
    real_set = app_instance.tray.setIcon
    monkeypatch.setattr(app_instance.tray, "setIcon",
                        lambda icon: set_icons.append(icon) or real_set(icon))

    server.set({"effective": "idle", "count": 1, "agents": {}})
    app_instance._poll_state()
    assert bubbled == []

    set_icons.clear()
    app_instance._on_notify_requested("claude", "done", "")
    assert len(bubbled) == 1 and len(set_icons) == 1  # repainted by the message itself

    for status in ("working", "confirm"):
        server.set({"effective": status, "count": 1, "agents": {}})
        app_instance._poll_state()
        if status == "working":
            app_instance._update_anim_icon()
        if status == "confirm":
            app_instance._on_blink()
    assert len(bubbled) >= 4

    bubbled.clear()
    app_instance.notify_log.mark_seen()  # what opening the bell list does
    server.set({"effective": "idle", "count": 1, "agents": {}})
    app_instance._poll_state()
    assert bubbled == []

    app_instance.notify_log.add(tray_mod.NotifyEntry(agent="codex", message="x"))
    assert bubbled
    bubbled.clear()
    app_instance.notify_log.clear()
    app_instance._poll_state()
    assert bubbled == []


def test_an_agents_notification_without_a_command_only_balloons(tray, monkeypatch):
    """Neither of the other two commands stands in for `notify.command`."""
    app_instance, _server = tray
    app_instance._cfg.escalation.command = "notify-send question"
    app_instance._cfg.stats.alert_command = "notify-send limit"
    calls = _capture_popen(monkeypatch)
    balloons: list[tuple] = []
    monkeypatch.setattr(QtWidgets.QSystemTrayIcon, "showMessage",
                        lambda self, *a, **k: balloons.append(a))

    app_instance._on_notify_requested("claude", "done", "")

    assert calls == []
    assert len(balloons) == 1


def test_every_notify_field_is_accounted_for():
    """Same tripwire as for `StatsConfig`: a new `NotifyConfig` field has to be either
    written by the dialog (and mirrored in `_apply_settings`) or config-file only."""
    from dataclasses import fields

    from tintaview.core.config import NotifyConfig

    dialog_writes = {"command", "sound", "sound_custom", "sound_file", "sound_volume"}
    config_file_only: set[str] = set()
    assert {f.name for f in fields(NotifyConfig)} == dialog_writes | config_file_only


def test_the_usage_command_is_not_the_confirm_command(tray, monkeypatch):
    """Upgrading must not start firing someone's question-only phone push for usage."""
    app_instance, _server = tray
    app_instance._cfg.escalation.command = "notify-send question"
    calls = _capture_popen(monkeypatch)

    app_instance._apply_results({"claude": _usage_result("claude", 95)})

    assert calls == []


def test_no_usage_command_runs_while_the_alert_is_off(tray, monkeypatch):
    app_instance, _server = tray
    app_instance._cfg.stats.alert_command = "notify-send limit"
    app_instance._cfg.stats.alert_enabled = False
    calls = _capture_popen(monkeypatch)

    app_instance._apply_results({"claude": _usage_result("claude", 99)})

    assert calls == []


def test_only_real_limit_rows_can_raise_a_usage_alert(tray, monkeypatch):
    """A credits row's percentage is spend against a budget, and an info row's is
    meaningless — neither is a window that runs out."""
    app_instance, _server = tray
    balloons: list = []
    monkeypatch.setattr(QtWidgets.QSystemTrayIcon, "showMessage",
                        lambda self, *a, **k: balloons.append(a))

    app_instance._apply_results({
        "claude": UsageResult(agent="claude", rows=[
            UsageRow(label="Credits", pct=99, kind="credits"),
            UsageRow(label="Plan", pct=99, kind="info", show_pct=False),
        ])
    })

    assert balloons == []


@pytest.mark.parametrize("value", [
    'grep "a" x.txt" & echo INJECTED & "',   # measured: runs the echo under raw cmd.exe
    'python -c "print(1)"',
])
def test_agent_text_cannot_break_out_of_a_quoted_cmd_argument(value):
    """`cmd` expands `%TINTAVIEW_DETAIL%` before parsing the line, so a `"` in the
    agent's command would end the user's quoted argument and run what follows."""
    safe = usercmd.cmd_safe(value, windows=True)

    assert '"' not in safe
    assert safe.replace("'", '"') == value, "nothing but the quotes may change"


def test_posix_shells_get_the_agents_text_untouched():
    value = 'grep "a" x.txt & echo hi'

    assert usercmd.cmd_safe(value, windows=False) == value


# --------------------------------------------------------------------------- every OS


@pytest.mark.parametrize("platform", ["win32", "darwin", "linux"])
def test_the_setup_wizard_gets_a_terminal_window_on_every_platform(monkeypatch, platform):
    """The tray has no terminal of its own (Start Menu, app menu, Launchpad, login), so
    `Popen` of the text-mode wizard there was invisible on Linux/macOS: it read EOF, took
    every default and finished by restarting — i.e. closing — the tray."""
    monkeypatch.setattr(shutil, "which",
                        lambda name: f"/usr/bin/{name}" if name == "gnome-terminal" else None)
    command = ["/venv/bin/python", "-m", "tintaview", "setup"]
    argv = console_setup.terminal_argv(command, platform=platform)
    assert argv is not None
    if platform == "win32":
        assert argv == command  # CREATE_NEW_CONSOLE at the call site
    elif platform == "darwin":
        assert argv[0] == "osascript"
        assert 'tell application "Terminal" to do script' in argv[2]
        assert "/venv/bin/python -m tintaview setup" in argv[2]
    else:
        assert argv[:2] == ["/usr/bin/gnome-terminal", "--"]
        assert argv[-4:] == command


def test_no_terminal_emulator_means_a_hint_with_the_full_command(monkeypatch):
    monkeypatch.setattr(shutil, "which", lambda name: None)
    assert console_setup.terminal_argv(["python", "-m", "tintaview", "setup"],
                                   platform="linux") is None
    assert console_setup.setup_hint(["/venv/bin/python", "-m", "tintaview"]) == (
        "/venv/bin/python -m tintaview setup"
    )


def test_the_wizard_is_never_run_inside_the_tray_process(monkeypatch, qapp):
    """Its last step restarts the running tray — this process — so in-process it
    would end by quitting the app it was opened from."""
    import tintaview.ui.wizard as wizard_mod

    monkeypatch.setattr(wizard_mod, "run_wizard",
                        lambda *a, **k: pytest.fail("ran the wizard in-process"))
    launched: list[list[str]] = []
    monkeypatch.setattr(console_setup, "terminal_argv", lambda command, platform=None: command)
    monkeypatch.setattr(subprocess, "Popen",
                        lambda argv, **kw: launched.append(argv))
    console_setup.run_console_setup()
    assert launched and launched[0][-1] == "setup"


# --------------------------------------------------------------------------- GNOME tray


_GNOME_ENV = {"DISPLAY": ":0", "XDG_CURRENT_DESKTOP": "ubuntu:GNOME"}


class _Probe:
    """Stands in for `subprocess.run` of the X11 tray probe."""

    def __init__(self, stdout: str = "1", returncode: int = 0) -> None:
        self.stdout, self.returncode, self.calls = stdout, returncode, []

    def __call__(self, argv, **kwargs):
        self.calls.append((argv, kwargs))
        return types.SimpleNamespace(returncode=self.returncode, stdout=self.stdout, stderr="")


@pytest.fixture
def gnome(monkeypatch):
    monkeypatch.setattr(tray_mod.sys, "platform", "linux")
    monkeypatch.setattr(tray_backend, "gnome_legacy_tray_enabled", lambda: True)
    probe = _Probe()
    monkeypatch.setattr(subprocess, "run", probe)
    return probe


def test_gnome_gets_an_x11_tray_icon_so_left_click_reaches_the_app(gnome):
    """GNOME's AppIndicator opens a D-Bus icon's menu on left click; an X11 icon gets the
    click itself — the same left-click-opens-the-panel as Windows."""
    assert tray_backend.use_legacy_tray(dict(_GNOME_ENV)) is True
    argv, kwargs = gnome.calls[0]
    # The probe runs Qt on X11 with no session bus, in a child (Qt aborts on a bad plugin).
    assert kwargs["env"]["QT_QPA_PLATFORM"] == "xcb"
    assert kwargs["env"]["DBUS_SESSION_BUS_ADDRESS"] == tray_backend.NO_SESSION_BUS


@pytest.mark.parametrize("env", [
    {"DISPLAY": ":0", "XDG_CURRENT_DESKTOP": "KDE"},           # KDE already sends the click
    {"XDG_CURRENT_DESKTOP": "ubuntu:GNOME"},                    # no X server to start on
    {**_GNOME_ENV, "QT_QPA_PLATFORM": "wayland"},               # someone chose a platform
])
def test_everything_else_keeps_the_tray_it_had(gnome, env):
    assert tray_backend.use_legacy_tray(env) is False
    assert gnome.calls == []


def test_a_failed_probe_keeps_the_d_bus_icon(gnome):
    """No libxcb-*, or no panel taking X11 icons: never a tray with no icon at all."""
    gnome.stdout = "0"
    assert tray_backend.use_legacy_tray(dict(_GNOME_ENV)) is False


def test_legacy_tray_switched_off_in_the_extension_keeps_the_d_bus_icon(gnome, monkeypatch):
    monkeypatch.setattr(tray_backend, "gnome_legacy_tray_enabled", lambda: False)
    assert tray_backend.use_legacy_tray(dict(_GNOME_ENV)) is False


def test_not_linux_never_switches(gnome, monkeypatch):
    monkeypatch.setattr(tray_mod.sys, "platform", "win32")
    assert tray_backend.use_legacy_tray(dict(_GNOME_ENV)) is False


def test_run_tray_gives_children_the_real_environment_back(monkeypatch):
    """Qt reads both variables once, at startup. Left in place, the keep-awake inhibitor
    and notify commands would have no session bus, and the tray the wizard relaunches
    would inherit QT_QPA_PLATFORM and skip the X11 icon."""
    seen: dict = {}

    class _App:
        def __init__(self, argv):
            seen["platform"] = os.environ.get("QT_QPA_PLATFORM")
            seen["bus"] = os.environ.get("DBUS_SESSION_BUS_ADDRESS")

        def setQuitOnLastWindowClosed(self, value):
            pass

        def exec(self):
            return 0

    monkeypatch.setattr(tray_backend, "use_legacy_tray", lambda: True)
    # On a Windows runner this would register the app identity for real.
    monkeypatch.setattr(tray_mod, "_register_windows_identity", lambda: None)
    monkeypatch.setattr(tray_mod.QtWidgets, "QApplication", _App)
    monkeypatch.setattr(tray_mod.QtWidgets.QSystemTrayIcon, "isSystemTrayAvailable",
                        staticmethod(lambda: True))
    monkeypatch.setattr(tray_mod, "TrayApp", lambda *a: None)
    monkeypatch.setenv("DBUS_SESSION_BUS_ADDRESS", "unix:path=/run/user/1000/bus")
    monkeypatch.delenv("QT_QPA_PLATFORM", raising=False)

    assert tray_mod.run_tray(Config(), object()) == 0
    assert seen == {"platform": "xcb", "bus": tray_backend.NO_SESSION_BUS}
    assert os.environ["DBUS_SESSION_BUS_ADDRESS"] == "unix:path=/run/user/1000/bus"
    assert "QT_QPA_PLATFORM" not in os.environ


# --------------------------------------------------------------------------- macOS tray


@pytest.fixture
def mac_tray(qapp, monkeypatch, tmp_path):
    monkeypatch.setattr(tray_mod.sys, "platform", "darwin")
    monkeypatch.setenv("TINTAVIEW_HOME", str(tmp_path))
    monkeypatch.setattr(tray_mod.StatsWorker, "fetch", lambda self: None)
    monkeypatch.setattr(workers_mod.UpdateCheckWorker, "fetch", lambda self: None)
    monkeypatch.setattr(tray_mod.HookCheckWorker, "fetch", lambda self: None)
    monkeypatch.setattr(tray_mod, "_shell_tray_geometry", lambda: QtCore.QRect())
    app_instance = TrayApp(Config(), _FakeServer(), qapp)
    yield app_instance
    for timer in (app_instance.state_timer, app_instance.usage_timer,
                  app_instance.blink_timer, app_instance.anim_timer):
        timer.stop()
    app_instance.flyout.hide()
    app_instance.tray.hide()


def test_macos_attaches_no_menu_so_a_left_click_reaches_the_app(mac_tray):
    """With a menu attached, macOS opens it on every click and Qt reports the click only
    as the menu opens (qcocoasystemtrayicon.mm, `updateMenu`) — a left click would open
    the menu, not the usage panel."""
    assert mac_tray.tray.contextMenu() is None


def test_macos_left_click_opens_the_usage_panel(mac_tray):
    mac_tray._on_activated(QtWidgets.QSystemTrayIcon.Trigger)
    assert mac_tray.flyout.isVisible()


def test_macos_right_click_pops_the_menu(mac_tray, monkeypatch):
    shown: list = []
    monkeypatch.setattr(mac_tray._menu, "popup", lambda pos: shown.append(pos))
    mac_tray._on_activated(QtWidgets.QSystemTrayIcon.Context)
    assert len(shown) == 1
    assert not mac_tray.flyout.isVisible()


@pytest.mark.parametrize("platform", ["win32", "linux"])
def test_other_platforms_keep_the_attached_menu(tray, monkeypatch, platform):
    """Pinned to each platform: the suite also runs on macOS, where none is attached."""
    app_instance, _ = tray
    monkeypatch.setattr(tray_mod.sys, "platform", platform)
    monkeypatch.setattr(tray_mod.QtGui.QGuiApplication, "platformName",
                        staticmethod(lambda: "offscreen"))
    app_instance._attach_menu()
    assert app_instance.tray.contextMenu() is app_instance._menu


def test_gnome_xcb_attaches_no_menu_so_qt_cannot_place_it_from_halved_geometry(
        tray, monkeypatch):
    """Qt pops an attached menu at QSystemTrayIcon.geometry(); on GNOME 50 at 200%
    that rectangle is half the visual icon, and the menu opened in the screen centre.
    Measured: menu at physical +1264+64, icon at 1246,0."""
    app_instance, _ = tray
    monkeypatch.setattr(tray_mod.sys, "platform", "linux")
    monkeypatch.setattr(tray_mod.QtGui.QGuiApplication, "platformName",
                        staticmethod(lambda: "xcb"))
    monkeypatch.setenv("XDG_CURRENT_DESKTOP", "ubuntu:GNOME")
    app_instance._attach_menu()
    assert app_instance.tray.contextMenu() is None


def test_gnome_xcb_right_click_pops_the_menu_at_the_visual_icon(tray, monkeypatch):
    app_instance, _ = tray
    monkeypatch.setattr(tray_mod.sys, "platform", "linux")
    monkeypatch.setattr(tray_mod.QtGui.QGuiApplication, "platformName",
                        staticmethod(lambda: "xcb"))
    monkeypatch.setenv("XDG_CURRENT_DESKTOP", "ubuntu:GNOME")
    app_instance._attach_menu()
    halved = QtCore.QRect(627, 4, 8, 8)
    monkeypatch.setattr(app_instance.tray, "geometry", lambda: halved)
    screen = QtGui.QGuiApplication.primaryScreen().geometry()
    visual = QtCore.QRect(screen.right() - 40, screen.top() + 2, 16, 16)
    monkeypatch.setattr(tray_mod, "_visual_tray_geometry", lambda rect: visual)
    shown: list = []
    monkeypatch.setattr(app_instance._menu, "popup", lambda pos: shown.append(pos))
    app_instance._on_activated(QtWidgets.QSystemTrayIcon.Context)
    assert shown == [QtCore.QPoint(visual.left(), visual.bottom())]
    assert not app_instance.flyout.isVisible()


# --------------------------------------------------------------------------- panel anchor


def _screen_rect() -> QtCore.QRect:
    return QtGui.QGuiApplication.primaryScreen().geometry()


def test_the_panel_opens_at_a_bottom_taskbar_icon_not_the_cursor(tray, monkeypatch):
    """The cursor is exact on Windows but stale on GNOME, where the tray runs on XWayland
    and the top bar is a Wayland surface: the panel opened somewhere new every time."""
    app_instance, _ = tray
    screen = _screen_rect()
    icon = QtCore.QRect(screen.right() - 40, screen.bottom() - 30, 24, 24)
    monkeypatch.setattr(app_instance.tray, "geometry", lambda: icon)
    monkeypatch.setattr(tray_mod.QtGui.QCursor, "pos", staticmethod(lambda: QtCore.QPoint(5, 5)))
    assert app_instance._flyout_anchor() == QtCore.QPoint(icon.center().x(), icon.top())


def test_the_panel_opens_below_a_top_bar_icon(tray, monkeypatch):
    app_instance, _ = tray
    screen = _screen_rect()
    icon = QtCore.QRect(screen.right() - 60, screen.top() + 2, 24, 24)
    monkeypatch.setattr(app_instance.tray, "geometry", lambda: icon)
    anchor = app_instance._flyout_anchor()
    assert anchor == QtCore.QPoint(icon.center().x(), icon.bottom())
    app_instance.flyout.show_near(anchor)
    try:
        assert app_instance.flyout.pos().y() > icon.bottom()  # under the bar, not off-screen
    finally:
        app_instance.flyout.hide()


def test_an_icon_with_no_known_position_keeps_the_cursor(tray, monkeypatch):
    """A D-Bus (StatusNotifierItem) icon reports an empty rectangle."""
    app_instance, _ = tray
    monkeypatch.setattr(app_instance.tray, "geometry", lambda: QtCore.QRect())
    monkeypatch.setattr(tray_mod.QtGui.QCursor, "pos",
                        staticmethod(lambda: QtCore.QPoint(123, 456)))
    assert app_instance._flyout_anchor() == QtCore.QPoint(123, 456)


def test_a_halved_xwayland_icon_is_scaled_back_to_the_visual_position():
    """GNOME 50 at 200% placed the XEmbed window at the logical coordinates as
    physical pixels; Qt then halved them, and the panel opened in the screen centre.
    Measured: visual icon at x=1246, Qt geometry at x=627."""
    halved = QtCore.QRect(627, 4, 8, 8)
    screen = QtCore.QRect(0, 0, 1536, 864)
    scaled = tray_mod._scale_halved_tray_geometry(
        halved, dpr=2.0, platform="xcb", screen=screen)
    assert scaled == QtCore.QRect(1254, 8, 16, 16)


def test_a_full_size_tray_icon_is_not_scaled_again():
    full = QtCore.QRect(1246, 0, 16, 16)
    screen = QtCore.QRect(0, 0, 1536, 864)
    assert tray_mod._scale_halved_tray_geometry(
        full, dpr=2.0, platform="xcb", screen=screen) == full


def test_tray_geometry_is_unchanged_at_scale_1_or_off_xcb():
    rect = QtCore.QRect(627, 4, 8, 8)
    screen = QtCore.QRect(0, 0, 1536, 864)
    assert tray_mod._scale_halved_tray_geometry(
        rect, dpr=1.0, platform="xcb", screen=screen) == rect
    assert tray_mod._scale_halved_tray_geometry(
        rect, dpr=2.0, platform="wayland", screen=screen) == rect


@pytest.mark.parametrize(
    ("dpr", "halved", "expected"),
    [
        (1.25, QtCore.QRect(996, 3, 12, 12), QtCore.QRect(1245, 4, 15, 15)),
        (1.5, QtCore.QRect(830, 4, 10, 10), QtCore.QRect(1245, 6, 15, 15)),
        (2.0, QtCore.QRect(627, 4, 8, 8), QtCore.QRect(1254, 8, 16, 16)),
    ],
)
def test_a_downscaled_xwayland_icon_is_restored_at_every_scale(dpr, halved, expected):
    """The shell reports the visible icon; this fallback is only for when it cannot.
    A 16 px icon divided by 1.25, 1.5 or 2 is always narrower than 16 logical px."""
    screen = QtCore.QRect(0, 0, 1536, 864)
    assert tray_mod._scale_halved_tray_geometry(
        halved, dpr=dpr, platform="xcb", screen=screen) == expected


def test_the_shell_icon_rectangle_is_preferred_over_qt(tray, monkeypatch):
    """AT-SPI reports where GNOME drew the icon; Qt's XWayland rectangle can be
    anywhere from full size to divided by the scale."""
    app_instance, _ = tray
    screen = QtGui.QGuiApplication.primaryScreen().geometry()
    visual = QtCore.QRect(screen.right() - 40, screen.top(), 36, 32)
    monkeypatch.setattr(tray_mod, "_shell_tray_geometry", lambda: visual)
    monkeypatch.setattr(app_instance.tray, "geometry",
                        lambda: QtCore.QRect(627, 4, 8, 8))
    monkeypatch.setattr(tray_mod.QtGui.QCursor, "pos",
                        staticmethod(lambda: QtCore.QPoint(5, 5)))
    assert tray_mod._visual_tray_geometry(app_instance.tray.geometry()) == visual
    assert app_instance._flyout_anchor() == QtCore.QPoint(visual.center().x(), visual.bottom())


# --- the live config is shared across threads: changed by replacement, never in place ---


def _containers(obj, path="cfg"):
    """Every list and dict reachable through `obj`'s dataclass fields, with its path —
    walked from the dataclasses themselves, so a container added later is covered."""
    import dataclasses

    if isinstance(obj, (list, dict)):
        yield path, obj
        values = obj.values() if isinstance(obj, dict) else obj
        for index, value in enumerate(values):
            yield from _containers(value, f"{path}[{index}]")
    elif dataclasses.is_dataclass(obj) and not isinstance(obj, type):
        for field in dataclasses.fields(obj):
            yield from _containers(getattr(obj, field.name), f"{path}.{field.name}")


def test_apply_settings_replaces_shared_containers_and_never_edits_them(tray_with_controller):
    """HTTP worker threads, the stats thread and the flyout read the live `Config` while
    the GUI thread applies a settings change. Every reader is safe as long as a container
    it already holds never changes under it — so `_apply_settings` must assign a new list
    or dict, never append to, remove from or insert into the one that is there."""
    import copy

    app_instance, _server = tray_with_controller
    live = app_instance._cfg
    before = [(path, obj, copy.deepcopy(obj)) for path, obj in _containers(live)]
    assert {path for path, _obj, _copy in before} >= {
        "cfg.enabled_agents", "cfg.agents", "cfg.ui.clocks.clocks"}

    new_cfg = _accepted_copy(
        app_instance,
        **{
            "enabled_agents": ["codex", "cursor"],
            "ui.clocks.enabled": True,
            "ui.clocks.clocks": _clock_list(["Europe/Warsaw", "Asia/Kolkata"], False),
        },
    )
    new_cfg.agent("cursor").confirm_detection = "stall"
    app_instance._apply_settings(new_cfg)
    _join_lighting(app_instance)

    for path, obj, snapshot in before:
        assert obj == snapshot, f"{path} was edited in place by _apply_settings"
    # ...and the change did land, through new objects.
    assert live.enabled_agents == ["codex", "cursor"]
    assert live.agent_config("cursor").confirm_detection == "stall"
    assert len(live.ui.clocks.clocks) == 2


# --- update finished, and windows that do not block each other ---


def test_the_first_start_of_a_new_version_says_it_was_updated(tray, tmp_path):
    """The installer restarts the tray, so the process that showed "Installing…" is gone
    when the update is done — and nothing said it had finished."""
    from tintaview import __version__

    app_instance, _server = tray
    marker = tmp_path / "last-version"
    assert marker.read_text().strip() == __version__  # written by the fixture's start
    shown: list[str] = []
    app_instance.tray.showMessage = lambda title, body, *a: shown.append(body)

    app_instance._announce_new_version()  # same version again: silent
    assert shown == []

    marker.write_text("0.0.1\n")
    app_instance._announce_new_version()
    assert len(shown) == 1 and __version__ in shown[0]
    assert marker.read_text().strip() == __version__

    marker.unlink()  # a first install has nothing to announce
    app_instance._announce_new_version()
    assert len(shown) == 1 and marker.read_text().strip() == __version__


def test_settings_is_a_window_that_does_not_block_the_rest_of_the_app(tray, monkeypatch):
    """`exec()` made it application-modal: with Settings open, the usage panel, About
    and the diagnostics report could not be opened."""
    from tintaview.ui import settings_dialog

    app_instance, _server = tray
    monkeypatch.setattr(settings_dialog.SettingsDialog, "exec",
                        lambda self: pytest.fail("opened Settings as a blocking dialog"))
    applied: list[object] = []
    monkeypatch.setattr(app_instance, "_apply_settings", applied.append)

    app_instance._open_settings()
    dialog = app_instance._settings_dialog
    assert dialog is not None and not dialog.isModal()
    assert dialog.windowModality() == QtCore.Qt.NonModal

    app_instance._open_settings()  # a second click brings the same window forward
    assert app_instance._settings_dialog is dialog

    dialog.reject()  # Cancel: nothing applied, and it can be opened again
    assert applied == [] and app_instance._settings_dialog is None

    app_instance._open_settings()
    second = app_instance._settings_dialog
    assert second is not None and second is not dialog
    second.done(QtWidgets.QDialog.Accepted)
    assert len(applied) == 1 and app_instance._settings_dialog is None


def test_about_is_a_window_that_does_not_block_the_rest_of_the_app(qapp, monkeypatch):
    from tintaview.ui import dialogs

    monkeypatch.setattr(QtWidgets.QDialog, "exec",
                        lambda self: pytest.fail("opened About as a blocking dialog"))
    dialogs.show_about()
    first = dialogs._about_dialog
    assert first is not None and not first.isModal()
    dialogs.show_about()
    assert dialogs._about_dialog is first  # one window, brought forward
    first.accept()
    assert dialogs._about_dialog is None
