# What Did You Do Yesterday? — Top Trumps

A card game built from the podcast's episode transcripts. Live at
https://wdydy-top-trumps.netlify.app/

## Two repos — read this first

- `raelmiller/podcast-top-trumps` (this repo, `main`) — **what Netlify builds.**
  A push here deploys the site.
- `raelmiller/exec-search` (branch `claude/podcast-top-trumps-game-26xt7v`) — the
  development copy. Pushing there does **not** touch the website.

Changes to the deck or the game must land in **both**, or they diverge. A deploy
run from a stale checkout has already silently reverted fixes once;
`exec-search/deploy.bat` now refuses to run when the branch is behind.

## Reviewing card corrections

Players submit corrections with the `⚑` on any card. The flow:

1. Submissions go to Firebase. **Claude Code sessions cannot reach Firebase**
   (the egress proxy blocks it), so they are collected on a GitHub runner.
2. Run the `collect-feedback` workflow — scheduled daily at 07:23 UTC, or
   trigger it directly. It appends new items to `data/feedback.json`.
3. Read `data/feedback.json` and review each `status: "pending"` item against
   the rubric below. Propose a score with reasoning; **compare against similar
   cards already in the deck**, not just the band, since consistency between
   cards is what the rubric is protecting.
4. The owner accepts, adjusts or rejects. Nothing on a card changes without that.
5. Apply accepted changes to `data/cards.json`, set the item's `status` to
   `accepted`, `adjusted` or `no_change` with a short `decision` note, and push
   to both repos.

Each submission carries a `current` snapshot of what the submitter was looking
at. If it disagrees with the card today, they were on a stale page — say so
rather than acting on it.

## The exotic food rubric

The authoritative version is the `exoticScore` section of the extraction prompt
in `scripts/build_cards.py`. Keep that and any review in step. In short: rarity
judged from a mainstream **British** perspective, weighted by how high-end the
venue is, on a curve centred near 42.

| Band | What belongs there |
|------|--------------------|
| 1–25 | Plain food and drink — tea, toast, a slushy, a biscuit, a croissant, a juice |
| 26–41 | Simple everyday meals and chains — pasta bake, Pret, KFC, full English |
| 42–58 | World food naturalised in Britain — tikka masala 52, Thai green curry, kebab |
| 59–73 | Independent restaurant cooking, or ambitious cooking at home |
| 74–86 | Specialist ingredients or real skill; upmarket dining |
| 87–96 | Rare ingredients and/or near-Michelin venues |
| 97–100 | Once-in-a-lifetime |

A **typical** episode scores around 50: a takeaway curry is an ordinary day, not a
low one. The deck was recalibrated in Dec 2026 — every card moved through one
monotonic lift that preserved the existing order and put the median on 50.

Cooking at home is **not** a penalty: judge the dish on its scarcity,
ingredients and effort. The restaurant distinction only separates basic meals.

Reheated or second-day food scores lower than the same dish eaten fresh — no
effort, no freshness. This applies however the guest phrases it: "leftovers",
"last night's takeaway", "the rest of the curry", reheated, warmed up, day-old,
cold pizza for breakfast.

Score the dish as if fresh, then take roughly a third off. Rarity still counts,
so do not flatten everything into one low band: Pizza Hut leftovers 25 against
~36 fresh, leftover beef and black bean 31 against 52, leftover Georgian
khachapuri 52 against ~68, because the cuisine is rare either way. Note it in
`exoticFood` so the score explains itself.

## Updating episodes

`scripts/build_cards.py` scrapes the site and extracts stats with Claude.

- `--incremental` — only episodes not already in the deck
- `--episodes 322,338` — rebuild named cards
- `--photos-only` — refresh guest photos; needs no API key

The `update-cards` workflow runs this weekly and pushes.

**Do not re-scrape a hand-corrected card.** Ross Noble (447), Huge Davies (358)
and Christopher Macarthur-Boyd (494) were corrected from the episodes
themselves after the extractor returned a beer, a side dish and a video game.
`--incremental` leaves them alone; naming them in `--episodes` does not.

## Tests

`node test/cards.test.mjs` covers dealing, card conservation over full games,
and the deck-fingerprint guard that stops two players holding the same card
when their decks differ. The `update-cards` workflow runs it before pushing.
