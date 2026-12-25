"""XT-1000 (B4): the offsite backup by hand.

  python scripts/offsite_backup.py keygen                 # prints a new key pair: public -> BACKUP_PUBLIC_KEY,
                                                          # private -> keep offline (password manager), never on the server
  python scripts/offsite_backup.py run                    # one copy now (needs the bot, the chat and the public key)
  python scripts/offsite_backup.py decrypt --key-file private.key xtrix-...enc.001 [.002 ...] -o copy.dump
  pg_restore --no-owner --no-privileges -d postgresql://user@host/newdb copy.dump
"""
import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def main(argv=None) -> int:
    from app.api.core import offsite_backup
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("keygen")
    sub.add_parser("run")
    dec = sub.add_parser("decrypt")
    dec.add_argument("--key-file", required=True)
    dec.add_argument("-o", "--output", required=True)
    dec.add_argument("parts", nargs="+")
    args = parser.parse_args(argv)
    if args.cmd == "keygen":
        private, public = offsite_backup.generate_keypair()
        print(f"BACKUP_PUBLIC_KEY={public}")
        print(f"private key (keep offline, not on the server): {private}")
        return 0
    if args.cmd == "run":
        print(offsite_backup.run_backup())
        return 0
    blob = b"".join(Path(part).read_bytes() for part in sorted(args.parts))
    Path(args.output).write_bytes(offsite_backup.decrypt(blob, Path(args.key_file).read_text()))
    print(f"{args.output}: restore with pg_restore --no-owner --no-privileges -d <database> {args.output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
