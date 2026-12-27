# Single-server hosting (staging or small production)
One VM (4 vCPU, 8 GB, e.g. Hetzner CX32 or an EC2 t3.large) running the same docker-compose.yml.
1. Install Docker, Caddy (TLS), Doppler CLI.
2. `doppler run --config stg -- docker compose -f docker-compose.yml -f infra/vm/compose.override.yml up -d`
3. Caddy terminates TLS and exposes only `/webhook/*`; the n8n editor is reachable over Tailscale only.
4. Nightly `pg_dump` to object storage, 14-day retention. Unattended upgrades on.
Good for the first 2-6 weeks; move to the AWS layout when volume or uptime needs grow.
