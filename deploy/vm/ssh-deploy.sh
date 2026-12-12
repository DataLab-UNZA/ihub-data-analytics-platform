#!/usr/bin/env bash
# The only command GitHub's deploy key may run (ADR-023). install.sh --deploy-key writes the
# key into ~ihub/.ssh/authorized_keys as
#   command="/opt/ihub/current/deploy/vm/ssh-deploy.sh",restrict <key>
# so whatever the client asks for arrives here in SSH_ORIGINAL_COMMAND, and is used only as
# the commit, tag or branch to deploy (deploy.sh refuses anything else).
set -euo pipefail
exec "$(dirname "$(readlink -f "${BASH_SOURCE[0]}")")/deploy.sh" "${SSH_ORIGINAL_COMMAND:-main}"
