# Ties the two TCP links into one gameplay session: input state that survives
# across tool calls, timed macro actions, and observations that pair a frame
# with the log lines it came with.
# vim:ts=4 sw=4 et:

import json
import threading
import time

from . import protocol as P
from .annotate import add_grid
from .capture import CaptureClient, CaptureError
from .console import ConsoleClient, ConsoleError

NEUTRAL_STICKS = {name: 0.0 for name in P.STICK_SLOTS}

# Longest single advance the game accepts, in game seconds.
MAX_ADVANCE = 60.0


class SessionError(Exception):
    """Something the caller can act on: not connected, bad argument, timeout."""


class GameSession:
    def __init__(self, host='127.0.0.1', console_port=P.DEFAULT_PORT, capture_port=10102,
                 image_format='jpeg', quality=80, max_size=1280, grid_step=0.1,
                 connect_timeout=5.0, auto_pause=False):
        self.host = host
        self.console = ConsoleClient(host=host, port=console_port,
                                     connect_timeout=connect_timeout)
        self.capture = CaptureClient(host=host, port=capture_port,
                                     connect_timeout=connect_timeout)

        self.image_format = image_format
        self.quality = quality
        self.max_size = max_size
        self.grid_step = grid_step

        self._lock = threading.RLock()
        self._held_buttons = 0
        self._held_sticks = dict(NEUTRAL_STICKS)
        self._log_cursor = 0
        self._last_frame = None
        self._time_scale = 1.0
        self._console_mode = None

        # Lockstep: the game stays paused between calls and only runs when an
        # action advances it.
        self.auto_pause = auto_pause
        self._lockstep = False

    # -- lifecycle -------------------------------------------------------------

    @property
    def connected(self):
        return self.console.connected and self.capture.connected

    def connect(self, reconnect=False):
        with self._lock:
            if reconnect:
                self.close()
            self.console.connect()
            self.capture.connect()
            self._held_buttons = 0
            self._held_sticks = dict(NEUTRAL_STICKS)
            self._push_controller()
            self._log_cursor = self.console.log_cursor
            self._last_frame = None
            self._console_mode = None
            self._lockstep = False
            if self.auto_pause:
                self._hold()
            return self.status()

    def close(self):
        with self._lock:
            if self.console.connected:
                try:
                    self._held_buttons = 0
                    self._held_sticks = dict(NEUTRAL_STICKS)
                    self._push_controller()
                    if self._lockstep:
                        self.console.send(P.CMD_SET_PAUSE, b'', P.PAUSE_RESUME, 0)
                except ConsoleError:
                    pass
            self._lockstep = False
            self.console.close()
            self.capture.close()

    def require_connection(self):
        if not self.connected:
            self.connect()

    def status(self):
        with self._lock:
            info = {
                'connected': self.connected,
                'host': self.host,
                'console_port': self.console.port,
                'capture_port': self.capture.port,
                'held_buttons': self._decode_buttons(self._held_buttons),
                'held_sticks': {k: v for k, v in self._held_sticks.items() if v},
                'time_scale': self._time_scale,
                'log_cursor': self._log_cursor,
                'console_executor': self._console_mode,
                'lockstep': self._lockstep,
            }
            if self._lockstep:
                try:
                    info['pause'] = self._pause_request(P.PAUSE_QUERY)
                except SessionError as exc:
                    info['pause_error'] = str(exc)
            if self.console.last_error:
                info['receiver_error'] = self.console.last_error
            if self.capture._native:
                info['native_resolution'] = list(self.capture._native)
            info['level'] = None
            for attempt in range(2):
                try:
                    info['level'] = self.console.get_level_name(timeout=2.0)
                    info.pop('level_error', None)
                    break
                except ConsoleError as exc:
                    info['level_error'] = str(exc)
            return info

    # -- pause / lockstep ------------------------------------------------------

    @staticmethod
    def _parse_pause_reply(text):
        reply = json.loads(text)
        if 'error' in reply:
            raise SessionError('the game could not pause or advance: %s' % reply['error'])
        return reply

    def _pause_request(self, mode):
        try:
            return self._parse_pause_reply(self.console.set_pause(mode, timeout=5.0))
        except ConsoleError as exc:
            raise SessionError(
                '%s -- pausing needs CMD_SET_PAUSE / CMD_ADVANCE support in '
                'RemoteConsole2; rebuild the project with the updated plugin.' % exc) from exc

    def _hold(self):
        reply = self._pause_request(P.PAUSE_HOLD)
        self._lockstep = True
        return reply

    def pause(self):
        """Enter lockstep: freeze the game until something advances it."""
        with self._lock:
            self.require_connection()
            return self._hold()

    def resume(self):
        """Leave lockstep and let the game run on its own."""
        with self._lock:
            self.require_connection()
            reply = self._pause_request(P.PAUSE_RESUME)
            self._lockstep = False
            return reply

    def _advance(self, seconds=0.0, frames=0, end_buttons=None, end_sticks=None,
                 events=()):
        """Run the game for a while and hold it again.

        The end state (pad and/or key events) is applied by the game itself after
        the time is up, followed by one frame for it to take effect, so the
        timing does not depend on the network.
        """
        if seconds > MAX_ADVANCE:
            raise SessionError('cannot advance more than %g seconds at once' % MAX_ADVANCE)
        if frames <= 0 and seconds <= 0:
            frames = 1
        options = {'frames': int(frames)} if frames > 0 else {'seconds': round(seconds, 4)}
        end = {}
        if end_buttons is not None:
            sticks = [((value + 0x8000) & 0xFFFF) - 0x8000
                      for value in self._wire_sticks(end_sticks)]
            end['pad'] = sticks + [end_buttons]
        if events:
            end['ev'] = [list(event) for event in events]
        if end:
            options['end'] = end
        # Generous: slow motion stretches game seconds into many real ones.
        timeout = 15.0 + (frames / 10.0 if frames > 0 else seconds * 22.0)
        try:
            text = self.console.advance(json.dumps(options, separators=(',', ':')),
                                        timeout=timeout)
        except ConsoleError as exc:
            raise SessionError('advance failed: %s' % exc) from exc
        return self._parse_pause_reply(text)

    def advance(self, seconds=0.0, frames=0):
        """Let game time pass with the current held input, then pause again."""
        with self._lock:
            self.require_connection()
            if not self._lockstep:
                self._hold()
            return self._advance(seconds=float(seconds), frames=int(frames))

    def _settle(self, frames=2):
        """In lockstep, give input just sent a couple of frames to register."""
        if self._lockstep:
            self._advance(frames=frames)

    # -- controller ------------------------------------------------------------

    @staticmethod
    def _decode_buttons(bits):
        return sorted(name for name, bit in P.PAD_BUTTONS.items() if bits & bit)

    def _wire_sticks(self, sticks):
        return [P.analog_value(sticks.get(name, 0.0), name in P.STICK_INVERTED)
                for name in P.STICK_SLOTS]

    def _push_controller(self, buttons=None, sticks=None):
        buttons = self._held_buttons if buttons is None else buttons
        sticks = self._held_sticks if sticks is None else sticks
        self.console.send_controller(self._wire_sticks(sticks), buttons)

    def reset_input(self):
        """Release every button, centre every stick, lift every mouse button."""
        with self._lock:
            self.require_connection()
            self._held_buttons = 0
            self._held_sticks = dict(NEUTRAL_STICKS)
            self._push_controller()
            for button in P.MOUSE_BUTTONS.values():
                self.console.send_mouse(button, P.MOUSE_UP)
            self._settle()
            return {'held_buttons': [], 'held_sticks': {}}

    def pad(self, buttons=(), sticks=None, duration=0.2, hold=False):
        """Apply a pad state, hold it for `duration`, then restore.

        With hold=True the state stays applied after the call so the character
        keeps running while the agent thinks; game_reset_input clears it.
        """
        with self._lock:
            self.require_connection()
            bits = P.button_bits(buttons)
            merged_sticks = dict(self._held_sticks)
            for name, value in (sticks or {}).items():
                if name not in P.STICK_SLOTS:
                    raise SessionError('unknown stick axis %r (known: %s)'
                                       % (name, ', '.join(P.STICK_SLOTS)))
                merged_sticks[name] = max(-1.0, min(1.0, float(value)))
            merged_buttons = self._held_buttons | bits

            if hold:
                self._held_buttons = merged_buttons
                self._held_sticks = merged_sticks
                self._push_controller()
                report = {'held': True,
                          'buttons': self._decode_buttons(merged_buttons),
                          'sticks': {k: v for k, v in merged_sticks.items() if v}}
                if self._lockstep:
                    report['advance'] = self._advance(seconds=duration)
                elif duration > 0:
                    time.sleep(duration)
                return report

            report = {'held': False,
                      'buttons': self._decode_buttons(merged_buttons),
                      'sticks': {k: v for k, v in merged_sticks.items() if v}}
            self._push_controller(merged_buttons, merged_sticks)
            if self._lockstep:
                try:
                    report['advance'] = self._advance(
                        seconds=duration, end_buttons=self._held_buttons,
                        end_sticks=self._held_sticks)
                except SessionError:
                    self._push_controller()
                    raise
                return report
            try:
                if duration > 0:
                    time.sleep(duration)
            finally:
                # Always fall back to whatever was being held before this call.
                self._push_controller()
            return report

    def pad_sequence(self, steps):
        """Run several pad states back to back inside one round trip."""
        applied = []
        with self._lock:
            for step in steps:
                applied.append(self.pad(
                    buttons=step.get('buttons', ()),
                    sticks=step.get('sticks'),
                    duration=float(step.get('duration', 0.15)),
                    hold=False,
                ))
                gap = float(step.get('gap', 0.0))
                if gap > 0:
                    if self._lockstep:
                        self._advance(seconds=gap)
                    else:
                        time.sleep(gap)
        return applied

    # -- keyboard / mouse ------------------------------------------------------

    def key(self, key_name, duration=0.08):
        with self._lock:
            self.require_connection()
            code = P.keycode(key_name)
            self.console.send_key(code, P.KEY_DOWN)
            if self._lockstep:
                advance = self._advance(seconds=duration,
                                        events=[self.console.key_event(code, P.KEY_UP)])
                return {'key': key_name, 'code': code, 'advance': advance}
            try:
                if duration > 0:
                    time.sleep(duration)
            finally:
                self.console.send_key(code, P.KEY_UP)
            return {'key': key_name, 'code': code}

    def _to_pixels(self, x, y):
        width, height = self.capture.native_resolution()
        return (max(0, min(width - 1, int(round(float(x) * width)))),
                max(0, min(height - 1, int(round(float(y) * height)))),
                width, height)

    def mouse(self, action, x=None, y=None, button='L', duration=0.08, wheel=0):
        """Screen-space mouse input. x/y are normalized 0..1, as labelled on the
        annotated capture, and converted here with the game's real resolution."""
        with self._lock:
            self.require_connection()
            if button not in P.MOUSE_BUTTONS:
                raise SessionError('unknown mouse button %r (known: %s)'
                                   % (button, ', '.join(sorted(P.MOUSE_BUTTONS))))
            code = P.MOUSE_BUTTONS[button]
            result = {'action': action, 'button': button}

            if x is not None and y is not None:
                px, py, width, height = self._to_pixels(x, y)
                result['pixels'] = [px, py]
                result['resolution'] = [width, height]
            else:
                px = py = 0

            if action == 'click' and self._lockstep:
                if x is not None and y is not None:
                    self.console.send_mouse(code, P.MOUSE_SETPOS, px, py)
                    self._advance(frames=1)
                self.console.send_mouse(code, P.MOUSE_DOWN, px, py)
                result['advance'] = self._advance(
                    seconds=duration,
                    events=[self.console.mouse_event(code, P.MOUSE_UP, px, py)])
                return result

            if action == 'move':
                self.console.send_mouse(code, P.MOUSE_MOVE, px, py)
            elif action == 'setpos':
                self.console.send_mouse(code, P.MOUSE_SETPOS, px, py)
            elif action == 'wheel':
                self.console.send_mouse(code, P.MOUSE_WHEEL, int(wheel), 0)
            elif action in ('click', 'down', 'up', 'double'):
                if x is not None and y is not None:
                    self.console.send_mouse(code, P.MOUSE_SETPOS, px, py)
                    if self._lockstep:
                        self._advance(frames=1)
                    else:
                        time.sleep(0.03)
                if action == 'double':
                    self.console.send_mouse(code, P.MOUSE_DCLICK, px, py)
                elif action == 'down':
                    self.console.send_mouse(code, P.MOUSE_DOWN, px, py)
                elif action == 'up':
                    self.console.send_mouse(code, P.MOUSE_UP, px, py)
                else:
                    self.console.send_mouse(code, P.MOUSE_DOWN, px, py)
                    try:
                        if duration > 0:
                            time.sleep(duration)
                    finally:
                        self.console.send_mouse(code, P.MOUSE_UP, px, py)
            else:
                raise SessionError('unknown mouse action %r (move, setpos, click, '
                                   'down, up, double, wheel)' % action)
            self._settle()
            return result

    # -- console ---------------------------------------------------------------

    def _detect_console_mode(self):
        """Work out where GameAccessAPI's console commands actually land.

        FGameAccessAPI::ExecConsoleCommand dispatches to IConsoleCommandExecutor
        implementation [0]. When the game is hosted by the editor binary that
        slot is Python, not Cmd, so a plain console command is parsed as Python
        and fails. Probe once with a token that is invalid either way and read
        the complaint to find out which side we are on.
        """
        if self._console_mode is not None:
            return self._console_mode
        cursor = self.console.log_cursor
        self.console.console_command('__rc2_console_probe__')
        time.sleep(0.35)
        lines = self.console.logs_since(cursor, limit=40)['lines']
        self._console_mode = 'python' if any('LogPython' in line for line in lines) else 'cmd'
        return self._console_mode

    @staticmethod
    def _wrap_for_python(command):
        escaped = command.replace('\\', '\\\\').replace('"', '\\"')
        return 'unreal.SystemLibrary.execute_console_command(None, "%s")' % escaped

    def console_command(self, command, settle=0.15, capture_log=True, via='auto'):
        with self._lock:
            self.require_connection()
            mode = self._detect_console_mode() if via == 'auto' else via
            payload = self._wrap_for_python(command) if mode == 'python' else command
            cursor = self.console.log_cursor
            self.console.console_command(payload)
            if settle > 0:
                time.sleep(settle)
            result = {'command': command, 'executor': mode}
            if capture_log:
                lines = self.console.logs_since(cursor, limit=80)['lines']
                if mode == 'python':
                    # Drop the echo of the wrapper so only the game's own output shows.
                    lines = [line for line in lines if payload not in line]
                result['output'] = lines
            return result

    def set_time_scale(self, scale):
        scale = max(0.0, float(scale))
        with self._lock:
            self.console_command('slomo %g' % scale, settle=0.05, capture_log=False)
            self._time_scale = scale
            return {'time_scale': scale}

    # -- game state ------------------------------------------------------------

    def game_state(self, radius=5000.0, max_actors=24, class_filter=None,
                   actors=True, timeout=5.0):
        """Structured world state: level, time, player, camera, nearby actors.

        Requires the CMD_GET_GAME_STATE support in RemoteConsole2. Against an
        older plugin build the request goes unanswered, so say what to do about
        it rather than surfacing a bare timeout.
        """
        with self._lock:
            self.require_connection()
            options = {'radius': float(radius), 'max_actors': int(max_actors),
                       'actors': bool(actors)}
            if class_filter:
                options['class'] = str(class_filter)
            try:
                text = self.console.get_game_state(json.dumps(options), timeout=timeout)
            except ConsoleError as exc:
                raise SessionError(
                    '%s -- game state needs the CMD_GET_GAME_STATE support in '
                    'RemoteConsole2. If the plugin predates it, rebuild the project; '
                    'until then read values with game_console("getall <Class> <Prop>").'
                    % exc) from exc
            try:
                return json.loads(text)
            except ValueError:
                return {'raw': text}

    # -- observation -----------------------------------------------------------

    def observe(self, image=True, max_size=None, quality=None, show_ui=True,
                grid=False, grid_step=None, image_format=None,
                log=True, log_limit=60, log_pattern=None, level=False,
                state=False, state_radius=5000.0, state_max_actors=12):
        with self._lock:
            self.require_connection()
            report = {}

            if level:
                try:
                    report['level'] = self.console.get_level_name(timeout=2.0)
                except ConsoleError as exc:
                    report['level_error'] = str(exc)

            if state:
                try:
                    report['state'] = self.game_state(radius=state_radius,
                                                      max_actors=state_max_actors)
                except SessionError as exc:
                    report['state_error'] = str(exc)

            image_bytes = None
            if image:
                fmt = (image_format or self.image_format).lower()
                frame = self.capture.capture_after(
                    self._last_frame,
                    image_format=fmt,
                    quality=self.quality if quality is None else quality,
                    max_size=self.max_size if max_size is None else max_size,
                    show_ui=show_ui,
                )
                stale = self._last_frame is not None and frame.frame_number <= self._last_frame
                self._last_frame = frame.frame_number
                image_bytes = frame.data
                report['frame'] = {
                    'number': frame.frame_number,
                    'time_seconds': round(frame.time_seconds, 3),
                    'image_size': [frame.width, frame.height],
                    'format': fmt,
                }
                if stale:
                    report['frame']['stale'] = True
                if grid:
                    step = self.grid_step if grid_step is None else grid_step
                    image_bytes = add_grid(image_bytes, step=step, image_format=fmt,
                                           quality=self.quality if quality is None else quality)
                    report['frame']['grid_step'] = step
                    report['frame']['coordinates'] = (
                        'normalized 0..1, x right / y down; pass these straight to game_mouse')

            if log:
                delta = self.console.logs_since(self._log_cursor, limit=log_limit,
                                                pattern=log_pattern)
                self._log_cursor = delta['next_index']
                report['log'] = delta

            if self._lockstep:
                report['lockstep'] = True
            report['held_buttons'] = self._decode_buttons(self._held_buttons)
            held_sticks = {k: v for k, v in self._held_sticks.items() if v}
            if held_sticks:
                report['held_sticks'] = held_sticks

            return report, image_bytes

    # -- log helpers -----------------------------------------------------------

    def read_log(self, limit=100, pattern=None, since=None, advance=True):
        with self._lock:
            self.require_connection()
            cursor = self._log_cursor if since is None else int(since)
            delta = self.console.logs_since(cursor, limit=limit, pattern=pattern)
            if advance and since is None:
                self._log_cursor = delta['next_index']
            return delta

    def wait_for_log(self, pattern, timeout=10.0):
        with self._lock:
            self.require_connection()
            cursor = self._log_cursor
            if self._lockstep:
                # Nothing gets logged by a frozen game, so run it in slices. The
                # timeout counts game seconds here.
                elapsed = 0.0
                while True:
                    match = self.console.wait_for_log(pattern, timeout=0.05,
                                                      from_index=cursor)
                    if match is not None or elapsed >= timeout:
                        return {'pattern': pattern, 'matched': match is not None,
                                'line': match, 'game_seconds': round(elapsed, 3)}
                    elapsed += self._advance(seconds=0.1)['advanced_seconds'] or 0.1
        match = self.console.wait_for_log(pattern, timeout=timeout, from_index=cursor)
        return {'pattern': pattern, 'matched': match is not None, 'line': match}

    # -- UMG -------------------------------------------------------------------

    def ui_dump(self, mode='all', timeout=3.0):
        with self._lock:
            self.require_connection()
            key = str(mode).lower()
            if key not in P.UI_DUMP_MODES:
                raise SessionError('unknown dump mode %r (%s)'
                                   % (mode, ', '.join(P.UI_DUMP_MODES)))
            try:
                text = self.console.ui_dump(P.UI_DUMP_MODES[key], timeout=timeout)
            except ConsoleError as exc:
                raise SessionError(
                    '%s -- the widget tree is only visible for widgets registered through '
                    'UMG; games with custom Slate UI will not answer. Fall back to '
                    'game_observe(grid=True) plus game_mouse, or pad navigation.' % exc) from exc
            return {'mode': key, 'tree': text}

    def ui_click(self, widget_name, action='click'):
        with self._lock:
            self.require_connection()
            key = str(action).lower()
            if key not in P.UI_BUTTON_ACTIONS:
                raise SessionError('unknown ui action %r (%s)'
                                   % (action, ', '.join(P.UI_BUTTON_ACTIONS)))
            self.console.ui_button(widget_name, P.UI_BUTTON_ACTIONS[key])
            self._settle()
            return {'widget': widget_name, 'action': key}

    def ui_focus(self, mode='game', widget_name=None):
        with self._lock:
            self.require_connection()
            key = str(mode).lower()
            if key not in P.UI_FOCUS_MODES:
                raise SessionError('unknown focus mode %r (%s)'
                                   % (mode, ', '.join(P.UI_FOCUS_MODES)))
            self.console.ui_focus(P.UI_FOCUS_MODES[key], widget_name)
            return {'mode': key, 'widget': widget_name}
