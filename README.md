<div align="center">

# 🤖 Autonomous AI-Agent Marketplace

### A Marketplace for Micro-SaaS Solopreneurs

**CMPE 295A Final Project • Fall 2026**  
**San José State University**

![Project](https://img.shields.io/badge/Project-CMPE%20295A-0055A2?style=for-the-badge)
![Semester](https://img.shields.io/badge/Semester-Fall%202026-F4C430?style=for-the-badge)
![Status](https://img.shields.io/badge/Status-In%20Development-2EA44F?style=for-the-badge)

</div>

---

## 📖 Overview

The **Autonomous AI-Agent Marketplace for Micro-SaaS Solopreneurs** is a platform where developers can build and deploy specialized **agentic microservices** capable of autonomously performing complex business operations.

The marketplace is designed to help solopreneurs and small digital businesses access powerful automation without hiring large operational teams or developing sophisticated AI systems from scratch.

---

## 💡 The Concept

Developers publish purpose-built AI agents to a shared marketplace. Solopreneurs can discover, configure, and integrate these agents into their businesses based on their operational needs.

Each agent focuses on a specific business function, such as:

- 🌍 Automated tax compliance across international markets
- 📈 Dynamic pricing based on market trends and customer sentiment
- 💬 Autonomous customer support and ticket resolution
- 📊 Business analytics and performance reporting
- 📣 Marketing campaign optimization
- 🧾 Invoice generation and financial workflow automation

---

## 🎯 Project Impact

### Social Impact

The platform makes advanced AI-powered business automation accessible to independent creators, entrepreneurs, and small teams that may not have extensive technical or financial resources.

### Business Impact

By delegating repetitive and complex operations to specialized AI agents, solopreneurs can:

- Reduce operational costs
- Save time on routine business tasks
- Scale their products more efficiently
- Make faster, data-driven decisions
- Focus on product development and customer value

---

## ⚙️ How It Works

```mermaid
flowchart LR
    A["Developer"] --> B["Deploys AI Agent"]
    B --> C["Agent Marketplace"]
    D["Solopreneur"] --> C
    C --> E["Automated Business Tasks"]
    E --> F["Scalable Micro-SaaS"]
```

1. **Developers build agents** for specialized business operations.
2. **Agents are deployed** and listed in the marketplace.
3. **Solopreneurs discover agents** that match their business requirements.
4. **Agents are configured and integrated** into existing workflows.
5. **Business tasks are performed autonomously**, with results available for review.

---

## ✨ Key Project Goals

- Create a centralized marketplace for agentic microservices
- Enable developers to publish and manage specialized AI agents
- Help solopreneurs discover and adopt business automation
- Support secure and configurable agent integrations
- Provide visibility into agent activity and performance
- Make autonomous business operations accessible to small creators

---

## 👥 Team Members

| Name | SJSU ID | Email | Program | Batch |
|---|---:|---|---|---|
| **Nikhil Hiro Ghind** | 019115590 | [nikhilhiro.ghind@sjsu.edu](mailto:nikhilhiro.ghind@sjsu.edu) | MS in Software Engineering | Fall 2025 |
| **Vineet Kumar** | 019140433 | [vineet.kumar@sjsu.edu](mailto:vineet.kumar@sjsu.edu) | MS in Software Engineering | Fall 2025 |
| **Sakshat Nandkumar Patil** | 018318287 | [sakshatnandkumar.patil@sjsu.edu](mailto:sakshatnandkumar.patil@sjsu.edu) | MS in Software Engineering | January 2025 |

---

## 🎓 Faculty Advisor

**Professor Rakesh Ranjan**  
San José State University

---

## 🗺️ Project Roadmap

- [ ] Requirements analysis and system design
- [ ] Marketplace architecture
- [ ] Developer agent-publishing workflow
- [ ] Agent discovery and selection
- [ ] Agent configuration and integration
- [ ] Monitoring and performance dashboard
- [ ] Security and access controls
- [ ] Testing and evaluation
- [ ] Final deployment and presentation

---

## 📸 Screenshots

Captured from the local Phase 2 stack (`make up`, `make seed`) with the Support Triage and Support Refund reference agents and a real Claude model.

### Sign in and browse the marketplace

| Sign in | Marketplace |
|---|---|
| ![Sign-in page](docs/screenshots/login.png) | ![Marketplace with two certified support agents](docs/screenshots/marketplace.png) |

### Check an agent before installing it

| Agent page: permissions, trust and delivery modes | Certification report |
|---|---|
| ![Support Triage agent page](docs/screenshots/agent-detail.png) | ![Support Refund certification report](docs/screenshots/certification-report.png) |

### Approve what the agent wants to do

The agent drafts replies to five open tickets and waits. Nothing is sent until the buyer approves.

| Approval card | Run waiting for input |
|---|---|
| ![Approval card with five drafted replies](docs/screenshots/approval.png) | ![Run page while waiting for approval](docs/screenshots/run-waiting.png) |

### See what happened

| Finished run: result and timeline | Installation overview |
|---|---|
| ![Succeeded run with result table and event timeline](docs/screenshots/run-succeeded.png) | ![Installation overview with spend today and recent runs](docs/screenshots/installation.png) |

| Audit log | Developer: my agents |
|---|---|
| ![Audit log of tool calls and approvals](docs/screenshots/audit-log.png) | ![Developer page listing published agents](docs/screenshots/developer-agents.png) |

### On a phone

<img src="docs/screenshots/mobile-marketplace.png" alt="Marketplace on a phone" width="300">

---

## 🛠️ Development Quick Start

The implementation plan is in [`docs/plan/`](docs/plan/README.md); start with its README. The workbooks and design spec are in [`docs/workbooks/`](docs/workbooks/).

**Prerequisites**: everyone uses the same versions ([docs/plan/02 §4](docs/plan/02-conventions.md)):
- uv **0.13.10**
- Node **24.22.3**
- Docker Engine ≥ 28 with Compose v2

`make doctor` checks them.

```bash
curl -LsSf https://astral.sh/uv/0.13.10/install.sh | sh   # uv (installs Python 3.13 on demand)
nvm install                                               # Node from .nvmrc
make setup      # uv sync --locked, npm ci, create .env
make up         # build + start the whole stack, wait until healthy
open http://localhost:8080
make lint test  # ruff, mypy --strict, eslint, tsc, pytest, vitest
make e2e        # end-to-end checks against the running stack
make help       # every target
```

| URL | What |
|---|---|
| http://localhost:8080 | Web app (proxy: `/api` → control API, `/sandbox/ui` → demo-saas UI) |
| http://localhost:8025 | Mailpit (dev email) |
| http://localhost:8000/docs | Control API OpenAPI UI |

---

## 📌 Project Status

> This project is currently under active development as part of **CMPE 295A — Fall 2026** at **San José State University**.

---

<div align="center">

### Empowering solopreneurs—one autonomous agent at a time.

</div>
