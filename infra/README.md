# infra/ (owner: VK)

| Dir | Contents | Phase |
|---|---|---|
| `docker/` | shared Python service Dockerfile | P1 |
| `caddy/` | dev edge proxy | P1 |
| `terraform/` | AWS VPC + EC2 + S3 for staging | P3 |
| `k3s/` | k3s config, registry mirror, gVisor containerd template, install script | P3 |
| `helm/agentmkt/` | Helm chart for staging (k3s) | P3 |
| `observability/` | OTel collector, Prometheus, Grafana dashboards | P3 |
