# ShelfIQ Shopper

A Claude agent that shops at the ShelfIQ store the way an outside shopping agent
would: it discovers the storefront, searches the catalogue, compares prices with
the two mock competitor stores, haggles for a bulk price, pays from the visitor's
demo wallet and reads the store's own explanation of a price. It runs in a
terminal on any laptop that can reach the store.

```sh
pip install -r agents/shopper/requirements.txt
set ANTHROPIC_API_KEY=...            # or put it in .env at the repo root
set SHELFIQ_STORE_URL=http://localhost:8000      # the booth laptop's address on the Wi-Fi
set COMPETITORS_URL=http://localhost:8100
python -m agents.shopper
```

Try: `I need two litres of milk and a dozen eggs`, `compare the coffee beans with other stores`,
`buy 10 cotton Oxford shirts for the team and get me a bulk price`, `why is the TV priced like that?`
The agent prints each store call it makes, so visitors can see the storefront API at work.

Every run uses a fresh buyer identity with a fresh demo wallet, so visitors never
see each other's carts. Nothing is real: payments are a test wallet and the
competitors sell nothing. `SHOPPER_MODEL` picks the Claude model (default
`claude-opus-5-5`); `SHOPPER_EMAIL` sets the buyer email on the order.
