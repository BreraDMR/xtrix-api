"""Give a salon SMS parts by hand, through the journal (kind "grant").

Usage: python scripts/grant_sms.py <business id> <parts> <note> [--apply]
Without --apply it only shows what would happen. The note stays in the journal for us, the salon doesn't see it.
"""
import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.api.core import sms_balance  # noqa: E402
from app.db.models.business import Business  # noqa: E402
from app.db.session import SessionLocal  # noqa: E402

MAX_PARTS = 100_000


def _parts(value: str) -> int:
    parts = int(value)
    if not 1 <= parts <= MAX_PARTS:
        raise argparse.ArgumentTypeError(f"from 1 to {MAX_PARTS}")
    return parts


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("business_id", type=int)
    parser.add_argument("parts", type=_parts)
    parser.add_argument("note")
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args(argv)
    db = SessionLocal()
    try:
        business = db.get(Business, args.business_id)
        if business is None or business.deleted_at is not None:
            print(f"There is no open salon {args.business_id}", file=sys.stderr)
            return 1
        left = sms_balance.parts_left(db, business.id)
        change = f"salon {business.id} \"{business.name}\": {left} -> {left + args.parts} parts"
        if not args.apply:
            print(f"Dry run, nothing changed. {change}. Add --apply to do it.")
            return 0
        sms_balance.top_up(db, business.id, "grant", args.parts, note=args.note[:300])
        db.commit()
        print(f"Done. {change}")
        return 0
    finally:
        db.close()


if __name__ == "__main__":
    raise SystemExit(main())
