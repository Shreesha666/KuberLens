"""
Background Celery tasks for Paper Trading order and bracket execution.
"""
import logging

from celery import shared_task

from services.calendar.exchange_calendar import ExchangeCalendar
from services.paper_trading.engine import PaperTradingExecutionEngine

logger = logging.getLogger(__name__)


@shared_task(name="paper_trading.evaluate_pending_orders_and_brackets")
def evaluate_all_paper_trading_orders_and_brackets(force: bool = False) -> dict:
    """
    Evaluates resting Limit / SL orders and position GTT Target / Stop-Loss brackets
    across all active sandboxes during market hours (or whenever `force=True`).
    """
    if not force and not ExchangeCalendar.is_market_open():
        return {"status": "skipped", "reason": "market_closed"}

    PaperTradingExecutionEngine.evaluate_pending_orders_and_brackets()
    return {"status": "completed"}
