"""Types answers into a program, like a person at a terminal: person.py <seconds> <answers.txt> <command …>
Each line of the answers is "part of the question => answer". They're used in order, and none may be left over."""
import os
import pty
import re
import select
import sys
import time

limit, answers, command = float(sys.argv[1]), sys.argv[2], sys.argv[3:]
steps = [line.rstrip("\n").split(" => ", 1) for line in open(answers) if " => " in line]
pid, terminal = pty.fork()
if pid == 0:
    os.execvp(command[0], command)
seen, until = "", time.time() + limit
while time.time() < until:
    if not select.select([terminal], [], [], 1)[0]:
        continue
    try:
        data = os.read(terminal, 65536)
    except OSError:
        break
    if not data:
        break
    text = data.decode("utf-8", "replace")
    print(text, end="", flush=True)
    seen += re.sub(r"\x1b\[[0-9;?]*[A-Za-z]", "", text)
    while steps and steps[0][0] in seen:
        seen = seen.split(steps[0][0], 1)[1]
        os.write(terminal, (steps.pop(0)[1] + "\n").encode())
else:
    os.kill(pid, 15)
    raise SystemExit("\nTook too long. Still to answer: " + repr(steps[:1]))
code = os.waitstatus_to_exitcode(os.waitpid(pid, 0)[1])
print(f"\nexit {code}, answers left: {steps}")
raise SystemExit(code or bool(steps))
