from __future__ import annotations

import re
from typing import Any


class QueryAnalyzer:
    """Route user text to structured operations, report summary, or RAG."""

    _SUMMARY_TERMS = (
        "summarize",
        "summarized",
        "summarise",
        "summary",
        "overview",
        "recap",
        "give me the highlights",
        "what happened",
    )
    _COLUMN_ALIASES = {
        "transaction_id": ("transaction id", "txn id"),
        "sender": ("sender", "payer", "from account"),
        "receiver": ("receiver", "payee", "to account"),
        "amount": ("amount", "value", "money", "transfer"),
        "timestamp": ("date", "time", "timestamp", "when"),
        "sender_country": ("sender country", "origin country", "from country"),
        "receiver_country": ("receiver country", "destination country", "to country"),
        "txn_method": ("method", "channel", "payment type"),
        "risk_score": ("risk score", "risk"),
        "risk_category": ("risk category", "risk level"),
        "pattern_type": ("pattern", "pattern type"),
        "member_count": ("member count", "members"),
        "ring_id": ("ring id", "ring"),
    }

    def analyze(self, query: str) -> dict[str, Any]:
        text = " ".join(query.lower().split())
        if not text:
            return {"route": "clarify", "reason": "empty_query"}

        if any(term in text for term in self._SUMMARY_TERMS):
            return {
                "route": "summary",
                "domain": "fraud_rings" if self._is_fraud_query(text) else "detection_report",
            }

        operation = self._detect_operation(text)
        if operation is None:
            return {"route": "retrieval"}

        domain = "fraud_rings" if self._is_fraud_query(text) else "transactions"
        column = self._detect_column(text, domain)
        group_by = self._detect_group_column(text, domain)
        limit_match = re.search(r"\b(?:top|bottom|first|latest|last)\s+(\d+)\b", text)
        return {
            "route": "operation",
            "operation": operation,
            "domain": domain,
            "column": column,
            "group_by": group_by,
            "limit": max(1, min(int(limit_match.group(1)), 100)) if limit_match else 10,
            "sort_descending": not any(term in text for term in ("bottom", "lowest", "smallest", "oldest")),
        }

    @staticmethod
    def _is_fraud_query(text: str) -> bool:
        return any(term in text for term in ("fraud", "ring", "suspicious", "risk", "pattern"))

    @staticmethod
    def _detect_operation(text: str) -> str | None:
        if re.search(
            r"\b(how many|count|number of|total number|total transactions|total rings)\b", text):
            return "count"
        if re.search(r"\b(average|avg|mean)\b", text):
            return "average"
        if re.search(r"\b(sum|total|how much)\b", text) and not re.search(r"\b(total number|total transactions|total rings)\b", text):
            return "sum"
        if re.search(r"\b(group|grouped|breakdown|distribution|per)\b", text) and re.search(r"\bby\b", text):
            return "group"
        if re.search(r"\bby\s+(country|method|pattern|risk category|sender|receiver)\b", text):
            return "group"
        if re.search(r"\b(top|bottom|highest|lowest|largest|smallest|most|least|latest|oldest)\b", text):
            return "rank"
        if re.search(r"\b(show|list|display|find|which|give me)\b", text):
            return "list"
        return None

    def _detect_column(self, text: str, domain: str) -> str:
        for column, aliases in self._COLUMN_ALIASES.items():
            if any(alias in text for alias in aliases):
                if domain == "fraud_rings" and column in {
                    "risk_score", "risk_category", "pattern_type", "member_count", "ring_id"
                }:
                    return column
                if domain == "transactions" and column in {
                    "transaction_id", "sender", "receiver", "amount", "timestamp", "sender_country", "receiver_country", "txn_method",
                }:
                    return column
        return "risk_score" if domain == "fraud_rings" else "amount"

    def _detect_group_column(self, text: str, domain: str) -> str | None:
        if domain == "fraud_rings":
            valid = ("pattern_type", "risk_category")
        else:
            valid = ("sender_country", "receiver_country", "txn_method", "sender", "receiver")
        for column in valid:
            aliases = self._COLUMN_ALIASES.get(column, (column.replace("_", " "),))
            if any(alias in text for alias in aliases):
                return column
            
        if domain == "fraud_rings" and "by pattern" in text:
            return "pattern_type"
        if "by country" in text:
            return "sender_country"
        if "by method" in text:
            return "txn_method"
        return None
