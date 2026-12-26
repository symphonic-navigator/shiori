#!/bin/bash
set -o pipefail
curl -fsSL https://raw.githubusercontent.com/symphonic-navigator/shiori/v0.1.0/install.sh | sh \
  || echo "Shiori could not be installed"
