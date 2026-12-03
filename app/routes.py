"""Read the routing log: which model each message went to, and why.

    python3 -m app.routes               # the latest 30 picks
    python3 -m app.routes -n 100        # more
    python3 -m app.routes --escalated   # only turns that had to move up a tier

A message that keeps moving up from small, or a "rule" pick that should
have gone bigger, is a misroute: adjust prompts/router.md or the rules in
router.py.
"""

import argparse
import time

from .store import Store


def main():
    parser = argparse.ArgumentParser(description="Show the Home Base routing log.")
    parser.add_argument("-n", type=int, default=30, help="how many rows (default 30)")
    parser.add_argument("--escalated", action="store_true",
                        help="only turns that moved up a tier, with the pick they moved from")
    args = parser.parse_args()

    rows = Store().routes(args.n, escalated_only=args.escalated)
    if not rows:
        print("Nothing routed yet.")
        return
    for r in reversed(rows):  # oldest first, so a pick reads before its move up
        when = time.strftime("%b %d %H:%M", time.localtime(r["created_at"]))
        what = f'"{r["message"]}"' if r["message"] else ""
        print(f"{when}  thread {r['thread_id']:<4} {r['user_name'] or '?':<8} "
              f"{r['source']:<10} {r['tier']:<6} {r['model']:<18} {r['reason']}  {what}".rstrip())


if __name__ == "__main__":
    main()
