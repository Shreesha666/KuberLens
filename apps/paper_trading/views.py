"""
PaperTrading Views & Controller Endpoints.
Provides multi-sandbox management, the interactive slide-out order drawer,
real-time margin estimation, and HTMX order placement actions.
"""
import csv
import json
from datetime import datetime, time
from decimal import Decimal

from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.http import Http404, HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, render
from django.utils import timezone
from django.views.decorators.http import require_GET, require_POST

from apps.instruments.models import ExchangeListing
from apps.paper_trading.models import (
    SANDBOX_COLOR_META,
    OrderSide,
    OrderStatus,
    OrderType,
    PaperAccount,
    PaperOrder,
    PaperPosition,
    PaperTrade,
    ProductType,
    SandboxColor,
)
from apps.stocks.search import smart_stock_search
from apps.trading.models import TradeJournal, TradeJournalStatus
from services.paper_trading.coach import PaperTradingBehavioralCoach
from services.paper_trading.engine import PaperTradingExecutionEngine
from services.paper_trading.tax_calculator import IndianTaxCalculator
from services.recommendations.evaluator import RecommendationEvaluator

_ACTIVE_SANDBOX_SESSION_KEY = "active_paper_sandbox_id"


def _resolve_active_sandbox(request, explicit_sandbox_id=None) -> PaperAccount:
    """
    Resolves the active PaperAccount sandbox for the current user and persists it in session.
    """
    candidate = explicit_sandbox_id or request.session.get(_ACTIVE_SANDBOX_SESSION_KEY)
    account = PaperAccount.resolve_for_user(request.user, sandbox_id=candidate)
    request.session[_ACTIVE_SANDBOX_SESSION_KEY] = str(account.id)
    return account


def _get_user_sandboxes(user) -> list[PaperAccount]:
    return list(
        PaperAccount.objects.filter(user=user, is_active=True).order_by("-is_default", "created_at")
    )


def _parse_capital(raw_val: str, default: Decimal = Decimal("1000000.00")) -> Decimal:
    try:
        val = Decimal((raw_val or "").strip())
        if val >= Decimal("1000.00"):
            return val
    except Exception:
        pass
    return default


def _build_sandbox_comparisons(sandboxes: list[PaperAccount]) -> tuple[list[dict], dict]:
    """Computes ranked comparison metrics and combined AUM summary across all sandboxes."""
    comparisons = []
    for sb in sandboxes:
        open_positions_count = sb.positions.exclude(quantity=0).count()
        closed_trades = list(sb.trades.filter(net_realized_pnl__isnull=False))
        total_trades_count = sb.trades.count()
        total_charges = sum((t.total_charges for t in sb.trades.all()), Decimal("0.00"))
        win_count = sum(1 for t in closed_trades if t.net_realized_pnl > Decimal("0.00"))
        closed_count = len(closed_trades)
        win_rate = round(Decimal(str(win_count / closed_count * 100)), 1) if closed_count > 0 else Decimal("0.0")
        net_equity_pnl = sb.total_portfolio_value - sb.initial_capital
        coach_report = PaperTradingBehavioralCoach.audit_account(sb)
        comparisons.append({
            "sandbox": sb,
            "open_positions_count": open_positions_count,
            "total_trades_count": total_trades_count,
            "closed_trades_count": closed_count,
            "win_rate": win_rate,
            "net_equity_pnl": net_equity_pnl,
            "total_charges": total_charges,
            "coach_score": coach_report.discipline_score,
        })

    # Rank by highest Return % then Net P&L
    comparisons.sort(
        key=lambda item: (item["sandbox"].total_return_pct, item["net_equity_pnl"]),
        reverse=True,
    )
    for idx, item in enumerate(comparisons, start=1):
        item["rank"] = idx

    total_initial = sum((item["sandbox"].initial_capital for item in comparisons), Decimal("0.00"))
    total_equity = sum((item["sandbox"].total_portfolio_value for item in comparisons), Decimal("0.00"))
    combined_net_pnl = total_equity - total_initial
    combined_return_pct = (
        round((combined_net_pnl / total_initial) * Decimal("100.0"), 2)
        if total_initial > Decimal("0.00")
        else Decimal("0.00")
    )
    total_open_positions = sum(item["open_positions_count"] for item in comparisons)
    leader = comparisons[0] if comparisons else None

    summary = {
        "total_initial": total_initial,
        "total_equity": total_equity,
        "combined_net_pnl": combined_net_pnl,
        "combined_return_pct": combined_return_pct,
        "total_open_positions": total_open_positions,
        "leader": leader,
    }
    return comparisons, summary


def _resolve_listing_for_order(symbol: str, exchange_code: str | None = None) -> ExchangeListing:
    """Safely resolves a single tradeable ExchangeListing even when a symbol trades on both NSE and BSE."""
    listing = ExchangeListing.resolve_by_symbol(symbol, exchange_code=exchange_code)
    if not listing:
        raise Http404(f"No ExchangeListing matches symbol '{symbol}'.")
    return listing


@login_required
@require_GET
def order_drawer_view(request, symbol: str):
    """
    Renders the slide-out order placement drawer pre-filled with live quotes,
    wallet balances, and 1-click quantitative recommendation presets.
    """
    listing = _resolve_listing_for_order(symbol, exchange_code=request.GET.get("exchange"))
    explicit_sandbox = request.GET.get("sandbox") or request.GET.get("sandbox_id")
    account = _resolve_active_sandbox(request, explicit_sandbox_id=explicit_sandbox)
    sandboxes = _get_user_sandboxes(request.user)

    current_price = PaperTradingExecutionEngine.get_latest_price(listing)

    # Fetch quantitative swing & investor recommendation targets
    try:
        rec_data = RecommendationEvaluator.evaluate(listing=listing)
        new_inv = rec_data.get("new_investor", {})
    except Exception:
        new_inv = {}

    # Check if user already holds an open paper position in this stock within the selected sandbox
    existing_position = PaperPosition.objects.filter(
        account=account, listing=listing
    ).first()

    default_side = request.GET.get("side", OrderSide.BUY).upper()
    if default_side not in (OrderSide.BUY, OrderSide.SELL):
        default_side = OrderSide.BUY

    context = {
        "listing": listing,
        "account": account,
        "sandboxes": sandboxes,
        "current_price": current_price,
        "rec": new_inv,
        "existing_position": existing_position,
        "default_side": default_side,
    }
    return render(request, "paper_trading/partials/order_drawer.html", context)


@login_required
@require_POST
def place_order_view(request):
    """
    HTMX endpoint for executing a paper trade order within the selected sandbox.
    Validates form data, passes through the matching engine, and returns confirmation.
    """
    symbol = request.POST.get("symbol", "").strip()
    listing = _resolve_listing_for_order(symbol, exchange_code=request.POST.get("exchange"))
    account = _resolve_active_sandbox(request, explicit_sandbox_id=request.POST.get("sandbox_id"))

    order_side = request.POST.get("order_side", OrderSide.BUY).upper()
    product_type = request.POST.get("product_type", ProductType.CNC).upper()
    order_type = request.POST.get("order_type", OrderType.MARKET).upper()

    try:
        quantity = int(request.POST.get("quantity", 1))
        if quantity <= 0:
            raise ValueError
    except ValueError:
        return render(
            request,
            "paper_trading/partials/order_result.html",
            {
                "success": False,
                "account": account,
                "symbol": listing.symbol,
                "error_message": "Quantity must be a positive integer.",
            },
        )

    limit_price = None
    if order_type in (OrderType.LIMIT, OrderType.SL_LIMIT, OrderType.CUSTOM):
        try:
            limit_val = request.POST.get("limit_price", "").strip()
            if limit_val:
                limit_price = Decimal(limit_val)
            if not limit_price or limit_price <= Decimal("0.00"):
                raise ValueError("Price must be greater than zero.")
        except Exception:
            err_msg = (
                "Please enter a valid custom entry price greater than zero."
                if order_type == OrderType.CUSTOM
                else "Please enter a valid limit price greater than zero."
            )
            return render(
                request,
                "paper_trading/partials/order_result.html",
                {
                    "success": False,
                    "account": account,
                    "symbol": listing.symbol,
                    "error_message": err_msg,
                },
            )

    trigger_price = None
    if order_type in (OrderType.SL_LIMIT, OrderType.SL_MARKET):
        try:
            trig_val = request.POST.get("trigger_price", "").strip()
            if trig_val:
                trigger_price = Decimal(trig_val)
            if not trigger_price or trigger_price <= Decimal("0.00"):
                raise ValueError("Trigger price must be greater than zero.")
        except Exception:
            return render(
                request,
                "paper_trading/partials/order_result.html",
                {
                    "success": False,
                    "account": account,
                    "symbol": listing.symbol,
                    "error_message": "Please enter a valid SL trigger price greater than zero.",
                },
            )

    trade_timestamp = None
    if order_type == OrderType.CUSTOM:
        raw_trade_date = request.POST.get("trade_date", "").strip()
        if raw_trade_date:
            try:
                parsed_date = datetime.strptime(raw_trade_date, "%Y-%m-%d").date()
                if parsed_date <= timezone.localdate():
                    trade_timestamp = timezone.make_aware(datetime.combine(parsed_date, time(15, 25)))
            except ValueError:
                pass

    target_price = None
    target_val = request.POST.get("target_price", "").strip()
    if target_val:
        try:
            target_price = Decimal(target_val)
        except Exception:
            pass

    stop_loss_price = None
    sl_val = request.POST.get("stop_loss_price", "").strip()
    if sl_val:
        try:
            stop_loss_price = Decimal(sl_val)
        except Exception:
            pass

    notes = request.POST.get("notes", "").strip()

    try:
        order = PaperTradingExecutionEngine.place_order(
            account=account,
            listing=listing,
            order_side=order_side,
            product_type=product_type,
            order_type=order_type,
            quantity=quantity,
            limit_price=limit_price,
            trigger_price=trigger_price,
            target_price=target_price,
            stop_loss_price=stop_loss_price,
            notes=notes,
            trade_timestamp=trade_timestamp,
        )
    except Exception as e:
        return render(
            request,
            "paper_trading/partials/order_result.html",
            {
                "success": False,
                "account": account,
                "symbol": listing.symbol,
                "error_message": str(e),
            },
        )

    account.refresh_from_db()
    trade = order.trades.first() if order.status == OrderStatus.FILLED else None

    context = {
        "success": order.status != OrderStatus.REJECTED,
        "order": order,
        "trade": trade,
        "account": account,
        "symbol": listing.symbol,
        "error_message": order.rejection_reason if order.status == OrderStatus.REJECTED else "",
    }
    return render(request, "paper_trading/partials/order_result.html", context)


@login_required
@require_GET
def estimate_charges_api(request):
    """
    JSON API returning live calculated turnover, required margin, and statutory charges.
    """
    try:
        quantity = int(request.GET.get("quantity", 1))
        price = Decimal(request.GET.get("price", "100.00"))
        side = request.GET.get("side", "BUY").upper()
        product_type = request.GET.get("product_type", "CNC").upper()

        taxes = IndianTaxCalculator.calculate(quantity, price, side, product_type)
        required_margin = PaperTradingExecutionEngine.calculate_required_margin(quantity, price, side, product_type)

        return JsonResponse({
            "status": "success",
            "turnover": float(taxes.turnover),
            "required_margin": float(required_margin),
            "brokerage": float(taxes.brokerage),
            "stt": float(taxes.stt),
            "exchange_charges": float(taxes.exchange_charges),
            "gst": float(taxes.gst),
            "sebi_charges": float(taxes.sebi_charges),
            "stamp_duty": float(taxes.stamp_duty),
            "total_charges": float(taxes.total_charges),
        })
    except Exception as e:
        return JsonResponse({"status": "error", "message": str(e)}, status=400)


@login_required
def terminal_view(request, override_account=None, sandbox_feedback=None, reopen_create_modal=False):
    """
    Paper Trading Terminal Dashboard.
    Displays virtual sandbox switcher, balances, open positions, active orders,
    tradebook, behavioral coach, and cross-sandbox comparison.
    """
    account = override_account or _resolve_active_sandbox(
        request, explicit_sandbox_id=request.GET.get("sandbox")
    )
    request.session[_ACTIVE_SANDBOX_SESSION_KEY] = str(account.id)

    # Evaluate pending orders and stop-loss / target brackets against latest quotes
    PaperTradingExecutionEngine.evaluate_pending_orders_and_brackets(account=account)
    account.refresh_from_db()

    # Positions with updated MTM, 1D change %, and portfolio weight %
    positions = list(account.positions.select_related("listing__instrument", "listing__exchange").all())
    latest_quote_at = None
    for pos in positions:
        latest_price, day_change_pct, quote_ts = PaperTradingExecutionEngine.get_latest_quote_info(pos.listing)
        pos.recalculate_pnl(latest_price)
        pos.day_change_pct = day_change_pct
        pos.quote_retrieved_at = quote_ts
        if quote_ts and (latest_quote_at is None or quote_ts > latest_quote_at):
            latest_quote_at = quote_ts

    equity = account.total_portfolio_value
    for pos in positions:
        if equity > Decimal("0.00"):
            pos.weight_pct = round((pos.current_market_value / equity) * Decimal("100.0"), 1)
        else:
            pos.weight_pct = Decimal("0.0")

    # All orders placed in this sandbox (both filled, pending, cancelled)
    all_orders = list(
        account.orders.select_related("listing__instrument", "listing__exchange")
        .prefetch_related("trades")
        .order_by("-created_at")
    )
    pending_orders = [o for o in all_orders if o.status == OrderStatus.PENDING]

    # Tradebook records for this sandbox
    trades = account.trades.select_related(
        "listing__instrument", "listing__exchange"
    ).order_by("-executed_at")

    # Analytics calculation
    total_trades_count = trades.count()
    closed_trades = [t for t in trades if t.net_realized_pnl is not None]
    closed_count = len(closed_trades)
    winning_trades = [t for t in closed_trades if t.net_realized_pnl > Decimal("0.00")]
    losing_trades = [t for t in closed_trades if t.net_realized_pnl < Decimal("0.00")]

    win_count = len(winning_trades)
    loss_count = len(losing_trades)
    win_rate = round(Decimal(str(win_count / closed_count * 100)), 1) if closed_count > 0 else Decimal("0.0")
    loss_rate = round(Decimal("100.0") - win_rate, 1) if closed_count > 0 else Decimal("0.0")

    total_gross_gain = sum((t.net_realized_pnl for t in winning_trades), Decimal("0.00"))
    total_gross_loss = abs(sum((t.net_realized_pnl for t in losing_trades), Decimal("0.00")))
    if closed_count == 0:
        profit_factor = "—"
    elif total_gross_loss > Decimal("0.00"):
        profit_factor = round((total_gross_gain / total_gross_loss), 2)
    elif total_gross_gain > Decimal("0.00"):
        profit_factor = "∞"
    else:
        profit_factor = Decimal("0.00")

    total_charges_paid = sum((t.total_charges for t in trades), Decimal("0.00"))

    # AI Behavioral Coaching & Discipline Audit (per sandbox)
    coach_report = PaperTradingBehavioralCoach.audit_account(account)

    # All user sandboxes & side-by-side comparison leaderboard
    sandboxes = _get_user_sandboxes(request.user)
    sandbox_comparisons, compare_summary = _build_sandbox_comparisons(sandboxes)

    # Chart payloads for Visual Analytics & Compare Sandboxes (ECharts)
    sector_totals: dict[str, Decimal] = {}
    for pos in positions:
        sec_name = (pos.listing.instrument.sector or "Other").strip() or "Other"
        sector_totals[sec_name] = sector_totals.get(sec_name, Decimal("0.00")) + pos.current_market_value
    sorted_sectors = sorted(sector_totals.items(), key=lambda kv: kv[1], reverse=True)
    sector_chart = [
        {"name": name, "value": float(round(val, 2))}
        for name, val in sorted_sectors[:6]
    ]
    if len(sorted_sectors) > 6:
        other_sum = sum((val for _, val in sorted_sectors[6:]), Decimal("0.00"))
        sector_chart.append({"name": "Other", "value": float(round(other_sum, 2))})

    top_pnl_positions = sorted(positions, key=lambda p: abs(p.unrealized_pnl), reverse=True)[:10]
    pnl_chart = {
        "symbols": [p.listing.symbol for p in top_pnl_positions],
        "values": [float(p.unrealized_pnl) for p in top_pnl_positions],
    }

    # Reverse ranked comparisons so #1 sits at the top of the horizontal bar chart
    chart_items = list(reversed(sandbox_comparisons))
    sandbox_chart = {
        "names": [item["sandbox"].name for item in chart_items],
        "returns": [float(item["sandbox"].total_return_pct) for item in chart_items],
        "colors": [
            "#f43f5e" if item["sandbox"].total_return_pct < Decimal("0.00") else item["sandbox"].color_meta["hex"]
            for item in chart_items
        ],
        "pnls": [float(item["net_equity_pnl"]) for item in chart_items],
    }
    sandbox_chart_height = max(116, len(sandbox_comparisons) * 44 + 34)

    net_equity_pnl = account.total_portfolio_value - account.initial_capital

    from services.calendar.exchange_calendar import ExchangeCalendar
    is_market_open = ExchangeCalendar.is_market_open()

    valid_tabs = {"positions-tab", "orders-tab", "tradebook-tab", "analytics-tab", "compare-tab"}
    active_tab = request.GET.get("tab", "positions-tab")
    if active_tab not in valid_tabs:
        active_tab = "positions-tab"

    context = {
        "page_title": "Paper Trading Terminal",
        "active_nav": "paper_trading",
        "active_tab": active_tab,
        "account": account,
        "sandboxes": sandboxes,
        "sandbox_comparisons": sandbox_comparisons,
        "compare_summary": compare_summary,
        "sandbox_chart_height": sandbox_chart_height,
        "sandbox_colors": [
            {
                "value": val,
                "label": label,
                "hex": SANDBOX_COLOR_META[val]["hex"],
                "bg": SANDBOX_COLOR_META[val]["bg"],
                "border": SANDBOX_COLOR_META[val]["border"],
                "text": SANDBOX_COLOR_META[val]["text"],
            }
            for val, label in SandboxColor.choices
        ],
        "sandbox_feedback": sandbox_feedback,
        "reopen_create_modal": reopen_create_modal,
        "positions": positions,
        "orders": all_orders,
        "pending_orders": pending_orders,
        "trades": trades,
        "coach": coach_report,
        "is_market_open": is_market_open,
        "latest_quote_at": latest_quote_at,
        "auto_refresh_interval": 15 if is_market_open else 0,
        "sector_chart_json": json.dumps(sector_chart),
        "pnl_chart_json": json.dumps(pnl_chart),
        "sandbox_chart_json": json.dumps(sandbox_chart),
        "analytics": {
            "total_trades": total_trades_count,
            "closed_trades": closed_count,
            "win_count": win_count,
            "loss_count": loss_count,
            "win_rate": win_rate,
            "loss_rate": loss_rate,
            "profit_factor": profit_factor,
            "total_charges_paid": total_charges_paid,
            "net_equity_pnl": net_equity_pnl,
        },
    }

    template_name = "paper_trading/partials/terminal_partial.html" if request.htmx else "paper_trading/terminal.html"
    return render(request, template_name, context)


@login_required
@require_GET
def switch_sandbox_view(request, sandbox_id):
    """Switches the user's active virtual sandbox and re-renders the terminal."""
    account = get_object_or_404(PaperAccount, id=sandbox_id, user=request.user, is_active=True)
    request.session[_ACTIVE_SANDBOX_SESSION_KEY] = str(account.id)
    return terminal_view(request, override_account=account)


@login_required
@require_POST
def create_sandbox_view(request):
    """Creates a new isolated virtual sandbox for the current user."""
    name = request.POST.get("name", "").strip()[:80]
    description = request.POST.get("description", "").strip()[:160]
    color_tag = request.POST.get("color_tag", SandboxColor.BLUE).strip()
    if color_tag not in SandboxColor.values:
        color_tag = SandboxColor.BLUE

    initial_capital = _parse_capital(request.POST.get("initial_capital", "1000000.00"))
    add_another = request.POST.get("add_another") == "1"

    if not name:
        return terminal_view(
            request,
            sandbox_feedback={"type": "danger", "message": "Sandbox name is required."},
        )

    if PaperAccount.objects.filter(user=request.user, name__iexact=name).exists():
        return terminal_view(
            request,
            sandbox_feedback={
                "type": "danger",
                "message": f'A sandbox named "{name}" already exists. Choose a distinct name.',
            },
        )

    new_sandbox = PaperAccount.objects.create(
        user=request.user,
        name=name,
        description=description,
        color_tag=color_tag,
        is_default=False,
        initial_capital=initial_capital,
        cash_balance=initial_capital,
    )
    request.session[_ACTIVE_SANDBOX_SESSION_KEY] = str(new_sandbox.id)
    return terminal_view(
        request,
        override_account=new_sandbox,
        sandbox_feedback={
            "type": "success",
            "message": f'Created sandbox "{new_sandbox.name}" with ₹{initial_capital:,.2f} virtual capital.',
        },
        reopen_create_modal=add_another,
    )


@login_required
@require_POST
def update_sandbox_view(request, sandbox_id):
    """Renames or updates metadata/default flag for an existing sandbox."""
    sandbox = get_object_or_404(PaperAccount, id=sandbox_id, user=request.user, is_active=True)
    name = request.POST.get("name", "").strip()[:80]
    description = request.POST.get("description", "").strip()[:160]
    color_tag = request.POST.get("color_tag", sandbox.color_tag).strip()
    if color_tag not in SandboxColor.values:
        color_tag = sandbox.color_tag
    make_default = request.POST.get("is_default") == "on"

    if not name:
        return terminal_view(
            request,
            override_account=sandbox,
            sandbox_feedback={"type": "danger", "message": "Sandbox name cannot be empty."},
        )

    duplicate = (
        PaperAccount.objects.filter(user=request.user, name__iexact=name)
        .exclude(id=sandbox.id)
        .exists()
    )
    if duplicate:
        return terminal_view(
            request,
            override_account=sandbox,
            sandbox_feedback={"type": "danger", "message": f'Another sandbox named "{name}" already exists.'},
        )

    with transaction.atomic():
        sandbox.name = name
        sandbox.description = description
        sandbox.color_tag = color_tag
        if make_default and not sandbox.is_default:
            PaperAccount.objects.filter(user=request.user, is_default=True).update(is_default=False)
            sandbox.is_default = True
        sandbox.save(update_fields=["name", "description", "color_tag", "is_default", "updated_at"])

    return terminal_view(
        request,
        override_account=sandbox,
        sandbox_feedback={"type": "success", "message": f'Updated sandbox "{sandbox.name}".'},
    )


@login_required
@require_POST
def delete_sandbox_view(request, sandbox_id):
    """Deletes a virtual sandbox as long as the user retains at least one remaining sandbox."""
    sandbox = get_object_or_404(PaperAccount, id=sandbox_id, user=request.user, is_active=True)
    total_active = PaperAccount.objects.filter(user=request.user, is_active=True).count()
    if total_active <= 1:
        return terminal_view(
            request,
            override_account=sandbox,
            sandbox_feedback={"type": "warning", "message": "You must keep at least one active virtual sandbox."},
        )

    deleted_name = sandbox.name
    was_default = sandbox.is_default
    with transaction.atomic():
        sandbox.delete()
        next_sandbox = PaperAccount.get_default_for_user(request.user)
        if was_default and not next_sandbox.is_default:
            next_sandbox.is_default = True
            next_sandbox.save(update_fields=["is_default", "updated_at"])

    request.session[_ACTIVE_SANDBOX_SESSION_KEY] = str(next_sandbox.id)
    return terminal_view(
        request,
        override_account=next_sandbox,
        sandbox_feedback={"type": "info", "message": f'Deleted sandbox "{deleted_name}". Switched to "{next_sandbox.name}".'},
    )


@login_required
@require_POST
def cancel_order_view(request, order_id):
    """Cancels a pending limit or stop-loss order in its owning sandbox."""
    order = get_object_or_404(PaperOrder, id=order_id, account__user=request.user)
    PaperTradingExecutionEngine.cancel_order(order)
    return terminal_view(request, override_account=order.account)


@login_required
@require_POST
def square_off_position_view(request, position_id):
    """Automatically squares off an open position at market price in its owning sandbox."""
    position = get_object_or_404(PaperPosition, id=position_id, account__user=request.user)
    PaperTradingExecutionEngine.square_off_position(position)
    return terminal_view(request, override_account=position.account)


@login_required
@require_POST
def update_position_brackets_view(request, position_id):
    """Updates or clears Stop-Loss and Target brackets on an existing open position."""
    position = get_object_or_404(PaperPosition, id=position_id, account__user=request.user)
    raw_sl = request.POST.get("stop_loss_price", "").strip()
    raw_target = request.POST.get("target_price", "").strip()

    try:
        sl_val = Decimal(raw_sl) if raw_sl else None
        target_val = Decimal(raw_target) if raw_target else None
        PaperTradingExecutionEngine.update_position_brackets(position, stop_loss=sl_val, target=target_val)
        feedback = {
            "type": "success",
            "message": f"Updated GTT brackets for {position.listing.symbol} ({position.listing.exchange.code}).",
        }
    except Exception as exc:
        feedback = {
            "type": "danger",
            "message": f"Could not update brackets for {position.listing.symbol}: {exc}",
        }

    return terminal_view(request, override_account=position.account, sandbox_feedback=feedback)


@login_required
@require_POST
def bulk_import_orders_view(request):
    """Imports pasted CSV rows (`SYMBOL[, EXCHANGE], QTY, PRICE[, YYYY-MM-DD]`) as CUSTOM CNC entries."""
    account = _resolve_active_sandbox(request, explicit_sandbox_id=request.POST.get("sandbox_id"))
    raw_payload = request.POST.get("csv_payload", "").strip()
    if not raw_payload:
        return terminal_view(
            request,
            override_account=account,
            sandbox_feedback={"type": "warning", "message": "Paste at least one row to import."},
        )

    parsed_rows = []
    parse_errors: list[str] = []

    for line_no, raw_line in enumerate(raw_payload.splitlines(), start=1):
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        parts = [p.strip() for p in (line.split(",") if "," in line else line.split())]
        if line_no == 1 and parts and parts[0].lower() in ("symbol", "ticker", "stock"):
            continue
        if len(parts) < 3:
            parse_errors.append(f"Line {line_no}: expected SYMBOL, QTY, PRICE")
            continue

        symbol = parts[0].upper()
        # Optional exchange column if 2nd token is NSE/BSE
        if len(parts) >= 4 and parts[1].upper() in ("NSE", "BSE"):
            exch = parts[1].upper()
            qty_raw, price_raw = parts[2], parts[3]
            date_raw = parts[4] if len(parts) >= 5 else ""
        else:
            exch = None
            qty_raw, price_raw = parts[1], parts[2]
            date_raw = parts[3] if len(parts) >= 4 else ""

        try:
            qty = int(qty_raw)
            price = Decimal(price_raw)
            if qty <= 0 or price <= Decimal("0.00"):
                raise ValueError
        except Exception:
            parse_errors.append(f"Line {line_no} ({symbol}): invalid quantity or price")
            continue

        trade_ts = None
        if date_raw:
            try:
                parsed_date = datetime.strptime(date_raw, "%Y-%m-%d").date()
                if parsed_date <= timezone.localdate():
                    trade_ts = timezone.make_aware(datetime.combine(parsed_date, time(15, 25)))
            except ValueError:
                parse_errors.append(f"Line {line_no} ({symbol}): invalid date '{date_raw}' (use YYYY-MM-DD)")
                continue

        listing = ExchangeListing.resolve_by_symbol(symbol, exchange_code=exch)
        if not listing:
            matches = smart_stock_search(symbol, limit=1, allow_external_lookup=False)
            listing = matches[0] if matches else None
        if not listing:
            parse_errors.append(f"Line {line_no}: unknown symbol '{symbol}'")
            continue

        parsed_rows.append({
            "listing": listing,
            "quantity": qty,
            "price": price,
            "trade_timestamp": trade_ts,
        })

    result = PaperTradingExecutionEngine.bulk_import_custom_orders(account, parsed_rows) if parsed_rows else {"imported": 0, "failed": []}
    all_errors = parse_errors + result["failed"]
    imported = result["imported"]

    if imported and not all_errors:
        feedback = {
            "type": "success",
            "message": f'Imported {imported} custom CNC position(s) into "{account.name}".',
        }
    elif imported and all_errors:
        feedback = {
            "type": "warning",
            "message": f'Imported {imported} position(s), skipped {len(all_errors)} row(s): {"; ".join(all_errors[:3])}',
        }
    else:
        feedback = {
            "type": "danger",
            "message": f'Import failed: {"; ".join(all_errors[:3]) or "No valid rows found."}',
        }

    account.refresh_from_db()
    return terminal_view(request, override_account=account, sandbox_feedback=feedback)


@login_required
@require_GET
def export_positions_csv_view(request):
    """Downloads open positions for the active sandbox as CSV."""
    account = _resolve_active_sandbox(request, explicit_sandbox_id=request.GET.get("sandbox"))
    positions = account.positions.select_related("listing__instrument", "listing__exchange").exclude(quantity=0)
    equity = account.total_portfolio_value

    response = HttpResponse(content_type="text/csv")
    safe_name = "".join(c if c.isalnum() or c in ("-", "_") else "_" for c in account.name)
    response["Content-Disposition"] = f'attachment; filename="kuberlens_{safe_name}_positions.csv"'

    writer = csv.writer(response)
    writer.writerow(["Sandbox", "Symbol", "Exchange", "Product", "Side", "Quantity", "Avg Price", "LTP", "Invested", "Current Value", "Weight %", "MTM P&L", "MTM %", "Stop Loss", "Target"])
    for pos in positions:
        weight = round((pos.current_market_value / equity) * Decimal("100.0"), 2) if equity > Decimal("0.00") else Decimal("0.00")
        writer.writerow([
            account.name,
            pos.listing.symbol,
            pos.listing.exchange.code,
            pos.product_type,
            pos.side,
            pos.quantity,
            f"{pos.average_price:.2f}",
            f"{pos.current_price:.2f}",
            f"{pos.invested_value:.2f}",
            f"{pos.current_market_value:.2f}",
            f"{weight:.2f}",
            f"{pos.unrealized_pnl:.2f}",
            f"{pos.unrealized_pnl_percent:.2f}",
            f"{pos.stop_loss:.2f}" if pos.stop_loss else "",
            f"{pos.target:.2f}" if pos.target else "",
        ])
    return response


@login_required
@require_GET
def export_tradebook_csv_view(request):
    """Downloads immutable Tradebook executions for the active sandbox as CSV."""
    account = _resolve_active_sandbox(request, explicit_sandbox_id=request.GET.get("sandbox"))
    trades = account.trades.select_related("listing__exchange", "order").order_by("-executed_at")

    response = HttpResponse(content_type="text/csv")
    safe_name = "".join(c if c.isalnum() or c in ("-", "_") else "_" for c in account.name)
    response["Content-Disposition"] = f'attachment; filename="kuberlens_{safe_name}_tradebook.csv"'

    writer = csv.writer(response)
    writer.writerow(["Executed At", "Sandbox", "Symbol", "Exchange", "Side", "Product", "Order Type", "Quantity", "Fill Price", "Turnover", "Brokerage", "STT", "Exchange Charges", "GST", "SEBI Charges", "Stamp Duty", "Total Charges", "Realized P&L"])
    for t in trades:
        writer.writerow([
            timezone.localtime(t.executed_at).strftime("%Y-%m-%d %H:%M:%S"),
            account.name,
            t.listing.symbol,
            t.listing.exchange.code,
            t.trade_side,
            t.product_type,
            t.order.order_type,
            t.quantity,
            f"{t.execution_price:.2f}",
            f"{t.turnover:.2f}",
            f"{t.brokerage:.2f}",
            f"{t.stt:.2f}",
            f"{t.exchange_charges:.2f}",
            f"{t.gst:.2f}",
            f"{t.sebi_charges:.2f}",
            f"{t.stamp_duty:.2f}",
            f"{t.total_charges:.2f}",
            f"{t.net_realized_pnl:.2f}" if t.net_realized_pnl is not None else "",
        ])
    return response


def _handle_bulk_delete(request, deleter_fn, singular_label: str, plural_label: str, extra_note: str = ""):
    """Shared handler for bulk-deleting selected positions, orders, or trades within the active sandbox."""
    account = _resolve_active_sandbox(request, explicit_sandbox_id=request.POST.get("sandbox_id"))
    selected_ids = request.POST.getlist("selected_ids")
    deleted_count = deleter_fn(account, selected_ids)

    if deleted_count == 0:
        feedback = {
            "type": "warning",
            "message": f'No matching {plural_label} were selected in "{account.name}".',
        }
    else:
        noun = singular_label if deleted_count == 1 else plural_label
        note = f" {extra_note}" if extra_note else ""
        feedback = {
            "type": "info",
            "message": f'Deleted {deleted_count} {noun} from "{account.name}".{note}',
        }

    account.refresh_from_db()
    return terminal_view(request, override_account=account, sandbox_feedback=feedback)


@login_required
@require_POST
def delete_selected_positions_view(request):
    """Deletes checked open positions in the active sandbox and refunds Long cost basis."""
    return _handle_bulk_delete(
        request,
        PaperTradingExecutionEngine.delete_positions,
        "open position",
        "open positions",
        extra_note="Long cost basis refunded to Available Cash.",
    )


@login_required
@require_POST
def delete_selected_orders_view(request):
    """Deletes checked orders in the active sandbox (releasing pending margin first)."""
    return _handle_bulk_delete(
        request,
        PaperTradingExecutionEngine.delete_orders,
        "order",
        "orders",
    )


@login_required
@require_POST
def delete_selected_trades_view(request):
    """Deletes checked tradebook records in the active sandbox."""
    return _handle_bulk_delete(
        request,
        PaperTradingExecutionEngine.delete_trades,
        "trade record",
        "trade records",
    )


@login_required
@require_POST
def reset_account_view(request):
    """Resets the active (or specified) virtual sandbox to initial or custom capital."""
    account = _resolve_active_sandbox(request, explicit_sandbox_id=request.POST.get("sandbox_id"))
    new_capital = _parse_capital(request.POST.get("capital", "1000000.00"))
    clear_history = request.POST.get("clear_history") in ("1", "true", "on")
    account.reset_account(new_capital, clear_history=clear_history)
    msg = (
        f'Reset "{account.name}" virtual capital to ₹{new_capital:,.2f} and cleared all orders & tradebook history.'
        if clear_history
        else f'Reset "{account.name}" virtual capital to ₹{new_capital:,.2f}.'
    )
    return terminal_view(
        request,
        override_account=account,
        sandbox_feedback={
            "type": "info",
            "message": msg,
        },
    )


@login_required
@require_POST
def export_to_journal_view(request, trade_id):
    """
    1-Click Bridge: Exports a closed paper trade into the immutable TradeJournal.
    Pre-populates execution prices, dates, R:R targets, and checklist verification.
    """
    trade = get_object_or_404(PaperTrade, id=trade_id, account__user=request.user)

    if trade.net_realized_pnl is None:
        return terminal_view(
            request,
            override_account=trade.account,
            sandbox_feedback={
                "type": "warning",
                "message": "Only closed trades with realized P&L can be exported to Trade Journal.",
            },
        )

    if trade.journal_entry:
        return terminal_view(request, override_account=trade.account)

    qty_dec = Decimal(str(trade.quantity))
    if trade.trade_side == OrderSide.SELL:
        entry_price = trade.execution_price - ((trade.net_realized_pnl + trade.total_charges) / qty_dec)
    else:
        entry_price = trade.execution_price + ((trade.net_realized_pnl + trade.total_charges) / qty_dec)

    entry_price = max(Decimal("1.00"), round(entry_price, 2))
    entry_date = trade.order.created_at.date()
    exit_date = trade.executed_at.date()

    stop_loss = trade.order.stop_loss_price or round(entry_price * Decimal("0.95"), 2)
    target_price = trade.order.target_price or round(entry_price * Decimal("1.10"), 2)

    if trade.order.target_price and trade.execution_price >= trade.order.target_price:
        status = TradeJournalStatus.TARGET_HIT
    elif trade.order.stop_loss_price and trade.execution_price <= trade.order.stop_loss_price:
        status = TradeJournalStatus.STOPPED_OUT
    else:
        status = TradeJournalStatus.CLOSED

    ret_pct = round(((trade.execution_price - entry_price) / entry_price * Decimal("100.0")), 2)

    strategy_name = (
        trade.order.setup.get_strategy_display()
        if trade.order.setup
        else ("Delivery Swing" if trade.product_type == ProductType.CNC else "Intraday Momentum")
    )

    journal = TradeJournal.objects.create(
        user=request.user,
        listing=trade.listing,
        setup=trade.order.setup,
        strategy=f"[{trade.account.name}] {strategy_name}"[:50],
        entry_date=entry_date,
        entry_price=entry_price,
        quantity=trade.quantity,
        stop_loss=stop_loss,
        target_price=target_price,
        exit_date=exit_date,
        exit_price=trade.execution_price,
        realised_pnl=trade.net_realized_pnl,
        realised_pnl_percent=ret_pct,
        status=status,
        entry_reason=trade.order.notes or f"Simulated paper trade ({trade.account.name}) via KuberLens Terminal.",
        exit_reason="Position closed in paper trading terminal.",
        lessons_learned="Automated paper trade retrospective.",
        checklist_completed=True,
    )

    trade.journal_entry = journal
    trade.save(update_fields=["journal_entry"])

    return terminal_view(request, override_account=trade.account)
