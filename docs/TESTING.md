# Testing Guide — Free AI PR Review Agent

This document covers every test case for the pipeline: what to create, what
to expect, and how to verify the result. Tests are split into two tracks —
**local** (fast, no GitHub needed) and **live** (real PRs against your GitHub
repo).

---

## Prerequisites

### For local tests
- Python 3.8+
- A `.env` file at the repo root with `GROQ_API_KEY` set (copy `.env.example`)

### For live tests
- The pipeline code pushed to a GitHub repo (`main` branch)
- `GROQ_API_KEY` added as a repository secret
- `OPENROUTER_API_KEY` added as a repository secret (needed for fallback test only)
- Git configured locally pointing at that repo

---

## Local Tests

These run `scripts/review.py` directly on your machine without triggering
GitHub Actions. They verify the script's logic in isolation.

---

### LT-1 — Request changes on bad code

**What it tests:** The script correctly flags an unused variable and a
hardcoded secret, and writes `request_changes` to `verdict.txt`.

**Setup:**
```bash
# 1. Create stub linter files (no real linter findings needed for this test)
echo '[]' > eslint_results.json
echo '[]' > flake8_results.json
echo '{"results":[]}' > semgrep_results.json

# 2. Create a diff with deliberate problems
cat > pr_diff.txt << 'EOF'
diff --git a/app.py b/app.py
index 0000000..1111111 100644
--- /dev/null
+++ b/app.py
@@ -0,0 +1,7 @@
+def process_data():
+    unused_variable = 100
+
+    api_key = "sk-prod-abc123xyz-hardcoded"
+
+    result = 1 + 1
+    return result
EOF
```

**Run:**
```bash
python3 scripts/review.py
```

**Expected results:**
- `verdict.txt` contains: `request_changes`
- `review_output.md` mentions the unused variable and/or the hardcoded secret
- First line of `review_output.md` is: `<!-- reviewed-by: groq -->`
- Script exits with code 0

---

### LT-2 — Approve clean code

**What it tests:** The script approves a diff with no issues.

**Setup:**
```bash
echo '[]' > eslint_results.json
echo '[]' > flake8_results.json
echo '{"results":[]}' > semgrep_results.json

cat > pr_diff.txt << 'EOF'
diff --git a/utils.py b/utils.py
index 0000000..2222222 100644
--- /dev/null
+++ b/utils.py
@@ -0,0 +1,6 @@
+def add(a: int, b: int) -> int:
+    """Return the sum of two integers."""
+    return a + b
+
+def greet(name: str) -> str:
+    return f"Hello, {name}!"
EOF
```

**Run:**
```bash
python3 scripts/review.py
```

**Expected results:**
- `verdict.txt` contains: `approve`
- `review_output.md` contains no major issues
- Script exits with code 0

---

### LT-3 — Missing GROQ_API_KEY goes straight to fallback

**What it tests:** A missing key produces the unavailable comment and does
NOT attempt the OpenRouter fallback.

**Setup:** Use any diff file from the tests above.

**Run:**
```bash
GROQ_API_KEY="" python3 scripts/review.py
```

**Expected results:**
- `verdict.txt` contains: `unavailable`
- `review_output.md` contains: "Automated PR Review — Unavailable"
- `review_output.md` mentions `GROQ_API_KEY secret is not set`
- Script exits with code 0
- No OpenRouter call is made (check stdout — no "Trying OpenRouter" line)

---

### LT-4 — OpenRouter fallback fires on retryable Groq error

**What it tests:** When Groq returns HTTP 429, the script retries against
OpenRouter and produces a valid review.

**Setup:**
```bash
# Temporarily point Groq URL at a local mock or an invalid model that returns 429.
# Easiest approach: set an env override in the script or use a mock server.
# Simple manual test: set GROQ_API_KEY to a valid key but temporarily edit
# GROQ_MODEL in review.py to a non-existent model name to trigger a 4xx,
# then verify the fallback line appears in stdout.
```

Alternatively, in `scripts/review.py`, temporarily change:
```python
GROQ_API_URL = "https://api.groq.com/openai/v1/chat/completions"
```
to an invalid host that returns a connection error (which is retryable):
```python
GROQ_API_URL = "https://httpstat.us/429"
```

**Run:**
```bash
GROQ_API_KEY=any-value OPENROUTER_API_KEY=your-real-key python3 scripts/review.py
```

**Expected results:**
- Stdout contains: `Trying OpenRouter fallback`
- `verdict.txt` contains: `approve` or `request_changes` (not `unavailable`)
- First line of `review_output.md` is: `<!-- reviewed-by: openrouter-fallback -->`
- Script exits with code 0

**Restore** `GROQ_API_URL` after this test.

---

### LT-5 — Both providers fail → graceful unavailable

**What it tests:** When both Groq and OpenRouter fail, the script degrades
gracefully.

**Setup:** Set both API URLs to invalid endpoints and set both keys to non-empty strings.

Temporarily in `review.py`:
```python
GROQ_API_URL = "https://httpstat.us/503"
OPENROUTER_API_URL = "https://httpstat.us/503"
```

**Run:**
```bash
GROQ_API_KEY=fake OPENROUTER_API_KEY=fake python3 scripts/review.py
```

**Expected results:**
- `verdict.txt` contains: `unavailable`
- `review_output.md` contains: "Automated PR Review — Unavailable"
- Script exits with code 0

**Restore** both URLs after this test.

---

### LT-6 — Empty diff produces graceful fallback

**What it tests:** An empty `pr_diff.txt` doesn't crash the script.

**Setup:**
```bash
echo '' > pr_diff.txt
```

**Run:**
```bash
python3 scripts/review.py
```

**Expected results:**
- `verdict.txt` contains: `unavailable`
- `review_output.md` mentions the diff was empty
- Script exits with code 0

---

## Live Tests (GitHub PR)

These test the full pipeline end-to-end including linters, the workflow YAML,
and GitHub review submission. All require the repo to be on GitHub with
secrets configured.

---

### Setup for all live tests

```bash
# Make sure you're on main and up to date
git checkout main
git pull origin main
```

For each test, you create a branch, push it, and open a PR from that branch
to `main`. The workflow triggers automatically on PR open.

---

### GH-1 — Bad code triggers REQUEST_CHANGES

**Branch:** `test/bad-code`

**File to create:** `src/app.py`
```python
def process_data():
    unused_variable = 100              # unused variable

    api_key = "sk-prod-abc123xyz"      # hardcoded secret

    result = 1 + 1
    return result

def main():
    process_data()
```

**Steps:**
```bash
git checkout -b test/bad-code
mkdir -p src
# create src/app.py with the content above
git add src/app.py
git commit -m "add data processing module"
git push -u origin test/bad-code
# Open PR on GitHub: base=main, compare=test/bad-code
```

**Expected results:**
- Workflow completes green
- Bot posts a review comment naming the unused variable and/or hardcoded secret
- PR shows **Changes requested** review state
- Comment starts with `<!-- reviewed-by: groq -->` (visible in raw source)

---

### GH-2 — Clean code gets APPROVE

**Branch:** `test/clean-code`

**File to create:** `src/utils.py`
```python
def add(a: int, b: int) -> int:
    """Return the sum of two integers."""
    return a + b


def greet(name: str) -> str:
    """Return a greeting string."""
    return f"Hello, {name}!"
```

**Steps:**
```bash
git checkout main
git checkout -b test/clean-code
mkdir -p src
# create src/utils.py with the content above
git add src/utils.py
git commit -m "add utility functions"
git push -u origin test/clean-code
# Open PR on GitHub
```

**Expected results:**
- Workflow completes green
- Bot posts a review comment with no major issues
- PR shows **Approved** review state

---

### GH-3 — Docs-only PR skips entirely

**Branch:** `test/docs-only`

**Steps:**
```bash
git checkout main
git checkout -b test/docs-only
# Make a trivial edit to README.md — add a blank line or fix a typo
git add README.md
git commit -m "minor readme update"
git push -u origin test/docs-only
# Open PR on GitHub
```

**Expected results:**
- Workflow runs and completes green
- The `Check if PR touches only ignored paths` step sets skip=true
- No checkout happens after that step
- No linter runs
- No LLM call is made
- No comment is posted on the PR
- No review is submitted

---

### GH-4 — Missing GROQ_API_KEY produces graceful fallback

**Steps:**
1. Go to **Settings → Secrets and variables → Actions**
2. Delete or rename `GROQ_API_KEY` (e.g. rename to `GROQ_API_KEY_DISABLED`)
3. Push any small code change as a new PR (e.g. reuse GH-2's branch with a new commit)
4. After the test, restore the secret name to `GROQ_API_KEY`

**Expected results:**
- Workflow completes **green** (not red/failed)
- Bot posts: "Automated PR Review — Unavailable"
- Comment mentions the key is missing
- No review state (approve or request-changes) is submitted on the PR

---

### GH-5 — /override-approve by authorized user

**Prerequisites:** A PR currently in **Changes requested** state (e.g. from GH-1).

**Steps:**
1. Open the PR from GH-1
2. As a user with **write** or **admin** access, add a comment containing exactly:
   ```
   /override-approve
   ```
3. Watch the **Actions** tab for the `PR Review Override` workflow run

**Expected results:**
- Workflow `PR Review Override` triggers and completes green
- PR shows a new **Approved** review with a body crediting the override
- The approval body links back to the original comment
- The original "Changes requested" review remains visible in history

---

### GH-6 — /override-approve by unauthorized user is rejected

**Prerequisites:** A PR in any state, and a second GitHub account without write access (or a fork PR).

**Steps:**
1. From an account that is **not** a collaborator, comment on the PR:
   ```
   /override-approve
   ```

**Expected results:**
- Workflow `PR Review Override` triggers and completes green
- Bot posts a reply comment explaining the command was rejected
- Reply mentions the commenter's permission level
- No review is submitted (PR review state is unchanged)

---

### GH-7 — OpenRouter fallback fires on Groq 429 (live)

**Steps:**
1. Keep `GROQ_API_KEY` set but temporarily change `GROQ_MODEL` in `scripts/review.py`
   to a model name that doesn't exist (e.g. `llama-3.3-70b-nonexistent`) — this
   triggers a 4xx from Groq
2. Commit and push the change
3. Open a PR with real code changes
4. Restore `GROQ_MODEL` after the test

**Expected results:**
- Workflow completes green
- Actions log for `Run AI review script` shows: `Trying OpenRouter fallback`
- Bot posts a review comment with the OpenRouter visible header
- Comment raw source starts with `<!-- reviewed-by: openrouter-fallback -->`
- A verdict (approve or request_changes) is submitted

---

## Verification Checklist

Use this after running all tests to confirm everything passed:

```
Local tests
[ ] LT-1  Bad code → verdict.txt = request_changes
[ ] LT-2  Clean code → verdict.txt = approve
[ ] LT-3  Missing key → verdict.txt = unavailable, no OpenRouter attempt
[ ] LT-4  Groq 429 → OpenRouter fires, verdict.txt = approve/request_changes
[ ] LT-5  Both fail → verdict.txt = unavailable, exit 0
[ ] LT-6  Empty diff → verdict.txt = unavailable, exit 0

Live tests
[ ] GH-1  Bad code PR → REQUEST_CHANGES review posted
[ ] GH-2  Clean code PR → APPROVE review posted
[ ] GH-3  Docs-only PR → workflow skips, no comment, no review
[ ] GH-4  Missing secret → green workflow, unavailable comment, no review
[ ] GH-5  /override-approve (authorized) → PR approved, override credited
[ ] GH-6  /override-approve (unauthorized) → rejection comment, no review
[ ] GH-7  Groq 429 live → OpenRouter fallback fires, review posted
```

---

## Where to look when something goes wrong

| Symptom | Where to check |
|---------|---------------|
| Workflow goes red | Actions tab → failed step → expand log |
| No comment posted | Check `review_output.md` exists in the runner (add a debug `cat` step) |
| Wrong verdict | Check `verdict.txt` and the raw LLM response in the script log |
| OpenRouter not firing | Confirm `OPENROUTER_API_KEY` secret is set and non-empty |
| Override not working | Check the `PR Review Override` workflow run in Actions tab |
| Docs PR not skipping | Verify the file extension matches the ignore patterns in `pr-review.yml` |
