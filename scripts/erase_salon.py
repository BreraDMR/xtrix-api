"""Erase a salon's personal data at its owner's written request. There is no undo.

Usage: python scripts/erase_salon.py <business id> "<salon name>"
Clients are anonymised, chats, questionnaires and files are gone, visits and money stay. A salon that is still
open is closed first and its plan stops renewing. Check that the letter really came from the owner.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.api.core import salon_exit  # noqa: E402
from app.db.session import SessionLocal  # noqa: E402


def main():
    if len(sys.argv) != 3 or not sys.argv[1].isdigit():
        sys.exit(__doc__)
    if input("This cannot be undone. Type ERASE to go on: ") != "ERASE":
        sys.exit("Nothing changed")
    db = SessionLocal()
    try:
        removed = salon_exit.erase_now(db, int(sys.argv[1]), sys.argv[2])
    except ValueError as e:
        sys.exit(f"Nothing changed: {e}")
    finally:
        db.close()
    print(f"Salon {sys.argv[1]} erased, {removed} files removed")


if __name__ == "__main__":
    main()
