"""Cron explícito para Casa Alberto. Nunca se ejecuta al iniciar la aplicación."""
import argparse
from dataclasses import dataclass
import os
import sys

from app.services.alberto_import import register_workbook
from app.services.supplier_price_download import DownloadConfiguration, SUCCESS, run_download
from scripts.suppliers import casa_alberto


@dataclass(frozen=True)
class AlbertoSettings:
    kind: str
    supplier_id: int
    user_id: int

    @classmethod
    def from_env(cls, kind):
        def identifier(name):
            value = os.getenv(name, "").strip()
            return int(value) if value.isascii() and value.isdecimal() and len(value) <= 10 and int(value) <= 2147483647 else 0

        supplier_id = identifier("CASA_ALBERTO_SUPPLIER_ID")
        if not supplier_id:
            raise DownloadConfiguration("Revisá CASA_ALBERTO_SUPPLIER_ID.")
        return cls(kind, supplier_id, identifier("SUPPLIER_CSV_USER_ID"))


def _register(db, settings, attempt, workbook):
    register_workbook(db, attempt, workbook, user_id=settings.user_id, kind=settings.kind)


def main(argv=None):
    parser = argparse.ArgumentParser(description="Descarga y registra listas de Cotillón Alberto.")
    parser.add_argument("--kind", required=True, choices=("cambios", "precios"))
    args = parser.parse_args(argv)
    try:
        settings = AlbertoSettings.from_env(args.kind)
        state = run_download(settings, fetch=lambda config: casa_alberto.download(config.kind), register=_register)
    except DownloadConfiguration as error:
        print(f"configuration_error · {error}", file=sys.stderr)
        return 1
    except Exception:
        print("No se pudo registrar la lista. Revisá la conexión y la migración de la base.", file=sys.stderr)
        return 1
    if state not in SUCCESS:
        print(f"Casa Alberto · {state}. Consultá Listas de proveedores → Descargas.", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
