"""A paper-trading fund and its town. PAPER MONEY ONLY.

The notes and data are UTF-8 (✅ → ·), but Python on Windows can still read and write files in an old local code page,
which would crash on them or garble them. The Windows runner turns UTF-8 mode on. If something starts Python without it,
the same command is re-run once in UTF-8 mode. On a Mac or Linux this does nothing.
"""

import locale as _locale
import os as _os
import sys as _sys

if not _sys.flags.utf8_mode and _locale.getpreferredencoding(False).replace("-", "").lower() != "utf8":
    _os.environ["PYTHONUTF8"] = "1"  # children (fund.brief, degen_web) inherit UTF-8 mode
    if _sys.argv and _sys.argv[0] not in ("", "-"):  # a module, script or -c: re-run it in UTF-8 mode
        import subprocess as _sp

        _sys.exit(_sp.call([_sys.executable, "-X", "utf8", *_sys.orig_argv[1:]]))
    print(
        "warning: Python isn't in UTF-8 mode; set PYTHONUTF8=1 (scripts/windows/setup.cmd does this)", file=_sys.stderr
    )
