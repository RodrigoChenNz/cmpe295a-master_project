#!/usr/bin/env python3
"""A shopping agent that knows nothing about ShelfIQ except its connector address.

This is the booth's stand-in for a visitor's own agent (Grok, ChatGPT, Claude with a
custom connector): Claude is given only the MCP tools the store publishes, reads the
store's own briefing, and shops for the person typing. It shares no code with
agents/shopper, which is the point: two different agents, one store, same numbers.

    set ANTHROPIC_API_KEY=...                       # export on macOS/Linux
    python tools/mcp_shopper.py                     # http://localhost:8000/mcp
    python tools/mcp_shopper.py https://shelfiq-sjsu.northcentralus.cloudapp.azure.com/mcp

Type what you want ("compare organic milk across the stores", "buy 40 cartons and
offer $2.99 each"); 'quit' ends the session. Lines can also come from a pipe.
"""

import asyncio
import json
import os
import sys

from anthropic import Anthropic
from mcp import ClientSession
from mcp.client.streamable_http import streamablehttp_client

MODEL = os.getenv("SHOPPER_MODEL", "claude-opus-5-5")
SYSTEM = (
    "You are a shopping assistant working for the person talking to you. You have one connector, to "
    "a store you know nothing else about. Read store_info first and follow its notice. Quote prices "
    "exactly as the tools return them, never from memory. Before paying, state the total and get a "
    "clear yes. Be brief and concrete; money is in US dollars."
)


async def main(url: str) -> None:
    async with streamablehttp_client(url) as (read, write, _):
        async with ClientSession(read, write) as session:
            init = await session.initialize()
            tools = (await session.list_tools()).tools
            print(f"connected to {init.serverInfo.name} at {url}: {len(tools)} tools")
            if init.instructions:
                print("store says:", init.instructions[:160].replace("\n", " "), "...")
            schema = [{"name": t.name, "description": t.description or "", "input_schema": t.inputSchema} for t in tools]
            system = SYSTEM + ("\n\nThe store's own instructions:\n" + init.instructions if init.instructions else "")
            client = Anthropic()
            messages = []
            interactive = sys.stdin.isatty()
            while True:
                if interactive:
                    print("you> ", end="", flush=True)
                line = sys.stdin.readline()
                if not line or line.strip().lower() in ("quit", "exit"):
                    break
                if not interactive:
                    print(f"you> {line.strip()}")
                messages.append({"role": "user", "content": line.strip()})
                while True:
                    response = client.messages.create(
                        model=MODEL, max_tokens=1500, system=system, tools=schema, messages=messages
                    )
                    messages.append({"role": "assistant", "content": response.content})
                    calls = [b for b in response.content if b.type == "tool_use"]
                    if response.stop_reason != "tool_use" or not calls:
                        print("shopper>", "".join(b.text for b in response.content if b.type == "text").strip())
                        break
                    results = []
                    for call in calls:
                        args = call.input if isinstance(call.input, dict) else json.loads(call.input)
                        shown = {k: ("<hidden>" if k == "buyer_id" else v) for k, v in args.items()}
                        print(f"  -> {call.name}({json.dumps(shown)})")
                        result = await session.call_tool(call.name, args)
                        text = "\n".join(c.text for c in result.content if getattr(c, "type", "") == "text") or "(no content)"
                        results.append({"type": "tool_result", "tool_use_id": call.id, "content": text[:20000],
                                        "is_error": bool(result.isError)})
                        if result.isError:
                            print(f"     store: {text[:200]}")
                    messages.append({"role": "user", "content": results})


if __name__ == "__main__":
    target = sys.argv[1] if len(sys.argv) > 1 else os.getenv("SHELFIQ_MCP_URL", "http://localhost:8000/mcp")
    try:
        asyncio.run(main(target))
    except KeyboardInterrupt:
        pass
