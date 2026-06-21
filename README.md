# Free AI-Powered PR Review Agent

Automated pull request review powered by static analysis (ESLint, Flake8, Semgrep) and the Groq free-tier LLM. Every PR gets a senior-dev-style review comment and an automatic `APPROVE` or `REQUEST_CHANGES` verdict — at **zero cost**.

---

## System flow

```
PR opened / updated
       │
       ▼
[pr-review.yml]
       │
       ├─ Draft PR?  ──────────────────────────────────────► skip (no checkout)
       ├─ Bot author? ─────────────────────────────────────► skip (no checkout)
       └─ Only docs/lock files changed? ──────────────────► skip (no checkout)
       │
       ▼
  Checkout (fetch-depth: 0)
       │
       ▼
  Detect languages (JS/TS / Python)
       │
       ├─ JS or TS found? ──► Run ESLint  ──► eslint_results.json
       ├─ Python found?   ──► Run Flake8  ──► flake8_results.json
       └─ Always          ──► Run Semgrep ──► semgrep_results.json
       │
       ▼
  git diff origin/<base>...HEAD ──► pr_diff.txt
       │
       ▼
  scripts/review.py
       │
       ├─ GROQ_API_KEY missing? ────────────────────────────► write_fallback()
       │                                                           │
       ├─ Call Groq API (primary) ◄────────────────────────────── │
       │       │                                                   │
       │       ├─ Success ─────────────────────────────────────── │ ──► verdict.txt
       │       │                                                   │     review_output.md
       │       └─ Retryable error (429 / 5xx / timeout)?          │     <!-- reviewed-by: groq -->
       │               │                                           │
       │               ▼                                           │
       │       OPENROUTER_API_KEY set?                             │
       │               │                                           │
       │       Yes ────┤                                           │
       │               ▼                                           │
       │       Call OpenRouter API (fallback)                      │
       │               │                                           │
       │               ├─ Success ──────────────────────────────── │ ──► verdict.txt
       │               │                                           │     review_output.md
       │               │                                           │     <!-- reviewed-by: openrouter-fallback -->
       │               └─ Failure ──────────────────────────────► write_fallback()
       │                                                           │
       │       No / non-retryable error ──────────────────────► write_fallback()
       │                                                           │
       └───────────────────────────────────────────────────────────┘
                                                                   │
                                                                   ▼
                                                           verdict.txt = unavailable
                                                           review_output.md = "unavailable" comment
       │
       ▼
  Post review_output.md as PR comment (gh pr comment)
       │
       ▼
  verdict.txt == "approve"?         ──► gh pr review --approve
  verdict.txt == "request_changes"? ──► gh pr review --request-changes
  verdict.txt == "unavailable"?     ──► skip review submission (exit 0)


── Separate workflow ──────────────────────────────────────────────────────────

PR comment containing /override-approve
       │
       ▼
[pr-review-override.yml]
       │
       ├─ Not on a PR? ────────────────────────────────────► skip
       ├─ Not on its own line? ────────────────────────────► skip
       │
       ▼
  Check commenter permission via GitHub API
       │
       ├─ admin or write? ──► gh pr review --approve  (manual override)
       └─ other           ──► post rejection comment, no review submitted
```

---

1. A developer opens or updates a pull request.
2. The GitHub Actions workflow runs ESLint and/or Flake8 (only for languages present in the repo), then Semgrep for cross-language security patterns.
3. The PR diff and linter findings are sent — in a single API call — to the Groq free-tier API (`llama-3.3-70b-versatile`).
4. The model's review is posted as a PR comment and the matching GitHub review state (`APPROVE` / `REQUEST_CHANGES`) is submitted.
5. If the API key is missing or the call fails, a graceful fallback comment is posted and the workflow exits cleanly.

---

## Free AI PR Review — Setup

### 1. Get a free Groq API key (no credit card required)

1. Go to [https://console.groq.com](https://console.groq.com) and sign up for a free account.
2. Navigate to **API Keys** in the left sidebar.
3. Click **Create API Key**, give it a name (e.g. `github-pr-review`), and copy the key.

The free tier gives you roughly **1,000 requests/day** per model — more than enough for most teams.

### 2. Add the key as a GitHub Actions secret

1. In your GitHub repository, go to **Settings → Secrets and variables → Actions**.
2. Click **New repository secret**.
3. Set the name to exactly: `GROQ_API_KEY`
4. Paste the key you copied in step 1 as the value.
5. Click **Add secret**.

The workflow reads this secret as `${{ secrets.GROQ_API_KEY }}` and never logs or exposes it.

### 3. Enable the branch protection rule (so the verdict gates merging)

To make the automated review a required check before a PR can merge:

1. Go to **Settings → Branches** in your repository.
2. Under **Branch protection rules**, click **Add rule** (or edit an existing rule for your default branch, e.g. `main`).
3. In the **Branch name pattern** field, enter `main` (or your default branch name).
4. Check **Require status checks to pass before merging**.
5. In the search box, type `Static Analysis + AI Review` and select the check that appears.
6. Optionally check **Require branches to be up to date before merging** for extra safety.
7. Click **Save changes**.

Once this rule is active, the AI review verdict (`APPROVE` or `REQUEST_CHANGES`) must pass before the PR can be merged.

---

## What gets skipped automatically

The workflow does **not** run (no checkout, no linter, no LLM call) when:

- The PR is a **draft**
- The PR was opened by a **bot**
- All changed files are **documentation or lock files** (`*.md`, `docs/**`, `package-lock.json`, `yarn.lock`, `Pipfile.lock`, etc.)

---

## Upgrading the model

If Groq's free tier becomes the quality bottleneck, swap the model name in `scripts/review.py`:

```python
GROQ_MODEL = "llama-3.3-70b-versatile"  # change to any Groq-supported model
```

No other changes are needed.

---

## Testing

See **[docs/TESTING.md](docs/TESTING.md)** for the full testing guide covering:
- 6 local tests (fast, no GitHub required)
- 7 live end-to-end tests (real PRs)
- A verification checklist
- Troubleshooting table

---

## Files

| File | Purpose |
|------|---------|
| `.github/workflows/pr-review.yml` | Workflow orchestration: checkout, linters, script, post results |
| `.github/workflows/pr-review-override.yml` | Human override workflow: `/override-approve` command |
| `scripts/review.py` | All LLM + aggregation logic |
| `verdict.txt` | Written by the script: `approve`, `request_changes`, or `unavailable` |
| `review_output.md` | Written by the script: the markdown comment body |

---

## Local testing

Copy `.env.example` to `.env` and fill in your keys — `review.py` loads it automatically:

```bash
cp .env.example .env
# edit .env and add your GROQ_API_KEY (and optionally OPENROUTER_API_KEY)
```

Then create stub input files and run the script:

```bash
# Create minimal stub files
echo '[]' > eslint_results.json
echo '[]' > flake8_results.json
echo '{"results":[]}' > semgrep_results.json
echo 'diff --git a/foo.py b/foo.py...' > pr_diff.txt

# Run — picks up keys from .env automatically
python3 scripts/review.py

# Inspect outputs
cat verdict.txt
cat review_output.md
```

`.env` is git-ignored. Never commit it. The `.env.example` file (which contains no real values) is safe to commit and shows teammates what variables are needed.

---

## OpenRouter fallback (Phase 2)

If Groq returns a rate-limit error (HTTP 429), a server error (5xx), or times out, the script automatically retries once against [OpenRouter's free tier](https://openrouter.ai) using `mistralai/mistral-7b-instruct:free`. No credit card is required.

### Get a free OpenRouter API key

1. Go to [https://openrouter.ai](https://openrouter.ai) and sign up (GitHub login works).
2. Navigate to **Keys** and click **Create Key**.
3. Copy the key — it starts with `sk-or-`.

### Add it as a GitHub Actions secret

1. Go to **Settings → Secrets and variables → Actions** in your repository.
2. Click **New repository secret**.
3. Name: `OPENROUTER_API_KEY`
4. Value: the key you copied.

The fallback only fires on retryable errors. A missing or invalid `GROQ_API_KEY` goes straight to the "review unavailable" fallback — the OpenRouter key is never tried in that case, because a retry against a different provider cannot fix a bad credential.

The HTML comment at the top of each review records which provider was used:
```html
<!-- reviewed-by: groq -->
<!-- reviewed-by: openrouter-fallback -->
```
This is invisible in the rendered GitHub comment.

---

## Human override — `/override-approve`

If the bot issues a `REQUEST_CHANGES` verdict that a maintainer believes is incorrect, a user with **write** or **admin** access to the repository can override it with a PR comment:

```
/override-approve
```

The command must appear on its own line. The workflow:

1. Checks the commenter's actual repository permission via the GitHub API — the permission level is always verified server-side, never trusted from the comment body.
2. If the commenter has `write` or `admin` access: submits a GitHub `APPROVE` review with a message crediting the override and linking back to the original comment.
3. If the commenter does not have sufficient access: posts a reply explaining why the command was rejected. No review is submitted.

The override workflow (`pr-review-override.yml`) never re-runs linting, never calls the LLM, and never modifies `verdict.txt`. It is a narrow, separate path that only submits a GitHub review.
