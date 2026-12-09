"""
Background Celery tasks for Price, Technical & Portfolio Alert evaluation.
"""
from celery import shared_task

from services.alerts.evaluator import AlertEvaluator
from services.calendar.exchange_calendar import ExchangeCalendar


@shared_task(name="alerts.evaluate_all_active_alerts")
def evaluate_all_active_alerts_task(force: bool = False) -> dict:
    """Evaluates all active AlertRules during market hours."""
    if not force and not ExchangeCalendar.is_market_open():
        return {"status": "skipped", "reason": "market_closed"}

    triggered = AlertEvaluator.evaluate_all_active_alerts(check_market_hours=not force)
    return {"status": "completed", "triggered": triggered}
