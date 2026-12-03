"""P1-SP-00 acceptance: the catalog loads and every schema is valid JSON Schema."""

from pathlib import Path

import pytest
from am_contracts.tools import ToolCatalog, load_tool_catalog
from jsonschema.validators import Draft202012Validator

CATALOG_PATH = Path(__file__).resolve().parents[3] / "contracts" / "tools" / "tool-catalog.yaml"

EXPECTED_TOOLS = {
    "helpdesk.list_tickets",
    "helpdesk.get_ticket",
    "helpdesk.reply_ticket",
    "helpdesk.escalate_ticket",
    "stripe.find_customer",
    "stripe.get_customer",
    "stripe.list_charges",
    "stripe.create_refund",
    "stripe.list_products",
    "stripe.sales_summary",
    "stripe.update_product_price",
    "stripe.list_pending_invoice_items",
    "stripe.create_draft_invoice",
    "stripe.finalize_invoice",
    "market.competitor_prices",
    "market.review_sentiment",
    "tax.lookup_rate",
    "tax.filing_calendar",
}


@pytest.fixture
def catalog() -> ToolCatalog:
    return load_tool_catalog(CATALOG_PATH)


def test_catalog_loads(catalog: ToolCatalog) -> None:
    assert catalog.version == 1
    assert {t.name for t in catalog.tools} == EXPECTED_TOOLS


def test_every_schema_is_valid_json_schema(catalog: ToolCatalog) -> None:
    for tool in catalog.tools:
        Draft202012Validator.check_schema(tool.input_schema)
        Draft202012Validator.check_schema(tool.output_schema)


def test_phase_1_is_exactly_the_helpdesk_tools(catalog: ToolCatalog) -> None:
    assert {t.name for t in catalog.for_phase(1)} == {
        "helpdesk.list_tickets",
        "helpdesk.get_ticket",
        "helpdesk.reply_ticket",
        "helpdesk.escalate_ticket",
    }


def test_no_tool_defines_idempotency_key(catalog: ToolCatalog) -> None:
    """docs/plan/05 §10.3: idempotency_key is reserved for the SDK/MCP layer."""
    for tool in catalog.tools:
        assert "idempotency_key" not in tool.input_schema.get("properties", {})


def test_side_effect_tools_have_approval_metadata(catalog: ToolCatalog) -> None:
    for tool in catalog.tools:
        if tool.side_effect:
            assert tool.approval_title, f"{tool.name} missing approval_title"


def test_monetary_fact_is_listed_in_facts(catalog: ToolCatalog) -> None:
    for tool in catalog.tools:
        if tool.monetary_fact is not None:
            assert tool.monetary_fact in tool.facts


def test_connectors_match_tool_prefixes(catalog: ToolCatalog) -> None:
    connectors = {t.connector for t in catalog.tools}
    assert connectors <= set(catalog.connectors)
    assert connectors == {"helpdesk", "stripe", "market", "tax"}
