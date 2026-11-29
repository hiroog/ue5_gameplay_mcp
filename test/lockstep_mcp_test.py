# Lockstep through the MCP surface: spawn the server over stdio with
# --auto-pause and check that game time only moves when a tool moves it.
#
#   uv run test/lockstep_mcp_test.py [screenshot.jpg]
# vim:ts=4 sw=4 et:

import asyncio
import base64
import json
import pathlib
import sys

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

ROOT = pathlib.Path(__file__).resolve().parent.parent


def parse(result):
    assert not result.is_error, result.content[0].text
    return json.loads(next(b.text for b in result.content if b.type == 'text'))


async def main():
    params = StdioServerParameters(
        command=sys.executable,
        args=['-m', 'ue5_gameplay_mcp', '--auto-pause'],
        cwd=str(ROOT),
    )
    async with stdio_client(params) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            names = {tool.name for tool in (await session.list_tools()).tools}
            assert {'game_pause', 'game_resume', 'game_advance'} <= names, names

            async def call(name, **arguments):
                return await session.call_tool(name, arguments)

            async def world_time():
                return parse(await call('game_state', actors=False))['time']

            first = await world_time()
            await asyncio.sleep(1.5)
            second = await world_time()
            assert first['paused'] and first['world'] == second['world'], (first, second)
            print('frozen while idle: world=%.3f' % second['world'])

            report = parse(await call('game_pad', ly=1.0, duration=0.5))
            moved = await world_time()
            print('game_pad(0.5s): advanced %.3f, world +%.3f'
                  % (report['action']['advance']['advanced_seconds'],
                     moved['world'] - second['world']))
            assert moved['paused'] and 0.45 < moved['world'] - second['world'] < 0.6

            result = await call('game_advance', seconds=1.0)
            report = parse(result)
            waited = await world_time()
            print('game_advance(1.0): world +%.3f' % (waited['world'] - moved['world']))
            assert waited['paused'] and abs(waited['world'] - moved['world'] - 1.0) < 0.06
            image = next(b for b in result.content if b.type == 'image')
            if len(sys.argv) > 1:
                pathlib.Path(sys.argv[1]).write_bytes(base64.b64decode(image.data))

            parse(await call('game_resume'))
            await asyncio.sleep(1.0)
            running = await world_time()
            assert not running['paused'] and running['world'] - waited['world'] > 0.8
            print('game_resume: running again')

            parse(await call('game_pause'))
            frozen = await world_time()
            assert frozen['paused']
            print('game_pause: paused')

    # The server has exited, so the game must not have been left frozen.
    print('OK')


if __name__ == '__main__':
    asyncio.run(main())
