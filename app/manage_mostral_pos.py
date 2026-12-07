"""Gestiona identidades POS desde la consola, sin iniciar el servidor."""
import argparse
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
    except IntegrityError:
        parser.exit(1, "No se guardó el cambio. Revisá si el nombre o el usuario ya existe.\n")
    except ValueError as error:
        parser.exit(1, f"{error}\n")


if __name__ == "__main__":
    main()
