# Bring your own agent

ShelfIQ is a demonstration store. Visitors may point their own AI agent at it to
browse the three stores (ShelfIQ and the two mock competitors), compare prices,
open a checkout, bid a bulk price and pay with play money. The owner sees every
bid in the console's decisions inbox and answers it live. Nothing is real: no
goods ship, no money moves.

Hosted store: <https://shelfiq-sjsu.northcentralus.cloudapp.azure.com>. On a
laptop running the stack, replace the host with `http://localhost:8000`.

## Agents that take a connector (Grok, ChatGPT, Claude, Perplexity): shop

Add this remote MCP connector (streamable HTTP, no login, no key):

```
https://shelfiq-sjsu.northcentralus.cloudapp.azure.com/mcp
```

- **Grok**: Settings → Connectors → add custom MCP server → paste the address.
- **ChatGPT**: Settings → Apps & Connectors → Advanced → Developer mode on → Create → paste the address (a paid plan is required).
- **Claude**: Settings → Connectors → Add custom connector → paste the address.
- **Perplexity**: Settings → Connectors → add an MCP server.

Then say, for example:

> Read the store's info. Compare organic whole milk across the three stores,
> then buy 40 cartons for pickup and offer them $2.99 each as a bulk price.

The connector tells the agent, in its own words, that this is a demonstration
with play money and that bids go to the owner. The tools it publishes:

| Tool | What it does |
| --- | --- |
| `store_info` | What the store is, the three stores and their pages, how to shop |
| `search_products`, `compare_prices`, `explain_price` | Catalogue, side-by-side prices, why a price is what it is |
| `start_shopping`, `wallet_balance` | A buyer identity and a $500 demo wallet |
| `create_checkout`, `get_checkout`, `cancel_checkout` | A checkout at the quoted prices |
| `propose_bulk_deal`, `check_offer`, `respond_to_counter` | Bid a lower unit price; the owner accepts, counters or declines in the console |
| `complete_checkout`, `order_status` | Pay from the wallet (simulated) and follow the order |

Every tool goes through the same storefront binding as the browser storefront
and `agents/shopper`, in process. A price, total or wallet balance an agent sees
is the one the store quotes to everyone; `tests/test_agent_access.py` proves it
cent for cent, and `python tools/mcp_shopper.py <address>` is a Claude agent that
shops with nothing but this connector, for rehearsal and as a fallback at the booth.

## Agents that only browse (Meta Muse and AI, Gemini, any assistant with web access): read

Give them the addresses; the pages are plain HTML with the same prices, no login:

- ShelfIQ catalogue, plain HTML: `/catalog` (JSON twin: `/catalog.json`; one product: `/catalog/SKU-001`). The interactive storefront for people, `/shop`, is a JavaScript app; an agent with a real browser can use it too.
- MegaMart: `/competitors/megamart/catalog`; QuickShop: `/competitors/quickshop/catalog`
- Overview for agents: `/llms.txt`

They can list products and compare the three stores. They cannot bid or buy:
that needs a POST, which a browsing agent does not make.

## What the owner sees

A bid appears in **Commerce → Decisions** as a deal with the buyer's note and a
two-hour deadline, and the bell counts it. Approve it, send a counter price, or
decline. The agent's next `check_offer` reports the answer; accepting a counter
reprices the checkout, and completion pays the agreed total from the demo wallet.
Agentic orders land in **Commerce → Orders** like any other.

## Why not UCP for visitors

The store also speaks the Universal Commerce Protocol at `/ucp/v1`. Its public
binding requires signed requests from a registered platform, which a consumer
chat agent cannot produce, so visitors use the connector or the pages above.
