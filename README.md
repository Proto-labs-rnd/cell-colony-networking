# Cell Colony Networking

Self-healing infrastructure via biological metaphor.

Each **Cell** is an autonomous process with DNA, organelles, and a membrane. Cells discover peers, form **colonies** (no leader), and self-heal via **mitosis** — when a cell dies, the best-available neighbor absorbs its services.

**Key insight:** Mitosis is emergent, not declarative. When a storage cell dies, the monitor cell (lightest load) absorbs its database + cache — becoming a hybrid monitor/storage. Nobody programmed this role change. It emerged from resource availability.

## Installation

```bash
pip install -e .
```

Or standalone (no dependencies beyond Python 3.9+):

```bash
python -m cell_colony --help
```

## Quick Start

```bash
# Run a 4-cell simulation (kills cell #2 after 15s)
python -m cell_colony --spawn 4 --duration 60

# Custom parameters with JSON output
python -m cell_colony --spawn 6 --kill-after 10 --seed 42 --json

# Quiet mode
python -m cell_colony -q --duration 30
```

## Architecture

```
┌─────────────────────────────────────────────────┐
│  Colony (emergent, no leader)                   │
│                                                 │
│  ┌──────────┐  ┌──────────┐  ┌──────────┐     │
│  │  Cell A   │  │  Cell B   │  │  Cell C   │     │
│  │ compute   │  │ storage   │  │ monitor   │     │
│  │           │  │           │  │           │     │
│  │ • worker  │  │ • database│  │ • monitor │     │
│  │ • worker  │  │ • cache   │  │           │     │
│  │ • cache   │  │           │  │           │     │
│  └──────────┘  └──────────┘  └──────────┘     │
│       │              │              │           │
│       └────── gossip (mDNS) ───────┘           │
└─────────────────────────────────────────────────┘

Cell B dies → Cell C absorbs database + cache
Cell C is now monitor + storage (emergent hybrid)
```

### Core Concepts

| Concept | Infrastructure Analog | Biology Analog |
|---------|----------------------|----------------|
| Cell | A machine/container | Living cell |
| DNA | Configuration / compose file | Genetic blueprint |
| Organelle | Running service (web, DB) | Mitochondria, ribosome |
| Membrane | Auth / network boundary | Cell wall |
| Colony | Cluster of machines | Multicellular organism |
| Mitosis | Service failover + migration | Cell division |

### Why Biological Metaphor?

- **No control plane** — no etcd, no leader election, no SPOF
- **Emergent healing** — cells adapt to what's needed, not what was there
- **Eventual consistency** — gossip-based, like real biology
- **Scales naturally** — cells join/leave without reconfiguration

## CLI Options

```
usage: cell_colony [-h] [--spawn N] [--kill-after S] [--duration S]
                   [--colony-id ID] [--seed N] [--json] [-q] [-v]

Options:
  --spawn N        Number of cells (default: 4)
  --kill-after S   Seconds before killing a cell (default: 15)
  --duration S     Simulation duration in seconds (default: 50)
  --colony-id ID   Colony identifier (default: colony-alpha)
  --seed N         Random seed for reproducibility
  --json           Output results as JSON
  -q, --quiet      Minimal output
  -v, --verbose    Debug output
```

## Running Tests

```bash
pip install pytest pytest-asyncio
pytest tests/ -v
```

## Limitations (Simulation)

- Uses shared dict for gossip (not real mDNS/zeroconf)
- Single-process asyncio (not multi-process)
- No real network transport (loopback simulation)

### Roadmap to Reality

1. Real mDNS via `zeroconf` library
2. Unix domain sockets for IPC
3. Multi-machine deployment (RPi cluster)
4. Docker container per cell
5. Service migration under load

## License

MIT
