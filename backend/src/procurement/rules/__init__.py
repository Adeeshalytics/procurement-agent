"""Deterministic compliance rules, bid pricing and supplier selection."""

from procurement.rules.engine import assess_item, assess_quote, select_supplier
from procurement.rules.models import ItemAssessment, ItemInputs, QuoteAssessment, RuleConfig
from procurement.rules.price import price_line

__all__ = [
    "ItemAssessment",
    "ItemInputs",
    "QuoteAssessment",
    "RuleConfig",
    "assess_item",
    "assess_quote",
    "price_line",
    "select_supplier",
]


def config_from_settings(settings) -> RuleConfig:
    return RuleConfig(
        commission_rate=settings.agent_commission_rate,
        shelf_life_min_basis=settings.shelf_life_min_basis,
    )
