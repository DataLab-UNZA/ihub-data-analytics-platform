#!/usr/bin/env bash
# The only command GitHub's deploy key may run (ADR-023). install.sh --deploy-key writes the
# key into ~ihub/.ssh/authorized_keys as
#   command="/opt/ihub/current/deploy/vm/ssh-deploy.sh",restrict <key>
# so whatever the client asks for arrives here in SSH_ORIGINAL_COMMAND, and is used only as
# the commit, tag or branch to deploy (deploy.sh refuses anything else). Signing in without
# naming one deploys nothing.
set -euo pipefail
if [[ -z ${SSH_ORIGINAL_COMMAND:-} ]]; then
  echo "error: name the commit, tag or branch to deploy" >&2
  exit 2
fi
exec "$(dirname "$(readlink -f "${BASH_SOURCE[0]}")")/deploy.sh" "$SSH_ORIGINAL_COMMAND"
