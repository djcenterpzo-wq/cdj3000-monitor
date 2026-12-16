#!/usr/bin/env python3
"""Guitar Center USED Pioneer/AlphaTheta CDJ-3000 / CDJ-3000X monitor.

Queries Guitar Center's public Algolia index (the same search the website
uses). New used listings are sent to ntfy and by email. Topics and SMTP
credentials come from the environment. Secret values are never logged.

A test alert is sent only when TEST_ALERT is true. Scheduled runs leave
that unset, so a commit message that once asked for a test is not repeated.
"""

import json
import os
import re
import smtplib
import ssl
import sys
import time
from datetime import datetime
from email.message import EmailMessage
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
SMTP_HOST = "smtp.gmail.com"
SMTP_PORT = 465
TEST_TEXT = "Prueba del monitor CDJ-3000 desde GitHub Actions"
SECRET_NAMES = ("NTFY_TOPIC", "SMTP_USER", "SMTP_PASS", "MAIL_TO")


def log(message, *, err=False):
    stamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    print(f"{stamp} {message}", file=sys.stderr if err else sys.stdout, flush=True)


def env_value(name):
    return os.environ.get(name, "").strip()


def redact(text):
    redacted = str(text)
    for name in SECRET_NAMES:
        raw = os.environ.get(name, "")
        for value in {raw, raw.strip()}:
            if value:
                redacted = redacted.replace(value, f"<{name}>")
    return redacted


def wants_test_alert():
    return env_value("TEST_ALERT").lower() in {"1", "true", "yes"}


def ntfy_topic():
    return env_value("NTFY_TOPIC")


def smtp_settings():
    user = env_value("SMTP_USER")
    password = env_value("SMTP_PASS")
    recipient = env_value("MAIL_TO")
    missing = [
        name
        for name, value in (("SMTP_USER", user), ("SMTP_PASS", password), ("MAIL_TO", recipient))
        if not value
    ]
    return user, password, recipient, missing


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
        log(f"NTFY FAILED ({redact(exc)})", err=True)
        return False
    log(f"NTFY SENT: {subject}")
    return True


def send_email(subject, body):
    user, password, recipient, missing = smtp_settings()
    if missing:
        log(f"EMAIL FAILED: falta {', '.join(missing)}", err=True)
        return False
    message = EmailMessage()
    message["Subject"] = subject
    message["From"] = user
    message["To"] = recipient
    message.set_content(body[:3800])
    try:
        context = ssl.create_default_context()
        with smtplib.SMTP_SSL(SMTP_HOST, SMTP_PORT, context=context, timeout=30) as smtp:
            smtp.login(user, password)
            smtp.send_message(message)
    except Exception as exc:
        log(f"EMAIL FAILED ({type(exc).__name__}: {redact(exc)})", err=True)
        return False
    log(f"EMAIL SENT: {subject}")
    return True


def deliver(ntfy_subject, email_subject, body, *, priority, tags):
    """Try ntfy and email. Succeeds when at least one channel accepts the alert."""
    topic = ntfy_topic()
    if topic:
        ntfy_ok = publish(topic, ntfy_subject, body, priority=priority, tags=tags)
    else:
        log("NTFY FAILED: falta NTFY_TOPIC", err=True)
        ntfy_ok = False
    email_ok = send_email(email_subject, body)
    if ntfy_ok or email_ok:
        if not (ntfy_ok and email_ok):
            log("un canal falló; el otro envió el aviso")
        return True
    log("fallaron ntfy y el correo", err=True)
    return False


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


def note_fetch_failure(error):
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
        email_subject = "[CDJ-3000] Guitar Center no responde"
        if deliver(subject, email_subject, body, priority=4, tags=["warning"]):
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
    ntfy_ready = bool(ntfy_topic())
    email_missing = smtp_settings()[3]
    if not ntfy_ready and email_missing:
        log(
            "ERROR: no hay ningún canal configurado. "
            "Define NTFY_TOPIC, o SMTP_USER, SMTP_PASS y MAIL_TO.",
            err=True,
        )
        return 1
    if not ntfy_ready:
        log("NTFY_TOPIC no está definido; ese canal no se usará.", err=True)
    if email_missing:
        log(f"Falta {', '.join(email_missing)}; el correo no se usará.", err=True)

    exit_code = 0
    if wants_test_alert():
        log("enviando aviso de prueba")
        if not deliver(TEST_TEXT, TEST_TEXT, TEST_TEXT, priority=5, tags=["loud_sound"]):
            exit_code = 1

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
        note_fetch_failure(exc)
        return 1
    note_fetch_success()
    new = [item for key, item in current.items() if key not in seen]
    log(f"run ok: {len(current)} used CDJ-3000 listings, {len(new)} new")
    for item in new:
        log(f"nuevo {item['id']} {item['title']} {money(item['price'])} {item['store']}")
    if new:
        ntfy_subject = f"[CDJ-3000 monitor] {len(new)} listado(s) NUEVO(S) usado(s) en Guitar Center"
        email_subject = f"[CDJ-3000] {len(new)} usado(s) nuevo(s) en Guitar Center"
        body = f"Nuevos:\n\n{fmt(new)}\n\nBúsqueda: {SEARCH_URL}"
        if not deliver(ntfy_subject, email_subject, body, priority=5, tags=["loud_sound"]):
            log("ningún canal envió el aviso; esos IDs siguen fuera de seen.json para reintentar", err=True)
            return 1
        now = datetime.now().isoformat(timespec="seconds")
        for item in new:
            seen[item["id"]] = {"title": item["title"], "first_seen": now}
        write_json(STATE_PATH, seen)
    else:
        log("sin avisos")
    return exit_code


if __name__ == "__main__":
    sys.exit(main())
