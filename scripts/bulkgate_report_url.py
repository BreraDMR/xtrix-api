"""Print the delivery report address of the platform's BulkGate application.

Usage: python scripts/bulkgate_report_url.py
Paste it into BulkGate Portal as the application's delivery report URL. The address itself is the secret
(an HMAC with JWT_SECRET), so don't post it anywhere; it changes when JWT_SECRET does.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.api.core import bulkgate_reports  # noqa: E402


def main() -> int:
    url = bulkgate_reports.platform_url()
    if url is None:
        print("PUBLIC_API_URL is not set, so there is no address to give", file=sys.stderr)
        return 1
    print(url)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
