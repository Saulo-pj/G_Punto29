"""Jornada compartida por Caja, Checklist y Pedidos. Reloj real siempre en Lima."""
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

LIMA = ZoneInfo('America/Lima')


def hora_lima(now=None):
    now = now or datetime.now(LIMA)
    return now.astimezone(LIMA) if now.tzinfo else now.replace(tzinfo=LIMA)


def get_fecha_operativa(now=None):
    local = hora_lima(now)
    return local.date() - timedelta(days=int(local.hour < 2))


getFechaOperativa = get_fecha_operativa


def fecha_operativa_datetime(now=None):
    local = hora_lima(now)
    day = get_fecha_operativa(local)
    return local.replace(year=day.year, month=day.month, day=day.day)


def sync_fecha_sesion(session, now=None):
    """Sigue la jornada automática; conserva fechas históricas elegidas a mano."""
    today = get_fecha_operativa(now).isoformat()
    previous = session.get('_jornada_automatica')
    selected = session.get('app_date')
    if not selected or (previous and selected == previous):
        session['app_date'] = today
    session['_jornada_automatica'] = today
