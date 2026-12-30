# Security

**Found a problem?** Please report it privately: on this repository's GitHub page, open **Security**, then **Report a vulnerability**.
Don't post it in a public issue.

**What to know when you run it**
- The town's web page listens on `127.0.0.1` only, so other computers can't reach it. Reading it needs no password: don't expose the
  port to the internet or your network.
- Picking the Degen's next plan needs a PIN. It is made on the first start and kept in `data/degen/pin.txt`, which git ignores.
  Don't share it.
- The AI reads web pages and headlines, and those can carry hidden instructions. `scripts/run.sh daily` and `weekly` run with nobody
  watching, so they may only use the fund's own scripts, read the web and write memos and notes; code, settings and rules are off
  limits. When you run a command yourself in Claude Code, read each permission question before you allow it.
- A district file in `town/districts/` is code. It can read everything on your town page and send it elsewhere. Only add files
  you have read.
- The kit needs no passwords, broker accounts or API keys. Don't put any in this folder.

**Before you try someone else's change (a pull request or a fork)**
- Running it means running their code on your computer. That includes `setup.cmd`, `scripts/run.sh check` and the self-tests.
  Opening the folder in Claude Code can be enough, because `.claude/settings.json` can start commands.
- Read the whole change on github.com first and let the automatic check run there. If you still want to run it, use a virtual
  machine or a throwaway computer.
- Look hardest at `.claude/`, `.github/`, `CLAUDE.md`, `scripts/`, `requirements.txt`, `town/districts/`, and any `.venv` or `.mcp.json`.
- Never check it out in the folder where your own town runs: scheduled jobs run whatever code is there.
