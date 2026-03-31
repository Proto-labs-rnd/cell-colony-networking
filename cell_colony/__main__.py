#!/usr/bin/env python3
"""
Cell Colony Networking — Self-Healing Infrastructure via Biological Metaphor
==============================================================================

Each Cell is an autonomous process. Cells discover peers, form colonies,
share resources, and self-heal via mitosis when a cell dies.

Architecture:
  Cell       — independent unit with DNA, organelles, membrane
  Colony     — emergent group of compatible cells (no leader)
  Mitosis    — dead cell's services absorbed by best-available neighbor
  Organelle  — a running service inside a cell
  DNA        — blueprint defining what a cell should run

Key insight: Mitosis is emergent. When a storage cell dies, the monitor
cell (lightest load) absorbs its database + cache — becoming a hybrid.
Nobody programmed this role change. It emerged from resource availability.

Usage:
  python -m cell_colony --spawn 4 --duration 60
  python -m cell_colony --help
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import os
import random
import signal
import socket
import sys
import time
import uuid
from dataclasses import dataclass, field, asdict
from enum import Enum
from typing import Any, Optional

__all__ = [
    "Cell",
    "CellState",
    "Colony",
    "DNA",
    "DNA_TEMPLATES",
    "Organelle",
    "OrganelleType",
    "run_simulation",
]

# ---------------------------------------------------------------------------
# Logging
# ---------------------------------------------------------------------------

def get_logger(name: str = "colony") -> logging.Logger:
    """Get a configured logger."""
    logger = logging.getLogger(name)
    if not logger.handlers:
        handler = logging.StreamHandler()
        handler.setFormatter(
            logging.Formatter("%(asctime)s [%(name)s] %(levelname)s: %(message)s", datefmt="%H:%M:%S")
        )
        logger.addHandler(handler)
        logger.setLevel(logging.INFO)
    return logger


log = get_logger()

# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------

DEFAULT_COLONY_ID = "colony-alpha"
HEARTBEAT_TIMEOUT_S = 10.0
GOSSIP_INTERVAL_S = 3.0
LOAD_INTERVAL_S = 2.0
MITOSIS_HEALTH_PENALTY = 0.2  # organelle health penalty after mitosis


class CellState(Enum):
    """Lifecycle states of a cell."""
    BOOTING = "booting"
    HEALTHY = "healthy"
    STRESSED = "stressed"
    DYING = "dying"
    DEAD = "dead"


class OrganelleType(Enum):
    """Types of services a cell can run."""
    WEB_SERVER = "web_server"
    DATABASE = "database"
    CACHE = "cache"
    WORKER = "worker"
    MONITOR = "monitor"


# ---------------------------------------------------------------------------
# Data Structures
# ---------------------------------------------------------------------------

@dataclass
class Organelle:
    """A running service inside a cell."""
    otype: OrganelleType
    name: str
    cpu_weight: float = 1.0
    mem_weight: float = 1.0
    health: float = 1.0
    started_at: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["otype"] = self.otype.value
        return d

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "Organelle":
        return cls(
            otype=OrganelleType(d["otype"]),
            name=d["name"],
            cpu_weight=d.get("cpu_weight", 1.0),
            mem_weight=d.get("mem_weight", 1.0),
            health=d.get("health", 1.0),
            started_at=d.get("started_at", 0.0),
        )


@dataclass
class DNA:
    """Cell's genetic blueprint — what it should run."""
    role: str
    organelle_types: list[OrganelleType] = field(default_factory=list)
    max_cpu: float = 100.0
    max_mem: float = 100.0
    colony_id: str = DEFAULT_COLONY_ID
    replication_priority: int = 1

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["organelle_types"] = [o.value if isinstance(o, OrganelleType) else o for o in self.organelle_types]
        return d

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "DNA":
        return cls(
            role=d.get("role", "compute"),
            organelle_types=[OrganelleType(o) for o in d.get("organelle_types", [])],
            max_cpu=d.get("max_cpu", 100.0),
            max_mem=d.get("max_mem", 100.0),
            colony_id=d.get("colony_id", DEFAULT_COLONY_ID),
            replication_priority=d.get("replication_priority", 1),
        )


@dataclass
class CellInfo:
    """Broadcast identity of a cell."""
    cell_id: str
    hostname: str
    ip: str
    port: int
    dna: DNA
    state: CellState = CellState.BOOTING
    cpu_usage: float = 0.0
    mem_usage: float = 0.0
    organelles: list[Organelle] = field(default_factory=list)
    last_heartbeat: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["state"] = self.state.value
        d["dna"] = self.dna.to_dict()
        d["organelles"] = [o.to_dict() for o in self.organelles]
        return d

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> Optional["CellInfo"]:
        try:
            return cls(
                cell_id=d["cell_id"],
                hostname=d.get("hostname", "unknown"),
                ip=d.get("ip", "127.0.0.1"),
                port=d.get("port", 0),
                dna=DNA.from_dict(d.get("dna", {})),
                state=CellState(d.get("state", "booting")),
                cpu_usage=d.get("cpu_usage", 0.0),
                mem_usage=d.get("mem_usage", 0.0),
                organelles=[Organelle.from_dict(o) for o in d.get("organelles", [])],
                last_heartbeat=d.get("last_heartbeat", 0.0),
            )
        except (KeyError, ValueError) as e:
            log.debug("Failed to parse cell info: %s", e)
            return None


# ---------------------------------------------------------------------------
# DNA Templates
# ---------------------------------------------------------------------------

DNA_TEMPLATES: dict[str, DNA] = {
    "compute": DNA(
        role="compute",
        organelle_types=[OrganelleType.WORKER, OrganelleType.WORKER, OrganelleType.CACHE],
        max_cpu=80.0,
        max_mem=60.0,
        replication_priority=1,
    ),
    "storage": DNA(
        role="storage",
        organelle_types=[OrganelleType.DATABASE, OrganelleType.CACHE],
        max_cpu=40.0,
        max_mem=90.0,
        replication_priority=2,
    ),
    "gateway": DNA(
        role="gateway",
        organelle_types=[OrganelleType.WEB_SERVER, OrganelleType.MONITOR],
        max_cpu=50.0,
        max_mem=30.0,
        replication_priority=1,
    ),
    "monitor": DNA(
        role="monitor",
        organelle_types=[OrganelleType.MONITOR],
        max_cpu=20.0,
        max_mem=20.0,
        replication_priority=3,
    ),
}


# ---------------------------------------------------------------------------
# Colony — the emergent group (no leader)
# ---------------------------------------------------------------------------

class Colony:
    """
    Tracks known cells and colony-wide state.
    Each cell maintains its own view — eventual consistency via gossip.
    """

    def __init__(self, colony_id: str, owner_cell_id: str) -> None:
        self.colony_id = colony_id
        self.owner_cell_id = owner_cell_id
        self.cells: dict[str, CellInfo] = {}
        self.history: list[dict[str, Any]] = []
        self.dead_cells_dna: dict[str, DNA] = {}

    def register_cell(self, info: CellInfo) -> None:
        old = self.cells.get(info.cell_id)
        self.cells[info.cell_id] = info
        if old is None:
            self._log_event("cell_joined", cell_id=info.cell_id, role=info.dna.role)
        elif old.state != info.state:
            self._log_event("state_change", cell_id=info.cell_id,
                            old=old.state.value, new=info.state.value)

    def mark_dead(self, cell_id: str) -> None:
        if cell_id in self.cells:
            cell = self.cells[cell_id]
            if cell.dna:
                self.dead_cells_dna[cell_id] = cell.dna
            cell.state = CellState.DEAD
            self._log_event("cell_died", cell_id=cell_id, role=cell.dna.role)

    def get_mitosis_candidates(self, dead_cell_id: str) -> list[str]:
        if dead_cell_id not in self.dead_cells_dna:
            return []
        dead_dna = self.dead_cells_dna[dead_cell_id]
        candidates: list[tuple[str, float]] = []
        for cid, cell in self.cells.items():
            if cid == dead_cell_id or cell.state in (CellState.DEAD, CellState.DYING):
                continue
            score = 0.0
            if cell.dna.role == dead_dna.role:
                score += 50
            score += (100 - cell.cpu_usage) * 0.3
            score += (100 - cell.mem_usage) * 0.3
            score -= dead_dna.replication_priority * 10
            candidates.append((cid, score))
        candidates.sort(key=lambda x: -x[1])
        return [cid for cid, _ in candidates]

    def colony_health(self) -> dict[str, Any]:
        alive = [c for c in self.cells.values() if c.state not in (CellState.DEAD, CellState.DYING)]
        dead = [c for c in self.cells.values() if c.state == CellState.DEAD]
        total_cpu = sum(c.cpu_usage for c in alive) if alive else 0
        total_mem = sum(c.mem_usage for c in alive) if alive else 0
        return {
            "colony_id": self.colony_id,
            "alive": len(alive),
            "dead": len(dead),
            "total_cells": len(self.cells),
            "avg_cpu": round(total_cpu / len(alive), 1) if alive else 0,
            "avg_mem": round(total_mem / len(alive), 1) if alive else 0,
            "pending_mitosis": len(self.dead_cells_dna),
        }

    def _log_event(self, event_type: str, **kwargs: Any) -> None:
        self.history.append({"ts": time.time(), "event": event_type, **kwargs})


# ---------------------------------------------------------------------------
# Cell — the core autonomous unit
# ---------------------------------------------------------------------------

class Cell:
    """
    A living cell in the colony.

    - Has DNA (blueprint)
    - Runs organelles (services)
    - Discovers neighbors via gossip (simulated mDNS)
    - Can perform mitosis (absorb dead cell's organelles)
    """

    def __init__(self, cell_id: str, role: str, port: int, colony_id: str = DEFAULT_COLONY_ID) -> None:
        tmpl = DNA_TEMPLATES.get(role, DNA_TEMPLATES["compute"])
        self.cell_id = cell_id
        self.dna = DNA(
            role=tmpl.role,
            organelle_types=tmpl.organelle_types[:],
            max_cpu=tmpl.max_cpu,
            max_mem=tmpl.max_mem,
            colony_id=colony_id,
            replication_priority=tmpl.replication_priority,
        )
        self.hostname = socket.gethostname()
        self.ip = "127.0.0.1"
        self.port = port
        self.state = CellState.BOOTING
        self.cpu_usage = random.uniform(10, 30)
        self.mem_usage = random.uniform(15, 35)
        self.organelles: list[Organelle] = []
        self.colony = Colony(self.dna.colony_id, self.cell_id)
        self.last_gossip = 0.0
        self._spawn_organelles_from_dna()

    def _spawn_organelles_from_dna(self) -> None:
        for i, otype in enumerate(self.dna.organelle_types):
            self.organelles.append(Organelle(
                otype=otype,
                name=f"{otype.value}-{self.cell_id[:8]}-{i}",
                cpu_weight=random.uniform(0.5, 2.0),
                mem_weight=random.uniform(0.5, 2.0),
                health=1.0,
                started_at=time.time(),
            ))

    @property
    def info(self) -> CellInfo:
        return CellInfo(
            cell_id=self.cell_id,
            hostname=self.hostname,
            ip=self.ip,
            port=self.port,
            dna=self.dna,
            state=self.state,
            cpu_usage=round(self.cpu_usage, 1),
            mem_usage=round(self.mem_usage, 1),
            organelles=list(self.organelles),
            last_heartbeat=time.time(),
        )

    async def boot(self) -> None:
        log.info("[%s] Booting as %s cell...", self.cell_id, self.dna.role)
        self.state = CellState.HEALTHY
        self.colony.register_cell(self.info)
        log.info("[%s] Ready. Organelles: %s", self.cell_id, [o.name for o in self.organelles])

    async def simulate_load(self) -> None:
        while self.state not in (CellState.DEAD, CellState.DYING):
            base_cpu = sum(o.cpu_weight * o.health for o in self.organelles) * 10
            base_mem = sum(o.mem_weight * o.health for o in self.organelles) * 8
            self.cpu_usage = max(5, min(95, base_cpu + random.uniform(-10, 10)))
            self.mem_usage = max(5, min(95, base_mem + random.uniform(-8, 8)))
            if self.cpu_usage > 80 or self.mem_usage > 80:
                self.state = CellState.STRESSED
            else:
                self.state = CellState.HEALTHY
            for org in self.organelles:
                org.health = max(0.1, min(1.0, org.health + random.uniform(-0.05, 0.03)))
            self.colony.register_cell(self.info)
            await asyncio.sleep(LOAD_INTERVAL_S)

    async def gossip_loop(self, peers: dict[str, dict[str, Any]]) -> None:
        while self.state not in (CellState.DEAD, CellState.DYING):
            for peer_id, peer_info_dict in list(peers.items()):
                if peer_id == self.cell_id:
                    continue
                peer_info = CellInfo.from_dict(peer_info_dict)
                if not peer_info or peer_info.dna.colony_id != self.dna.colony_id:
                    continue

                peer_already_dead = peer_id in self.colony.dead_cells_dna
                was_alive = (peer_id not in self.colony.cells) or (
                    self.colony.cells[peer_id].state not in (CellState.DEAD, CellState.DYING)
                )

                self.colony.register_cell(peer_info)

                if not peer_already_dead and was_alive:
                    is_dead = (
                        peer_info.state == CellState.DEAD
                        or (time.time() - peer_info.last_heartbeat > HEARTBEAT_TIMEOUT_S)
                    )
                    if is_dead:
                        log.warning("[%s] Detected dead peer: %s", self.cell_id, peer_id)
                        self.colony.mark_dead(peer_id)
                        await self._attempt_mitosis(peer_id)

            peers[self.cell_id] = self.info.to_dict()
            self.last_gossip = time.time()
            await asyncio.sleep(GOSSIP_INTERVAL_S)

    async def _attempt_mitosis(self, dead_cell_id: str) -> None:
        candidates = self.colony.get_mitosis_candidates(dead_cell_id)
        if not candidates or candidates[0] != self.cell_id:
            return

        dead_dna = self.colony.dead_cells_dna.get(dead_cell_id)
        if not dead_dna:
            return

        log.info("[%s] MITOSIS: Absorbing %s's organelles", self.cell_id, dead_cell_id)
        for otype in dead_dna.organelle_types:
            self.organelles.append(Organelle(
                otype=otype,
                name=f"{otype.value}-mitosis-{self.cell_id[:8]}-{len(self.organelles)}",
                cpu_weight=random.uniform(0.5, 2.0),
                mem_weight=random.uniform(0.5, 2.0),
                health=1.0 - MITOSIS_HEALTH_PENALTY,
                started_at=time.time(),
            ))
        for ot in dead_dna.organelle_types:
            if ot not in self.dna.organelle_types:
                self.dna.organelle_types.append(ot)
        self.colony.dead_cells_dna.pop(dead_cell_id, None)
        log.info("[%s] Mitosis complete. Now running %d organelles", self.cell_id, len(self.organelles))

    async def die(self) -> None:
        log.info("[%s] Dying...", self.cell_id)
        self.state = CellState.DYING
        await asyncio.sleep(0.5)
        self.state = CellState.DEAD


# ---------------------------------------------------------------------------
# Monitor
# ---------------------------------------------------------------------------

async def monitor_colony(peers: dict[str, dict[str, Any]], duration: int = 60) -> None:
    start = time.time()
    while time.time() - start < duration:
        alive = dead = 0
        total_cpu = total_mem = total_organelles = 0
        cells_info: list[dict[str, Any]] = []

        for cid, info in peers.items():
            state = info.get("state", "unknown")
            if state == "dead":
                dead += 1
            else:
                alive += 1
            total_cpu += info.get("cpu_usage", 0)
            total_mem += info.get("cpu_usage", 0)
            total_organelles += len(info.get("organelles", []))
            cells_info.append({
                "id": cid[:12],
                "role": info.get("dna", {}).get("role", "?"),
                "state": state,
                "cpu": info.get("cpu_usage", 0),
                "mem": info.get("mem_usage", 0),
                "organelles": len(info.get("organelles", [])),
            })

        avg_cpu = round(total_cpu / max(alive, 1), 1)
        print(f"\n{'='*60}")
        print(f"  COLONY STATUS  t+{int(time.time() - start)}s")
        print(f"{'='*60}")
        print(f"  Cells: {alive} alive / {dead} dead / {alive+dead} total")
        print(f"  Resources: CPU {avg_cpu}% avg")
        print(f"  Organelles: {total_organelles} total")
        print(f"{'-'*60}")
        for c in sorted(cells_info, key=lambda x: x["id"]):
            icon = {"healthy": "+", "stressed": "~", "dead": "X"}.get(c["state"], "?")
            print(f"  [{icon}] {c['id']}  {c['role']:>8}  CPU:{c['cpu']:5.1f}%  MEM:{c['mem']:5.1f}%  orgs:{c['organelles']}")
        print(f"{'='*60}\n")
        await asyncio.sleep(5)


# ---------------------------------------------------------------------------
# Simulation
# ---------------------------------------------------------------------------

async def run_simulation(
    num_cells: int = 4,
    kill_after: float = 15.0,
    duration: float = 50.0,
    colony_id: str = DEFAULT_COLONY_ID,
    seed: Optional[int] = None,
) -> dict[str, Any]:
    """
    Run a full colony simulation.

    Args:
        num_cells: Number of cells to spawn.
        kill_after: Seconds before killing a cell.
        duration: Total simulation duration in seconds.
        colony_id: Colony identifier for grouping.
        seed: Random seed for reproducibility.

    Returns:
        Dict with simulation results including mitosis detection.
    """
    if seed is not None:
        random.seed(seed)

    roles = list(DNA_TEMPLATES.keys())
    peer_registry: dict[str, dict[str, Any]] = {}

    cells: list[Cell] = []
    for i in range(num_cells):
        role = roles[i % len(roles)]
        cell_id = f"cell-{uuid.uuid4().hex[:8]}"
        cell = Cell(cell_id, role, 9000 + i, colony_id=colony_id)
        cells.append(cell)

    log.info("Spawning colony with %d cells...", num_cells)
    log.info("Roles: %s", [c.dna.role for c in cells])

    for cell in cells:
        await cell.boot()

    tasks = []
    for cell in cells:
        tasks.append(asyncio.create_task(cell.simulate_load()))
        tasks.append(asyncio.create_task(cell.gossip_loop(peer_registry)))

    monitor_task = asyncio.create_task(monitor_colony(peer_registry, int(duration)))

    victim = cells[1] if len(cells) > 1 else cells[0]

    async def delayed_kill() -> None:
        await asyncio.sleep(kill_after)
        log.info("KILLING %s (%s)...", victim.cell_id, victim.dna.role)
        if victim.cell_id in peer_registry:
            peer_registry[victim.cell_id]["state"] = "dead"
            peer_registry[victim.cell_id]["last_heartbeat"] = 0
        await victim.die()

    kill_task = asyncio.create_task(delayed_kill())
    await asyncio.sleep(duration)

    # Build result
    mitosis_detected = False
    surviving = [c for c in cells if c.state != CellState.DEAD]
    for survivor in surviving:
        original_count = len(DNA_TEMPLATES[survivor.dna.role].organelle_types)
        if len(survivor.organelles) > original_count:
            mitosis_detected = True

    result = {
        "total_cells": num_cells,
        "alive": len(surviving),
        "dead": num_cells - len(surviving),
        "mitosis_detected": mitosis_detected,
        "victim_role": victim.dna.role,
        "cells": [
            {
                "id": c.cell_id[:12],
                "role": c.dna.role,
                "state": c.state.value,
                "organelles": len(c.organelles),
            }
            for c in cells
        ],
        "history": cells[0].colony.history[-10:] if cells[0].colony.history else [],
    }

    print("\n" + "=" * 60)
    print("  SIMULATION COMPLETE")
    print("=" * 60)
    for cell in cells:
        status = "ALIVE" if cell.state != CellState.DEAD else "DEAD"
        print(f"  {cell.cell_id[:12]} ({cell.dna.role:>8}) — {status}  orgs:{len(cell.organelles)}")
    if mitosis_detected:
        print(f"\n  MITOSIS DETECTED: colony self-healed!")
    print("=" * 60)

    for t in tasks + [monitor_task, kill_task]:
        t.cancel()
    await asyncio.gather(*tasks, return_exceptions=True)
    await asyncio.gather(monitor_task, kill_task, return_exceptions=True)

    return result


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def main() -> None:
    parser = argparse.ArgumentParser(
        description="Cell Colony Networking — Self-healing infrastructure simulation",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  python -m cell_colony --spawn 4 --duration 60
  python -m cell_colony --spawn 6 --kill-after 10 --seed 42
  python -m cell_colony --json > result.json
        """,
    )
    parser.add_argument("--spawn", type=int, default=4, help="Number of cells to spawn (default: 4)")
    parser.add_argument("--kill-after", type=float, default=15, help="Seconds before killing a cell (default: 15)")
    parser.add_argument("--duration", type=float, default=50, help="Simulation duration in seconds (default: 50)")
    parser.add_argument("--colony-id", type=str, default=DEFAULT_COLONY_ID, help="Colony identifier")
    parser.add_argument("--seed", type=int, default=None, help="Random seed for reproducibility")
    parser.add_argument("--json", action="store_true", help="Output results as JSON")
    parser.add_argument("-q", "--quiet", action="store_true", help="Minimal output")
    parser.add_argument("-v", "--verbose", action="store_true", help="Debug output")
    args = parser.parse_args()

    if args.verbose:
        log.setLevel(logging.DEBUG)
    elif args.quiet:
        log.setLevel(logging.WARNING)

    result = asyncio.run(run_simulation(
        num_cells=args.spawn,
        kill_after=args.kill_after,
        duration=args.duration,
        colony_id=args.colony_id,
        seed=args.seed,
    ))

    if args.json:
        print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
