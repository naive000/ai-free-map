# AI Free Map

**English** | [繁體中文](README.zh-TW.md)

**Live (read-only): https://naive000.github.io/ai-free-map/** — rebuilt after every daily fetch. Your triage choices there stay in your browser only.

A daily-updated map of **free AI resources you can actually claim**: free LLM API credits, hackathons, startup cloud programs, AI tool deals, grants, and check-in credits on Chinese AI platforms — merged from 11 upstream sources, de-duplicated, and browsable on a small local dashboard with manual review.

- **~1,700 live items** across 6 categories, refreshed every day by GitHub Actions (23:30 UTC)
- **What changed since your last visit**: new items, items that disappeared, deadlines within 7 days
- **AI signals feed**: new / free / price-cut models on OpenRouter, official Anthropic & OpenAI announcements, Hugging Face trending, Hacker News, and changes on big-vendor startup program pages
- **Manual review** (valid / pending / outdated / broken) saved to `review.json` and auto-committed

> This project only aggregates and links. Terms are always defined by each official page. Nothing is claimed automatically.

> The dashboard UI is currently in **Traditional Chinese**. The data (`data/data.json`) is mostly English, as published by the upstream sources.

## Categories

| Category | What's inside | Live items |
|---|---|---|
| `credit` | Free LLM API credits and free tiers | 441 |
| `startup` | Startup cloud / AI credit programs | 742 |
| `hackathon` | Hackathons and AI bounties (online, regional, in-person) | 275 |
| `deal` | Paid AI tool discounts | 152 |
| `checkin` | Daily check-in credits on Chinese AI platforms | 75 |
| `grant` | AI-related government grants (Grants.gov, NSF) | 9 |

Student-only programs are included but hidden by default (turn them on in ⚙ Preferences); teacher-only and K-12 programs are excluded.

## Quick start

```bash
pip install -r requirements.txt
python3 fetch.py            # fetch all sources → data/data.json
python3 signals.py          # AI signals feed → data/signals.json
./run.sh                    # local server at http://127.0.0.1:7808 (stops after 15 min idle)
```

The data is already committed daily, so you can also just clone and run `./run.sh`.
On Windows, copy `tools/start-ai-intel.vbs` to the desktop and double-click it (starts the server inside WSL, then opens the browser).

### Dashboard views

| View | Purpose |
|---|---|
| Today | New / gone since your last visit, upcoming deadlines, things you saved that expire soon |
| Ask | Type one sentence (e.g. "online hackathons with prize over 10k") — it is parsed into filters and answers with the best pick first |
| AI Signals | Daily AI news and model changes |
| Cards | Browse by category with search, region, online/offline, no-credit-card, tags, sorting |
| Triage inbox | Keep / skip / later / claimed, keyboard-driven (decisions stay local, never pushed) |
| Directory | Everything grouped by provider |

## Data

| File | Content |
|---|---|
| `data/data.json` | Merged items (schema: `schema.json`) |
| `data/signals.json` | AI signals feed |
| `data/history/YYYY-MM-DD.json` | IDs added / gone on that day |
| `data/run.json` | Per-source status of the last run |
| `data/sources/*.json` | Last raw output of each source (reused when a source fails) |
| `review.json` | Manual review results (public) |

Key item fields: `category`, `provider`, `title`, `value`, `claim_deadline` (last day to apply/claim), `validity` (how long the credit lasts), `region`, `requires_card`, `tags`, `sources[]` (what each source says), `review`, `first_seen_at`, `status`.

## Project layout

| Path | Purpose |
|---|---|
| `fetch.py` | Daily entry point: run all adapters → merge → write `data/` |
| `fetch/sources/*.py` | One adapter per source, emitting a unified schema |
| `merge.py` | Provider normalization, de-duplication, stable IDs, gone detection, review overlay |
| `aliases.yaml` / `tags.yaml` | Provider aliases and tag synonyms |
| `signals.py` / `fetch/signals/` | AI signals pipeline |
| `scripts/validate.py` | Schema validation, hard data-quality assertions, quality warnings |
| `server.py` / `web/` | Local server (Python standard library only) and the dashboard |
| `PRODUCT.md` | Product positioning: audience, local vs. web edition, version scope (Chinese) |
| `SPEC.md` | Design spec and decisions (Chinese) |

## Sources & attribution

| Source | Content |
|---|---|
| [luongnv89/freetokens](https://github.com/luongnv89/freetokens) | Free credits, startup programs, deals |
| [aifree.dev](https://aifree.dev) (CC BY 4.0) | Free credits, startup programs |
| [sourcey/startup-credits](https://github.com/sourcey/startup-credits) | Startup programs |
| [nejib1/Free-LLM](https://github.com/nejib1/Free-LLM) | Free LLM APIs |
| [mnfst/awesome-free-llm-apis](https://github.com/mnfst/awesome-free-llm-apis) | Permanently free LLM APIs |
| [precis1onz/tokenation](https://github.com/precis1onz/tokenation) | Artificial Analysis scores |
| [SEPURI-SAI-KRISHNA/Hackathon-Radar](https://github.com/SEPURI-SAI-KRISHNA/Hackathon-Radar) | Hackathons (fallback: Devpost API) |
| [haiying-ai/ai-freebie-radar](https://github.com/haiying-ai/ai-freebie-radar) | Chinese platform check-in credits |
| [Superteam Earn](https://superteam.fun/earn) | AI bounties |
| [Grants.gov](https://www.grants.gov) | US federal grants (AI-related only) |
| [NSF](https://www.nsf.gov/funding) | NSF program announcements |

AI signals: [OpenRouter](https://openrouter.ai) models API, Anthropic and OpenAI news, [Olshansk/rss-feeds](https://github.com/Olshansk/rss-feeds), Hugging Face trending, Hacker News.

## License

The code is released under the [MIT License](LICENSE).
The aggregated data in `data/` comes from the sources listed above and remains subject to each source's own license and terms (e.g. aifree.dev data is CC BY 4.0).
