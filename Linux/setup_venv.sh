#!/bin/bash

set -e

cd "$(dirname "$0")"

echo "Installing prerequisites..."
sudo apt update
sudo apt install -y python3-venv python3-full

echo "Creating virtual environment..."
python3 -m venv .venv

echo "Installing Python packages..."
./.venv/bin/pip install -r requirements-linux.txt

echo "Installation completed."