#!/usr/bin/env bash
set -euo pipefail

REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

echo "=== Sony-PMCA-RE Linux Setup ==="

# 1. System packages
if command -v apt-get >/dev/null 2>&1; then
  MISSING=()
  python3 -c "import venv, ensurepip" >/dev/null 2>&1 || MISSING+=(python3-venv)
  python3 -c "import tkinter" >/dev/null 2>&1 || MISSING+=(python3-tk)
  ldconfig -p 2>/dev/null | grep -q "libusb-1.0" || MISSING+=(libusb-1.0-0)
  command -v ffmpeg >/dev/null 2>&1 || MISSING+=(ffmpeg)

  if [ ${#MISSING[@]} -gt 0 ]; then
    echo "Installing missing system packages: ${MISSING[*]}"
    sudo apt-get update
    sudo apt-get install -y "${MISSING[@]}"
  else
    echo "System packages OK (python3-venv, python3-tk, libusb-1.0, ffmpeg)."
  fi
elif command -v dnf >/dev/null 2>&1; then
  echo "Ensuring dependencies via dnf..."
  sudo dnf install -y python3-tkinter libusb1 ffmpeg
elif command -v pacman >/dev/null 2>&1; then
  echo "Ensuring dependencies via pacman..."
  sudo pacman -S --needed --noconfirm tk libusb ffmpeg
else
  echo "Note: Unknown package manager. Please ensure python3-venv, python3-tk, libusb-1.0, and ffmpeg are installed."
fi

# 2. Isolated Python virtual environment
if [ ! -d "$REPO_DIR/.venv" ]; then
  echo "Creating virtual environment in $REPO_DIR/.venv..."
  python3 -m venv "$REPO_DIR/.venv"
fi
echo "Installing Python dependencies into .venv..."
"$REPO_DIR/.venv/bin/pip" install -r "$REPO_DIR/requirements.txt"

# 3. Optional udev rule for non-root USB access
if [ ! -f /etc/udev/rules.d/99-sony-pmca.rules ]; then
  read -r -p "Install Sony USB udev rule so you don't need sudo? [Y/n] " ans
  if [[ -z "$ans" || "$ans" =~ ^[Yy]$ ]]; then
    sudo install -m 644 "$REPO_DIR/99-sony-pmca.rules" /etc/udev/rules.d/99-sony-pmca.rules
    sudo udevadm control --reload-rules
    sudo udevadm trigger
    echo "udev rule installed (unplug and replug your camera USB cable)."
  fi
else
  echo "Sony USB udev rule already installed."
fi

# 4. Optional Desktop shortcut
if [ -d "$HOME/Desktop" ]; then
  read -r -p "Create/update Desktop shortcut? [Y/n] " ans
  if [[ -z "$ans" || "$ans" =~ ^[Yy]$ ]]; then
    "$REPO_DIR/.venv/bin/python" -c "import sys; sys.path.insert(0, '$REPO_DIR'); from pmca.util import deps; deps.installDesktopShortcut('$REPO_DIR', print)"
  fi
fi

echo ""
echo "Setup complete! Launch the GUI with:"
echo "  $REPO_DIR/.venv/bin/python $REPO_DIR/pmca-gui.py"
