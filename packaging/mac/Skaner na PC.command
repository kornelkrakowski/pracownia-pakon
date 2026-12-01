#!/bin/bash
set -eu
folder="$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)"
app=""
for directory in "$folder" "/Applications" "$HOME/Applications"; do
    candidate="$directory/Pracownia Pakon.app/Contents/MacOS/PracowniaPakon"
    if [[ -x "$candidate" ]]; then
        app="$candidate"
        break
    fi
done
if [[ -z "$app" ]]; then
    echo "Umieść Pracownia Pakon.app obok tego pliku lub w folderze Aplikacje."
    exit 1
fi
echo "Na PC uruchom host skanera Pracowni Pakon oraz serwer OpenSSH."
read -r -p "Konto i adres PC (np. anna@192.168.1.20): " login
if [[ ! "$login" =~ ^[a-zA-Z0-9_][a-zA-Z0-9._-]*@[a-zA-Z0-9][a-zA-Z0-9.-]*$ ]]; then
    echo "Podaj konto i nazwę komputera lub adres IPv4 w formacie użytkownik@komputer."
    exit 1
fi
socket_dir="$(mktemp -d /tmp/pracownia-pakon-ssh.XXXXXXXX)"
socket="$socket_dir/control"
master_started=0
cleanup() {
    if [[ "$master_started" == 1 || -S "$socket" ]]; then
        /usr/bin/ssh -S "$socket" -O exit "$login" >/dev/null 2>&1 || true
    fi
    rmdir "$socket_dir" 2>/dev/null || true
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
/usr/bin/ssh -f -N -M -S "$socket" -o ExitOnForwardFailure=yes \
    -o StrictHostKeyChecking=ask -o ServerAliveInterval=20 -o ServerAliveCountMax=3 \
    -L 127.0.0.1:49738:127.0.0.1:49738 "$login"
master_started=1
echo "Połączono z PC. Pozostaw to okno otwarte podczas pracy."
PAKON_BRIDGE_PORT=49738 "$app"
