"""Tests for Cell Colony Networking."""

import asyncio
import pytest
from cell_colony import (
    Cell,
    CellInfo,
    CellState,
    Colony,
    DNA,
    DNA_TEMPLATES,
    Organelle,
    OrganelleType,
    run_simulation,
)


class TestOrganelle:
    def test_to_dict_roundtrip(self):
        org = Organelle(otype=OrganelleType.DATABASE, name="db-1", cpu_weight=1.5)
        d = org.to_dict()
        restored = Organelle.from_dict(d)
        assert restored.otype == OrganelleType.DATABASE
        assert restored.name == "db-1"
        assert restored.cpu_weight == 1.5

    def test_health_bounds(self):
        org = Organelle(otype=OrganelleType.WORKER, name="w-1", health=0.8)
        assert 0.0 <= org.health <= 1.0


class TestDNA:
    def test_to_dict_roundtrip(self):
        dna = DNA(role="compute", organelle_types=[OrganelleType.WORKER, OrganelleType.CACHE])
        d = dna.to_dict()
        restored = DNA.from_dict(d)
        assert restored.role == "compute"
        assert len(restored.organelle_types) == 2
        assert restored.organelle_types[0] == OrganelleType.WORKER

    def test_template_keys(self):
        assert set(DNA_TEMPLATES.keys()) == {"compute", "storage", "gateway", "monitor"}


class TestColony:
    def test_register_and_health(self):
        colony = Colony("test-colony", "cell-1")
        dna = DNA(role="compute", organelle_types=[OrganelleType.WORKER])
        info = CellInfo(
            cell_id="cell-1", hostname="h", ip="127.0.0.1", port=9000, dna=dna,
            state=CellState.HEALTHY, cpu_usage=30, mem_usage=40,
        )
        colony.register_cell(info)
        health = colony.colony_health()
        assert health["alive"] == 1
        assert health["dead"] == 0

    def test_mark_dead_and_mitosis_candidates(self):
        colony = Colony("test-colony", "cell-1")
        dna_dead = DNA(role="storage", organelle_types=[OrganelleType.DATABASE])
        dna_survivor = DNA(role="compute", organelle_types=[OrganelleType.WORKER])

        dead = CellInfo(cell_id="dead-1", hostname="h", ip="127.0.0.1", port=9001, dna=dna_dead, state=CellState.HEALTHY)
        survivor = CellInfo(cell_id="alive-1", hostname="h", ip="127.0.0.1", port=9002, dna=dna_survivor, state=CellState.HEALTHY, cpu_usage=20, mem_usage=30)

        colony.register_cell(dead)
        colony.register_cell(survivor)
        colony.mark_dead("dead-1")

        candidates = colony.get_mitosis_candidates("dead-1")
        assert "alive-1" in candidates
        health = colony.colony_health()
        assert health["pending_mitosis"] == 1


class TestCell:
    def test_boot_and_state(self):
        cell = Cell("test-cell", "monitor", 9999)
        assert cell.state == CellState.BOOTING
        assert len(cell.organelles) == len(DNA_TEMPLATES["monitor"].organelle_types)

    @pytest.mark.asyncio
    async def test_boot_sets_healthy(self):
        cell = Cell("test-cell", "monitor", 9999)
        await cell.boot()
        assert cell.state == CellState.HEALTHY

    @pytest.mark.asyncio
    async def test_die(self):
        cell = Cell("test-cell", "monitor", 9999)
        await cell.die()
        assert cell.state == CellState.DEAD


class TestSimulation:
    @pytest.mark.asyncio
    async def test_full_simulation_mitosis(self):
        """Test that mitosis happens after a cell dies."""
        result = await run_simulation(
            num_cells=4,
            kill_after=5,
            duration=20,
            seed=42,
        )
        assert result["total_cells"] == 4
        assert result["mitosis_detected"] is True
        assert result["alive"] >= 2
