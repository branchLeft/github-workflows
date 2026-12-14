(
X=/Applications/Xcode.app
[ -d "$X" ] || { echo "STOP: Xcode is not there. Nothing was changed."; exit 1; }
open_items() { /usr/bin/find "$X" ! -type l -perm +022 | /usr/bin/wc -l | /usr/bin/tr -d ' '; }
echo "open to other accounts before: $(open_items)"
/usr/bin/sudo /usr/bin/find "$X" ! -type l -perm +022 -exec /bin/chmod go-w {} + 2>&1 | /usr/bin/head -2
N="$(open_items)"
echo "open to other accounts after: $N"
[ "$N" = 0 ] || { echo "STOP: macOS still refuses. Check that Terminal is switched on in App Management and that you quit and reopened Terminal, then paste this block again."; exit 1; }
echo "PASS: Xcode is closed to other accounts"
)
