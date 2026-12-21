# Generated from the #5038 escrow card's step commands (card-5038.json): each command is
# run exactly as the card gives it, in one zsh session. Stand-ins: aws (a stub that checks the
# endpoint and prints the upload line), whoami (prints administrator, since the runner is not that account).
# Values come from values.txt, one line each, in the order the card asks for them.
echo "##CMD 1"
test "$(whoami)" = administrator && read -r EXPORT_FILE; export EXPORT_FILE && read -r ESCROW_BUCKET; export ESCROW_BUCKET && [ "$ESCROW_BUCKET" != branchleft-offsite-backup ] && echo distinct && grep -c -i 'password' "$EXPORT_FILE"
echo "##CMD 2"
test "$(whoami)" = administrator && read -rs OVH_KEY; export AWS_ACCESS_KEY_ID="$OVH_KEY"; unset OVH_KEY
echo "##CMD 3"
test "$(whoami)" = administrator && read -rs OVH_SECRET; export AWS_SECRET_ACCESS_KEY="$OVH_SECRET"; unset OVH_SECRET
echo "##CMD 4"
test "$(whoami)" = administrator && aws s3 cp "$EXPORT_FILE" "s3://$ESCROW_BUCKET/escrow/$(date -u +%Y%m%dT%H%M%SZ)-proton-export.bin" --endpoint-url https://s3.gra.io.cloud.ovh.net; unset AWS_ACCESS_KEY_ID AWS_SECRET_ACCESS_KEY
