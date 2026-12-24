import shutil, subprocess, pathlib
M = [("core.py", 'if len(blob) > MAX_BYTES:', 'if False:'),
     ("core.py", 'if acc < floor:', 'if False:'),
     ("core.py", 'if p95 > budget_ms:', 'if False:'),
     ("core.py", 'float(live[0]) - 0.01) if live', 'float(live[0]) - 1) if live'),
     ("core.py", '!= sha:', '!= sha and False:'),
     ("core.py", 'status = "canary" if c.fetchone() else "live"', 'c.fetchone(); status = "live" if name is None else "canary"'),
     ("core.py", "\"update models set status='retired' where name=%s and status='live'\"", "\"update models set status='live' where name=%s and status='none'\""),
     ("core.py", 'if prev != last or', 'if'),
     ("core.py", 'send(payload)\n                c.execute("update outbox set sent=true where id=%s", (i,))', 'c.execute("update outbox set sent=true where id=%s", (i,)); c.connection.commit()\n                send(payload)'),
     ("serve.py", 'diffs > self.max_disagree * self.sample', 'False'),
     ("serve.py", 'elif n >= self.sample:', 'elif False:'),
     ("api.py", 'need("operator", x_token)', 'pass'),
     ("api.py", 'need("scientist", x_token)', 'pass'),
     ("aws.py", 'redact(author_comment)', 'author_comment'),
     ("aws.py", 'numbers(text) - numbers(json.dumps(facts)) or ', '')]
caught = 0
for f, a, b in M:
    p = pathlib.Path("dock") / f; old = p.read_text(); assert a in old, a
    p.write_text(old.replace(a, b, 1))
    try:
        r = subprocess.run("timeout 200 python3 -m pytest -q -x -p no:cacheprovider tests", shell=True, capture_output=True, env={**__import__("os").environ, "PYTHONDONTWRITEBYTECODE": "1"})
    finally:
        p.write_text(old)
    caught += r.returncode != 0
    if r.returncode == 0: print("SURVIVED", f, a)
print(f"{caught}/{len(M)}")
