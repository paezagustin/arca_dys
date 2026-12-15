"""Contrato de listas de proveedores sin configuración ni persistencia."""
from decimal import Decimal

MAX_FILE_BYTES = 2 * 1024 * 1024
MAX_ROWS = 10_000
HEADER = ["Codigo Barra", "Descripcion", "Precio"]
PRICE_LIMIT = Decimal("10000000000000000")


class DownloadProblem(Exception):
    def __init__(self, state, message):
        super().__init__(message)
        self.state = state
