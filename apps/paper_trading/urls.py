"""
PaperTrading URL routing configuration.
"""
from django.urls import path

from apps.paper_trading import views

app_name = "paper_trading"

urlpatterns = [
    # Terminal Dashboard
    path("", views.terminal_view, name="terminal"),

    # Virtual Sandbox Management
    path("sandbox/create/", views.create_sandbox_view, name="sandbox_create"),
    path("sandbox/switch/<uuid:sandbox_id>/", views.switch_sandbox_view, name="sandbox_switch"),
    path("sandbox/update/<uuid:sandbox_id>/", views.update_sandbox_view, name="sandbox_update"),
    path("sandbox/delete/<uuid:sandbox_id>/", views.delete_sandbox_view, name="sandbox_delete"),

    # Order Lifecycle Actions
    path("order/drawer/<str:symbol>/", views.order_drawer_view, name="order_drawer"),
    path("order/place/", views.place_order_view, name="order_place"),
    path("order/cancel/<uuid:order_id>/", views.cancel_order_view, name="order_cancel"),
    path("order/delete-selected/", views.delete_selected_orders_view, name="orders_delete_selected"),
    path("order/bulk-import/", views.bulk_import_orders_view, name="orders_bulk_import"),
    path("order/estimate-charges/", views.estimate_charges_api, name="estimate_charges"),

    # Position Actions
    path("position/square-off/<uuid:position_id>/", views.square_off_position_view, name="position_square_off"),
    path("position/brackets/<uuid:position_id>/", views.update_position_brackets_view, name="position_brackets"),
    path("position/delete-selected/", views.delete_selected_positions_view, name="positions_delete_selected"),

    # Tradebook & Export Actions
    path("trade/delete-selected/", views.delete_selected_trades_view, name="trades_delete_selected"),
    path("export/positions/", views.export_positions_csv_view, name="export_positions_csv"),
    path("export/trades/", views.export_tradebook_csv_view, name="export_tradebook_csv"),

    # Account Actions
    path("account/reset/", views.reset_account_view, name="account_reset"),

    # Phase 5: Trade Journal Bridge
    path("trade/journal/<uuid:trade_id>/", views.export_to_journal_view, name="export_to_journal"),
]
