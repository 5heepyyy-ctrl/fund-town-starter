"""Optional background jobs on Windows (Task Scheduler). PAPER MONEY ONLY. Nothing is installed unless you ask.

  .venv\\Scripts\\python scripts\\windows\\jobs.py show       what would be installed, and when; changes nothing
  .venv\\Scripts\\python scripts\\windows\\jobs.py install    install the three jobs (again: update them)
  .venv\\Scripts\\python scripts\\windows\\jobs.py remove     take them all out

The jobs run while you are signed in and the computer is awake; a missed one runs as soon as it can.
Moved the folder or changed time zone? Run install again. Only one copy of the town per computer can have jobs.
"""

import os
import shutil
import subprocess
import sys
from datetime import date, datetime, timedelta
from pathlib import Path
from xml.sax.saxutils import escape
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[2]
LOGS = ROOT / "logs"
PREFIX = "FundTownKit-"
DAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]


def mech_time(tz=None, today: date | None = None) -> tuple[list[str], str]:
    """Days and local time of the daily run: 16:30 in New York (the US market closes at 16:00).
    New York and this computer can change their clocks on different days, so take the latest local time of the year:
    then the run is after the close in summer and in winter. tz None = this computer's time zone."""
    today = today or date.today()
    late = []
    for i in range(366):
        d = datetime.combine(today + timedelta(days=i), datetime.min.time())
        ny = d.replace(hour=16, minute=30, tzinfo=ZoneInfo("America/New_York"))
        late.append(ny.astimezone(tz).replace(tzinfo=None) - d)
    shift = max(late)
    return [DAYS[(i + shift.days) % 7] for i in range(5)], f"{datetime.min + shift:%H:%M}"


def jobs(user: str) -> dict[str, tuple[str, str, str, str]]:
    """name -> (what it does, when in words, trigger XML, time limit)"""
    days, at = mech_time()
    start = f"<StartBoundary>{date.today()}T"
    week = "".join(f"<{d} />" for d in days)
    return {
        "Degen": (
            "the crypto Degen's hourly tick",
            "every hour at :03",
            f"<CalendarTrigger><Repetition><Interval>PT1H</Interval><Duration>P1D</Duration></Repetition>{start}00:03:00"
            "</StartBoundary><ScheduleByDay><DaysInterval>1</DaysInterval></ScheduleByDay></CalendarTrigger>",
            "PT50M",
        ),
        "Mech": (
            "the stock fund's daily run, after the US close",
            f"{at} on {', '.join(days)}",
            f"<CalendarTrigger>{start}{at}:00</StartBoundary><ScheduleByWeek><DaysOfWeek>{week}</DaysOfWeek>"
            "<WeeksInterval>1</WeeksInterval></ScheduleByWeek></CalendarTrigger>",
            "PT2H",
        ),
        "Web": (
            "the town page on http://127.0.0.1:8787 (this computer only)",
            "when you sign in, then always on",
            f"<LogonTrigger><UserId>{escape(user)}</UserId></LogonTrigger>",
            "PT0S",
        ),
    }


def task_xml(name: str, user: str) -> str:
    what, _, trigger, limit = jobs(user)[name]
    restart = "<RestartOnFailure><Interval>PT1M</Interval><Count>99</Count></RestartOnFailure>" if name == "Web" else ""
    return f"""<?xml version="1.0" encoding="UTF-16"?>
<Task version="1.2" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <RegistrationInfo><Description>Fund Town (paper money): {escape(what)}</Description></RegistrationInfo>
  <Triggers>{trigger}</Triggers>
  <Principals><Principal id="Author">
    <UserId>{escape(user)}</UserId><LogonType>InteractiveToken</LogonType><RunLevel>LeastPrivilege</RunLevel>
  </Principal></Principals>
  <Settings>
    <MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>
    <DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>
    <StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>
    <StartWhenAvailable>true</StartWhenAvailable>
    <ExecutionTimeLimit>{limit}</ExecutionTimeLimit>{restart}
  </Settings>
  <Actions Context="Author"><Exec>
    <Command>{escape(str(ROOT / ".venv" / "Scripts" / "pythonw.exe"))}</Command>
    <Arguments>-X utf8 "{escape(str(Path(__file__).resolve()))}" run {name}</Arguments>
    <WorkingDirectory>{escape(str(ROOT))}</WorkingDirectory>
  </Exec></Actions>
</Task>
"""


def find_bash() -> Path | None:
    """Git for Windows' bash.exe. Never System32\\bash.exe: that is WSL, a separate Linux without our Python."""
    git = shutil.which("git")  # ...\Git\cmd\git.exe or ...\Git\mingw64\bin\git.exe
    homes = list(Path(git).resolve().parents[1:3]) if git else []
    homes += [Path(os.environ[v]) / "Git" for v in ("ProgramFiles", "ProgramW6432") if v in os.environ]
    homes += [Path(os.environ["LOCALAPPDATA"]) / "Programs" / "Git"] if "LOCALAPPDATA" in os.environ else []
    return next((h / "bin" / "bash.exe" for h in homes if (h / "bin" / "bash.exe").exists()), None)


def show(user: str) -> None:
    for name, (what, when, _, _) in jobs(user).items():
        print(f"{PREFIX}{name:6} {what}\n{'':19}{when}")
    print("Times are this computer's local time.")


def install(user: str) -> int:
    if not (ROOT / ".venv" / "Scripts" / "pythonw.exe").exists():
        return print("Run scripts\\windows\\setup.cmd first: there is no Python environment yet.") or 1
    if not find_bash():
        return print("Git for Windows is missing: install it from https://git-scm.com/download/win") or 1
    LOGS.mkdir(exist_ok=True)
    for name in jobs(user):
        f = LOGS / f"task-{name}.xml"
        f.write_text(task_xml(name, user), encoding="utf-16")
        if subprocess.run(["schtasks", "/Create", "/TN", PREFIX + name, "/XML", str(f), "/F"]).returncode:
            return print(f"{PREFIX}{name} was NOT installed. To undo the others: jobs.py remove") or 1
    show(user)
    print("Installed. The page job starts the next time you sign in.")
    return 0


def remove(user: str) -> int:
    for name in jobs(user):
        print(f"{PREFIX}{name}:", flush=True)
        subprocess.run(["schtasks", "/End", "/TN", PREFIX + name], capture_output=True)
        subprocess.run(["schtasks", "/Delete", "/TN", PREFIX + name, "/F"])  # says so itself if it was not there
    return 0


def run(name: str) -> int:
    """What Task Scheduler starts (with pythonw, so no window opens). Output: logs/task-<name>.log"""
    LOGS.mkdir(exist_ok=True)
    with open(LOGS / f"task-{name}.log", "a", encoding="utf-8", buffering=1) as fh:
        fh.write(f"== {datetime.now():%Y-%m-%d %H:%M} start\n")
        if name == "Web":  # in this process, so ending the job ends the page
            os.chdir(ROOT)
            sys.path.insert(0, str(ROOT))
            sys.stdout = sys.stderr = fh
            from fund import degen_web

            return degen_web.main([]) or 0
        bash = find_bash()
        if not bash:
            fh.write("ERROR: Git for Windows (bash.exe) was not found\n")
            return 1
        quiet = {"stdin": subprocess.DEVNULL, "stdout": fh, "stderr": subprocess.STDOUT}
        no_window = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        return subprocess.run(
            [bash, "scripts/run.sh", name.lower()], cwd=ROOT, creationflags=no_window, **quiet
        ).returncode


if __name__ == "__main__":
    user = f"{os.environ.get('USERDOMAIN', '')}\\{os.environ.get('USERNAME', '')}"
    match sys.argv[1:]:
        case ["show"]:
            show(user)
        case ["install" | "remove"] if os.name != "nt":
            sys.exit("These jobs are for Windows. On a Mac or Linux see scripts/schedule-example.txt")
        case ["install"]:
            sys.exit(install(user))
        case ["remove"]:
            sys.exit(remove(user))
        case ["run", ("Degen" | "Mech" | "Web") as job]:
            sys.exit(run(job))
        case _:
            sys.exit(__doc__)
