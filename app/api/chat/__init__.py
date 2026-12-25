"""Despacho limitado a las operaciones declaradas en ROUTES."""
from sqlalchemy.orm import Session

from app.api import expense_chat
from app.api.mostral_pos_web import history_engine
from . import caja, facturacion, faltantes, fiados, gestion, precios, proveedores, resumen
from .common import Context, transaction

MODULES = dict(caja=caja, facturacion=facturacion, faltantes=faltantes, fiados=fiados,
               gestion=gestion, precios=precios, proveedores=proveedores, resumen=resumen)


def handle(db, section, channel, actor, username, operation, data, state):
    if operation == "buscar_proveedor":
        return expense_chat.handle(db, channel, actor, operation, data)
    model, action = MODULES[section].OPERATIONS[operation]
    args = model.model_validate(data)
    ctx = Context(channel, actor, username, operation, state)
    if section == "caja":
        db.rollback()
        with Session(history_engine) as snapshot:
            return transaction(snapshot, action, ctx, args)
    if operation == "registrar_faltantes":
        return {"resultados": [transaction(db, action, ctx, item) for item in args.items]}
    return transaction(db, action, ctx, args)
