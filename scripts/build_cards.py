#!/usr/bin/env python3
"""
Scrape episode transcripts from everythingisshowbiz.com, extract game stats
using Claude, write data/cards.json for the Top Trumps game.

Requirements:
    py -m pip install requests beautifulsoup4 anthropic

Usage:
    set ANTHROPIC_API_KEY=sk-ant-...
    py scripts/build_cards.py --limit 5
    py scripts/build_cards.py --incremental
"""

import argparse
import json
import os
import re
import sys
import time
from pathlib import Path

try:
    import requests
    from bs4 import BeautifulSoup
    import anthropic
except ImportError:
    sys.exit("Run: py -m pip install requests beautifulsoup4 anthropic")

BASE_URL = "https://everythingisshowbiz.com"
OUT_PATH = Path(__file__).parent.parent / "data" / "cards.json"

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                  "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
}

MONTHS = r"(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)"

# Wikimedia's API policy asks clients to identify themselves; generic browser
# user-agents get rate-limited far more aggressively.
WIKI_HEADERS = {
    "User-Agent": "wdydy-top-trumps/1.0 (podcast card game; "
                  "https://github.com/raelmiller/podcast-top-trumps)",
    "Accept": "application/json",
}

EXTRACT_PROMPT = """You are reading the full transcript from "What Did You Do Yesterday?" — a podcast
where a guest describes everything they did the previous day.

Extract these statistics from the transcript. For each field:
- wakeTime: the time they woke up, as decimal hours since midnight (e.g. 7.5 = 7:30am)
- exoticFood: the single most unusual, exotic, or interesting food or drink item they consumed.
  Prefer restaurant dishes, unusual cuisines, or anything memorable over everyday items.
  It MUST be something THIS guest actually ate or drank during the day they are describing.
  Do NOT use: food the hosts mention, food a previous guest ate, running jokes or callbacks
  to earlier episodes, food the guest only talked about, wished for, cooked for someone else,
  or named hypothetically. If the transcript's most memorable food fails that test, fall back
  to the most interesting thing the guest genuinely consumed.
  Use null only if absolutely no food or drink is mentioned.
- exoticScore: how exotic that food is, 1-100, judged from a mainstream BRITISH perspective.
  Weigh two things together: (a) how rare or specialised the ingredients and preparation are
  to a British eater, and (b) how expensive/high-end the place serving it is. A humble dish at
  a very good restaurant scores up; a fancy-sounding cuisine from a high-street takeaway does not.

    1-25   Plain food and drink, nothing done to it beyond heating: tea, coffee, a slushy,
           Bacardi and Coke, toast, cereal, a biscuit or chocolate bar, a croissant, a juice,
           chippy chips. A drink or a single item of confectionery belongs here however
           it is described.
    26-41  Simple everyday meals, wherever they were made: tuna pasta bake, a sandwich,
           chain grab-and-go (Pret / Leon / Greggs / KFC / Nando's), full English, meal-kit box
    42-58  Familiar world food naturalised in Britain, or competent everyday cooking:
           chicken tikka masala = 52, Thai green curry, sweet and sour chicken balls,
           doner kebab, burrito, supermarket sushi, chain pizzeria, a roast, pasta alla vodka.
           Cuisine does NOT score highly merely for being foreign — if a British town of
           20,000 people has a place selling it, it starts in this band.
    59-73  Proper independent restaurant cooking, or ambitious cooking at home: regional
           Italian, shakshuka, crispy duck done properly, a curry built from whole spices,
           a plate with several separately-cooked components
    74-86  Specialist ingredients or genuine skill, or notably upmarket dining: hand-pulled
           Sichuan noodle soup, mala broth, Cantabrian anchovies, finger lime, offal,
           paratha laminated from scratch, a stew carrying a dozen ingredients,
           ceremonial cacao, modern small plates
    87-96  Rare ingredients and/or restaurants approaching Michelin standard:
           spider crab omelette at Mountain = 94, salted cod at Rovi = 91, a tasting menu = 89
    97-100 Once-in-a-lifetime: fugu, ortolan, ant eggs, a three-star tasting menu

  A TYPICAL episode scores around 50 — a takeaway curry is an ordinary day, not a low one.
  Aim for a spread centred on 50, with a real tail in both directions. Reserve the teens and
  twenties for food that is genuinely plain, and use the 80s and 90s when the food earns it.

  Cooking at home is NOT a penalty. Judge a home-cooked meal on the dish itself — its
  scarcity, its ingredients and how much work it takes. An exotic dish cooked at home ranks
  as highly as the same dish in a restaurant: paratha laminated from scratch, a stew carrying
  a dozen ingredients, or a plate with three separately-cooked components belongs in the 50s
  or 60s even though nobody paid a bill. The restaurant distinction only decides where BASIC
  dishes land — a plain meal is worth more cooked to order in a good kitchen than reheated at
  home. Venue cost raises a score; it is never a precondition for a high one.

  Reheated or second-day food scores LOWER than the same dish eaten fresh — no effort, no
  freshness. Treat it as leftovers however the guest phrases it: "leftovers", "last night's
  takeaway", "the rest of the curry", "what was left of the Chinese", reheated, warmed up,
  day-old, straight from the fridge, cold pizza for breakfast.

  Score the dish as you would fresh, then take roughly a third off. Do NOT flatten everything
  into one low band: rarity still counts, so leftovers of something genuinely unusual outrank
  a reheated chain meal. Pizza Hut leftovers = 25 against ~36 fresh; last night's takeaway
  beef and black bean = 31 against 52 fresh; leftover Georgian khachapuri = 52 against ~68
  fresh, because the cuisine is rare whether or not it was reheated.

  Note it in exoticFood — "(takeaway leftovers)", "(last night's)" — so the score explains
  itself on the card.

  Use the WHOLE range and commit to the extremes. If it is a British staple, give it a
  single-digit or teens score — do not hedge toward the middle.
  Integer. Use null if no food mentioned.
- transportList: comma-separated list of the DISTINCT transport types used, e.g. "car, tube, walking".
  Null only if they did not travel at all.
- transportModes: how many types are in transportList. These two MUST agree: if transportList names
  three things, transportModes is 3. Do not count a mode you cannot name in the list.
  Only return 0 if they explicitly say they didn't leave the house.
- bedTime: the time they went to sleep, as decimal hours since midnight. Use >24 for after midnight (e.g. 25.5 = 1:30am).
- coffees: total coffees AND teas drunk. Integer. Only return 0 if they explicitly say they had none.

Use null only if the information is genuinely absent from the transcript.

Return ONLY valid JSON, no markdown, no explanation:
{
  "wakeTime": <number or null>,
  "exoticFood": <string or null>,
  "exoticScore": <integer 1-100 or null>,
  "transportModes": <integer or null>,
  "transportList": <string or null>,
  "bedTime": <number or null>,
  "coffees": <integer or null>
}

Transcript:
"""

DEFAULTS = {"wakeTime": 7.5, "exoticFood": "home cooking", "exoticScore": 47, "transportModes": 2, "transportList": None, "bedTime": 23.0, "coffees": 2}


_EPISODE_KEYS = ("episodes", "data", "items", "results", "list", "all")


def _balanced_slice(text, start):
    """The complete JSON value beginning at text[start] ('[' or '{'), or None.

    Tracks string state, so a bracket inside an episode title cannot throw the
    depth count off.
    """
    open_ch = text[start]
    close_ch = ']' if open_ch == '[' else '}'
    depth, in_str, esc = 0, False, False
    for i in range(start, len(text)):
        ch = text[i]
        if in_str:
            if esc:
                esc = False
            elif ch == '\\':
                esc = True
            elif ch == '"':
                in_str = False
            continue
        if ch == '"':
            in_str = True
        elif ch == open_ch:
            depth += 1
        elif ch == close_ch:
            depth -= 1
            if depth == 0:
                return text[start:i + 1]
    return None


def _coerce_episode_list(value):
    """Find the list of episode objects, whether it's bare or wrapped."""
    if isinstance(value, list):
        return value if value and all(isinstance(v, dict) for v in value) else None
    if isinstance(value, dict):
        for key in _EPISODE_KEYS:
            got = _coerce_episode_list(value.get(key))
            if got:
                return got
        for v in value.values():  # any nested list of objects carrying an id
            if (isinstance(v, list) and v and all(isinstance(x, dict) for x in v)
                    and "id" in v[0]):
                return v
    return None


def extract_json_array(text, var_name):
    """Pull the episode array out of inline JS.

    The site declares it in ways that have changed over time, so match on the
    bare name and accept whatever punctuation precedes the value — an
    assignment, a const, or a JSON key — and a wrapper object around the list.
    """
    short = var_name.split(".")[-1]
    for m in re.finditer(re.escape(short), text):
        j = m.end()
        while j < len(text) and text[j] in " \t\r\n=:\"'":
            j += 1
        if j >= len(text) or text[j] not in "[{":
            continue
        raw = _balanced_slice(text, j)
        if not raw:
            continue
        try:
            got = _coerce_episode_list(json.loads(raw))
        except json.JSONDecodeError:
            continue
        if got:
            return got
    return None


def _describe_listing_response(page, url, resp):
    """Say why a listing page yielded nothing, so a silent zero is diagnosable."""
    body = resp.text or ""
    title = ""
    try:
        t = BeautifulSoup(body, "html.parser").find("title")
        title = t.get_text(strip=True) if t else ""
    except Exception:
        pass
    print(f"  !! page {page} parsed to 0 episodes")
    print(f"     url    : {url}")
    print(f"     status : {resp.status_code}  bytes: {len(body)}")
    print(f"     title  : {title!r}")
    print(f"     markers: serverEpisodeData={'serverEpisodeData' in body} "
          f"'episode='={'episode=' in body} segment-item={'segment-item' in body}")
    # Only a small or non-200 body is plausibly a challenge page; these words
    # also appear harmlessly in the scripts of a perfectly healthy page.
    if resp.status_code != 200 or len(body) < 5000:
        low = body.lower()
        for sign in ("captcha", "cloudflare", "just a moment", "access denied",
                     "forbidden", "enable javascript", "rate limit"):
            if sign in low:
                print(f"     NOTE   : response mentions {sign!r} — may be a block page")
    # The data is there but unparsed: show how it is declared.
    hit = body.find("serverEpisodeData")
    if hit != -1:
        print("     NOTE   : the data IS present but could not be parsed. Context:")
        print(f"     {body[hit:hit + 240]!r}")
    else:
        print(f"     opening: {body[:300].strip()!r}")


def fetch_episode_list(session, page=1):
    url = f"{BASE_URL}/?view=episodes&sort=relevance&page={page}"
    resp = session.get(url, headers=HEADERS, timeout=30)
    resp.raise_for_status()

    data = extract_json_array(resp.text, "window.serverEpisodeData")
    if data:
        return data

    soup = BeautifulSoup(resp.text, "html.parser")
    episodes = []
    seen = set()
    for a in soup.find_all("a", href=re.compile(r"episode=\d+")):
        ep_id = int(re.search(r"episode=(\d+)", a["href"]).group(1))
        if ep_id in seen:
            continue
        seen.add(ep_id)
        text = a.get_text(" ", strip=True)
        episodes.append({"id": ep_id, "title": text, "episode_type": "interview"})

    if not episodes:
        _describe_listing_response(page, url, resp)
    return episodes


# A leading episode marker: "EP12:", "S6 EP5:", "Series 6 - Episode 5:"
_EP_PREFIX = re.compile(
    r'^\s*(?:S(?:eries|eason)?\s*\d+\s*[,·\-–]?\s*)?'
    r'E(?:P|pisode)?\s*\d+\s*[:\-–]\s*', re.IGNORECASE)
# A trailing publication date, with or without a weekday
_EP_DATE = re.compile(
    rf'\s*[,·\-–]?\s*(?:(?:Mon|Tue|Wed|Thu|Fri|Sat|Sun)\w*,?\s*)?'
    rf'{MONTHS}\w*\s+\d{{1,2}}(?:,?\s*\d{{4}})?\s*$', re.IGNORECASE)


# Page titles carry the site name; listing titles do not.
_SITE_SUFFIX = re.compile(
    r'\s*[|\u2013\u2014-]\s*(?:Everything Is Showbiz|What Did You Do Yesterday\??)\s*$',
    re.IGNORECASE)


def probe_new_episodes(session, known_ids, span=12, stop_after=6):
    """Look just past the highest id we hold, for episodes the listing omits.

    The listing returns about 50 episodes sorted by relevance, so a brand new
    one need not appear in it — but its page is reachable by id, which is how
    an episode gets found even when the listing does not mention it.
    """
    if not known_ids:
        return []
    start = max(known_ids)
    print(f"Probing ids {start + 1}-{start + span} for episodes the listing omits...")
    found, misses = [], 0
    for ep_id in range(start + 1, start + 1 + span):
        if ep_id in known_ids:
            continue
        try:
            transcript, _photo, title = fetch_episode_page(session, ep_id)
        except Exception as e:
            print(f"  ep {ep_id}: {type(e).__name__}")
            misses += 1
            if misses >= stop_after:
                break
            continue
        if len(transcript) < 5000:
            # Tell the two cases apart. An id with no episode behind it serves
            # the archive listing page; a real episode whose transcript is not
            # up yet serves its own page. Both still count as a miss, because
            # ids are not contiguous and a later one can be real.
            if "episode archive" in title.lower():
                print(f"  ep {ep_id}: no episode at this id")
            elif title:
                print(f"  ep {ep_id}: {title!r} — transcript not usable yet "
                      f"({len(transcript)} chars)")
            misses += 1
            if misses >= stop_after:
                print(f"  stopping after {stop_after} ids with no usable transcript")
                break
            continue
        misses = 0
        entry = {"id": ep_id, "title": title or f"Episode {ep_id}",
                 "episode_type": "interview"}
        # The listing's entries are filtered before the probe runs, so a probed
        # one has to be checked here or a midweek show becomes a guest card.
        if should_skip(entry):
            print(f"  ep {ep_id}: not a guest episode — {title!r}")
            time.sleep(1)
            continue
        print(f"  ep {ep_id}: found — {title!r} ({len(transcript)} chars)")
        found.append(entry)
        time.sleep(1)
    if not found:
        print("  nothing new past the listing")
    return found


def extract_guest(title):
    """The guest's name alone, with episode numbering and dates stripped.

    The site's titles have changed shape — they now carry a season prefix and
    no trailing date ("S6 EP3: Paul Foot") — so strip each part independently
    rather than requiring one fixed layout. Anything already clean is returned
    unchanged.
    """
    t = (title or "").strip()
    t = _SITE_SUFFIX.sub("", t)
    t = _EP_PREFIX.sub("", t)
    t = _EP_DATE.sub("", t)
    t = t.strip(" \t-–—:,·")
    return t or (title or "").strip()


def _norm(s: str) -> str:
    return re.sub(r"[^a-z]", "", s.lower())


def _wiki_get(session, params, attempts=5):
    """Wikipedia rate-limits hard and sometimes returns an error page; back off and retry."""
    last = None
    for i in range(attempts):
        try:
            r = session.get(
                "https://en.wikipedia.org/w/api.php",
                params={**params, "format": "json"},
                headers=WIKI_HEADERS,
                timeout=20,
            )
            if r.status_code == 429:
                # Honour Retry-After when offered, otherwise back off exponentially.
                wait = float(r.headers.get("Retry-After") or 0) or min(60, 4 * 2 ** i)
                print(f"       rate-limited, waiting {wait:.0f}s")
                time.sleep(wait)
                last = requests.HTTPError("429 Too Many Requests")
                continue
            r.raise_for_status()
            return r.json()
        except Exception as e:
            last = e
            time.sleep(2 * (i + 1))
    raise last


def _title_matches(title: str, name: str) -> bool:
    """Guard against the search returning a different person with a shared first name."""
    t, parts = _norm(title), [p for p in name.split() if len(p) > 1]
    if not parts:
        return False
    surname = _norm(parts[-1])
    # Surname must appear, plus one more name part, so "Roger O'Sullivan"
    # never matches "Roger Eatwell".
    return bool(surname) and surname in t and any(_norm(p) in t for p in parts[:-1])


# Guests are entertainers, broadcasters and writers. Plenty share a name with a
# more famous politician — Charlie Baker and Ian Smith both do — so the article's
# own description decides which one we take.
DESC_GOOD = ("comedian", "comic", "actor", "actress", "presenter", "broadcaster",
             "podcast", "writer", "author", "musician", "singer", "screenwriter",
             "performer", "host", "television", "radio", "journalist", "footballer",
             "classicist", "director", "producer", "entertainer")
DESC_BAD = ("politician", "governor", "senator", "congressman", "prime minister",
            "statesman", "military", "general", "admiral", "monarch", "bishop",
            "dictator", "diplomat", "economist", "murderer", "criminal")


def _score_page(title: str, desc: str) -> int:
    d = f"{title} {desc}".lower()
    score = 0
    if any(w in d for w in DESC_GOOD):
        score += 4
    if any(w in d for w in DESC_BAD):
        score -= 6
    if "(comedian)" in title.lower() or "(comics)" in title.lower():
        score += 2
    return score


def _best_candidate(session, name, ranked):
    """Score the candidate articles and return the strongest (score, src, title, desc)."""
    data = _wiki_get(session, {
        "action": "query", "titles": "|".join(ranked[:10]),
        "prop": "pageimages|pageterms", "pithumbsize": 400, "redirects": 1,
    })
    best = None
    for page in data.get("query", {}).get("pages", {}).values():
        title = page.get("title", "")
        desc = " ".join(page.get("terms", {}).get("description", []))
        src = page.get("thumbnail", {}).get("source")
        if not src:
            continue
        score = _score_page(title, desc)
        rank = ranked.index(title) if title in ranked else 99
        if best is None or (score, -rank) > (best[0], -best[1]):
            best = (score, rank, src, title, desc)
    return best


def _search_titles(session, name, query):
    data = _wiki_get(session, {
        "action": "query", "list": "search",
        "srsearch": query, "srlimit": 5, "srnamespace": 0,
    })
    return [r["title"] for r in data.get("query", {}).get("search", [])
            if _title_matches(r["title"], name)]


def fetch_wikipedia_photo(name: str, session):
    """Return (url, note, status) where status is 'found', 'none' or 'error'.

    'error' means the lookup could not complete (rate limit, network) — the
    caller must leave any existing photo alone and try again later.
    """
    try:
        ranked = _search_titles(session, name, name)
        best = _best_candidate(session, name, ranked) if ranked else None

        # Only pay for the second search when the first found nothing convincing:
        # a clear performer match makes it redundant, which matters under rate limits.
        if best is None or best[0] < 4:
            extra = [t for t in _search_titles(session, name, f"{name} comedian")
                     if t not in ranked]
            if extra:
                ranked = ranked + extra
                alt = _best_candidate(session, name, ranked)
                if alt and (best is None or alt[0] > best[0]):
                    best = alt

        if not ranked:
            return None, "no matching Wikipedia article", "none"
        if best is None:
            return None, f"no image on: {', '.join(ranked[:3])}", "none"
        score, _, src, title, desc = best
        if score < 0:
            return None, f"rejected '{title}' ({desc or 'no description'}) — wrong person", "none"
        return src, f"wikipedia: {title}" + (f" ({desc})" if desc else ""), "found"
    except Exception as e:
        return None, f"lookup failed: {type(e).__name__}: {e}", "error"


def _page_title(soup):
    og = soup.find("meta", property="og:title")
    if og and og.get("content"):
        return og["content"].strip()
    t = soup.find("title")
    return t.get_text(strip=True) if t else ""


def fetch_episode_page(session, episode_id):
    url = f"{BASE_URL}/?view=episodes&episode={episode_id}"
    resp = session.get(url, headers=HEADERS, timeout=30)
    resp.raise_for_status()
    soup = BeautifulSoup(resp.text, "html.parser")

    segments = []
    for item in soup.find_all("div", class_="segment-item"):
        text_div = item.find("div", class_=lambda c: c and "text-sm" in c and "text-gray-700" in c)
        if text_div:
            segments.append(text_div.get_text(" ", strip=True))

    if not segments:
        for div in soup.find_all("div", class_=lambda c: c and "text-sm" in c and "text-gray-700" in c):
            text = div.get_text(" ", strip=True)
            if len(text) > 20:
                segments.append(text)

    transcript = " ".join(segments)

    photo = None
    og = soup.find("meta", property="og:image")
    if og:
        photo = og.get("content")

    return transcript, photo, _page_title(soup)


def extract_stats(transcript: str, client: anthropic.Anthropic) -> dict:
    msg = client.messages.create(
        model="claude-haiku-4-5-20251001",
        max_tokens=300,
        messages=[{"role": "user", "content": EXTRACT_PROMPT + transcript}],
    )
    raw = msg.content[0].text.strip()
    raw = re.sub(r"^```(?:json)?\s*", "", raw)
    raw = re.sub(r"\s*```$", "", raw)
    if not raw:
        raise ValueError("Empty response from Claude")
    return json.loads(raw)


def should_skip(ep: dict) -> bool:
    title = ep.get("title", "").upper()
    ep_type = ep.get("episode_type", "")
    return (
        ep_type == "midweek_mayhem"
        or "WDWDY" in title
        or "BREAKING NEWS" in title
        or "CHRISTMAS" in title
    )


def refresh_photos(session, only_ids=None, force=False):
    """Re-run guest photo lookups over the existing deck. No transcripts, no Claude."""
    if not OUT_PATH.exists():
        sys.exit(f"No cards file at {OUT_PATH}")
    cards = json.loads(OUT_PATH.read_text(encoding="utf-8"))

    targets = [c for c in cards
               if (only_ids is None or c["episode"] in only_ids)
               and (force or not c.get("photo"))]
    print(f"{len(cards)} cards, {len(targets)} to look up\n")

    def save():
        OUT_PATH.write_text(json.dumps(cards, indent=2, ensure_ascii=False), encoding="utf-8")

    found = none = errors = 0
    errored = []
    for i, card in enumerate(targets, 1):
        guest = card["guest"]
        photo, note, status = fetch_wikipedia_photo(guest, session)
        if status == "found":
            card["photo"] = photo
            found += 1
            print(f"  OK   {guest} — {note}")
        elif status == "none":
            card["photo"] = None
            none += 1
            print(f"  --   {guest} — {note}")
        else:
            # Rate limit or network trouble: keep whatever the card already had.
            errors += 1
            errored.append(guest)
            print(f"  ERR  {guest} — {note}")
        if i % 10 == 0:
            save()  # so a long run that dies keeps its progress
        time.sleep(1.2)

    save()
    missing = [c["guest"] for c in cards if not c.get("photo")]
    print(f"\nFound {found}, no article {none}, errors {errors}. Wrote {OUT_PATH}")
    if errored:
        print(f"\nCould not check {len(errored)} (rate limit or network): {', '.join(errored)}")
        print("Their existing photos were left alone. Re-run the same command to retry just those.")
    print(f"\nCards without a photo ({len(missing)}): {', '.join(missing) if missing else 'none'}")
    print("Those show a letter placeholder in the game, which is intended.")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--limit", type=int, default=0, help="Max episodes to process (0 = all)")
    parser.add_argument("--incremental", action="store_true", help="Skip already-processed episodes")
    parser.add_argument("--pages", type=int, default=4, help="Listing pages to fetch (default 4)")
    parser.add_argument("--episodes", help="Only (re)process these episode ids, comma-separated")
    parser.add_argument("--photos-only", action="store_true",
                        help="Only refresh guest photos on existing cards (no scraping, no API key)")
    parser.add_argument("--force-photos", action="store_true",
                        help="With --photos-only, also re-check cards that already have a photo")
    args = parser.parse_args()

    only_ids = None
    if args.episodes:
        only_ids = {int(x) for x in args.episodes.split(",") if x.strip()}

    session = requests.Session()

    if args.photos_only:
        return refresh_photos(session, only_ids, args.force_photos)

    api_key = os.environ.get("ANTHROPIC_API_KEY")
    if not api_key:
        sys.exit("Set ANTHROPIC_API_KEY environment variable")

    client = anthropic.Anthropic(api_key=api_key)

    existing = {}
    if (args.incremental or only_ids) and OUT_PATH.exists():
        for card in json.loads(OUT_PATH.read_text(encoding="utf-8")):
            existing[card["episode"]] = card
        print(f"Loaded {len(existing)} existing cards")

    print("Fetching episode list...")
    all_episodes = []
    seen_ids = set()
    for page in range(1, args.pages + 1):
        print(f"  Page {page}...")
        eps = fetch_episode_list(session, page)
        fresh = [e for e in eps if e.get("id") not in seen_ids]
        seen_ids.update(e.get("id") for e in fresh)
        all_episodes.extend(fresh)
        # The listing paginates client-side: every page returns the same payload.
        # Once a page adds nothing new there is no point asking for more.
        if not fresh:
            print(f"  (page {page} added no new episodes — stopping)")
            break
        time.sleep(1)

    interview_eps = [e for e in all_episodes if not should_skip(e)]
    print(f"Found {len(all_episodes)} total, {len(interview_eps)} to consider")

    # An empty listing means the scrape failed, not that there is nothing new.
    # Stop before writing, so a broken listing can never quietly rewrite the
    # deck and report success.
    if not all_episodes:
        sys.exit(
            "\nERROR: the episode listing returned no episodes at all.\n"
            "The deck was NOT modified. The site's markup has changed, or it is\n"
            "refusing this client (see the diagnostics above). Nothing to do until\n"
            "that is fixed — re-running will not help."
        )

    # --episodes must work for any card, but the listing only carries the most
    # recent ~50, so an older episode is not in it. Its page is still reachable
    # by id, and the deck already knows the guest's name, so build the entry
    # from there rather than silently processing nothing.
    if only_ids:
        listed = {e["id"]: e for e in interview_eps}
        work, unknown = [], []
        for ep_id in sorted(only_ids):
            if ep_id in listed:
                work.append(listed[ep_id])
            elif ep_id in existing:
                work.append({"id": ep_id, "title": existing[ep_id]["guest"],
                             "episode_type": "interview"})
                print(f"  ep {ep_id} is not in the listing; using the name on its card")
            else:
                unknown.append(ep_id)
        if unknown:
            sys.exit(f"\nERROR: episode(s) {unknown} are in neither the listing nor the "
                     "deck.\nThe deck was NOT modified.")
        interview_eps = work

    # The listing is sorted by relevance and capped, so it can miss a new
    # episode entirely. Probe past the highest id we hold before giving up.
    if args.incremental and not only_ids:
        known = set(existing) | {e["id"] for e in interview_eps}
        interview_eps = interview_eps + probe_new_episodes(session, known)

    # Old cards stay in the list; a rebuilt card is appended after its predecessor
    # and wins the dedupe at write time, so a failed fetch leaves the old one intact.
    cards = list(existing.values())
    processed = 0
    failed = []  # episodes that had a transcript but whose stats could not be read

    for ep in interview_eps:
        ep_id = ep["id"]
        raw_title = ep.get("title", f"Episode {ep_id}")
        guest = extract_guest(raw_title)

        if args.incremental and not only_ids and ep_id in existing:
            continue

        if args.limit and processed >= args.limit:
            break

        print(f"Processing ep {ep_id}: {guest}")

        try:
            transcript, og_photo, _ = fetch_episode_page(session, ep_id)
        except Exception as e:
            print(f"  Failed to fetch page: {e}")
            time.sleep(2)
            continue

        if len(transcript) < 5000:
            print(f"  Skipping — too short ({len(transcript)} chars)")
            continue

        print(f"  Transcript: {len(transcript)} chars")

        # Deliberately no og:image fallback — every episode returns the same
        # podcast logo, so the card is better off with its initial placeholder.
        photo, note, _ = fetch_wikipedia_photo(guest, session)
        print(f"  Photo: {note}")

        try:
            stats = extract_stats(transcript, client)
        except Exception as e:
            msg = str(e)
            # A bad key fails identically for every episode, so stop rather than
            # grinding through the whole listing and reporting success.
            if "authentication_error" in msg or "401" in msg or "invalid x-api-key" in msg:
                sys.exit(
                    f"\nERROR: the Anthropic API rejected the key — {msg}\n"
                    "The deck was NOT modified. Replace the ANTHROPIC_API_KEY secret\n"
                    "(Settings -> Secrets and variables -> Actions) and run again."
                )
            print(f"  Stats extraction failed: {e}")
            failed.append((ep_id, guest, msg[:120]))
            time.sleep(2)
            continue

        card = {"id": ep_id, "episode": ep_id, "guest": guest, "photo": photo, **stats}
        for k, v in DEFAULTS.items():
            if card.get(k) is None:
                card[k] = v

        cards.append(card)
        print(f"  {stats}")
        processed += 1
        time.sleep(1.5)

    OUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    deduped = {c["episode"]: c for c in cards}  # later entries win
    cards = sorted(deduped.values(), key=lambda c: c["episode"])
    OUT_PATH.write_text(json.dumps(cards, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"\nWrote {len(cards)} cards to {OUT_PATH}")

    # Episodes whose transcript was read but whose stats were lost are a real
    # failure: the deck is written, but it is missing cards it should have.
    if only_ids and processed == 0:
        sys.exit(f"\nERROR: none of the requested episodes {sorted(only_ids)} were "
                 "rebuilt.\nSee the reasons above; the deck is unchanged.")

    if failed:
        print(f"\n{len(failed)} episode(s) had a transcript but no stats:")
        for ep_id, guest, why in failed:
            print(f"  ep {ep_id} {guest} — {why}")
        sys.exit("\nERROR: episodes were skipped. They are NOT in the deck.")


if __name__ == "__main__":
    main()
