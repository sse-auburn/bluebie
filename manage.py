"""
Command-line administration.

Inside Docker:   docker compose exec app python manage.py <command> ...
Locally:         python manage.py <command> ...   (with the MYSQL_* / DB_* env vars set)

Commands
  init-db                         create missing tables
  create-admin --email E          create an admin (prompts for the password)
  reset-password --email E        set a new password for any account (prompts)
  unlock --email E                clear a sign-in lockout
  list-users                      print all accounts
  import-users FILE.xlsx          create 'user' accounts from the old users.xlsx
                                  (column "users"); prints temporary passwords as CSV
"""

from __future__ import annotations

import argparse
import csv
import getpass
import logging
import sys

from bluebie import auth
from bluebie.db import ROLE_ADMIN, init_db


def read_password(args, email: str) -> str:
    if args.password_stdin:
        password = sys.stdin.readline().rstrip("\r\n")
    else:
        password = getpass.getpass("Password: ")
        if getpass.getpass("Repeat password: ") != password:
            sys.exit("Passwords do not match.")
    if problem := auth.password_problem(password, email):
        sys.exit(problem)
    return password


def cmd_init_db(args):
    init_db()
    print("Database ready.")


def cmd_create_admin(args):
    init_db()
    email = auth.validate_email(args.email)
    password = read_password(args, email)
    user = auth.create_user(auth.SYSTEM, email, password, role=ROLE_ADMIN,
                            full_name=args.name or "", must_change_password=False)
    print(f"Admin account created: {user.email}")


def cmd_reset_password(args):
    user = auth.get_user_by_email(args.email)
    if user is None:
        sys.exit("No such account.")
    password = read_password(args, user.email)
    auth.admin_set_password(auth.SYSTEM, user.id, password, must_change_password=False)
    print(f"Password updated for {user.email}")


def cmd_unlock(args):
    user = auth.get_user_by_email(args.email)
    if user is None:
        sys.exit("No such account.")
    auth.unlock_user(auth.SYSTEM, user.id)
    print(f"Unlocked {user.email}")


def cmd_list_users(args):
    for u in auth.list_users():
        flags = [u.role, "active" if u.is_active else "disabled"]
        print(f"{u.email:40} {' '.join(flags)}")


def cmd_import_users(args):
    import pandas as pd

    init_db()
    df = pd.read_excel(args.file, engine="openpyxl", dtype=str)
    cols = {str(c).strip().lower(): c for c in df.columns}
    if "users" not in cols:
        sys.exit("The spreadsheet needs a column named 'users'.")

    out = csv.writer(sys.stdout)
    out.writerow(["email", "temporary_password", "status"])
    for raw in df[cols["users"]].dropna():
        email = auth.normalize_email(raw)
        if not email:
            continue
        password = auth.generate_temp_password()
        try:
            auth.create_user(auth.SYSTEM, email, password, role=args.role, must_change_password=True)
            out.writerow([email, password, "created"])
        except auth.AuthError as e:
            out.writerow([email, "", f"skipped: {e}"])


def main(argv=None):
    logging.basicConfig(level=logging.WARNING)
    p = argparse.ArgumentParser(description="Blueberry app administration")
    sub = p.add_subparsers(dest="cmd", required=True)

    sub.add_parser("init-db").set_defaults(func=cmd_init_db)

    s = sub.add_parser("create-admin")
    s.add_argument("--email", required=True)
    s.add_argument("--name")
    s.add_argument("--password-stdin", action="store_true", help="read the password from stdin (for scripts)")
    s.set_defaults(func=cmd_create_admin)

    s = sub.add_parser("reset-password")
    s.add_argument("--email", required=True)
    s.add_argument("--password-stdin", action="store_true")
    s.set_defaults(func=cmd_reset_password)

    s = sub.add_parser("unlock")
    s.add_argument("--email", required=True)
    s.set_defaults(func=cmd_unlock)

    sub.add_parser("list-users").set_defaults(func=cmd_list_users)

    s = sub.add_parser("import-users")
    s.add_argument("file")
    s.add_argument("--role", default="user", choices=["user", "admin"])
    s.set_defaults(func=cmd_import_users)

    args = p.parse_args(argv)
    try:
        args.func(args)
    except auth.AuthError as e:
        sys.exit(str(e))


if __name__ == "__main__":
    main()
