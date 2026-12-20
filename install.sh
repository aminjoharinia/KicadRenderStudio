#!/bin/sh
# Links the plugin into KiCad, so edits here are picked up by "Refresh Plugins".
set -e
version="${1:-10.0}"
plugins="$HOME/Documents/KiCad/$version/scripting/plugins"
link="$plugins/studio_render"
source="$(cd "$(dirname "$0")" && pwd)/studio_render"
mkdir -p "$plugins"
if [ -e "$link" ] && [ ! -L "$link" ]; then
  echo "$link already exists and is not a link. Move it away first." >&2
  exit 1
fi
ln -sfn "$source" "$link"
echo "Installed: $link"
