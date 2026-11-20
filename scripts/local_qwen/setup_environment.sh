#!/usr/bin/env bash
# Create the dedicated, pinned vLLM environment used only for model serving.
source "$(dirname "$0")/common.sh"
usage() { cat <<USAGE
Usage: $0 [--dry-run]
Creates \$H2Q_VENV (default ${H2Q_VENV}) with vllm==\${H2Q_VLLM_VERSION} (${H2Q_VLLM_VERSION})
using uv, and installs nvidia-ml-py into the Harness² venv (${H2Q_REPO}/.venv) for GPU discovery.
Does not touch any other Python environment. Network: PyPI only. Approx. 8-10 GB on disk.
Env: H2Q_ROOT, H2Q_VENV, H2Q_VLLM_VERSION, H2Q_TORCH_BACKEND (default auto).
USAGE
}
want_help "$@" && { usage; exit 0; }
DRY=0; [[ "${1:-}" == "--dry-run" ]] && DRY=1
command -v uv >/dev/null || die "uv is required (https://docs.astral.sh/uv/)"
run() { echo "+ $*"; [[ $DRY == 1 ]] || "$@"; }
run mkdir -p "$H2Q_ROOT"
[[ -x "$H2Q_VENV/bin/python" ]] || run uv venv --python 3.12 "$H2Q_VENV"
run uv pip install --python "$H2Q_VENV/bin/python" "vllm==${H2Q_VLLM_VERSION}" \
    --torch-backend="${H2Q_TORCH_BACKEND:-auto}"
# Precompiled FlashInfer kernels matching the installed FlashInfer/CUDA (official wheel index);
# without them vLLM JIT-compiles sampling kernels at first request and needs a matching nvcc.
run env PATH="$H2Q_VENV/bin:$PATH" "$H2Q_VENV/bin/vllm" download-kernels
run uv pip install --python "$H2Q_REPO/.venv/bin/python" "nvidia-ml-py>=12"
# Pinned ripgrep for the network-less agent sandbox (OpenCode downloads it at startup otherwise).
RG_VER=14.1.1; RG_SHA=4cf9f2741e6c465ffdb7c26f38056a59e2a2544b51f7cc128ef28337eeae4d8e
RG_URL="https://github.com/BurntSushi/ripgrep/releases/download/${RG_VER}/ripgrep-${RG_VER}-x86_64-unknown-linux-musl.tar.gz"
if [[ ! -x "$H2Q_REPO/dependencies/tools/bin/rg" && $DRY == 0 ]]; then
  if [[ "$(uname -m)" != "x86_64" ]]; then
    echo "NOTE: install ripgrep for $(uname -m) at $H2Q_REPO/dependencies/tools/bin/rg (e.g. GH200/aarch64)"
  else
    tmp=$(mktemp -d); curl -sSL -o "$tmp/rg.tgz" "$RG_URL"
    echo "${RG_SHA}  $tmp/rg.tgz" | sha256sum -c - || die "ripgrep checksum mismatch"
    tar -xzf "$tmp/rg.tgz" -C "$tmp"; mkdir -p "$H2Q_REPO/dependencies/tools/bin"
    install -m 755 "$tmp/ripgrep-${RG_VER}-x86_64-unknown-linux-musl/rg" "$H2Q_REPO/dependencies/tools/bin/rg"
    rm -rf "$tmp"
  fi
fi
[[ $DRY == 1 ]] || "$H2Q_VENV/bin/python" -c "import vllm, torch; print('vllm', vllm.__version__, 'torch', torch.__version__, 'cuda', torch.version.cuda)"
