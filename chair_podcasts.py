"""The Korea Chair's own podcasts, The Impossible State and Capital Cable, from their transcripts.

Each episode's transcript is saved to a Google Drive folder when it comes out.
The brief reads that folder (PODCAST_TRANSCRIPTS_FOLDER, a folder ID) through
a service account (GOOGLE_SERVICE_ACCOUNT_JSON, the key file's contents, a
repository secret; the folder is shared with the account's address as a
Viewer). A transcript created in the last FRESH_HOURS that the previous issue
did not already carry is handed to the model, which writes the "From the
Korea Chair" section from it alone.

Google Docs are exported as plain text; .docx files are read from their XML;
.txt and .md are read as they are. Anything else is skipped. Unset, or on any
failure, this returns nothing and the brief is unchanged. Never raises.
"""
from __future__ import annotations

import io
import json
import os
import re
import zipfile
from datetime import datetime, timedelta, timezone
from html import unescape

FRESH_HOURS = 36            # a daily run at 7 AM; the previous issue is checked for repeats
MAX_EPISODES = 2
MAX_CHARS = 24000           # per transcript, in the prompt
_API = "https://www.googleapis.com/drive/v3/files"
_SCOPE = "https://www.googleapis.com/auth/drive.readonly"
_DOC = "application/vnd.google-apps.document"
_DOCX = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"

SHOWS = (
    ("The Impossible State", re.compile(r"impossible\s*state|^\s*IS[\s_-]", re.I),
     "https://www.csis.org/podcasts/impossible-state"),
    ("Capital Cable", re.compile(r"capital\s*cable|^\s*CC[\s_-]", re.I),
     "https://www.csis.org/podcasts/capital-cable"),
)


def show_of(name: str, text: str = "") -> tuple[str, str] | None:
    """(show, show page) from the file name, else the transcript's opening lines."""
    for show, pat, url in SHOWS:
        if pat.search(name or ""):
            return show, url
    head = (text or "")[:600]
    for show, pat, url in SHOWS:
        if re.search(show.replace("The ", ""), head, re.I):
            return show, url
    return None


def episode_title(name: str) -> str:
    """'IS Ep. 214 - Kim's New Constitution (transcript).docx' -> 'Ep. 214 - Kim's New Constitution'"""
    t = re.sub(r"\.(docx|txt|md|pdf)$", "", name or "", flags=re.I)
    t = re.sub(r"\(?\b(final|transcript|clean|edited|v\d+)\b\)?", "", t, flags=re.I)
    for _, pat, _ in SHOWS:
        t = pat.sub("", t, count=1)
    return re.sub(r"\s{2,}", " ", t).strip(" -_|:,")


def docx_text(data: bytes) -> str:
    """The paragraphs of a .docx, one per line."""
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        xml = z.read("word/document.xml").decode("utf-8", "replace")
    paras = []
    for p in re.findall(r"<w:p\b.*?</w:p>", xml, re.S):
        runs = re.findall(r"<w:t(?:\s[^>]*)?>(.*?)</w:t>", p, re.S)
        line = unescape("".join(runs)).strip()
        if line:
            paras.append(line)
    return "\n".join(paras)


def _token(info: dict) -> str:
    from google.oauth2 import service_account
    from google.auth.transport.requests import Request
    creds = service_account.Credentials.from_service_account_info(info, scopes=[_SCOPE])
    creds.refresh(Request())
    return creds.token


def fetch(now: datetime | None = None, previous_titles: set | None = None) -> list[dict]:
    """New transcripts: [{show, show_url, title, created, text}]. Never raises."""
    folder = (os.environ.get("PODCAST_TRANSCRIPTS_FOLDER") or "").strip()
    key = (os.environ.get("GOOGLE_SERVICE_ACCOUNT_JSON") or "").strip()
    if not folder or not key:
        return []
    try:
        import requests
        headers = {"Authorization": f"Bearer {_token(json.loads(key))}"}
        now = now or datetime.now(timezone.utc)
        since = (now - timedelta(hours=FRESH_HOURS)).strftime("%Y-%m-%dT%H:%M:%SZ")
        q = f"'{folder}' in parents and trashed = false and createdTime > '{since}'"
        r = requests.get(_API, headers=headers, timeout=20, params={
            "q": q, "orderBy": "createdTime desc", "pageSize": 10,
            "fields": "files(id,name,mimeType,createdTime)",
            "supportsAllDrives": "true", "includeItemsFromAllDrives": "true"})
        r.raise_for_status()
        out = []
        for f in r.json().get("files", []):
            if len(out) >= MAX_EPISODES:
                break
            mime, name = f.get("mimeType", ""), f.get("name", "")
            if mime == _DOC:
                resp = requests.get(f"{_API}/{f['id']}/export", headers=headers, timeout=30,
                                    params={"mimeType": "text/plain"})
                resp.raise_for_status()
                text = resp.content.decode("utf-8-sig", "replace")
            elif mime == _DOCX or name.lower().endswith((".docx", ".txt", ".md")):
                resp = requests.get(f"{_API}/{f['id']}", headers=headers, timeout=30,
                                    params={"alt": "media", "supportsAllDrives": "true"})
                resp.raise_for_status()
                text = (docx_text(resp.content) if name.lower().endswith(".docx") or mime == _DOCX
                        else resp.content.decode("utf-8-sig", "replace"))
            else:
                continue
            text = re.sub(r"\n{3,}", "\n\n", text).strip()
            show = show_of(name, text)
            title = episode_title(name)
            if not show or len(text) < 1500 or title in (previous_titles or set()):
                continue
            out.append({"show": show[0], "show_url": show[1], "title": title,
                        "created": f.get("createdTime", ""), "text": text})
        if out:
            print(f"    🎙  Korea Chair podcasts: {', '.join(e['show'] + ': ' + e['title'] for e in out)}")
        return out
    except Exception as e:                                      # noqa: BLE001
        print(f"::warning title=Korea Chair podcasts skipped::{e}")
        return []


def _norm(s: str) -> str:
    return re.sub(r"[^0-9a-z가-힣]+", " ", unescape(str(s or "")).lower()).strip()


def validate(items: list, episodes: list[dict]) -> tuple[list[dict], list[str]]:
    """Keep what the transcripts support. Returns (items, log lines).

    An item must name an episode collected today. Its quote must appear in
    that transcript word for word (punctuation aside) or it goes; a summary
    sentence with a figure the transcript does not state goes. The show and
    its page are set from the transcript, never from the model.
    """
    import factcheck
    log, kept = [], []
    by_title = {_norm(e["title"]): e for e in episodes}
    for it in items or []:
        if not isinstance(it, dict):
            continue
        ep = by_title.get(_norm(it.get("episode_title")))
        if not ep:
            ep = next((e for e in episodes if _norm(e["title"]) and _norm(e["title"]) in _norm(it.get("episode_title"))), None)
        if not ep and len(episodes) == 1 and len(items) == 1:
            ep = episodes[0]                # one episode, one item: a reworded title
        if not ep or any(k.get("episode_title") == ep["title"] for k in kept):
            log.append(f"Korea Chair podcast item dropped: no transcript for {it.get('episode_title')!r}")
            continue
        it = dict(it, show=ep["show"], url=ep["show_url"], episode_title=ep["title"] or it.get("episode_title"))
        body = _norm(ep["text"])
        q = str(it.get("key_quote") or "").strip().strip('"“”')
        if q and _norm(q) not in body:
            log.append(f"Korea Chair podcast: quote not in the transcript, removed: {q[:60]!r}")
            it.pop("key_quote", None)
            it.pop("quote_speaker", None)
        vals = factcheck.source_values(ep["text"])
        sents = re.split(r"(?<=[.!?])\s+", str(it.get("summary") or ""))
        good = [s for s in sents if all(factcheck.supported(f, vals) for f in factcheck.figures(s))]
        if len(good) < len(sents):
            log.append(f"Korea Chair podcast: cut {len(sents) - len(good)} sentence(s) with figures "
                       f"not in the transcript")
        it["summary"] = " ".join(good).strip()
        if it["summary"]:
            kept.append(it)
    return kept, log
