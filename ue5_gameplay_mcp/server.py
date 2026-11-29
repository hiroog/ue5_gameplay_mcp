# MCP server that plays a running UE5 game.
#
# Tool surface is deliberately macro-shaped: an agent round trip costs seconds
# while the game runs at 60Hz, so every action tool takes a duration and can
# return the resulting frame in the same call.
# vim:ts=4 sw=4 et:

import functools
import json
from typing import Any

import anyio.to_thread
from mcp.server import MCPServer
from mcp.server.mcpserver import Image

from .capture import CaptureError
from .console import ConsoleError
from .session import GameSession, SessionError

try:  # the exception type the SDK turns into a clean isError result
    from mcp.server.mcpserver.exceptions import ToolError
except ImportError:  # pragma: no cover
    ToolError = ValueError

INSTRUCTIONS = """\
Drives a running Unreal Engine 5 game over TCP: virtual gamepad, keyboard and
mouse in, screen captures and log lines out.

How to play well here:

* You are far slower than the game. Do not try to act frame by frame. Every
  action tool takes a `duration` in seconds and runs the whole press/hold/release
  locally, then hands back the frame that resulted. One round trip, one intent.
* `game_time_scale(0.2)` slows the world down when a moment needs precision;
  `game_time_scale(1.0)` restores it.
* Prefer `observe=True` on action tools over a separate `game_observe` call.
* `game_state` gives exact numbers -- player position, nearby actors, their
  screen coordinates -- for a fraction of what an image costs. Read values from
  there, not off the picture.
* For menus, try `game_ui_dump` first -- but it only sees widgets registered
  through UMG, so a game with custom Slate UI will return nothing useful. When
  that happens, navigate with the pad (most menus accept UP/DOWN/A), or use
  `game_observe(grid=True)` and click with `game_mouse` using the normalized
  coordinates printed on the image.
* Sticks use UE conventions: ly/ry +1 is forward/up.
* `hold=True` leaves input applied after the call, so the character keeps moving
  while you think. Call `game_reset_input` to stop.
* Lockstep (`game_pause`, or the server's --auto-pause option) keeps the game
  frozen between your calls, so thinking costs no game time. Actions then run
  the game for exactly their `duration` in game seconds and freeze it again, so
  time_scale is not needed for precision. Use `game_advance` to wait (for an
  animation, a loading screen, an enemy to approach) and `game_resume` to let
  the game run freely again. `hold=True` input stays applied across advances.
* Playing in the editor (PIE), pad and key input goes to whatever has focus.
  If it seems ignored, call `game_ui_focus(mode="game")` once.
"""

mcp = MCPServer(
    name='ue5-gameplay',
    instructions=INSTRUCTIONS,
    version='0.1.0',
)

_session: GameSession | None = None


def configure(session: GameSession) -> None:
    global _session
    _session = session


def _require_session() -> GameSession:
    if _session is None:  # pragma: no cover - wired up in __main__
        raise ToolError('the gameplay session was never configured')
    return _session


async def _run(func, /, **kwargs):
    """Run a blocking session call off the event loop, with tidy errors."""
    try:
        return await anyio.to_thread.run_sync(functools.partial(func, **kwargs))
    except (SessionError, ConsoleError, CaptureError, ValueError) as exc:
        raise ToolError(str(exc)) from exc


def _dump(report: dict) -> str:
    return json.dumps(report, ensure_ascii=False, indent=2)


def _result(report: dict, image_bytes: bytes | None, image_format: str) -> list[Any]:
    parts: list[Any] = [_dump(report)]
    if image_bytes:
        parts.append(Image(data=image_bytes, format=image_format))
    return parts


async def _observe_after(session: GameSession, action_report: dict, observe: bool,
                         grid: bool, show_ui: bool, max_size: int | None,
                         state: bool = False) -> list[Any]:
    if not observe:
        return [_dump(action_report)]
    report, image_bytes = await _run(
        session.observe, image=True, grid=grid, show_ui=show_ui, max_size=max_size,
        state=state)
    report['action'] = action_report
    return _result(report, image_bytes, session.image_format)


# -- session -------------------------------------------------------------------


@mcp.tool()
async def game_connect(reconnect: bool = False) -> str:
    """Connect to the running game and report what is on the other end.

    Call this first, or after the game has been restarted. `reconnect=True`
    drops the existing sockets and dials again.
    """
    session = _require_session()
    report = await _run(session.connect, reconnect=reconnect)
    return _dump(report)


@mcp.tool()
async def game_status() -> str:
    """Connection state, current level, and any input still being held."""
    session = _require_session()
    report = await _run(session.status)
    return _dump(report)


@mcp.tool()
async def game_reset_input() -> str:
    """Release every held button, centre the sticks, lift the mouse buttons.

    Use this after `hold=True` actions, or any time the character seems stuck
    walking into a wall.
    """
    session = _require_session()
    report = await _run(session.reset_input)
    return _dump(report)


# -- pause / lockstep ----------------------------------------------------------


@mcp.tool()
async def game_pause() -> str:
    """Freeze the game and enter lockstep.

    The game then only runs while an action or game_advance moves it forward.
    The game's own pause state is respected: if its menu has paused it, that
    pause is never cleared from here.
    """
    session = _require_session()
    report = await _run(session.pause)
    return _dump(report)


@mcp.tool()
async def game_resume() -> str:
    """Leave lockstep and let the game run in real time again."""
    session = _require_session()
    report = await _run(session.resume)
    return _dump(report)


@mcp.tool(structured_output=False)
async def game_advance(
    seconds: float = 0.5,
    frames: int = 0,
    observe: bool = True,
    show_ui: bool = True,
    max_size: int | None = None,
    state: bool = False,
) -> list[Any]:
    """Let the game run for `seconds` of game time, or `frames` frames, then
    freeze it again and observe.

    This is how to wait while in lockstep; it enters lockstep if not already
    there. Held input (hold=True) stays applied. `frames` wins over `seconds`.
    """
    session = _require_session()
    result = await _run(session.advance, seconds=seconds, frames=frames)
    return await _observe_after(session, result, observe, False, show_ui, max_size, state)


# -- observation ---------------------------------------------------------------


@mcp.tool(structured_output=False)
async def game_observe(
    image: bool = True,
    grid: bool = False,
    show_ui: bool = True,
    max_size: int | None = None,
    quality: int | None = None,
    log: bool = True,
    log_limit: int = 60,
    log_pattern: str | None = None,
    level: bool = False,
    state: bool = False,
) -> list[Any]:
    """Look at the game: a screenshot plus the log lines since the last look.

    `grid=True` overlays a labelled 0..1 coordinate grid -- turn it on when you
    intend to click something with `game_mouse`. `show_ui=False` hides the
    HUD/UMG overlays. `log_pattern` is a regex filter over the new log lines.
    `state=True` folds in `game_state`, so one call answers what the world looks
    like and what it actually contains.
    """
    session = _require_session()
    report, image_bytes = await _run(
        session.observe, image=image, grid=grid, show_ui=show_ui, max_size=max_size,
        quality=quality, log=log, log_limit=log_limit, log_pattern=log_pattern,
        level=level, state=state)
    return _result(report, image_bytes, session.image_format)


@mcp.tool()
async def game_state(
    radius: float = 5000.0,
    max_actors: int = 24,
    class_filter: str | None = None,
    actors: bool = True,
) -> str:
    """Structured world state -- no screenshot, cheap to call often.

    Returns the level name, world time and pause/dilation, the player pawn's
    transform, velocity and movement mode, the camera, and the nearest actors
    with their distance and their normalized screen position (the same 0..1
    coordinates `game_mouse` takes, so you can aim at what you find here).

    `class_filter` keeps only actors whose class name contains that substring,
    e.g. "Enemy". `radius` is in centimetres. Games can add their own values --
    health, score, quest flags -- by implementing IRemoteGameStateProvider on an
    actor; those show up under "custom".

    Prefer this over reading numbers off the screen: it is exact, and it costs a
    fraction of the tokens an image does.
    """
    session = _require_session()
    report = await _run(session.game_state, radius=radius, max_actors=max_actors,
                        class_filter=class_filter, actors=actors)
    return _dump(report)


@mcp.tool()
async def game_log(limit: int = 100, pattern: str | None = None,
                   since: int | None = None) -> str:
    """New log lines since the last read. `pattern` is a regex filter."""
    session = _require_session()
    report = await _run(session.read_log, limit=limit, pattern=pattern, since=since)
    return _dump(report)


@mcp.tool()
async def game_wait_for_log(pattern: str, timeout: float = 10.0) -> str:
    """Block until a log line matches `pattern`, or the timeout expires.

    This is the assertion primitive for automated tests: fire an action, then
    wait for the line the game prints when the thing you expected happened.
    """
    session = _require_session()
    report = await _run(session.wait_for_log, pattern=pattern, timeout=timeout)
    return _dump(report)


# -- gamepad -------------------------------------------------------------------


@mcp.tool(structured_output=False)
async def game_pad(
    buttons: list[str] | None = None,
    lx: float = 0.0,
    ly: float = 0.0,
    rx: float = 0.0,
    ry: float = 0.0,
    l2: float = 0.0,
    r2: float = 0.0,
    duration: float = 0.2,
    hold: bool = False,
    observe: bool = True,
    grid: bool = False,
    show_ui: bool = True,
    max_size: int | None = None,
    state: bool = False,
) -> list[Any]:
    """Press pad buttons and push sticks for `duration` seconds, then observe.

    buttons: any of A B X Y UP DOWN LEFT RIGHT L1 R1 L2 R2 L3 R3 SELECT START
             HOME TOUCHPAD (aliases: CROSS/CIRCLE/SQUARE/TRIANGLE, LB/RB/LT/RT,
             BACK/OPTIONS/MENU).
    sticks:  lx/ly left stick, rx/ry right stick (camera), l2/r2 analog
             triggers. Range -1..1, UE convention -- ly=+1 is forward.
    hold:    keep this input applied after the call returns, so the character
             keeps moving between your turns. Clear it with game_reset_input.

    Example -- run forward for half a second and look at the result:
        game_pad(ly=1.0, duration=0.5)
    Example -- jump while running:
        game_pad(buttons=["A"], ly=1.0, duration=0.3)
    Example -- move and get exact positions back, not just a picture:
        game_pad(ly=1.0, duration=0.5, state=True)
    """
    session = _require_session()
    sticks = {'lx': lx, 'ly': ly, 'rx': rx, 'ry': ry, 'l2': l2, 'r2': r2}
    action = await _run(session.pad, buttons=buttons or [], sticks=sticks,
                        duration=duration, hold=hold)
    return await _observe_after(session, action, observe, grid, show_ui, max_size, state)


@mcp.tool(structured_output=False)
async def game_pad_sequence(
    steps: list[dict],
    observe: bool = True,
    show_ui: bool = True,
    max_size: int | None = None,
) -> list[Any]:
    """Run several pad states back to back in a single round trip.

    Each step is {"buttons": [...], "sticks": {"ly": 1.0}, "duration": 0.2,
    "gap": 0.05}. Use this for combos and for anything where the timing between
    inputs matters more than looking in between.

    Example -- a three hit combo:
        [{"buttons": ["X"], "duration": 0.1, "gap": 0.25},
         {"buttons": ["X"], "duration": 0.1, "gap": 0.25},
         {"buttons": ["Y"], "duration": 0.1}]
    """
    session = _require_session()
    applied = await _run(session.pad_sequence, steps=steps)
    return await _observe_after(session, {'steps': applied}, observe, False,
                                show_ui, max_size)


# -- keyboard / mouse ----------------------------------------------------------


@mcp.tool(structured_output=False)
async def game_key(
    key: str,
    duration: float = 0.08,
    observe: bool = True,
    show_ui: bool = True,
    max_size: int | None = None,
) -> list[Any]:
    """Tap a keyboard key for `duration` seconds.

    `key` is a single character ("w", "e") or a name: ENTER, ESC, SPACE, TAB,
    SHIFT, CTRL, ALT, UP/DOWN/LEFT/RIGHT, F1-F12, TILDE.
    """
    session = _require_session()
    action = await _run(session.key, key_name=key, duration=duration)
    return await _observe_after(session, action, observe, False, show_ui, max_size)


@mcp.tool(structured_output=False)
async def game_mouse(
    action: str = 'click',
    x: float | None = None,
    y: float | None = None,
    button: str = 'L',
    duration: float = 0.08,
    wheel: int = 0,
    observe: bool = True,
    grid: bool = False,
    show_ui: bool = True,
    max_size: int | None = None,
) -> list[Any]:
    """Move or click the mouse at normalized screen coordinates.

    x/y are 0..1 with the origin at the top left -- exactly the numbers printed
    on a `game_observe(grid=True)` capture, so you can read a target off the
    image and pass it straight in. They are converted to pixels here using the
    game's real resolution.

    action: click, down, up, double, move, setpos, wheel
    button: L, M, R, T1, T2

    This is the fallback that works regardless of how the game builds its UI,
    when game_ui_click cannot see the widget tree.
    """
    session = _require_session()
    result = await _run(session.mouse, action=action, x=x, y=y, button=button,
                        duration=duration, wheel=wheel)
    return await _observe_after(session, result, observe, grid, show_ui, max_size)


# -- console -------------------------------------------------------------------


@mcp.tool()
async def game_console(command: str, settle: float = 0.15, via: str = 'auto') -> str:
    """Run a console command and return the log lines it produced.

    Useful beyond cheats: `stat fps`, `showdebug ai`, and especially
    `getall <ClassName> <PropertyName>` to read gameplay values out of the game
    until a structured state API exists.

    `via` picks the executor and should stay on "auto": when the game is hosted
    by the editor binary the console routes through Python, which auto mode
    detects once and works around. Force it with "cmd" or "python" if needed.
    """
    session = _require_session()
    report = await _run(session.console_command, command=command, settle=settle, via=via)
    return _dump(report)


@mcp.tool()
async def game_time_scale(scale: float = 1.0) -> str:
    """Slow down or speed up the world (`slomo`). 1.0 is normal, 0.0 freezes it.

    Drop to 0.1-0.3 when you need to place an action precisely; the game keeps
    running but each of your turns costs far less game time.
    """
    session = _require_session()
    report = await _run(session.set_time_scale, scale=scale)
    return _dump(report)


# -- UMG -----------------------------------------------------------------------


@mcp.tool()
async def game_ui_dump(mode: str = 'button') -> str:
    """Dump the UMG widget tree. mode: all, button, debug.

    Only sees widgets registered through UMG. A game with custom Slate UI will
    come back empty or error -- that is expected, fall back to the pad or to
    game_observe(grid=True) plus game_mouse.
    """
    session = _require_session()
    report = await _run(session.ui_dump, mode=mode)
    return _dump(report)


@mcp.tool()
async def game_ui_click(widget: str, action: str = 'click') -> str:
    """Click a UMG widget by name. action: click, press, release, hover, unhover.

    Fast and exact when it works; use game_ui_dump first to learn the names.
    """
    session = _require_session()
    report = await _run(session.ui_click, widget_name=widget, action=action)
    return _dump(report)


@mcp.tool()
async def game_ui_focus(mode: str = 'game', widget: str | None = None) -> str:
    """Set the game's input focus. mode: game, ui, game_and_ui, window.

    Bring the window forward and hand focus back to the game with
    mode="game" if input seems to be going nowhere.
    """
    session = _require_session()
    report = await _run(session.ui_focus, mode=mode, widget_name=widget)
    return _dump(report)
