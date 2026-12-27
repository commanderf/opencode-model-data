# OpenCode Model Data

**English** · [Deutsch](README.de.md)

Automatically updated dataset of the models available in **OpenCode Console** and
**OpenCode Go**: catalog, list prices, limits, modalities, free classification,
privacy notes and a change log.

Standalone, community-maintained dataset for OpenCode model overviews.
Format inspired by the [OpenCode Model Guide](https://github.com/cjrutherford/opencode-model-guide).
Updated daily by GitHub Actions, Python standard library only.

## Sources

| Source | URL | Fields |
| --- | --- | --- |
| models.dev | `https://models.dev/api.json` (providers `opencode`, `opencode-go`) | catalog, prices incl. cache/tiers, limits, modalities, capabilities, release date, `status: deprecated` |
| OpenCode Console | `https://opencode.ai/inference/v1/models` | live Console model IDs |
| OpenCode Go | `https://opencode.ai/inference/go/v1/models` | live Go model IDs |
| Console docs | `https://opencode.ai/docs/console/models/` | free list (limited time, trial, stealth, region blocks, feedback program, zero retention), privacy exceptions |
| Go docs | `https://opencode.ai/docs/console/go/` | models mentioned in tables (confirmation) |

No values are invented or weighted: whatever a source does not state stays
`unknown`/`uncertain`. Free classification:

- `limited-time` – in the docs free list and described there as “limited time”
- `open-free` – free according to docs or zero price; without a docs entry marked `uncertain`
- `subscription-included` – Go model with price > 0 (included in the Go plan)
- `paid` – Console model with price > 0 and no docs free entry

## Files

| File | Content |
| --- | --- |
| `ingest.py` | fetch, parse, classify, diff/events, validation, write |
| `data/snapshot.json` | full catalog (`generatedAt`, `models[]`, `sources[]`) |
| `data/scores.json` | quality/benchmark data (empty for now, schema prepared) |
| `data/events.jsonl` | append-only change log (added, deprecated, price change, free started/ended) |
| `tests/test_ingest.py` | offline tests with fixtures |

The snapshot format is compatible with the OpenCode Model Guide format
(`schemaVersion: 1`, `generatedAt`, `models[]` with `key`, `provider`, `id`, `name`,
`family`, `releaseDate`, `modalities`, `capabilities`, `limits`, `pricing`, `free`,
`availability`, `privacy`, `sources`, `conflicts`, `firstSeen`, `lastSeen`).
`events.jsonl` uses the same event types (`model_added`, `deprecated`,
`price_changed`, `free_started`, `free_ended`).

## Local usage

```bash
python3 -m unittest discover -s tests -v   # offline tests
python3 ingest.py                          # live fetch -> data/
python3 ingest.py --data-dir /tmp/test     # different target directory
python3 ingest.py --offline-dir fixtures   # no network (modelsdev.json, models.json, ...)
```

## Automation

`.github/workflows/ingest.yml` runs daily at 13:20 UTC and on demand
(`workflow_dispatch`): tests, ingest, commit/push to `data/` only when something
changed. Required sources must be reachable; if a fetch fails the run aborts and
the last snapshot stays untouched.

## Attribution

- [models.dev](https://models.dev) (catalog and price base data)
- [OpenCode Docs](https://opencode.ai/docs/console/models/) and OpenCode endpoints

## License

[MIT + No Capture License (MITNC-1.1)](LICENSE) — source-available, not OSI Open Source (NC means *No Capture*, not NonCommercial). MIT-style rights for everyone except parties that train on publicly available works and then asymmetrically restrict public research or VIP-gate frontier AI access; in place since 2026-12-27 (previously MIT).
