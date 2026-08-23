# Drives the server the way a real MCP client does: spawn it over stdio, list
# the tools, call a few, and check the content blocks that come back.
#
#   .venv/Scripts/python.exe mcp_client_test.py
# vim:ts=4 sw=4 et:

import asyncio
import json
import pathlib
import sys

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

HERE = pathlib.Path(__file__).parent


def describe(result):
    kinds = []
    for block in result.content:
        if block.type == 'text':
            kinds.append('text(%d chars)' % len(block.text))
        elif block.type == 'image':
            kinds.append('image(%s, %d b64 chars)' % (block.mime_type, len(block.data)))
        else:
            kinds.append(block.type)
    return ', '.join(kinds)


def first_text(result):
    for block in result.content:
        if block.type == 'text':
            return block.text
    return ''


async def main():
    params = StdioServerParameters(
        command=str(HERE / '.venv' / 'Scripts' / 'python.exe'),
        args=['-m', 'ue5_gameplay_mcp'],
        cwd=str(HERE),
    )
    async with stdio_client(params) as (read, write):
        async with ClientSession(read, write) as session:
            init = await session.initialize()
            print('server:', init.server_info.name, init.server_info.version)

            tools = await session.list_tools()
            print('tools:', len(tools.tools))

            result = await session.call_tool('game_connect', {})
            print('\ngame_connect ->', describe(result))
            print(json.dumps(json.loads(first_text(result)), indent=1)[:400])

            result = await session.call_tool('game_observe', {'grid': True, 'log_limit': 5})
            print('\ngame_observe(grid) ->', describe(result))
            assert any(b.type == 'image' for b in result.content), 'expected an image block'

            result = await session.call_tool('game_state', {'max_actors': 3})
            state = json.loads(first_text(result))
            print('\ngame_state -> level=%s player=%s actors=%d' % (
                state['level'], state['player']['class'], len(state['actors'])))
            assert 'screen' in state['actors'][0], 'expected screen coordinates'

            result = await session.call_tool('game_observe',
                                             {'state': True, 'image': False, 'log': False})
            merged = json.loads(first_text(result))
            print('game_observe(state=True) -> keys:', sorted(merged['state'].keys()))

            result = await session.call_tool(
                'game_pad', {'ly': 1.0, 'duration': 0.6, 'observe': True})
            print('\ngame_pad(forward) ->', describe(result))
            print(first_text(result)[:300])

            result = await session.call_tool('game_pad_sequence', {
                'steps': [
                    {'buttons': ['A'], 'duration': 0.1, 'gap': 0.3},
                    {'sticks': {'lx': 1.0}, 'duration': 0.4},
                ],
                'observe': False,
            })
            print('\ngame_pad_sequence ->', first_text(result)[:200])

            result = await session.call_tool('game_console', {'command': 'stat unit'})
            print('\ngame_console ->', first_text(result)[:200])
            await session.call_tool('game_console', {'command': 'stat unit'})  # toggle off

            result = await session.call_tool('game_ui_dump', {'mode': 'button'})
            print('\ngame_ui_dump ->', first_text(result)[:200])

            result = await session.call_tool('game_wait_for_log',
                                             {'pattern': 'nothing_matches_this',
                                              'timeout': 1.0})
            print('\ngame_wait_for_log (expect no match) ->', first_text(result))

            result = await session.call_tool('game_mouse', {'action': 'move',
                                                            'x': 0.5, 'y': 0.5,
                                                            'observe': False})
            print('\ngame_mouse ->', first_text(result))

            result = await session.call_tool('game_reset_input', {})
            print('\ngame_reset_input ->', first_text(result))

            result = await session.call_tool('game_pad', {'buttons': ['NOPE'],
                                                          'observe': False})
            print('\nbad button (expect isError) -> isError=%s %s'
                  % (result.is_error, first_text(result)[:120]))
    print('\nOK')


if __name__ == '__main__':
    sys.exit(asyncio.run(main()))
