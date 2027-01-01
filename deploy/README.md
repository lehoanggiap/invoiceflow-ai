# InvoiceFlow deployment

Deployment is disabled by default. Local checks use a mocked AWS provider.

```sh
terraform -chdir=deploy init
terraform -chdir=deploy validate
terraform -chdir=deploy test
```

## One-time setup for a future deployment

1. In `deploy/terraform.tfvars`, set `admin_ipv4` to your public IPv4 address and `public_key_path` to your SSH public key path. Review `terraform -chdir=deploy plan` before applying. Applying creates a paid Ubuntu Lightsail instance in `us-east-1`. Keep the state private. Back up PostgreSQL before releases.
2. Connect as `ubuntu` at the Terraform output IP after verifying the server fingerprint. Wait for `cloud-init status --wait`, then reconnect for Docker group membership. Put the production settings from the [configuration guide](../CONFIGURATION.md#single-server-setup) in `/opt/invoiceflow/.env` with mode 600. Use `INVOICEFLOW_URL=https://invoices.example.com` and update any OAuth redirect URIs.
3. Create a [remotely managed tunnel](https://developers.cloudflare.com/tunnel/) and protect both hostnames with Cloudflare Access before publishing routes. Allow reviewers on `invoices.example.com` → `http://127.0.0.1:8040`. For `deploy.example.com` → `ssh://127.0.0.1:22`, use a Service Auth policy limited to a dedicated [service token](https://developers.cloudflare.com/cloudflare-one/access-controls/service-credentials/service-tokens/). Replace both example names with your domain.
4. Copy `tunnel.yaml` to `/opt/invoiceflow`. In that directory, store `TUNNEL_TOKEN` separately in `.env.tunnel` with mode 600. Run `docker compose --env-file .env.tunnel -f tunnel.yaml up -d`. The connector runs independently of app releases.
5. Add a dedicated deployment public key to `ubuntu`'s authorized keys with the `restrict` option. This account has Docker access. Limit the GitHub `production` environment to trusted main branch releases.

## GitHub Actions

| Setting | Value |
|---|---|
| Repository variable `SSH_HOST` | Deployment hostname, e.g. `deploy.example.com` |
| Environment secret `SSH_PRIVATE_KEY` | Dedicated deployment private key |
| Environment secret `SSH_HOST_KEY` | Verified contents of the server's `/etc/ssh/ssh_host_ed25519_key.pub` |
| Environment secrets `CF_ACCESS_CLIENT_ID` and `CF_ACCESS_CLIENT_SECRET` | Service token credentials |

Set repository variable `DEPLOY_ENABLED=true` only when ready. A successful main push or manual main run sends the commit-tagged image over SSH. Failed health checks trigger a retry with the previous image and Compose files. Database changes remain in place. Monitor disk usage and remove obsolete images after the rollback window.
