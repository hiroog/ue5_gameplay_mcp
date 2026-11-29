# Client for the RemoteConsole2 TCP server: input injection, console commands,
# UMG access and the log/result stream.
#
# Nothing in here may write to stdout -- that channel belongs to MCP stdio.
# vim:ts=4 sw=4 et:

import re
import socket
import threading
import time
from collections import deque

from . import protocol as P


class ConsoleError(Exception):
    """The link to the game is down, or the game refused a request."""


class LogRecord:
    __slots__ = ('index', 'text')

    def __init__(self, index, text):
        self.index = index
        self.text = text


class ConsoleClient:
    """Two sockets to RemoteConsole2: one to send on, one registered as a
    receiver so the game can push log lines and command results back."""

    def __init__(self, host='127.0.0.1', port=P.DEFAULT_PORT, log_limit=4000,
                 connect_timeout=5.0, request_timeout=5.0):
        self.host = host
        self.port = port
        self.connect_timeout = connect_timeout
        self.request_timeout = request_timeout

        self._sock = None
        self._send_lock = threading.Lock()
        self._result_key = 0

        self._recv_sock = None
        self._recv_thread = None
        self._running = False

        self._log_lock = threading.Lock()
        self._log_event = threading.Condition(self._log_lock)
        self._logs = deque(maxlen=log_limit)
        self._log_next_index = 0

        self._result_event = threading.Condition(threading.Lock())
        self._results = {}

        self.last_error = None

    # -- connection ------------------------------------------------------------

    @property
    def connected(self):
        return self._sock is not None

    def connect(self):
        if self._sock is not None:
            return
        self._sock = self._open_socket()
        self._running = True
        try:
            self._start_receiver()
        except Exception:
            self.close()
            raise

    def _open_socket(self):
        try:
            sock = socket.create_connection((self.host, self.port), timeout=self.connect_timeout)
        except OSError as exc:
            raise ConsoleError('cannot reach RemoteConsole2 at %s:%d (%s). Is the game running?'
                               % (self.host, self.port, exc)) from exc
        sock.settimeout(None)
        sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        return sock

    # CMD_RECV_SERVER is not acknowledged, and the game only picks it up on its
    # next input tick. Requests sent before then get no listener and time out,
    # so give the registration a tick or two to land.
    RECEIVER_SETTLE = 0.25

    def _start_receiver(self):
        self._recv_sock = self._open_socket()
        self._send_on(self._recv_sock, P.CMD_RECV_SERVER)
        self._recv_thread = threading.Thread(target=self._receive_loop, name='ue5-recv', daemon=True)
        self._recv_thread.start()
        time.sleep(self.RECEIVER_SETTLE)

    def close(self):
        self._running = False
        for attr in ('_recv_sock', '_sock'):
            sock = getattr(self, attr)
            setattr(self, attr, None)
            if sock is not None:
                try:
                    sock.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass
                try:
                    sock.close()
                except OSError:
                    pass
        self._recv_thread = None

    # -- framing ---------------------------------------------------------------

    @staticmethod
    def _send_on(sock, command, payload=b'', param0=0, param1=0):
        header = P.HEADER.pack(P.MAGIC, command, param0, len(payload), param1)
        sock.sendall(header + payload)

    def send(self, command, payload=b'', param0=0, param1=0):
        if self._sock is None:
            raise ConsoleError('not connected to the game')
        with self._send_lock:
            try:
                self._send_on(self._sock, command, payload, param0, param1)
            except OSError as exc:
                self.close()
                raise ConsoleError('lost the connection to the game (%s)' % exc) from exc

    def send_text(self, command, text, param0=0, param1=0):
        self.send(command, (text or '').encode('utf-8'), param0, param1)

    def _receive_loop(self):
        sock = self._recv_sock
        buffer = b''
        while self._running and sock is not None:
            try:
                chunk = sock.recv(65536)
            except OSError as exc:
                self.last_error = str(exc)
                break
            if not chunk:
                break
            buffer += chunk
            while len(buffer) >= P.HEADER.size:
                magic, command, param0, data_size, param1 = P.HEADER.unpack_from(buffer, 0)
                if magic != P.MAGIC:
                    # Unrecoverable desync; drop the stream rather than guess.
                    self.last_error = 'bad header magic %08x on the receive channel' % magic
                    self._running = False
                    break
                total = P.HEADER.size + data_size
                if len(buffer) < total:
                    break
                body = buffer[P.HEADER.size:total]
                buffer = buffer[total:]
                self._dispatch(command, param0, param1, body)
        self._running = False

    def _dispatch(self, command, param0, param1, body):
        if command == P.CMD_RETURN_LOG:
            text = body.decode('utf-8', 'ignore').rstrip('\r\n')
            with self._log_event:
                self._logs.append(LogRecord(self._log_next_index, text))
                self._log_next_index += 1
                self._log_event.notify_all()
        elif command == P.CMD_RETURN_STRING:
            text = body.decode('utf-8', 'ignore')
            with self._result_event:
                self._results[param1] = (text, param0)
                self._result_event.notify_all()

    # -- request/response ------------------------------------------------------

    def _alloc_key(self):
        with self._send_lock:
            self._result_key = (self._result_key + 1) & 0xFFFFFFFF
            return self._result_key

    def request(self, command, param0=0, text=None, timeout=None):
        """Send a GameAccessAPI command and wait for its CMD_RETURN_STRING."""
        wait_for = timeout if timeout is not None else self.request_timeout
        key = self._alloc_key()
        if text is None:
            self.send(command, b'', param0, key)
        else:
            self.send_text(command, text, param0, key)
        deadline = time.monotonic() + wait_for
        with self._result_event:
            while key not in self._results:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise ConsoleError('the game did not answer command %d within %.1fs'
                                       % (command, wait_for))
                self._result_event.wait(remaining)
            text, _param0 = self._results.pop(key)
        return text

    # -- input -----------------------------------------------------------------

    def send_controller(self, sticks, buttons):
        """sticks: 6 wire-encoded uint16 values, buttons: bitmask."""
        payload = P.CONTROLLER.pack(*sticks, buttons)
        self.send(P.CMD_CONTROLLER, payload)

    @staticmethod
    def key_event(key_code, action, char_code=None):
        """(param0, param1) of a keyboard event."""
        if char_code is None:
            char_code = key_code
        return action, ((char_code & 0xFFFF) << 16) | (key_code & 0xFFFF)

    @staticmethod
    def mouse_event(button, action, cursor_x=0, cursor_y=0):
        """(param0, param1) of a mouse event."""
        return (((button & 0xFF) << 8) | (action & 0xFF),
                ((int(cursor_y) & 0xFFFF) << 16) | (int(cursor_x) & 0xFFFF))

    def send_key(self, key_code, action, char_code=None):
        param0, param1 = self.key_event(key_code, action, char_code)
        self.send(P.CMD_KEYBOARD, b'', param0, param1)

    def send_mouse(self, button, action, cursor_x=0, cursor_y=0):
        param0, param1 = self.mouse_event(button, action, cursor_x, cursor_y)
        self.send(P.CMD_MOUSE, b'', param0, param1)

    # -- pause / advance -------------------------------------------------------

    def set_pause(self, mode, timeout=None):
        return self.request(P.CMD_SET_PAUSE, mode, timeout=timeout)

    def advance(self, options_json, timeout=None):
        if len(options_json.encode('utf-8')) > P.MAX_PAYLOAD:
            raise ConsoleError('advance request is too long for the game to read')
        return self.request(P.CMD_ADVANCE, 0, options_json, timeout=timeout)

    # -- game access API -------------------------------------------------------

    def console_command(self, command):
        self.send_text(P.CMD_CONSOLE_CMD, command)

    def print_log(self, text):
        self.send_text(P.CMD_PRINT_LOG, text)

    def ui_dump(self, mode=P.UI_DUMP_ALL, timeout=None):
        return self.request(P.CMD_UI_DUMP, mode, timeout=timeout)

    def ui_button(self, widget_name, action=P.UI_BUTTON_CLICKED):
        self.send_text(P.CMD_UI_BUTTON, widget_name, action, 0)

    def ui_focus(self, mode, widget_name=None):
        # The window has to come forward first or the game ignores input focus.
        self.send(P.CMD_UI_FOCUS, b'', P.UI_FOCUS_WINDOW, 0)
        if widget_name:
            self.send_text(P.CMD_UI_FOCUS, widget_name, mode, 0)
        else:
            self.send(P.CMD_UI_FOCUS, b'', mode, 0)

    def get_level_name(self, timeout=None):
        return self.request(P.CMD_GET_LEVEL_NAME, timeout=timeout)

    def get_console_var(self, var_name, timeout=None):
        return self.request(P.CMD_GET_CONSOLE_VAR, 0, var_name, timeout=timeout)

    def get_game_state(self, options_json='', timeout=None):
        return self.request(P.CMD_GET_GAME_STATE, 0, options_json, timeout=timeout)

    # -- logs ------------------------------------------------------------------

    @property
    def log_cursor(self):
        with self._log_lock:
            return self._log_next_index

    def logs_since(self, index, limit=200, pattern=None):
        """Lines with index >= `index`, oldest dropped first if over `limit`."""
        matcher = re.compile(pattern) if pattern else None
        with self._log_lock:
            selected = [r for r in self._logs if r.index >= index]
            next_index = self._log_next_index
            oldest = self._logs[0].index if self._logs else next_index
        dropped = max(0, oldest - index)
        if matcher:
            selected = [r for r in selected if matcher.search(r.text)]
        truncated = max(0, len(selected) - limit)
        return {
            'lines': [r.text for r in selected[-limit:]],
            'next_index': next_index,
            'dropped': dropped,
            'truncated': truncated,
        }

    def wait_for_log(self, pattern, timeout=10.0, from_index=None):
        """Block until a log line matches, returning the line or None."""
        matcher = re.compile(pattern)
        deadline = time.monotonic() + timeout
        with self._log_event:
            index = self._log_next_index if from_index is None else from_index
            while True:
                for record in self._logs:
                    if record.index >= index and matcher.search(record.text):
                        return record.text
                index = self._log_next_index
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return None
                self._log_event.wait(remaining)
