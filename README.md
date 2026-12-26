# Opening Odds

[![tests](https://github.com/Wh-tjsxi/opening-odds/actions/workflows/tests.yml/badge.svg)](https://github.com/Wh-tjsxi/opening-odds/actions/workflows/tests.yml)
[![License: PolyForm Noncommercial](https://img.shields.io/badge/license-PolyForm%20Noncommercial-blue.svg)](LICENSE)
![Python 3.13](https://img.shields.io/badge/python-3.13-blue.svg)
![Status: experimental](https://img.shields.io/badge/status-experimental-orange.svg)

**Will readers stay past chapter 3? Ask books that already know the answer.**

Opening Odds is an AI analyst for Chinese web-novel openings. It reads your first three chapters, then real books
from the same genre whose results are known, both hits and flops. You get a probability, the books behind it, and
what to change.

**[See a real run](#a-real-run)** · **[How it's built](#for-engineers-how-its-built)** · **[Run it yourself](#run-it-yourself)**

## Motivation

A web novel is often judged on its opening chapters, and an author finds out only after publishing. Asking a
chatbot "is this good?" does not settle it. When we asked Claude to choose between one top hit and one flop from the
same platform, it chose the flop both times.

So this project swaps opinion for evidence:

- **Real outcomes.** Every reference book carries its real readership rank within its own site and genre.
- **Full chapters, not summaries.** A summary has already decided what mattered. The analyst reads the text.
- **Flops count as much as hits.** "Hits do this" means little until you check whether flops do it too.
- **A number that can be wrong.** A probability can be scored against what really happened. "Great hook!" can't.

## A real run

One published urban novel, with its result hidden from the analyst. Translated and shortened:

```text
Chance of reaching the top third of its genre: 21%

Against  Three chapters in, the premise has shown only titles, while everyone repeats the same shock.
Against  The hits it read follow one hero who quickly gains something. This book has no hero.
Fix      Open on the premise. Reveal the first real item in chapter 2.
Fix      Cut the long speech in chapter 3 by half.

Read 6 books in full: 3 hits, 3 flops. 5 turns, about $0.76 (now about $0.27).
```

**What really happened:** the book beat 57% of its genre, so it did not reach the top third. The call was right, but
one book proves nothing. In the [first 30-book test](#measured-so-far), the library did not help.

**Want to see whether it can be made to work? Star the repo to follow the results, whichever way they go.**

## For engineers: how it's built

```mermaid
flowchart LR
    S[Public book pages] -->|robots.txt, slow, daily| C[Collector<br/>Scrapy + Playwright]
    C --> D[(SQLite<br/>dated snapshots)]
    D --> P[Rank within<br/>site and genre]
    P --> L[(Private library<br/>chapters 1-3 + FTS5)]
    N[Your 3 chapters] --> A[Analyst agent<br/>Claude]
    A <-->|sample, find, compare, read| L
    A --> G{Rules in code}
    G -- not enough evidence --> A
    G -- pass --> V[Probability, evidence, fixes]
```

| Area | What is used | What it does here |
| --- | --- | --- |
| **LLM agent** | Claude Sonnet, JSON tool loop in plain Python | Chooses what to search and read, up to 8 turns. No agent framework |
| **Prompt caching** | One open conversation per book | Sends only what is new each turn. The same book went from $0.76 to $0.27 |
| **Agentic retrieval (RAG)** | SQLite FTS5, trigram index | Full-text search over Chinese without word segmentation. Returns up to the same number of hits and flops |
| **Guardrails** | Checks in code, not in the prompt | No early verdict until it has read at least 2 hits and 2 flops, where the genre has them (the last turn is the exception). It can't cite a book it hasn't read |
| **Data collection** | Scrapy, Playwright, Trafilatura, Protego | Persistent queue, dated snapshots, honest user agent, stops when a site refuses |
| **Scheduling** | One `tick` command, file locks, saved state | A new time slot and a new batch every day. A site that refuses gets 3 days off |
| **Evaluation** | NumPy, scikit-learn | AUC, Brier score, bootstrap intervals, logistic calibration, shuffled-label control |
| **Leakage control** | Hashed author split | 30% of authors are kept for the final exam. A book under test, and its author's other books, are hidden |
| **Testing** | GitHub Actions, local fake website | Runs offline, with invented text and scripted model answers |

**Three choices worth a look**

1. **The code enforces the evidence.** Models like to conclude early. If the analyst answers before reading both
   sides, the code sends it back with what is missing ([`analyst.py`](analyst.py)).
2. **A shuffled library is the control.** The same books with their results mixed up. If the analyst does just as well
   with those, the library isn't helping.
3. **Books are ranked, not scored.** Readership is compared only within one site and, where there are enough books,
   one genre. Raw counts from different platforms are never mixed.

## Measured so far

As of 25 December 2026: **1,334 books** with public figures from 6 platforms, and **445 books** with opening chapters
in the private library.

### The analyst: first test, 30 books

10 top-third books and 20 others, results hidden, same starting odds for both. AUC of 0.50 is a coin flip, 1.00 is
perfect.

| | AUC | 95% interval | Usage at API prices |
| --- | --- | --- | --- |
| Claude, no library | 0.69 | 0.47–0.89 | $1.60 |
| **Claude with the library** | **0.61** | 0.38–0.81 | $7.72 |
| No AI: length, dialogue share, sentence and paragraph length | 0.60 | 0.39–0.80 | none |

**The library did not help.** The gap between the first two is within the noise (-0.09, from -0.31 to +0.15), and none
of the three is reliably better than a coin flip on this many books. One book had no comparison books in its genre;
leaving it out changes nothing important. The next version has to beat "no library" before it goes further.

### Simpler methods: 30 easy pairs

Before building the analyst, we tested simpler methods on 30 pairs of first chapters. Each pair had one widely read
and one barely read book from the same site and genre. A coin flip gets 50%.

| Method | Picked the right book | 95% interval |
| --- | --- | --- |
| Two books side by side, plus notes on known books | **92%** | 82–100% |
| Two books side by side | 88% | 77–97% |
| "How many of 100 readers would go on?" | 73% | |
| No AI: length, dialogue share, sentence length | 67% | 50–83% |
| Rubric score, five qualities added up | 55% | |
| Yes/no checklists, two versions | 35% and 47% | |

**Read this with care.** These were easy pairs, with at least a 7.7x gap in readers. The notes' small lead is within
the noise. The table tests the simpler methods, **not the analyst**.

| Next | Passes when |
| --- | --- |
| A better way to use the library, tested on new practice books | It beats Claude without the library, then a shuffled library |
| Calibration, on at least 40 practice books | "30%" comes true about 30% of the time |
| Final exam, on authors never used before | AUC of 0.75 or more |

## Run it yourself

You need Python 3.13, `curl`, and [Claude Code](https://claude.com/claude-code) logged in. The analyst runs through
your own Claude account and uses its quota.

```sh
git clone https://github.com/Wh-tjsxi/opening-odds && cd opening-odds
sh collector/setup.sh                                  # separate environment and a browser
collector/.venv/bin/python tests/test_analyst.py       # offline, costs nothing
collector/.venv/bin/python tests/test_daily.py
collector/.venv/bin/python collector/test_collect.py
```

**No books come with this repo.** The analyst needs a library that you build yourself. Read each site's terms first:

```sh
P=collector/.venv/bin/python
$P crawl_more.py qimao list 60 https://www.qimao.com/paihang   # public figures
$P collector/collect.py import                                 # into the database
$P library.py get qimao 30                                     # openings, kept on your computer
$P library.py status

$P analyst.py file qimao 历史 ch1.txt ch2.txt ch3.txt           # your draft: site, genre, files
```

Genres need several hits and flops before a verdict means much. Code comments and program output are in Chinese.

## Data and permission

- **No chapter text, book data or manuscripts are in this repo.** `.gitignore` is an allowlist, so new files stay out
  unless someone names them.
- Opening chapters are stored only on the computer that runs it, and the passages the analyst reads are sent to
  Claude. Don't republish them.
- The collector says what it is, obeys robots.txt, waits between requests and stops when a site refuses.
- **Robots.txt is not permission.** Some platforms' terms restrict automated tools or copying.
  [`sites.toml`](collector/sites.toml) records what we found for each site. Check for yourself and switch off any site
  you may not use.

## Limits

- **Not validated.** In the first test the library did not help. Don't decide a book's future on this number.
- Openings are only part of success. Covers, titles, promotion and luck don't show in the text.
- "Success" here means public readership on that platform, not income.
- The library holds more hits than flops, so starting odds come from all ranked books instead.
- Factual claims in the advice, such as historical errors, are the model's own and need checking.
- The daily runner is for macOS.

## Contributing

The most useful help is a way to prove this wrong: a harder test, a leak we missed, or a simpler method that does
just as well. [Open an issue](https://github.com/Wh-tjsxi/opening-odds/issues).

**If you've ever wondered whether chapter 1 was good enough, star the repo so other authors can find it.**

## License

Source-available under the [PolyForm Noncommercial License 1.0.0](LICENSE): free for personal, research and
educational use. Commercial use needs a separate license: open an issue or contact
[@Wh-tjsxi](https://github.com/Wh-tjsxi).
