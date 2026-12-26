"""
X (Twitter) signal scraper for the daily brief.

Pulls recent posts from a CURATED ALLOWLIST of authoritative Korea-relevant
accounts (ROK presidential office, ministries, politicians; US officials such
as the ambassador) and returns them as UNCORROBORATED SIGNALS — tips for the
model, never a source of record. SOURCE-OR-SKIP still applies downstream: a
tweet may point the brief at something, but a claim must be confirmed by a real
article before it ships.

Best-effort by design: if no API key is set, or any request fails, this returns
[] and never blocks the pipeline.

CONFIG:
  - Legacy: set one of TWITTERAPI_KEY / TWITTERAPI_IO_KEY / X_SCRAPER_KEY.
  - Paid timeline alternative: X_SIGNAL_PROVIDER=blipbird and BLIPBIRD_API_KEY.
    A full page per handle is billed before the age and item filters.
  - Handles: edit X_ACCOUNTS below. VERIFY every handle — a wrong handle scrapes
    the wrong account. Remove the "verify": True flag once you've confirmed one.
"""
import os
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone, timedelta

import requests

_API_ENDPOINT = "https://api.twitterapi.io/twitter/user/last_tweets"
_KEY_ENV_NAMES = ("TWITTERAPI_KEY", "TWITTERAPI_IO_KEY", "X_SCRAPER_KEY")


def _timeline_config():
    provider = os.getenv("X_SIGNAL_PROVIDER", "twitterapi").strip().lower()
    if provider == "blipbird":
        return "https://api.blipbird.com/twitter/user/last_tweets", os.getenv("BLIPBIRD_API_KEY", "").strip()
    if provider == "twitterapi":
        for name in _KEY_ENV_NAMES:
            key = os.getenv(name, "").strip()
            if key:
                return _API_ENDPOINT, key
    return None, None


# ── CURATED ALLOWLIST ────────────────────────────────────────────────────────
# {handle (no @), display name}. "verify": True = handle not yet confirmed by a
# human; it is STILL scraped, but flag it in the log so you don't trust a wrong
# account. Confirm each handle on x.com, fix as needed, then drop the flag.
X_ACCOUNTS = {
    "ROK Presidential": [
        {"handle": "Jaemyung_Lee", "name": "President Lee Jae-myung"},
    ],
    "ROK Ministers & Ministries": [
        {"handle": "FMChoHyun", "name": "FM Cho Hyun (Foreign Affairs)"},
        {"handle": "MinisterofMOTIR", "name": "Minister, Trade/Industry (MOTIR)"},
        {"handle": "ROK_MND", "name": "Ministry of National Defense"},
        {"handle": "MNDSpokesperson", "name": "MND Spokesperson"},
        {"handle": "msitminister", "name": "Minister, Science & ICT (MSIT)"},
        {"handle": "mof_minister", "name": "MOF Minister"},
        {"handle": "2VMKimJina", "name": "2nd Vice Minister Kim Jina"},
        {"handle": "KOREA", "name": "Korea.net (ROK Government)"},
        {"handle": "han_seongsook", "name": "Han Seong-sook"},
        {"handle": "AGBhope", "name": "@AGBhope"},
        {"handle": "coreacdy", "name": "@coreacdy"},
    ],
    "US Officials (Korea)": [
        {"handle": "USAmbROK", "name": "US Ambassador to ROK"},
        {"handle": "USEmbassySeoul", "name": "US Embassy Seoul"},
        {"handle": "USForcesKorea", "name": "US Forces Korea"},
        {"handle": "CDRUNCCFCUSFK", "name": "Commander UNC/CFC/USFK"},
    ],
    # Optional DPRK-watcher lane (recommended earlier) — add if wanted:
    # "DPRK Watchers": [
    #     {"handle": "nknewsorg", "name": "NK News"},
    #     {"handle": "38NorthNK", "name": "38 North"},
    # ],
}


def _parse_twitter_date(s: str):
    if not s:
        return None
    for fmt in ("%a %b %d %H:%M:%S %z %Y", "%Y-%m-%dT%H:%M:%S.%fZ",
                "%Y-%m-%dT%H:%M:%SZ", "%Y-%m-%dT%H:%M:%S%z"):
        try:
            dt = datetime.strptime(s, fmt)
            return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
        except (ValueError, TypeError):
            continue
    return None


def _extract_tweets(data):
    """Pull the tweet list out of the timeline response, tolerating shapes."""
    if isinstance(data, dict):
        d = data.get("data")
        if isinstance(d, dict) and isinstance(d.get("tweets"), list):
            return d["tweets"]
        if isinstance(data.get("tweets"), list):
            return data["tweets"]
        if isinstance(d, list):
            return d
    if isinstance(data, list):
        return data
    return []


def _fetch_user_tweets(handle: str, endpoint: str, key: str, hours: int, max_items: int):
    try:
        r = requests.get(endpoint, params={"userName": handle},
                         headers={"X-API-Key": key}, timeout=10, allow_redirects=False)
        if r.status_code != 200:
            return []
        tweets = _extract_tweets(r.json())
    except Exception:
        return []
    cutoff = datetime.now(timezone.utc) - timedelta(hours=hours)
    out = []
    for t in tweets:
        if not isinstance(t, dict):
            continue
        text = (t.get("text") or t.get("full_text") or "").strip()
        if not text:
            continue
        created = t.get("createdAt") or t.get("created_at") or ""
        dt = _parse_twitter_date(created)
        if dt and dt < cutoff:
            continue
        tid = str(t.get("id") or t.get("id_str") or "").strip()
        url = t.get("url") or t.get("twitterUrl") or (
            f"https://x.com/{handle}/status/{tid}" if tid else f"https://x.com/{handle}")
        out.append({"text": text[:500], "url": url, "created_at": created})
        if len(out) >= max_items:
            break
    return out


def collect_x_signals(hours: int = 24, max_per_account: int = 3) -> list:
    """Fetch recent posts from the allowlist. Returns a list of signal dicts
    {handle, name, category, verify, text, url, created_at}. Never raises."""
    endpoint, key = _timeline_config()
    if not key:
        print("  🐦  X scraper: no matching provider and key — skipping")
        return []
    accounts = [(cat, a) for cat, lst in X_ACCOUNTS.items() for a in lst
                if (a.get("handle") or "").strip()]
    if not accounts:
        print("  🐦  X scraper: allowlist empty — skipping")
        return []
    signals = []
    unverified = 0
    try:
        with ThreadPoolExecutor(max_workers=8) as ex:
            futs = {ex.submit(_fetch_user_tweets, a["handle"], endpoint, key, hours, max_per_account): (cat, a)
                    for cat, a in accounts}
            for fut in as_completed(futs):
                cat, a = futs[fut]
                try:
                    tweets = fut.result()
                except Exception:
                    tweets = []
                for tw in tweets:
                    signals.append({"handle": a["handle"], "name": a["name"],
                                    "category": cat, "verify": bool(a.get("verify")), **tw})
                    if a.get("verify"):
                        unverified += 1
    except Exception as e:
        print(f"  🐦  X scraper: failed ({e}) — continuing without signals")
        return []
    note = f" ({unverified} from unverified handles — confirm them)" if unverified else ""
    print(f"  🐦  X scraper: {len(signals)} signals from {len(accounts)} accounts{note}")
    return signals


if __name__ == "__main__":
    import json
    print(json.dumps(collect_x_signals(), ensure_ascii=False, indent=2))
