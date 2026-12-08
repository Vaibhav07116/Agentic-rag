"""Read-only ERP connector: product stock and customer credit balances.

The ERP is expected to expose two GET endpoints:

    GET {ERP_BASE_URL}/stock?product=<name>
        -> {"items": [{"sku": "...", "name": "...", "quantity": 42, ...}]}

    GET {ERP_BASE_URL}/customers/credit?name=<customer>
        -> {"items": [{"id": "...", "name": "...", "balance": 1200.0, ...}]}

Both are read-only. The API key is sent as `X-API-Key` and is never logged.
An `items` list, a bare list, a single object and `results`/`data` wrappers are
all accepted so the connector can be pointed at a thin internal proxy without
changing the application.

Failures raise `ErpError`; the orchestrator records that in `errors` and keeps
answering from the remaining sources.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any
from urllib.parse import quote

import httpx

from app.connectors.base import SourceItem

HttpGet = Callable[..., Any]

_CREDIT_WORDS = {
    "balance",
    "credit",
    "customer",
    "invoice",
    "outstanding",
    "owe",
    "owes",
    "payment",
}
_STOCK_WORDS = {
    "available",
    "inventory",
    "product",
    "quantity",
    "sku",
    "stock",
    "units",
    "warehouse",
}


class ErpError(RuntimeError):
    """The ERP could not answer a read-only lookup."""


def _clean_term(text: str) -> str:
    """Strip controls and cap the free-text lookup term."""
    return re.sub(r"[\x00-\x1f]+", " ", text or "").strip()[:200]


def _rows(payload: Any) -> list[dict[str, Any]]:
    """Normalise the small set of response shapes the ERP may return."""
    if isinstance(payload, list):
        return [row for row in payload if isinstance(row, dict)]
    if isinstance(payload, dict):
        for key in ("items", "results", "data", "records"):
            value = payload.get(key)
            if isinstance(value, list):
                return [row for row in value if isinstance(row, dict)]
        return [payload]
    return []


def _number(value: Any) -> float | int | None:
    """Read a number even when the ERP sends `"1,200.00"`."""
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        return value
    cleaned = re.sub(r"[^0-9.\-]", "", str(value))
    try:
        return float(cleaned)
    except ValueError:
        return None


def _format_quantity(value: float | int) -> str:
    if float(value).is_integer():
        return f"{int(value):,}"
    return f"{value:,.2f}"


def _format_money(value: float | int) -> str:
    return f"{value:,.2f}"


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-") or "unknown"


def _occurred_at(row: dict[str, Any]) -> str:
    value = row.get("updated_at") or row.get("occurred_at") or row.get("last_updated")
    return str(value) if value else datetime.now(UTC).isoformat()


def _is_credit_query(query: str) -> bool:
    words = set(re.findall(r"[a-z0-9]+", (query or "").lower()))
    # Explicit stock language wins when a question mentions both, so a query
    # like "stock for customer Acme" does not become a credit lookup.
    return bool(words & _CREDIT_WORDS) and not bool(words & _STOCK_WORDS)


class ErpConnector:
    """Query stock levels and credit balances from a read-only ERP API."""

    name = "erp"

    def __init__(
        self,
        base_url: str,
        api_key: str = "",
        *,
        timeout: float = 10.0,
        http_get: HttpGet | None = None,
    ):
        self.base_url = (base_url or "").rstrip("/")
        self.api_key = api_key
        self.timeout = timeout
        self._http_get = http_get or httpx.get

    def search(self, query: str, *, limit: int = 5) -> list[SourceItem]:
        """Route a natural-language question to one of the two lookups."""
        if not self.base_url:
            raise ErpError("ERP is not configured.")
        if _is_credit_query(query):
            return self.credit(query, limit=limit)
        return self.stock(query, limit=limit)

    def stock(self, product: str, *, limit: int = 5) -> list[SourceItem]:
        """Return stock rows for a product name."""
        term = _clean_term(product)
        if not term:
            raise ErpError("No product name was provided.")
        payload = self._get("stock", {"product": term})

        items: list[SourceItem] = []
        for row in _rows(payload)[: max(1, limit)]:
            name = str(row.get("name") or row.get("product") or term).strip()
            sku = str(row.get("sku") or row.get("id") or "").strip()
            quantity = _number(row.get("quantity", row.get("stock", row.get("available"))))
            if quantity is None:
                continue

            warehouse = str(row.get("warehouse") or row.get("location") or "").strip()
            label = f"{name} ({sku})" if sku else name
            content = f"{label} has {_format_quantity(quantity)} units in stock"
            content += f" at {warehouse}." if warehouse else "."
            claim_key = f"erp.stock.{sku or _slug(name)}"

            items.append(
                SourceItem(
                    id=f"erp:stock:{sku or _slug(name)}",
                    title=f"Stock: {name}",
                    content=content,
                    source="erp",
                    occurred_at=_occurred_at(row),
                    author="ERP",
                    uri=str(
                        row.get("uri")
                        or f"{self.base_url}/stock?product={quote(term)}"
                    ),
                    kind="stock",
                    trust=0.95,
                    metadata={"claim_key": claim_key, "claim_value": quantity},
                )
            )
        return items

    def credit(self, customer: str, *, limit: int = 5) -> list[SourceItem]:
        """Return credit-balance rows for a customer name."""
        term = _clean_term(customer)
        if not term:
            raise ErpError("No customer name was provided.")
        payload = self._get("customers/credit", {"name": term})

        items: list[SourceItem] = []
        for row in _rows(payload)[: max(1, limit)]:
            name = str(row.get("name") or row.get("customer") or term).strip()
            customer_id = str(row.get("id") or row.get("customer_id") or "").strip()
            balance = _number(
                row.get("balance", row.get("credit_balance", row.get("outstanding")))
            )
            if balance is None:
                continue

            currency = str(row.get("currency") or "USD").strip().upper()
            credit_limit = _number(row.get("credit_limit"))
            label = f"{name} ({customer_id})" if customer_id else name
            content = (
                f"Customer {label} has a credit balance of "
                f"{currency} {_format_money(balance)}."
            )
            if credit_limit is not None:
                content += f" The credit limit is {currency} {_format_money(credit_limit)}."
            claim_key = f"erp.credit.{customer_id or _slug(name)}"

            items.append(
                SourceItem(
                    id=f"erp:credit:{customer_id or _slug(name)}",
                    title=f"Credit balance: {name}",
                    content=content,
                    source="erp",
                    occurred_at=_occurred_at(row),
                    author="ERP",
                    uri=str(
                        row.get("uri")
                        or f"{self.base_url}/customers/credit?name={quote(term)}"
                    ),
                    kind="credit",
                    trust=0.95,
                    metadata={"claim_key": claim_key, "claim_value": balance},
                )
            )
        return items

    def _get(self, path: str, params: dict[str, str]) -> Any:
        """One read-only request, with every transport failure normalised."""
        url = f"{self.base_url}/{path.lstrip('/')}"
        headers = {"Accept": "application/json"}
        if self.api_key:
            headers["X-API-Key"] = self.api_key

        try:
            response = self._http_get(
                url, params=params, headers=headers, timeout=self.timeout
            )
        except httpx.TimeoutException as exc:
            raise ErpError("ERP lookup timed out.") from exc
        except httpx.HTTPError as exc:
            raise ErpError("ERP could not be reached.") from exc

        status = getattr(response, "status_code", 200)
        if status >= 400:
            raise ErpError(f"ERP returned HTTP {status}.")

        try:
            return response.json()
        except (ValueError, AttributeError) as exc:
            raise ErpError("ERP returned an unreadable response.") from exc


def erp_search_tool(
    *,
    base_url: str,
    api_key: str = "",
    timeout: float = 10.0,
    http_get: HttpGet | None = None,
) -> Any:
    """Build the `(query, subtasks) -> dict` callable the orchestrator runs."""
    connector = ErpConnector(
        base_url, api_key, timeout=timeout, http_get=http_get
    )

    def tool(query: str, subtasks: list[str]) -> dict[str, Any]:
        """Look up product stock levels and customer credit balances in the ERP."""
        items = connector.search(query, limit=5)
        return {"source": "erp", "items": [item.to_tool_item() for item in items]}

    return tool
