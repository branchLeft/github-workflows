#!/usr/bin/env python3
"""Probe, on a throwaway hosted macOS runner, which command takes a Secure Token away from a standard account.

Candidate (a): sudo fdesetup remove -user <standard>
Candidate (b): sysadminctl -secureTokenOff <standard> -password - -adminUser <admin> -adminPassword -
                 (prompt form, driven by secure_token_off.exp)

Accounts are invented (testadmin, teststd, teststd2). Passwords are generated here, masked in the log,
and every printed line goes through redact(), so no password is printed.
"""

from __future__ import annotations

import os
import re
import secrets
import subprocess
import sys
from pathlib import Path

RUNNER = "runner"  # the CI runner's own account, used only if it holds a Secure Token
ADMIN = "testadmin"
STD_A = "teststd"  # candidate (a)
STD_B = "teststd2"  # candidate (b), prompt form under expect
HERE = Path(__file__).resolve().parent
EXPECT_SCRIPT = HERE / "secure_token_off.exp"
STATUS_RE = re.compile(r"\b(ENABLED|DISABLED)\b")

SECRETS: list[str] = []


def new_secret() -> str:
    value = secrets.token_urlsafe(24)
    SECRETS.append(value)
    print(f"::add-mask::{value}", flush=True)
    return value


def redact(text: str) -> str:
    for value in SECRETS:
        text = text.replace(value, "<redacted>")
    return text


def step(label: str, argv: list[str], env: dict[str, str] | None = None) -> tuple[int, str]:
    # input="" gives every command an empty stdin, so a stray prompt ends at end-of-file.
    proc = subprocess.run(argv, input="", capture_output=True, text=True, timeout=900, env=env)
    out = redact(proc.stdout + proc.stderr).rstrip()
    print(f"### {label}", flush=True)
    print("$ " + redact(" ".join(argv)), flush=True)
    if out:
        print(out, flush=True)
    print(f"exit={proc.returncode}", flush=True)
    return proc.returncode, out


def token_status(user: str) -> str:
    _, out = step(f"Secure Token status of {user}", ["sysadminctl", "-secureTokenStatus", user])
    match = STATUS_RE.search(out)
    return match.group(1) if match else "UNKNOWN"


def login_ok(user: str, password: str, label: str) -> int:
    rc, _ = step(f"dscl -authonly {user} ({label})", ["dscl", ".", "-authonly", user, password])
    return rc


def not_rehearsable(reason: str) -> None:
    print(f"VERDICT: NOT REHEARSABLE. {reason}", flush=True)


def main() -> int:
    step("Runner facts", ["sw_vers"])
    step("Architecture", ["uname", "-m"])
    step("FileVault status", ["fdesetup", "status"])
    step("Volume users and tokens", ["diskutil", "apfs", "listUsers", "/"])

    runner_pw = new_secret()
    admin_pw = new_secret()
    std_a_pw = new_secret()
    std_b_pw = new_secret()

    holder: str | None = None
    holder_pw = ""
    if token_status(RUNNER) == "ENABLED":
        step("The job sets the runner password, so the runner can vouch for the admin",
             ["sudo", "dscl", ".", "-passwd", f"/Users/{RUNNER}", runner_pw])
        holder, holder_pw = RUNNER, runner_pw

    step("Create the admin test account",
         ["sudo", "sysadminctl", "-addUser", ADMIN, "-fullName", ADMIN, "-password", admin_pw, "-admin"])
    admin_status = token_status(ADMIN)
    if admin_status != "ENABLED" and holder is not None:
        step("Give the admin a Secure Token, vouched for by the runner",
             ["sudo", "sysadminctl", "-secureTokenOn", ADMIN, "-password", admin_pw,
              "-adminUser", holder, "-adminPassword", holder_pw])
        admin_status = token_status(ADMIN)
    if admin_status != "ENABLED":
        not_rehearsable("the admin test account holds no Secure Token, so no standard account can be given one here.")
        return 0

    for name, pw in ((STD_A, std_a_pw), (STD_B, std_b_pw)):
        step(f"Create the standard test account {name}",
             ["sudo", "sysadminctl", "-addUser", name, "-fullName", name, "-password", pw])
        if token_status(name) != "ENABLED":
            step(f"Give {name} a Secure Token, vouched for by the admin",
                 ["sudo", "sysadminctl", "-secureTokenOn", name, "-password", pw,
                  "-adminUser", ADMIN, "-adminPassword", admin_pw])
        if token_status(name) != "ENABLED":
            not_rehearsable(f"{name} could not be given a Secure Token, so candidates cannot be rehearsed on it.")
            return 0

    # Candidate (a): fdesetup remove, on STD_A.
    print("=== Candidate (a) on the first standard account ===", flush=True)
    a_login_before = login_ok(STD_A, std_a_pw, "before")
    a_status_before = token_status(STD_A)
    a_rc, _ = step(f"(a) remove {STD_A} with fdesetup", ["sudo", "fdesetup", "remove", "-user", STD_A])
    a_status_after = token_status(STD_A)
    a_login_after = login_ok(STD_A, std_a_pw, "after")

    # Candidate (b), prompt form under expect, on STD_B.
    print("=== Candidate (b) on the second standard account, prompt form ===", flush=True)
    b_login_before = login_ok(STD_B, std_b_pw, "before")
    b_status_before = token_status(STD_B)
    env = os.environ.copy()
    env.update({"STD_USER": STD_B, "STD_PW": std_b_pw, "ADMIN_USER": ADMIN, "ADMIN_PW": admin_pw})
    b_rc, _ = step("(b) sysadminctl -secureTokenOff under expect",
                   ["expect", "-f", str(EXPECT_SCRIPT)], env=env)
    b_status_after = token_status(STD_B)
    b_login_after = login_ok(STD_B, std_b_pw, "after")

    admin_final = token_status(ADMIN)
    admin_login = login_ok(ADMIN, admin_pw, "after both")

    print("=== SUMMARY (no passwords) ===", flush=True)
    print(f"(a) fdesetup remove: exit={a_rc} status before={a_status_before} after={a_status_after} "
          f"login before={a_login_before} after={a_login_after}", flush=True)
    print(f"(b) sysadminctl -secureTokenOff prompt form: exit={b_rc} status before={b_status_before} "
          f"after={b_status_after} login before={b_login_before} after={b_login_after}", flush=True)
    print(f"admin {ADMIN}: status={admin_final} login={admin_login}", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
