#!/usr/bin/env python3
"""Guitar Center USED Pioneer/AlphaTheta CDJ-3000 / CDJ-3000X monitor.

Queries Guitar Center's public Algolia index (the same search the website
uses) and posts new used listings to ntfy. The topic is read from the
NTFY_TOPIC environment variable. There is no email path.
"""

import json
import os
import re
import sys
import time
from datetime import datetime
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parent
STATE_PATH = ROOT / "seen.json"
FAILURE_PATH = ROOT / "fetch_state.json"
SEARCH_URL = "https://www.guitarcenter.com/search?Ntt=pioneer+cdj-3000&filters=condition:Used"
ALGOLIA_URL = "https://7aq22qs8rj-dsn.algolia.net/1/indexes/*/queries"
# Public search-only key embedded in guitarcenter.com. Not a secret.
HEADERS = {
    "x-algolia-application-id": "7AQ22QS8RJ",
    "x-algolia-api-key": "d04d765e552eb08aff3601eae8f2b729",
    "Content-Type": "application/json",
    "Origin": "https://www.guitarcenter.com",
    "Referer": "https://www.guitarcenter.com/",
    "User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36",
}
QUERIES = [
    "cdj-3000",
    "cdj3000",
    "cdj 3000",
    "cdj-3000x",
    "alphatheta cdj-3000x",
    "pioneer dj cdj-3000",
]
MODEL = re.compile(r"cdj[\s\-]*3000(x?)\b", re.I)
BRAND = re.compile(r"pioneer|alphatheta", re.I)
ACCESSORY = re.compile(
    r"\b(case|cover|bag|stand|decksaver|coffin|sleeve|trolley|shield|dust|cable|headphone|pad|mount|skin|rack)\b",
    re.I,
)
# One warning after this many failed runs, then silence until a fetch works.
FAILURE_WARN_AFTER = 3


def log(message, *, err=False):
    stamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    print(f"{stamp} {message}", file=sys.stderr if err else sys.stdout, flush=True)


def require_topic():
    topic = os.environ.get("NTFY_TOPIC", "").strip()
    if not topic:
        log(
            "ERROR: NTFY_TOPIC no está definido. "
            "Configura el secreto del repositorio NTFY_TOPIC (el tema de ntfy) y vuelve a ejecutar.",
            err=True,
        )
        return None
    return topic


def listing_from_hit(hit):
    title = hit.get("displayName") or ""
    match = MODEL.search(title)
    if not match or not BRAND.search(title) or ACCESSORY.search(title):
        return None
    condition = hit.get("condition") or {}
    if condition.get("lvl0") != "Used":
        return None
    sku = hit.get("skuId")
    if not sku:
        return None
    detail = (condition.get("lvl1") or "Used").replace("Used > ", "")
    return {
        "id": sku,
        "title": title,
        "model": "CDJ-3000X" if match.group(1) else "CDJ-3000",
        "price": hit.get("price"),
        "condition": detail,
        "store": hit.get("storeName") or "?",
        "url": "https://www.guitarcenter.com" + (hit.get("seoUrl") or ""),
    }


def _query():
    body = [
        {
            "indexName": "guitarcenter",
            "query": query,
            "hitsPerPage": 100,
            "facetFilters": [["condition.lvl0:Used"]],
            "attributesToRetrieve": ["displayName", "price", "condition", "storeName", "seoUrl", "skuId"],
        }
        for query in QUERIES
    ]
    try:
        response = requests.post(ALGOLIA_URL, headers=HEADERS, json={"requests": body}, timeout=30)
        response.raise_for_status()
    except requests.RequestException as exc:
        detail = ""
        resp = getattr(exc, "response", None)
        if resp is not None:
            snippet = (resp.text or "").replace("\n", " ")[:300]
            detail = f" HTTP {resp.status_code} {snippet}"
        raise RuntimeError(f"{exc.__class__.__name__}: {exc}{detail}") from exc
    try:
        payload = response.json()
    except ValueError as exc:
        raise RuntimeError(f"respuesta Algolia no es JSON: {exc}") from exc
    results = payload.get("results")
    if not isinstance(results, list):
        raise RuntimeError("respuesta Algolia sin 'results'")
    found = {}
    for result in results:
        hits = result.get("hits")
        if not isinstance(hits, list):
            message = result.get("message") or result
            raise RuntimeError(f"consulta Algolia sin hits: {message}")
        for hit in hits:
            listing = listing_from_hit(hit)
            if listing:
                found[listing["id"]] = listing
    return found


def fetch():
    last_error = None
    for attempt in (1, 2):
        try:
            return _query()
        except Exception as exc:
            last_error = exc
            log(f"FETCH ERROR intento {attempt}: {exc!r}", err=True)
            if attempt == 1:
                time.sleep(2)
    raise last_error


def money(price):
    try:
        return f"${float(price):,.2f}"
    except (TypeError, ValueError):
        return "$?"


def fmt(items):
    if not items:
        return "(ninguno por ahora)"
    blocks = []
    for item in items:
        blocks.append(
            f"- [{item['model']}] {item['title']}\n"
            f"  {money(item['price'])} | {item['condition']} | {item['store']}\n"
            f"  {item['url']}"
        )
    return "\n\n".join(blocks)


def publish(topic, subject, body, *, priority, tags):
    payload = {
        "topic": topic,
        "title": subject,
        "message": body[:3800],
        "priority": priority,
        "tags": tags,
    }
    try:
        response = requests.post("https://ntfy.sh/", json=payload, timeout=30)
        response.raise_for_status()
    except requests.RequestException as exc:
        log(f"NTFY FAILED ({exc})", err=True)
        return False
    log(f"NTFY SENT: {subject}")
    return True


def load_json(path, default):
    if not path.exists():
        return default
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        log(f"ERROR: {path.name} no es JSON válido: {exc}", err=True)
        return None
    if not isinstance(data, dict):
        log(f"ERROR: {path.name} debe ser un objeto JSON", err=True)
        return None
    return data


def write_json(path, data):
    text = json.dumps(data, indent=1, ensure_ascii=False) + "\n"
    if path.exists() and path.read_text(encoding="utf-8") == text:
        return False
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(text, encoding="utf-8")
    temporary.replace(path)
    return True


def load_failures():
    data = load_json(FAILURE_PATH, {"consecutive_failures": 0, "warned": False})
    if data is None:
        return None
    try:
        count = int(data.get("consecutive_failures") or 0)
    except (TypeError, ValueError):
        count = 0
    return {"consecutive_failures": max(0, count), "warned": bool(data.get("warned"))}


def note_fetch_failure(topic, error):
    state = load_failures()
    if state is None:
        state = {"consecutive_failures": 0, "warned": False}
    if state["consecutive_failures"] < FAILURE_WARN_AFTER:
        state["consecutive_failures"] += 1
    text = repr(error)
    if len(text) > 500:
        text = text[:500] + "…"
    log(
        f"consulta fallida ({state['consecutive_failures']} seguidas): {text}",
        err=True,
    )
    if state["consecutive_failures"] >= FAILURE_WARN_AFTER and not state["warned"]:
        subject = "[CDJ-3000 monitor] Guitar Center no responde"
        body = (
            f"La consulta al buscador de Guitar Center falló {state['consecutive_failures']} veces seguidas.\n"
            f"Último error: {text}\n\n"
            "No se enviará otro aviso de este fallo hasta que una consulta vuelva a funcionar."
        )
        if publish(topic, subject, body, priority=4, tags=["warning"]):
            state["warned"] = True
    write_json(FAILURE_PATH, state)


def note_fetch_success():
    state = load_failures()
    if state is None:
        return
    if state["consecutive_failures"] == 0 and not state["warned"]:
        return
    write_json(FAILURE_PATH, {"consecutive_failures": 0, "warned": False})
    log("consulta recuperada; el contador de fallos vuelve a cero")


def main():
    topic = require_topic()
    if not topic:
        return 1
    seen = load_json(STATE_PATH, None)
    if seen is None:
        log(
            "ERROR: falta seen.json o no se puede leer. "
            "Sin ese archivo no se distingue un listado nuevo de uno ya avisado, así que no se envía nada.",
            err=True,
        )
        return 1
    try:
        current = fetch()
    except Exception as exc:
        note_fetch_failure(topic, exc)
        return 1
    note_fetch_success()
    new = [item for key, item in current.items() if key not in seen]
    log(f"run ok: {len(current)} used CDJ-3000 listings, {len(new)} new")
    for item in new:
        log(f"nuevo {item['id']} {item['title']} {money(item['price'])} {item['store']}")
    if new:
        subject = f"[CDJ-3000 monitor] {len(new)} listado(s) NUEVO(S) usado(s) en Guitar Center"
        body = f"Nuevos:\n\n{fmt(new)}\n\nBúsqueda: {SEARCH_URL}"
        if not publish(topic, subject, body, priority=5, tags=["loud_sound"]):
            log("el aviso no salió; esos IDs siguen fuera de seen.json para reintentar", err=True)
            return 1
    else:
        log("sin avisos")
        return 0
    now = datetime.now().isoformat(timespec="seconds")
    for item in new:
        seen[item["id"]] = {"title": item["title"], "first_seen": now}
    write_json(STATE_PATH, seen)
    return 0


if __name__ == "__main__":
    sys.exit(main())
