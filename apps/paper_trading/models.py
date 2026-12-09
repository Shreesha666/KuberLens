"""
PaperTrading Module Models.
Provides a completely isolated, realistic simulated brokerage environment
for the Indian stock market (NSE/BSE), including virtual wallets, multi-leg orders,
real-time MTM positions, and realistic statutory tax & fee tradebook ledgers.
"""
import uuid
from decimal import Decimal

from django.conf import settings
from django.db import models

from apps.core.models import AuditedModel
from apps.instruments.models import ExchangeListing


class OrderSide(models.TextChoices):
    BUY = "BUY", "Buy"
    SELL = "SELL", "Sell"


class ProductType(models.TextChoices):
    CNC = "CNC", "Delivery / Swing (CNC)"
    MIS = "MIS", "Intraday Margin (MIS)"


class OrderType(models.TextChoices):
    MARKET = "MARKET", "Market Order"
    LIMIT = "LIMIT", "Limit Order"
    CUSTOM = "CUSTOM", "Custom / Entry Price"
    SL_LIMIT = "SL_LIMIT", "Stop-Loss Limit"
    SL_MARKET = "SL_MARKET", "Stop-Loss Market"


class OrderStatus(models.TextChoices):
    PENDING = "PENDING", "Pending Trigger"
    FILLED = "FILLED", "Filled / Executed"
    PARTIALLY_FILLED = "PARTIALLY_FILLED", "Partially Filled"
    CANCELLED = "CANCELLED", "Cancelled"
    REJECTED = "REJECTED", "Rejected"
    EXPIRED = "EXPIRED", "Expired"


class PositionSide(models.TextChoices):
    LONG = "LONG", "Long"
    SHORT = "SHORT", "Short"


class SandboxColor(models.TextChoices):
    EMERALD = "emerald", "Emerald"
    BLUE = "blue", "Blue"
    VIOLET = "violet", "Violet"
    AMBER = "amber", "Amber"
    ROSE = "rose", "Rose"
    SLATE = "slate", "Slate"


SANDBOX_COLOR_META = {
    SandboxColor.EMERALD: {"hex": "#10b981", "bg": "#ecfdf5", "border": "#a7f3d0", "text": "#047857"},
    SandboxColor.BLUE: {"hex": "#3b82f6", "bg": "#eff6ff", "border": "#bfdbfe", "text": "#1d4ed8"},
    SandboxColor.VIOLET: {"hex": "#8b5cf6", "bg": "#f5f3ff", "border": "#ddd6fe", "text": "#6d28d9"},
    SandboxColor.AMBER: {"hex": "#f59e0b", "bg": "#fffbeb", "border": "#fde68a", "text": "#b45309"},
    SandboxColor.ROSE: {"hex": "#f43f5e", "bg": "#fff1f2", "border": "#fecdd3", "text": "#be123c"},
    SandboxColor.SLATE: {"hex": "#64748b", "bg": "#f8fafc", "border": "#cbd5e1", "text": "#334155"},
}


class PaperAccount(AuditedModel):
    """
    Virtual trading sandbox allocated to a user.
    Users can maintain multiple isolated sandboxes (e.g., ICICI Calls, Person A, Self Analysis),
    each with independent virtual cash balances, margin utilization, positions, orders, and P&L.
    """
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="paper_accounts",
        db_index=True,
    )
    name = models.CharField(
        max_length=80,
        default="Main Sandbox",
        help_text="Display name for this virtual sandbox (e.g., ICICI Picks, Person A, Self Analysis).",
    )
    description = models.CharField(
        max_length=160,
        blank=True,
        default="",
        help_text="Optional source or strategy description for this sandbox.",
    )
    color_tag = models.CharField(
        max_length=20,
        choices=SandboxColor.choices,
        default=SandboxColor.EMERALD,
    )
    is_default = models.BooleanField(
        default=False,
        db_index=True,
    )
    initial_capital = models.DecimalField(
        max_digits=14,
        decimal_places=2,
        default=Decimal("1000000.00"),  # Default ₹10,00,000 (10 Lakhs)
    )
    cash_balance = models.DecimalField(
        max_digits=14,
        decimal_places=2,
        default=Decimal("1000000.00"),
    )
    margin_utilized = models.DecimalField(
        max_digits=14,
        decimal_places=2,
        default=Decimal("0.00"),
    )
    realized_pnl = models.DecimalField(
        max_digits=14,
        decimal_places=2,
        default=Decimal("0.00"),
    )
    is_active = models.BooleanField(default=True)

    class Meta:
        db_table = "paper_trading_account"
        ordering = ["-is_default", "created_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["user", "name"],
                name="uniq_paper_account_user_name",
            ),
        ]

    def __str__(self):
        return f"PaperAccount({self.user.username} / {self.name}) - Cash: ₹{self.cash_balance:,.2f}"

    @property
    def color_meta(self) -> dict:
        return SANDBOX_COLOR_META.get(self.color_tag, SANDBOX_COLOR_META[SandboxColor.EMERALD])

    @classmethod
    def get_default_for_user(cls, user) -> "PaperAccount":
        """Returns the user's primary sandbox, auto-provisioning Main Sandbox if none exists."""
        account = (
            cls.objects.filter(user=user, is_active=True)
            .order_by("-is_default", "created_at")
            .first()
        )
        if account:
            return account
        account, _ = cls.objects.get_or_create(
            user=user,
            name="Main Sandbox",
            defaults={"is_default": True, "is_active": True},
        )
        return account

    @classmethod
    def resolve_for_user(cls, user, sandbox_id=None) -> "PaperAccount":
        """Resolves a specific sandbox owned by `user` or falls back to their default sandbox."""
        if sandbox_id:
            try:
                parsed_id = uuid.UUID(str(sandbox_id))
                account = cls.objects.filter(id=parsed_id, user=user, is_active=True).first()
                if account:
                    return account
            except (ValueError, TypeError):
                pass
        return cls.get_default_for_user(user)

    @property
    def blocked_margin(self) -> Decimal:
        """Capital currently reserved by resting pending Limit/Stop-Loss orders."""
        return max(Decimal("0.00"), self.margin_utilized)

    @property
    def available_margin(self) -> Decimal:
        """Liquid cash available to open new positions (cash minus pending blocked margin)."""
        return max(Decimal("0.00"), self.cash_balance - self.blocked_margin)

    @property
    def unrealized_pnl(self) -> Decimal:
        """Aggregated mark-to-market floating P&L across all active open positions."""
        return sum(
            (pos.unrealized_pnl for pos in self.positions.filter(quantity__gt=0)),
            Decimal("0.00"),
        ) + sum(
            (pos.unrealized_pnl for pos in self.positions.filter(quantity__lt=0)),
            Decimal("0.00"),
        )

    @property
    def holdings_value(self) -> Decimal:
        """Total current market value of all active open positions."""
        return sum(
            (pos.current_market_value for pos in self.positions.exclude(quantity=0)),
            Decimal("0.00"),
        )

    @property
    def total_invested_value(self) -> Decimal:
        """Total cost basis of all active open positions."""
        return sum(
            (pos.invested_value for pos in self.positions.exclude(quantity=0)),
            Decimal("0.00"),
        )

    @property
    def total_portfolio_value(self) -> Decimal:
        """Total equity = Cash Balance + Current Market Value of Open Positions."""
        return self.cash_balance + self.holdings_value

    @property
    def deployed_capital_pct(self) -> Decimal:
        """Percentage of total equity currently invested in open holdings."""
        equity = self.total_portfolio_value
        if equity > Decimal("0.00"):
            return round((self.holdings_value / equity) * Decimal("100.0"), 1)
        return Decimal("0.0")

    @property
    def open_floating_pnl_pct(self) -> Decimal:
        """Percentage MTM return over open holdings cost basis."""
        invested = self.total_invested_value
        if invested > Decimal("0.00"):
            pct = round((self.unrealized_pnl / invested) * Decimal("100.0"), 2)
            return Decimal("0.00") if pct == Decimal("0.00") else pct
        return Decimal("0.00")

    @property
    def total_pnl(self) -> Decimal:
        """Combined lifetime P&L (Realized + Unrealized)."""
        return self.realized_pnl + self.unrealized_pnl

    @property
    def total_return_pct(self) -> Decimal:
        """Percentage return over initial capital."""
        if self.initial_capital and self.initial_capital > Decimal("0.00"):
            equity = self.total_portfolio_value
            pct = round(((equity - self.initial_capital) / self.initial_capital) * Decimal("100.0"), 2)
            return Decimal("0.00") if pct == Decimal("0.00") else pct
        return Decimal("0.00")

    @property
    def margin_utilization_pct(self) -> Decimal:
        """Percentage of total equity currently locked in open positions."""
        equity = self.total_portfolio_value
        if equity > Decimal("0.00") and self.margin_utilized > Decimal("0.00"):
            return round((self.margin_utilized / equity) * Decimal("100.0"), 1)
        return Decimal("0.0")

    def reset_account(self, new_capital: Decimal = Decimal("1000000.00"), clear_history: bool = False):
        """Cleanly resets the virtual account to a specified capital amount (and optionally wipes order/trade history)."""
        self.initial_capital = new_capital
        self.cash_balance = new_capital
        self.margin_utilized = Decimal("0.00")
        self.realized_pnl = Decimal("0.00")
        self.save(update_fields=["initial_capital", "cash_balance", "margin_utilized", "realized_pnl", "updated_at"])
        self.positions.all().delete()
        if clear_history:
            self.trades.all().delete()
            self.orders.all().delete()
        else:
            self.orders.filter(status=OrderStatus.PENDING).update(
                status=OrderStatus.CANCELLED,
                rejection_reason="Account reset by user",
            )


class PaperOrder(AuditedModel):
    """
    Virtual order placed by a user.
    Tracks status, price triggers (Limit/SL/Target), and execution lifecycle.
    """
    account = models.ForeignKey(
        PaperAccount,
        on_delete=models.CASCADE,
        related_name="orders",
        db_index=True,
    )
    listing = models.ForeignKey(
        ExchangeListing,
        on_delete=models.CASCADE,
        related_name="paper_orders",
        db_index=True,
    )
    order_side = models.CharField(
        max_length=4,
        choices=OrderSide.choices,
        db_index=True,
    )
    product_type = models.CharField(
        max_length=4,
        choices=ProductType.choices,
        default=ProductType.CNC,
        db_index=True,
    )
    order_type = models.CharField(
        max_length=12,
        choices=OrderType.choices,
        default=OrderType.MARKET,
        db_index=True,
    )
    quantity = models.PositiveIntegerField()
    filled_quantity = models.PositiveIntegerField(default=0)
    limit_price = models.DecimalField(
        max_digits=12,
        decimal_places=4,
        null=True,
        blank=True,
    )
    trigger_price = models.DecimalField(
        max_digits=12,
        decimal_places=4,
        null=True,
        blank=True,
    )
    target_price = models.DecimalField(
        max_digits=12,
        decimal_places=4,
        null=True,
        blank=True,
        help_text="Optional bracket target execution price.",
    )
    stop_loss_price = models.DecimalField(
        max_digits=12,
        decimal_places=4,
        null=True,
        blank=True,
        help_text="Optional bracket stop-loss execution price.",
    )
    status = models.CharField(
        max_length=20,
        choices=OrderStatus.choices,
        default=OrderStatus.PENDING,
        db_index=True,
    )
    rejection_reason = models.CharField(
        max_length=255,
        blank=True,
    )
    setup = models.ForeignKey(
        "trading.TradeSetup",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="paper_orders",
        help_text="Optional link to quantitative swing trade setup that inspired this order.",
    )
    notes = models.TextField(blank=True)

    class Meta:
        db_table = "paper_trading_order"
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["account", "status"]),
            models.Index(fields=["listing", "status"]),
        ]

    def __str__(self):
        return f"{self.order_side} {self.quantity}x {self.listing.symbol} [{self.product_type} {self.order_type}] - {self.status}"

    @property
    def is_active(self) -> bool:
        return self.status in (OrderStatus.PENDING, OrderStatus.PARTIALLY_FILLED)


class PaperPosition(AuditedModel):
    """
    Open position for an instrument in a paper trading account.
    Tracks average cost basis, live mark-to-market, and bracket protective orders.
    """
    account = models.ForeignKey(
        PaperAccount,
        on_delete=models.CASCADE,
        related_name="positions",
        db_index=True,
    )
    listing = models.ForeignKey(
        ExchangeListing,
        on_delete=models.CASCADE,
        related_name="paper_positions",
        db_index=True,
    )
    product_type = models.CharField(
        max_length=4,
        choices=ProductType.choices,
        default=ProductType.CNC,
    )
    quantity = models.IntegerField(
        help_text="Net position quantity: positive for Long, negative for Short.",
    )
    average_price = models.DecimalField(
        max_digits=12,
        decimal_places=4,
    )
    current_price = models.DecimalField(
        max_digits=12,
        decimal_places=4,
    )
    unrealized_pnl = models.DecimalField(
        max_digits=14,
        decimal_places=2,
        default=Decimal("0.00"),
    )
    realized_pnl = models.DecimalField(
        max_digits=14,
        decimal_places=2,
        default=Decimal("0.00"),
    )
    stop_loss = models.DecimalField(
        max_digits=12,
        decimal_places=4,
        null=True,
        blank=True,
    )
    target = models.DecimalField(
        max_digits=12,
        decimal_places=4,
        null=True,
        blank=True,
    )

    class Meta:
        db_table = "paper_trading_position"
        unique_together = [("account", "listing", "product_type")]
        ordering = ["-updated_at"]

    def __str__(self):
        side = "LONG" if self.quantity > 0 else "SHORT"
        return f"{side} {abs(self.quantity)}x {self.listing.symbol} @ ₹{self.average_price:,.2f}"

    @property
    def side(self) -> str:
        return PositionSide.LONG if self.quantity > 0 else PositionSide.SHORT

    @property
    def invested_value(self) -> Decimal:
        """Total capital invested at cost basis."""
        return round(abs(self.quantity) * self.average_price, 2)

    @property
    def current_market_value(self) -> Decimal:
        """Current market value based on live LTP."""
        return round(abs(self.quantity) * self.current_price, 2)

    @property
    def unrealized_pnl_percent(self) -> Decimal:
        """Percentage return on invested capital."""
        if self.average_price and self.average_price > Decimal("0.00"):
            if self.quantity > 0:
                return round(((self.current_price - self.average_price) / self.average_price) * Decimal("100.0"), 2)
            elif self.quantity < 0:
                return round(((self.average_price - self.current_price) / self.average_price) * Decimal("100.0"), 2)
        return Decimal("0.00")

    def recalculate_pnl(self, latest_price: Decimal):
        """Updates position MTM against latest market price."""
        self.current_price = latest_price
        if self.quantity > 0:
            self.unrealized_pnl = round(Decimal(str(self.quantity)) * (latest_price - self.average_price), 2)
        elif self.quantity < 0:
            self.unrealized_pnl = round(Decimal(str(abs(self.quantity))) * (self.average_price - latest_price), 2)
        else:
            self.unrealized_pnl = Decimal("0.00")
        self.save(update_fields=["current_price", "unrealized_pnl", "updated_at"])


class PaperTrade(AuditedModel):
    """
    Immutable tradebook execution record.
    Itemizes trade price, execution slippage, and standard Indian statutory levies.
    """
    account = models.ForeignKey(
        PaperAccount,
        on_delete=models.CASCADE,
        related_name="trades",
        db_index=True,
    )
    order = models.ForeignKey(
        PaperOrder,
        on_delete=models.CASCADE,
        related_name="trades",
        db_index=True,
    )
    listing = models.ForeignKey(
        ExchangeListing,
        on_delete=models.CASCADE,
        related_name="paper_trades",
        db_index=True,
    )
    trade_side = models.CharField(
        max_length=4,
        choices=OrderSide.choices,
        db_index=True,
    )
    product_type = models.CharField(
        max_length=4,
        choices=ProductType.choices,
    )
    execution_price = models.DecimalField(
        max_digits=12,
        decimal_places=4,
    )
    quantity = models.PositiveIntegerField()
    turnover = models.DecimalField(
        max_digits=14,
        decimal_places=2,
    )
    brokerage = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        default=Decimal("20.00"),
    )
    stt = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        default=Decimal("0.00"),
    )
    exchange_charges = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        default=Decimal("0.00"),
    )
    gst = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        default=Decimal("0.00"),
    )
    sebi_charges = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        default=Decimal("0.00"),
    )
    stamp_duty = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        default=Decimal("0.00"),
    )
    total_charges = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        default=Decimal("0.00"),
    )
    net_realized_pnl = models.DecimalField(
        max_digits=14,
        decimal_places=2,
        null=True,
        blank=True,
    )
    journal_entry = models.ForeignKey(
        "trading.TradeJournal",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="paper_trades",
        help_text="Optional link to Trade Journal entry exported from this paper trade.",
    )
    executed_at = models.DateTimeField(
        auto_now_add=True,
        db_index=True,
    )

    class Meta:
        db_table = "paper_trading_trade"
        ordering = ["-executed_at"]

    def __str__(self):
        return f"Trade: {self.trade_side} {self.quantity}x {self.listing.symbol} @ ₹{self.execution_price:,.2f}"

