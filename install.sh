#!/bin/bash
# MindMap Desktop — Installer for Ubuntu
# This script installs the app so you can launch it from terminal or app menu.

set -e

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
APP_FILE="$SCRIPT_DIR/mindmap-desktop.py"
BIN_LINK="/usr/local/bin/mindmap-desktop"

echo "=== MindMap Desktop Installer ==="
echo ""

# Check dependencies
echo "[1/3] Checking dependencies..."
MISSING=""
/usr/bin/python3 -c "import gi; gi.require_version('Gtk', '3.0')" 2>/dev/null || MISSING="python3-gi"
/usr/bin/python3 -c "import cairo" 2>/dev/null || MISSING="$MISSING python3-gi-cairo"

if [ -n "$MISSING" ]; then
    echo "Installing missing packages: $MISSING"
    sudo apt-get install -y $MISSING gir1.2-gtk-3.0
else
    echo "All dependencies OK."
fi

# Create symlink
echo ""
echo "[2/3] Creating command 'mindmap-desktop'..."
sudo ln -sf "$APP_FILE" "$BIN_LINK"
sudo chmod +x "$APP_FILE"
echo "Installed: $BIN_LINK -> $APP_FILE"

# Install desktop entry
echo ""
echo "[3/3] Installing desktop entry..."
/usr/bin/python3 "$APP_FILE" --install

echo ""
echo "=== Installation complete! ==="
echo ""
echo "Usage:"
echo "  mindmap-desktop              # Launch the app"
echo "  mindmap-desktop --background # Launch as desktop wallpaper"
echo "  mindmap-desktop --toggle     # Toggle between bg/fg mode"
echo "  mindmap-desktop --foreground # Bring to foreground"
echo ""
echo "Shortcuts:"
echo "  Ctrl+Shift+M  Toggle wallpaper/foreground mode"
echo "  Ctrl+S        Save mind map"
echo "  Ctrl+N        Add new node"
echo "  Double-click  Add node / Edit existing node"
echo ""
