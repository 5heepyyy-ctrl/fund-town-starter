"""PreToolUse hook: agents may read RULES.md but not change it. You edit it by hand.
Exit code 2 blocks the tool call and shows the message to Claude."""

import json
import re
import sys

# shortcut: matches the text of a command, so a script that hides the file name gets past; use file permissions if that matters
WRITES = re.compile(
    r">|\b(tee|mv|rm|cp|ln|dd|truncate|chmod|unlink|patch|del|erase|ren|move|copy|out-file|git\s+(checkout|restore|rm|mv)"
    r"|(sed|perl)\b[^|;&]*\s-\w*i|(set|add|clear)-content|(remove|move|copy|rename|set|new)-item)\b|open\(|write_",
    re.I,
)


def blocked(call: dict) -> bool:
    args = call["tool_input"]
    path = args.get("file_path") or args.get("notebook_path") or ""
    if re.search(r"(^|[/\\])rules\.md$", path, re.I):
        return True
    command = re.sub(r"\d?>\s*(/dev/null|\$null|&\d)", "", args.get("command") or "", flags=re.I)
    return bool(re.search(r"\brules\.md\b", command, re.I) and WRITES.search(command))


try:
    stop = blocked(json.loads(sys.stdin.buffer.read()))
except Exception as e:
    print(f"protect_rules.py could not read this tool call ({type(e).__name__}), so it was blocked.", file=sys.stderr)
    sys.exit(2)
if stop:
    print("RULES.md is changed by the user only. Put your proposal in the memo instead.", file=sys.stderr)
    sys.exit(2)
