#!/bin/bash
# The Contribute page's Windows steps, run inside a fresh WSL2 Ubuntu as an ordinary user.
# Usage: wsl.sh CHECKOUT   (the workflow windows.yml runs it)
set -u
src=$1
fails=()
step() { echo; echo "=== $1"; shift; "$@" || { echo "!!! failed: $*"; fails+=("$*"); }; }
echo "system: $(. /etc/os-release; echo "$PRETTY_NAME"), kernel $(uname -r), user $(id -un), systemd: $(ps -p 1 -o comm=)"
echo "userns restriction: $(sysctl -n kernel.apparmor_restrict_unprivileged_userns 2>&1)"
echo "Windows programs seen from Linux: $(command -v claude gh git node codex | tr '\n' ' ')"
sudo apt-get update -qq
step "apt install (Contribute page)" sudo DEBIAN_FRONTEND=noninteractive apt-get install -y -qq git gh tesseract-ocr tesseract-ocr-all bubblewrap socat jing nodejs npm librsvg2-bin > /tmp/apt.log 2>&1
tail -3 /tmp/apt.log
step "uv" bash -c 'curl -LsSf https://astral.sh/uv/install.sh | sh'
step "Claude Code" bash -c 'curl -fsSL https://claude.ai/install.sh | bash'
export PATH="$HOME/.local/bin:$PATH"
echo "claude: $(command -v claude); node $(node --version); gh $(gh --version | head -1)"
cp -r "$src" "$HOME/porism-worker" && cd "$HOME/porism-worker" || exit 1
step "theon installs" uv tool install -q .
step "unit tests" uv run -q --extra test pytest -q
step "theon doctor (logins are missing here)" bash -c 'theon doctor; true'
# With the Linux claude hidden, doctor must not take the Windows one for it.
step "doctor tells the Windows claude apart" bash -c 'mv ~/.local/bin/claude /tmp/; theon doctor | grep "Windows copy"; s=$?; mv /tmp/claude ~/.local/bin/; exit $s'
step "Claude Code's sandbox" uv run -q python tests/smoke/agent_sandbox.py
step "Codex" npm install -g --silent --prefix "$HOME/.local" @openai/codex
echo "codex: $(command -v codex), $(codex --version)"
step "Codex's sandbox" uv run -q python tests/smoke/codex_sandbox.py
step "theon setup says so when python3-venv is missing" bash -c '! theon setup > /tmp/setup.log 2>&1 && grep "setup FAILED" /tmp/setup.log'
sudo DEBIAN_FRONTEND=noninteractive apt-get install -y -qq python3-venv python3-dev libcairo2-dev pkg-config > /dev/null 2>&1
step "theon setup" theon setup
step "scan to page images and OCR" uv run -q python tests/smoke/layout.py
echo; echo "FAILED: ${#fails[@]}"; printf '  %s\n' "${fails[@]}"
[ ${#fails[@]} -eq 0 ]
