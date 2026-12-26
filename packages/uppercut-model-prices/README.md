# uppercut-model-prices

What a request to a language model costs, from one table of token prices. Every price carries the vendor's own page and the day it was read. The cost function refuses a model it has no price for.

```sh
pip install uppercut-model-prices
```

macOS, Linux and Windows, Python 3.10 or later, standard library only. The same table and rule for TypeScript are in [`@uppercut-labs/model-prices`](https://github.com/uppercut-labs/js-kit/tree/main/packages/model-prices), and both pass the same cases.

## Use

```python
from datetime import date
from uppercut_model_prices import Usage, cost_ceiling, cost_of

print(cost_of("gemini-3.8-flash", Usage(input_tokens=1_000_000, output_tokens=0), on=date(2026, 12, 31)))
print(cost_of("gemini-3.8-flash", Usage(input_tokens=1_000_000, output_tokens=0), on=date(2027, 1, 1)))
print(cost_ceiling("claude-haiku-5-5", prompt_tokens=100_000, max_output_tokens=2_048, cache_write_duration="5m", on=date(2026, 12, 26)))
cost_of("claude-haiku-9", Usage(input_tokens=1, output_tokens=1))
```

```text
Cost(usd=0.75, micro_usd=750000, is_long_prompt=False)
Cost(usd=1.5, micro_usd=1500000, is_long_prompt=False)
Cost(usd=0.013524, micro_usd=13524, is_long_prompt=False)
UnpricedError: No price for claude-haiku-9
```

## Fail when a price is old

In a build or a scheduled job, name the models your code sends:

```sh
model-prices --max-age-days 30 claude-haiku-5-5 gpt-6-luna
```

It exits 0 when every price is there and young enough, 1 with a line for each that is not, and 2 on wrong use. With no model it checks the whole table.

## Functions

| Function | What it does |
| --- | --- |
| `cost_of(model, Usage(...), is_batch=, on=, prices=)` | The cost of one request |
| `cost_ceiling(model, prompt_tokens=, max_output_tokens=, ...)` | The most it can cost, to set aside in a budget before sending |
| `check_prices(model_ids, max_age_days=, ...)` | A line for each price that is missing or old |
| `load_prices()`, `.find(id)` | The table itself |

`on` is the day of the request, today in UTC when left out. `prices` takes another table of the same shape, such as one with your own contract's rates. `usd` is a plain number. `micro_usd` is millionths of a dollar, rounded up once for the whole request, so a budget that adds them never comes out under the bill.

## Fill in the usage

Vendors count the prompt differently. `input_tokens` here is only what was neither read from a cache nor written to one.

| | Anthropic | OpenAI Responses | Gemini |
| --- | --- | --- | --- |
| `input_tokens` | `input_tokens` | `input_tokens` less the two below | `promptTokenCount` less the one below |
| `cache_read_tokens` | `cache_read_input_tokens` | `input_tokens_details.cached_tokens` | `cachedContentTokenCount` |
| `cache_write_tokens` | `cache_creation.ephemeral_5m_input_tokens` as `5m`, `ephemeral_1h_input_tokens` as `1h` | `input_tokens_details.cache_write_tokens_details.ttl_30m_tokens` as `30m`, `ttl_12h_tokens` as `12h` | |
| `output_tokens` | `output_tokens` | `output_tokens` | `candidatesTokenCount` plus `thoughtsTokenCount` |

## Rules it keeps

- No price means an `UnpricedError`, for an unknown model, a batch where none is sold, or a cache kept for a time that has no price. There is no default and no nearest match.
- A long prompt puts the whole request on the higher rates, and cached tokens count towards the limit.
- A price change the vendor has announced is in the table before it happens, and takes effect by the day of the request.
- The sum is exact whole-number arithmetic. Floating point comes in only at the end.

## Change a price

The table is `src/uppercut_model_prices/prices.json`, and js-kit has a copy that must stay the same. For each entry you touch:

1. Open its `source`, the vendor's own page, and compare every number in the entry. Never copy from memory, from another project or from a price tracker.
2. Set `checkedOn` to today, even when nothing changed.
3. For a change on a known day, add a period with that `startsOn` and keep the old one.
4. When the page cannot be read or does not list the model, leave the model out.

The tests hold the file to its schema and look for slips: a source that is not the vendor's site, a cache read that costs more than input, a batch that costs more than standard. They cannot know that a number is right. Only step 1 does that.

## What is in it

Read on December 26, 2026:

- Anthropic: `claude-fable-5-2`, `claude-fable-5-1`, `claude-opus-5-6`, `claude-opus-5-5`, `claude-opus-4-8`, `claude-sonnet-5-6`, `claude-sonnet-5-5`, `claude-sonnet-4-6`, `claude-haiku-5-5`, `claude-haiku-4-5`
- OpenAI: `gpt-6.2-sol`, `gpt-6.1-sol`, `gpt-6.1-terra`, `gpt-6-luna`, `gpt-6-astra`, `gpt-5.6-luna`, `gpt-5.5`
- Google: `gemini-4-hydrogen`, `gemini-helium`, `gemini-3.8-flash`, `gemini-3.6-flash`, `gemini-3.5-flash-lite`, `gemini-3.1-flash-lite`, `gemini-2.5-flash-lite`

## Limits

- List prices on the vendor's own API, for text, image and video going in and text coming out. Bedrock, Vertex AI and resellers set their own.
- Left out: audio, image output, embeddings, hourly storage of a Gemini cache, tools such as web search, fast and priority modes, and the surcharge for keeping a request in one region.
- Prices from before the first reading are not known. A day before that gets the first period's price.

## License

MIT
