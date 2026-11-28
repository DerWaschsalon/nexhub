#!/usr/bin/env bash
# Baut deckbar-capture.   ./build.sh [--install] [cargo-Optionen]
#
# --install kopiert das Programm nach ~/.local/bin und gibt ihm cap_net_raw (fragt nach sudo).
# Der Daemon nimmt es dort vor dem Build im Repo. Ein Neubau verliert die Rechte, deshalb nach
# jedem Update erneut mit --install bauen.
#
# Der A2Tools-Kern bindet per tauri::generate_context! seine Oberfläche ein, die wir nicht
# brauchen: ein leeres dist/ genügt (in a2tools gitignored).
set -euo pipefail
cd "$(dirname "$0")"
INSTALL=0
if [[ ${1:-} == --install ]]; then
  INSTALL=1
  shift
fi
# Nur anlegen, wenn es fehlt: ein per update.sh --a2tools lokal angehobener Stand bleibt so
[[ -e a2tools/.git ]] || git -C .. submodule update --init capture/a2tools
# Eigene Änderungen am Kern (patches/*.patch): a2tools-drop-owner.patch gibt den Gruppen-Drops den
# Besitzernamen (DropSeen.owner_name), Cargo-Feature drop-owner. Schon angewandt: nichts zu tun. Passt ein
# Patch nach einem A2Tools-Update nicht mehr, bricht der Bau nicht ab (sonst fehlte z. B. der Opcode-Fix
# nach einem Spiel-Patch): ohne drop-owner gibt es nur die eigenen Drops, bis der Patch angepasst ist.
FEATURES=()
shopt -s nullglob
for p in patches/*.patch; do
  if git -C a2tools apply --reverse --check "../$p" 2>/dev/null || git -C a2tools apply "../$p"; then
    [[ $p == */a2tools-drop-owner.patch ]] && FEATURES=(--features drop-owner)
  else
    echo "WARNUNG: Patch $p passt nicht auf diesen A2Tools-Stand, baue ohne ihn." >&2
    [[ $p == */a2tools-drop-owner.patch ]] && echo "WARNUNG: ohne drop-owner meldet der Mitschnitt nur die eigenen Drops, nicht die der Gruppe. Patch an den neuen Stand anpassen." >&2
  fi
done
shopt -u nullglob
mkdir -p a2tools/dist
[[ -e a2tools/dist/index.html ]] || echo '<!doctype html>' > a2tools/dist/index.html
cargo build --release "${FEATURES[@]}" "$@"
if (( INSTALL )); then
  DEST=~/.local/bin/deckbar-capture
  install -Dm755 target/release/deckbar-capture "$DEST"
  # Ohne Terminal (Tray-Button, update.sh --notify) grafisch nach dem Passwort fragen
  if [[ -t 0 ]]; then SUDO=sudo; else SUDO=pkexec; fi
  $SUDO /usr/bin/setcap cap_net_raw=ep "$(readlink -f "$DEST")"
  getcap "$DEST"
  echo "Installiert: $DEST (Daemon neu starten: systemctl --user restart deckbar)"
fi
