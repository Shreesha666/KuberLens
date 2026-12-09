"""
AI Behavioral Coach & Discipline Audit Engine for Paper Trading.
Inspired by Open-Papertrade and quantitative trading psychology:
Analyzes user trade histories to detect cognitive biases, overtrading,
stop-loss adherence, and position sizing discipline.
"""
from dataclasses import dataclass, field
from datetime import timedelta
from decimal import Decimal

from django.utils import timezone

from apps.paper_trading.models import OrderType, PaperAccount, ProductType


@dataclass
class CoachingInsight:
    category: str  # "STRENGTH", "WARNING", "OPPORTUNITY"
    title: str
    description: str
    impact: str    # "POSITIVE", "NEGATIVE", "NEUTRAL"


@dataclass
class BehavioralAuditReport:
    discipline_score: int                   # 0 to 100
    rating_label: str                       # Elite, Developing, High Risk
    stop_loss_coverage_pct: float           # % of entry trades with protective stop loss
    sizing_discipline_pct: float            # % of entry trades respecting <= 20% equity sizing
    overtrading_flag: bool                  # Triggered if > 6 live trades in a day
    revenge_trading_detected: bool          # Rapid re-entry after loss
    insights: list[CoachingInsight] = field(default_factory=list)
    audit_mode: str = "Active Trading Audit"
    entry_trades_count: int = 0
    sl_protected_count: int = 0
    live_trades_today: int = 0
    custom_entries_count: int = 0
    closed_trades_count: int = 0
    max_position_pct: float = 0.0


def _format_pct(value: float) -> str:
    """Formats percentage without trailing '.0' for whole numbers."""
    rounded = round(value, 1)
    if rounded.is_integer():
        return f"{int(rounded)}%"
    return f"{rounded:.1f}%"


def _pluralize(count: int, singular: str, plural: str | None = None) -> str:
    """Returns count + properly pluralized noun without '(s)'."""
    word = singular if count == 1 else (plural or f"{singular}s")
    return f"{count} {word}"


class PaperTradingBehavioralCoach:
    """
    Evaluates trading psychological discipline and provides actionable coaching feedback.
    """
    DAILY_LIVE_TRADE_LIMIT = 6
    MAX_SINGLE_POSITION_PCT = Decimal("0.20")

    @classmethod
    def audit_account(cls, account: PaperAccount) -> BehavioralAuditReport:
        trades = list(account.trades.select_related("listing", "order").order_by("executed_at"))
        total_trades = len(trades)

        if total_trades == 0:
            return BehavioralAuditReport(
                discipline_score=100,
                rating_label="Clean Slate",
                stop_loss_coverage_pct=100.0,
                sizing_discipline_pct=100.0,
                overtrading_flag=False,
                revenge_trading_detected=False,
                audit_mode="Clean Slate",
                insights=[
                    CoachingInsight(
                        category="STRENGTH",
                        title="Ready for Execution",
                        description="Place your first simulated trade adhering to predefined risk-reward rules.",
                        impact="POSITIVE",
                    )
                ],
            )

        score = 100
        insights: list[CoachingInsight] = []

        # Separate closing/exit trades from risk-opening entry trades, and live fills from CUSTOM backfills
        closed_trades = [t for t in trades if t.net_realized_pnl is not None]
        entry_trades = [t for t in trades if t.net_realized_pnl is None] or trades
        live_trades = [t for t in trades if t.order.order_type != OrderType.CUSTOM]
        live_entry_trades = [t for t in entry_trades if t.order.order_type != OrderType.CUSTOM]
        custom_entry_trades = [t for t in entry_trades if t.order.order_type == OrderType.CUSTOM]

        # Pure portfolio tracking applies ONLY when all fills are open CNC custom entries (no live orders or closed round-trips)
        is_pure_cnc_tracking = (
            not live_trades
            and not closed_trades
            and bool(custom_entry_trades)
            and all(t.product_type == ProductType.CNC for t in trades)
        )

        if is_pure_cnc_tracking:
            audit_mode = "Portfolio Tracking"
        elif custom_entry_trades and (live_trades or closed_trades):
            audit_mode = "Hybrid Trading Audit"
        else:
            audit_mode = "Active Trading Audit"

        # 1. Stop-Loss Coverage Audit (evaluate entry orders or post-entry GTT stops on open positions)
        protected_position_keys = {
            (pos.listing_id, pos.product_type)
            for pos in account.positions.exclude(quantity=0).filter(stop_loss__isnull=False)
        }
        sl_scope = live_entry_trades if live_entry_trades else entry_trades
        sl_scope_count = len(sl_scope)
        sl_protected_count = sum(
            1
            for t in sl_scope
            if t.order.stop_loss_price is not None
            or (t.listing_id, t.product_type) in protected_position_keys
        )
        sl_coverage_pct = round((sl_protected_count / sl_scope_count) * 100.0, 1)
        unprotected_count = sl_scope_count - sl_protected_count
        unprotected_pct_str = _format_pct(100.0 - sl_coverage_pct)

        if sl_coverage_pct >= 80.0:
            insights.append(
                CoachingInsight(
                    category="STRENGTH",
                    title="Exemplary Risk Protection",
                    description=(
                        f"{sl_protected_count} of {_pluralize(sl_scope_count, 'entry order')} "
                        f"({_format_pct(sl_coverage_pct)}) had predefined protective stop-losses attached."
                    ),
                    impact="POSITIVE",
                )
            )
        elif is_pure_cnc_tracking:
            # Open custom CNC delivery holdings get a gentle advisory instead of an active-trading penalty
            score -= 10
            insights.append(
                CoachingInsight(
                    category="OPPORTUNITY",
                    title="Optional Stop-Loss Protection",
                    description=(
                        f"{unprotected_count} of {_pluralize(sl_scope_count, 'custom CNC entry', 'custom CNC entries')} "
                        f"({unprotected_pct_str}) have no GTT stop-loss attached. Optional for long-term tracking, "
                        "or attach an SL to cap downside."
                    ),
                    impact="NEUTRAL",
                )
            )
        elif sl_coverage_pct >= 50.0:
            score -= 15
            insights.append(
                CoachingInsight(
                    category="OPPORTUNITY",
                    title="Inconsistent Stop-Loss Usage",
                    description=(
                        f"Only {sl_protected_count} of {_pluralize(sl_scope_count, 'entry trade')} "
                        f"({_format_pct(sl_coverage_pct)}) included a stop-loss. Aim for 100% bracket protection."
                    ),
                    impact="NEUTRAL",
                )
            )
        else:
            score -= 30
            losing_exits = sum(1 for t in closed_trades if t.net_realized_pnl < Decimal("0.00"))
            loss_note = f", including {_pluralize(losing_exits, 'losing exit')}" if losing_exits else ""
            insights.append(
                CoachingInsight(
                    category="WARNING",
                    title="Dangerous Naked Exposure",
                    description=(
                        f"{unprotected_count} of {_pluralize(sl_scope_count, 'entry trade')} "
                        f"({unprotected_pct_str}) lacked a stop-loss{loss_note}, exposing capital to uncapped tail risk."
                    ),
                    impact="NEGATIVE",
                )
            )

        # 2. Position Sizing & Concentration Cap Audit (Max 20% of equity per entry)
        equity = account.total_portfolio_value or account.initial_capital or Decimal("1000000.00")
        max_recommended_size = equity * cls.MAX_SINGLE_POSITION_PCT
        oversized_trades = [t for t in entry_trades if t.turnover > max_recommended_size]
        sizing_discipline_pct = round(((len(entry_trades) - len(oversized_trades)) / len(entry_trades)) * 100.0, 1)
        max_position_pct = round(
            max((float((t.turnover / equity) * Decimal("100.0")) for t in entry_trades), default=0.0),
            1,
        )

        if not oversized_trades:
            entry_phrase = (
                "Your entry trade"
                if len(entry_trades) == 1
                else f"All {len(entry_trades)} entry trades"
            )
            insights.append(
                CoachingInsight(
                    category="STRENGTH",
                    title="Disciplined Capital Sizing",
                    description=(
                        f"{entry_phrase} stayed within the 20% single-position cap "
                        f"(largest allocation: {max_position_pct}%)."
                    ),
                    impact="POSITIVE",
                )
            )
        else:
            score -= min(25, len(oversized_trades) * 10)
            sample_sym = oversized_trades[0].listing.symbol
            insights.append(
                CoachingInsight(
                    category="WARNING",
                    title="Concentration Sizing Violation",
                    description=(
                        f"{_pluralize(len(oversized_trades), 'entry trade')} "
                        f"(e.g. {sample_sym} at {max_position_pct}%) exceeded the 20% portfolio concentration cap."
                    ),
                    impact="NEGATIVE",
                )
            )

        # 3. Overtrading Velocity Audit (> 6 live non-CUSTOM trades today in local timezone)
        today = timezone.localdate()
        live_trades_today = sum(
            1
            for t in live_trades
            if timezone.localtime(t.executed_at).date() == today
        )
        overtrading_flag = live_trades_today > cls.DAILY_LIVE_TRADE_LIMIT

        if overtrading_flag:
            score -= 20
            insights.append(
                CoachingInsight(
                    category="WARNING",
                    title="Overtrading Velocity Detected",
                    description=(
                        f"You executed {_pluralize(live_trades_today, 'live trade')} today "
                        f"(limit: {cls.DAILY_LIVE_TRADE_LIMIT}/day). High trade counts often lead to fee drag and decision fatigue."
                    ),
                    impact="NEGATIVE",
                )
            )
        elif is_pure_cnc_tracking:
            insights.append(
                CoachingInsight(
                    category="STRENGTH",
                    title="Calm Execution Rhythm",
                    description=(
                        f"0 live trades today; {_pluralize(len(custom_entry_trades), 'custom portfolio entry', 'custom portfolio entries')} "
                        "excluded from intraday velocity limits."
                    ),
                    impact="POSITIVE",
                )
            )
        else:
            insights.append(
                CoachingInsight(
                    category="STRENGTH",
                    title="Disciplined Execution Pace",
                    description=(
                        f"{_pluralize(live_trades_today, 'live trade')} executed today "
                        f"(within the {cls.DAILY_LIVE_TRADE_LIMIT}/day threshold)."
                    ),
                    impact="POSITIVE",
                )
            )

        # 4. Revenge Trading Detector (Live re-entry within 15 mins after a losing exit on same symbol)
        revenge_detected = False
        for i in range(len(trades) - 1):
            t1 = trades[i]
            t2 = trades[i + 1]
            if (
                t1.net_realized_pnl is not None
                and t1.net_realized_pnl < Decimal("0.00")
                and t1.listing_id == t2.listing_id
                and t2.order.order_type != OrderType.CUSTOM
                and (t2.executed_at - t1.executed_at) < timedelta(minutes=15)
            ):
                revenge_detected = True
                break

        if revenge_detected:
            score -= 25
            insights.append(
                CoachingInsight(
                    category="WARNING",
                    title="Revenge Trading Impulse Detected",
                    description="Detected an immediate re-entry shortly after a losing exit on the same instrument. Maintain emotional neutrality and enforce cooldowns.",
                    impact="NEGATIVE",
                )
            )
        elif not closed_trades:
            insights.append(
                CoachingInsight(
                    category="OPPORTUNITY",
                    title="Post-Loss Monitoring Ready",
                    description="0 closed round-trips yet; revenge-trading cooldown checks activate automatically once positions are exited.",
                    impact="NEUTRAL",
                )
            )
        else:
            insights.append(
                CoachingInsight(
                    category="STRENGTH",
                    title="Emotional Impulse Control",
                    description="No hasty revenge trading re-entries identified following losing positions.",
                    impact="POSITIVE",
                )
            )

        final_score = max(0, min(100, score))
        if final_score >= 80:
            rating_label = "Institutional Grade Discipline (Elite)"
        elif final_score >= 60:
            rating_label = "Developing Professional (Consistent)"
        else:
            rating_label = "High Emotional Risk (Rule Violations)"

        return BehavioralAuditReport(
            discipline_score=final_score,
            rating_label=rating_label,
            stop_loss_coverage_pct=sl_coverage_pct,
            sizing_discipline_pct=sizing_discipline_pct,
            overtrading_flag=overtrading_flag,
            revenge_trading_detected=revenge_detected,
            insights=insights,
            audit_mode=audit_mode,
            entry_trades_count=sl_scope_count,
            sl_protected_count=sl_protected_count,
            live_trades_today=live_trades_today,
            custom_entries_count=len(custom_entry_trades),
            closed_trades_count=len(closed_trades),
            max_position_pct=max_position_pct,
        )

