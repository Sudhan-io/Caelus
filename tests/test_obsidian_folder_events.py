"""Folder-level filesystem events must reach the Obsidian sync coordinator."""

from __future__ import annotations

import asyncio
import shutil
from pathlib import Path
from typing import Iterator, Tuple

import pytest
from watchdog.events import (
    DirCreatedEvent,
    DirDeletedEvent,
    DirModifiedEvent,
    DirMovedEvent,
    FileDeletedEvent,
)

from caelus.config import MemoryConfig, ObsidianConfig
from caelus.memory.obsidian import ObsidianVault
from caelus.memory.obsidian_watcher import ObsidianSyncCoordinator, _ObsidianWatchHandler
from caelus.memory.sqlite_store import SQLiteMemoryStore

Setup = Tuple[Path, SQLiteMemoryStore, ObsidianSyncCoordinator]


@pytest.fixture
def synced(tmp_path: Path) -> Iterator[Setup]:
    """A vault with one note at the root and one in a folder, both already indexed."""
    vault_dir = tmp_path / "vault"
    (vault_dir / "Work").mkdir(parents=True)
    (vault_dir / ".trash").mkdir()
    (vault_dir / "home.md").write_text("# Home\nRoot note.\n", encoding="utf-8")
    (vault_dir / "Work" / "plan.md").write_text("# Plan\nFolder note.\n", encoding="utf-8")

    store = SQLiteMemoryStore(MemoryConfig(db_path=str(tmp_path / "folders.db")))
    vault = ObsidianVault(vault_dir, config=ObsidianConfig(enabled=True, vault_path=vault_dir))
    coord = ObsidianSyncCoordinator(vault=vault, store=store, sync_mode="auto_watch", debounce_ms=5000)
    asyncio.run(coord.sync_now())
    assert store.get_kg_node_sync("plan") is not None
    assert coord._force_full_scan is False
    yield vault.vault_path, store, coord
    asyncio.run(coord.stop())
    store.close()


# On Windows, watchdog cannot tell what was removed and reports a deleted folder as a file.
@pytest.mark.parametrize("event_type", [DirDeletedEvent, FileDeletedEvent])
def test_deleted_folder_prunes_its_notes(synced: Setup, event_type: type) -> None:
    vault_dir, store, coord = synced
    shutil.rmtree(vault_dir / "Work")
    _ObsidianWatchHandler(coord).dispatch(event_type(str(vault_dir / "Work")))

    assert coord._force_full_scan is True
    asyncio.run(coord.sync_now())
    assert store.get_kg_node_sync("plan") is None
    assert store.get_kg_node_sync("home") is not None


def test_moved_folder_is_rescanned(synced: Setup) -> None:
    vault_dir, store, coord = synced
    (vault_dir / "Work").rename(vault_dir / "Archive")
    _ObsidianWatchHandler(coord).dispatch(
        DirMovedEvent(str(vault_dir / "Work"), str(vault_dir / "Archive"))
    )

    assert coord._force_full_scan is True
    asyncio.run(coord.sync_now())
    node = store.get_kg_node_sync("plan")
    assert node is not None
    assert node["vault_rel_path"] == "Archive/plan.md"


def test_unrelated_events_do_not_trigger_a_sync(synced: Setup) -> None:
    vault_dir, _, coord = synced
    handler = _ObsidianWatchHandler(coord)
    for event in (
        DirModifiedEvent(str(vault_dir / "Work")),
        DirCreatedEvent(str(vault_dir / "Empty")),
        DirDeletedEvent(str(vault_dir / ".trash")),
        DirDeletedEvent(str(vault_dir / ".trash" / "old")),
        FileDeletedEvent(str(vault_dir / "Work" / "diagram.png")),
        FileDeletedEvent(str(vault_dir / "Wor")),
    ):
        handler.dispatch(event)

    assert coord._force_full_scan is False
    assert coord._debounce_timer is None


@pytest.mark.asyncio
async def test_live_folder_moved_out_of_and_into_the_vault(tmp_path: Path) -> None:
    vault_dir = tmp_path / "vault"
    outside = tmp_path / "outside"
    (vault_dir / "Work").mkdir(parents=True)
    (vault_dir / "Work" / "plan.md").write_text("# Plan\nFolder note.\n", encoding="utf-8")

    store = SQLiteMemoryStore(MemoryConfig(db_path=str(tmp_path / "live.db")))
    vault = ObsidianVault(vault_dir, config=ObsidianConfig(enabled=True, vault_path=vault_dir))
    coord = ObsidianSyncCoordinator(vault=vault, store=store, sync_mode="auto_watch", debounce_ms=60)

    async def wait_until_indexed(expected: bool) -> bool:
        for _ in range(40):
            if (store.get_kg_node_sync("plan") is not None) is expected:
                return True
            await asyncio.sleep(0.08)
        return False

    try:
        await coord.sync_now()
        assert coord.start() is True
        (vault_dir / "Work").rename(outside)
        assert await wait_until_indexed(False)
        outside.rename(vault_dir / "Work")
        assert await wait_until_indexed(True)
    finally:
        await coord.stop()
        store.close()
