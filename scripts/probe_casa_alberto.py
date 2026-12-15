"""Prueba explícita del portal sin importar la configuración del backend."""
import argparse
from pathlib import Path
import sys

from scripts.suppliers import alberto_xls, casa_alberto


def main(argv=None, *, today=None):
    parser = argparse.ArgumentParser(description="Descarga y verifica los XLS de Casa Alberto sin base de datos.")
    parser.add_argument("--out", required=True, type=Path)
    out = parser.parse_args(argv).out
    failed = False
    try:
        out.mkdir(mode=0o700, parents=True, exist_ok=True)
        with casa_alberto.open_portal(today=today) as portal:
            print(f"Publicaciones para comparar con hoy ({portal.today} en Buenos Aires)")
            for item in portal.publications:
                print(f"{item.filename} · {item.list_date}")
            for kind, name in casa_alberto.NAMES.items():
                dates = sorted({p.list_date for p in portal.publications if p.kind == kind})
                if portal.today not in dates:
                    available = ", ".join(map(str, dates)) or "ninguna"
                    print(f"format_changed · Falta {name} del día. Fechas publicadas: {available}", file=sys.stderr)
                    failed = True
                    continue
                book = portal.daily(kind)
                (out / book.filename).write_bytes(book.content)
                summary = f"{book.filename} · {book.list_date} · {len(book.content)} bytes"
                try:
                    result = alberto_xls.normalize(kind, book.content)
                    parts = alberto_xls.csv_parts(result)
                except casa_alberto.DownloadProblem as error:
                    print(f"{summary} · {error.state} · {error}", file=sys.stderr)
                    failed = True
                    continue
                print(f"{summary} · filas válidas={len(result.rows)} · conflictos={len(result.conflicts)}"
                      f" · partes CSV={len(parts)}")
    except casa_alberto.DownloadProblem as error:
        print(f"{error.state} · {error}", file=sys.stderr)
        return 1
    except OSError:
        print("output_error · No se pudo guardar la descarga.", file=sys.stderr)
        return 1
    except Exception:
        print("probe_error · No se pudo completar la prueba.", file=sys.stderr)
        return 1
    return int(failed)


if __name__ == "__main__":
    raise SystemExit(main())
