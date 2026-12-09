"""
Tests for PaperTrading Module - Phase 1: Foundation & Models.
Validates virtual account auto-provisioning, financial properties,
order and position lifecycle, MTM PnL math, and account reset mechanics.
"""
from decimal import Decimal
import pytest

from apps.instruments.models import Exchange, ExchangeListing, Instrument
from apps.paper_trading.models import (
    OrderSide,
    OrderStatus,
    OrderType,
    PaperAccount,
    PaperOrder,
    PaperPosition,
    PaperTrade,
    PositionSide,
    ProductType,
)


@pytest.fixture
def paper_setup(db, django_user_model):
    user = django_user_model.objects.create_user(
        username="trader_vikram",
        email="vikram@example.com",
        password="securepass123",
    )
    exchange = Exchange.objects.create(code="NSE", name="National Stock Exchange", country="India", currency="INR")
    instrument = Instrument.objects.create(
        isin="INE002A01018",
        display_name="RELIANCE",
        legal_name="Reliance Industries Limited",
        sector="Energy",
    )
    listing = ExchangeListing.objects.create(
        instrument=instrument,
        exchange=exchange,
        symbol="RELIANCE",
        is_tradeable=True,
    )
    account = PaperAccount.objects.get(user=user)
    return {
        "user": user,
        "exchange": exchange,
        "instrument": instrument,
        "listing": listing,
        "account": account,
    }


@pytest.mark.django_db
class TestPaperTradingModels:
    def test_auto_provisioning_signal_creates_account(self, paper_setup):
        """Verify new users automatically receive a PaperAccount with ₹10 Lakhs."""
        account = paper_setup["account"]
        assert account is not None
        assert account.initial_capital == Decimal("1000000.00")
        assert account.cash_balance == Decimal("1000000.00")
        assert account.available_margin == Decimal("1000000.00")
        assert account.margin_utilized == Decimal("0.00")
        assert account.realized_pnl == Decimal("0.00")
        assert account.is_active is True

    def test_paper_order_creation_and_properties(self, paper_setup):
        """Verify order lifecycle creation and status checks."""
        account = paper_setup["account"]
        listing = paper_setup["listing"]

        order = PaperOrder.objects.create(
            account=account,
            listing=listing,
            order_side=OrderSide.BUY,
            product_type=ProductType.CNC,
            order_type=OrderType.LIMIT,
            quantity=50,
            limit_price=Decimal("2500.00"),
            target_price=Decimal("2750.00"),
            stop_loss_price=Decimal("2380.00"),
            status=OrderStatus.PENDING,
        )

        assert order.is_active is True
        assert order.status == OrderStatus.PENDING
        assert order.quantity == 50
        assert order.target_price == Decimal("2750.00")
        assert "BUY 50x RELIANCE" in str(order)

    def test_long_position_mtm_recalculation(self, paper_setup):
        """Verify Long position invested value, current market value, and unrealized P&L."""
        account = paper_setup["account"]
        listing = paper_setup["listing"]

        # User bought 100 shares @ ₹2,500 = ₹2,50,000 cost basis
        position = PaperPosition.objects.create(
            account=account,
            listing=listing,
            product_type=ProductType.CNC,
            quantity=100,
            average_price=Decimal("2500.00"),
            current_price=Decimal("2500.00"),
            unrealized_pnl=Decimal("0.00"),
        )

        assert position.side == PositionSide.LONG
        assert position.invested_value == Decimal("250000.00")
        assert position.current_market_value == Decimal("250000.00")
        assert position.unrealized_pnl_percent == Decimal("0.00")

        # Price rallies to ₹2,650 (+₹150/share, +6.0%)
        position.recalculate_pnl(Decimal("2650.00"))
        assert position.unrealized_pnl == Decimal("15000.00")
        assert position.unrealized_pnl_percent == Decimal("6.00")
        assert position.current_market_value == Decimal("265000.00")

        # Account properties reflect floating gain
        account.cash_balance = Decimal("750000.00")  # ₹10L - ₹2.5L invested
        account.save()
        assert account.unrealized_pnl == Decimal("15000.00")
        assert account.total_portfolio_value == Decimal("1015000.00")
        assert account.total_pnl == Decimal("15000.00")
        assert account.total_return_pct == Decimal("1.50")

    def test_short_intraday_position_mtm_recalculation(self, paper_setup):
        """Verify Short MIS position profit math on price drops."""
        account = paper_setup["account"]
        listing = paper_setup["listing"]

        # Shorted 200 shares @ ₹2,500
        position = PaperPosition.objects.create(
            account=account,
            listing=listing,
            product_type=ProductType.MIS,
            quantity=-200,
            average_price=Decimal("2500.00"),
            current_price=Decimal("2500.00"),
            unrealized_pnl=Decimal("0.00"),
        )

        assert position.side == PositionSide.SHORT
        assert position.invested_value == Decimal("500000.00")

        # Price drops to ₹2,400 (Short makes +₹100/share = +₹20,000 gain)
        position.recalculate_pnl(Decimal("2400.00"))
        assert position.unrealized_pnl == Decimal("20000.00")
        assert position.unrealized_pnl_percent == Decimal("4.00")

    def test_paper_tradebook_itemized_record(self, paper_setup):
        """Verify executed tradebook record with Indian statutory tax itemization."""
        account = paper_setup["account"]
        listing = paper_setup["listing"]

        order = PaperOrder.objects.create(
            account=account,
            listing=listing,
            order_side=OrderSide.BUY,
            product_type=ProductType.CNC,
            order_type=OrderType.MARKET,
            quantity=100,
            status=OrderStatus.FILLED,
            filled_quantity=100,
        )

        trade = PaperTrade.objects.create(
            account=account,
            order=order,
            listing=listing,
            trade_side=OrderSide.BUY,
            product_type=ProductType.CNC,
            execution_price=Decimal("2500.00"),
            quantity=100,
            turnover=Decimal("250000.00"),
            brokerage=Decimal("20.00"),
            stt=Decimal("250.00"),            # 0.1% of ₹2,50,000
            exchange_charges=Decimal("7.43"),
            gst=Decimal("4.94"),              # 18% of (20 + 7.43)
            sebi_charges=Decimal("0.25"),
            stamp_duty=Decimal("37.50"),       # 0.015% of ₹2,50,000
            total_charges=Decimal("320.12"),
        )

        assert trade.turnover == Decimal("250000.00")
        assert trade.total_charges == Decimal("320.12")
        assert "Trade: BUY 100x RELIANCE" in str(trade)

    def test_account_clean_reset(self, paper_setup):
        """Verify account reset cleans up positions, cancels open orders, and restores cash."""
        account = paper_setup["account"]
        listing = paper_setup["listing"]

        # Create active position and pending order
        PaperPosition.objects.create(
            account=account,
            listing=listing,
            product_type=ProductType.CNC,
            quantity=50,
            average_price=Decimal("2500.00"),
            current_price=Decimal("2400.00"),
            unrealized_pnl=Decimal("-5000.00"),
        )
        pending_order = PaperOrder.objects.create(
            account=account,
            listing=listing,
            order_side=OrderSide.BUY,
            product_type=ProductType.CNC,
            order_type=OrderType.LIMIT,
            quantity=25,
            limit_price=Decimal("2300.00"),
            status=OrderStatus.PENDING,
        )

        account.cash_balance = Decimal("850000.00")
        account.realized_pnl = Decimal("-25000.00")
        account.save()

        # Reset account with ₹5,00,000 custom capital
        account.reset_account(new_capital=Decimal("500000.00"))

        account.refresh_from_db()
        assert account.initial_capital == Decimal("500000.00")
        assert account.cash_balance == Decimal("500000.00")
        assert account.realized_pnl == Decimal("0.00")
        assert account.positions.count() == 0

        pending_order.refresh_from_db()
        assert pending_order.status == OrderStatus.CANCELLED
        assert "Account reset" in pending_order.rejection_reason


@pytest.mark.django_db
class TestPaperTradingExecutionAndTaxes:
    def test_tax_calculator_cnc_delivery_buy(self):
        """Verify Indian statutory charges on a ₹1,00,000 CNC Buy."""
        from services.paper_trading.tax_calculator import IndianTaxCalculator

        tax = IndianTaxCalculator.calculate(
            quantity=100,
            price=Decimal("1000.00"),  # Turnover = ₹1,00,000
            side="BUY",
            product_type="CNC",
        )
        assert tax.turnover == Decimal("100000.00")
        assert tax.brokerage == Decimal("20.00")       # Capped at ₹20
        assert tax.stt == Decimal("100.00")            # 0.1% on delivery
        assert tax.exchange_charges == Decimal("2.97") # 0.00297%
        assert tax.stamp_duty == Decimal("15.00")      # 0.015% on buy
        assert tax.gst == Decimal("4.13")              # 18% of (20 + 2.97) = 4.1346 -> 4.13
        assert tax.sebi_charges == Decimal("0.10")     # 0.0001%
        assert tax.total_charges > Decimal("140.00")

    def test_tax_calculator_mis_intraday_sell(self):
        """Verify STT and stamp duty exemption on MIS intraday sell."""
        from services.paper_trading.tax_calculator import IndianTaxCalculator

        tax = IndianTaxCalculator.calculate(
            quantity=100,
            price=Decimal("1000.00"),  # Turnover = ₹1,00,000
            side="SELL",
            product_type="MIS",
        )
        assert tax.turnover == Decimal("100000.00")
        assert tax.stt == Decimal("25.00")             # 0.025% on MIS sell
        assert tax.stamp_duty == Decimal("0.00")       # Stamp duty is ₹0 on sell

    def test_market_buy_execution_and_slippage(self, paper_setup):
        """Verify market order placement immediately executes with realistic slippage."""
        from apps.market.models import MarketQuote
        from services.paper_trading.engine import PaperTradingExecutionEngine
        from django.utils import timezone

        account = paper_setup["account"]
        listing = paper_setup["listing"]

        # Mock current quote at ₹2,500
        MarketQuote.objects.create(
            listing=listing,
            price=Decimal("2500.00"),
            change=Decimal("10.00"),
            change_percent=Decimal("0.40"),
            open=Decimal("2490.00"),
            high=Decimal("2510.00"),
            low=Decimal("2485.00"),
            close=Decimal("2500.00"),
            previous_close=Decimal("2490.00"),
            volume=100000,
            source_provider="JUGAAD",
            source_timestamp=timezone.now(),
            retrieved_at=timezone.now(),
        )

        initial_cash = account.cash_balance
        order = PaperTradingExecutionEngine.place_order(
            account=account,
            listing=listing,
            order_side=OrderSide.BUY,
            product_type=ProductType.CNC,
            order_type=OrderType.MARKET,
            quantity=10,
        )

        assert order.status == OrderStatus.FILLED
        assert order.filled_quantity == 10
        # Ask price includes +0.05% slippage: 2500 * 1.0005 = 2501.25
        trade = order.trades.first()
        assert trade is not None
        assert trade.execution_price == Decimal("2501.25")
        assert trade.turnover == Decimal("25012.50")

        # Position is created
        pos = PaperPosition.objects.get(account=account, listing=listing, product_type=ProductType.CNC)
        assert pos.quantity == 10
        assert pos.average_price == Decimal("2501.25")

        # Cash balance deducted by turnover + charges
        account.refresh_from_db()
        assert account.cash_balance < initial_cash - Decimal("25012.50")

    def test_insufficient_margin_rejection(self, paper_setup):
        """Verify orders exceeding available cash are cleanly rejected."""
        from services.paper_trading.engine import PaperTradingExecutionEngine

        account = paper_setup["account"]
        listing = paper_setup["listing"]
        account.cash_balance = Decimal("5000.00")
        account.save()

        order = PaperTradingExecutionEngine.place_order(
            account=account,
            listing=listing,
            order_side=OrderSide.BUY,
            product_type=ProductType.CNC,
            order_type=OrderType.LIMIT,
            quantity=100,
            limit_price=Decimal("2500.00"),  # Requires ₹2,50,000 > ₹5,000 available
        )

        assert order.status == OrderStatus.REJECTED
        assert "Insufficient funds" in order.rejection_reason

    def test_cnc_sell_without_holdings_rejected(self, paper_setup):
        """Verify delivery sell is rejected when user has no underlying holdings."""
        from services.paper_trading.engine import PaperTradingExecutionEngine

        account = paper_setup["account"]
        listing = paper_setup["listing"]

        order = PaperTradingExecutionEngine.place_order(
            account=account,
            listing=listing,
            order_side=OrderSide.SELL,
            product_type=ProductType.CNC,
            order_type=OrderType.MARKET,
            quantity=50,
        )

        assert order.status == OrderStatus.REJECTED
        assert "Insufficient CNC holdings" in order.rejection_reason

    def test_limit_order_pending_and_cancellation(self, paper_setup):
        """Verify limit order locking margin and unlocking upon cancellation."""
        from apps.market.models import MarketQuote
        from services.paper_trading.engine import PaperTradingExecutionEngine
        from django.utils import timezone

        account = paper_setup["account"]
        listing = paper_setup["listing"]

        # Market is currently ₹2,500
        MarketQuote.objects.create(
            listing=listing,
            price=Decimal("2500.00"),
            change=Decimal("0.00"),
            change_percent=Decimal("0.00"),
            open=Decimal("2500.00"),
            high=Decimal("2500.00"),
            low=Decimal("2500.00"),
            close=Decimal("2500.00"),
            previous_close=Decimal("2500.00"),
            volume=50000,
            source_provider="JUGAAD",
            source_timestamp=timezone.now(),
            retrieved_at=timezone.now(),
        )

        # Place BUY limit below market: 100 shares @ ₹2,000 = ₹2,00,000 margin
        order = PaperTradingExecutionEngine.place_order(
            account=account,
            listing=listing,
            order_side=OrderSide.BUY,
            product_type=ProductType.CNC,
            order_type=OrderType.LIMIT,
            quantity=100,
            limit_price=Decimal("2000.00"),
        )

        assert order.status == OrderStatus.PENDING
        account.refresh_from_db()
        assert account.margin_utilized == Decimal("200000.00")

        # Cancel order
        success = PaperTradingExecutionEngine.cancel_order(order)
        assert success is True
        order.refresh_from_db()
        assert order.status == OrderStatus.CANCELLED

        # Margin is unlocked
        account.refresh_from_db()
        assert account.margin_utilized == Decimal("0.00")

    def test_roundtrip_buy_and_sell_realized_pnl(self, paper_setup):
        """Verify full round-trip trade: Buy 100 @ 1,000, Sell 100 @ 1,100."""
        from apps.market.models import MarketQuote
        from services.paper_trading.engine import PaperTradingExecutionEngine
        from django.utils import timezone

        account = paper_setup["account"]
        listing = paper_setup["listing"]

        q = MarketQuote.objects.create(
            listing=listing,
            price=Decimal("1000.00"),
            change=Decimal("0.00"),
            change_percent=Decimal("0.00"),
            open=Decimal("1000.00"),
            high=Decimal("1000.00"),
            low=Decimal("1000.00"),
            close=Decimal("1000.00"),
            previous_close=Decimal("1000.00"),
            volume=50000,
            source_provider="JUGAAD",
            source_timestamp=timezone.now(),
            retrieved_at=timezone.now(),
        )

        # 1. Buy 100 shares
        buy_order = PaperTradingExecutionEngine.place_order(
            account=account,
            listing=listing,
            order_side=OrderSide.BUY,
            product_type=ProductType.CNC,
            order_type=OrderType.MARKET,
            quantity=100,
        )
        assert buy_order.status == OrderStatus.FILLED

        pos = PaperPosition.objects.get(account=account, listing=listing, product_type=ProductType.CNC)
        assert pos.quantity == 100

        # 2. Market rallies to ₹1,100
        q.price = Decimal("1100.00")
        q.save()

        # 3. Sell 100 shares
        sell_order = PaperTradingExecutionEngine.place_order(
            account=account,
            listing=listing,
            order_side=OrderSide.SELL,
            product_type=ProductType.CNC,
            order_type=OrderType.MARKET,
            quantity=100,
        )
        assert sell_order.status == OrderStatus.FILLED

        # Position should be closed and deleted
        assert PaperPosition.objects.filter(account=account, listing=listing).count() == 0

        # Account should register net positive realized P&L (~₹9,500 after taxes)
        account.refresh_from_db()
        assert account.realized_pnl > Decimal("9000.00")
        sell_trade = sell_order.trades.first()
        assert sell_trade.net_realized_pnl is not None
        assert sell_trade.net_realized_pnl > Decimal("9000.00")

    def test_square_off_position_helper(self, paper_setup):
        """Verify square_off_position closes out an active position."""
        from services.paper_trading.engine import PaperTradingExecutionEngine

        account = paper_setup["account"]
        listing = paper_setup["listing"]

        # User has Long position of 50 shares
        pos = PaperPosition.objects.create(
            account=account,
            listing=listing,
            product_type=ProductType.CNC,
            quantity=50,
            average_price=Decimal("100.00"),
            current_price=Decimal("100.00"),
        )

        exit_order = PaperTradingExecutionEngine.square_off_position(pos)
        assert exit_order is not None
        assert exit_order.status == OrderStatus.FILLED
        assert exit_order.order_side == OrderSide.SELL
        assert exit_order.quantity == 50

        # Position should now be deleted
        assert PaperPosition.objects.filter(account=account, listing=listing).count() == 0

    def test_bracket_target_and_stop_loss_trigger(self, paper_setup):
        """Verify pending bracket orders auto-squareoff when market touches target."""
        from apps.market.models import MarketQuote
        from services.paper_trading.engine import PaperTradingExecutionEngine
        from django.utils import timezone

        account = paper_setup["account"]
        listing = paper_setup["listing"]

        quote = MarketQuote.objects.create(
            listing=listing,
            price=Decimal("1000.00"),
            change=Decimal("0.00"),
            change_percent=Decimal("0.00"),
            open=Decimal("1000.00"),
            high=Decimal("1000.00"),
            low=Decimal("1000.00"),
            close=Decimal("1000.00"),
            previous_close=Decimal("1000.00"),
            volume=50000,
            source_provider="JUGAAD",
            source_timestamp=timezone.now(),
            retrieved_at=timezone.now(),
        )

        # Position with Target = ₹1,100, Stop Loss = ₹950
        PaperPosition.objects.create(
            account=account,
            listing=listing,
            product_type=ProductType.CNC,
            quantity=10,
            average_price=Decimal("1000.00"),
            current_price=Decimal("1000.00"),
            target=Decimal("1100.00"),
            stop_loss=Decimal("950.00"),
        )

        # Market rallies to ₹1,120 (Target triggered)
        quote.price = Decimal("1120.00")
        quote.save()

        PaperTradingExecutionEngine.evaluate_pending_orders_and_brackets(account=account)

        # Position auto-squared off
        assert PaperPosition.objects.filter(account=account, listing=listing).count() == 0


@pytest.mark.django_db
class TestPaperTradingViews:
    def test_order_drawer_get_anonymous_redirect(self, client, paper_setup):
        """Anonymous user is redirected to login."""
        listing = paper_setup["listing"]
        from django.urls import reverse

        url = reverse("paper_trading:order_drawer", kwargs={"symbol": listing.symbol})
        response = client.get(url)
        assert response.status_code == 302
        assert "/accounts/login/" in response.url

    def test_order_drawer_get_authenticated(self, client, paper_setup):
        """Authenticated user gets drawer partial with prefilled quote and margin."""
        user = paper_setup["user"]
        listing = paper_setup["listing"]
        from django.urls import reverse

        client.force_login(user)
        url = reverse("paper_trading:order_drawer", kwargs={"symbol": listing.symbol})
        response = client.get(url)

        assert response.status_code == 200
        assert listing.symbol.encode() in response.content
        assert b"Available Cash:" in response.content
        assert b"paperOrderOffcanvas" in response.content

    def test_estimate_charges_api(self, client, paper_setup):
        """Verify the estimate charges JSON API returns accurate calculations."""
        user = paper_setup["user"]
        from django.urls import reverse

        client.force_login(user)
        url = reverse("paper_trading:estimate_charges")
        response = client.get(url, {
            "quantity": 100,
            "price": "1000.00",
            "side": "BUY",
            "product_type": "CNC",
        })

        assert response.status_code == 200
        data = response.json()
        assert data["status"] == "success"
        assert data["turnover"] == 100000.00
        assert data["brokerage"] == 20.00
        assert data["stt"] == 100.00
        assert data["total_charges"] > 140.00

    def test_place_order_post_success(self, client, paper_setup):
        """Placing a valid market buy order executes and returns confirmation."""
        user = paper_setup["user"]
        listing = paper_setup["listing"]
        from apps.market.models import MarketQuote
        from django.utils import timezone
        from django.urls import reverse

        MarketQuote.objects.create(
            listing=listing,
            price=Decimal("1500.00"),
            change=Decimal("0.00"),
            change_percent=Decimal("0.00"),
            open=Decimal("1500.00"),
            high=Decimal("1500.00"),
            low=Decimal("1500.00"),
            close=Decimal("1500.00"),
            previous_close=Decimal("1500.00"),
            volume=20000,
            source_provider="JUGAAD",
            source_timestamp=timezone.now(),
            retrieved_at=timezone.now(),
        )

        client.force_login(user)
        url = reverse("paper_trading:order_place")
        response = client.post(url, {
            "symbol": listing.symbol,
            "order_side": "BUY",
            "product_type": "CNC",
            "order_type": "MARKET",
            "quantity": 10,
        })

        assert response.status_code == 200
        assert b"Order Executed Successfully" in response.content
        assert b"FILLED" in response.content

        # Verify database record
        order = PaperOrder.objects.filter(account__user=user, listing=listing).first()
        assert order is not None
        assert order.status == OrderStatus.FILLED

    def test_place_order_post_rejection_no_holdings(self, client, paper_setup):
        """Attempting to sell CNC without holdings returns Order Rejected partial."""
        user = paper_setup["user"]
        listing = paper_setup["listing"]
        from django.urls import reverse

        client.force_login(user)
        url = reverse("paper_trading:order_place")
        response = client.post(url, {
            "symbol": listing.symbol,
            "order_side": "SELL",
            "product_type": "CNC",
            "order_type": "MARKET",
            "quantity": 50,
        })

        assert response.status_code == 200
        assert b"Order Rejected" in response.content
        assert b"Insufficient CNC holdings" in response.content

    def test_terminal_view_anonymous_redirect(self, client):
        """Anonymous user is redirected to login from terminal."""
        from django.urls import reverse

        response = client.get(reverse("paper_trading:terminal"))
        assert response.status_code == 302
        assert "/accounts/login/" in response.url

    def test_terminal_view_full_render(self, client, paper_setup):
        """Authenticated user gets terminal dashboard."""
        user = paper_setup["user"]
        from django.urls import reverse

        client.force_login(user)
        response = client.get(reverse("paper_trading:terminal"))
        assert response.status_code == 200
        assert b"Paper Trading Terminal" in response.content
        assert b"Available Cash" in response.content
        assert b"Open Positions" in response.content

    def test_terminal_view_htmx_partial(self, client, paper_setup):
        """HTMX request returns partial without full HTML shell wrapper."""
        user = paper_setup["user"]
        from django.urls import reverse

        client.force_login(user)
        response = client.get(reverse("paper_trading:terminal"), HTTP_HX_REQUEST="true")
        assert response.status_code == 200
        assert b"<!DOCTYPE html>" not in response.content
        assert b"paper-terminal-root" in response.content

    def test_cancel_order_view_htmx(self, client, paper_setup):
        """Cancelling pending order updates terminal."""
        user = paper_setup["user"]
        account = paper_setup["account"]
        listing = paper_setup["listing"]
        from django.urls import reverse

        order = PaperOrder.objects.create(
            account=account,
            listing=listing,
            order_side=OrderSide.BUY,
            product_type=ProductType.CNC,
            order_type=OrderType.LIMIT,
            quantity=10,
            limit_price=Decimal("100.00"),
            status=OrderStatus.PENDING,
        )

        client.force_login(user)
        url = reverse("paper_trading:order_cancel", kwargs={"order_id": order.id})
        response = client.post(url, HTTP_HX_REQUEST="true")
        assert response.status_code == 200

        order.refresh_from_db()
        assert order.status == OrderStatus.CANCELLED

    def test_square_off_position_view_htmx(self, client, paper_setup):
        """Squaring off position via terminal endpoint removes the position."""
        user = paper_setup["user"]
        account = paper_setup["account"]
        listing = paper_setup["listing"]
        from django.urls import reverse

        pos = PaperPosition.objects.create(
            account=account,
            listing=listing,
            product_type=ProductType.CNC,
            quantity=25,
            average_price=Decimal("100.00"),
            current_price=Decimal("100.00"),
        )

        client.force_login(user)
        url = reverse("paper_trading:position_square_off", kwargs={"position_id": pos.id})
        response = client.post(url, HTTP_HX_REQUEST="true")
        assert response.status_code == 200

        assert PaperPosition.objects.filter(id=pos.id).count() == 0

    def test_reset_account_view_htmx(self, client, paper_setup):
        """Resetting account restores capital and wipes positions."""
        user = paper_setup["user"]
        account = paper_setup["account"]
        listing = paper_setup["listing"]
        from django.urls import reverse

        PaperPosition.objects.create(
            account=account,
            listing=listing,
            product_type=ProductType.CNC,
            quantity=50,
            average_price=Decimal("100.00"),
            current_price=Decimal("100.00"),
        )
        account.cash_balance = Decimal("200000.00")
        account.realized_pnl = Decimal("50000.00")
        account.save()

        client.force_login(user)
        url = reverse("paper_trading:account_reset")
        response = client.post(url, {"capital": "750000.00"}, HTTP_HX_REQUEST="true")
        assert response.status_code == 200

        account.refresh_from_db()
        assert account.initial_capital == Decimal("750000.00")
        assert account.cash_balance == Decimal("750000.00")
        assert account.realized_pnl == Decimal("0.00")
        assert account.positions.count() == 0


@pytest.mark.django_db
class TestPaperTradingBehavioralCoachAndJournalBridge:
    def test_behavioral_coach_clean_slate(self, paper_setup):
        """Account with zero trades has a 100 discipline score and clean slate rating."""
        from services.paper_trading.coach import PaperTradingBehavioralCoach

        account = paper_setup["account"]
        report = PaperTradingBehavioralCoach.audit_account(account)

        assert report.discipline_score == 100
        assert report.rating_label == "Clean Slate"
        assert len(report.insights) > 0

    def test_behavioral_coach_naked_exposure_warning(self, paper_setup):
        """Trades placed without stop losses trigger naked exposure warning."""
        from services.paper_trading.coach import PaperTradingBehavioralCoach

        account = paper_setup["account"]
        listing = paper_setup["listing"]

        # Place 3 trades without stop loss
        for _ in range(3):
            order = PaperOrder.objects.create(
                account=account,
                listing=listing,
                order_side=OrderSide.BUY,
                product_type=ProductType.CNC,
                order_type=OrderType.MARKET,
                quantity=10,
                stop_loss_price=None,  # Naked
                status=OrderStatus.FILLED,
            )
            PaperTrade.objects.create(
                account=account,
                order=order,
                listing=listing,
                trade_side=OrderSide.BUY,
                product_type=ProductType.CNC,
                execution_price=Decimal("100.00"),
                quantity=10,
                turnover=Decimal("1000.00"),
            )

        report = PaperTradingBehavioralCoach.audit_account(account)
        assert report.stop_loss_coverage_pct == 0.0
        assert report.discipline_score < 80
        assert any("Naked Exposure" in i.title for i in report.insights)

    def test_behavioral_coach_revenge_trading_detector(self, paper_setup):
        """Re-entry within 15 minutes of a losing trade triggers revenge trading warning."""
        from datetime import timedelta
        from django.utils import timezone
        from services.paper_trading.coach import PaperTradingBehavioralCoach

        account = paper_setup["account"]
        listing = paper_setup["listing"]
        now = timezone.now()

        # Trade 1: Closed with loss
        order1 = PaperOrder.objects.create(
            account=account,
            listing=listing,
            order_side=OrderSide.SELL,
            product_type=ProductType.CNC,
            order_type=OrderType.MARKET,
            quantity=10,
            status=OrderStatus.FILLED,
        )
        t1 = PaperTrade.objects.create(
            account=account,
            order=order1,
            listing=listing,
            trade_side=OrderSide.SELL,
            product_type=ProductType.CNC,
            execution_price=Decimal("90.00"),
            quantity=10,
            turnover=Decimal("900.00"),
            net_realized_pnl=Decimal("-150.00"),  # Loss
        )
        PaperTrade.objects.filter(id=t1.id).update(executed_at=now - timedelta(minutes=5))

        # Trade 2: Immediate re-entry 5 mins later
        order2 = PaperOrder.objects.create(
            account=account,
            listing=listing,
            order_side=OrderSide.BUY,
            product_type=ProductType.CNC,
            order_type=OrderType.MARKET,
            quantity=20,
            status=OrderStatus.FILLED,
        )
        t2 = PaperTrade.objects.create(
            account=account,
            order=order2,
            listing=listing,
            trade_side=OrderSide.BUY,
            product_type=ProductType.CNC,
            execution_price=Decimal("91.00"),
            quantity=20,
            turnover=Decimal("1820.00"),
        )
        PaperTrade.objects.filter(id=t2.id).update(executed_at=now)

        report = PaperTradingBehavioralCoach.audit_account(account)
        assert report.revenge_trading_detected is True
        assert any("Revenge Trading" in i.title for i in report.insights)

    def test_export_to_journal_endpoint(self, client, paper_setup):
        """Exporting a closed paper trade creates an immutable TradeJournal entry."""
        user = paper_setup["user"]
        account = paper_setup["account"]
        listing = paper_setup["listing"]
        from apps.trading.models import TradeJournal
        from django.urls import reverse

        order = PaperOrder.objects.create(
            account=account,
            listing=listing,
            order_side=OrderSide.SELL,
            product_type=ProductType.CNC,
            order_type=OrderType.MARKET,
            quantity=50,
            status=OrderStatus.FILLED,
            target_price=Decimal("1200.00"),
            stop_loss_price=Decimal("950.00"),
            notes="Quant swing breakout test",
        )
        trade = PaperTrade.objects.create(
            account=account,
            order=order,
            listing=listing,
            trade_side=OrderSide.SELL,
            product_type=ProductType.CNC,
            execution_price=Decimal("1100.00"),
            quantity=50,
            turnover=Decimal("55000.00"),
            total_charges=Decimal("65.00"),
            net_realized_pnl=Decimal("4935.00"),
        )

        client.force_login(user)
        url = reverse("paper_trading:export_to_journal", kwargs={"trade_id": trade.id})
        response = client.post(url, HTTP_HX_REQUEST="true")

        assert response.status_code == 200
        assert b"Logged" in response.content

        # Verify TradeJournal entry created
        trade.refresh_from_db()
        assert trade.journal_entry is not None
        journal = trade.journal_entry
        assert journal.user == user
        assert journal.listing == listing
        assert journal.quantity == 50
        assert journal.realised_pnl == Decimal("4935.00")
        assert journal.checklist_completed is True


@pytest.mark.django_db
class TestMultiSandboxPaperTrading:
    def test_create_multiple_sandboxes_and_duplicate_protection(self, client, paper_setup):
        """Users can create multiple isolated sandboxes with custom capital and cannot duplicate names."""
        from django.urls import reverse

        user = paper_setup["user"]
        client.force_login(user)

        create_url = reverse("paper_trading:sandbox_create")

        resp1 = client.post(
            create_url,
            {
                "name": "ICICI Recommendation",
                "description": "ICICI Direct broker calls",
                "initial_capital": "500000.00",
                "color_tag": "blue",
            },
            HTTP_HX_REQUEST="true",
        )
        assert resp1.status_code == 200
        assert b"ICICI Recommendation" in resp1.content

        resp2 = client.post(
            create_url,
            {
                "name": "Person A",
                "description": "Friend swing tips",
                "initial_capital": "250000.00",
                "color_tag": "violet",
                "add_another": "1",
            },
            HTTP_HX_REQUEST="true",
        )
        assert resp2.status_code == 200
        assert b"Person A" in resp2.content

        # Duplicate name (case-insensitive) should be rejected cleanly
        resp_dup = client.post(
            create_url,
            {
                "name": "person a",
                "initial_capital": "100000.00",
                "color_tag": "amber",
            },
            HTTP_HX_REQUEST="true",
        )
        assert resp_dup.status_code == 200
        assert b"already exists" in resp_dup.content

        sandboxes = PaperAccount.objects.filter(user=user)
        assert sandboxes.count() == 3
        icici = sandboxes.get(name="ICICI Recommendation")
        person_a = sandboxes.get(name="Person A")
        assert icici.initial_capital == Decimal("500000.00")
        assert icici.cash_balance == Decimal("500000.00")
        assert person_a.initial_capital == Decimal("250000.00")
        assert person_a.is_default is False

    def test_sandbox_isolation_for_orders_positions_and_reset(self, client, paper_setup):
        """Trades, positions, cash, and capital resets in one sandbox do not affect sibling sandboxes."""
        from django.urls import reverse
        from apps.market.models import MarketQuote
        from django.utils import timezone

        user = paper_setup["user"]
        main_sb = paper_setup["account"]
        listing = paper_setup["listing"]

        MarketQuote.objects.create(
            listing=listing,
            price=Decimal("2500.00"),
            change=Decimal("10.00"),
            change_percent=Decimal("0.40"),
            open=Decimal("2490.00"),
            high=Decimal("2510.00"),
            low=Decimal("2485.00"),
            close=Decimal("2500.00"),
            previous_close=Decimal("2490.00"),
            volume=100000,
            source_provider="JUGAAD",
            source_timestamp=timezone.now(),
            retrieved_at=timezone.now(),
        )

        icici_sb = PaperAccount.objects.create(
            user=user,
            name="ICICI Recommendation",
            initial_capital=Decimal("500000.00"),
            cash_balance=Decimal("500000.00"),
            color_tag="blue",
        )
        person_a_sb = PaperAccount.objects.create(
            user=user,
            name="Person A",
            initial_capital=Decimal("300000.00"),
            cash_balance=Decimal("300000.00"),
            color_tag="violet",
        )

        client.force_login(user)

        # Verify order drawer pre-selects requested sandbox
        drawer_url = reverse("paper_trading:order_drawer", kwargs={"symbol": listing.symbol})
        drawer_resp = client.get(f"{drawer_url}?sandbox={icici_sb.id}", HTTP_HX_REQUEST="true")
        assert drawer_resp.status_code == 200
        assert b"ICICI Recommendation" in drawer_resp.content

        # Place BUY order specifically into ICICI Recommendation sandbox
        place_url = reverse("paper_trading:order_place")
        resp = client.post(
            place_url,
            {
                "symbol": listing.symbol,
                "sandbox_id": str(icici_sb.id),
                "order_side": OrderSide.BUY,
                "product_type": ProductType.CNC,
                "order_type": OrderType.MARKET,
                "quantity": "10",
            },
            HTTP_HX_REQUEST="true",
        )
        assert resp.status_code == 200
        assert b"ICICI Recommendation" in resp.content

        icici_sb.refresh_from_db()
        main_sb.refresh_from_db()
        person_a_sb.refresh_from_db()

        assert PaperPosition.objects.filter(account=icici_sb, listing=listing).exists()
        assert not PaperPosition.objects.filter(account=main_sb, listing=listing).exists()
        assert not PaperPosition.objects.filter(account=person_a_sb, listing=listing).exists()
        assert icici_sb.cash_balance < Decimal("500000.00")
        assert main_sb.cash_balance == Decimal("1000000.00")
        assert person_a_sb.cash_balance == Decimal("300000.00")

        # Resetting Person A must not touch ICICI Recommendation
        reset_url = reverse("paper_trading:account_reset")
        client.post(
            reset_url,
            {"sandbox_id": str(person_a_sb.id), "capital": "400000.00"},
            HTTP_HX_REQUEST="true",
        )
        person_a_sb.refresh_from_db()
        icici_sb.refresh_from_db()
        assert person_a_sb.initial_capital == Decimal("400000.00")
        assert PaperPosition.objects.filter(account=icici_sb, listing=listing).exists()

    def test_switch_update_and_delete_sandbox_lifecycle(self, client, paper_setup):
        """Switching, renaming, setting default, and deleting sandboxes works and protects the last sandbox."""
        from django.urls import reverse

        user = paper_setup["user"]
        main_sb = paper_setup["account"]
        extra_sb = PaperAccount.objects.create(
            user=user,
            name="Person B",
            initial_capital=Decimal("200000.00"),
            cash_balance=Decimal("200000.00"),
            color_tag="amber",
        )

        client.force_login(user)

        # Switch to Person B and verify session persistence on terminal reload
        switch_url = reverse("paper_trading:sandbox_switch", kwargs={"sandbox_id": extra_sb.id})
        resp_sw = client.get(switch_url, HTTP_HX_REQUEST="true")
        assert resp_sw.status_code == 200
        assert f'data-active-sandbox-id="{extra_sb.id}"'.encode() in resp_sw.content

        terminal_resp = client.get(reverse("paper_trading:terminal"), HTTP_HX_REQUEST="true")
        assert f'data-active-sandbox-id="{extra_sb.id}"'.encode() in terminal_resp.content

        # Rename Person B -> Self Analysis and promote to default
        update_url = reverse("paper_trading:sandbox_update", kwargs={"sandbox_id": extra_sb.id})
        resp_upd = client.post(
            update_url,
            {
                "name": "Self Analysis",
                "description": "Personal thesis",
                "color_tag": "emerald",
                "is_default": "on",
            },
            HTTP_HX_REQUEST="true",
        )
        assert resp_upd.status_code == 200
        extra_sb.refresh_from_db()
        main_sb.refresh_from_db()
        assert extra_sb.name == "Self Analysis"
        assert extra_sb.is_default is True
        assert main_sb.is_default is False

        # Delete Self Analysis -> falls back cleanly to Main Sandbox (now promoted to default)
        delete_url = reverse("paper_trading:sandbox_delete", kwargs={"sandbox_id": extra_sb.id})
        resp_del = client.post(delete_url, HTTP_HX_REQUEST="true")
        assert resp_del.status_code == 200
        assert not PaperAccount.objects.filter(id=extra_sb.id).exists()
        main_sb.refresh_from_db()
        assert main_sb.is_default is True

        # Cannot delete the last remaining sandbox
        resp_last = client.post(
            reverse("paper_trading:sandbox_delete", kwargs={"sandbox_id": main_sb.id}),
            HTTP_HX_REQUEST="true",
        )
        assert resp_last.status_code == 200
        assert PaperAccount.objects.filter(id=main_sb.id).exists()
        assert b"keep at least one" in resp_last.content

    def test_reset_account_full_wipe_clears_orders_and_trades_only_for_target_sandbox(self, client, paper_setup):
        """Resetting with clear_history=1 wipes orders/trades/positions in the target sandbox without touching siblings."""
        from django.urls import reverse

        user = paper_setup["user"]
        main_sb = paper_setup["account"]
        listing = paper_setup["listing"]

        sibling_sb = PaperAccount.objects.create(
            user=user,
            name="ICICI Picks",
            initial_capital=Decimal("500000.00"),
            cash_balance=Decimal("500000.00"),
        )

        # Create order + trade + position in both sandboxes
        for sb in (main_sb, sibling_sb):
            order = PaperOrder.objects.create(
                account=sb,
                listing=listing,
                order_side=OrderSide.BUY,
                product_type=ProductType.CNC,
                order_type=OrderType.MARKET,
                quantity=5,
                status=OrderStatus.FILLED,
            )
            PaperTrade.objects.create(
                account=sb,
                order=order,
                listing=listing,
                trade_side=OrderSide.BUY,
                product_type=ProductType.CNC,
                execution_price=Decimal("2000.00"),
                quantity=5,
                turnover=Decimal("10000.00"),
            )
            PaperPosition.objects.create(
                account=sb,
                listing=listing,
                product_type=ProductType.CNC,
                quantity=5,
                average_price=Decimal("2000.00"),
                current_price=Decimal("2000.00"),
            )

        client.force_login(user)
        resp = client.post(
            reverse("paper_trading:account_reset"),
            {
                "sandbox_id": str(main_sb.id),
                "capital": "750000.00",
                "clear_history": "1",
            },
            HTTP_HX_REQUEST="true",
        )
        assert resp.status_code == 200
        assert b"cleared all orders" in resp.content

        main_sb.refresh_from_db()
        assert main_sb.initial_capital == Decimal("750000.00")
        assert main_sb.cash_balance == Decimal("750000.00")
        assert main_sb.positions.count() == 0
        assert main_sb.orders.count() == 0
        assert main_sb.trades.count() == 0

        # Sibling sandbox remains completely intact
        assert sibling_sb.positions.count() == 1
        assert sibling_sb.orders.count() == 1
        assert sibling_sb.trades.count() == 1

    def test_delete_selected_positions_refunds_long_only_and_isolates_sandboxes(self, client, paper_setup):
        """Bulk deleting Long positions refunds cost basis; Short MIS does not inflate cash; sibling IDs are ignored."""
        from django.urls import reverse

        user = paper_setup["user"]
        main_sb = paper_setup["account"]
        listing = paper_setup["listing"]

        main_sb.cash_balance = Decimal("800000.00")
        main_sb.save(update_fields=["cash_balance"])

        sibling_sb = PaperAccount.objects.create(
            user=user,
            name="Person A",
            initial_capital=Decimal("500000.00"),
            cash_balance=Decimal("500000.00"),
        )

        pos_long = PaperPosition.objects.create(
            account=main_sb,
            listing=listing,
            product_type=ProductType.CNC,
            quantity=10,
            average_price=Decimal("2000.00"),
            current_price=Decimal("2050.00"),
        )
        pos_short = PaperPosition.objects.create(
            account=main_sb,
            listing=listing,
            product_type=ProductType.MIS,
            quantity=-5,
            average_price=Decimal("2000.00"),
            current_price=Decimal("1980.00"),
        )
        pos_sibling = PaperPosition.objects.create(
            account=sibling_sb,
            listing=listing,
            product_type=ProductType.CNC,
            quantity=20,
            average_price=Decimal("2000.00"),
            current_price=Decimal("2000.00"),
        )

        client.force_login(user)
        resp = client.post(
            reverse("paper_trading:positions_delete_selected"),
            {
                "sandbox_id": str(main_sb.id),
                "selected_ids": [str(pos_long.id), str(pos_short.id), str(pos_sibling.id), "invalid-uuid"],
            },
            HTTP_HX_REQUEST="true",
        )
        assert resp.status_code == 200
        assert b"Deleted 2 open positions" in resp.content

        main_sb.refresh_from_db()
        # Only Long cost basis (10 * 2000 = 20,000) is refunded; Short MIS (5 * 2000) is NOT credited
        assert main_sb.cash_balance == Decimal("820000.00")
        assert not PaperPosition.objects.filter(id__in=[pos_long.id, pos_short.id]).exists()
        assert PaperPosition.objects.filter(id=pos_sibling.id).exists()

    def test_delete_selected_orders_releases_pending_margin_and_cascades_filled(self, client, paper_setup):
        """Bulk deleting orders releases margin on pending LIMIT orders and cascades filled trades safely."""
        from django.urls import reverse

        user = paper_setup["user"]
        main_sb = paper_setup["account"]
        listing = paper_setup["listing"]

        main_sb.margin_utilized = Decimal("25000.00")
        main_sb.save(update_fields=["margin_utilized"])

        pending_order = PaperOrder.objects.create(
            account=main_sb,
            listing=listing,
            order_side=OrderSide.BUY,
            product_type=ProductType.CNC,
            order_type=OrderType.LIMIT,
            quantity=10,
            limit_price=Decimal("2500.00"),
            status=OrderStatus.PENDING,
        )
        filled_order = PaperOrder.objects.create(
            account=main_sb,
            listing=listing,
            order_side=OrderSide.BUY,
            product_type=ProductType.CNC,
            order_type=OrderType.MARKET,
            quantity=5,
            status=OrderStatus.FILLED,
        )
        linked_trade = PaperTrade.objects.create(
            account=main_sb,
            order=filled_order,
            listing=listing,
            trade_side=OrderSide.BUY,
            product_type=ProductType.CNC,
            execution_price=Decimal("2500.00"),
            quantity=5,
            turnover=Decimal("12500.00"),
        )

        client.force_login(user)
        resp = client.post(
            reverse("paper_trading:orders_delete_selected"),
            {
                "sandbox_id": str(main_sb.id),
                "selected_ids": [str(pending_order.id), str(filled_order.id)],
            },
            HTTP_HX_REQUEST="true",
        )
        assert resp.status_code == 200
        assert b"Deleted 2 orders" in resp.content

        main_sb.refresh_from_db()
        assert main_sb.margin_utilized == Decimal("0.00")
        assert not PaperOrder.objects.filter(id__in=[pending_order.id, filled_order.id]).exists()
        assert not PaperTrade.objects.filter(id=linked_trade.id).exists()

    def test_delete_selected_trades_preserves_exported_journal(self, client, paper_setup):
        """Bulk deleting tradebook rows deletes only selected trades and keeps exported TradeJournal entries."""
        from django.urls import reverse
        from django.utils import timezone
        from apps.trading.models import TradeJournal, TradeJournalStatus

        user = paper_setup["user"]
        main_sb = paper_setup["account"]
        listing = paper_setup["listing"]

        order = PaperOrder.objects.create(
            account=main_sb,
            listing=listing,
            order_side=OrderSide.SELL,
            product_type=ProductType.CNC,
            order_type=OrderType.MARKET,
            quantity=10,
            status=OrderStatus.FILLED,
        )
        journal = TradeJournal.objects.create(
            user=user,
            listing=listing,
            strategy="Swing",
            entry_date=timezone.now().date(),
            entry_price=Decimal("1000.00"),
            quantity=10,
            stop_loss=Decimal("950.00"),
            target_price=Decimal("1100.00"),
            exit_date=timezone.now().date(),
            exit_price=Decimal("1080.00"),
            realised_pnl=Decimal("800.00"),
            realised_pnl_percent=Decimal("8.00"),
            status=TradeJournalStatus.CLOSED,
            checklist_completed=True,
        )
        trade_delete = PaperTrade.objects.create(
            account=main_sb,
            order=order,
            listing=listing,
            trade_side=OrderSide.SELL,
            product_type=ProductType.CNC,
            execution_price=Decimal("1080.00"),
            quantity=10,
            turnover=Decimal("10800.00"),
            net_realized_pnl=Decimal("780.00"),
            journal_entry=journal,
        )
        trade_keep = PaperTrade.objects.create(
            account=main_sb,
            order=order,
            listing=listing,
            trade_side=OrderSide.BUY,
            product_type=ProductType.CNC,
            execution_price=Decimal("1000.00"),
            quantity=10,
            turnover=Decimal("10000.00"),
        )

        client.force_login(user)
        resp = client.post(
            reverse("paper_trading:trades_delete_selected"),
            {
                "sandbox_id": str(main_sb.id),
                "selected_ids": [str(trade_delete.id)],
            },
            HTTP_HX_REQUEST="true",
        )
        assert resp.status_code == 200
        assert b"Deleted 1 trade record" in resp.content
        assert not PaperTrade.objects.filter(id=trade_delete.id).exists()
        assert PaperTrade.objects.filter(id=trade_keep.id).exists()
        assert TradeJournal.objects.filter(id=journal.id).exists()

    def test_custom_entry_price_order_fills_immediately_and_computes_live_mtm(self, client, paper_setup):
        """CUSTOM order type fills immediately at historical/old price and calculates MTM against live LTP."""
        from django.urls import reverse
        from django.utils import timezone
        from apps.market.models import MarketQuote

        user = paper_setup["user"]
        account = paper_setup["account"]
        listing = paper_setup["listing"]

        MarketQuote.objects.create(
            listing=listing,
            price=Decimal("45.50"),
            change=Decimal("0.50"),
            change_percent=Decimal("1.11"),
            open=Decimal("45.00"),
            high=Decimal("46.00"),
            low=Decimal("44.80"),
            close=Decimal("45.50"),
            previous_close=Decimal("45.00"),
            volume=50000,
            source_provider="YAHOO",
            source_timestamp=timezone.now(),
            retrieved_at=timezone.now(),
        )

        client.force_login(user)
        place_url = reverse("paper_trading:order_place")

        # Invalid/empty custom price should be rejected cleanly
        bad_resp = client.post(
            place_url,
            {
                "symbol": listing.symbol,
                "sandbox_id": str(account.id),
                "order_side": OrderSide.BUY,
                "product_type": ProductType.CNC,
                "order_type": OrderType.CUSTOM,
                "quantity": "100",
                "limit_price": "",
            },
            HTTP_HX_REQUEST="true",
        )
        assert bad_resp.status_code == 200
        assert b"valid custom entry price" in bad_resp.content

        # Valid old price ₹38.00 when LTP is ₹45.50 -> immediate fill + live MTM profit
        resp = client.post(
            place_url,
            {
                "symbol": listing.symbol,
                "sandbox_id": str(account.id),
                "order_side": OrderSide.BUY,
                "product_type": ProductType.CNC,
                "order_type": OrderType.CUSTOM,
                "quantity": "100",
                "limit_price": "38.00",
            },
            HTTP_HX_REQUEST="true",
        )
        assert resp.status_code == 200
        assert b"FILLED" in resp.content

        order = PaperOrder.objects.filter(account=account, order_type=OrderType.CUSTOM).first()
        assert order is not None
        assert order.status == OrderStatus.FILLED
        assert order.limit_price == Decimal("38.0000")

        trade = order.trades.first()
        assert trade is not None
        assert trade.execution_price == Decimal("38.0000")

        pos = PaperPosition.objects.get(account=account, listing=listing, product_type=ProductType.CNC)
        assert pos.quantity == 100
        assert pos.average_price == Decimal("38.0000")
        assert pos.current_price == Decimal("45.5000")
        assert pos.unrealized_pnl == Decimal("750.00")

        account.refresh_from_db()
        assert account.margin_utilized == Decimal("0.00")

    def test_bulk_delete_forms_disinherit_htmx_confirm(self, client, paper_setup):
        """Bulk-delete wrapper forms must set hx-disinherit='*' so row actions like Trade do not inherit hx-confirm."""
        from django.urls import reverse

        user = paper_setup["user"]
        account = paper_setup["account"]
        listing = paper_setup["listing"]

        PaperPosition.objects.create(
            account=account,
            listing=listing,
            product_type=ProductType.CNC,
            quantity=10,
            average_price=Decimal("100.00"),
            current_price=Decimal("105.00"),
        )
        order = PaperOrder.objects.create(
            account=account,
            listing=listing,
            order_side=OrderSide.BUY,
            product_type=ProductType.CNC,
            order_type=OrderType.MARKET,
            quantity=10,
            status=OrderStatus.FILLED,
        )
        PaperTrade.objects.create(
            account=account,
            order=order,
            listing=listing,
            trade_side=OrderSide.BUY,
            product_type=ProductType.CNC,
            execution_price=Decimal("100.00"),
            quantity=10,
            turnover=Decimal("1000.00"),
        )

        client.force_login(user)
        resp = client.get(reverse("paper_trading:terminal"), {"sandbox": str(account.id)}, HTTP_HX_REQUEST="true")
        assert resp.status_code == 200
        html = resp.content.decode("utf-8")
        assert 'id="bulkFormPositions"' in html
        assert 'id="bulkFormOrders"' in html
        assert 'id="bulkFormTrades"' in html
        assert html.count('hx-disinherit="*"') == 3

    def test_behavioral_coach_portfolio_tracking_custom_entries_and_no_over_100_bug(self, paper_setup):
        """CUSTOM CNC portfolio entries should audit as Portfolio Tracking without false overtrading or 'Over 100%' text."""
        from services.paper_trading.coach import PaperTradingBehavioralCoach

        account = paper_setup["account"]
        listing = paper_setup["listing"]

        for _ in range(10):
            order = PaperOrder.objects.create(
                account=account,
                listing=listing,
                order_side=OrderSide.BUY,
                product_type=ProductType.CNC,
                order_type=OrderType.CUSTOM,
                quantity=10,
                limit_price=Decimal("100.00"),
                status=OrderStatus.FILLED,
            )
            PaperTrade.objects.create(
                account=account,
                order=order,
                listing=listing,
                trade_side=OrderSide.BUY,
                product_type=ProductType.CNC,
                execution_price=Decimal("100.00"),
                quantity=10,
                turnover=Decimal("1000.00"),
            )

        report = PaperTradingBehavioralCoach.audit_account(account)
        assert report.audit_mode == "Portfolio Tracking"
        assert report.overtrading_flag is False
        assert report.live_trades_today == 0
        assert report.custom_entries_count == 10
        assert report.discipline_score == 90
        assert all("Over 100%" not in ins.description for ins in report.insights)

    def test_behavioral_coach_ignores_exit_trades_for_sl_coverage_and_flags_live_overtrading(self, paper_setup):
        """Closing SELL exits shouldn't lower SL coverage, while > 6 live MARKET trades today flags Overtrading."""
        from services.paper_trading.coach import PaperTradingBehavioralCoach

        account = paper_setup["account"]
        listing = paper_setup["listing"]

        # 1 protected live entry + 1 exit trade (without SL) -> SL coverage stays 100.0%
        entry_order = PaperOrder.objects.create(
            account=account,
            listing=listing,
            order_side=OrderSide.BUY,
            product_type=ProductType.CNC,
            order_type=OrderType.MARKET,
            quantity=10,
            stop_loss_price=Decimal("90.00"),
            status=OrderStatus.FILLED,
        )
        PaperTrade.objects.create(
            account=account,
            order=entry_order,
            listing=listing,
            trade_side=OrderSide.BUY,
            product_type=ProductType.CNC,
            execution_price=Decimal("100.00"),
            quantity=10,
            turnover=Decimal("1000.00"),
        )
        exit_order = PaperOrder.objects.create(
            account=account,
            listing=listing,
            order_side=OrderSide.SELL,
            product_type=ProductType.CNC,
            order_type=OrderType.MARKET,
            quantity=10,
            stop_loss_price=None,
            status=OrderStatus.FILLED,
        )
        PaperTrade.objects.create(
            account=account,
            order=exit_order,
            listing=listing,
            trade_side=OrderSide.SELL,
            product_type=ProductType.CNC,
            execution_price=Decimal("110.00"),
            quantity=10,
            turnover=Decimal("1100.00"),
            net_realized_pnl=Decimal("95.00"),
        )

        report_two = PaperTradingBehavioralCoach.audit_account(account)
        assert report_two.stop_loss_coverage_pct == 100.0
        assert report_two.overtrading_flag is False

        # Add 5 more live entries (7 total live trades today > 6 limit) -> flags Overtrading Velocity
        for _ in range(5):
            o = PaperOrder.objects.create(
                account=account,
                listing=listing,
                order_side=OrderSide.BUY,
                product_type=ProductType.CNC,
                order_type=OrderType.MARKET,
                quantity=10,
                stop_loss_price=Decimal("90.00"),
                status=OrderStatus.FILLED,
            )
            PaperTrade.objects.create(
                account=account,
                order=o,
                listing=listing,
                trade_side=OrderSide.BUY,
                product_type=ProductType.CNC,
                execution_price=Decimal("100.00"),
                quantity=10,
                turnover=Decimal("1000.00"),
            )

        report_over = PaperTradingBehavioralCoach.audit_account(account)
        assert report_over.live_trades_today == 7
        assert report_over.overtrading_flag is True
        assert report_over.discipline_score == 80
        assert any("Overtrading Velocity" in ins.title for ins in report_over.insights)

    def test_behavioral_coach_hybrid_custom_entry_with_market_loss_exit(self, client, paper_setup):
        """CUSTOM buy closed by a MARKET loss exit must audit as Hybrid Trading Audit (70/100), not Portfolio Tracking."""
        from django.urls import reverse
        from services.paper_trading.coach import PaperTradingBehavioralCoach

        user = paper_setup["user"]
        account = paper_setup["account"]
        listing = paper_setup["listing"]

        buy_order = PaperOrder.objects.create(
            account=account,
            listing=listing,
            order_side=OrderSide.BUY,
            product_type=ProductType.CNC,
            order_type=OrderType.CUSTOM,
            quantity=10,
            limit_price=Decimal("2495.70"),
            status=OrderStatus.FILLED,
        )
        PaperTrade.objects.create(
            account=account,
            order=buy_order,
            listing=listing,
            trade_side=OrderSide.BUY,
            product_type=ProductType.CNC,
            execution_price=Decimal("2495.70"),
            quantity=10,
            turnover=Decimal("24957.00"),
        )
        sell_order = PaperOrder.objects.create(
            account=account,
            listing=listing,
            order_side=OrderSide.SELL,
            product_type=ProductType.CNC,
            order_type=OrderType.MARKET,
            quantity=10,
            status=OrderStatus.FILLED,
        )
        PaperTrade.objects.create(
            account=account,
            order=sell_order,
            listing=listing,
            trade_side=OrderSide.SELL,
            product_type=ProductType.CNC,
            execution_price=Decimal("2460.47"),
            quantity=10,
            turnover=Decimal("24604.70"),
            net_realized_pnl=Decimal("-386.49"),
        )

        report = PaperTradingBehavioralCoach.audit_account(account)
        assert report.audit_mode == "Hybrid Trading Audit"
        assert report.discipline_score == 70
        assert report.rating_label == "Developing Professional (Consistent)"
        assert report.live_trades_today == 1
        assert all("(s)" not in ins.description for ins in report.insights)
        assert any("1 losing exit" in ins.description for ins in report.insights)

        client.force_login(user)
        resp = client.get(reverse("paper_trading:terminal"), {"sandbox": str(account.id)}, HTTP_HX_REQUEST="true")
        assert resp.status_code == 200
        html = resp.content.decode("utf-8")
        assert "Hybrid Trading Audit" in html
        assert "Portfolio Sync" not in html
        assert "Normal Rhythm" in html
        assert "2460.47" in html
        assert "text-nowrap" in html

    def test_available_margin_blocks_overcommit_on_pending_limits(self, paper_setup):
        """Pending limit orders lock margin_utilized so subsequent orders cannot overcommit cash."""
        from apps.market.models import MarketQuote
        from django.utils import timezone
        from services.paper_trading.engine import PaperTradingExecutionEngine

        account = paper_setup["account"]
        listing = paper_setup["listing"]
        account.cash_balance = Decimal("100000.00")
        account.save()

        MarketQuote.objects.create(
            listing=listing,
            price=Decimal("2500.00"),
            change=Decimal("0.00"),
            change_percent=Decimal("0.00"),
            open=Decimal("2500.00"),
            high=Decimal("2500.00"),
            low=Decimal("2500.00"),
            close=Decimal("2500.00"),
            previous_close=Decimal("2500.00"),
            volume=10000,
            source_provider="JUGAAD",
            source_timestamp=timezone.now(),
            retrieved_at=timezone.now(),
        )

        first = PaperTradingExecutionEngine.place_order(
            account=account,
            listing=listing,
            order_side=OrderSide.BUY,
            product_type=ProductType.CNC,
            order_type=OrderType.LIMIT,
            quantity=30,
            limit_price=Decimal("2000.00"),  # Locks ₹60,000 -> leaves ₹40,000 free
        )
        assert first.status == OrderStatus.PENDING
        account.refresh_from_db()
        assert account.blocked_margin == Decimal("60000.00")
        assert account.available_margin == Decimal("40000.00")

        # Second order needing ₹50,000 must be REJECTED
        second = PaperTradingExecutionEngine.place_order(
            account=account,
            listing=listing,
            order_side=OrderSide.BUY,
            product_type=ProductType.CNC,
            order_type=OrderType.LIMIT,
            quantity=25,
            limit_price=Decimal("2000.00"),
        )
        assert second.status == OrderStatus.REJECTED
        assert "Insufficient funds" in second.rejection_reason

        # Cancelling first frees ₹1,00,000 back
        PaperTradingExecutionEngine.cancel_order(first)
        account.refresh_from_db()
        assert account.available_margin == Decimal("100000.00")

    def test_sl_orders_drawer_sell_chips_and_custom_trade_date(self, client, paper_setup):
        """Drawer exposes SL-L/SL-M/sell % chips; SL_MARKET triggers cleanly; CUSTOM supports trade_date."""
        from django.urls import reverse
        from django.utils import timezone
        from apps.market.models import MarketQuote
        from services.paper_trading.engine import PaperTradingExecutionEngine

        user = paper_setup["user"]
        account = paper_setup["account"]
        listing = paper_setup["listing"]

        MarketQuote.objects.create(
            listing=listing,
            price=Decimal("2500.00"),
            change=Decimal("25.00"),
            change_percent=Decimal("1.01"),
            open=Decimal("2480.00"),
            high=Decimal("2520.00"),
            low=Decimal("2475.00"),
            close=Decimal("2500.00"),
            previous_close=Decimal("2475.00"),
            volume=15000,
            source_provider="JUGAAD",
            source_timestamp=timezone.now(),
            retrieved_at=timezone.now(),
        )

        client.force_login(user)

        # CUSTOM buy with historical trade_date
        resp = client.post(
            reverse("paper_trading:order_place"),
            {
                "symbol": listing.symbol,
                "sandbox_id": str(account.id),
                "order_side": OrderSide.BUY,
                "product_type": ProductType.CNC,
                "order_type": OrderType.CUSTOM,
                "quantity": "20",
                "limit_price": "2400.00",
                "trade_date": "2026-11-10",
            },
            HTTP_HX_REQUEST="true",
        )
        assert resp.status_code == 200
        assert b"FILLED" in resp.content

        custom_trade = PaperTrade.objects.filter(account=account, order__order_type=OrderType.CUSTOM).first()
        assert custom_trade is not None
        assert timezone.localtime(custom_trade.executed_at).date().isoformat() == "2026-11-10"

        # Drawer for held stock shows sell % pills & SL-L/SL-M options
        drawer_resp = client.get(
            reverse("paper_trading:order_drawer", kwargs={"symbol": listing.symbol}),
            {"sandbox": str(account.id)},
        )
        assert drawer_resp.status_code == 200
        drawer_html = drawer_resp.content.decode("utf-8")
        assert "SL-L" in drawer_html
        assert "SL-M" in drawer_html
        assert "sellPctPills" in drawer_html
        assert "orderTriggerPrice" in drawer_html

        # Resting SL_MARKET sell order triggers when price drops to trigger_price
        sl_resp = client.post(
            reverse("paper_trading:order_place"),
            {
                "symbol": listing.symbol,
                "sandbox_id": str(account.id),
                "order_side": OrderSide.SELL,
                "product_type": ProductType.CNC,
                "order_type": OrderType.SL_MARKET,
                "quantity": "10",
                "trigger_price": "2450.00",
            },
            HTTP_HX_REQUEST="true",
        )
        assert sl_resp.status_code == 200
        assert b"PENDING" in sl_resp.content

        q = MarketQuote.objects.filter(listing=listing).first()
        q.price = Decimal("2440.00")
        q.save()
        PaperTradingExecutionEngine.evaluate_pending_orders_and_brackets(account=account)

        sl_order = PaperOrder.objects.filter(account=account, order_type=OrderType.SL_MARKET).first()
        assert sl_order.status == OrderStatus.FILLED

    def test_edit_brackets_bulk_import_csv_export_and_celery_task(self, client, paper_setup, monkeypatch):
        """Covers post-entry bracket edits, bulk CSV import, CSV exports, terminal UX, and Celery sweep task."""
        from django.urls import reverse
        from django.utils import timezone
        from apps.market.models import MarketQuote
        from apps.paper_trading.tasks import evaluate_all_paper_trading_orders_and_brackets
        from services.calendar.exchange_calendar import ExchangeCalendar
        from services.paper_trading.coach import PaperTradingBehavioralCoach

        user = paper_setup["user"]
        account = paper_setup["account"]
        listing = paper_setup["listing"]

        MarketQuote.objects.create(
            listing=listing,
            price=Decimal("2500.00"),
            change=Decimal("10.00"),
            change_percent=Decimal("0.40"),
            open=Decimal("2490.00"),
            high=Decimal("2510.00"),
            low=Decimal("2485.00"),
            close=Decimal("2500.00"),
            previous_close=Decimal("2490.00"),
            volume=10000,
            source_provider="JUGAAD",
            source_timestamp=timezone.now(),
            retrieved_at=timezone.now(),
        )

        client.force_login(user)

        # 1. Bulk import (1 valid row + 1 unknown row)
        import_resp = client.post(
            reverse("paper_trading:orders_bulk_import"),
            {
                "sandbox_id": str(account.id),
                "csv_payload": f"SYMBOL, EXCHANGE, QTY, PRICE, DATE\n{listing.symbol}, NSE, 10, 2400.00, 2026-11-12\nUNKNOWNXYZ, 5, 100.00",
            },
            HTTP_HX_REQUEST="true",
        )
        assert import_resp.status_code == 200
        import_html = import_resp.content.decode("utf-8")
        assert "Imported 1 position(s), skipped 1 row(s)" in import_html
        assert "Portfolio Totals" in import_html
        assert "Wt:" in import_html
        assert "1D:" in import_html
        assert "ptSectorChart" in import_html

        pos = PaperPosition.objects.get(account=account, listing=listing, product_type=ProductType.CNC)
        # Before setting brackets, SL coverage is 0.0%
        assert PaperTradingBehavioralCoach.audit_account(account).stop_loss_coverage_pct == 0.0

        # 2. Edit SL / Target on open position -> boosts SL coverage to 100.0%
        bracket_resp = client.post(
            reverse("paper_trading:position_brackets", kwargs={"position_id": pos.id}),
            {"stop_loss_price": "2250.00", "target_price": "2800.00"},
            HTTP_HX_REQUEST="true",
        )
        assert bracket_resp.status_code == 200
        pos.refresh_from_db()
        assert pos.stop_loss == Decimal("2250.0000")
        assert pos.target == Decimal("2800.0000")
        assert PaperTradingBehavioralCoach.audit_account(account).stop_loss_coverage_pct == 100.0

        # 3. CSV exports
        pos_csv = client.get(reverse("paper_trading:export_positions_csv"), {"sandbox": str(account.id)})
        assert pos_csv.status_code == 200
        assert pos_csv["Content-Type"].startswith("text/csv")
        assert listing.symbol.encode() in pos_csv.content

        trades_csv = client.get(reverse("paper_trading:export_tradebook_csv"), {"sandbox": str(account.id)})
        assert trades_csv.status_code == 200
        assert trades_csv["Content-Type"].startswith("text/csv")
        assert b"Total Charges" in trades_csv.content

        # 4. Celery sweep task behavior
        monkeypatch.setattr(ExchangeCalendar, "is_market_open", lambda *args, **kwargs: False)
        assert evaluate_all_paper_trading_orders_and_brackets()["status"] == "skipped"
        assert evaluate_all_paper_trading_orders_and_brackets(force=True)["status"] == "completed"









