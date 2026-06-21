#!/usr/bin/env python3
"""
scripts/review.py

Reads linter output files and the PR diff, batches them into a single
LLM API request, parses the verdict, and writes two output files:
  - review_output.md  : the markdown comment body to post on the PR
  - verdict.txt       : exactly one of: approve | request_changes | unavailable

Call order:
  1. Groq free-tier API (primary)
  2. OpenRouter free-tier API (fallback — only on retryable Groq errors:
     HTTP 429, timeout, or 5xx)
  3. write_fallback() — only if both providers fail

A missing or invalid GROQ_API_KEY goes straight to write_fallback(); the
fallback provider is NOT attempted because a retry cannot fix a bad credential.

The workflow YAML reads those files — it never parses stdout of this script.
"""

import json
import os
import sys
import urllib.request
import urllib.error

# ---------------------------------------------------------------------------
# Load .env for local development (stdlib only — no extra dependencies).
# In GitHub Actions the variables come from repository secrets, not this file.
# .env is git-ignored; .env.example shows the required variable names.
# ---------------------------------------------------------------------------
def _load_dotenv() -> None:
    """
    Parse a .env file in the repo root and inject variables into os.environ.
    Only sets a variable if it is not already present in the environment,
    so GitHub Actions secrets always win over any local .env values.
    Silently skips if no .env file is found.
    """
    env_path = os.path.join(os.path.dirname(os.path.dirname(__file__)), ".env")
    if not os.path.exists(env_path):
        return
    with open(env_path, "r", encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            # Skip blanks and comments
            if not line or line.startswith("#"):
                continue
            if "=" not in line:
                continue
            key, _, value = line.partition("=")
            key = key.strip()
            value = value.strip().strip('"').strip("'")
            # Never override a value already set (e.g. by the CI environment)
            if key and key not in os.environ:
                os.environ[key] = value

_load_dotenv()

# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------

GROQ_API_URL = "https://api.groq.com/openai/v1/chat/completions"
GROQ_MODEL = "llama-3.3-70b-versatile"

# OpenRouter fallback — free tier, no credit card required
# Model: mistralai/mistral-7b-instruct:free  (always free on OpenRouter)
OPENROUTER_API_URL = "https://openrouter.ai/api/v1/chat/completions"
OPENROUTER_MODEL = "mistralai/mistral-7b-instruct:free"

TEMPERATURE = 0.2

DIFF_FILE = "pr_diff.txt"
ESLINT_FILE = "eslint_results.json"
FLAKE8_FILE = "flake8_results.json"
SEMGREP_FILE = "semgrep_results.json"

COMMENT_OUTPUT_FILE = "review_output.md"
VERDICT_FILE = "verdict.txt"

# Hard truncation limits (characters) — keep the prompt inside free-tier
# context windows
DIFF_CHAR_LIMIT = 15_000
LINTER_CHAR_LIMIT = 3_000  # applied per linter file

TIMEOUT_SECONDS = 60

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def read_truncated(path: str, limit: int) -> str:
    """Read a file and hard-truncate to `limit` characters. Returns '' if missing."""
    if not os.path.exists(path):
        return ""
    with open(path, "r", encoding="utf-8", errors="replace") as fh:
        content = fh.read(limit)
    return content


def parse_json_file(path: str, char_limit: int) -> str:
    """
    Read a JSON linter output file, pretty-print it compactly, and truncate.
    Returns an empty string if the file is absent or unparseable.
    """
    raw = read_truncated(path, char_limit * 4)  # read a bit more before re-truncating
    if not raw.strip():
        return ""
    try:
        data = json.loads(raw)
        text = json.dumps(data, indent=2)
    except json.JSONDecodeError:
        text = raw  # fall back to raw text if JSON is malformed
    return text[:char_limit]


def build_linter_section(label: str, content: str) -> str:
    """Format one linter's findings as a named block for the prompt."""
    if not content.strip():
        return f"### {label}\nNo findings.\n"
    return f"### {label}\n```json\n{content}\n```\n"


def write_fallback(reason: str) -> None:
    """Write the 'unavailable' verdict and a human-readable fallback comment."""
    comment = (
        "<!-- reviewed-by: unavailable -->\n"
        "## 🤖 Automated PR Review — Unavailable\n\n"
        "The automated review could not complete this time.\n\n"
        f"**Reason:** {reason}\n\n"
        "Please ask a team member to review this PR manually."
    )
    with open(COMMENT_OUTPUT_FILE, "w", encoding="utf-8") as fh:
        fh.write(comment)
    with open(VERDICT_FILE, "w", encoding="utf-8") as fh:
        fh.write("unavailable")


# Retryable HTTP status codes: rate-limit and server-side errors.
# Auth failures (401, 403) and bad-request errors (400, 422) are NOT retryable.
RETRYABLE_HTTP_CODES = {429, 500, 502, 503, 504}


def call_llm(api_url: str, api_key: str, payload: dict, provider_label: str):
    """
    Make a single chat-completions request.

    Returns a tuple:
      (review_text: str | None, retryable: bool, error_reason: str | None)

    - review_text is set on success, None on failure.
    - retryable=True means the caller should try the fallback provider.
    - retryable=False means the failure is definitive (bad key, bad request, etc.).
    - error_reason is a human-readable description on failure, None on success.
    """
    try:
        body = json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(
            api_url,
            data=body,
            headers={
                "Content-Type": "application/json",
                "Authorization": f"Bearer {api_key}",
                "User-Agent": "Mozilla/5.0 (compatible; PR-Review-Bot/1.0)",
            },
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=TIMEOUT_SECONDS) as resp:
            response_data = json.loads(resp.read().decode("utf-8"))

        review_text = response_data["choices"][0]["message"]["content"]
        return review_text, False, None

    except urllib.error.HTTPError as exc:
        retryable = exc.code in RETRYABLE_HTTP_CODES
        reason = f"{provider_label} returned HTTP {exc.code}: {exc.reason}"
        try:
            detail = exc.read().decode("utf-8", errors="replace")[:300]
            reason += f" — {detail}"
        except Exception:
            pass
        print(f"[review.py] {reason}")
        return None, retryable, reason

    except TimeoutError:
        reason = f"{provider_label} request timed out after {TIMEOUT_SECONDS}s"
        print(f"[review.py] {reason}")
        return None, True, reason  # timeout is retryable

    except urllib.error.URLError as exc:
        reason = f"Network error calling {provider_label}: {exc.reason}"
        print(f"[review.py] {reason}")
        return None, True, reason  # network issues are retryable

    except (KeyError, IndexError, json.JSONDecodeError) as exc:
        reason = f"Unexpected response format from {provider_label}: {exc}"
        print(f"[review.py] {reason}")
        return None, False, reason  # malformed response — not retryable

    except Exception as exc:  # pylint: disable=broad-except
        reason = f"Unexpected error calling {provider_label}: {exc}"
        print(f"[review.py] {reason}")
        return None, False, reason


def parse_verdict(response_text: str) -> str:
    """
    Extract the verdict token from the model's response.
    The model is instructed to end its response with APPROVE or REQUEST_CHANGES
    on its own line. We scan from the end to find it.
    Returns 'request_changes' if no clear verdict token is found (safe default).
    """
    for line in reversed(response_text.strip().splitlines()):
        token = line.strip().upper()
        if token == "APPROVE":
            return "approve"
        if token == "REQUEST_CHANGES":
            return "request_changes"
    # No recognisable token — default to request_changes so a human looks
    return "request_changes"


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------


def main() -> None:
    # ------------------------------------------------------------------
    # 1. Read and truncate inputs
    # ------------------------------------------------------------------
    diff = read_truncated(DIFF_FILE, DIFF_CHAR_LIMIT)
    if not diff.strip():
        # Nothing to review (e.g. empty diff after path filtering)
        write_fallback("The diff was empty or the diff file was not found.")
        sys.exit(0)

    eslint_text = parse_json_file(ESLINT_FILE, LINTER_CHAR_LIMIT)
    flake8_text = parse_json_file(FLAKE8_FILE, LINTER_CHAR_LIMIT)
    semgrep_text = parse_json_file(SEMGREP_FILE, LINTER_CHAR_LIMIT)

    # ------------------------------------------------------------------
    # 2. Build the prompt
    # ------------------------------------------------------------------
    system_prompt = (
        "You are a senior software engineer conducting a pull request code review. "
        "Your goal is to help the author improve the code. "
        "Be specific, constructive, and kind — not vague or harsh. "
        "Reference exact line numbers and file names from the diff wherever possible. "
        "Flag bugs, security issues (especially hardcoded secrets or credentials), "
        "unused variables, style violations, and logic errors. "
        "Ignore trivial whitespace-only changes. "
        "Format your response as GitHub-flavoured Markdown so it renders nicely as a PR comment. "
        "After your review, end your response with EXACTLY ONE of these two tokens on its own "
        "line, with no other text on that line:\n"
        "  APPROVE\n"
        "  REQUEST_CHANGES\n"
        "Use REQUEST_CHANGES if you found any bugs, security issues, or other actionable problems. "
        "Use APPROVE if the diff is clean and ready to merge."
    )

    linter_block = "\n".join([
        build_linter_section("ESLint (JS/TS)", eslint_text),
        build_linter_section("Flake8 (Python)", flake8_text),
        build_linter_section("Semgrep (security/bugs)", semgrep_text),
    ])

    diff_truncation_note = (
        "\n\n⚠️ *Diff truncated to 15,000 characters.*"
        if len(read_truncated(DIFF_FILE, DIFF_CHAR_LIMIT + 1)) == DIFF_CHAR_LIMIT
        else ""
    )

    user_prompt = (
        "## Static Analysis Findings\n\n"
        f"{linter_block}\n"
        "---\n\n"
        "## PR Diff\n\n"
        f"```diff\n{diff}\n```"
        f"{diff_truncation_note}\n\n"
        "Please review the diff in light of the static analysis findings above "
        "and provide your review. Remember to end with APPROVE or REQUEST_CHANGES "
        "on its own line."
    )

    # Base payload — model is overridden per provider below
    payload = {
        "temperature": TEMPERATURE,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
    }

    # ------------------------------------------------------------------
    # 3. Call Groq (primary). On retryable failure, try OpenRouter once.
    #    A missing/invalid GROQ_API_KEY is NOT retryable — go straight to
    #    write_fallback(); the fallback provider can't fix a bad credential.
    # ------------------------------------------------------------------
    api_key = os.environ.get("GROQ_API_KEY", "").strip()
    if not api_key:
        write_fallback("GROQ_API_KEY secret is not set or is empty.")
        sys.exit(0)

    review_text = None
    provider_tag = "groq"
    last_error = None

    # --- Primary: Groq ---
    groq_payload = {**payload, "model": GROQ_MODEL}
    review_text, retryable, last_error = call_llm(
        GROQ_API_URL, api_key, groq_payload, "Groq"
    )

    # --- Fallback: OpenRouter (only on retryable Groq errors) ---
    if review_text is None and retryable:
        openrouter_key = os.environ.get("OPENROUTER_API_KEY", "").strip()
        if not openrouter_key:
            print("[review.py] OPENROUTER_API_KEY not set — skipping fallback.")
        else:
            print("[review.py] Groq call failed with retryable error. Trying OpenRouter fallback...")
            or_payload = {**payload, "model": OPENROUTER_MODEL}
            review_text, _, last_error = call_llm(
                OPENROUTER_API_URL, openrouter_key, or_payload, "OpenRouter"
            )
            if review_text is not None:
                provider_tag = "openrouter-fallback"

    # --- Both failed ---
    if review_text is None:
        write_fallback(last_error or "Both Groq and OpenRouter calls failed.")
        sys.exit(0)

    # ------------------------------------------------------------------
    # 4. Parse verdict and write output files
    # ------------------------------------------------------------------
    verdict = parse_verdict(review_text)

    # HTML comment at the very top records which provider was used.
    # It is invisible in the rendered GitHub comment.
    provider_header = f"<!-- reviewed-by: {provider_tag} -->\n"
    visible_header = "## 🤖 AI PR Review (powered by Groq / llama-3.3-70b-versatile)\n\n"
    if provider_tag == "openrouter-fallback":
        visible_header = "## 🤖 AI PR Review (via OpenRouter fallback / mistral-7b-instruct)\n\n"

    full_comment = provider_header + visible_header + review_text

    with open(COMMENT_OUTPUT_FILE, "w", encoding="utf-8") as fh:
        fh.write(full_comment)

    with open(VERDICT_FILE, "w", encoding="utf-8") as fh:
        fh.write(verdict)

    print(f"[review.py] Provider: {provider_tag}")
    print(f"[review.py] Verdict: {verdict}")
    print(f"[review.py] Comment written to {COMMENT_OUTPUT_FILE}")


if __name__ == "__main__":
    main()
