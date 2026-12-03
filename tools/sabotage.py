"""Sabotage proof for tools/test_ansible_gated_apply.py: break each control, require its test red.

Cases live in tools/sabotage_proof/cases/. How to run or add one: README, "ansible-drift-check.yml".
"""

from __future__ import annotations

import sys

from sabotage_proof.cli import main

if __name__ == "__main__":
    sys.exit(main(__doc__))
