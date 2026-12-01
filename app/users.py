"""Add family members who can sign in.

    python3 -m app.users add Nic      # asks for a password; run again to reset it
    python3 -m app.users list
"""

import getpass
import sys

from .store import Store


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    store = Store()
    if argv[:1] == ["list"]:
        for user in store.list_users():
            print(user["name"])
        return 0
    if len(argv) == 2 and argv[0] == "add":
        password = getpass.getpass(f"Password for {argv[1]}: ")
        if len(password) < 8:
            print("Use at least 8 characters.")
            return 1
        if getpass.getpass("Again: ") != password:
            print("Those didn't match.")
            return 1
        store.set_user(argv[1], password)
        print(f"{argv[1]} can sign in now.")
        return 0
    print(__doc__.strip())
    return 1


if __name__ == "__main__":
    sys.exit(main())
