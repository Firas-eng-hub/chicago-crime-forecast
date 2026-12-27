"""Accounts, from the command line (there is no public sign-up).

  .venv/bin/python manage.py add USERNAME "ORGANIZATION" customer|admin     asks for the password
  .venv/bin/python manage.py list
  .venv/bin/python manage.py remove USERNAME
  .venv/bin/python manage.py demo      creates the demo accounts; random passwords go to data/demo_accounts.json
"""
import getpass
import json
import os
import secrets
import sys

from auth import add_user
from store import DATA_DIR, Store

DEMO = [("analyst", "Demo Police Department", "customer", False), ("planner", "Demo City Office", "customer", False),
        ("admin", "Our team", "admin", False),
        # Accounts of the traffic simulator. Everything they do is stored with synthetic = true.
        ("bot-police-1", "Demo Police Department", "customer", True), ("bot-police-2", "Demo Police Department", "customer", True),
        ("bot-city-1", "Demo City Office", "customer", True), ("bot-transit-1", "Demo Transit Agency", "customer", True)]


def main(argv):
    store = Store()
    if argv[:1] == ["add"] and len(argv) == 4 and argv[3] in ("customer", "admin"):
        password = getpass.getpass("Password (at least 10 characters): ")
        if len(password) < 10:
            sys.exit("Too short.")
        print("created", add_user(store, argv[1], password, argv[2], argv[3]))
    elif argv == ["list"]:
        for u in store.all("SELECT account_id, username, org, role, synthetic FROM users"):
            print(u)
    elif argv[:1] == ["remove"] and len(argv) == 2:
        print("removed", store.run("DELETE FROM users WHERE username = ?", (argv[1],)))
    elif argv == ["demo"]:
        path = os.path.join(DATA_DIR, "demo_accounts.json")
        accounts = json.load(open(path)) if os.path.exists(path) else {}
        for username, org, role, synthetic in DEMO:
            if store.one("SELECT 1 FROM users WHERE username = ?", (username,)):
                continue
            accounts[username] = secrets.token_urlsafe(12)
            add_user(store, username, accounts[username], org, role, synthetic)
            print("created", username)
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as f:
            json.dump(accounts, f, indent=2)
        print("passwords are in", path)
    else:
        sys.exit(__doc__)


if __name__ == "__main__":
    main(sys.argv[1:])
