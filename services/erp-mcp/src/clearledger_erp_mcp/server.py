"""MCPServer tool registration for ClearLedger's ERP & Bank systems."""

from __future__ import annotations

from typing import Any

from mcp.server import MCPServer

from clearledger_erp_mcp.tools import ErpToolset

TOOL_NAMES: tuple[str, ...] = (
    "get_purchase_order",
    "list_goods_receipts",
    "get_vendor_master",
    "get_vendor_bank_history",
    "get_invoice",
    "list_vendor_invoices",
    "list_credit_memos",
    "check_fiscal_period",
    "get_gl_account",
    "get_fx_rate",
    "post_journal_entry",
    "search_bank_transactions",
    "get_remittance_advice",
)


def build_mcp_server(toolset: ErpToolset) -> MCPServer:
    """Create an MCPServer instance exposing all 13 Procurement, Subledger, and Bank tools."""
    server = MCPServer(
        name="clearledger-erp-mcp",
        title="ClearLedger ERP & Bank MCP Server",
        description=(
            "Exposes Procurement, AP/AR Subledger, and Bank Feed lookup tools plus "
            "approval-gated journal-entry posting."
        ),
        version="0.1.0",
    )

    @server.tool(description="Fetch a Purchase Order header, line items, and legal entity caps.")
    def get_purchase_order(po_number: str) -> dict[str, Any]:
        return toolset.get_purchase_order(po_number)

    @server.tool(
        description="List all Goods Receipts for a Purchase Order and cumulative qty per SKU."
    )
    def list_goods_receipts(po_number: str) -> dict[str, Any]:
        return toolset.list_goods_receipts(po_number)

    @server.tool(description="Fetch vendor master status, payment terms, and bank metadata.")
    def get_vendor_master(vendor_id_or_code: str) -> dict[str, Any]:
        return toolset.get_vendor_master(vendor_id_or_code)

    @server.tool(
        description="Check vendor bank-account update history against the 7-day fraud window."
    )
    def get_vendor_bank_history(
        vendor_id_or_code: str,
        reference_date: str | None = None,
    ) -> dict[str, Any]:
        return toolset.get_vendor_bank_history(vendor_id_or_code, reference_date)

    @server.tool(description="Fetch an AP invoice header, line items, and S3 PDF pointer.")
    def get_invoice(invoice_id_or_number: str) -> dict[str, Any]:
        return toolset.get_invoice(invoice_id_or_number)

    @server.tool(
        description="List recent invoices for a vendor to check duplicates or split structuring."
    )
    def list_vendor_invoices(
        vendor_id_or_code: str,
        entity_code: str | None = None,
        days_window: int = 30,
        reference_date: str | None = None,
    ) -> dict[str, Any]:
        return toolset.list_vendor_invoices(
            vendor_id_or_code,
            entity_code=entity_code,
            days_window=days_window,
            reference_date=reference_date,
        )

    @server.tool(description="List vendor credit memos available to offset open invoices.")
    def list_credit_memos(
        vendor_id_or_code: str,
        status: str | None = "open",
    ) -> dict[str, Any]:
        return toolset.list_credit_memos(vendor_id_or_code, status=status)

    @server.tool(
        description=(
            "Check if a fiscal period (YYYY-MM or ISO date) is open or closed for an entity."
        )
    )
    def check_fiscal_period(entity_code: str, period_code_or_date: str) -> dict[str, Any]:
        return toolset.check_fiscal_period(entity_code, period_code_or_date)

    @server.tool(description="Fetch a GL account record and verify whether it is active.")
    def get_gl_account(account_code: str) -> dict[str, Any]:
        return toolset.get_gl_account(account_code)

    @server.tool(description="Fetch the ECB FX conversion rate on or prior to rate_date.")
    def get_fx_rate(from_currency: str, to_currency: str, rate_date: str) -> dict[str, Any]:
        return toolset.get_fx_rate(from_currency, to_currency, rate_date)

    @server.tool(
        description=(
            "Post a balanced Adjusting Journal Entry. Requires a valid signed Controller "
            "approval token matching the exact entry payload, Segregation of Duties, active "
            "GL accounts, and an open fiscal period."
        )
    )
    def post_journal_entry(
        entry_payload: dict[str, Any],
        approval_token: str,
    ) -> dict[str, Any]:
        return toolset.post_journal_entry(entry_payload, approval_token)

    @server.tool(
        description="Search bank settlement transactions by entity, counterparty/ref, or amount."
    )
    def search_bank_transactions(
        entity_code: str,
        counterparty_or_ref: str | None = None,
        amount: str | None = None,
        currency_code: str | None = None,
        limit: int = 20,
    ) -> dict[str, Any]:
        return toolset.search_bank_transactions(
            entity_code=entity_code,
            counterparty_or_ref=counterparty_or_ref,
            amount=amount,
            currency_code=currency_code,
            limit=limit,
        )

    @server.tool(
        description="Fetch bank settlement details and any unstructured S3 remittance advice email."
    )
    def get_remittance_advice(bank_tx_id_or_ref: str) -> dict[str, Any]:
        return toolset.get_remittance_advice(bank_tx_id_or_ref)

    return server
