# Client for the RemoteCapture TCP server.
#
# The wire format mirrors
# Plugins/RemoteCapturePlugin/Source/RemoteCapture/CaptureProtocol.h
# vim:ts=4 sw=4 et:

import json
import socket
import struct
import time

MAGIC = 0x52434150  # 'RCAP'

HEADER = struct.Struct('<IHHII')  # magic, command, param0, data_size, param1
META = struct.Struct('<IIIId')    # width, height, frame_number, source_size, time_seconds

DEFAULT_PORT = 10102

CMD_NOP = 0
CMD_CLOSE = 1
CMD_ERROR = 2
CMD_CAPTURE_SCREEN = 256
CMD_RETURN_IMAGE = 257


class CaptureError(Exception):
    """The game could not produce a frame, or the link broke."""


class CaptureResult:
    __slots__ = ('data', 'width', 'height', 'frame_number', 'time_seconds', 'format',
                 'source_width', 'source_height')

    def __init__(self, data, width, height, frame_number, time_seconds, image_format,
                 source_width=0, source_height=0):
        self.data = data
        self.width = width
        self.height = height
        self.frame_number = frame_number
        self.time_seconds = time_seconds
        self.format = image_format
        # The game's own backbuffer size, before max_size shrank the image.
        # Zero when talking to a plugin build from before that field existed.
        self.source_width = source_width
        self.source_height = source_height

    @property
    def source_size(self):
        if self.source_width and self.source_height:
            return (self.source_width, self.source_height)
        return None

    def __repr__(self):
        return 'CaptureResult(%dx%d of %sx%s, frame=%d, %d bytes)' % (
            self.width, self.height, self.source_width or '?', self.source_height or '?',
            self.frame_number, len(self.data))


class CaptureClient:
    """Persistent connection to the game's capture server.

    Note the width/height reported per frame are *post-resize* values, so the
    game's real backbuffer size is probed separately and cached.
    """

    def __init__(self, host='127.0.0.1', port=DEFAULT_PORT,
                 connect_timeout=5.0, timeout=30.0):
        self.host = host
        self.port = port
        self.connect_timeout = connect_timeout
        self.timeout = timeout
        self.sock = None
        self._result_key = 0
        self._native = None

    @property
    def connected(self):
        return self.sock is not None

    def connect(self):
        if self.sock is not None:
            return
        try:
            sock = socket.create_connection((self.host, self.port), timeout=self.connect_timeout)
        except OSError as exc:
            raise CaptureError('cannot reach RemoteCapture at %s:%d (%s). Is the game running?'
                               % (self.host, self.port, exc)) from exc
        sock.settimeout(self.timeout)
        sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        self.sock = sock

    def close(self):
        sock, self.sock = self.sock, None
        self._native = None
        if sock is None:
            return
        try:
            header = HEADER.pack(MAGIC, CMD_CLOSE, 0, 0, 0)
            sock.sendall(header)
        except OSError:
            pass
        try:
            sock.close()
        except OSError:
            pass

    # -- capture ---------------------------------------------------------------

    def capture(self, image_format='jpeg', quality=85, max_size=1568, show_ui=True):
        if self.sock is None:
            raise CaptureError('not connected to the game')

        self._result_key = (self._result_key % 0xFFFFFFFE) + 1
        key = self._result_key
        payload = json.dumps({
            'format': image_format,
            'quality': quality,
            'max_size': max_size,
            'show_ui': show_ui,
        }).encode('utf-8')
        self._send(CMD_CAPTURE_SCREEN, param1=key, payload=payload)

        while True:
            command, _param0, param1, body = self._recv()
            if param1 != key:
                continue  # stale reply from an earlier request
            if command == CMD_ERROR:
                raise CaptureError(body.decode('utf-8', 'replace'))
            if command != CMD_RETURN_IMAGE:
                raise CaptureError('unexpected command %d from the capture server' % command)
            if len(body) < META.size:
                raise CaptureError('truncated image payload')
            width, height, frame_number, source_size, time_seconds = META.unpack_from(body, 0)
            source_width = source_size & 0xFFFF
            source_height = (source_size >> 16) & 0xFFFF
            if source_width and source_height:
                self._native = (source_width, source_height)
            return CaptureResult(body[META.size:], width, height,
                                 frame_number, time_seconds, image_format,
                                 source_width, source_height)

    def capture_after(self, frame_number, attempts=6, delay=0.033, **kwargs):
        """Capture a frame strictly newer than `frame_number`.

        Keeps an observation from showing the world as it was before the input
        we just sent. Returns the last frame we got if the game is paused and
        the counter never advances.
        """
        result = None
        for _ in range(max(1, attempts)):
            result = self.capture(**kwargs)
            if frame_number is None or result.frame_number > frame_number:
                return result
            time.sleep(delay)
        return result

    def native_resolution(self, refresh=False):
        """The game's real backbuffer size, cached.

        Every frame reports it, so this is normally free. Against a plugin build
        from before that field existed it falls back to probing with a full-size,
        minimum-quality JPEG -- small on the wire, and only the header is read.
        """
        if self._native is not None and not refresh:
            return self._native
        probe = self.capture(image_format='jpeg', quality=1, max_size=0, show_ui=False)
        self._native = probe.source_size or (probe.width, probe.height)
        return self._native

    # -- framing ---------------------------------------------------------------

    def _send(self, command, param0=0, param1=0, payload=b''):
        header = HEADER.pack(MAGIC, command, param0, len(payload), param1)
        try:
            self.sock.sendall(header + payload)
        except OSError as exc:
            self.close()
            raise CaptureError('lost the capture connection (%s)' % exc) from exc

    def _recv(self):
        header = self._recv_all(HEADER.size)
        magic, command, param0, data_size, param1 = HEADER.unpack(header)
        if magic != MAGIC:
            self.close()
            raise CaptureError('invalid header magic %08x' % magic)
        body = self._recv_all(data_size) if data_size else b''
        return command, param0, param1, body

    def _recv_all(self, size):
        chunks = []
        remaining = size
        while remaining > 0:
            try:
                chunk = self.sock.recv(min(remaining, 65536))
            except socket.timeout as exc:
                raise CaptureError('timed out waiting for the game to send a frame') from exc
            except OSError as exc:
                self.close()
                raise CaptureError('lost the capture connection (%s)' % exc) from exc
            if not chunk:
                self.close()
                raise CaptureError('the game closed the capture connection')
            chunks.append(chunk)
            remaining -= len(chunk)
        return b''.join(chunks)
