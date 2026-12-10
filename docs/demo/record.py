"""Record a program in a pseudo-terminal: every output chunk with its time; answers y at the prompt."""
import json, os, pty, select, struct, subprocess, sys, time, fcntl, termios
out_path, home = sys.argv[1], sys.argv[2]
master, slave = pty.openpty()
fcntl.ioctl(slave, termios.TIOCSWINSZ, struct.pack("HHHH", 34, 90, 0, 0))
env = dict(os.environ, TERM="xterm-256color", HOME=home, COLUMNS="90"); env.pop("NO_COLOR", None)
p = subprocess.Popen(sys.argv[3:], stdin=slave, stdout=slave, stderr=slave, env=env, cwd=home)
os.close(slave)
events, t0, seen, answered = [], time.monotonic(), "", False
while True:
    r, _, _ = select.select([master], [], [], 0.05)
    if r:
        try:
            chunk = os.read(master, 65536).decode("utf-8", "replace")
        except OSError:
            break
        if not chunk:
            break
        events.append([round(time.monotonic() - t0, 3), chunk])
        seen += chunk
        if not answered and "Continue?" in seen:
            time.sleep(0.2)
            os.write(master, b"y\n")
            answered = True
    elif p.poll() is not None:
        break
json.dump(events, open(out_path, "w"))
print("exit", p.wait(), "events", len(events))
