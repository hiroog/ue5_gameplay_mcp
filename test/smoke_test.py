# End-to-end check against a running game. Not part of the MCP surface.
#
#   uv run --project . python smoke_test.py
# vim:ts=4 sw=4 et:

import sys
import time

from ue5_gameplay_mcp.session import GameSession


def main():
    session = GameSession(max_size=1280, quality=80)

    print('connecting...')
    print(' status:', session.connect())

    print('native resolution:', session.capture.native_resolution())

    print('level:', session.console.get_level_name(timeout=3.0))

    report, image = session.observe(image=True, grid=False, log=True)
    print(' observe:', report.get('frame'), 'log lines:', len(report['log']['lines']))
    open('smoke_plain.jpg', 'wb').write(image)

    report, image = session.observe(image=True, grid=True, log=False)
    print(' observe+grid:', report.get('frame'))
    open('smoke_grid.jpg', 'wb').write(image)

    print('console command...')
    print(' ', session.console_command('stat fps')['output'][:3])

    print('walking forward for 1.0s...')
    before = session.observe(image=True, log=False)[0]['frame']['number']
    session.pad(sticks={'ly': 1.0}, duration=1.0)
    after, image = session.observe(image=True, log=False)
    open('smoke_after_walk.jpg', 'wb').write(image)
    print('  frame %d -> %d' % (before, after['frame']['number']))

    print('jump...')
    session.pad(buttons=['A'], duration=0.15)
    time.sleep(0.4)
    _, image = session.observe(image=True, log=False)
    open('smoke_jump.jpg', 'wb').write(image)

    print('log tail:')
    for line in session.read_log(limit=8)['lines']:
        print('   ', line)

    print('reset input:', session.reset_input())
    session.console_command('stat fps', capture_log=False)  # toggle it back off
    session.close()
    print('OK')
    return 0


if __name__ == '__main__':
    sys.exit(main())
