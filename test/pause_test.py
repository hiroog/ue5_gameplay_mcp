# Lockstep / pause behaviour against the UE03 test game (or a build of it).
#
#   uv run test/pause_test.py
# vim:ts=4 sw=4 et:

import os
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

from ue5_gameplay_mcp.session import GameSession  # noqa: E402

FAILURES = []


def check(name, ok, detail=''):
    print('%s %s %s' % ('PASS' if ok else 'FAIL', name, detail))
    if not ok:
        FAILURES.append(name)


def probe(session):
    state = session.game_state(radius=100000, max_actors=0, actors=False)
    custom = {}
    for actor, values in state.get('custom', {}).items():
        custom.update(values)
    custom['time'] = state['time']['world']
    custom['paused'] = state['time']['paused']
    player = state.get('player', {})
    custom['location'] = player.get('location')
    custom['on_ground'] = player.get('on_ground')
    return custom


def distance(a, b):
    return ((a['x'] - b['x']) ** 2 + (a['y'] - b['y']) ** 2) ** 0.5


def main():
    session = GameSession(auto_pause=True)
    session.connect()
    session.advance(seconds=1.0)  # let the pawn settle

    print('-- custom state')
    custom = session.game_state(radius=100000, max_actors=0, actors=False)['custom']
    check('the player pawn reports its state',
          any('jump_started' in v for k, v in custom.items() if k.startswith('TestCharacter')))
    check('a hidden actor (game mode) reports its state',
          any('timer_seconds' in v for k, v in custom.items() if k.startswith('TestGameMode')))
    actors = session.game_state(radius=100000, max_actors=100)['actors']
    check('neither is added to the actor list',
          not any(a['class'] in ('TestCharacter', 'TestGameMode') for a in actors))
    check('ui_dump answers with no widgets', session.ui_dump(mode='button')['tree'] == '')


    print('-- frozen between calls')
    a = probe(session)
    time.sleep(2.0)
    b = probe(session)
    check('world is paused', a['paused'] and b['paused'])
    check('nothing moves while thinking',
          (a['time'], a['ticks'], a['angle']) == (b['time'], b['ticks'], b['angle']),
          '%s -> %s' % (a['ticks'], b['ticks']))
    first = session.observe()[0]['frame']['number']
    second = session.observe()[0]['frame']['number']
    check('capture works while paused', second > first, '%d -> %d' % (first, second))

    print('-- advance')
    before = probe(session)
    reply = session.advance(seconds=1.0)
    after = probe(session)
    gained = after['time'] - before['time']
    check('advance(1.0) runs about one game second', abs(gained - 1.0) < 0.06,
          'world +%.3f, reported %.3f in %d frames'
          % (gained, reply['advanced_seconds'], reply['advanced_frames']))
    check('paused again afterwards', after['paused'])
    before = after
    session.advance(frames=10)
    after = probe(session)
    check('advance(frames=10) ticks exactly 10 times', after['ticks'] - before['ticks'] == 10,
          str(after['ticks'] - before['ticks']))

    print('-- input is neither lost nor doubled')
    before = probe(session)
    for _ in range(5):
        session.pad(buttons=['A'], duration=0.1)
        session.advance(seconds=1.2)  # land
    after = probe(session)
    check('5 pad jumps: 5 started', after['jump_started'] - before['jump_started'] == 5,
          str(after['jump_started'] - before['jump_started']))
    check('5 pad jumps: 5 completed', after['jump_completed'] - before['jump_completed'] == 5,
          str(after['jump_completed'] - before['jump_completed']))
    before = after
    for _ in range(5):
        session.pad(buttons=['X'], duration=0.0)
    after = probe(session)
    check('5 one-frame pad taps: 5 shots', after['shots'] - before['shots'] == 5,
          str(after['shots'] - before['shots']))
    before = after
    session.key('SPACE', duration=0.1)
    session.advance(seconds=1.2)
    after = probe(session)
    check('keyboard tap', after['jump_started'] - before['jump_started'] == 1
          and after['jump_completed'] - before['jump_completed'] == 1)
    before = after
    for _ in range(3):
        session.mouse('click', x=0.5, y=0.5)
    after = probe(session)
    check('3 mouse clicks: 3 shots', after['shots'] - before['shots'] == 3,
          str(after['shots'] - before['shots']))

    print('-- held input across calls')
    start = probe(session)
    session.pad(sticks={'ly': 1.0}, duration=0.3, hold=True)
    a = probe(session)
    time.sleep(1.0)
    b = probe(session)
    check('held stick does not move a paused game', distance(a['location'], b['location']) < 0.01)
    session.advance(seconds=0.3)
    c = probe(session)
    check('held stick keeps moving on advance', distance(b['location'], c['location']) > 50,
          '%.1f then %.1f cm' % (distance(start['location'], a['location']),
                                 distance(b['location'], c['location'])))
    session.reset_input()
    session.advance(seconds=1.0)
    d = probe(session)
    session.advance(seconds=0.5)
    e = probe(session)
    check('reset_input stops the character', distance(d['location'], e['location']) < 1.0)

    before = probe(session)
    session.pad(buttons=['A'], duration=0.2, hold=True)
    for _ in range(3):
        session.advance(seconds=0.2)
    after = probe(session)
    check('held button is not re-triggered by pausing',
          after['jump_started'] - before['jump_started'] == 1
          and after['jump_completed'] == before['jump_completed'],
          'started +%d completed +%d' % (after['jump_started'] - before['jump_started'],
                                         after['jump_completed'] - before['jump_completed']))
    session.reset_input()
    session.advance(seconds=1.0)

    print('-- the game\'s own pause menu')
    session.pad(buttons=['START'], duration=0.1)
    opened = probe(session)
    check('START opens the menu', opened['menu_open'])
    session.advance(seconds=0.5)
    later = probe(session)
    check('the game\'s pause is left in place by advance',
          later['menu_open'] and later['paused'] and later['time'] == opened['time'])
    tree = session.ui_dump(mode='button')['tree']
    check('ui_dump lists the menu button', 'ResumeButton (Button)' in tree, repr(tree))
    session.ui_click('ResumeButton')
    closed = probe(session)
    check('menu button closes it', not closed['menu_open'])
    check('lockstep still holds after the menu', closed['paused'])
    session.advance(seconds=0.5)
    after = probe(session)
    check('time runs again', after['time'] - closed['time'] > 0.4,
          '+%.3f' % (after['time'] - closed['time']))
    session.pad(buttons=['START'], duration=0.1)
    session.pad(buttons=['START'], duration=0.1)
    check('START toggles the menu closed too', not probe(session)['menu_open'])

    print('-- waiting for a log line')
    session.read_log(limit=1)  # only lines from here on count
    before = probe(session)
    result = session.wait_for_log(r'UE03: second \d+', timeout=3.0)
    check('wait_for_log advances the game',
          result['matched'] and probe(session)['time'] > before['time'], str(result))
    check('still paused after waiting', probe(session)['paused'])

    print('-- resume')
    session.resume()
    a = probe(session)
    time.sleep(1.0)
    b = probe(session)
    check('resume lets the game run', not b['paused'] and b['time'] - a['time'] > 0.7,
          '+%.3f' % (b['time'] - a['time']))
    session.pad(buttons=['X'], duration=0.1)
    time.sleep(0.2)
    check('input works without lockstep', probe(session)['shots'] - b['shots'] == 1)

    print('-- client disappearing')
    session.pause()
    # Drop the sockets without asking for a resume, as a killed process would.
    session.console.close()
    session.capture.close()
    other = GameSession()
    other.connect()
    time.sleep(0.5)
    a = probe(other)
    time.sleep(0.5)
    b = probe(other)
    check('game resumes when the client is gone', not b['paused'] and b['time'] > a['time'])

    print('-- reconnecting')
    good = 0
    for _ in range(5):
        other.connect(reconnect=True)
        other.pause()
        good += other.advance(frames=2)['advanced_frames'] >= 2
        other.resume()
    check('replies survive reconnects', good == 5, '%d/5' % good)
    other.close()

    print('\n%d failure(s): %s' % (len(FAILURES), ', '.join(FAILURES)) if FAILURES else '\nOK')
    return 1 if FAILURES else 0


if __name__ == '__main__':
    sys.exit(main())
