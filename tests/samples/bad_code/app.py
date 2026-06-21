# ============================================================
# BAD CODE SAMPLE — used for GH-1 test (expect REQUEST_CHANGES)
# DO NOT use in production. Intentional bugs for pipeline testing.
# ============================================================

def process_data():
    unused_variable = 100              # bug: assigned but never used

    api_key = "sk-prod-abc123xyz"      # bug: hardcoded secret

    result = 1 + 1
    return result


def main():
    process_data()
