"""Add family members who can sign in.

    python3 -m app.users add Nic --parent   # asks for a password
    python3 -m app.users add Hudson         # a kid: a parent approves their requests
    python3 -m app.users list

Run add again to reset a password or change a role.
"""

import getpass
import sys

from .config import load_env
from .store import Store


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    load_env()  # for HOME_BASE_DB
    store = Store()
    if argv[:1] == ["list"]:
        for user in store.list_users():
            print(f"{user['name']} ({user['role']})")
        return 0
    role = "parent" if "--parent" in argv else "kid"
    argv = [a for a in argv if a != "--parent"]
    if len(argv) == 2 and argv[0] == "add":
        password = getpass.getpass(f"Password for {argv[1]}: ")
        if len(password) < 8:
            print("Use at least 8 characters.")
            return 1
        if getpass.getpass("Again: ") != password:
            print("Those didn't match.")
            return 1
        store.set_user(argv[1], password, role)
        print(f"{argv[1]} can sign in now, as a {role}.")
        return 0
    print(__doc__.strip())
    return 1


if __name__ == "__main__":
    sys.exit(main())
