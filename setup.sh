#!/bin/bash
# Quick setup script for claude-remote-files
# Run this on each device you want to access remotely

set -e

echo "=== Claude Remote Files - Setup ==="
echo ""

# Find Python 3.10+
PYTHON=""
for candidate in python3.13 python3.12 python3.11 python3.10 python3; do
    if command -v "$candidate" &>/dev/null; then
        ver=$("$candidate" -c "import sys; print(sys.version_info.minor)")
        major=$("$candidate" -c "import sys; print(sys.version_info.major)")
        if [ "$major" -ge 3 ] && [ "$ver" -ge 10 ]; then
            PYTHON="$candidate"
            break
        fi
    fi
done

if [ -z "$PYTHON" ]; then
    echo "ERROR: Python 3.10+ is required."
    echo "Install it via:"
    echo "  macOS:   brew install python@3.13"
    echo "  Windows: winget install Python.Python.3.13"
    echo "  Linux:   sudo apt install python3.13"
    exit 1
fi

echo "Using Python: $PYTHON ($($PYTHON --version))"

# Create venv if needed
SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
cd "$SCRIPT_DIR"

if [ ! -d ".venv" ]; then
    echo "Creating virtual environment..."
    "$PYTHON" -m venv .venv
fi

# Activate and install
echo "Installing dependencies..."
if [ -f ".venv/Scripts/activate" ]; then
    source .venv/Scripts/activate  # Windows
else
    source .venv/bin/activate      # macOS/Linux
fi

pip install -e . --quiet

echo ""
echo "=== Setup complete! ==="
echo ""
echo "To start the server:"
echo "  source .venv/bin/activate  # (or .venv\\Scripts\\activate on Windows)"
echo "  claude-remote-files"
echo ""
echo "Or run directly:"
echo "  .venv/bin/claude-remote-files        # macOS/Linux"
echo "  .venv\\Scripts\\claude-remote-files    # Windows"
echo ""
echo "Then on your OTHER device, add the MCP to Claude Code:"
echo "  claude mcp add remote-$(hostname) \\"
echo "    --transport sse \\"
echo "    --url http://<THIS-DEVICE-IP>:9827/sse \\"
echo "    --header 'Authorization: Bearer <TOKEN>'"
echo ""
echo "Run 'claude-remote-files --show-token' to see your token."
