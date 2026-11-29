# RemoteConsole2 wire protocol constants.
# Mirrors Plugins/RemoteConsole2/Source/RemoteConsole2/RemoteConsoleServer3.h
# vim:ts=4 sw=4 et:

import struct

MAGIC = 0x70198FB3

HEADER = struct.Struct('<IHHII')    # magic, command, param0, data_size, param1
CONTROLLER = struct.Struct('<6HI')  # analog[6] (int16 sent as unsigned), button bits

DEFAULT_PORT = 10101

# --- commands -----------------------------------------------------------------

CMD_NOP = 0
CMD_EXITSERVER = 1
CMD_CLOSE = 2
CMD_ERROR = 3
CMD_HEARTBEAT = 4
CMD_CONTROLLER = 257
CMD_KEYBOARD = 258
CMD_MOUSE = 259
CMD_RETURN_LOG = 260
CMD_RETURN_STRING = 261
CMD_RECV_SERVER = 384
CMD_CONSOLE_CMD = 513
CMD_PRINT_LOG = 514
CMD_UI_DUMP = 515
CMD_UI_BUTTON = 516
CMD_UI_FOCUS = 517
CMD_GET_LEVEL_NAME = 518
CMD_GET_CONSOLE_VAR = 519
CMD_GET_GAME_STATE = 520
CMD_SET_PAUSE = 521
CMD_ADVANCE = 522

PAUSE_RESUME = 0
PAUSE_HOLD = 1
PAUSE_QUERY = 2

# The game reads a request payload into a 512 byte buffer.
MAX_PAYLOAD = 511

# --- keyboard / mouse actions -------------------------------------------------

KEY_UP = 0
KEY_DOWN = 1
KEY_CHAR = 2
MOUSE_UP = 8
MOUSE_DOWN = 9
MOUSE_DCLICK = 10
MOUSE_WHEEL = 11
MOUSE_MOVE = 12
MOUSE_SETPOS = 13

# --- UI -----------------------------------------------------------------------

UI_BUTTON_CLICKED = 0
UI_BUTTON_PRESSED = 1
UI_BUTTON_RELEASED = 2
UI_BUTTON_HOVERED = 3
UI_BUTTON_UNHOVERED = 4

UI_FOCUS_GAMEONLY = 0
UI_FOCUS_UIONLY = 1
UI_FOCUS_GAMEANDUI = 2
UI_FOCUS_WINDOW = 3
UI_FOCUS_BTOF = 4
UI_FOCUS_BTOF2 = 5

UI_DUMP_ALL = 0
UI_DUMP_BUTTON = 1
UI_DUMP_DEBUG = 2

UI_BUTTON_ACTIONS = {
    'click': UI_BUTTON_CLICKED,
    'press': UI_BUTTON_PRESSED,
    'release': UI_BUTTON_RELEASED,
    'hover': UI_BUTTON_HOVERED,
    'unhover': UI_BUTTON_UNHOVERED,
}

UI_FOCUS_MODES = {
    'game': UI_FOCUS_GAMEONLY,
    'ui': UI_FOCUS_UIONLY,
    'game_and_ui': UI_FOCUS_GAMEANDUI,
    'window': UI_FOCUS_WINDOW,
}

UI_DUMP_MODES = {
    'all': UI_DUMP_ALL,
    'button': UI_DUMP_BUTTON,
    'debug': UI_DUMP_DEBUG,
}

# --- gamepad ------------------------------------------------------------------
#
# Button bits 24-31 (stick directions) are derived by the game from the analog
# values, so they are deliberately absent here.

PAD_BUTTONS = {
    'UP': 1 << 0,
    'DOWN': 1 << 1,
    'LEFT': 1 << 2,
    'RIGHT': 1 << 3,
    'A': 1 << 4,        # FaceButtonBottom / Cross
    'B': 1 << 5,        # FaceButtonRight  / Circle
    'X': 1 << 6,        # FaceButtonLeft   / Square
    'Y': 1 << 7,        # FaceButtonTop    / Triangle
    'L1': 1 << 8,
    'R1': 1 << 9,
    'L2': 1 << 10,      # trigger threshold, digital
    'R2': 1 << 11,
    'L3': 1 << 12,
    'R3': 1 << 13,
    'SELECT': 1 << 14,  # SpecialLeft  / BACK / SHARE
    'START': 1 << 15,   # SpecialRight / OPTIONS
    'HOME': 1 << 16,
    'TOUCHPAD': 1 << 17,
}

# Friendlier aliases so an agent does not have to guess the vocabulary.
PAD_ALIASES = {
    'CROSS': 'A', 'CIRCLE': 'B', 'SQUARE': 'X', 'TRIANGLE': 'Y',
    'LB': 'L1', 'RB': 'R1', 'LT': 'L2', 'RT': 'R2',
    'DPAD_UP': 'UP', 'DPAD_DOWN': 'DOWN', 'DPAD_LEFT': 'LEFT', 'DPAD_RIGHT': 'RIGHT',
    'BACK': 'SELECT', 'OPTIONS': 'START', 'MENU': 'START',
    'M0': 'SELECT', 'M1': 'START', 'M2': 'HOME', 'M3': 'TOUCHPAD',
}

# Analog[] slot order, matching FRemoteInputDevice::SendControllerEvents().
STICK_SLOTS = ('lx', 'ly', 'rx', 'ry', 'l2', 'r2')

# The game negates Y before handing it to Slate, so LeftAnalogY = -ly. We take
# UE semantics at this API (+1 = forward/up) and undo the negation on the wire.
STICK_INVERTED = ('ly', 'ry')

# --- keyboard virtual keys ----------------------------------------------------

VKEY_MAP = {
    'BACKSPACE': 0x08, 'BACK': 0x08,
    'TAB': 0x09,
    'ENTER': 0x0D, 'RETURN': 0x0D,
    'SHIFT': 0x10,
    'CTRL': 0x11, 'CONTROL': 0x11,
    'ALT': 0x12, 'MENU': 0x12,
    'ESC': 0x1B, 'ESCAPE': 0x1B,
    'SPACE': 0x20,
    'PAGEUP': 0x21, 'PRIOR': 0x21,
    'PAGEDOWN': 0x22, 'NEXT': 0x22,
    'END': 0x23,
    'HOME': 0x24,
    'LEFT': 0x25,
    'UP': 0x26,
    'RIGHT': 0x27,
    'DOWN': 0x28,
    'DELETE': 0x2E,
    'F1': 0x70, 'F2': 0x71, 'F3': 0x72, 'F4': 0x73,
    'F5': 0x74, 'F6': 0x75, 'F7': 0x76, 'F8': 0x77,
    'F9': 0x78, 'F10': 0x79, 'F11': 0x7A, 'F12': 0x7B,
    'TILDE': 0xC0, 'BACKQUOTE': 0xC0,
}

MOUSE_BUTTONS = {'L': 0, 'M': 1, 'R': 2, 'T1': 3, 'T2': 4}


def button_bits(names):
    """Turn ['A', 'lb'] into the button bitmask the game expects."""
    bits = 0
    unknown = []
    for raw in names or ():
        name = str(raw).strip().upper()
        name = PAD_ALIASES.get(name, name)
        if name in PAD_BUTTONS:
            bits |= PAD_BUTTONS[name]
        else:
            unknown.append(raw)
    if unknown:
        raise ValueError('unknown pad button(s): %s (known: %s)' % (
            ', '.join(map(str, unknown)),
            ', '.join(sorted(PAD_BUTTONS)),
        ))
    return bits


def keycode(key_name):
    """Virtual key code for a key name or a single character."""
    name = str(key_name)
    upper = name.upper()
    if upper in VKEY_MAP:
        return VKEY_MAP[upper]
    if len(name) == 1:
        return ord(upper)
    raise ValueError('unknown key name %r (known: %s, or a single character)' % (
        key_name, ', '.join(sorted(VKEY_MAP))))


def analog_value(value, invert=False):
    """Float in -1..1 to the unsigned 16-bit field used on the wire."""
    value = max(-1.0, min(1.0, float(value)))
    if invert:
        value = -value
    return int(value * 32767) & 0xFFFF
