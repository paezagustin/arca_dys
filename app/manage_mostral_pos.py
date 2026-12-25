"""Gestiona identidades POS desde la consola, sin iniciar el servidor."""
import argparse
import json
import sys
from getpass import getpass
from uuid import UUID

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.database import engine
from app.services.mostral_pos_access import (
    Permission, provision_operator, provision_station, revoke_operator, revoke_station, update_operator,
)
from app.services.mostral_pos_cash import assign_station, create_cash_register
from app.services.mostral_pos_qr import close_review
from app.services.mostral_pos_recovery import import_plan


def _opening_cash(value):
    shift, separator, amount = value.partition("=")
    if not separator:
        raise argparse.ArgumentTypeError("Usá TURNO=IMPORTE, por ejemplo 3f2c...=500")
    return shift.strip(), amount.strip()


def _password():
    if not sys.stdin.isatty():
        raise ValueError("Usá una terminal interactiva para ingresar la contraseña sin eco")
    password = getpass("Contraseña POS (al menos 12 caracteres): ")
    if password != getpass("Repetir contraseña: "):
        raise ValueError("Las contraseñas no coinciden")
    return password


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    subcommands = parser.add_subparsers(dest="action", required=True)
    subcommands.add_parser("create-station").add_argument("name")
    subcommands.add_parser("create-register").add_argument("name")
    assignment = subcommands.add_parser("assign-register")
    assignment.add_argument("station", type=UUID)
    assignment.add_argument("register", type=UUID)
    subcommands.add_parser("unassign-register").add_argument("station", type=UUID)
    for action in ("renew-station", "revoke-station", "renew-operator", "revoke-operator"):
        subcommands.add_parser(action).add_argument("identity", type=UUID)
    create = subcommands.add_parser("create-operator")
    create.add_argument("username")
    permissions = subcommands.add_parser("set-permissions")
    permissions.add_argument("identity", type=UUID)
    for subcommand in (create, permissions):
        subcommand.add_argument("permissions", type=Permission, metavar="PERMISO", nargs="*",
                                help=", ".join(Permission))
    closing = subcommands.add_parser(
        "close-qr", help="Cierra sin cobro una orden QR trabada, después de revisarla en Mercado Pago")
    closing.add_argument("request_id", type=UUID)
    closing.add_argument("--by", required=True, help="Persona que la revisó")
    closing.add_argument("--note", required=True, help="Qué encontró en Mercado Pago")
    recovery = subcommands.add_parser(
        "import-recovery", help="Importa el plan que exporta Mostral después de restaurar ARCA desde una copia")
    recovery.add_argument("plan", help="Archivo JSON exportado por la netbook (formato mostral-recovery/1)")
    recovery.add_argument("--by", required=True, help="Persona que autoriza la importación")
    recovery.add_argument("--note", required=True, help="Motivo, por ejemplo la copia restaurada")
    recovery.add_argument("--opening-cash", type=_opening_cash, action="append", default=[], metavar="TURNO=IMPORTE",
                          help="Fondo de apertura declarado para cada turno que falta en la copia")
    recovery.add_argument("--apply", action="store_true", help="Guardar las operaciones verificadas")
    args = parser.parse_args()

    try:
        with Session(engine) as db:
            if args.action in {"create-station", "renew-station"}:
                identity, token, expires = provision_station(db, name=getattr(args, "name", None),
                                                             station_id=getattr(args, "identity", None))
                print(f"Puesto {identity} | Vence {expires.isoformat()}")
                print(f"Token de puesto (se muestra una sola vez): {token}")
            elif args.action == "create-register":
                print(f"Cajón creado: {create_cash_register(db, args.name)}")
            elif args.action in {"assign-register", "unassign-register"}:
                assign_station(db, args.station, getattr(args, "register", None))
                print("Asignación del puesto actualizada.")
            elif args.action == "create-operator":
                identity = provision_operator(db, username=args.username, password=_password(),
                                              permissions=args.permissions)
                print(f"Operador creado: {identity}")
            elif args.action == "renew-operator":
                update_operator(db, args.identity, password=_password())
                print("Contraseña renovada y sesiones revocadas.")
            elif args.action == "set-permissions":
                update_operator(db, args.identity, permissions=args.permissions)
                print("Permisos actualizados y sesiones revocadas.")
            elif args.action == "revoke-station":
                revoke_station(db, args.identity)
                print("Puesto y sesiones revocados.")
            elif args.action == "revoke-operator":
                revoke_operator(db, args.identity)
                print("Operador y sesiones revocados.")
            elif args.action == "close-qr":
                close_review(db, args.request_id, by=args.by, note=args.note)
                print("Orden cerrada sin cobro. El puesto se libera en la próxima consulta.")
            elif args.action == "import-recovery":
                if len(dict(args.opening_cash)) != len(args.opening_cash):
                    raise ValueError("Declará una sola vez el fondo de cada turno.")
                with open(args.plan, encoding="utf-8-sig") as plan:
                    result = import_plan(db, plan.read(), imported_by=args.by, note=args.note,
                                         opening_cash=dict(args.opening_cash), apply=args.apply)
                print(json.dumps(result.as_dict(), ensure_ascii=False, indent=2))
                if result.decisions:
                    parser.exit(2)
    except OSError:
        parser.exit(1, "No se pudo leer el plan de recuperación. Revisá el archivo.\n")
    except IntegrityError:
        parser.exit(1, "No se guardó el cambio. Revisá si el nombre o el usuario ya existe.\n")
    except ValueError as error:
        parser.exit(1, f"{error}\n")


if __name__ == "__main__":
    main()
