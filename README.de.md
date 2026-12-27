# OpenCode Model Data

**Deutsch** · [English](README.md)

Automatisch aktualisierter Datenbestand der Modelle von **OpenCode Console** und
**OpenCode Go**: Katalog, Listenpreise, Limits, Modalitäten, Free-Klassifikation,
Datenschutz-Hinweise und Änderungs-Log.

Eigenständiger, community-gepflegter Datenbestand für OpenCode-Modellübersichten.
Format angelehnt an den [OpenCode Model Guide](https://github.com/cjrutherford/opencode-model-guide).
Täglich per GitHub Actions, nur Python-Standardbibliothek.

## Quellen

| Quelle | URL | Felder |
| --- | --- | --- |
| models.dev | `https://models.dev/api.json` (Provider `opencode`, `opencode-go`) | Katalog, Preise inkl. Cache/Tarife, Limits, Modalitäten, Fähigkeiten, Release-Datum, `status: deprecated` |
| OpenCode Console | `https://opencode.ai/inference/v1/models` | live verfügbare Console-Modelle |
| OpenCode Go | `https://opencode.ai/inference/go/v1/models` | live verfügbare Go-Modelle |
| Console-Doku | `https://opencode.ai/docs/console/models/` | Free-Liste (befristet, Trial, Stealth, Regionssperren, Feedback-Programm, Zero-Retention), Privacy-Ausnahmen |
| Go-Doku | `https://opencode.ai/docs/console/go/` | in Tabellen genannte Modelle (Bestätigung) |

Es werden keine Werte erfunden oder gewichtet: Was eine Quelle nicht sagt, bleibt
`unknown`/`uncertain`. Free-Klassifikation:

- `limited-time` – in der Doku-Free-Liste, dort als „limited time“ beschrieben
- `open-free` – laut Doku oder Preis 0 gratis; ohne Doku-Eintrag als `uncertain` markiert
- `subscription-included` – Go-Modell mit Preis > 0 (im Go-Abo enthalten)
- `paid` – Console-Modell mit Preis > 0 und ohne Doku-Free-Eintrag

## Dateien

| Datei | Inhalt |
| --- | --- |
| `ingest.py` | Abruf, Parsing, Klassifikation, Diff/Events, Validierung, Schreiben |
| `data/snapshot.json` | kompletter Katalog (`generatedAt`, `models[]`, `sources[]`) |
| `data/scores.json` | Qualitäts-/Benchmarkdaten (noch leer, Schema vorbereitet) |
| `data/events.jsonl` | append-only Änderungs-Log (neu, deprecated, Preisänderung, gratis/ende) |
| `tests/test_ingest.py` | Offline-Tests mit Fixtures |

Das Snapshot-Format ist kompatibel mit dem Format des Model Guide
(`schemaVersion: 1`, `generatedAt`, `models[]` mit `key`, `provider`, `id`, `name`,
`family`, `releaseDate`, `modalities`, `capabilities`, `limits`, `pricing`, `free`,
`availability`, `privacy`, `sources`, `conflicts`, `firstSeen`, `lastSeen`).
`events.jsonl` nutzt dieselben Event-Typen (`model_added`, `deprecated`,
`price_changed`, `free_started`, `free_ended`).

## Lokal

```bash
python3 -m unittest discover -s tests -v   # Offline-Tests
python3 ingest.py                          # Live-Abruf -> data/
python3 ingest.py --data-dir /tmp/test     # anderes Zielverzeichnis
python3 ingest.py --offline-dir fixtures   # ohne Netz (modelsdev.json, models.json, ...)
```

## Automatik

`.github/workflows/ingest.yml` läuft täglich um 13:20 UTC und per Knopfdruck
(`workflow_dispatch`): Tests, Ingest, Commit/Push nach `data/` nur bei Änderungen.
Pflichtquellen müssen erreichbar sein; schlägt der Abruf fehl, bricht der Lauf ab
und der letzte Stand bleibt unverändert.

## Attribution

- [models.dev](https://models.dev) (Datenbasis für Katalog und Preise)
- [OpenCode Docs](https://opencode.ai/docs/console/models/) und OpenCode-Endpunkte

## Lizenz

[MIT + No Capture License (MITNC-1.1)](LICENSE) – source-available, kein OSI-Open-Source (NC bedeutet *No Capture*, nicht NonCommercial). MIT-Rechte für alle außer Parteien, die auf öffentlich verfügbaren Werken trainieren und zugleich öffentliche Forschung asymmetrisch einschränken oder Frontier-KI per VIP-Gate verknappen; seit 27.12.2026 (vorher MIT).
