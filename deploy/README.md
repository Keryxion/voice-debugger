# Alpha deploys

Label a same-repository PR `alpha:sakura`, `alpha:penny`, or `alpha:hermie` to deploy
its head to that host. New commits deploy again while the label remains. Removing a
label stops future deployments; it does not roll the host back. Fork PRs cannot deploy.

GitHub Actions creates a deployment for the commit and host. Crow handles the deployment
with `.crow/alpha.yaml` and connects over SSH. The forced command fetches the commit into
`~/voice-debugger`, installs dependencies, restarts the user service, and checks the local
HTTP endpoint. On failure it restores the previous commit and dependencies and restarts
again. Deploys are serialized and a dirty checkout is refused. The checkout's
`.git/alpha-deploy.log` records successful deploys. The check assumes the default port 8793.

An alpha deploy replaces the code only: it does not touch the host's proxy routes or the
service's environment. Sign-in works only on a host that already routes the viewer inside the
Webapp's mount, as `deploy/traefik.yml` does, with a matching `WEBAPP_PATH` (see
[Authentication](../README.md#authentication)). Anywhere else the viewer answers 401 to everyone.

## One-time setup

- Enable Crow for this repository and configure its deployment webhook. Add deployment-event
  secrets `alpha_ssh_key`, `alpha_ssh_config` (hosts `sakura`, `penny`, and `hermie`, with
  `IdentityFile ~/.ssh/alpha`), and `alpha_known_hosts`.
- Create the three GitHub labels and set up each host's clean `~/voice-debugger` checkout,
  virtual environment, and user service as described in the main README. The SSH user must
  be able to access its user systemd instance and install Python dependencies.
- Install `deploy/voice-debugger-alpha` as `~/.local/bin/voice-debugger-alpha` on each host.
  Add `restrict,command="/absolute/path/to/.local/bin/voice-debugger-alpha" <public key>` to
  that user's `~/.ssh/authorized_keys`. Use a dedicated key for this forced command, and
  reinstall the script when it changes.
- The GitHub workflow uses `pull_request_target` from the default branch, so it must be merged
  before PR labels can trigger deployments. Changes to Crow secrets, host keys, and host setup
  are separate from merging this code.
