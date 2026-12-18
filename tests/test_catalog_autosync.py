"""Sincronización automática del catálogo desde el worker."""
from sqlalchemy import select

from app.core.database import SessionLocal
from app.models.restock import RestockCatalogSync, RestockProduct
from app.services import catalog_autosync, restock_catalog
from app.services.restock_catalog import CatalogProduct, CatalogReadError, CatalogSnapshot


def fetch_with(*products):
    def fetch(query):
        return CatalogSnapshot(tuple(products), complete=query.updated_since is None)
    return fetch


def test_run_once_creates_and_updates_local_products(client):
    assert catalog_autosync.run_once(SessionLocal, fetch_with(CatalogProduct("7", "Crema de leche"))) == 1
    assert catalog_autosync.run_once(SessionLocal, fetch_with(CatalogProduct("7", "Crema de leche 200 ml"))) == 1
    assert catalog_autosync.run_once(SessionLocal, fetch_with(CatalogProduct("7", "Crema de leche 200 ml"))) == 0
    with SessionLocal() as db:
        row = db.scalar(select(RestockProduct).where(RestockProduct.external_id == "7"))
        assert row.name == "Crema de leche 200 ml"
        assert db.get(RestockCatalogSync, restock_catalog.SOURCE).last_success_at is not None


def test_run_once_without_connection_does_nothing(client, monkeypatch):
    monkeypatch.delenv("DYS_ARCA_CATALOG_URL", raising=False)
    monkeypatch.delenv("DYS_ARCA_CATALOG_TOKEN", raising=False)
    assert catalog_autosync.run_once(SessionLocal) is None
    with SessionLocal() as db:
        assert db.get(RestockCatalogSync, restock_catalog.SOURCE) is None


def test_failed_read_keeps_copy_and_records_error(client):
    catalog_autosync.run_once(SessionLocal, fetch_with(CatalogProduct("7", "Margarina")))

    def broken(query):
        raise CatalogReadError("Dulce y Salado no respondió.")

    assert catalog_autosync.run_once(SessionLocal, broken) is None
    with SessionLocal() as db:
        assert db.scalar(select(RestockProduct.name).where(RestockProduct.external_id == "7")) == "Margarina"
        assert "Dulce y Salado no respondió." in db.get(RestockCatalogSync, restock_catalog.SOURCE).last_error


def test_concurrent_sync_is_skipped(client):
    with SessionLocal() as holder:
        assert restock_catalog.lock_catalog(holder)
        assert catalog_autosync.run_once(SessionLocal, fetch_with(CatalogProduct("7", "Azúcar"))) is None
        holder.rollback()
    assert catalog_autosync.run_once(SessionLocal, fetch_with(CatalogProduct("7", "Azúcar"))) == 1


def test_scheduler_waits_startup_then_interval():
    now = [1000.0]
    calls = []
    scheduler = catalog_autosync.Scheduler(interval=900, clock=lambda: now[0], runner=lambda: calls.append(now[0]))
    assert scheduler() is False and calls == []
    now[0] += catalog_autosync.STARTUP_DELAY
    scheduler()
    assert calls == [now[0]]
    now[0] += 899
    scheduler()
    assert len(calls) == 1
    now[0] += 1
    scheduler()
    assert len(calls) == 2


def test_scheduler_disabled_with_zero(monkeypatch):
    monkeypatch.setenv("DYS_CATALOG_SYNC_MINUTES", "0")
    calls = []
    scheduler = catalog_autosync.Scheduler(clock=lambda: 10**9, runner=lambda: calls.append(1))
    scheduler()
    assert calls == []


def test_interval_from_environment(monkeypatch):
    monkeypatch.delenv("DYS_CATALOG_SYNC_MINUTES", raising=False)
    assert catalog_autosync.interval_seconds() == 15 * 60
    monkeypatch.setenv("DYS_CATALOG_SYNC_MINUTES", "5")
    assert catalog_autosync.interval_seconds() == 300
    monkeypatch.setenv("DYS_CATALOG_SYNC_MINUTES", "abc")
    assert catalog_autosync.interval_seconds() == 15 * 60
