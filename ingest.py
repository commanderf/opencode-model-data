#!/usr/bin/env python3
"""Erzeugt den OpenCode-Modellkatalog aus öffentlichen Quellen.

Quellen:
- https://models.dev/api.json (Provider opencode + opencode-go)
- https://opencode.ai/inference/v1/models (Console, live)
- https://opencode.ai/inference/go/v1/models (Go, live)
- https://opencode.ai/docs/console/models/ (Free-Liste, Privacy-Ausnahmen)
- https://opencode.ai/docs/console/go/ (Go-Doku, Models)

Schreibt data/snapshot.json, data/scores.json und data/events.jsonl.
Nur Python-Standardbibliothek, keine Abhängigkeiten.
"""

from __future__ import annotations

import argparse
import contextlib
import html as html_lib
import json
import re
import sys
import time
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

APP_VERSION = "1.0.0"
SCHEMA_VERSION = 1

MODELSDEV_URL = "https://models.dev/api.json"
CONSOLE_MODELS_URL = "https://opencode.ai/inference/v1/models"
GO_MODELS_URL = "https://opencode.ai/inference/go/v1/models"
CONSOLE_DOCS_URL = "https://opencode.ai/docs/console/models/"
GO_DOCS_URL = "https://opencode.ai/docs/console/go/"

PROVIDERS = ("opencode", "opencode-go")
FREE_KINDS = ("open-free", "limited-time")
USER_AGENT = f"opencode-model-data/{APP_VERSION} (+https://github.com/commanderf/opencode-model-data)"


def now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def norm(name: str) -> str:
    name = html_lib.unescape(name or "")
    return re.sub(r"[^a-z0-9]+", "", name.lower())


def clean_text(raw: str) -> str:
    text = re.sub(r"<[^>]+>", " ", raw or "")
    text = html_lib.unescape(text)
    text = text.replace("\u2019", "'").replace("\u2018", "'")
    text = text.replace("\u201c", '"').replace("\u201d", '"')
    text = text.replace("\u2013", "-").replace("\u2014", "-")
    text = re.sub(r"\s+", " ", text).strip()
    return re.sub(r"\s+([.,;:!?])", r"\1", text)


def fetch_text(url: str, timeout: int = 30, attempts: int = 2) -> str:
    last_error: Exception | None = None
    for attempt in range(attempts):
        try:
            request = urllib.request.Request(
                url,
                headers={"User-Agent": USER_AGENT, "Accept": "*/*"},
            )
            with urllib.request.urlopen(request, timeout=timeout) as response:  # noqa: S310
                raw = response.read()
                charset = response.headers.get_content_charset() or "utf-8"
                return raw.decode(charset, errors="replace")
        except Exception as exc:  # noqa: BLE001
            last_error = exc
            if attempt + 1 < attempts:
                time.sleep(1.0)
    raise RuntimeError(f"Abruf fehlgeschlagen: {url}: {last_error}")


def section(html: str, marker: str) -> str:
    """Abschnitt ab einem Überschriften-Marker bis zur nächsten Überschrift."""
    start = html.find(marker)
    if start < 0:
        return ""
    end = len(html)
    for other in ("<h2 id=", "<h3 id=", "<h2 ", "<h3 "):
        pos = html.find(other, start + len(marker))
        if pos >= 0:
            end = min(end, pos)
    return html[start:end]


# --------------------------------------------------------------------------
# OpenCode-Doku
# --------------------------------------------------------------------------

def classify_training(text: str) -> str:
    lowered = text.lower()
    if "not linked to your identity" in lowered:
        return "may-train"
    if "not use your data for model training" in lowered:
        return "none"
    if "not used for training" in lowered or "not used for model training" in lowered:
        return "none"
    if "for model training" in lowered or "improve the model" in lowered:
        return "may-train"
    if "improve nvidia products" in lowered:
        return "may-train"
    return "unknown"


def retention_days(text: str) -> int | None:
    lowered = text.lower()
    if "zero-retention" in lowered or "not used for training or retained" in lowered:
        return 0
    match = re.search(r"retained for (?:up to )?(\d+) days", lowered)
    if match:
        return int(match.group(1))
    if "retained" in lowered and "not retained" not in lowered:
        return -1  # Aufbewahrung genannt, Dauer unklar
    return None


def privacy_level(raw: str) -> str:
    if raw == "may-train":
        return "may-train"
    if raw == "none":
        return "none"
    return "unknown"


def parse_free_entries(html: str) -> dict[str, dict]:
    """Free-Liste der Console-Doku -> {norm(name): entry}."""
    sect = section(html, '<h3 id="free-models"')
    if not sect:
        sect = section(html, '<h2 id="free-models"')
    result: dict[str, dict] = {}
    for item in re.findall(r"<li>(.*?)</li>", sect, re.S):
        text = clean_text(item)
        if not text:
            continue
        match = re.match(r"^(?P<name>.+?) (?:is|are) (?P<tail>.+)$", text)
        name = (match.group("name") if match else text.split(".")[0]).strip()
        if not name:
            continue
        training = classify_training(text)
        days = retention_days(text)
        flags: list[str] = []
        if re.search(r"limited time", text, re.I):
            flags.append("limited-time")
        if re.search(r"trial use only|trial only|\btrial\b", text, re.I):
            flags.append("trial")
        if re.search(r"stealth", text, re.I):
            flags.append("stealth")
        if re.search(r"not available in ", text, re.I):
            flags.append("region-restricted")
        if re.search(r"zero-retention|not used for training or retained", text, re.I):
            flags.append("zero-retention")
        if training == "may-train":
            flags.append("trains-on-data")
        if re.search(r"feedback|improve the model|improve (?:its|their) model", text, re.I):
            flags.append("feedback-program")
        result[norm(name)] = {
            "name": name,
            "summary": text,
            "limited_time": "limited-time" in flags,
            "flags": flags,
            "training": privacy_level(training),
            "retentionDays": days if days is not None and days >= 0 else None,
        }
    return result


def parse_privacy_exceptions(html: str) -> dict[str, dict]:
    """Privacy-Ausnahmen der Console-Doku -> {norm(name): {training, retentionDays}}."""
    sect = section(html, '<h2 id="privacy"')
    result: dict[str, dict] = {}
    for item in re.findall(r"<li>(.*?)</li>", sect, re.S):
        text = clean_text(item)
        if ":" not in text:
            continue
        raw_name, detail = text.split(":", 1)
        name = re.sub(r"\s*\([^)]*\)\s*$", "", raw_name).strip()
        if not name or re.search(r"\bAPIs?\b", name):
            continue
        entry = {"training": privacy_level(classify_training(detail))}
        days = retention_days(detail)
        if days is not None and days >= 0:
            entry["retentionDays"] = days
        result[norm(name)] = entry
    return result


def parse_go_doc_names(html: str) -> set[str]:
    """In Tabellen der Go-Doku genannte Modellnamen -> normalisierte Namen."""
    names: set[str] = set()
    for table in re.findall(r"<table.*?</table>", html, re.S):
        headers = [
            clean_text(cell)
            for cell in re.findall(r"<th[^>]*>(.*?)</th>", table, re.S)
        ]
        if not headers or "Model" not in headers:
            continue
        model_col = headers.index("Model")
        for row in re.findall(r"<tr[^>]*>(.*?)</tr>", table, re.S):
            cells = [
                clean_text(cell)
                for cell in re.findall(r"<t[dh][^>]*>(.*?)</t[dh]>", row, re.S)
            ]
            if len(cells) > model_col and cells[model_col] and cells[model_col] != "Model":
                names.add(norm(cells[model_col]))
    return names


# --------------------------------------------------------------------------
# models.dev
# --------------------------------------------------------------------------

def to_number(value, fallback: float = 0) -> float:
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return value
    return fallback


def map_pricing(model: dict) -> dict:
    cost = model.get("cost")
    if not isinstance(cost, dict):
        return {
            "currency": "USD",
            "unit": "per_1m_tokens",
            "pricingKnown": False,
            "input": 0,
            "output": 0,
        }
    pricing: dict = {
        "currency": "USD",
        "unit": "per_1m_tokens",
        "pricingKnown": True,
        "input": to_number(cost.get("input")),
        "output": to_number(cost.get("output")),
    }
    if isinstance(cost.get("cache_read"), (int, float)):
        pricing["cacheRead"] = cost["cache_read"]
    if isinstance(cost.get("cache_write"), (int, float)):
        pricing["cacheWrite"] = cost["cache_write"]
    tiers = []
    for tier in cost.get("tiers") or []:
        size = (tier.get("tier") or {}).get("size")
        if not isinstance(size, (int, float)):
            continue
        mapped = {
            "minInputTokens": size,
            "input": to_number(tier.get("input")),
            "output": to_number(tier.get("output")),
        }
        if isinstance(tier.get("cache_read"), (int, float)):
            mapped["cacheRead"] = tier["cache_read"]
        if isinstance(tier.get("cache_write"), (int, float)):
            mapped["cacheWrite"] = tier["cache_write"]
        tiers.append(mapped)
    if tiers:
        pricing["tiers"] = tiers
    over = cost.get("context_over_200k")
    if isinstance(over, dict):
        mapped = {
            "input": to_number(over.get("input")),
            "output": to_number(over.get("output")),
        }
        if isinstance(over.get("cache_read"), (int, float)):
            mapped["cacheRead"] = over["cache_read"]
        if isinstance(over.get("cache_write"), (int, float)):
            mapped["cacheWrite"] = over["cache_write"]
        pricing["contextOver200k"] = mapped
    return pricing


def map_limits(model: dict) -> dict:
    limit = model.get("limit") or {}
    limits = {
        "context": to_number(limit.get("context")),
        "output": to_number(limit.get("output")),
    }
    if isinstance(limit.get("input"), (int, float)):
        limits["input"] = limit["input"]
    return limits


def map_modalities(model: dict) -> dict:
    modalities = model.get("modalities") or {}
    inputs = [str(item) for item in (modalities.get("input") or []) if str(item)]
    outputs = [str(item) for item in (modalities.get("output") or []) if str(item)]
    return {"input": inputs or ["text"], "output": outputs or ["text"]}


def map_capabilities(model: dict) -> dict:
    return {
        "toolCall": model.get("tool_call") is True,
        "reasoning": model.get("reasoning") is True,
        "attachment": model.get("attachment") is True,
        "structuredOutput": model.get("structured_output") is True,
        "temperature": model.get("temperature") is True,
    }


def classify_free(provider: str, model: dict, pricing: dict, docs_free: dict,
                  go_doc_names: set[str] | None = None) -> dict:
    name = model.get("name") or model.get("id") or ""
    model_id = model.get("id") or ""
    entry = docs_free.get(norm(name)) or docs_free.get(norm(model_id))
    zero_price = (
        bool(pricing.get("pricingKnown"))
        and pricing.get("input") == 0
        and pricing.get("output") == 0
    )

    if provider == "opencode":
        if entry:
            kind = "limited-time" if entry["limited_time"] else "open-free"
            return {
                "kind": kind,
                "flags": list(entry["flags"]),
                "status": "confirmed",
            }
        if zero_price:
            return {
                "kind": "open-free",
                "flags": [],
                "status": "uncertain",
                "note": "Not in the official docs free list; free status is unconfirmed.",
            }
        return {"kind": "paid", "flags": []}

    # opencode-go
    if zero_price:
        return {
            "kind": "open-free",
            "flags": [],
            "status": "uncertain",
            "note": "Not in the official docs free list; free status is unconfirmed.",
        }
    if go_doc_names and (norm(name) in go_doc_names or norm(model_id) in go_doc_names):
        return {
            "kind": "subscription-included",
            "flags": ["usage-limited"],
            "status": "confirmed",
        }
    return {
        "kind": "subscription-included",
        "flags": ["usage-limited"],
        "status": "uncertain",
        "note": "Go docs do not list this model; plan inclusion and monthly limit are unconfirmed.",
    }


def map_privacy(model: dict, docs_free: dict, privacy_exceptions: dict) -> dict:
    name = model.get("name") or model.get("id") or ""
    model_id = model.get("id") or ""
    known = privacy_exceptions.get(norm(name)) or privacy_exceptions.get(norm(model_id))
    if known:
        privacy = {"training": known["training"]}
        if "retentionDays" in known:
            privacy["retentionDays"] = known["retentionDays"]
        return privacy
    entry = docs_free.get(norm(name)) or docs_free.get(norm(model_id))
    if entry:
        privacy = {"training": entry["training"]}
        if entry.get("retentionDays") is not None:
            privacy["retentionDays"] = entry["retentionDays"]
        return privacy
    return {"training": "unknown"}


# --------------------------------------------------------------------------
# Snapshot bauen
# --------------------------------------------------------------------------

def build_snapshot(
    modelsdev: dict,
    live_ids: dict[str, set[str]],
    docs_free: dict,
    privacy_exceptions: dict,
    previous: dict | None,
    now: str,
    go_doc_names: set[str] | None = None,
) -> dict:
    previous_by_key = {
        model["key"]: model
        for model in ((previous or {}).get("models") or [])
        if isinstance(model, dict) and model.get("key")
    }
    fetched_at = now
    today = now[:10]
    models = []
    sources = [
        {
            "id": "models.dev",
            "url": MODELSDEV_URL,
            "ok": True,
            "status": "ok",
            "fetchedAt": fetched_at,
            "required": True,
        },
        {
            "id": "opencode.models",
            "url": CONSOLE_MODELS_URL,
            "ok": True,
            "status": "ok",
            "fetchedAt": fetched_at,
            "required": True,
        },
        {
            "id": "opencode-go.models",
            "url": GO_MODELS_URL,
            "ok": True,
            "status": "ok",
            "fetchedAt": fetched_at,
            "required": True,
        },
        {
            "id": "opencode.console-docs",
            "url": CONSOLE_DOCS_URL,
            "ok": True,
            "status": "ok",
            "fetchedAt": fetched_at,
            "required": True,
        },
        {
            "id": "opencode.go-docs",
            "url": GO_DOCS_URL,
            "ok": True,
            "status": "ok",
            "fetchedAt": fetched_at,
            "required": False,
        },
    ]
    refs = [
        {
            "id": source["id"],
            "url": source["url"],
            "fetchedAt": source["fetchedAt"],
        }
        for source in sources
        if source["id"] in ("models.dev", "opencode.models", "opencode-go.models")
    ]
    for provider_id in PROVIDERS:
        provider = modelsdev.get(provider_id)
        if not isinstance(provider, dict) or not isinstance(provider.get("models"), dict):
            raise ValueError(f"models.dev: Provider {provider_id} fehlt")
        for record_id, raw_model in provider["models"].items():
            model = raw_model if isinstance(raw_model, dict) else {}
            model_id = model.get("id") if isinstance(model.get("id"), str) and model.get("id") else record_id
            key = f"{provider_id}/{model_id}"
            previous_model = previous_by_key.get(key) or {}
            pricing = map_pricing(model)
            name = model.get("name") or model_id
            live = model_id in live_ids.get(provider_id, set())
            if live:
                availability = "live"
            elif model.get("status") == "deprecated":
                availability = "deprecated"
            else:
                availability = "unlisted"
            conflicts = []
            if model.get("status") == "deprecated" and live:
                availability = "live"
                conflicts.append(
                    {
                        "field": "availability",
                        "values": [
                            {"source": "models.dev", "value": "deprecated"},
                            {"source": "live-endpoint", "value": "live"},
                        ],
                        "resolution": "preferred",
                        "note": "models.dev marks the model deprecated while a live endpoint still lists it.",
                    }
                )
            free = classify_free(provider_id, model, pricing, docs_free, go_doc_names)
            prev_free = previous_model.get("free") or {}
            if free["kind"] != "paid":
                free["since"] = prev_free.get("since") or today
            record = {
                "key": key,
                "provider": provider_id,
                "id": model_id,
                "name": name,
                "family": model.get("family") or "",
                "releaseDate": model.get("release_date") or "",
                "modalities": map_modalities(model),
                "capabilities": map_capabilities(model),
                "limits": map_limits(model),
                "pricing": pricing,
                "free": free,
                "availability": availability,
                "privacy": map_privacy(model, docs_free, privacy_exceptions),
                "sources": refs,
                "conflicts": conflicts,
                "firstSeen": previous_model.get("firstSeen") or now,
                "lastSeen": now,
            }
            if model.get("description"):
                record["description"] = model["description"]
            models.append(record)

    models.sort(key=lambda item: (PROVIDERS.index(item["provider"]), item["id"].lower()))
    return {
        "schemaVersion": SCHEMA_VERSION,
        "generatedAt": now,
        "models": models,
        "sources": sources,
    }


# --------------------------------------------------------------------------
# Event-Log (Diff zum vorherigen Snapshot)
# --------------------------------------------------------------------------

def money(value) -> str:
    if isinstance(value, (int, float)):
        return f"${value:.2f}"
    return "?"


def build_events(previous: dict | None, current: dict, existing_ids: set[str],
                 now: str) -> list[dict]:
    if not previous or not previous.get("models"):
        return []
    prev_by_key = {model["key"]: model for model in previous.get("models", [])}
    new_by_key = {model["key"]: model for model in current.get("models", [])}
    events: list[dict] = []
    date = now[:10]

    def add(event_type: str, key: str, summary: str, data: dict) -> None:
        event_id = f"{event_type}:{key}:{date}"
        if event_id in existing_ids:
            return
        existing_ids.add(event_id)
        events.append(
            {
                "id": event_id,
                "type": event_type,
                "at": now,
                "modelKey": key,
                "summary": summary,
                "data": data,
                "notify": event_type in ("deprecated", "free_ended"),
            }
        )

    for key, model in new_by_key.items():
        prev = prev_by_key.get(key)
        if not prev:
            if model["availability"] != "deprecated":
                add(
                    "model_added",
                    key,
                    f"{model['name']} was added to the catalog.",
                    {
                        "name": model["name"],
                        "provider": model["provider"],
                        "free": model["free"]["kind"],
                        "availability": model["availability"],
                    },
                )
            continue

        if prev.get("availability") != "deprecated" and model["availability"] == "deprecated":
            add(
                "deprecated",
                key,
                f"{model['name']} is now deprecated.",
                {"from": prev.get("availability", "live"), "to": "deprecated"},
            )

        prev_pricing = prev.get("pricing") or {}
        new_pricing = model.get("pricing") or {}
        if prev_pricing.get("pricingKnown") and new_pricing.get("pricingKnown"):
            parts = []
            for field, label in (
                ("input", "input"),
                ("output", "output"),
                ("cacheRead", "cache read"),
                ("cacheWrite", "cache write"),
            ):
                before = prev_pricing.get(field)
                after = new_pricing.get(field)
                if before != after:
                    parts.append(f"{label} {money(before)} → {money(after)}")
            if parts:
                add(
                    "price_changed",
                    key,
                    f"{model['name']} prices changed: {', '.join(parts)} per 1M tokens.",
                    {"before": prev_pricing, "after": new_pricing},
                )

        prev_kind = (prev.get("free") or {}).get("kind")
        new_kind = (model.get("free") or {}).get("kind")
        prev_is_free = prev_kind in FREE_KINDS
        new_is_free = new_kind in FREE_KINDS
        became_deprecated = (
            prev.get("availability") != "deprecated"
            and model["availability"] == "deprecated"
        )
        if not prev_is_free and new_is_free:
            add(
                "free_started",
                key,
                f"{model['name']} is now free ({new_kind}).",
                {"from": prev_kind, "to": new_kind, "availability": model["availability"]},
            )
        elif prev_is_free and (not new_is_free or became_deprecated):
            reason = "deprecated" if model["availability"] == "deprecated" else new_kind
            add(
                "free_ended",
                key,
                f"{model['name']} is no longer free ({reason}).",
                {"from": prev_kind, "to": new_kind, "availability": model["availability"]},
            )

    return events


# --------------------------------------------------------------------------
# Validierung + Schreiben
# --------------------------------------------------------------------------

def validate_snapshot(snapshot: dict) -> None:
    if snapshot.get("schemaVersion") != SCHEMA_VERSION:
        raise ValueError("schemaVersion ungültig")
    if not snapshot.get("generatedAt"):
        raise ValueError("generatedAt fehlt")
    models = snapshot.get("models")
    if not isinstance(models, list) or not models:
        raise ValueError("keine Modelle im Snapshot")
    seen = set()
    for model in models:
        key = model.get("key")
        if not key or key in seen:
            raise ValueError(f"doppelter/leerer Key: {key!r}")
        seen.add(key)
        for field in ("provider", "id", "name", "free", "pricing", "availability"):
            if field not in model:
                raise ValueError(f"{key}: Feld {field} fehlt")
        kind = (model.get("free") or {}).get("kind")
        if kind not in ("open-free", "limited-time", "subscription-included", "paid"):
            raise ValueError(f"{key}: unbekannte free.kind {kind!r}")
        pricing = model.get("pricing") or {}
        if not isinstance(pricing.get("input"), (int, float)) or not isinstance(
            pricing.get("output"), (int, float)
        ):
            raise ValueError(f"{key}: Preise ungültig")
        if pricing["input"] < 0 or pricing["output"] < 0:
            raise ValueError(f"{key}: negative Preise")
        if model.get("availability") not in ("live", "deprecated", "unlisted"):
            raise ValueError(f"{key}: availability ungültig")


def validate_events(lines: list[str]) -> None:
    seen = set()
    for index, line in enumerate(lines, start=1):
        if not line.strip():
            continue
        event = json.loads(line)
        event_id = event.get("id")
        if not event_id or event_id in seen:
            raise ValueError(f"events.jsonl:{index}: doppelte/leere ID")
        seen.add(event_id)
        for field in ("type", "at", "modelKey", "summary"):
            if not event.get(field):
                raise ValueError(f"events.jsonl:{index}: Feld {field} fehlt")


def validate_scores(data: dict) -> None:
    if data.get("schemaVersion") != SCHEMA_VERSION:
        raise ValueError("scores.json: schemaVersion ungültig")
    if not isinstance(data.get("scores"), list):
        raise ValueError("scores.json: scores ist keine Liste")


def read_text(path: Path) -> str | None:
    try:
        return path.read_text(encoding="utf-8")
    except OSError:
        return None


def read_json(path: Path) -> dict | None:
    text = read_text(path)
    if not text:
        return None
    try:
        value = json.loads(text)
    except ValueError:
        return None
    return value if isinstance(value, dict) else None


def write_text_atomic(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(content, encoding="utf-8")
    tmp.replace(path)


def write_json(path: Path, data: dict) -> None:
    write_text_atomic(path, json.dumps(data, ensure_ascii=False, indent=2) + "\n")


def ingest(data_dir: Path, offline_dir: Path | None = None) -> None:
    now = now_iso()
    if offline_dir:
        def read(name: str) -> str:
            return (offline_dir / name).read_text(encoding="utf-8")

        modelsdev_raw = read("modelsdev.json")
        console_models_raw = read("models.json")
        go_models_raw = read("go-models.json")
        console_docs = read("models-page.html")
        go_docs = read("go-page.html")
    else:
        modelsdev_raw = fetch_text(MODELSDEV_URL, timeout=60)
        console_models_raw = fetch_text(CONSOLE_MODELS_URL)
        go_models_raw = fetch_text(GO_MODELS_URL)
        console_docs = fetch_text(CONSOLE_DOCS_URL)
        go_docs = fetch_text(GO_DOCS_URL)

    modelsdev = json.loads(modelsdev_raw)
    if not isinstance(modelsdev, dict):
        raise ValueError("models.dev-Antwort ist kein Objekt")
    go_doc_names = parse_go_doc_names(go_docs)
    if not go_doc_names:
        print("Hinweis: Go-Doku enthielt keine Modelltabelle", file=sys.stderr)

    live_ids = {
        "opencode": {
            str(item.get("id"))
            for item in (json.loads(console_models_raw).get("data") or [])
            if isinstance(item, dict) and item.get("id")
        },
        "opencode-go": {
            str(item.get("id"))
            for item in (json.loads(go_models_raw).get("data") or [])
            if isinstance(item, dict) and item.get("id")
        },
    }
    if not live_ids["opencode"] or not live_ids["opencode-go"]:
        raise ValueError("Live-Endpoint lieferte keine Modell-IDs")

    docs_free = parse_free_entries(console_docs)
    privacy_exceptions = parse_privacy_exceptions(console_docs)

    snapshot_path = data_dir / "snapshot.json"
    scores_path = data_dir / "scores.json"
    events_path = data_dir / "events.jsonl"

    previous = read_json(snapshot_path)
    snapshot = build_snapshot(
        modelsdev, live_ids, docs_free, privacy_exceptions, previous, now, go_doc_names
    )
    validate_snapshot(snapshot)

    existing_lines = [
        line.strip()
        for line in (read_text(events_path) or "").splitlines()
        if line.strip()
    ]
    existing_ids = set()
    for line in existing_lines:
        with contextlib.suppress(Exception):
            existing_ids.add(json.loads(line).get("id"))
    new_events = build_events(previous, snapshot, existing_ids, now)
    all_lines = existing_lines + [
        json.dumps(event, ensure_ascii=False, separators=(",", ":"))
        for event in new_events
    ]
    validate_events(all_lines)

    scores = {
        "schemaVersion": SCHEMA_VERSION,
        "generatedAt": now,
        "note": "Qualitäts-/Benchmarkdaten sind noch nicht Teil dieses Repos.",
        "scores": [],
    }
    validate_scores(scores)

    write_json(snapshot_path, snapshot)
    write_json(scores_path, scores)
    write_text_atomic(events_path, "\n".join(all_lines) + ("\n" if all_lines else ""))

    live = sum(1 for model in snapshot["models"] if model["availability"] == "live")
    free = sum(1 for model in snapshot["models"] if model["free"]["kind"] in FREE_KINDS)
    print(
        f"{len(snapshot['models'])} Modelle ({live} live, {free} gratis), "
        f"{len(new_events)} neue Events, Snapshot: {now}"
    )


def main() -> int:
    parser = argparse.ArgumentParser(description="OpenCode-Modellkatalog erzeugen")
    parser.add_argument("--data-dir", default="data", help="Zielverzeichnis (Standard: data)")
    parser.add_argument(
        "--offline-dir",
        help="Statt Netz: Verzeichnis mit modelsdev.json, models.json, go-models.json, "
        "models-page.html, go-page.html",
    )
    args = parser.parse_args()
    try:
        ingest(Path(args.data_dir), Path(args.offline_dir) if args.offline_dir else None)
    except Exception as exc:  # noqa: BLE001
        print(f"Fehler: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
