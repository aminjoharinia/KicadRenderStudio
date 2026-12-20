#!/bin/sh
# Links the plugin into KiCad, so edits here are picked up by "Refresh Plugins".
# macOS and Linux. Usage: ./install.sh [KiCad version, default 10.0]
set -e
version="${1:-10.0}"
case "$(uname -s)" in
  Darwin)
    plugins="$HOME/Documents/KiCad/$version/scripting/plugins" ;;
  *)
    data="${XDG_DATA_HOME:-$HOME/.local/share}"
    flatpak="$HOME/.var/app/org.kicad.KiCad/data/kicad/$version"
    if [ -d "$flatpak" ] && [ ! -d "$data/kicad/$version" ]; then
      plugins="$flatpak/scripting/plugins"
    else
      plugins="$data/kicad/$version/scripting/plugins"
    fi ;;
esac
link="$plugins/studio_render"
source="$(cd "$(dirname "$0")" && pwd)/studio_render"
mkdir -p "$plugins"
if [ -e "$link" ] && [ ! -L "$link" ]; then
  echo "$link already exists and is not a link. Move it away first." >&2
  exit 1
fi
ln -sfn "$source" "$link"
echo "Installed: $link"
