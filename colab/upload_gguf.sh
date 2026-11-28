#!/bin/bash
# Upload a local GGUF to the live Colab VM in 200 MB chunks over ssh (`colab upload` aborts on files that size),
# then check the size and sha256 on the VM. usage: bash colab/upload_gguf.sh <local gguf> <remote path>
set -uo pipefail
G=${1:?local gguf}; R=${2:?remote path}; S=${SESSION:-mech-srv}
SSHO=(-o "ProxyCommand=colab ssh --proxy-mode -s $S" -o BatchMode=yes -o ServerAliveInterval=30
      -o UserKnownHostsFile=${COLAB_KNOWN_HOSTS:-local/colab-known_hosts} -o StrictHostKeyChecking=accept-new)
x() { local i rc; for i in 1 2 3 4 5 6 7 8 9 10; do rc=0; timeout "${2:-3600}" ssh "${SSHO[@]}" "root@colab-$S" 'bash -s' <<< "$1" || rc=$?; [ $rc -ne 255 ] && return $rc; sleep 30; done; return 255; }
want=$(sha256sum "$G" | cut -d' ' -f1)
have=$(x "[ -s $R ] && sha256sum $R | cut -d' ' -f1; true" 600 | tail -1)
[ "$have" = "$want" ] && { echo "HAVE $R $want"; exit 0; }
W=$(mktemp -d); command -v cygpath >/dev/null && W=$(cygpath -m "$W"); trap 'rm -rf "$W"' EXIT
split -b 200m "$G" "$W/g_"; x "mkdir -p /content/gchunks $(dirname "$R"); rm -f /content/gchunks/*; true" 60 >/dev/null
for f in "$W"/g_*; do ok=0; for i in 1 2 3 4; do timeout 900 ssh "${SSHO[@]}" "root@colab-$S" "cat > /content/gchunks/$(basename "$f")" < "$f" && { ok=1; break; }; sleep 30; done
  [ $ok = 1 ] || { echo "UPLOAD FAILED $f"; exit 1; }; done
x "cat /content/gchunks/g_* > $R && rm -rf /content/gchunks; true" 600
have=$(x "sha256sum $R | cut -d' ' -f1" 600 | tail -1)
[ "$have" = "$want" ] || { echo "UPLOAD FAILED sha256 mismatch"; x "rm -f $R" 60; exit 1; }
echo "UPLOADED $R $want"
