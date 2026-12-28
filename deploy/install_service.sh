#!/usr/bin/env bash
# Installs PML Studio's service for the Lab4 website on this machine (lab-research). It does not start it.
# usage: sudo deploy/install_service.sh <address of the Lab4 website> <this machine's address the Lab4 server reaches>
set -euo pipefail
[[ $EUID -eq 0 && $# -eq 2 ]] || { grep '^# usage' "$0" >&2; exit 2; }
here="$(cd "$(dirname "$0")" && pwd)"
python=/opt/lab4-studio/.venv/bin/python

[[ -x "$python" ]] || { echo "no environment at /opt/lab4-studio; make it first (README, On the Lab4 website)" >&2; exit 1; }
mountpoint -q /biohpc || { echo "/biohpc is not mounted" >&2; exit 1; }
grep -q landlock /sys/kernel/security/lsm || { echo "this kernel has no Landlock, which keeps viewers in their folders" >&2; exit 1; }

id lab4-studio >/dev/null 2>&1 || useradd --system --home-dir /var/lib/lab4-studio --shell /usr/sbin/nologin lab4-studio
runuser -u lab4-studio -- "$python" -c "import imgui_lab4_interface.hosted, uvicorn, websockets, av, simplejpeg"
if [[ ! -f /etc/lab4-studio.env ]]; then
    printf 'LAB4_ADDRESS=%s\nLISTEN_HOST=%s\n' "$1" "$2" > /etc/lab4-studio.env
fi
install -m 0644 "$here/lab4-studio.service" /etc/systemd/system/lab4-studio.service
systemctl daemon-reload
echo "installed; start it with: systemctl enable --now lab4-studio"
