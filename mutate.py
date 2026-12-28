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
     ("aws.py", 'numbers(text) - numbers(json.dumps(facts)) or ', ''),
     ("breaks.py", '(diff > AUTO_LIMIT_USD, "difference over limit")', '(False, "difference over limit")'),
     ("breaks.py", '(b["qty_ours"] != b["qty_theirs"], "quantities differ")', '(False, "quantities differ")'),
     ("breaks.py", '(not b["ssi_match"], "settlement instructions differ")', '(False, "settlement instructions differ")'),
     ("breaks.py", 'says == 1 and sure < MIN_CONFIDENCE', 'False'),
     ("breaks.py", 'if cur.fetchone():\n                BREAK_DUPES.inc()\n                return "duplicate"', 'if False:\n                pass'),
     ("breaks.py", 'prompt = template', 'prompt = template') if False else ("prompts.py", 'template.replace("{facts}", redact(facts_json))', 'template.replace("{facts}", facts_json)'),
     ("breaks.py", 'cur.execute("update break_outbox set sent=true where id = any(%s)"', 'cur.execute("select %s"'),
     ("prompts.py", 'if n not in allowed and', 'if False and'),
     ("prompts.py", 'missing = [r for r in REQUIRED if r not in template]', 'missing = []'),
     ("prompts.py", 'results["passed"] >= self.min_pass * len(eval_set)', 'True'),
     ("prompts.py", 'cur.execute("update prompts set status=\'retired\' where name=%s and status=\'active\'", (name,))', 'pass'),
     ("api.py", 'REQUESTS.labels(name, str(version), "ok").inc()', 'pass')]
caught = 0
for f, a, b in M:
    p = pathlib.Path("dock") / f; old = p.read_text(); assert a in old, a
    p.write_text(old.replace(a, b, 1))
    try:
        target = "tests/test_ops.py" if f in ("breaks.py", "prompts.py") or "REQUESTS" in a else "tests"
        r = subprocess.run(f"timeout 200 python3 -m pytest -q -x -p no:cacheprovider {target}", shell=True, capture_output=True, env={**__import__("os").environ, "PYTHONDONTWRITEBYTECODE": "1"})
    finally:
        p.write_text(old)
    caught += r.returncode != 0
    if r.returncode == 0: print("SURVIVED", f, a)
print(f"{caught}/{len(M)}")
