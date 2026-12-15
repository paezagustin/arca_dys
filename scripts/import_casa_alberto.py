"""Cron explícito para Casa Alberto. Nunca se ejecuta al iniciar la aplicación."""
import argparse
from dataclasses import dataclass
import json
import os
import sys

from scripts.suppliers import casa_alberto

MAX_SESSION = 128 * 1024


def _supplier_by_name():
    from sqlalchemy import select
    from app.core.database import SessionLocal
    from app.models.business import Supplier
    from app.services.supplier_costs import is_alberto
    from app.services.supplier_price_download import DownloadConfiguration

    with SessionLocal() as db:
        active = db.scalars(select(Supplier).where(Supplier.active))
        ids = [supplier.id for supplier in active if is_alberto(supplier)]
    if len(ids) != 1:
        raise DownloadConfiguration("Se requiere un único proveedor activo Cotillón Alberto.")
    return ids[0]


@dataclass(frozen=True)
class AlbertoSettings:
    kind: str
    supplier_id: int
    user_id: int

    @classmethod
    def from_env(cls, kind):
        from app.services.supplier_price_download import DownloadConfiguration

        def identifier(name):
            value = os.getenv(name, "").strip()
            return int(value) if value.isascii() and value.isdecimal() and len(value) <= 10 and int(value) <= 2147483647 else 0

        supplier_id = identifier("CASA_ALBERTO_SUPPLIER_ID")
        if not os.getenv("CASA_ALBERTO_SUPPLIER_ID", "").strip():
            supplier_id = _supplier_by_name()
        elif not supplier_id:
            raise DownloadConfiguration("Revisá CASA_ALBERTO_SUPPLIER_ID.")
        return cls(kind, supplier_id, identifier("SUPPLIER_CSV_USER_ID"))


def _register(db, settings, attempt, workbook):
    from app.services.alberto_import import register_workbook
    register_workbook(db, attempt, workbook, user_id=settings.user_id, kind=settings.kind)


def _import(kind, cookies, renewed):
    from app.services.supplier_price_download import DownloadConfiguration, SUCCESS, run_download

    def fetch(config):
        if cookies is None:
            return casa_alberto.download(config.kind)
        return casa_alberto.saved_session(cookies, renewed, kind=config.kind)

    try:
        state = run_download(AlbertoSettings.from_env(kind), fetch=fetch, register=_register)
    except DownloadConfiguration as error:
        print(f"configuration_error · {error}", file=sys.stderr)
        return 1
    if state not in SUCCESS:
        _report(state)
        return 1
    print(f"Casa Alberto · {state}", file=sys.stderr)
    return 0


def _report(state):
    message = "Sesión vencida. Volvé a iniciar sesión a mano." if state == "authentication_required" else ""
    print(f"Casa Alberto · {state} {message}".rstrip(), file=sys.stderr)


def _read_session():
    raw = sys.stdin.buffer.read(MAX_SESSION + 1)
    if len(raw) <= MAX_SESSION:
        try:
            cookies = json.loads(raw)
            if isinstance(cookies, list):
                return cookies
        except (ValueError, RecursionError):
            pass
    # Un archivo inválido tampoco debe activar el login ni omitir el intento en Descargas.
    return []


def main(argv=None):
    parser = argparse.ArgumentParser(description="Descarga y registra listas de Cotillón Alberto.")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--kind", choices=("cambios", "precios"))
    mode.add_argument("--keepalive", action="store_true")
    parser.add_argument("--session-stdin", action="store_true")
    args = parser.parse_args(argv)
    if args.keepalive and not args.session_stdin:
        parser.error("--keepalive requiere --session-stdin")
    renewed = []
    try:
        cookies = _read_session() if args.session_stdin else None
        if args.keepalive:
            casa_alberto.saved_session(cookies, renewed)
            return 0
        return _import(args.kind, cookies, renewed)
    except casa_alberto.DownloadProblem as error:
        _report(error.state)
        return 1
    except Exception:
        print("No se pudo procesar la sesión o registrar la lista de Casa Alberto.", file=sys.stderr)
        return 1
    finally:
        if renewed:
            print(json.dumps(renewed, ensure_ascii=True, allow_nan=False))


if __name__ == "__main__":
    raise SystemExit(main())
