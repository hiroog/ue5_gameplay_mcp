# Entry point for the UE5 gameplay MCP server.
# vim:ts=4 sw=4 et:

import argparse
import atexit
import sys

from . import server as server_module
from .session import GameSession


def build_parser():
    parser = argparse.ArgumentParser(
        prog='ue5-gameplay-mcp',
        description='MCP server that plays a running UE5 game over TCP.')
    parser.add_argument('--host', default='127.0.0.1',
                        help='host the game is listening on (default: %(default)s)')
    parser.add_argument('--console-port', type=int, default=10101,
                        help='RemoteConsole2 port (default: %(default)s)')
    parser.add_argument('--capture-port', type=int, default=10102,
                        help='RemoteCapture port (default: %(default)s)')
    parser.add_argument('--format', choices=['jpeg', 'png'], default='jpeg',
                        help='capture encoding (default: %(default)s)')
    parser.add_argument('--quality', type=int, default=80,
                        help='JPEG quality 1-100 (default: %(default)s)')
    parser.add_argument('--max-size', type=int, default=1280,
                        help='long-edge cap for returned images, 0 for native '
                             '(default: %(default)s)')
    parser.add_argument('--grid-step', type=float, default=0.1,
                        help='spacing of the normalized grid overlay (default: %(default)s)')
    parser.add_argument('--connect-timeout', type=float, default=5.0,
                        help='seconds to wait when dialling the game (default: %(default)s)')
    parser.add_argument('--auto-pause', action='store_true',
                        help='keep the game paused between tool calls (lockstep)')
    parser.add_argument('--transport', choices=['stdio', 'streamable-http'], default='stdio',
                        help='MCP transport (default: %(default)s)')
    parser.add_argument('--mcp-host', default='127.0.0.1',
                        help='bind host for streamable-http (default: %(default)s)')
    parser.add_argument('--mcp-port', type=int, default=14102,
                        help='bind port for streamable-http (default: %(default)s)')
    return parser


def main(argv=None):
    args = build_parser().parse_args(argv)

    session = GameSession(
        host=args.host,
        console_port=args.console_port,
        capture_port=args.capture_port,
        image_format=args.format,
        quality=args.quality,
        max_size=args.max_size,
        grid_step=args.grid_step,
        connect_timeout=args.connect_timeout,
        auto_pause=args.auto_pause,
    )
    server_module.configure(session)

    # Never leave the game with a button stuck down.
    atexit.register(session.close)

    # The game may not be up yet; tools connect on demand, so a failure here is
    # only worth a note on stderr. stdout belongs to the MCP stdio transport.
    # With auto-pause, dialling now would freeze the game before anyone asked
    # for anything, so wait for the first tool call.
    if args.auto_pause:
        print('ue5-gameplay-mcp: auto-pause on, connecting at the first tool call',
              file=sys.stderr)
    else:
        try:
            session.connect()
            print('ue5-gameplay-mcp: connected to %s (console %d, capture %d)'
                  % (args.host, args.console_port, args.capture_port), file=sys.stderr)
        except Exception as exc:
            print('ue5-gameplay-mcp: game not reachable yet (%s); '
                  'tools will connect on first use' % exc, file=sys.stderr)

    try:
        if args.transport == 'streamable-http':
            server_module.mcp.run(transport='streamable-http',
                                  host=args.mcp_host, port=args.mcp_port)
        else:
            server_module.mcp.run(transport='stdio')
    finally:
        session.close()
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
