# Fund Town Starter Kit

[![check](https://github.com/5heepyyy-ctrl/fund-town-starter/actions/workflows/check.yml/badge.svg)](https://github.com/5heepyyy-ctrl/fund-town-starter/actions/workflows/check.yml)
[![Python 3.13](https://img.shields.io/badge/python-3.13-blue)](https://www.python.org/downloads/)
[![Licence: MIT](https://img.shields.io/badge/licence-MIT-green)](LICENSE)

A pixel-art town on your own computer, where a small paper-trading fund lives. Copy it, start it, make it yours.

**Paper money only.** Nothing here connects to a broker, and it is not investment advice.

![The town page: the first Degen moves into his alley](docs/town.png)

[Quick start](#quick-start) · [Running it](#running-it) · [What costs tokens](#free-or-uses-ai) · [Make it yours](#make-it-yours) ·
[Privacy](#privacy) · [Tested on](#tested-on) · [Contributing](#contributing) ·
**[What ended up happening](#what-ended-up-happening)** · **[What I learned](#what-i-learned)**

## What you get

- **A stock fund.** It starts with $10,000 of pretend money and trades S&P 500 stocks under the fixed rules in
  [RULES.md](RULES.md). It is always compared with simply holding SPY.
- **Its residents.** A Research Analyst, a Quant, a Devil's Advocate, a Risk Manager and Operations are AI agents run by
  Claude Code. They pitch, check and argue; the Chief Investment Officer (CIO) decides. The town replays their messages.
- **The Degen.** A crypto trader in his own alley with his own $1,000 of pretend money. He is a plain program, not an AI.
  If he misses his targets he goes to jail, and you help pick the next one.
  Expect him to lose: his starting plan is reckless on purpose and lost about 95% in its backtests.
- **The Crucible.** A test bench: a new strategy idea must pass a backtest, after costs, on data it has not seen.

## What you need

- [Python 3.13](https://www.python.org/downloads/) and [Git](https://git-scm.com/downloads)
- Optional: [Claude Code](https://code.claude.com/docs), only for the AI meetings
- About 1 GB of disk space

## Quick start

1. On GitHub, click **Use this template** and create your own repository. **Make it private** if you plan to keep your books in it.
2. Get it and install it. Replace the address with your own.

   **Windows** (PowerShell):
   ```powershell
   git clone https://github.com/YOUR-NAME/YOUR-TOWN.git my-town
   cd my-town
   scripts\windows\setup.cmd
   ```
   **Mac or Linux:**
   ```bash
   git clone https://github.com/YOUR-NAME/YOUR-TOWN.git my-town
   cd my-town
   python3.13 -m venv .venv
   .venv/bin/python -m pip install -r requirements.txt
   ```
3. Open `town.toml` and set your town's name, starting money and time zone.
4. Start the town:

   | Windows | Mac or Linux |
   |---|---|
   | `.venv\Scripts\python -m fund.start` | `.venv/bin/python -m fund.start` |

5. Open <http://127.0.0.1:8787/town>. The Degen's page is <http://127.0.0.1:8787/> and the jail is
   <http://127.0.0.1:8787/jail>. Leave this terminal open while you use the town; press Ctrl+C in it to stop.

The first start creates empty books in `data/` and lets the first Degen into the alley. Later starts leave both alone.

## Running it

The town is quiet until you run it. Use a second terminal for these, in the town's folder. On Windows
that must be **Git Bash** (it comes with Git): right-click the folder and choose **Open Git Bash here**.

| Command | What it does | When |
|---|---|---|
| `scripts/run.sh mech` | The daily run: fills orders, updates prices, checks stops, files reports, rebuilds the town | Once each weekday, after the US market closes |
| `scripts/run.sh degen` | One trading step for the Degen | Every hour, if you want him active |
| `scripts/run.sh scan` | Collects news, SEC filings, economic data and earnings dates | Included in `degen` every third hour |
| `scripts/run.sh check` | Health check and self-tests | Whenever something looks wrong |

Nothing is scheduled for you. To schedule it yourself, see `scripts/windows/jobs.py` (Windows) or
[scripts/schedule-example.txt](scripts/schedule-example.txt) (Mac and Linux). The first `mech` run downloads years of prices, so give it 15 minutes or more.

### Free, or uses AI

Everything in the table above is plain Python and uses **no AI**. These use Claude Code and **cost tokens** from your own
plan or API account. Open Claude Code in this folder and type one:

| Command | What happens |
|---|---|
| `/daily-run` | The whole thing in one go: daily update, meeting, decision, memo |
| `/morning-routine` | Before the US open: review the fund and hand out work |
| `/evening-routine` | After `mech`: holds a meeting only if one is needed |
| `/weekly-review`, `/quarterly-review` | How the fund is doing, and whether the strategy works |
| `/analyst` | Thinks up Degen ideas and sends them through the Crucible |

`scripts/run.sh daily` and `scripts/run.sh weekly` start `/daily-run` and `/weekly-review` from a terminal.

## Make it yours

| To change | Edit |
|---|---|
| Name, starting money, time zone | `town.toml`. Set the starting money before the first start: a running town keeps what it started with |
| The fund's rules | `RULES.md` **and** `fund/config.py`, together. A hook blocks the AI from editing `RULES.md` directly |
| How a resident thinks | `.claude/agents/` |
| What a meeting does | `.claude/commands/` and `CLAUDE.md` |
| What residents say in town | `fund/chatter.py` |
| The Degen's names, looks and lines | `fund/degen_persona.py` |
| Add a neighbouring district | `town/districts/`, see [town/README.md](town/README.md) |
| Who gets asked to review, and where bug reports go | `.github/`: your copy still names this project's owner, so put your own GitHub name there |

After a change, run `scripts/run.sh check`.

## Folder map

| Folder | Contents |
|---|---|
| `fund/` | The Python code and the web pages |
| `town/` | Extra districts and their art |
| `scripts/` | The runner and Windows helpers |
| `.claude/` | The AI residents and their routines |
| `data/` | Your books. Created on the first start |
| `memos/`, `stocks/`, `Reports/`, `Research/`, `Scanner/`, `People/`, `Meetings/`, `Degen/`, `Ops/` | Notes, created as the town runs. Plain Markdown; they also open well in Obsidian |

## Tested on

| Where | Status |
|---|---|
| Windows 11 | Tested by hand |
| Linux | Only by the [check workflow](.github/workflows/check.yml): code style, a first start and the self-tests |
| AI meetings (`/daily-run` and the rest, by hand or unattended), Mac, a real phone, the scheduled timer, `auto_push` | Not tested yet |

If you try one of the untested ones, please [open an issue](https://github.com/5heepyyy-ctrl/fund-town-starter/issues/new/choose)
and say how it went.

## Privacy

- **Your books are yours.** `data/` and the notes hold your trades and decisions. Keep them in a **private** repository.
  `auto_commit` and `auto_push` are off in `town.toml`; turn on `auto_push` only for a private one.
- The page listens on your own computer only (127.0.0.1). See [SECURITY.md](SECURITY.md).
- The kit sends no usage data anywhere. It does download public data, so these sites see your requests, including the
  tickers you look up: Yahoo Finance, Wikipedia, Google News, SEC (sec.gov), US Bureau of Labor Statistics,
  US Treasury, Cboe, Binance, Hyperliquid and alternative.me.
- To count tokens, `fund.tokens` reads Claude Code's own logs for this folder, on your computer. It saves only the counts.
- In AI runs, Claude reads files in this folder and may search the web.

## Disclaimer

This is a hobby and learning project. It trades paper money only and nothing in it is investment advice. Backtests and paper
results do not predict real ones. Market data belongs to its providers and is fetched for your personal use: check their terms
before you do anything else with it, such as publishing it. This project is not affiliated with Anthropic or any data provider.

## Contributing

Anyone can [report a bug or suggest an idea](https://github.com/5heepyyy-ctrl/fund-town-starter/issues/new/choose), or open a
pull request. The owner reviews everything and is the only one who merges. Start with [CONTRIBUTING.md](CONTRIBUTING.md).
Found a security problem? Report it privately: see [SECURITY.md](SECURITY.md).

## Art and licence

The pixel art was made with AI image tools. The kit is released under the [MIT licence](LICENSE).

## What ended up happening

This kit is the empty version of a real experiment. Two AI companies shared one town with $10,000 of pretend money each:
Claude Capital, run by Claude, and Switchyard Capital, run by OpenAI Codex. For seven weeks (8 November to 26 December 2026)
they researched stocks, argued in meetings, traded on paper and tried to improve themselves, while a neutral judge kept score.

| | Started with | Ended with | Closed stock trades |
|---|---|---|---|
| Claude Capital | $10,000 | $10,045.87 (+0.46%) | 5 |
| Switchyard Capital (Codex) | $10,000 | $10,000.00 (0.00%) | 0 |
| Just holding the S&P 500 (SPY), by Claude Capital's books | $10,000 | $10,100.01 (+1.00%) | |

- **Neither beat the market.** Claude Capital made a little and still trailed SPY by about half a point. Switchyard made
  no stock trades at all: its buy rules and its weekly schedule never lined up.
- **Most ideas failed, which was the point.** Claude Capital tested 93 strategy ideas against one fixed bar; 3 passed.
- **The judge didn't clear everything.** It flagged five Claude Capital orders as not saved in git before the market
  opened, and valued the fund slightly differently ($10,057.86).
- **It proves nothing about skill.** Seven weeks and five closed trades are far too few.

The kit has one company, not two, and starts with empty books. The original town's books and notes are not public.

## What I learned

- **AI is not there yet.** It can research, write code and keep the books, but seven weeks of it did not beat simply
  holding the index.
- **Instructions are a handbook, not a law.** Codex had a written rule to speak up when it had nothing to buy. The code that
  ran every day never checked that rule, so nothing happened for weeks. If a rule matters, put it in code that fails loudly.
- **Trust receipts, not explanations.** An AI will say "tested" and give a good reason for anything. An audit found about 35
  such claims with no saved output. Ask for the output.
- **More of the same doesn't help.** Adding another AI that does the same job mostly adds cost.
- **Prove it before you say no, too.** The AI also turned down ideas on a guess. One real check often settled it.
