#!/bin/bash
# Stands in for `gh`: logs calls to $STUB_LOG; any call but the two reads exits 99.
# Answers come from $STUB_ENV and $STUB_RULES; UNREADABLE fails the call, GARBAGE prints non-JSON.
[ -z "${STUB_LOG:-}" ] || echo "$*" >> "$STUB_LOG"
[ "$1" = "api" ] || exit 99
case "$2" in
  repos/*/environments/*/deployment_protection_rules) src="$STUB_RULES" ;;
  repos/*/environments/*) src="$STUB_ENV" ;;
  *) exit 99 ;;
esac
case "$(cat "$src")" in
  UNREADABLE) echo "gh: HTTP 500" >&2; exit 1 ;;
  GARBAGE) echo "<html>not json</html>"; exit 0 ;;
  *) cat "$src" ;;
esac
