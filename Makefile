PYTHON ?= $(if $(wildcard .venv/bin/python),.venv/bin/python,python3)

.PHONY: check test

check:
	$(PYTHON) infra/bin/check_skill_lock.py
	@$(PYTHON) -c 'import re, subprocess, sys; bad_path = lambda p: p == ".env" or p.startswith((".secrets/", "workspace/", "projects/")) or "/projects/" in p or p.endswith(".local.json"); tracked = subprocess.check_output(["git", "ls-files"], text=True).splitlines(); staged = subprocess.check_output(["git", "diff", "--cached", "--name-only"], text=True).splitlines(); bad = [p for p in tracked + staged if bad_path(p)]; pat = re.compile(r"(sk-[A-Za-z0-9]{20,}|ghp_[A-Za-z0-9]{20,}|BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY)"); diff = subprocess.check_output(["git", "diff", "--cached", "--diff-filter=ACMR"], text=True); leaks = [l for l in diff.splitlines() if l.startswith("+") and not l.startswith("+++") and pat.search(l)]; sys.exit(f"Forbidden paths: {bad}; leaks: {len(leaks)}" if bad or leaks else 0)'

test:
	PYTHONPATH=infra/bin:methods/tiangong-multiproduct/bin:tests $(PYTHON) -m unittest discover -s tests -p "test_*.py" -v
	node --test tests/test_skill_output.mjs
