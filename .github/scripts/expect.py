"""Run a command, echo its output, and fail unless the output matches.

Used by .github/workflows/check.yml so each check behaves the same in the CI
shell and in a local PowerShell or bash:

    python .github/scripts/expect.py --match "STEP OK" -- python tools/check_setup.py --smoke

Output is read as bytes and decoded as UTF-8 with replacement, so a console
code page that mangles a character such as "×" cannot crash the check; write
patterns that tolerate that (for example "60\\D{1,8}22" instead of "60 × 22").
"""

import argparse
import os
import re
import subprocess
import sys


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--match", action="append", default=[], metavar="REGEX",
                        help="regex that must occur somewhere in the output (repeatable)")
    parser.add_argument("--last-line", metavar="REGEX",
                        help="regex the last non-empty output line must match")
    parser.add_argument("--output", action="append", default=[], metavar="NAME=REGEX",
                        help="write the regex's first group to $GITHUB_OUTPUT as NAME")
    parser.add_argument("command", nargs=argparse.REMAINDER)
    args = parser.parse_args()
    command = args.command[1:] if args.command[:1] == ["--"] else args.command
    if not command:
        parser.error("give the command after --")

    print("$ " + " ".join(command), flush=True)
    result = subprocess.run(command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    text = result.stdout.decode("utf-8", errors="replace")
    sys.stdout.buffer.write(text.encode("utf-8"))
    sys.stdout.flush()

    problems = []
    if result.returncode != 0:
        problems.append(f"exit code {result.returncode}")
    for pattern in args.match:
        if not re.search(pattern, text, re.MULTILINE):
            problems.append(f"no output matches {pattern!r}")
    if args.last_line:
        lines = [line.strip() for line in text.splitlines() if line.strip()]
        last = lines[-1] if lines else ""
        if not re.search(args.last_line, last):
            problems.append(f"last line {last!r} does not match {args.last_line!r}")
    outputs = []
    for item in args.output:
        name, _, pattern = item.partition("=")
        found = re.search(pattern, text, re.MULTILINE)
        if found:
            outputs.append(f"{name}={found.group(1)}")
            print(f"{name}={found.group(1)}")
        else:
            problems.append(f"no output matches {pattern!r} for {name}")
    if outputs and os.environ.get("GITHUB_OUTPUT"):
        with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as handle:
            handle.write("\n".join(outputs) + "\n")

    if problems:
        print("::error::" + "; ".join(problems), flush=True)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
