# Contributing

Bug reports, ideas and code are all welcome. Anyone can open an issue or a pull request.

**The owner has the final say.** Only the owner can merge, and not every pull request will be accepted, even a good one.
For anything bigger than a small fix, open an issue first and say what you want to change and why. It can save you the work.

**Security problems never go in a public issue or pull request.** Report them privately: see [SECURITY.md](SECURITY.md).

## Sending a change

1. **Fork** this repository on GitHub (the **Fork** button, not **Use this template**) and clone your fork.
2. **Set it up** as in the [README](README.md#quick-start) and start the town once. The checks need the empty books that makes.
3. **Make a branch:** `git switch -c my-change`. Keep the change small: one fix or idea per pull request.
4. **Run the checks.** On Windows, use Git Bash: `scripts/run.sh check`. It should end with `CHECK OK`.
   GitHub also checks the code style. To run that yourself:
   `.venv/bin/python -m pip install ruff==0.17.8`, then `.venv/bin/python -m ruff check .`
5. **Commit only the files you changed**, by name: `git add fund/chatter.py`. Don't use `git add -A` or `git add .`:
   git does not ignore `data/` or your notes, so your books would go in too.
6. **Push** your branch and **open a pull request**. Say what changed and how you tested it.

The owner then reviews it, and may ask for changes, merge it or close it.

## Please keep to these

- Paper money only. Nothing that connects to a broker or places real orders.
- A change to a trading rule comes with its backtest, after costs, on data it was not tuned on.
- If you change a number in `fund/config.py`, change `RULES.md` too.
- Never include your own books (`data/`), notes, PINs or keys.
- Only add art you have the right to share under the MIT licence.
