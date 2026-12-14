"""Cron explícito para Casa Alberto. Nunca se ejecuta al iniciar la aplicación."""
import argparse
from dataclasses import dataclass
from hashlib import sha256
import os
import sys

from sqlalchemy.dialects.postgresql import insert

from app.models.supplier_prices import SupplierPriceBatch, SupplierPricePart, SupplierPriceWorkbook
from app.services.supplier_price_download import DownloadConfiguration, DownloadProblem, SUCCESS, run_download
from app.services.supplier_prices import record_price_list
from scripts.suppliers import alberto_xls, casa_alberto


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
    digest = sha256(workbook.content).hexdigest()
    db.execute(insert(SupplierPriceWorkbook).values(sha256=digest, content=workbook.content).on_conflict_do_nothing())
    attempt.xls_sha256 = digest
    attempt.xls_filename = workbook.filename
    attempt.list_date = workbook.list_date
    parts = alberto_xls.csv_parts(alberto_xls.normalize(settings.kind, workbook.content))
    partial = settings.kind == "cambios" or len(parts) > 1
    imported = rejected = False
    batches = []
    for number, content in enumerate(parts, 1):
        batch_id, duplicate = record_price_list(
            db, supplier_id=settings.supplier_id, uploaded_by=settings.user_id, list_date=workbook.list_date,
            origin="portal Casa Alberto", filename=f"{workbook.filename[:-4]}-{number}.csv",
            content=content, commit=False,
        )
        batches.append(batch_id)
        imported |= not duplicate
        rejected |= db.get(SupplierPriceBatch, batch_id).state == "rejected"
    attempt.batch_id = batches[0]
    attempt.state = "format_changed" if rejected else "imported" if imported else "unchanged"
    result = "Hay partes rechazadas" if rejected else "Lista para revisión" if imported else "Sin novedades"
    attempt.message = f"{casa_alberto.NAMES[settings.kind]} · {result} ({len(parts)} CSV)."
    attempt.parts = [SupplierPricePart(number=n, batch_id=batch, partial=partial) for n, batch in enumerate(batches, 1)]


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
