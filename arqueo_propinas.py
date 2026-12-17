"""Propinas independientes de ingresos y egresos. No reclasifica registros antiguos."""
from decimal import Decimal
import re
import unicodedata

from database import ArqueoPropina


def es_concepto_propina(value):
    text = unicodedata.normalize('NFKD', str(value or '')).casefold()
    return bool(re.search(r'\bpropinas?\b', text))


def propina_payload(item):
    return {
        'id': item.id_propina, 'tipo': item.tipo, 'monto': float(item.monto),
        'medio_pago': item.medio_pago, 'mesero': item.mesero,
        'comprobante': item.comprobante, 'entregada': item.entregada,
    }


def resumen_propinas(id_arqueo):
    items = (ArqueoPropina.query.filter_by(id_arqueo=id_arqueo)
             .order_by(ArqueoPropina.id_propina).all()) if id_arqueo else []
    total = sum((item.monto for item in items), Decimal('0.00'))
    pendiente = sum((item.monto for item in items if not item.entregada), Decimal('0.00'))
    return {'items': [propina_payload(item) for item in items],
            'total': float(total), 'pendiente': float(pendiente),
            'entregada': float(total - pendiente)}
