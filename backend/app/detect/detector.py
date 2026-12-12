"""Deterministic 4-category supply and commercial anomaly detectors."""

from __future__ import annotations

import json
import math
import re
from collections import defaultdict
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Any

from backend.app.comms.recipients import align_greeting, recipient_identity
from backend.app.detect.confirmations import confirmation_date, verified_text
from backend.app.store.db import TaktDB, utc_now_iso

DEFAULT_FX_TO_EUR: dict[str, float] = {
    "EUR": 1.0,
    "USD": 0.92,
    "CNY": 0.13,
    "INR": 0.011,
    "KRW": 0.00068,
    "PLN": 0.23,
    "GBP": 1.18,
    "CHF": 1.07,
    "JPY": 0.0062,
}

AUTO_RESOLVABLE_SENT_STATUSES = (
    "agent_sent",
    "awaiting_reply",
    "emailed",
)

ACTIVE_PRESERVED_STATUSES = (
    "emailed",
    "awaiting_reply",
    "agent_sent",
    "reply_received",
    "approved",
    "resolved",
    "dismissed",
    "awaiting_approval",
)

# A missing detector signal cannot prove signature, settlement or release.
REVIEW_REQUIRED = ("contract_cliff:", "amendment_trap:", "governance_block:", "ld_claim:", "price_drift:", "price_notice:")


# ---------------------------------------------------------------------------
# Generic parsing, FX, date, and evidence helpers
# ---------------------------------------------------------------------------


def _loads_json(raw: str | None, fallback: Any) -> Any:
    if not raw:
        return fallback
    try:
        return json.loads(raw)
    except (ValueError, TypeError):
        return fallback


def _as_float(val: Any, default: float | None = None) -> float | None:
    if val is None or val == "" or isinstance(val, bool):
        return default
    if isinstance(val, (int, float)):
        return float(val)
    cleaned = str(val).strip().replace(" ", "")
    if "," in cleaned and "." not in cleaned:
        cleaned = cleaned.replace(",", ".")
    elif "," in cleaned and "." in cleaned:
        if cleaned.rfind(",") > cleaned.rfind("."):
            cleaned = cleaned.replace(".", "").replace(",", ".")
        else:
            cleaned = cleaned.replace(",", "")
    cleaned = re.sub(r"[^0-9.\-]", "", cleaned)
    if not cleaned:
        return default
    try:
        return float(cleaned)
    except ValueError:
        return default


def _as_bool(val: Any) -> bool | None:
    if val is None:
        return None
    if isinstance(val, bool):
        return val
    if isinstance(val, (int, float)):
        return bool(val)
    s = str(val).strip().lower()
    if s in ("true", "yes", "y", "1", "pass", "passed", "ok", "accepted"):
        return True
    if s in ("false", "no", "n", "0", "fail", "failed", "rejected", "nok"):
        return False
    return None


def _parse_date(val: Any) -> date | None:
    if not val:
        return None
    if isinstance(val, date) and not isinstance(val, datetime):
        return val
    if isinstance(val, datetime):
        return val.date()
    s = str(val).strip()
    if not s or s.startswith("9999"):
        return None
    iso_match = re.search(r"(\d{4})-(\d{1,2})-(\d{1,2})", s)
    if iso_match:
        try:
            return date(int(iso_match.group(1)), int(iso_match.group(2)), int(iso_match.group(3)))
        except ValueError:
            pass
    for fmt in ("%Y-%m-%d", "%d.%m.%Y", "%m/%d/%Y", "%d/%m/%Y", "%Y/%m/%d"):
        try:
            return datetime.strptime(s[:10], fmt).date()
        except ValueError:
            continue
    return None


def _parse_annual_or_iso_date(val: Any, ref_date: date) -> date | None:
    """Resolve full dates or annual month-day strings (e.g. '11-30', '30 Nov') relative to ref_date."""
    full = _parse_date(val)
    if full:
        return full
    if not val:
        return None
    s = str(val).strip()
    mm_dd = re.match(r"^(\d{1,2})[-/](\d{1,2})$", s)
    if mm_dd:
        m, d = int(mm_dd.group(1)), int(mm_dd.group(2))
        try:
            return date(ref_date.year, m, d)
        except ValueError:
            return None
    for fmt in ("%d %b", "%d %B", "%b %d", "%B %d"):
        try:
            parsed = datetime.strptime(s, fmt)
            return date(ref_date.year, parsed.month, parsed.day)
        except ValueError:
            continue
    return None


def _subtract_months(ref: date, months: int) -> date:
    total_months = ref.year * 12 + (ref.month - 1) - months
    year, month_idx = divmod(total_months, 12)
    month = month_idx + 1
    day = min(ref.day, [31, 29 if year % 4 == 0 and (year % 100 != 0 or year % 400 == 0) else 28,
                      31, 30, 31, 30, 31, 31, 30, 31, 30, 31][month - 1])
    return date(year, month, day)


def _pick(data: dict[str, Any], *keys: str, default: Any = None) -> Any:
    for key in keys:
        if key in data and data[key] not in (None, ""):
            return data[key]
    return default


def _to_eur(amount: float | None, currency: Any, fx_to_eur: dict[str, float]) -> float:
    if amount is None:
        return 0.0
    cur = str(currency or "EUR").strip().upper() or "EUR"
    rate = fx_to_eur.get(cur, 1.0)
    return float(amount) * rate


def _fmt_money(amount_orig: float, currency: Any, amount_eur: float) -> str:
    cur = str(currency or "EUR").strip().upper() or "EUR"
    if cur == "EUR":
        return f"€{amount_eur:,.0f}"
    return f"€{amount_eur:,.0f} ({amount_orig:,.0f} {cur})"


def _incoterm_code(val: str | None) -> str:
    if not val:
        return ""
    tokens = re.findall(r"[A-Za-z]{3}", val.upper())
    return tokens[0] if tokens else val.strip().upper()


_GENERIC_SCOPE_WORDS = {
    "part", "parts", "item", "items", "unit", "units", "piece", "pieces",
    "component", "components", "material", "materials", "product", "products",
    "good", "goods", "order", "orders", "supply", "all", "any", "for", "and", "the",
}


def _stem_word(word: str) -> str:
    w = word.lower().strip()
    if len(w) > 4 and w.endswith("ies"):
        return w[:-3] + "y"
    if len(w) > 3 and w.endswith("s") and not w.endswith("ss"):
        return w[:-1]
    return w


def _rush_clause_applies_to_material(rush_clause: str, material_desc: str) -> bool:
    """Return False if rush_clause restricts applicability to specific product categories that exclude material_desc."""
    clause = (rush_clause or "").strip()
    desc = (material_desc or "").strip()
    if not clause or not desc:
        return True

    desc_tokens = {_stem_word(t) for t in re.findall(r"[A-Za-z]{3,}", desc)}
    if not desc_tokens:
        return True

    # Explicit exclusion phrases ("excludes cartons", "not valid for housings")
    excl_match = re.findall(
        r"(?:exclud(?:e|es|ing)|not\s+(?:for|valid\s+for|applicable\s+to|cover(?:ing)?))\s+([A-Za-z0-9,\s/\-]+)",
        clause,
        flags=re.IGNORECASE,
    )
    for phrase in excl_match:
        excl_tokens = {_stem_word(t) for t in re.findall(r"[A-Za-z]{3,}", phrase)} - _GENERIC_SCOPE_WORDS
        if excl_tokens & desc_tokens:
            return False

    # Restricted scope list: parenthetical list like "(labels, leaflets)" or "printed parts" / "only for X"
    scope_tokens: set[str] = set()
    for grp in re.findall(r"\(([A-Za-z0-9,\s/\-]+)\)", clause):
        cand = {_stem_word(t) for t in re.findall(r"[A-Za-z]{3,}", grp)} - _GENERIC_SCOPE_WORDS
        if cand:
            scope_tokens.update(cand)

    for grp in re.findall(
        r"(?:only\s+for|limited\s+to|applies\s+to|covers)\s+([A-Za-z0-9,\s/\-]+?)(?:\.|;|within|at|$)",
        clause,
        flags=re.IGNORECASE,
    ):
        cand = {_stem_word(t) for t in re.findall(r"[A-Za-z]{3,}", grp)} - _GENERIC_SCOPE_WORDS
        if cand:
            scope_tokens.update(cand)

    if re.search(r"\bprinted\s+(?:part|parts|item|items|material|materials)\b", clause, flags=re.IGNORECASE):
        scope_tokens.add("printed")

    if not scope_tokens:
        return True
    return bool(scope_tokens & desc_tokens)


def _extract_notice_date(doc: dict[str, Any], ej: dict[str, Any]) -> date | None:
    """Parse notice issue date from source filename first, then notice_date or effective_date."""
    sf = str(doc.get("source_file") or "")
    fname = sf.rsplit("/", 1)[-1]
    iso_m = re.search(r"(\d{4}-\d{2}-\d{2})", fname)
    if iso_m:
        parsed = _parse_date(iso_m.group(1))
        if parsed:
            return parsed
    compact_m = re.search(r"(20\d{2})(0[1-9]|1[0-2])(0[1-9]|[12]\d|3[01])", fname)
    if compact_m:
        try:
            return date(int(compact_m.group(1)), int(compact_m.group(2)), int(compact_m.group(3)))
        except ValueError:
            pass
    return _parse_date(_pick(ej, "notice_date", "issued_date", "effective_date") or doc.get("effective_date"))


def _extract_quote(raw_json: str | None, keywords: tuple[str, ...] = ()) -> tuple[str, str]:
    """Return (locator, quote) from verbatim_quotes_json or verbatim_clauses_json."""
    parsed = _loads_json(raw_json, None)
    candidates: list[tuple[str, str]] = []
    if isinstance(parsed, dict):
        for k, v in parsed.items():
            if isinstance(v, dict):
                q = str(_pick(v, "quote", "text", "clause", "verbatim", default=""))
                loc = str(_pick(v, "locator", "section", default=k))
                if q:
                    candidates.append((loc, q))
            elif isinstance(v, str) and v.strip():
                candidates.append((str(k), v.strip()))
    elif isinstance(parsed, list):
        for idx, item in enumerate(parsed):
            if isinstance(item, dict):
                q = str(_pick(item, "quote", "text", "clause", "verbatim", default=""))
                loc = str(_pick(item, "locator", "section", "page", default=f"quote #{idx + 1}"))
                if q:
                    candidates.append((loc, q))
            elif isinstance(item, str) and item.strip():
                candidates.append((f"quote #{idx + 1}", item.strip()))
    if not candidates:
        return ("document", "")
    if keywords:
        for loc, q in candidates:
            hay = f"{loc} {q}".lower()
            if any(kw.lower() in hay for kw in keywords):
                return (loc, q)
    return candidates[0]


def _match_market_news(
    ctx: _ContextData,
    supplier_id: str | None,
    material_id: str | None = None,
    extra_keywords: tuple[str, ...] = (),
    limit: int = 2,
) -> list[dict[str, Any]]:
    """Find market_news items matching a supplier's region and commodity/logistics tags."""
    sup = ctx.suppliers.get(supplier_id or "", {})
    sup_country = str(sup.get("country") or "").strip().upper()
    comp = ctx.components.get(material_id or "", {})
    ct = ctx.contracts.get(supplier_id or "", {})

    context_parts = [
        str(sup.get("category") or ""),
        str(comp.get("description") or ""),
        str(comp.get("category") or ""),
        str(ct.get("force_majeure_notes") or ""),
        str(ct.get("price_change_rule") or ""),
        " ".join(extra_keywords),
    ]
    # Also include all components supplied by this supplier if material_id is unset
    if supplier_id and not material_id:
        for sc in ctx.supplier_components:
            if sc.get("supplier_id") == supplier_id:
                c = ctx.components.get(sc.get("component_id") or "", {})
                context_parts.append(str(c.get("description") or ""))
                context_parts.append(str(c.get("category") or ""))

    context_low = " ".join(context_parts).lower()
    context_tokens = {_stem_word(t) for t in re.findall(r"[A-Za-z]{3,}", context_low)}
    if "aluminium" in context_tokens:
        context_tokens.add("aluminum")
    if "aluminum" in context_tokens:
        context_tokens.add("aluminium")
    if "die" in context_tokens and "cast" in context_tokens:
        context_tokens.update({"diecast", "casting"})

    matched: list[dict[str, Any]] = []
    for doc in ctx.extracted_docs:
        if (doc.get("doc_type") or "").strip().lower() != "market_news":
            continue
        ej = _loads_json(doc.get("extracted_json"), {})
        if not isinstance(ej, dict):
            continue
        for idx, item in enumerate(ej.get("items") or [], start=1):
            if not isinstance(item, dict):
                continue
            regions = [str(r).strip().upper() for r in (item.get("regions") or []) if r]
            region_ok = (not regions) or (sup_country and sup_country in regions) or (
                bool(extra_keywords) and any(k.lower() in ("port", "shipping", "hamburg") for k in extra_keywords)
            )
            if not region_ok:
                continue

            raw_tags = [str(t) for t in (item.get("tags") or []) if t]
            headline = str(item.get("headline") or "").strip()
            summary = str(item.get("summary") or "").strip()
            tag_tokens = set()
            for t in raw_tags:
                for tok in re.findall(r"[A-Za-z]{3,}", t.lower()):
                    tag_tokens.add(_stem_word(tok))
            head_tokens = {_stem_word(t) for t in re.findall(r"[A-Za-z]{4,}", headline)}
            overlap = (tag_tokens | head_tokens) & context_tokens
            if not overlap:
                continue

            item_id = str(item.get("id") or f"item #{idx}")
            src = str(item.get("source") or "Market News").strip()
            pub = str(item.get("published_at") or "").strip()[:10]
            matched.append(
                _make_evidence(
                    doc["source_file"],
                    f"{item_id} ({src}, {pub})" if pub else f"{item_id} ({src})",
                    f"Market Intelligence: {headline[:72]}",
                    f"Matched on {', '.join(sorted(overlap)[:4])}",
                    headline,
                    summary,
                    0.95,
                )
            )
            if len(matched) >= limit:
                return matched
    return matched


def _make_evidence(
    source_file: str,
    locator: str,
    label: str,
    erp_value: Any,
    doc_value: Any,
    verbatim_quote: str = "",
    confidence: float = 1.0,
) -> dict[str, Any]:
    return {
        "source_file": source_file,
        "locator": locator,
        "label": label,
        "erp_value": str(erp_value) if erp_value is not None else "",
        "doc_value": str(doc_value) if doc_value is not None else "",
        "verbatim_quote": verbatim_quote,
        "confidence": round(float(confidence), 3),
    }


# ---------------------------------------------------------------------------
# Dynamic org / contact / policy resolution (zero hardcoding)
# ---------------------------------------------------------------------------


@dataclass
class _ContextData:
    as_of_date: date
    fx_to_eur: dict[str, float]
    suppliers: dict[str, dict[str, Any]]
    components: dict[str, dict[str, Any]]
    supplier_components: list[dict[str, Any]]
    contacts: list[dict[str, Any]]
    contracts: dict[str, dict[str, Any]]
    extracted_docs: list[dict[str, Any]]
    synced_files: list[dict[str, Any]]
    vacant_roles: list[str]
    conditional_days_limit: int
    retroactive_extension_days: int | None = None


class _OwnerResolver:
    """Resolve internal owners and email targets dynamically from contacts, org_chart, and suppliers."""

    def __init__(self, ctx: _ContextData) -> None:
        self.ctx = ctx

    def _active_contacts(self) -> list[dict[str, Any]]:
        return [
            c for c in self.ctx.contacts
            if (c.get("name") or "").strip() and (c.get("email") or "").strip()
        ]

    def find_by_role(self, *role_keywords: str) -> tuple[str, str]:
        active = self._active_contacts()
        for kw in role_keywords:
            kw_low = kw.lower()
            for c in active:
                if kw_low in (c.get("role") or "").lower():
                    return c["name"], c["email"]
        # Fallback to Head of Procurement or first active procurement contact
        for c in active:
            if "head of procurement" in (c.get("role") or "").lower():
                return c["name"], c["email"]
        if active:
            return active[0]["name"], active[0]["email"]
        return ("Procurement Lead", "")

    def is_category_lead_vacant(self, category: str | None) -> bool:
        cat_low = (category or "").strip().lower()
        if not cat_low:
            return False
        for c in self.ctx.contacts:
            role_low = (c.get("role") or "").lower()
            note_low = (c.get("note") or "").lower()
            if "category lead" in role_low and cat_low in role_low:
                if not (c.get("name") or "").strip() or not (c.get("email") or "").strip() or "vacant" in note_low:
                    return True
        for vr in self.ctx.vacant_roles:
            vr_low = vr.lower()
            if "category lead" in vr_low and cat_low in vr_low:
                return True
        return False

    def resolve_for_supplier(
        self,
        supplier_id: str | None,
        prefer_buyer: bool = False,
        escalate_on_vacancy: bool = True,
    ) -> tuple[str, str]:
        sup = self.ctx.suppliers.get(supplier_id or "", {})
        category = (sup.get("category") or "").strip()
        cat_low = category.lower()
        active = self._active_contacts()

        if prefer_buyer and cat_low:
            for c in active:
                role_low = (c.get("role") or "").lower()
                if "buyer" in role_low and cat_low in role_low:
                    return c["name"], c["email"]

        if cat_low and not self.is_category_lead_vacant(category):
            for c in active:
                role_low = (c.get("role") or "").lower()
                if "category lead" in role_low and cat_low in role_low:
                    return c["name"], c["email"]

        if not escalate_on_vacancy and cat_low:
            for c in active:
                role_low = (c.get("role") or "").lower()
                if "buyer" in role_low and cat_low in role_low:
                    return c["name"], c["email"]

        return self.find_by_role("head of procurement", "chief procurement officer")

    def resolve_for_po(self, supplier_id: str | None, buyer_name: str | None) -> tuple[str, str]:
        if buyer_name:
            b_low = buyer_name.strip().lower()
            for c in self._active_contacts():
                if (c.get("name") or "").strip().lower() == b_low:
                    return c["name"], c["email"]
        return self.resolve_for_supplier(supplier_id, prefer_buyer=True, escalate_on_vacancy=False)

    def supplier_email(self, supplier_id: str | None) -> tuple[str, str]:
        sup = self.ctx.suppliers.get(supplier_id or "", {})
        return (sup.get("contact_name") or sup.get("name") or supplier_id or "Supplier"), (sup.get("contact_email") or "")


def _load_context(db: TaktDB, fx_to_eur: dict[str, float]) -> _ContextData:
    row = db.conn.execute("SELECT MAX(snapshot_date) AS max_d FROM stock_batches").fetchone()
    as_of = _parse_date(row["max_d"] if row else None) or date.today()

    suppliers = {
        r["supplier_id"]: dict(r)
        for r in db.conn.execute("SELECT * FROM suppliers").fetchall()
    }
    components = {
        r["component_id"]: dict(r)
        for r in db.conn.execute("SELECT * FROM components").fetchall()
    }
    supplier_components = [
        dict(r) for r in db.conn.execute("SELECT * FROM supplier_components").fetchall()
    ]
    contacts = [dict(r) for r in db.conn.execute("SELECT * FROM contacts").fetchall()]
    contracts = {
        r["supplier_id"]: dict(r)
        for r in db.conn.execute("SELECT * FROM contract_terms").fetchall()
    }
    extracted_docs = [
        dict(r) for r in db.conn.execute("SELECT * FROM extracted_documents").fetchall()
    ]
    synced_files = [
        dict(r) for r in db.conn.execute("SELECT * FROM synced_files").fetchall()
    ]

    vacant_roles: list[str] = []
    conditional_days_limit = 90
    retroactive_extension_days: int | None = None
    for doc in extracted_docs:
        ej = _loads_json(doc.get("extracted_json"), {})
        if not isinstance(ej, dict):
            continue
        if doc.get("doc_type") == "org_chart":
            v = ej.get("vacant_roles") or []
            if isinstance(v, list):
                for item in v:
                    if isinstance(item, str) and item.strip():
                        vacant_roles.append(item.strip())
                    elif isinstance(item, dict):
                        role_txt = str(_pick(item, "role", "title", "name", default="")).strip()
                        if role_txt:
                            vacant_roles.append(role_txt)
        if doc.get("doc_type") == "policy":
            src_low = str(doc.get("source_file") or "").lower()
            quotes_raw = str(doc.get("verbatim_quotes_json") or "")
            retro_m = re.search(r"retroactively\s+within\s+(\d+)\s+days?", quotes_raw, flags=re.IGNORECASE)
            is_change_sheet = any(k in src_low for k in ("change_sheet", "change-sheet", "amendment", "v3.")) or bool(retro_m)
            lim = _as_float(_pick(ej, "conditional_release_days_limit", "conditional_days_limit", "conditional_release_max_days"))
            if retro_m:
                retroactive_extension_days = int(retro_m.group(1))
            elif is_change_sheet and lim and lim > 0:
                retroactive_extension_days = int(lim)
            elif lim and lim > 0:
                conditional_days_limit = int(lim)

    for ct in contracts.values():
        lim = ct.get("conditional_days_limit")
        if lim and int(lim) > 0:
            conditional_days_limit = int(lim)
            break

    return _ContextData(
        as_of_date=as_of,
        fx_to_eur=fx_to_eur,
        suppliers=suppliers,
        components=components,
        supplier_components=supplier_components,
        contacts=contacts,
        contracts=contracts,
        extracted_docs=extracted_docs,
        synced_files=synced_files,
        vacant_roles=vacant_roles,
        conditional_days_limit=conditional_days_limit,
        retroactive_extension_days=retroactive_extension_days,
    )


def _component_unit_price_eur(ctx: _ContextData, material_id: str | None, supplier_id: str | None = None) -> float:
    if not material_id:
        return 0.0
    candidates = [
        sc for sc in ctx.supplier_components
        if sc.get("component_id") == material_id and (not supplier_id or sc.get("supplier_id") == supplier_id)
    ]
    if not candidates:
        candidates = [sc for sc in ctx.supplier_components if sc.get("component_id") == material_id]
    for sc in candidates:
        up = _as_float(sc.get("unit_price"), 0.0) or 0.0
        if up > 0:
            return _to_eur(up, sc.get("currency"), ctx.fx_to_eur)
    return 0.0


def _primary_supplier_for_material(ctx: _ContextData, material_id: str) -> str | None:
    rows = [sc for sc in ctx.supplier_components if sc.get("component_id") == material_id]
    if not rows:
        return None
    rows.sort(
        key=lambda r: (
            str(r.get("is_primary") or "").strip().upper() in ("Y", "YES", "TRUE", "1"),
            _as_float(r.get("share"), 0.0) or 0.0,
        ),
        reverse=True,
    )
    return rows[0].get("supplier_id")


def _is_supplier_fitted_subcomponent(ctx: _ContextData, material_id: str) -> bool:
    rows = [sc for sc in ctx.supplier_components if sc.get("component_id") == material_id]
    if not rows:
        return False
    for r in rows:
        moq = _as_float(r.get("moq"), None)
        price = _as_float(r.get("unit_price"), None)
        note = (r.get("note") or "").lower()
        fitted_note = (
            "not ordered" in note
            or "not stocked" in note
            or "fitted by supplier" in note
        )
        if not (moq == 0 or price == 0 or fitted_note):
            return False
    return True


def _index_goods_receipts(db: TaktDB) -> tuple[dict[str, dict[str, Any]], dict[str, list[dict[str, Any]]], dict[str, list[dict[str, Any]]]]:
    rows = [dict(r) for r in db.conn.execute("SELECT * FROM goods_receipts").fetchall()]
    by_gr: dict[str, dict[str, Any]] = {}
    by_dn: dict[str, list[dict[str, Any]]] = defaultdict(list)
    by_po: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for r in rows:
        if r.get("gr_number"):
            by_gr[str(r["gr_number"]).strip()] = r
        if r.get("delivery_note"):
            by_dn[str(r["delivery_note"]).strip()].append(r)
        if r.get("po_number"):
            by_po[str(r["po_number"]).strip()].append(r)
    return by_gr, by_dn, by_po


def _match_grs_for_doc(
    doc: dict[str, Any],
    ej: dict[str, Any],
    by_gr: dict[str, dict[str, Any]],
    by_dn: dict[str, list[dict[str, Any]]],
    by_po: dict[str, list[dict[str, Any]]],
) -> list[dict[str, Any]]:
    gr_no = str(_pick(doc, "gr_number") or _pick(ej, "gr_number", "gr_no") or "").strip()
    if gr_no and gr_no in by_gr:
        return [by_gr[gr_no]]
    dn = str(_pick(doc, "delivery_note") or _pick(ej, "delivery_note", "delivery_note_number", "wz_number") or "").strip()
    if dn and dn in by_dn:
        return by_dn[dn]
    sf = str(doc.get("source_file") or "")
    dn_match = re.search(r"([A-Z]{2}-\d{6}-\d+)", sf)
    if dn_match and dn_match.group(1) in by_dn:
        return by_dn[dn_match.group(1)]
    po_no = str(_pick(doc, "po_number") or _pick(ej, "po_number", "po_no") or "").strip()
    if po_no and po_no in by_po:
        return by_po[po_no]
    return []


def _match_gr_for_doc(
    doc: dict[str, Any],
    ej: dict[str, Any],
    by_gr: dict[str, dict[str, Any]],
    by_dn: dict[str, list[dict[str, Any]]],
    by_po: dict[str, list[dict[str, Any]]],
) -> dict[str, Any] | None:
    grs = _match_grs_for_doc(doc, ej, by_gr, by_dn, by_po)
    return grs[0] if grs else None


def _resolve_scan_qty_for_gr(ej: dict[str, Any], material_id: str | None) -> tuple[bool, float | None]:
    """Match a GR's material_id against extracted multi-line receiving scan lines, falling back to top-level."""
    mat_norm = (material_id or "").strip().lower()
    raw_lines = ej.get("lines")
    if isinstance(raw_lines, list) and raw_lines:
        for ln in raw_lines:
            if not isinstance(ln, dict):
                continue
            ln_mat = str(ln.get("material_id") or "").strip().lower()
            if mat_norm and ln_mat and (mat_norm == ln_mat or mat_norm in ln_mat or ln_mat in mat_norm):
                has_hw = _as_bool(_pick(ln, "has_handwritten_correction", "handwritten_correction"))
                eff = _as_float(_pick(ln, "final_effective_qty", "effective_qty", "handwritten_qty", "printed_qty"))
                return bool(has_hw), eff
        if len(raw_lines) == 1 and isinstance(raw_lines[0], dict):
            ln = raw_lines[0]
            has_hw = _as_bool(_pick(ln, "has_handwritten_correction", "handwritten_correction"))
            eff = _as_float(_pick(ln, "final_effective_qty", "effective_qty", "handwritten_qty", "printed_qty"))
            return bool(has_hw), eff
        return False, None
    has_hw = _as_bool(_pick(ej, "has_handwritten_correction", "handwritten_correction"))
    eff = _as_float(_pick(ej, "final_effective_qty", "effective_qty", "handwritten_qty", "corrected_qty"))
    return bool(has_hw), eff


def _parse_annex_prices(raw_json: str | None) -> dict[str, tuple[float, str | None]]:
    parsed = _loads_json(raw_json, {})
    out: dict[str, tuple[float, str | None]] = {}
    if isinstance(parsed, dict):
        for k, v in parsed.items():
            if isinstance(v, dict):
                p = _as_float(_pick(v, "unit_price", "price", "annex_price"))
                cur = _pick(v, "currency")
                if p is not None:
                    out[str(k).strip()] = (p, str(cur).strip() if cur else None)
            else:
                p = _as_float(v)
                if p is not None:
                    out[str(k).strip()] = (p, None)
    elif isinstance(parsed, list):
        for item in parsed:
            if not isinstance(item, dict):
                continue
            mat = _pick(item, "material_id", "component_id", "part_id", "acme_part_id")
            p = _as_float(_pick(item, "unit_price", "price", "annex_price"))
            cur = _pick(item, "currency")
            if mat and p is not None:
                out[str(mat).strip()] = (p, str(cur).strip() if cur else None)
    return out


# ---------------------------------------------------------------------------
# Detector 1: line_stop_risk
# ---------------------------------------------------------------------------


def _detect_line_stop_risk(
    db: TaktDB,
    ctx: _ContextData,
    owners: _OwnerResolver,
    gr_indexes: tuple[dict[str, dict[str, Any]], dict[str, list[dict[str, Any]]], dict[str, list[dict[str, Any]]]],
) -> list[dict[str, Any]]:
    cases: list[dict[str, Any]] = []
    by_gr, by_dn, by_po = gr_indexes

    # 1. Daily demand per component from products * bom
    bom_rows = db.conn.execute(
        """
        SELECT b.parent_id, b.child_id, b.qty_per, b.valid_from, b.valid_to,
               p.name AS product_name, p.plan_weekly_units, p.assembly_line, p.std_cost_eur
        FROM bom b
        JOIN products p ON p.product_id = b.parent_id
        """
    ).fetchall()

    daily_use: dict[str, float] = defaultdict(float)
    lines_by_mat: dict[str, set[str]] = defaultdict(set)
    daily_output_eur_by_mat: dict[str, float] = defaultdict(float)
    seen_parent_for_mat: dict[str, set[str]] = defaultdict(set)

    for r in bom_rows:
        vf = _parse_date(r["valid_from"])
        vt = _parse_date(r["valid_to"])
        if vf and ctx.as_of_date < vf:
            continue
        if vt and ctx.as_of_date > vt:
            continue
        mat = r["child_id"]
        weekly = float(r["plan_weekly_units"] or 0.0)
        qty_per = float(r["qty_per"] or 0.0)
        if weekly <= 0 or qty_per <= 0:
            continue
        daily_use[mat] += (weekly / 5.0) * qty_per
        if r["assembly_line"]:
            lines_by_mat[mat].add(str(r["assembly_line"]).strip())
        if r["parent_id"] not in seen_parent_for_mat[mat]:
            seen_parent_for_mat[mat].add(r["parent_id"])
            daily_output_eur_by_mat[mat] += (weekly / 5.0) * float(r["std_cost_eur"] or 0.0)

    # 2. Stock batches snapshot
    batch_rows = [
        dict(r)
        for r in db.conn.execute(
            "SELECT * FROM stock_batches WHERE COALESCE(snapshot_date, ?) = ?",
            (ctx.as_of_date.isoformat(), ctx.as_of_date.isoformat()),
        ).fetchall()
    ]
    if not batch_rows:
        batch_rows = [dict(r) for r in db.conn.execute("SELECT * FROM stock_batches").fetchall()]

    erp_stock: dict[str, float] = defaultdict(float)
    safety_stock: dict[str, float] = defaultdict(float)
    stock_source_by_mat: dict[str, str] = {}
    batches_by_id: dict[str, dict[str, Any]] = {}
    for b in batch_rows:
        mat = b.get("material_id")
        if not mat:
            continue
        qty = float(b.get("quantity") or 0.0)
        erp_stock[mat] += qty
        safety_stock[mat] = max(safety_stock[mat], float(b.get("safety_stock") or 0.0))
        if b.get("source_file") and mat not in stock_source_by_mat:
            stock_source_by_mat[mat] = str(b["source_file"])
        if b.get("batch"):
            bid = str(b["batch"]).strip()
            if bid in batches_by_id:
                batches_by_id[bid]["quantity"] = float(batches_by_id[bid].get("quantity") or 0.0) + qty
            else:
                batches_by_id[bid] = {**b, "quantity": qty}

    # 3. Stock adjustments from Failed AQL inspection_report & receiving_scan corrections
    adjustments: dict[str, float] = defaultdict(float)
    adj_evidence: dict[str, list[dict[str, Any]]] = defaultdict(list)
    adj_suppliers: dict[str, set[str]] = defaultdict(set)

    for doc in ctx.extracted_docs:
        doc_type = (doc.get("doc_type") or "").strip().lower()
        ej = _loads_json(doc.get("extracted_json"), {})
        if not isinstance(ej, dict):
            ej = {}

        if doc_type == "inspection_report":
            aql_passed = _as_bool(_pick(ej, "aql_passed", "passed", "aql_result", "result"))
            gr_no = str(_pick(doc, "gr_number") or _pick(ej, "gr_number", "lot_number") or "").strip()
            if aql_passed is False and gr_no and gr_no in batches_by_id:
                batch = batches_by_id[gr_no]
                b_qty = float(batch.get("quantity") or 0.0)
                mat = batch.get("material_id")
                if b_qty > 0 and mat:
                    adjustments[mat] += b_qty
                    batch_sid = str(doc.get("supplier_id") or by_gr.get(gr_no, {}).get("supplier_id") or "").strip()
                    batch_sup_name = ctx.suppliers.get(batch_sid, {}).get("name") or (batch_sid or "another supplier")
                    if batch_sid:
                        adj_suppliers[mat].add(batch_sid)
                    sup_tag = f" (from {batch_sup_name} / {batch_sid})" if batch_sid else ""
                    loc, quote = _extract_quote(doc.get("verbatim_quotes_json"), ("aql", "fail", "leak", "reject"))
                    adj_evidence[mat].append(
                        _make_evidence(
                            doc["source_file"],
                            loc,
                            f"Failed AQL lot {gr_no}{sup_tag} in unrestricted stock",
                            f"{b_qty:,.0f} pcs unrestricted",
                            f"AQL FAILED{sup_tag} ({b_qty:,.0f} pcs unusable)",
                            quote,
                            float(doc.get("confidence") or 0.95),
                        )
                    )

        elif doc_type == "receiving_scan":
            for gr in _match_grs_for_doc(doc, ej, by_gr, by_dn, by_po):
                gr_no = str(gr.get("gr_number") or "").strip()
                if gr_no not in batches_by_id:
                    continue
                mat = gr.get("material_id")
                has_hw, eff_qty = _resolve_scan_qty_for_gr(ej, mat)
                qty_rec = float(gr.get("qty_received") or 0.0)
                existing_batch_qty = max(0.0, float(batches_by_id[gr_no].get("quantity") or 0.0))
                if mat and eff_qty is not None and (has_hw or abs(qty_rec - eff_qty) > 1.0) and qty_rec > eff_qty:
                    delta = min(qty_rec - eff_qty, existing_batch_qty)
                    if delta <= 0:
                        continue
                    adjustments[mat] += delta
                    scan_sid = str(gr.get("supplier_id") or doc.get("supplier_id") or "").strip()
                    scan_sup_name = ctx.suppliers.get(scan_sid, {}).get("name") or (scan_sid or "supplier")
                    if scan_sid:
                        adj_suppliers[mat].add(scan_sid)
                    sup_tag = f" ({scan_sup_name} / {scan_sid})" if scan_sid else ""
                    loc, quote = _extract_quote(doc.get("verbatim_quotes_json"), ("qty", "hand", "cross", "sign"))
                    adj_evidence[mat].append(
                        _make_evidence(
                            doc["source_file"],
                            loc,
                            f"Receiving scan correction on GR {gr_no}{sup_tag}",
                            f"{qty_rec:,.0f} pcs booked in SAP",
                            f"{eff_qty:,.0f} pcs effective (-{delta:,.0f} phantom)",
                            quote,
                            float(doc.get("confidence") or 0.95),
                        )
                    )

    # 4. Imminent supplier downtime notices (next 7 days)
    downtime_by_supplier: dict[str, list[dict[str, Any]]] = defaultdict(list)
    window_end = ctx.as_of_date + timedelta(days=7)
    for doc in ctx.extracted_docs:
        if (doc.get("doc_type") or "").strip().lower() != "notice":
            continue
        ej = _loads_json(doc.get("extracted_json"), {})
        if not isinstance(ej, dict):
            continue
        kind = str(_pick(ej, "notice_kind", "kind", "category", default="")).strip().lower()
        if kind != "downtime":
            continue
        start_d = _parse_date(_pick(ej, "start_datetime", "start_date", "downtime_start", "effective_date") or doc.get("effective_date"))
        end_d = _parse_date(_pick(ej, "end_datetime", "end_date", "downtime_end") or doc.get("expiry_date")) or start_d
        if not start_d:
            continue
        if start_d <= window_end and (end_d is None or end_d >= ctx.as_of_date):
            sid = doc.get("supplier_id") or _pick(ej, "supplier_id")
            if sid:
                downtime_by_supplier[str(sid)].append({"doc": doc, "ej": ej, "start": start_d, "end": end_d})

    # Preload shipments & open POs per material for options/evidence
    shipments = [dict(r) for r in db.conn.execute("SELECT * FROM shipments").fetchall()]
    open_pos = [
        dict(r) for r in db.conn.execute(
            "SELECT * FROM purchase_orders WHERE LOWER(status) IN ('open', 'awaiting_approval')"
        ).fetchall()
    ]

    # 5. Evaluate every active BOM component
    for mat in sorted(daily_use):
        if _is_supplier_fitted_subcomponent(ctx, mat):
            continue
        du = daily_use[mat]
        if du <= 0:
            continue

        erp_qty = erp_stock.get(mat, 0.0)
        ss = safety_stock.get(mat, 0.0)
        adj = adjustments.get(mat, 0.0)
        true_qty = max(0.0, erp_qty - adj)
        cov_erp = erp_qty / du
        cov_true = true_qty / du

        mat_suppliers = [sc for sc in ctx.supplier_components if sc.get("component_id") == mat]
        primary_sid = _primary_supplier_for_material(ctx, mat)
        sup_downtimes: list[dict[str, Any]] = []
        for sc in mat_suppliers:
            sup_downtimes.extend(downtime_by_supplier.get(sc["supplier_id"], []))

        trigger = (
            cov_true < 7.0
            or (ss > 0 and true_qty < ss)
            or (adj > 1.0 and cov_true < 25.0)
            or (bool(sup_downtimes) and cov_true < 10.0)
        )
        if not trigger:
            continue

        comp = ctx.components.get(mat, {})
        comp_desc = comp.get("description") or mat
        lines_str = ", ".join(sorted(lines_by_mat.get(mat, set()))) or "Assembly"
        daily_line_eur = daily_output_eur_by_mat.get(mat, 0.0)
        unit_eur = _component_unit_price_eur(ctx, mat, primary_sid)
        missing_val_eur = adj * unit_eur

        if cov_true < 7.0 or (sup_downtimes and cov_true < 10.0):
            impact_eur = round(max(daily_line_eur, missing_val_eur), 2)
            severity = "critical"
        else:
            deficit_days = max(0.5, (ss - true_qty) / du) if ss > true_qty else 1.0
            impact_eur = round(max(missing_val_eur, deficit_days * daily_line_eur * 0.25), 2)
            severity = "critical" if (adj > 0 and cov_true <= 10.5) else "high"

        impact_label = f"Lines {lines_str} / {cov_true:.1f}d cover"
        if adj > 0:
            impact_label += f" (ERP {cov_erp:.1f}d)"

        owner_name, owner_email = owners.resolve_for_supplier(primary_sid, prefer_buyer=False, escalate_on_vacancy=True)
        sup_name = ctx.suppliers.get(primary_sid or "", {}).get("name") or (primary_sid or "Supplier")
        _, sup_email = owners.supplier_email(primary_sid)
        contract = ctx.contracts.get(primary_sid or "", {})

        # Build evidence list
        evidence: list[dict[str, Any]] = [
            _make_evidence(
                stock_source_by_mat.get(mat) or "stock_snapshot",
                f"material_id={mat}",
                f"Stock vs. BOM demand ({du:,.0f}/day)",
                f"{erp_qty:,.0f} pcs ({cov_erp:.1f}d) vs safety {ss:,.0f}",
                f"True usable {true_qty:,.0f} pcs ({cov_true:.1f}d)",
                f"Weekly BOM demand {du * 5:,.0f} pcs across lines {lines_str}; safety stock {ss:,.0f} pcs.",
                1.0,
            )
        ]
        evidence.extend(adj_evidence.get(mat, []))

        for dt_item in sup_downtimes:
            d_doc = dt_item["doc"]
            d_ej = dt_item["ej"]
            loc, quote = _extract_quote(d_doc.get("verbatim_quotes_json"), ("shutdown", "downtime", "stop", "cut", "przestoj"))
            evidence.append(
                _make_evidence(
                    d_doc["source_file"],
                    loc,
                    "Imminent supplier production downtime",
                    f"Open POs relying on {sup_name}",
                    f"{dt_item['start']} to {dt_item['end']} (cutoff {_pick(d_ej, 'cutoff_time', 'cutoff_date', default='see notice')})",
                    quote,
                    float(d_doc.get("confidence") or 0.95),
                )
            )

        mat_shipments = [s for s in shipments if mat in (s.get("material_ids") or "")]
        for sh in mat_shipments[:2]:
            evidence.append(
                _make_evidence(
                    sh["source_file"],
                    f"row {sh['source_row']} ({sh['shipment_id']})",
                    f"Inbound shipment {sh['shipment_id']}",
                    f"{(sh.get('mode') or '').upper()} ETA {sh.get('eta')}",
                    f"Status: {sh.get('status')}",
                    sh.get("note") or f"PO {sh.get('po_numbers')} ({sh.get('origin')} -> {sh.get('destination')})",
                    1.0,
                )
            )
        ship_modes = tuple(str(s.get("mode") or "") for s in mat_shipments)
        evidence.extend(
            _match_market_news(
                ctx,
                primary_sid,
                mat,
                extra_keywords=ship_modes + ("shipping", "port") if any((s.get("mode") or "").lower() == "sea" for s in mat_shipments) else (),
                limit=1,
            )
        )

        # Build ranked options dynamically
        options: list[dict[str, Any]] = []
        raw_rush_clause = (contract.get("rush_order_clause") or "").strip()
        rush_applies = bool(raw_rush_clause) and _rush_clause_applies_to_material(raw_rush_clause, comp_desc)
        rush_clause = raw_rush_clause if rush_applies else ""
        if rush_clause:
            options.append(
                {
                    "id": "rush_contract_clause",
                    "label": f"Invoke contract rush-order clause with {sup_name}",
                    "cost_or_impact": rush_clause[:120],
                    "trade_off": "Fastest recovery before planned shutdown; incurs contractual rush surcharge.",
                    "recommended": True,
                }
            )
        arrived_sh = [s for s in mat_shipments if (s.get("status") or "").lower() == "arrived_port"]
        if arrived_sh:
            sh0 = arrived_sh[0]
            options.append(
                {
                    "id": "expedite_port_pickup",
                    "label": f"Dispatch immediate port pickup for {sh0['shipment_id']} ({sh0.get('reference') or 'container'})",
                    "cost_or_impact": "Avoids demurrage + restores buffer within 24h",
                    "trade_off": "Requires immediate terminal slot & customs release.",
                    "recommended": not bool(rush_clause),
                }
            )
        if adj > 0 and adj_evidence.get(mat):
            options.append(
                {
                    "id": "quarantine_and_retest",
                    "label": "Quarantine compromised lot & trigger 100% inspection / supplier air replacement",
                    "cost_or_impact": f"Protects lines from {adj:,.0f} pcs defective/phantom stock",
                    "trade_off": "Requires Quality + Category/Procurement sign-off and air-freight expedite.",
                    "recommended": not bool(rush_clause) and not bool(arrived_sh),
                }
            )
        alt_sups = [sc for sc in mat_suppliers if sc["supplier_id"] != primary_sid]
        for alt in alt_sups[:1]:
            alt_name = ctx.suppliers.get(alt["supplier_id"], {}).get("name") or alt["supplier_id"]
            alt_eur = _to_eur(_as_float(alt.get("unit_price"), 0.0) or 0.0, alt.get("currency"), ctx.fx_to_eur)
            options.append(
                {
                    "id": f"alternate_{alt['supplier_id']}",
                    "label": f"Split emergency allocation to secondary supplier {alt_name}",
                    "cost_or_impact": f"€{alt_eur:.2f}/pc, lead time {alt.get('lead_time_days') or '?'}d",
                    "trade_off": "Higher unit cost / lead time unless air-shipped.",
                    "recommended": len(options) == 0,
                }
            )
        if sup_downtimes and not rush_clause:
            dt0 = sup_downtimes[0]
            resume_d = dt0["end"] or dt0["start"]
            options.append(
                {
                    "id": "post_shutdown_priority_slot",
                    "label": f"Lock immediate post-shutdown production slot ({resume_d}) & pull forward nearest open PO from {sup_name}",
                    "cost_or_impact": f"Secures replenishment after downtime (€{daily_line_eur:,.0f}/day line exposure)",
                    "trade_off": (
                        f"Contract rush clause excludes {comp_desc}; monitor buffer until post-shutdown arrival."
                        if raw_rush_clause
                        else "Requires supplier line allocation confirmation."
                    ),
                    "recommended": len(options) == 0,
                }
            )
        if len(options) < 2:
            options.append(
                {
                    "id": "air_expedite_open_po",
                    "label": f"Air-expedite nearest open PO from {sup_name}",
                    "cost_or_impact": "Prevents assembly line stoppage (€{:,.0f}/day exposure)".format(daily_line_eur),
                    "trade_off": "Unplanned air freight spend (requires Category Lead / CPO approval).",
                    "recommended": len(options) == 0,
                }
            )

        mat_open_pos = [p for p in open_pos if p.get("material_id") == mat]
        po_ref = mat_open_pos[0]["po_number"] if mat_open_pos else ""
        rec_action = options[0]["label"]

        summary_parts = [
            f"{comp_desc} ({mat}) has {cov_true:.1f} days of true cover ({true_qty:,.0f} pcs usable vs {du:,.0f}/day demand, safety stock {ss:,.0f})."
        ]
        if adj > 0:
            summary_parts.append(f"SAP overstates stock by {adj:,.0f} pcs ({cov_erp:.1f}d ERP cover).")
            other_sids = [s for s in sorted(adj_suppliers.get(mat, set())) if s != (primary_sid or "")]
            if other_sids:
                other_labels = ", ".join(
                    f"{ctx.suppliers.get(s, {}).get('name') or s} ({s})" for s in other_sids
                )
                summary_parts.append(
                    f"Note: stock discrepancy originates from secondary supplier {other_labels}; "
                    f"contact primary supplier {sup_name} ({primary_sid}) for expedite replenishment only "
                    f"(do not attribute the defect to {primary_sid})."
                )
        if sup_downtimes:
            dt0 = sup_downtimes[0]
            summary_parts.append(f"Primary supplier {sup_name} has scheduled downtime {dt0['start']} to {dt0['end']}.")
        if arrived_sh:
            summary_parts.append(f"Shipment {arrived_sh[0]['shipment_id']} is already at port awaiting pickup.")

        draft_subj = f"URGENT: {mat} ({comp_desc}) Supply Continuity & Expedite Request"
        if po_ref:
            draft_subj += f" — PO {po_ref}"
        draft_body = (
            f"Dear {owners.supplier_email(primary_sid)[0]},\n\n"
            f"Our production plan requires {du:,.0f} pcs/day of {mat} ({comp_desc}) on assembly lines {lines_str}, "
            f"leaving {cov_true:.1f} days of usable inventory ({true_qty:,.0f} pcs vs. {ss:,.0f} safety stock).\n\n"
            f"Please confirm within 4 hours:\n"
            f"1. Exact shipment readiness and dispatch schedule for open PO(s) {', '.join(p['po_number'] for p in mat_open_pos[:3]) or 'pending'}.\n"
            + (f"2. Availability under contractual rush clause ({rush_clause}).\n\n" if rush_clause else "2. Expedited / air-freight pull-forward options to protect line continuity.\n\n")
            + "Best regards,\nProcurement Operations"
        )

        cases.append(
            {
                "case_id": f"line_stop:{mat}",
                "case_type": "line_stop_risk",
                "severity": severity,
                "title": f"Line-Stop Risk: {mat} ({comp_desc}) at {cov_true:.1f}d true cover",
                "summary": " ".join(summary_parts),
                "supplier_id": primary_sid,
                "material_id": mat,
                "po_number": po_ref or None,
                "impact_eur": impact_eur,
                "impact_label": impact_label,
                "days_of_cover_erp": round(cov_erp, 2),
                "days_of_cover_true": round(cov_true, 2),
                "owner_name": owner_name,
                "owner_email": owner_email,
                "recommended_action": rec_action,
                "options_json": json.dumps(options, ensure_ascii=False),
                "evidence_json": json.dumps(evidence, ensure_ascii=False),
                "autonomy_policy_key": "rush_order",
                "draft_to": sup_email or owner_email,
                "draft_subject": draft_subj,
                "draft_body": draft_body,
            }
        )

    # 6. Stale logistics tracker vs ERP arrived_port shipments
    po_value_by_no: dict[str, float] = defaultdict(float)
    for r in db.conn.execute("SELECT po_number, quantity, unit_price, currency FROM purchase_orders").fetchall():
        val = _to_eur(float(r["quantity"] or 0) * float(r["unit_price"] or 0), r["currency"], ctx.fx_to_eur)
        po_value_by_no[str(r["po_number"]).strip()] += val

    tracker_rows = {
        r["shipment_id"]: dict(r)
        for r in db.conn.execute("SELECT * FROM logistics_tracker").fetchall()
    }
    for sh in shipments:
        if (sh.get("status") or "").strip().lower() != "arrived_port":
            continue
        sid_ship = sh["shipment_id"]
        tr = tracker_rows.get(sid_ship)
        if not tr:
            continue
        tr_status = re.sub(r"[_\s]+", " ", (tr.get("status") or "").strip().lower())
        if "in transit" not in tr_status:
            continue

        po_list = [p.strip() for p in re.split(r"[|,\s]+", sh.get("po_numbers") or "") if p.strip()]
        mat_list = [m.strip() for m in re.split(r"[|,\s]+", sh.get("material_ids") or "") if m.strip()]
        mat0 = mat_list[0] if mat_list else None
        cargo_eur = round(sum(po_value_by_no.get(p, 0.0) for p in po_list), 2)

        cov_erp_val: float | None = None
        cov_true_val: float | None = None
        if mat0 and daily_use.get(mat0, 0) > 0:
            du0 = daily_use[mat0]
            cov_erp_val = round(erp_stock.get(mat0, 0.0) / du0, 2)
            cov_true_val = round(max(0.0, erp_stock.get(mat0, 0.0) - adjustments.get(mat0, 0.0)) / du0, 2)

        log_name, log_email = owners.find_by_role("logistics", "plant manager")
        sup_id = sh.get("supplier_id")
        sup_name = ctx.suppliers.get(sup_id or "", {}).get("name") or (sup_id or "")

        evidence = [
            _make_evidence(
                sh["source_file"],
                f"row {sh['source_row']} ({sid_ship})",
                "ERP Carrier Status",
                tr.get("status"),
                f"{sh.get('status')} ({sh.get('note') or sh.get('destination')})",
                sh.get("note") or f"ETA {sh.get('eta')}, updated {sh.get('updated_at')}",
                1.0,
            ),
            _make_evidence(
                tr["source_file"],
                f"row {tr['source_row']} ({sid_ship})",
                "Manual Logistics Tracker",
                sh.get("status"),
                f"{tr.get('status')} — {tr.get('comment') or ''}".strip(" —"),
                tr.get("comment") or f"Tracker still lists status '{tr.get('status')}'",
                1.0,
            ),
        ]
        evidence.extend(
            _match_market_news(
                ctx,
                sup_id,
                mat0,
                extra_keywords=("shipping", "port", str(sh.get("destination") or ""), str(sh.get("mode") or "")),
                limit=1,
            )
        )

        options = [
            {
                "id": "dispatch_drayage",
                "label": f"Dispatch immediate port pickup for container {sh.get('reference') or sid_ship} & sync tracker",
                "cost_or_impact": f"Releases €{cargo_eur:,.0f} cargo before port free-days expire",
                "trade_off": "Requires immediate dock slot reservation at receiving plant.",
                "recommended": True,
            },
            {
                "id": "confirm_customs_carrier",
                "label": f"Verify customs clearance & terminal release with carrier {sh.get('carrier_id')}",
                "cost_or_impact": "Eliminates demurrage/detention fees",
                "trade_off": "Adds 12-24h if customs docs pending.",
                "recommended": False,
            },
        ]

        cov_str = f"{cov_true_val:.1f}d cover · " if cov_true_val is not None else ""
        cases.append(
            {
                "case_id": f"tracker_stale:{sid_ship}",
                "case_type": "line_stop_risk",
                "severity": "critical" if (cov_true_val is not None and cov_true_val < 10.0) else "high",
                "title": f"Container at Port Unpicked: {sid_ship} ({mat0 or sup_name}) vs. stale tracker",
                "summary": (
                    f"Carrier/ERP shows shipment {sid_ship} ({sh.get('reference')}, {sup_name}, €{cargo_eur:,.0f}) "
                    f"is '{sh.get('status')}' ({sh.get('note') or sh.get('destination')}), while manual logistics tracker "
                    f"still marks it '{tr.get('status')}'."
                ),
                "supplier_id": sup_id,
                "material_id": mat0,
                "po_number": po_list[0] if po_list else None,
                "impact_eur": cargo_eur,
                "impact_label": f"{cov_str}Cargo €{cargo_eur:,.0f} at port",
                "days_of_cover_erp": cov_erp_val,
                "days_of_cover_true": cov_true_val,
                "owner_name": log_name,
                "owner_email": log_email,
                "recommended_action": options[0]["label"],
                "options_json": json.dumps(options, ensure_ascii=False),
                "evidence_json": json.dumps(evidence, ensure_ascii=False),
                "autonomy_policy_key": "rush_order",
                "draft_to": log_email,
                "draft_subject": f"ACTION REQUIRED: {sid_ship} ({sh.get('reference')}) Discharged at Port — Dispatch Pick-Up",
                "draft_body": (
                    f"Hi {log_name},\n\n"
                    f"ERP carrier telemetry confirms {sid_ship} (Container {sh.get('reference')}, {sup_name}, PO {', '.join(po_list)}, "
                    f"cargo value €{cargo_eur:,.0f}) arrived at port on {sh.get('eta')} ({sh.get('note')}), whereas the Excel tracker still shows '{tr.get('status')}'.\n\n"
                    f"Please dispatch terminal pick-up and confirm the receiving dock slot before free days convert to demurrage.\n\n"
                    f"Regards,\nTakt Supply Engine"
                ),
            }
        )

    # 7. Lead-Time Extension Shocks from Supplier Notices
    for doc in ctx.extracted_docs:
        if (doc.get("doc_type") or "").strip().lower() != "notice":
            continue
        ej = _loads_json(doc.get("extracted_json"), {})
        if not isinstance(ej, dict):
            continue
        n_kind = str(_pick(ej, "notice_kind", "kind", default="")).strip().lower()
        if n_kind in ("downtime", "price_list"):
            continue
        summary_txt = str(ej.get("summary") or "")
        quotes_txt = str(doc.get("verbatim_quotes_json") or "")
        hay = f"{summary_txt}\n{quotes_txt}"
        lt_m = re.search(
            r"lead\s*time.{0,80}?(?:from\s+(\d+)\s*days?\s*to\s+(\d+)\s*days?|(\d+)\s*days?\s+instead\s+of\s+(\d+))",
            hay,
            flags=re.IGNORECASE | re.DOTALL,
        )
        if not lt_m:
            continue
        if lt_m.group(1) and lt_m.group(2):
            old_lt, new_lt = int(lt_m.group(1)), int(lt_m.group(2))
        else:
            new_lt, old_lt = int(lt_m.group(3)), int(lt_m.group(4))
        if new_lt <= old_lt:
            continue

        sid = doc.get("supplier_id") or _pick(ej, "supplier_id")
        if not sid:
            continue
        sup_name = ctx.suppliers.get(sid, {}).get("name") or sid
        owner_name, owner_email = owners.resolve_for_supplier(sid, prefer_buyer=False, escalate_on_vacancy=True)
        sup_contact, sup_email = owners.supplier_email(sid)

        ct = ctx.contracts.get(sid, {})
        xref = _loads_json(ct.get("part_xref_json"), {})
        if not isinstance(xref, dict):
            xref = {}
        raw_affected = ej["affected_lines"] if isinstance(ej.get("affected_lines"), list) else []
        mapped_mats: list[str] = []
        for code in raw_affected:
            c_str = str(code).strip()
            if c_str in ctx.components:
                mapped_mats.append(c_str)
            elif c_str in xref and str(xref[c_str]) in ctx.components:
                mapped_mats.append(str(xref[c_str]))
        if not mapped_mats:
            for sc in ctx.supplier_components:
                if sc.get("supplier_id") == sid and sc.get("component_id") in daily_use:
                    mapped_mats.append(str(sc["component_id"]))
                    break

        mat0 = mapped_mats[0] if mapped_mats else None
        du0 = daily_use.get(mat0 or "", 0.0)
        unit_eur = _component_unit_price_eur(ctx, mat0, sid)
        delta_days = new_lt - old_lt
        impact_eur = round(
            max(delta_days * du0 * unit_eur, daily_output_eur_by_mat.get(mat0 or "", 0.0) * 0.25),
            2,
        )
        eff_d = _parse_date(_pick(ej, "effective_date") or doc.get("effective_date"))
        eff_str = eff_d.isoformat() if eff_d else "upcoming orders"
        loc, quote = _extract_quote(doc.get("verbatim_quotes_json"), ("lead time", "days", "instead"))

        evidence = [
            _make_evidence(
                doc["source_file"],
                loc,
                f"Lead-time extension notice ({old_lt}d -> {new_lt}d)",
                f"ERP planning lead time: {old_lt}d",
                f"New lead time: {new_lt}d effective {eff_str} (+{delta_days}d)",
                quote or summary_txt[:300],
                float(doc.get("confidence") or 0.95),
            )
        ]
        if mat0 and mat0 in erp_stock:
            cov_t = max(0.0, erp_stock.get(mat0, 0.0) - adjustments.get(mat0, 0.0)) / du0 if du0 > 0 else 0.0
            evidence.append(
                _make_evidence(
                    stock_source_by_mat.get(mat0) or "stock_snapshot",
                    f"material_id={mat0}",
                    f"Current cover vs. +{delta_days}d lead-time expansion",
                    f"{cov_t:.1f}d cover ({erp_stock.get(mat0, 0.0):,.0f} pcs)",
                    f"Need +{delta_days * du0:,.0f} pcs pipeline buffer",
                    f"Daily BOM demand {du0:,.0f} pcs/day; safety stock {safety_stock.get(mat0, 0.0):,.0f} pcs.",
                    1.0,
                )
            )
        evidence.extend(_match_market_news(ctx, sid, mat0, limit=1))

        options = [
            {
                "id": "pull_forward_pre_effective_orders",
                "label": f"Pull forward Q1 POs for {mat0 or sup_name} before {eff_str} & secure pre-holiday buffer allocation",
                "cost_or_impact": f"Locks {old_lt}d lead time & protects {delta_days}d supply gap (€{impact_eur:,.0f})",
                "trade_off": "Increases near-term working capital and requires supplier capacity confirmation.",
                "recommended": True,
            },
            {
                "id": "update_erp_mrp_lead_time",
                "label": f"Update SAP MRP planned delivery time ({old_lt}d -> {new_lt}d) and raise safety stock",
                "cost_or_impact": "Prevents MRP from releasing late POs after effective date",
                "trade_off": "Does not cover orders already near cutoff unless pulled forward.",
                "recommended": False,
            },
        ]

        cases.append(
            {
                "case_id": f"lead_time_shock:{sid}",
                "case_type": "line_stop_risk",
                "severity": "high",
                "title": f"Lead-Time Extension Shock: {sup_name} ({mat0 or 'component'} {old_lt}d -> {new_lt}d)",
                "summary": (
                    f"{sup_name} issued {doc['source_file']} extending lead time from {old_lt} days to {new_lt} days "
                    f"(+{delta_days}d) effective {eff_str}. {summary_txt}"
                ).strip(),
                "supplier_id": sid,
                "material_id": mat0,
                "po_number": None,
                "impact_eur": impact_eur,
                "impact_label": f"+{delta_days}d lead time ({old_lt}d -> {new_lt}d) from {eff_str}",
                "days_of_cover_erp": round(erp_stock.get(mat0, 0.0) / du0, 2) if (mat0 and du0 > 0) else None,
                "days_of_cover_true": round(max(0.0, erp_stock.get(mat0, 0.0) - adjustments.get(mat0, 0.0)) / du0, 2) if (mat0 and du0 > 0) else None,
                "owner_name": owner_name,
                "owner_email": owner_email,
                "recommended_action": options[0]["label"],
                "options_json": json.dumps(options, ensure_ascii=False),
                "evidence_json": json.dumps(evidence, ensure_ascii=False),
                "autonomy_policy_key": "rush_order",
                "draft_to": sup_email or owner_email,
                "draft_subject": f"Supply Buffer & Q1 Allocation Review: {mat0 or sup_name} Lead-Time Increase ({old_lt}d -> {new_lt}d)",
                "draft_body": (
                    f"Dear {sup_contact},\n\n"
                    f"Regarding your notice ({doc['source_file']}) extending lead time for {mat0 or ', '.join(raw_affected)} "
                    f"from {old_lt} to {new_lt} days effective {eff_str}, please confirm that all existing open POs retain their promised dates "
                    f"and advise available pre-holiday buffer capacity for Q1 orders.\n\n"
                    f"Best regards,\nProcurement Operations"
                ),
            }
        )

    return cases


# ---------------------------------------------------------------------------
# Detector 2: execution_gap
# ---------------------------------------------------------------------------


def incoterm_clashes(db: TaktDB) -> dict[str, list[dict[str, Any]]]:
    """Use the same supplier/order/line scope for case values and outgoing schedules."""
    orders: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    for row in db.conn.execute(
        """SELECT * FROM purchase_orders WHERE lower(coalesce(status,''))!='cancelled'
           ORDER BY po_number,po_line"""
    ):
        orders[row["supplier_id"], row["po_number"]].append(dict(row))
    groups: dict[str, list[dict[str, Any]]] = defaultdict(list)
    seen: set[tuple[str, str]] = set()
    for doc in db.conn.execute(
        """SELECT * FROM extracted_documents WHERE lower(trim(doc_type))='order_confirmation'
           ORDER BY updated_at DESC,source_file"""
    ):
        data = _loads_json(doc["extracted_json"], {})
        if not isinstance(data, dict):
            continue
        term = str(_pick(data, "incoterm", "incoterms", "delivery_terms") or "").strip()
        po = str(doc["po_number"] or data.get("po_number") or "").strip()
        sid = doc["supplier_id"]
        if not sid or not po or not _incoterm_code(term) or (sid, po) in seen:
            continue
        seen.add((sid, po))
        lines = [line for line in orders.get((sid, po), [])
                 if _incoterm_code(line["incoterm"]) and _incoterm_code(line["incoterm"]) != _incoterm_code(term)]
        if lines:
            groups[sid].append({"doc": dict(doc), "po_no": po, "po_lines": lines,
                                "po_inco": lines[0]["incoterm"], "oa_inco": term})
    return groups


def _detect_execution_gap(
    db: TaktDB,
    ctx: _ContextData,
    owners: _OwnerResolver,
) -> list[dict[str, Any]]:
    cases: list[dict[str, Any]] = []

    oa_docs = [
        d for d in ctx.extracted_docs
        if (d.get("doc_type") or "").strip().lower() == "order_confirmation"
    ]
    oa_by_po: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for d in oa_docs:
        ej = _loads_json(d.get("extracted_json"), {})
        po_no = str(_pick(d, "po_number") or (ej.get("po_number") if isinstance(ej, dict) else "") or "").strip()
        if po_no:
            oa_by_po[po_no].append(d)

    oa_filenames = [
        f["path"] for f in ctx.synced_files
        if "order_confirmation" in (f.get("path") or "").lower()
        or "order_confirmation" in (f.get("file_role") or "").lower()
    ]

    def _has_oa_for_po(po_no: str) -> bool:
        if po_no in oa_by_po:
            return True
        return any(po_no in path for path in oa_filenames)

    open_rows = [
        dict(r) for r in db.conn.execute(
            "SELECT * FROM purchase_orders WHERE LOWER(status) = 'open'"
        ).fetchall()
    ]

    # Group open PO lines by po_number
    open_by_po: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for r in open_rows:
        open_by_po[r["po_number"]].append(r)

    # 1. Missing Order Confirmations
    for po_no, lines in sorted(open_by_po.items()):
        if _has_oa_for_po(po_no):
            continue
        sid = lines[0].get("supplier_id")
        contract = ctx.contracts.get(sid or "", {})
        ack_days = int(contract.get("ack_days") or 3)
        order_d = _parse_date(lines[0].get("order_date"))
        if not order_d or (ctx.as_of_date - order_d).days <= ack_days:
            continue

        days_waiting = (ctx.as_of_date - order_d).days
        req_dates = [requested for line in lines if (requested := _parse_date(line.get("requested_date")))]
        nearest_req = min(req_dates) if req_dates else None
        total_eur = round(
            sum(_to_eur(float(line["quantity"] or 0) * float(line["unit_price"] or 0), line.get("currency"), ctx.fx_to_eur) for line in lines),
            2,
        )
        mats = ", ".join(sorted({str(line["material_id"]) for line in lines if line.get("material_id")}))
        mat0 = lines[0].get("material_id")
        sup_name = ctx.suppliers.get(sid or "", {}).get("name") or (sid or "")
        sup_contact, sup_email = owners.supplier_email(sid)
        owner_name, owner_email = owners.resolve_for_po(sid, lines[0].get("buyer"))

        is_urgent = bool(nearest_req and (nearest_req - ctx.as_of_date).days <= 14) or total_eur >= 50000
        policy_key = "key_account_chase" if total_eur >= 50000 or is_urgent else "routine_oa_chase"
        severity = "critical" if (nearest_req and (nearest_req - ctx.as_of_date).days <= 5) else ("high" if is_urgent else "medium")

        evidence = [
            _make_evidence(
                lines[0]["source_file"],
                f"PO {po_no} ({len(lines)} line(s), row {lines[0]['source_row']})",
                f"Unconfirmed open PO ordered {order_d}",
                f"Ordered {order_d}, due {nearest_req or 'TBD'} ({days_waiting}d without OA)",
                f"No OA file found (contract ack SLA: {ack_days}d)",
                f"PO {po_no} for {mats}: value €{total_eur:,.0f}, requested delivery {nearest_req or 'TBD'}.",
                1.0,
            )
        ]
        if contract.get("source_file"):
            loc, quote = _extract_quote(contract.get("verbatim_clauses_json"), ("confirm", "ack", "order", "days"))
            evidence.append(
                _make_evidence(
                    contract["source_file"],
                    loc,
                    f"Contract acknowledgement SLA ({contract.get('contract_no') or 'LTA'})",
                    f"{days_waiting}d elapsed",
                    f"Max {ack_days} days to acknowledge",
                    quote,
                    1.0,
                )
            )

        options = [
            {
                "id": "send_oa_chase",
                "label": f"Send formal OA & confirmed ETD chase to {sup_name}",
                "cost_or_impact": f"Secures €{total_eur:,.0f} PO {po_no} schedule certainty",
                "trade_off": "Automated supplier outreach; escalate if no reply in 24h.",
                "recommended": True,
            },
            {
                "id": "escalate_key_account",
                "label": "Escalate to Category Lead + supplier account manager for priority slot",
                "cost_or_impact": "Higher response urgency for tight delivery dates",
                "trade_off": "Requires internal buyer/category lead time.",
                "recommended": False,
            },
        ]

        cases.append(
            {
                "case_id": f"missing_oa:{sid}:{po_no}",
                "case_type": "execution_gap",
                "severity": severity,
                "title": f"Missing Order Confirmation: PO {po_no} ({sup_name}, {days_waiting}d open)",
                "summary": (
                    f"Open PO {po_no} ({mats}, €{total_eur:,.0f}) ordered {order_d} has no Order Confirmation "
                    f"after {days_waiting} days (SLA {ack_days}d). Requested delivery: {nearest_req or 'TBD'}."
                ),
                "supplier_id": sid,
                "material_id": mat0,
                "po_number": po_no,
                "impact_eur": total_eur,
                "impact_label": f"PO €{total_eur:,.0f} · {days_waiting}d unconfirmed",
                "days_of_cover_erp": None,
                "days_of_cover_true": None,
                "owner_name": owner_name,
                "owner_email": owner_email,
                "recommended_action": options[0]["label"],
                "options_json": json.dumps(options, ensure_ascii=False),
                "evidence_json": json.dumps(evidence, ensure_ascii=False),
                "autonomy_policy_key": policy_key,
                "draft_to": sup_email or owner_email,
                "draft_subject": f"Order Confirmation Required: PO {po_no} ({mats})",
                "draft_body": (
                    f"Dear {sup_contact},\n\n"
                    f"We have not yet received your written Order Confirmation for PO {po_no} (ordered {order_d}, "
                    f"materials: {mats}, requested delivery {nearest_req or 'per PO'}).\n\n"
                    f"Please reply with your signed Order Confirmation, confirmed ex-works/ETD date, and Incoterms within 24 hours.\n\n"
                    f"Best regards,\nProcurement Operations"
                ),
            }
        )

    # 2. PO vs. OA Incoterm / Terms Clash (grouped by supplier)
    for sid, items in sorted(incoterm_clashes(db).items()):
        sup_name = ctx.suppliers.get(sid, {}).get("name") or sid
        contract = ctx.contracts.get(sid, {})
        c_inco = (contract.get("incoterm") or "").strip()
        owner_name, owner_email = owners.resolve_for_supplier(sid, prefer_buyer=False, escalate_on_vacancy=True)
        sup_contact, sup_email = owners.supplier_email(sid)

        total_eur = round(
            sum(
                _to_eur(float(line["quantity"] or 0) * float(line["unit_price"] or 0), line.get("currency"), ctx.fx_to_eur)
                for it in items for line in it["po_lines"]
            ),
            2,
        )
        po_list_str = ", ".join(sorted({it["po_no"] for it in items})[:5])
        sample = items[0]
        loc, quote = _extract_quote(sample["doc"].get("verbatim_quotes_json"), ("exw", "ddp", "incoterm", "freight", "reject", "bill"))

        evidence = [
            _make_evidence(
                sample["doc"]["source_file"],
                loc,
                f"OA Incoterm rejection on {len(items)} PO(s)",
                f"SAP PO Incoterm: {sample['po_inco']}",
                f"Supplier OA Incoterm: {sample['oa_inco']}",
                quote or f"OA states {sample['oa_inco']} while SAP PO specifies {sample['po_inco']}.",
                float(sample["doc"].get("confidence") or 0.95),
            )
        ]
        if contract.get("source_file"):
            c_loc, c_quote = _extract_quote(contract.get("verbatim_clauses_json"), ("incoterm", "exw", "ddp", "fob", "delivery"))
            if not re.search(r"\b(?:incoterms?|exw|ddp|fob|delivery)\b", c_quote or "", re.I):
                text = verified_text(db, sid, contract["source_file"], "contract")
                clause = re.search(r"\b(\d+\.\d+) Delivery\. [^.]{1,150}\. [^.]{1,150}\.", text)
                c_loc, c_quote = (clause[1], clause[0]) if clause else ("Incoterm", "")
            evidence.append(
                _make_evidence(
                    contract["source_file"],
                    c_loc,
                    f"Master Contract Incoterm ({contract.get('contract_no') or ''})",
                    sample["po_inco"],
                    c_inco or sample["oa_inco"],
                    c_quote,
                    1.0,
                )
            )

        options = [
            {
                "id": "align_erp_and_finance",
                "label": f"Align SAP vendor master / PO Incoterms to contract ({c_inco or sample['oa_inco']}) & audit Finance freight bills",
                "cost_or_impact": f"Eliminates silent freight/duty variance across €{total_eur:,.0f} of POs",
                "trade_off": "Requires SAP vendor master update + Finance freight reconciliation.",
                "recommended": True,
            },
            {
                "id": "negotiate_ddp_addendum",
                "label": f"Negotiate DDP landed-cost amendment with {sup_name}",
                "cost_or_impact": "Shifts transit risk back to supplier",
                "trade_off": "Supplier will likely quote higher unit prices to absorb freight/duties.",
                "recommended": False,
            },
        ]

        cases.append(
            {
                "case_id": f"incoterm_clash:{sid}",
                "case_type": "execution_gap",
                "severity": "high",
                "title": f"Incoterm Clash ({sup_name}): SAP {sample['po_inco']} vs. OA {sample['oa_inco']}",
                "summary": (
                    f"{len(items)} PO(s) for {sup_name} ({po_list_str}, €{total_eur:,.0f}) carry '{sample['po_inco']}' in SAP, "
                    f"but supplier OAs enforce '{sample['oa_inco']}' (Contract: '{c_inco or 'see agreement'}') and bill freight/duties separately."
                ),
                "supplier_id": sid,
                "material_id": sample["po_lines"][0].get("material_id"),
                "po_number": sample["po_no"],
                "impact_eur": total_eur,
                "impact_label": f"€{total_eur:,.0f} POs · {sample['po_inco']} vs {sample['oa_inco']}",
                "days_of_cover_erp": None,
                "days_of_cover_true": None,
                "owner_name": owner_name,
                "owner_email": owner_email,
                "recommended_action": options[0]["label"],
                "options_json": json.dumps(options, ensure_ascii=False),
                "evidence_json": json.dumps(evidence, ensure_ascii=False),
                "autonomy_policy_key": "key_account_chase",
                "draft_to": owner_email or sup_email,
                "draft_subject": f"Incoterm Mismatch Resolution: {sup_name} ({sample['po_inco']} in SAP vs {sample['oa_inco']} in Contract/OA)",
                "draft_body": (
                    f"Hi {owner_name},\n\n"
                    f"Automated PO-to-OA reconciliation flagged {len(items)} PO(s) for {sup_name} ({po_list_str}, €{total_eur:,.0f}) "
                    f"where SAP shows '{sample['po_inco']}' while the supplier Order Confirmation and contract ({contract.get('contract_no') or 'Agreement'}) "
                    f"specify '{c_inco or sample['oa_inco']}' (\" {quote[:200]} \").\n\n"
                    f"Please confirm alignment of SAP vendor master Incoterms with Finance so landed cost and freight invoices match.\n\n"
                    f"Regards,\nTakt Supply Engine"
                ),
            }
        )

    # 3. Open PO Delivery Slips ((promised_date - requested_date) >= 7 days)
    slips_by_sup: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for r in open_rows:
        req_d = _parse_date(r.get("requested_date"))
        prom_d = _parse_date(r.get("promised_date"))
        if req_d and prom_d:
            slip = (prom_d - req_d).days
            if slip >= 7:
                sid = r.get("supplier_id")
                if sid:
                    slips_by_sup[sid].append({**r, "slip_days": slip})

    for sid, slipped in sorted(slips_by_sup.items()):
        slipped.sort(key=lambda x: x["slip_days"], reverse=True)
        sup_name = ctx.suppliers.get(sid, {}).get("name") or sid
        owner_name, owner_email = owners.resolve_for_supplier(sid, prefer_buyer=True, escalate_on_vacancy=False)
        sup_contact, sup_email = owners.supplier_email(sid)
        total_eur = round(
            sum(_to_eur(float(line["quantity"] or 0) * float(line["unit_price"] or 0), line.get("currency"), ctx.fx_to_eur) for line in slipped),
            2,
        )
        max_slip = max(line["slip_days"] for line in slipped)
        po_nums = ", ".join(sorted({line["po_number"] for line in slipped})[:5])
        evidence = [
            _make_evidence(
                line["source_file"],
                f"PO {line['po_number']} line {line['po_line']} (row {line['source_row']})",
                f"Delivery slip +{line['slip_days']}d on {line.get('material_id')}",
                f"Requested {line['requested_date']}",
                f"Promised {line['promised_date']} (+{line['slip_days']}d)",
                f"Qty {float(line['quantity'] or 0):,.0f} pcs; buyer {line.get('buyer') or 'N/A'}",
                1.0,
            )
            for line in slipped[:4]
        ]
        options = [
            {
                "id": "pull_in_schedule",
                "label": f"Demand recovery schedule from {sup_name} & partial air/split shipment on critical lines",
                "cost_or_impact": f"Recovers up to {max_slip}d slip across €{total_eur:,.0f} open orders",
                "trade_off": "May require split-lot freight or overtime coordination.",
                "recommended": True,
            },
            {
                "id": "enforce_ld_notice",
                "label": "Place supplier on formal delay notice preserving contractual LD rights",
                "cost_or_impact": "Protects penalty claim eligibility if actual delivery slips",
                "trade_off": "Commercial escalation; does not shorten transit by itself.",
                "recommended": False,
            },
        ]
        cases.append(
            {
                "case_id": f"delivery_slip:{sid}",
                "case_type": "execution_gap",
                "severity": "high" if max_slip >= 14 else "medium",
                "title": f"Open PO Schedule Slip: {sup_name} ({len(slipped)} lines, max +{max_slip}d)",
                "summary": (
                    f"{len(slipped)} open PO line(s) with {sup_name} ({po_nums}, €{total_eur:,.0f}) have promised dates "
                    f"slipping 7–{max_slip} days past requested dates."
                ),
                "supplier_id": sid,
                "material_id": slipped[0].get("material_id"),
                "po_number": slipped[0].get("po_number"),
                "impact_eur": total_eur,
                "impact_label": f"{len(slipped)} slipped lines · max +{max_slip}d",
                "days_of_cover_erp": None,
                "days_of_cover_true": None,
                "owner_name": owner_name,
                "owner_email": owner_email,
                "recommended_action": options[0]["label"],
                "options_json": json.dumps(options, ensure_ascii=False),
                "evidence_json": json.dumps(evidence, ensure_ascii=False),
                "autonomy_policy_key": "key_account_chase" if total_eur >= 100000 else "routine_oa_chase",
                "draft_to": sup_email or owner_email,
                "draft_subject": f"Schedule Recovery Request: Open POs {po_nums} (+{max_slip}d Slip)",
                "draft_body": (
                    f"Dear {sup_contact},\n\n"
                    f"Our open order book shows {len(slipped)} PO line(s) ({po_nums}) promised up to {max_slip} days after our requested dates.\n"
                    f"Please provide a line-by-line recovery plan or partial dispatch proposal within 24 hours.\n\n"
                    f"Best regards,\nProcurement Operations"
                ),
            }
        )

    # 4. Overdue Contractual Notices (e.g., shutdown_notice_deadline passed without matching notice)
    for sid, ct in sorted(ctx.contracts.items()):
        raw_dl = ct.get("shutdown_notice_deadline")
        if not raw_dl:
            continue
        dl_date = _parse_annual_or_iso_date(raw_dl, ctx.as_of_date)
        if not dl_date or dl_date >= ctx.as_of_date:
            continue

        # Check if any non-price-list notice exists for this supplier
        has_notice = False
        for d in ctx.extracted_docs:
            if d.get("supplier_id") == sid and (d.get("doc_type") or "").lower() == "notice":
                ej = _loads_json(d.get("extracted_json"), {})
                kind = str(_pick(ej, "notice_kind", "kind", default="")).lower() if isinstance(ej, dict) else ""
                if kind != "price_list":
                    has_notice = True
                    break
        if not has_notice:
            for sf in ctx.synced_files:
                path_low = (sf.get("path") or "").lower()
                if sf.get("supplier_id") == sid and "/notices/" in path_low and "price" not in path_low:
                    has_notice = True
                    break
        if has_notice:
            continue

        sup_name = ctx.suppliers.get(sid, {}).get("name") or sid
        owner_name, owner_email = owners.resolve_for_supplier(sid, prefer_buyer=True, escalate_on_vacancy=False)
        sup_contact, sup_email = owners.supplier_email(sid)
        sup_open_eur = round(
            sum(
                _to_eur(float(line["quantity"] or 0) * float(line["unit_price"] or 0), line.get("currency"), ctx.fx_to_eur)
                for line in open_rows if line.get("supplier_id") == sid
            ),
            2,
        )
        days_overdue = (ctx.as_of_date - dl_date).days
        loc, quote = _extract_quote(ct.get("verbatim_clauses_json"), ("shutdown", "holiday", "notice", "cny", "nov"))
        evidence = [
            _make_evidence(
                ct.get("source_file") or "",
                loc,
                f"Contractual shutdown notice deadline ({ct.get('contract_no') or ''})",
                "0 shutdown notices received in portal",
                f"Due {dl_date} ({days_overdue}d overdue)",
                quote or f"Shutdown notice deadline {raw_dl} passed with no notice filed.",
                1.0,
            )
        ]
        options = [
            {
                "id": "chase_shutdown_schedule",
                "label": f"Send immediate contractual notice demand to {sup_name}",
                "cost_or_impact": f"Protects €{sup_open_eur:,.0f} open PO pipeline from unannounced plant closures",
                "trade_off": "Fast autonomous email chase.",
                "recommended": True,
            },
            {
                "id": "pull_forward_safety_buffer",
                "label": "Pre-build safety buffer ahead of seasonal holiday window",
                "cost_or_impact": "Absorbs unexpected shutdown extension",
                "trade_off": "Increases working capital until schedule confirmed.",
                "recommended": False,
            },
        ]
        cases.append(
            {
                "case_id": f"overdue_notice:{sid}",
                "case_type": "execution_gap",
                "severity": "high",
                "title": f"Overdue Holiday/Shutdown Notice: {sup_name} ({days_overdue}d past {dl_date})",
                "summary": (
                    f"{sup_name} contract ({ct.get('contract_no') or 'Agreement'}) requires an annual shutdown notice by {dl_date}, "
                    f"now {days_overdue} days overdue with €{sup_open_eur:,.0f} in open POs."
                ),
                "supplier_id": sid,
                "material_id": None,
                "po_number": None,
                "impact_eur": sup_open_eur,
                "impact_label": f"€{sup_open_eur:,.0f} open POs · {days_overdue}d overdue",
                "days_of_cover_erp": None,
                "days_of_cover_true": None,
                "owner_name": owner_name,
                "owner_email": owner_email,
                "recommended_action": options[0]["label"],
                "options_json": json.dumps(options, ensure_ascii=False),
                "evidence_json": json.dumps(evidence, ensure_ascii=False),
                "autonomy_policy_key": "routine_oa_chase",
                "draft_to": sup_email or owner_email,
                "draft_subject": f"Overdue Contractual Shutdown Schedule Notice ({ct.get('contract_no') or sup_name})",
                "draft_body": (
                    f"Dear {sup_contact},\n\n"
                    f"Per our supply agreement ({ct.get('contract_no') or ''}), your seasonal/holiday shutdown schedule notice was due on {dl_date} "
                    f"and has not yet been received.\n\n"
                    f"Please send your exact factory shutdown dates, last pre-holiday vessel/cut-off dates, and restart schedule immediately.\n\n"
                    f"Best regards,\nProcurement Operations"
                ),
            }
        )

    return cases


# ---------------------------------------------------------------------------
# Detector 3: commercial_leakage
# ---------------------------------------------------------------------------


def _cancelled_reversal_counts(
    db: TaktDB,
    sid: str,
) -> tuple[set[tuple[str, str]], dict[tuple[str, str, float], int]]:
    """Collect cancelled negative reversal PO lines (e.g. po_line +50 cancellations) for a supplier."""
    # Resolve each negative entry to at most one positive order line. A receipt
    # alongside a reversal is a reconciliation question, not proof of recovery.
    rev_rows = db.conn.execute(
        """SELECT r.po_number,r.po_line,p.po_line AS original
           FROM purchase_orders r JOIN purchase_orders p
             ON p.supplier_id=r.supplier_id AND p.po_number=r.po_number
            AND p.material_id=r.material_id AND p.quantity=-r.quantity
            AND p.currency=r.currency AND p.unit_price=r.unit_price
           WHERE r.supplier_id=? AND lower(r.status)='cancelled' AND r.quantity<0
             AND lower(p.status)!='cancelled'""", (sid,),
    ).fetchall()
    reversed_lines: set[tuple[str, str]] = set()
    candidates: dict[tuple[str, str], set[str]] = defaultdict(set)
    for rv in rev_rows:
        candidates[rv["po_number"], rv["po_line"]].add(rv["original"])
    for (po, cancel_line), lines in candidates.items():
        source = str(int(cancel_line) - 50) if cancel_line.isdigit() else ""
        if source in lines:
            reversed_lines.add((po, source))
        elif len(lines) == 1:
            reversed_lines.add((po, next(iter(lines))))
    return reversed_lines, {}


def _filter_reversed_po_lines(
    db: TaktDB,
    sid: str,
    rows: list[Any],
) -> list[Any]:
    """Filter out PO lines cancelled by negative reversal lines (e.g. po_line +50)."""
    if not rows:
        return []
    reversed_lines, triple_counts = _cancelled_reversal_counts(db, sid)
    if not reversed_lines and not triple_counts:
        return list(rows)
    kept: list[Any] = []
    for r in rows:
        po_no = str(r["po_number"] or "").strip()
        line_str = str(r["po_line"] or "").strip()
        mat = str(r["material_id"] or "").strip()
        qty_abs = round(abs(float(r["quantity"] or 0.0)), 2)
        triple = (po_no, mat, qty_abs)
        if (po_no, line_str) in reversed_lines:
            if triple_counts.get(triple, 0) > 0:
                triple_counts[triple] -= 1
            continue
        if triple_counts.get(triple, 0) > 0:
            triple_counts[triple] -= 1
            continue
        kept.append(r)
    return kept


def _compute_ld_for_supplier(
    db: TaktDB,
    ctx: _ContextData,
    sid: str,
    ct: dict[str, Any],
) -> dict[str, Any] | None:
    rate = _as_float(ct.get("ld_rate_per_week"), 0.0) or 0.0
    if rate <= 0:
        return None
    if rate > 0.25:
        rate /= 100.0
    cap = _as_float(ct.get("ld_cap"), 1.0) or 1.0
    if cap > 1.0:
        cap /= 100.0
    window_months = int(ct.get("ld_claim_window_months") or 12)
    cutoff_date = _subtract_months(ctx.as_of_date, window_months)

    reversed_lines, _ = _cancelled_reversal_counts(db, sid)
    exclusions: list[dict[str, Any]] = []

    rows = db.conn.execute(
        """
        SELECT * FROM purchase_orders
        WHERE supplier_id = ? AND LOWER(status) = 'delivered'
          AND actual_delivery_date IS NOT NULL AND promised_date IS NOT NULL
        """,
        (sid,),
    ).fetchall()

    late_lines: list[dict[str, Any]] = []
    total_native = 0.0
    total_eur = 0.0
    currency = ctx.suppliers.get(sid, {}).get("currency") or "EUR"

    for r in rows:
        po_no = str(r["po_number"] or "").strip()
        line_str = str(r["po_line"] or "").strip()
        prom_d = _parse_date(r["promised_date"])
        act_d = _parse_date(r["actual_delivery_date"])
        if not prom_d or not act_d or act_d <= prom_d or act_d < cutoff_date:
            continue
        if (po_no, line_str) in reversed_lines:
            exclusions.append(_make_evidence(
                r["source_file"], f"PO {po_no} line {line_str}", "Excluded pending reversal review",
                f"Delivered {act_d}", "Equal opposite cancellation", "Verify posting before settlement.", 1.0,
            ))
            continue
        confirmation = confirmation_date(db, r)
        if confirmation and confirmation[0] > prom_d:
            confirmed, path = confirmation
            exclusions.append(_make_evidence(
                path, f"PO {po_no} line {line_str}", "Supplier confirmation supersedes earlier ERP date",
                f"ERP {prom_d}; delivered {act_d}", f"Confirmed {confirmed}",
                "Excluded: on time against confirmation." if act_d <= confirmed else "Delay reduced using confirmation.",
                1.0,
            ))
            if act_d <= confirmed:
                continue
            prom_d = confirmed
        delay_days = (act_d - prom_d).days
        weeks = math.ceil(delay_days / 7.0)
        line_val = float(r["quantity"] or 0.0) * float(r["unit_price"] or 0.0)
        ld_pct = min(weeks * rate, cap)
        ld_native = line_val * ld_pct
        line_cur = r["currency"] or currency
        ld_eur = _to_eur(ld_native, line_cur, ctx.fx_to_eur)
        if ld_eur <= 0:
            continue
        currency = line_cur
        total_native += ld_native
        total_eur += ld_eur
        late_lines.append({**dict(r), "promised_date": prom_d.isoformat(), "delay_days": delay_days,
                           "weeks": weeks, "ld_native": ld_native, "ld_eur": ld_eur})

    if not late_lines or total_eur <= 0:
        return None
    late_lines.sort(key=lambda x: x["ld_eur"], reverse=True)
    return {
        "late_lines": late_lines,
        "exclusions": exclusions,
        "count": len(late_lines),
        "avg_delay": sum(x["delay_days"] for x in late_lines) / len(late_lines),
        "max_delay": max(x["delay_days"] for x in late_lines),
        "total_native": round(total_native, 2),
        "total_eur": round(total_eur, 2),
        "currency": currency,
        "rate": rate,
        "cap": cap,
        "window_months": window_months,
    }


def _detect_commercial_leakage(
    db: TaktDB,
    ctx: _ContextData,
    owners: _OwnerResolver,
    *,
    schedules: dict[str, list[dict[str, Any]]] | None = None,
) -> list[dict[str, Any]]:
    cases: list[dict[str, Any]] = []

    # Precompute LD claims per supplier so contract_cliff can reference LD leverage too
    ld_by_sup: dict[str, dict[str, Any]] = {}
    for sid, ct in ctx.contracts.items():
        ld_info = _compute_ld_for_supplier(db, ctx, sid, ct)
        if ld_info:
            ld_by_sup[sid] = ld_info

    # 1. Contract Expiry / Renewal Cliff
    cutoff_12m = _subtract_months(ctx.as_of_date, 12).isoformat()
    for sid, ct in sorted(ctx.contracts.items()):
        ren_d = _parse_date(ct.get("renewal_deadline"))
        exp_d = _parse_date(ct.get("expiry_date"))
        target_d = ren_d or exp_d
        if not target_d:
            continue
        days_left = (target_d - ctx.as_of_date).days
        if days_left > 30:
            continue

        sup_name = ctx.suppliers.get(sid, {}).get("name") or sid
        owner_name, owner_email = owners.resolve_for_supplier(sid, prefer_buyer=False, escalate_on_vacancy=True)
        sup_contact, sup_email = owners.supplier_email(sid)

        spend_rows = _filter_reversed_po_lines(
            db,
            sid,
            db.conn.execute(
                """
                SELECT * FROM purchase_orders
                WHERE supplier_id = ? AND LOWER(COALESCE(status, '')) != 'cancelled'
                  AND COALESCE(order_date, '') >= ?
                """,
                (sid, cutoff_12m),
            ).fetchall(),
        )
        annual_spend_eur = round(
            sum(_to_eur(float(r["quantity"] or 0) * float(r["unit_price"] or 0), r["currency"], ctx.fx_to_eur) for r in spend_rows),
            2,
        )
        ld_info = ld_by_sup.get(sid)
        ld_note = (
            f" Leverage: {_fmt_money(ld_info['total_native'], ld_info['currency'], ld_info['total_eur'])} in claimable LD across {ld_info['count']} late deliveries."
            if ld_info else ""
        )

        loc, quote = _extract_quote(ct.get("verbatim_clauses_json"), ("renew", "expir", "term", "amendment", "list price"))
        evidence = [
            _make_evidence(
                ct.get("source_file") or "",
                loc,
                f"Contract renewal / expiry cliff ({ct.get('contract_no') or ''})",
                f"12m spend €{annual_spend_eur:,.0f}",
                f"Renewal due {ren_d or exp_d}; Expiry {exp_d or ren_d} ({days_left}d remaining)",
                quote or f"Renewal deadline {ren_d}, expiry {exp_d}.",
                1.0,
            )
        ]
        if ld_info:
            po_src = ld_info["late_lines"][0].get("source_file") or ""
            evidence.append(
                _make_evidence(
                    po_src,
                    f"{ld_info['count']} late delivered lines (max +{ld_info['max_delay']}d)",
                    "Commercial negotiation leverage (claimable LD)",
                    f"{ld_info['count']} late deliveries",
                    _fmt_money(ld_info["total_native"], ld_info["currency"], ld_info["total_eur"]),
                    f"Claimable under {ct.get('contract_no')}: {ld_info['rate']*100:.1f}%/wk capped at {ld_info['cap']*100:.0f}%.",
                    1.0,
                )
            )

        options = [
            {
                "id": "execute_renewal_with_ld_leverage",
                "label": f"Verify signed renewal with {sup_name} preserving pricing and capacity"
                + (f"; protect {_fmt_money(ld_info['total_native'], ld_info['currency'], ld_info['total_eur'])} accrued claims" if ld_info else ""),
                "cost_or_impact": f"Protects €{annual_spend_eur:,.0f}/yr spend from list-price reversion",
                "trade_off": "Must be signed before deadline to avoid unilateral list-price & NET30 fallback.",
                "recommended": True,
            },
            {
                "id": "short_term_bridge_extension",
                "label": "Request 60-day interim LTA extension while re-benchmarking dual-source share",
                "cost_or_impact": "Buys negotiation window without spot-price shock",
                "trade_off": "Requires bilateral written bridge sign-off before expiry.",
                "recommended": False,
            },
        ]

        cases.append(
            {
                "case_id": f"contract_cliff:{sid}",
                "case_type": "commercial_leakage",
                "severity": "critical" if days_left <= 7 else "high",
                "title": f"Contract Renewal Cliff: {sup_name} ({ct.get('contract_no')}) due in {days_left}d",
                "summary": (
                    f"{sup_name} agreement ({ct.get('contract_no')}) expires {exp_d or ren_d} with renewal amendment due "
                    f"{ren_d or exp_d} ({days_left} days left), risking €{annual_spend_eur:,.0f}/yr spend.{ld_note}"
                ),
                "supplier_id": sid,
                "material_id": None,
                "po_number": None,
                "impact_eur": annual_spend_eur,
                "impact_label": f"€{annual_spend_eur:,.0f}/yr at risk · {days_left}d left",
                "days_of_cover_erp": None,
                "days_of_cover_true": None,
                "owner_name": owner_name,
                "owner_email": owner_email,
                "recommended_action": options[0]["label"],
                "options_json": json.dumps(options, ensure_ascii=False),
                "evidence_json": json.dumps(evidence, ensure_ascii=False),
                "autonomy_policy_key": "contract_renewal",
                "draft_to": owner_email or sup_email,
                "draft_subject": f"URGENT: {sup_name} LTA Renewal ({ct.get('contract_no')}) — {days_left}d to Deadline",
                "draft_body": (
                    f"Hi {owner_name},\n\n"
                    f"Contract {ct.get('contract_no')} with {sup_name} (€{annual_spend_eur:,.0f}/yr spend) has a renewal deadline on "
                    f"{ren_d or exp_d} ({days_left} days remaining) and expires {exp_d or ren_d}.\n"
                    + (f"We also hold {_fmt_money(ld_info['total_native'], ld_info['currency'], ld_info['total_eur'])} in claimable LD across {ld_info['count']} late lines as commercial leverage.\n\n" if ld_info else "\n")
                    + f"Recommended action: initiate renewal amendment immediately to lock fixed Annex pricing, payment terms ({ct.get('payment_terms')}), and capacity reservation.\n\n"
                    f"Regards,\nTakt Commercial Engine"
                ),
            }
        )

    # 1b. Adverse Draft / Redline Contract Amendment Traps
    _draft_stem_re = re.compile(r"(?:^|[_\-\s.])(redline|draft|proposed|markup)(?:$|[_\-\s.])", re.IGNORECASE)
    for doc in ctx.extracted_docs:
        d_type = (doc.get("doc_type") or "").strip().lower()
        src_name = str(doc.get("source_file") or "").rsplit("/", 1)[-1].rsplit(".", 1)[0]
        if d_type != "contract_amendment_draft" and not (d_type == "contract" and _draft_stem_re.search(src_name)):
            continue
        sid = str(doc.get("supplier_id") or "")
        if not sid or sid not in ctx.contracts:
            continue
        ct = ctx.contracts[sid]
        ej = _loads_json(doc.get("extracted_json"), {})
        if not isinstance(ej, dict):
            continue

        ld_info = ld_by_sup.get(sid)
        sup_name = ctx.suppliers.get(sid, {}).get("name") or sid
        owner_name, owner_email = owners.resolve_for_supplier(sid, prefer_buyer=False, escalate_on_vacancy=True)
        _, sup_email = owners.supplier_email(sid)

        adverse_findings: list[str] = []
        waiver_quote = str(ej.get("waiver_clause_quote") or "").strip()
        waives_claims = bool(ej.get("waives_prior_claims"))
        clause_texts: list[tuple[str, str]] = []
        if waiver_quote:
            clause_texts.append(("Redline waiver clause", waiver_quote))
        for cl in ej.get("verbatim_clauses") or []:
            if isinstance(cl, dict) and cl.get("quote"):
                clause_texts.append((str(cl.get("section") or cl.get("title") or "redline"), str(cl["quote"])))
        for item in _loads_json(doc.get("verbatim_quotes_json"), []):
            if isinstance(item, dict) and item.get("quote"):
                clause_texts.append((str(item.get("locator") or "redline"), str(item["quote"])))

        waiver_loc = "Proposed amendment"
        for loc_c, txt_c in clause_texts:
            if re.search(r"\b(waiv|settled\s+and\s+waived|forfeit|extinguish|relinquish)\b", txt_c, re.I) and re.search(
                r"\b(claim|§\s*7|liquidated|penalt|deliveries\s+made\s+before|prior)\b", txt_c, re.I
            ):
                waives_claims = True
                waiver_loc = loc_c
                if not waiver_quote:
                    waiver_quote = txt_c
                break

        if waives_claims:
            ld_str = _fmt_money(ld_info["total_native"], ld_info["currency"], ld_info["total_eur"]) if ld_info else "prior § 7 claims"
            adverse_findings.append(f"Retroactively waives {ld_str} in accrued delay claims upon signature")

        act_ld_rate = _as_float(ct.get("ld_rate_per_week"))
        dr_ld_rate = _as_float(ej.get("ld_rate_per_week"))
        act_ld_cap = _as_float(ct.get("ld_cap"))
        dr_ld_cap = _as_float(ej.get("ld_cap"))
        if (act_ld_rate and dr_ld_rate is not None and dr_ld_rate < act_ld_rate - 1e-6) or (
            act_ld_cap and dr_ld_cap is not None and dr_ld_cap < act_ld_cap - 1e-6
        ):
            adverse_findings.append(
                f"Slashes LD terms from {(act_ld_rate or 0)*100:.1f}%/wk (cap {(act_ld_cap or 0)*100:.0f}%) "
                f"to {(dr_ld_rate or 0)*100:.1f}%/wk (cap {(dr_ld_cap or 0)*100:.0f}%)"
            )

        act_net_m = re.search(r"NET\s*(\d+)", str(ct.get("payment_terms") or ""), re.I)
        dr_net_m = re.search(r"NET\s*(\d+)", str(ej.get("payment_terms") or ""), re.I)
        if act_net_m and dr_net_m and int(dr_net_m.group(1)) < int(act_net_m.group(1)):
            adverse_findings.append(
                f"Shortens payment terms from NET{act_net_m.group(1)} to NET{dr_net_m.group(1)}"
            )

        if not adverse_findings:
            continue

        waived_eur = round(ld_info["total_eur"], 2) if ld_info else 0.0
        waived_lbl = _fmt_money(ld_info["total_native"], ld_info["currency"], ld_info["total_eur"]) if ld_info else "Prior LD entitlement"
        act_loc, act_quote = _extract_quote(ct.get("verbatim_clauses_json"), ("liquidated", "penalty", "§ 7", "cap"))

        evidence = [
            _make_evidence(
                doc["source_file"],
                waiver_loc,
                "Proposed Redline / Draft Amendment Trap",
                f"Active {ct.get('contract_no') or ''}: {(act_ld_rate or 0)*100:.1f}%/wk, cap {(act_ld_cap or 0)*100:.0f}%",
                "; ".join(adverse_findings),
                waiver_quote or "; ".join(adverse_findings),
                float(doc.get("confidence") or 0.95),
            ),
            _make_evidence(
                ct.get("source_file") or "",
                act_loc,
                f"Active Signed Contract Baseline ({ct.get('contract_no') or ''})",
                f"LD {(act_ld_rate or 0)*100:.1f}%/wk (cap {(act_ld_cap or 0)*100:.0f}%)",
                f"Accrued entitlement: {waived_lbl}",
                act_quote or f"Active contract preserves {waived_lbl} across prior late deliveries.",
                1.0,
            ),
        ]

        options = [
            {
                "id": "reject_adverse_redline_clauses",
                "label": f"Strike retroactive claim-waiver & LD-reduction clauses from {sup_name} redline; preserve active § 7 terms",
                "cost_or_impact": f"Protects {waived_lbl} accrued claim & 4x stronger future delay remedies",
                "trade_off": "Requires returning redline counter-markup before renewal signature deadline.",
                "recommended": True,
            },
            {
                "id": "conditional_trade_ld_for_price_lock",
                "label": f"Trade partial {waived_lbl} waiver ONLY for binding multi-year price freeze + guaranteed capacity allocation",
                "cost_or_impact": "Converts accrued penalty into guaranteed unit-price & capacity concessions",
                "trade_off": "Requires explicit Head of Procurement sign-off.",
                "recommended": False,
            },
        ]

        cases.append(
            {
                "case_id": f"amendment_trap:{sid}",
                "case_type": "commercial_leakage",
                "severity": "critical",
                "title": f"Redline Amendment Trap: {sup_name} ({ct.get('contract_no') or ''}) waives {waived_lbl}",
                "summary": (
                    f"Proposed amendment {doc['source_file']} for {sup_name} contains adverse regressions vs. active contract "
                    f"{ct.get('contract_no') or ''}: {'; '.join(adverse_findings)}."
                ),
                "supplier_id": sid,
                "material_id": None,
                "po_number": None,
                "impact_eur": waived_eur,
                "impact_label": f"{waived_lbl} waiver trap" if waived_eur > 0 else "Adverse redline regression",
                "days_of_cover_erp": None,
                "days_of_cover_true": None,
                "owner_name": owner_name,
                "owner_email": owner_email,
                "recommended_action": options[0]["label"],
                "options_json": json.dumps(options, ensure_ascii=False),
                "evidence_json": json.dumps(evidence, ensure_ascii=False),
                "autonomy_policy_key": "contract_renewal",
                "draft_to": owner_email or sup_email,
                "draft_subject": f"ACTION REQUIRED: Adverse Waiver & LD Reduction in {sup_name} Redline ({ct.get('contract_no')})",
                "draft_body": (
                    f"Hi {owner_name},\n\n"
                    f"Takt flagged adverse changes in proposed amendment {doc['source_file']} for {sup_name} vs. signed contract {ct.get('contract_no')}:\n"
                    + "".join(f"- {f}\n" for f in adverse_findings)
                    + (f"\nVerbatim redline quote: \"{waiver_quote}\"\n" if waiver_quote else "")
                    + "\nRecommended action: strike the retroactive waiver and LD reduction before countersigning, or require binding price/capacity concessions in exchange.\n\n"
                    "Regards,\nTakt Commercial Engine"
                ),
            }
        )

    # 2. Unauthorized / Unchecked Price Drift & Premature Upcoming Price Notices
    for sid, ct in sorted(ctx.contracts.items()):
        annex_prices = _parse_annex_prices(ct.get("annex_prices_json"))
        sc_fallback = {
            sc["component_id"]: (_as_float(sc.get("unit_price"), 0.0) or 0.0, sc.get("currency"))
            for sc in ctx.supplier_components
            if sc.get("supplier_id") == sid and (_as_float(sc.get("unit_price"), 0.0) or 0.0) > 0
        }
        eff_date = _parse_date(ct.get("effective_date"))

        po_rows = _filter_reversed_po_lines(
            db,
            sid,
            db.conn.execute(
                """
                SELECT * FROM purchase_orders
                WHERE supplier_id = ? AND LOWER(COALESCE(status, '')) != 'cancelled'
                """,
                (sid,),
            ).fetchall(),
        )

        overpay_native = 0.0
        overpay_eur = 0.0
        currency = ctx.suppliers.get(sid, {}).get("currency") or "EUR"
        drifted_lines: list[dict[str, Any]] = []
        reversed_lines, _ = _cancelled_reversal_counts(db, sid)
        excluded_prices: list[dict[str, Any]] = []

        for r in po_rows:
            od = _parse_date(r["order_date"])
            if eff_date and od and od < eff_date:
                continue
            mat = r["material_id"]
            if not mat:
                continue
            base_entry = annex_prices.get(mat) or sc_fallback.get(mat)
            if not base_entry:
                continue
            base_price, base_cur = base_entry
            po_price = float(r["unit_price"] or 0.0)
            qty = float(r["quantity"] or 0.0)
            if po_price <= base_price + 1e-4 or qty <= 0:
                continue
            if (r["po_number"], r["po_line"]) in reversed_lines:
                excluded_prices.append(_make_evidence(
                    r["source_file"], f"PO {r['po_number']} line {r['po_line']}", "Excluded from price estimate",
                    f"{qty:g} units at {po_price:g}", "Matching reversal", "Verify receipt and cancellation together.", 1.0,
                ))
                continue
            diff_native = (po_price - base_price) * qty
            line_cur = r["currency"] or base_cur or currency
            diff_eur = _to_eur(diff_native, line_cur, ctx.fx_to_eur)
            currency = line_cur
            overpay_native += diff_native
            overpay_eur += diff_eur
            drifted_lines.append({**dict(r), "base_price": base_price, "diff_native": diff_native, "diff_eur": diff_eur})

        fixed_year = bool(ct.get("price_fixed_calendar_year"))
        req_written = bool(ct.get("price_requires_written_agreement"))
        notice_days = int(ct.get("price_notice_days") or 0)
        unauthorized = fixed_year or req_written

        # Inspect price_list notices for this supplier
        price_notices_meta: list[dict[str, Any]] = []
        for d in ctx.extracted_docs:
            if d.get("supplier_id") != sid:
                continue
            ej = _loads_json(d.get("extracted_json"), {})
            if not isinstance(ej, dict):
                ej = {}
            doc_t = (d.get("doc_type") or "").lower()
            n_kind = str(ej.get("notice_kind") or "").lower()
            if doc_t == "price_list" or n_kind == "price_list" or (doc_t == "notice" and "price" in (d.get("source_file") or "").lower()):
                n_date = _extract_notice_date(d, ej)
                eff_d = _parse_date(_pick(ej, "effective_date") or d.get("effective_date")) or n_date
                price_changes = ej.get("price_changes") if isinstance(ej.get("price_changes"), list) else []
                price_notices_meta.append(
                    {
                        "doc": d,
                        "ej": ej,
                        "notice_date": n_date,
                        "effective_date": eff_d,
                        "price_changes": price_changes,
                    }
                )
        price_notices_meta.sort(key=lambda x: (x["notice_date"] or date.min, x["effective_date"] or date.min))

        # Identify premature upcoming price notices (effective_date in future vs as_of_date)
        premature_upcoming: list[dict[str, Any]] = []
        for pm in price_notices_meta:
            n_d = pm["notice_date"]
            e_d = pm["effective_date"]
            if not e_d or e_d <= ctx.as_of_date:
                continue
            given_days = (e_d - n_d).days if n_d else 0
            if (notice_days > 0 and given_days < notice_days) or req_written or fixed_year:
                earliest_d = (n_d + timedelta(days=notice_days)) if (n_d and notice_days > 0) else None
                premature_upcoming.append(
                    {
                        **pm,
                        "given_days": given_days,
                        "earliest_valid_date": earliest_d,
                    }
                )

        if (overpay_eur <= 100.0 or not drifted_lines) and not premature_upcoming:
            continue

        sup_name = ctx.suppliers.get(sid, {}).get("name") or sid
        owner_name, owner_email = owners.resolve_for_supplier(sid, prefer_buyer=False, escalate_on_vacancy=True)
        sup_contact, sup_email = owners.supplier_email(sid)

        # Standalone case if only a premature upcoming price notice exists (no historical PO drift yet)
        if (overpay_eur <= 100.0 or not drifted_lines) and premature_upcoming:
            pu = premature_upcoming[0]
            p_loc, p_quote = _extract_quote(pu["doc"].get("verbatim_quotes_json"), ("price", "effective", "%", "increase"))
            earliest_str = pu["earliest_valid_date"].isoformat() if pu["earliest_valid_date"] else "written agreement"
            evidence = [
                _make_evidence(
                    pu["doc"]["source_file"],
                    p_loc,
                    f"Premature Upcoming Price Notice ({pu['notice_date']} -> {pu['effective_date']})",
                    f"Proposed effective {pu['effective_date']} ({pu['given_days']}d notice)",
                    f"Contract requires {notice_days}d notice (earliest {earliest_str})",
                    p_quote,
                    float(pu["doc"].get("confidence") or 0.95),
                )
            ]
            evidence.extend(_match_market_news(ctx, sid, None, limit=1))
            options = [
                {
                    "id": "reject_premature_price_notice",
                    "label": f"Reject premature price adjustment from {sup_name} & enforce contract notice/written-agreement terms",
                    "cost_or_impact": f"Blocks uncompliant price increase before {pu['effective_date']}",
                    "trade_off": "Requires formal written notice to supplier.",
                    "recommended": True,
                }
            ]
            cases.append(
                {
                    "case_id": f"price_notice:{sid}",
                    "case_type": "commercial_leakage",
                    "severity": "high",
                    "title": f"Non-Compliant Upcoming Price Notice: {sup_name} ({pu['given_days']}d vs {notice_days}d required)",
                    "summary": (
                        f"{sup_name} issued {pu['doc']['source_file']} on {pu['notice_date']} proposing price increases effective "
                        f"{pu['effective_date']} ({pu['given_days']}d notice), violating {ct.get('contract_no') or 'contract'} "
                        f"({ct.get('price_change_rule') or 'pricing terms'})."
                    ),
                    "supplier_id": sid,
                    "material_id": None,
                    "po_number": None,
                    "impact_eur": 0.0,
                    "impact_label": f"Upcoming {pu['effective_date']} hike blocked",
                    "days_of_cover_erp": None,
                    "days_of_cover_true": None,
                    "owner_name": owner_name,
                    "owner_email": owner_email,
                    "recommended_action": options[0]["label"],
                    "options_json": json.dumps(options, ensure_ascii=False),
                    "evidence_json": json.dumps(evidence, ensure_ascii=False),
                    "autonomy_policy_key": "price_dispute",
                    "draft_to": sup_email or owner_email,
                    "draft_subject": f"Notice of Rejection: Uncompliant Price Adjustment ({ct.get('contract_no') or sup_name})",
                    "draft_body": (
                        f"Dear {sup_contact},\n\n"
                        f"We reject your price notice ({pu['doc']['source_file']}) proposing new prices effective {pu['effective_date']}, "
                        f"as it fails to satisfy {ct.get('contract_no') or 'our contract'} ({ct.get('price_change_rule') or 'pricing terms'}).\n\n"
                        f"Sincerely,\nProcurement Operations"
                    ),
                }
            )
            continue

        # For unilateral-notice contracts (e.g. 60d written notice without written agreement),
        # separate strictly enforceable in-window overcharges from post-window Annex A variance.
        window_breach_native = 0.0
        window_breach_eur = 0.0
        window_breach_lines: list[dict[str, Any]] = []
        active_windows: list[tuple[date, date, dict[str, float], str]] = []
        if not unauthorized and notice_days > 0 and price_notices_meta:
            for pm in price_notices_meta:
                n_d = pm["notice_date"]
                e_d = pm["effective_date"]
                if not n_d or not e_d or e_d > ctx.as_of_date:
                    continue
                if (e_d - n_d).days >= notice_days:
                    continue
                win_end = n_d + timedelta(days=notice_days)
                old_map: dict[str, float] = {}
                for ch in pm["price_changes"]:
                    if not isinstance(ch, dict):
                        continue
                    part = str(ch.get("part_code") or "").strip()
                    old_p = _as_float(ch.get("old_price"))
                    if part and old_p is not None and old_p > 0:
                        old_map[part] = old_p
                active_windows.append((n_d, win_end, old_map, pm["doc"]["source_file"]))

            if active_windows:
                for dl in drifted_lines:
                    od = _parse_date(dl.get("order_date"))
                    if not od:
                        continue
                    mat = str(dl.get("material_id") or "")
                    po_p = float(dl.get("unit_price") or 0.0)
                    qty = float(dl.get("quantity") or 0.0)
                    for n_d, win_end, old_map, _ in active_windows:
                        if n_d <= od < win_end:
                            prior_p = old_map.get(mat, float(dl["base_price"]))
                            if po_p > prior_p + 1e-4:
                                w_nat = (po_p - prior_p) * qty
                                w_eur = _to_eur(w_nat, dl.get("currency") or currency, ctx.fx_to_eur)
                                window_breach_native += w_nat
                                window_breach_eur += w_eur
                                window_breach_lines.append({
                                    **dl, "window_prior_price": prior_p, "window_eur": w_eur,
                                    "notice_window": f"{n_d.isoformat()}..{win_end.isoformat()}",
                                    "all_lines_variance_native": round(overpay_native, 2),
                                })
                            break

        full_money_lbl = _fmt_money(overpay_native, currency, overpay_eur)
        has_window_split = (not unauthorized) and bool(window_breach_lines)
        enforceable_native = window_breach_native if has_window_split else overpay_native
        enforceable_eur = window_breach_eur if has_window_split else overpay_eur
        if schedules is not None:
            schedules[f"price_drift:{sid}"] = window_breach_lines if has_window_split else drifted_lines
        money_lbl = _fmt_money(enforceable_native, currency, enforceable_eur)

        if unauthorized:
            classification = "Unauthorized mid-year / unapproved price drift"
        elif has_window_split:
            classification = f"{notice_days}d notice-window price review"
        else:
            classification = "Price increase pending notice-period audit"

        loc, quote = _extract_quote(ct.get("verbatim_clauses_json"), ("price", "fixed", "written", "notice", "calendar"))
        drifted_lines.sort(key=lambda x: x["diff_eur"], reverse=True)
        top_po = drifted_lines[0]
        evidence = [
            _make_evidence(
                ct.get("source_file") or "",
                loc,
                f"Contract pricing rule ({ct.get('contract_no') or ''})",
                f"PO unit price {top_po['unit_price']} {currency}",
                f"Contract Annex A baseline: {top_po['base_price']} {currency} ({ct.get('price_change_rule') or 'see clause'})",
                quote or (ct.get("price_change_rule") or ""),
                1.0,
            ),
            _make_evidence(
                top_po["source_file"],
                f"PO {top_po['po_number']} line {top_po['po_line']} (row {top_po['source_row']})",
                f"Sample price difference across {len(drifted_lines)} PO lines",
                f"{top_po['unit_price']} {currency}/pc",
                f"{top_po['base_price']} {currency}/pc",
                f"Total Annex A drift across {len(drifted_lines)} PO lines: {full_money_lbl}.",
                1.0,
            ),
        ]
        if has_window_split:
            win_desc = ", ".join(f"{w[0]}..{w[1]}" for w in active_windows)
            evidence.append(
                _make_evidence(
                    active_windows[0][3],
                    f"{len(window_breach_lines)} PO lines inside {notice_days}d window",
                    f"Potential {notice_days}d Notice-Window Breach",
                    f"Estimated notice windows ({win_desc})",
                    f"{money_lbl} under review (of {full_money_lbl} total over Annex A)",
                    (
                        f"{len(window_breach_lines)} PO lines were ordered inside the mandatory {notice_days}-day notice period "
                        f"for {money_lbl} estimated variance; remaining { _fmt_money(overpay_native - window_breach_native, currency, overpay_eur - window_breach_eur) } "
                        f"depends on supplier proving prior written notice."
                    ),
                    1.0,
                )
            )
        for pu in premature_upcoming:
            p_loc, p_quote = _extract_quote(pu["doc"].get("verbatim_quotes_json"), ("price", "effective", "%", "increase"))
            earliest_str = pu["earliest_valid_date"].isoformat() if pu["earliest_valid_date"] else "written agreement"
            evidence.append(
                _make_evidence(
                    pu["doc"]["source_file"],
                    p_loc,
                    f"Premature Upcoming Price Notice ({pu['notice_date']} -> {pu['effective_date']})",
                    f"Proposed effective {pu['effective_date']} ({pu['given_days']}d notice)",
                    f"Violates {notice_days}d notice / written agreement (earliest {earliest_str})",
                    p_quote,
                    float(pu["doc"].get("confidence") or 0.95),
                )
            )
        for pm in price_notices_meta[:2]:
            if any(pm["doc"]["source_file"] == pu["doc"]["source_file"] for pu in premature_upcoming):
                continue
            pn = pm["doc"]
            p_loc, p_quote = _extract_quote(pn.get("verbatim_quotes_json"), ("price", "effective", "%", "increase"))
            evidence.append(
                _make_evidence(
                    pn["source_file"],
                    p_loc,
                    f"Supplier price notice ({pn.get('effective_date') or 'undated'})",
                    "Check against written notice and invoice dates",
                    f"Requires {notice_days}d notice" if notice_days else (ct.get("price_change_rule") or "See contract"),
                    p_quote,
                    float(pn.get("confidence") or 0.95),
                )
            )
        evidence.extend(_match_market_news(ctx, sid, top_po.get("material_id"), limit=1))
        evidence.extend(excluded_prices)

        options = [
            {
                "id": "issue_clawback_credit_note",
                "label": f"Reconcile {money_lbl} in PO differences against invoices and written price authority",
                "cost_or_impact": (
                    f"Estimated {notice_days}d-window variance: {money_lbl} (total Annex A variance {full_money_lbl})"
                    if has_window_split
                    else f"Check {money_lbl} before seeking credit; separate open orders from invoiced purchases"
                ),
                "trade_off": "The supplier may dispute the notice window or the price baseline.",
                "recommended": True,
            },
            {
                "id": "lock_erp_price_conditions",
                "label": "Freeze SAP PIR/info-record prices to Annex A and audit notice compliance",
                "cost_or_impact": "Stops ongoing leakage on future POs",
                "trade_off": "Does not recover historical overpayments without credit claim.",
                "recommended": False,
            },
        ]

        title_money = f"{money_lbl} in-window / {full_money_lbl} total" if has_window_split else f"{money_lbl} over Annex A"
        impact_label = f"{money_lbl} notice review ({full_money_lbl} total)" if has_window_split else money_lbl
        summary_txt = (
            f"{len(window_breach_lines)} PO lines with {sup_name} fall inside the estimated {notice_days}-day notice window "
            f"for {money_lbl} in differences pending invoice and notice evidence (out of {full_money_lbl} total over Annex A across {len(drifted_lines)} lines)."
            if has_window_split
            else f"{len(drifted_lines)} non-cancelled PO lines with {sup_name} exceed Contract {ct.get('contract_no') or ''} Annex A by {money_lbl}. Contract rule: {ct.get('price_change_rule') or 'see agreement'}."
        )
        if premature_upcoming:
            pu0 = premature_upcoming[0]
            summary_txt += f" Also flagged premature {pu0['notice_date']} notice proposing hikes on {pu0['effective_date']} ({pu0['given_days']}d vs {notice_days}d required)."

        cases.append(
            {
                "case_id": f"price_drift:{sid}",
                "case_type": "commercial_leakage",
                "severity": "critical" if enforceable_eur >= 100000 else ("high" if enforceable_eur >= 10000 else "medium"),
                "title": f"{classification}: {sup_name} ({title_money})",
                "summary": summary_txt,
                "supplier_id": sid,
                "material_id": top_po.get("material_id"),
                "po_number": top_po.get("po_number"),
                "impact_eur": round(enforceable_eur, 2),
                "impact_label": impact_label,
                "days_of_cover_erp": None,
                "days_of_cover_true": None,
                "owner_name": owner_name,
                "owner_email": owner_email,
                "recommended_action": options[0]["label"],
                "options_json": json.dumps(options, ensure_ascii=False),
                "evidence_json": json.dumps(evidence, ensure_ascii=False),
                "autonomy_policy_key": "price_dispute",
                "draft_to": sup_email or owner_email,
                "draft_subject": f"Formal Commercial Notice: Unauthorized Price Variance ({ct.get('contract_no') or sup_name}) — {money_lbl}",
                "draft_body": (
                    f"Dear {sup_contact},\n\n"
                    f"A commercial audit against {ct.get('contract_no') or 'our supply agreement'} identified "
                    + (
                        f"{len(window_breach_lines)} PO line(s) within the estimated {notice_days}-day notice window ({money_lbl} in differences).\n\n"
                        if has_window_split
                        else f"{len(drifted_lines)} PO line(s) priced above Annex A, totaling {money_lbl} in differences.\n\n"
                    )
                    + "Please confirm the applicable written terms, notice dates and invoice references, "
                    "separating open orders from billed amounts.\n\n"
                    "Sincerely,\nProcurement Operations"
                ),
            }
        )

    # 3. Claimable Liquidated Damages
    for sid, ld in sorted(ld_by_sup.items()):
        if schedules is not None:
            schedules[f"ld_claim:{sid}"] = ld["late_lines"]
        ct = ctx.contracts[sid]
        sup_name = ctx.suppliers.get(sid, {}).get("name") or sid
        owner_name, owner_email = owners.resolve_for_supplier(sid, prefer_buyer=False, escalate_on_vacancy=True)
        sup_contact, sup_email = owners.supplier_email(sid)
        money_lbl = _fmt_money(ld["total_native"], ld["currency"], ld["total_eur"])
        loc, quote = _extract_quote(ct.get("verbatim_clauses_json"), ("liquidated", "damage", "delay", "penalty", "cap"))

        evidence = [
            _make_evidence(
                ct.get("source_file") or "",
                loc,
                f"Liquidated Damages Clause ({ct.get('contract_no') or ''})",
                f"{ld['count']} late delivered lines (avg +{ld['avg_delay']:.1f}d, max +{ld['max_delay']}d)",
                f"{ld['rate']*100:.1f}%/week, cap {ld['cap']*100:.0f}% ({ld['window_months']}m window)",
                quote or f"LD {ld['rate']*100:.1f}%/wk capped at {ld['cap']*100:.0f}% within {ld['window_months']}m.",
                1.0,
            )
        ]
        evidence.extend(ld["exclusions"])
        for ln in ld["late_lines"][:3]:
            evidence.append(
                _make_evidence(
                    ln["source_file"],
                    f"PO {ln['po_number']} line {ln['po_line']} (row {ln['source_row']})",
                    f"Late delivery +{ln['delay_days']}d ({ln['weeks']} wk LD)",
                    f"Promised {ln['promised_date']}",
                    f"Delivered {ln['actual_delivery_date']}",
                    f"Claimable on line: {_fmt_money(ln['ld_native'], ln['currency'], ln['ld_eur'])}",
                    1.0,
                )
            )

        options = [
            {
                "id": "issue_ld_claim",
                "label": f"Issue formal LD claim / invoice offset notice to {sup_name} for {money_lbl}",
                "cost_or_impact": f"Direct cash recovery of {money_lbl}",
                "trade_off": "The supplier may contest delivery dates or the calculation basis.",
                "recommended": True,
            },
            {
                "id": "trade_ld_for_renewal_terms",
                "label": "Use LD claim as negotiation credit in upcoming LTA renewal / price reduction",
                "cost_or_impact": f"Converts {money_lbl} entitlement into multi-year unit-price savings",
                "trade_off": "Defers immediate cash recovery.",
                "recommended": False,
            },
        ]

        cases.append(
            {
                "case_id": f"ld_claim:{sid}",
                "case_type": "commercial_leakage",
                "severity": "critical" if ld["total_eur"] >= 50000 else ("high" if ld["total_eur"] >= 5000 else "medium"),
                "title": f"Claimable Liquidated Damages: {sup_name} ({money_lbl} across {ld['count']} late lines)",
                "summary": (
                    f"{sup_name} delivered {ld['count']} PO lines late within the {ld['window_months']}-month claim window "
                    f"(avg +{ld['avg_delay']:.1f}d, max +{ld['max_delay']}d), generating {money_lbl} in uncollected liquidated damages."
                ),
                "supplier_id": sid,
                "material_id": ld["late_lines"][0].get("material_id"),
                "po_number": ld["late_lines"][0].get("po_number"),
                "impact_eur": ld["total_eur"],
                "impact_label": money_lbl,
                "days_of_cover_erp": None,
                "days_of_cover_true": None,
                "owner_name": owner_name,
                "owner_email": owner_email,
                "recommended_action": options[0]["label"],
                "options_json": json.dumps(options, ensure_ascii=False),
                "evidence_json": json.dumps(evidence, ensure_ascii=False),
                "autonomy_policy_key": "ld_claim",
                "draft_to": sup_email or owner_email,
                "draft_subject": f"Notice of Liquidated Damages Claim ({ct.get('contract_no') or sup_name}) — {money_lbl}",
                "draft_body": (
                    f"Dear {sup_contact},\n\n"
                    f"Pursuant to our supply agreement ({ct.get('contract_no') or ''}, {ld['rate']*100:.1f}%/week capped at {ld['cap']*100:.0f}%), "
                    f"below is the verified summary of {ld['count']} late deliveries over the past {ld['window_months']} months "
                    f"(average delay +{ld['avg_delay']:.1f} days, max +{ld['max_delay']} days).\n\n"
                    f"Total claimable liquidated damages amount to {money_lbl}. Please confirm credit-note issuance or invoice offset within 10 business days.\n\n"
                    f"Sincerely,\nProcurement Operations"
                ),
            }
        )

    # 5. Dual-Source Sourcing & Volume Award Optimization (from sourcing_memo + tiered vendor quotes)
    ecn_rev_warnings: dict[tuple[str, str], str] = {}
    for edoc in ctx.extracted_docs:
        if (edoc.get("doc_type") or "").strip().lower() != "ecn":
            continue
        eej = _loads_json(edoc.get("extracted_json"), {})
        if not isinstance(eej, dict):
            continue
        for chg in (eej.get("changes") or []):
            if not isinstance(chg, dict):
                continue
            m_id = str(chg.get("material_id") or "").strip()
            new_r = str(chg.get("new_rev") or "").strip()
            ecn_i = str(chg.get("ecn_id") or "").strip()
            if m_id and new_r:
                ecn_rev_warnings[(m_id, ecn_i or "ECN")] = new_r

    for mdoc in ctx.extracted_docs:
        if (mdoc.get("doc_type") or "").strip().lower() != "sourcing_memo":
            continue
        mej = _loads_json(mdoc.get("extracted_json"), {})
        if not isinstance(mej, dict):
            continue
        award_year = str(mej.get("award_year") or (ctx.as_of_date.year + 1))
        min_share = _as_float(mej.get("min_share_pct"), 20.0) or 20.0
        if min_share > 50.0 or min_share <= 0.0:
            min_share = 20.0
        m_loc, m_quote = _extract_quote(mdoc.get("verbatim_quotes_json"), ("share", "award", "price", "release", "capacity"))
        parts_list = mej["parts"] if isinstance(mej.get("parts"), list) else []

        for pitem in parts_list:
            if not isinstance(pitem, dict):
                continue
            mat_id = str(pitem.get("material_id") or "").strip()
            if not mat_id or mat_id not in ctx.components:
                continue
            ann_vol = _as_float(pitem.get("annual_volume"), 0.0) or 0.0
            if ann_vol <= 0:
                continue

            mat_scs = [sc for sc in ctx.supplier_components if sc.get("component_id") == mat_id]
            if len(mat_scs) < 2:
                continue

            split_by_sid: dict[str, float] = {}
            raw_splits = pitem["current_splits"] if isinstance(pitem.get("current_splits"), list) else []
            for sp in raw_splits:
                if not isinstance(sp, dict):
                    continue
                sp_name = str(sp.get("supplier_name") or "").strip().lower()
                sp_pct = _as_float(sp.get("share_pct"))
                if not sp_name or sp_pct is None:
                    continue
                for sc in mat_scs:
                    sid = str(sc["supplier_id"])
                    sname = str(ctx.suppliers.get(sid, {}).get("name") or "").lower()
                    if sid.lower() == sp_name or sp_name in sname or sname in sp_name:
                        split_by_sid[sid] = sp_pct
                        break

            supplier_profiles: list[dict[str, Any]] = []
            for sc in mat_scs:
                sid = str(sc["supplier_id"])
                sup = ctx.suppliers.get(sid, {})
                ct = ctx.contracts.get(sid, {})
                annex = _parse_annex_prices(ct.get("annex_prices_json"))
                base_p, base_cur = annex.get(mat_id, (None, None))
                if base_p is None:
                    base_p = _as_float(sc.get("unit_price"), 0.0) or 0.0
                    base_cur = str(sc.get("currency") or sup.get("currency") or "EUR")
                else:
                    base_cur = str(base_cur or sc.get("currency") or sup.get("currency") or "EUR")

                cur_share = split_by_sid.get(sid)
                if cur_share is None:
                    sc_sh = _as_float(sc.get("share"), 0.0) or 0.0
                    cur_share = sc_sh * 100.0 if 0 < sc_sh <= 1.0 else sc_sh

                xref = _loads_json(ct.get("part_xref_json"), {})
                if not isinstance(xref, dict):
                    xref = {}
                sup_aliases = {mat_id.lower()}
                for sp_code, buyer_code in xref.items():
                    if str(buyer_code).strip().lower() == mat_id.lower():
                        sup_aliases.add(str(sp_code).strip().lower())

                tier_offers: list[tuple[float, bool, float, str, str]] = []  # (share_pct, is_open_ended, unit_eur, native_lbl, src)
                stale_rev_note = ""
                for ndoc in ctx.extracted_docs:
                    if ndoc.get("supplier_id") != sid or (ndoc.get("doc_type") or "").strip().lower() != "notice":
                        continue
                    nej = _loads_json(ndoc.get("extracted_json"), {})
                    if not isinstance(nej, dict):
                        continue
                    expiry = _parse_date(nej.get("cutoff_datetime") or ndoc.get("expiry_date"))
                    if expiry and expiry < ctx.as_of_date:
                        continue
                    targets = [(ecn, rev) for (part, ecn), rev in ecn_rev_warnings.items() if part == mat_id]
                    for pch in (nej.get("price_changes") or []):
                        if not isinstance(pch, dict):
                            continue
                        pcode = str(pch.get("part_code") or "").strip().lower()
                        if pcode not in sup_aliases:
                            continue
                        np = _as_float(pch.get("new_price"))
                        if not np or np <= 0:
                            continue
                        ncur = str(pch.get("currency") or base_cur)
                        np_eur = _to_eur(np, ncur, ctx.fx_to_eur)
                        reason_txt = f"{pch.get('description') or ''} {pch.get('reason') or ''}"
                        sh_m = re.search(r"(\d+(?:\.\d+)?)\s*%", reason_txt)
                        # A general price increase (e.g. +4%) is not a volume tier.
                        if not sh_m or not re.search(r"\b(?:share|volume|allocation|demand|or more)\b", reason_txt, re.I):
                            continue
                        t_share = float(sh_m.group(1))
                        open_ended = bool(re.search(r"(?:or\s+more|>=|\+|above|minimum)", reason_txt, re.I))
                        if targets:
                            raw = verified_text(db, sid, ndoc["source_file"], "notice")
                            # A revision on another product in the same quote cannot qualify this part.
                            refs = set(re.findall(
                                rf"\b{re.escape(pcode)}\b[^.\n]{{0,75}}\brev(?:ision)?\.?\s*([\w-]+)",
                                raw, re.I,
                            ))
                            if any({v.upper() for v in refs} != {target.upper()} for _, target in targets):
                                required = ", ".join(f"{ecn} Rev. {rev}" for ecn, rev in targets)
                                stale_rev_note = (f"{np:,.2f} {ncur} at {t_share:g}%"
                                                  f"{'+' if open_ended else ''} is not verified for {required}. "
                                                  "Obtain revision-specific pricing, tooling and capacity")
                                continue
                        tier_offers.append((t_share, open_ended, np_eur, f"{np:,.2f} {ncur}", ndoc["source_file"]))

                base_eur = _to_eur(base_p, base_cur, ctx.fx_to_eur)
                cur_tier_eur = base_eur
                cur_tier_lbl = f"{base_p:,.2f} {base_cur}"
                best_tier_eur = base_eur
                best_tier_lbl = cur_tier_lbl
                best_tier_share = 100.0 - min_share
                best_tier_src = ct.get("source_file") or mdoc["source_file"]
                if tier_offers:
                    matching_cur = [t for t in tier_offers if t[0] == cur_share or (t[1] and cur_share >= t[0])]
                    if matching_cur:
                        cur_tier_eur = matching_cur[0][2]
                        cur_tier_lbl = matching_cur[0][3]
                    valid_tiers = [t for t in tier_offers if min_share <= t[0] <= (100.0 - min_share)]
                    if valid_tiers:
                        best_t = min(valid_tiers, key=lambda t: (t[2], t[0]))
                        best_tier_eur = best_t[2]
                        best_tier_lbl = best_t[3]
                        best_tier_share = (100.0 - min_share) if best_t[1] else max(best_t[0], min_share)
                        best_tier_src = best_t[4]
                        stale_rev_note = ""

                qual_status = (sup.get("qualification_status") or "qualified").strip().lower()
                supplier_profiles.append(
                    {
                        "sid": sid,
                        "name": sup.get("name") or sid,
                        "cur_share": cur_share,
                        "cur_eur": cur_tier_eur,
                        "cur_lbl": cur_tier_lbl,
                        "best_eur": best_tier_eur,
                        "best_lbl": best_tier_lbl,
                        "best_share": best_tier_share,
                        "best_src": best_tier_src,
                        "has_tier": any(min_share <= t[0] <= 100.0 - min_share for t in tier_offers),
                        "qual_status": qual_status,
                        "incoterm": ct.get("incoterm") or sup.get("incoterm") or "",
                        "stale_rev_note": stale_rev_note,
                    }
                )

            cur_spend_eur = sum(ann_vol * (sp["cur_share"] / 100.0) * sp["cur_eur"] for sp in supplier_profiles)
            sorted_by_best = sorted(supplier_profiles, key=lambda x: x["best_eur"])
            primary_opt = sorted_by_best[0]
            backup_opt = sorted_by_best[1]
            opt_primary_share = min(100.0 - min_share, max(primary_opt["best_share"], min_share))
            opt_backup_share = max(min_share, 100.0 - opt_primary_share)
            opt_spend_eur = ann_vol * ((opt_primary_share / 100.0) * primary_opt["best_eur"] + (opt_backup_share / 100.0) * backup_opt["cur_eur"])
            savings_eur = round(max(0.0, cur_spend_eur - opt_spend_eur), 2)
            priced = (primary_opt["has_tier"] and all(sp["qual_status"] == "qualified"
                      and not sp["stale_rev_note"] for sp in supplier_profiles))
            if not priced:
                savings_eur = 0.0

            owner_name, owner_email = owners.resolve_for_supplier(primary_opt["sid"], prefer_buyer=False, escalate_on_vacancy=True)
            comp_desc = str(ctx.components.get(mat_id, {}).get("description") or pitem.get("description") or mat_id)
            gates: list[str] = []
            for sp in supplier_profiles:
                if sp["qual_status"] != "qualified":
                    gates.append(f"{sp['name']} requires valid conditional-qualification release before award increase")
                if sp["stale_rev_note"]:
                    gates.append(sp["stale_rev_note"])

            evidence = [
                _make_evidence(
                    mdoc["source_file"],
                    m_loc,
                    f"{award_year} Volume Award Rules ({mat_id}: {ann_vol:,.0f} pcs/yr)",
                    ", ".join(f"{sp['name']} {sp['cur_share']:.0f}% (€{sp['cur_eur']:.2f})" for sp in supplier_profiles),
                    f"Min source share {min_share:.0f}%; " + (
                        f"scenario {primary_opt['name']} {opt_primary_share:.0f}% / {backup_opt['name']} {opt_backup_share:.0f}%"
                        if priced else "no priced split recommended"),
                    m_quote or f"Dual-source {award_year} award for {mat_id} ({ann_vol:,.0f} pcs/yr).",
                    float(mdoc.get("confidence") or 0.95),
                )
            ]
            for sp in supplier_profiles:
                evidence.append(
                    _make_evidence(
                        sp["best_src"],
                        f"supplier_id={sp['sid']} · {mat_id}",
                        f"{sp['name']} Offer & Qualification ({sp['qual_status']})",
                        f"Current {sp['cur_share']:.0f}% @ {sp['cur_lbl']} (€{sp['cur_eur']:.2f}, {sp['incoterm']})",
                        (f"Best tier {sp['best_share']:.0f}% @ {sp['best_lbl']} (€{sp['best_eur']:.2f})"
                         if sp["has_tier"] else "No verified volume tier"),
                        sp["stale_rev_note"] or f"Qualification status: {sp['qual_status']}. Landed baseline vs best volume tier.",
                        1.0,
                    )
                )
            evidence.extend(_match_market_news(ctx, primary_opt["sid"], mat_id, limit=1))

            if savings_eur > 500.0:
                impact_eur = savings_eur
                impact_lbl = f"€{savings_eur:,.0f}/yr indicative difference before landed costs"
                title_str = f"{award_year} Sourcing scenario: {mat_id} ({primary_opt['name']} {opt_primary_share:.0f}% · €{savings_eur:,.0f}/yr estimate)"
            else:
                impact_eur = savings_eur
                impact_lbl = f"€{cur_spend_eur:,.0f}/yr competitive award ({ann_vol:,.0f} pcs)"
                title_str = f"{award_year} Dual-Source Award Round: {mat_id} (€{cur_spend_eur:,.0f}/yr)"

            options = [
                {
                    "id": "optimize_dual_source_split",
                    "label": (
                        f"Shift {mat_id} award toward {primary_opt['name']} ({opt_primary_share:.0f}%) / {backup_opt['name']} ({opt_backup_share:.0f}%)"
                        + (f" — contingent on: {'; '.join(gates)}" if gates else "")
                    ),
                    "cost_or_impact": f"Saves €{savings_eur:,.0f}/yr on {ann_vol:,.0f} pcs while maintaining ≥{min_share:.0f}% second-source resilience" if savings_eur > 500 else f"Locks multi-tier pricing across €{cur_spend_eur:,.0f}/yr spend",
                    "trade_off": "; ".join(gates) if gates else "Requires multi-tier landed RFQs & written capacity confirmation.",
                    "recommended": True,
                },
                {
                    "id": "solicit_multi_tier_rfqs",
                    "label": f"Collect competing tiered quotations ({min_share:.0f}%–{100-min_share:.0f}%) & written H1/FY capacity from both sources",
                    "cost_or_impact": f"Benchmarks €{cur_spend_eur:,.0f}/yr total landed cost before award freeze",
                    "trade_off": "Takes 2–4 days for both vendors to confirm capacity ceilings.",
                    "recommended": False,
                },
            ]

            if not priced:
                options = [dict(options[1], recommended=True)]
            cases.append(
                {
                    "case_id": f"sourcing_award:{mat_id}",
                    "case_type": "commercial_leakage",
                    "severity": "high" if (savings_eur >= 25000 or gates) else "medium",
                    "title": title_str,
                    "summary": (
                        f"Sourcing memo {mdoc['source_file']} launches {award_year} dual-source award for {mat_id} ({comp_desc}, {ann_vol:,.0f} pcs/yr, €{cur_spend_eur:,.0f}/yr): "
                        + " vs. ".join(f"{sp['name']} ({sp['cur_share']:.0f}% @ {sp['cur_lbl']})" for sp in supplier_profiles)
                        + (f". {primary_opt['name']} ({opt_primary_share:.0f}% @ {primary_opt['best_lbl']}) models €{savings_eur:,.0f}/yr before landed costs." if savings_eur > 500 else ". No verified saving.")
                        + (f" Prerequisites: {'; '.join(gates)}." if gates else "")
                    ),
                    "supplier_id": primary_opt["sid"],
                    "material_id": mat_id,
                    "po_number": None,
                    "impact_eur": impact_eur,
                    "impact_label": impact_lbl,
                    "days_of_cover_erp": None,
                    "days_of_cover_true": None,
                    "owner_name": owner_name,
                    "owner_email": owner_email,
                    "recommended_action": options[0]["label"],
                    "options_json": json.dumps(options, ensure_ascii=False),
                    "evidence_json": json.dumps(evidence, ensure_ascii=False),
                    "autonomy_policy_key": "contract_renewal",
                    "draft_to": owner_email,
                    "draft_subject": f"DECISION PROPOSAL: {award_year} Volume Award for {mat_id} ({comp_desc})",
                    "draft_body": (
                        f"Hi {owner_name},\n\n"
                        f"Per {mdoc['source_file']}, here is the {award_year} dual-source comparison for {mat_id} ({ann_vol:,.0f} pcs/yr, min share {min_share:.0f}%):\n"
                        + "".join(f"- {sp['name']}: baseline {sp['cur_share']:.0f}% @ {sp['cur_lbl']} | "
                                  + (f"tier {sp['best_share']:.0f}% @ {sp['best_lbl']}" if sp["has_tier"] else "tier quote needed")
                                  + f" ({sp['qual_status']})\n" for sp in supplier_profiles)
                        + ("\nPrerequisites before award confirmation:\n- " + "\n- ".join(gates) + "\n" if gates else "")
                        + f"\nRecommended action: {options[0]['label']}.\n\n"
                        f"Regards,\nTakt Sourcing Engine"
                    ),
                }
            )

    return cases


def commercial_schedules(db: TaktDB) -> dict[str, list[dict[str, Any]]]:
    """Reconcile all claims against the same order and contract snapshot."""
    ctx = _load_context(db, DEFAULT_FX_TO_EUR)
    schedules: dict[str, list[dict[str, Any]]] = {}
    _detect_commercial_leakage(db, ctx, _OwnerResolver(ctx), schedules=schedules)
    return schedules


def commercial_schedule(db: TaktDB, case_id: str) -> list[dict[str, Any]]:
    """Use the detector's live eligibility, notice window and contract math for mail."""
    return commercial_schedules(db).get(case_id, [])


# ---------------------------------------------------------------------------
# Detector 4: erp_governance
# ---------------------------------------------------------------------------


def _detect_erp_governance(
    db: TaktDB,
    ctx: _ContextData,
    owners: _OwnerResolver,
    gr_indexes: tuple[dict[str, dict[str, Any]], dict[str, list[dict[str, Any]]], dict[str, list[dict[str, Any]]]],
) -> list[dict[str, Any]]:
    cases: list[dict[str, Any]] = []
    by_gr, by_dn, by_po = gr_indexes

    batch_by_gr: dict[str, dict[str, Any]] = {}
    for r in db.conn.execute("SELECT * FROM stock_batches WHERE batch IS NOT NULL").fetchall():
        bid = str(r["batch"]).strip()
        if not bid:
            continue
        qty = float(r["quantity"] or 0.0)
        if bid in batch_by_gr:
            batch_by_gr[bid]["quantity"] = float(batch_by_gr[bid].get("quantity") or 0.0) + qty
        else:
            batch_by_gr[bid] = {**dict(r), "quantity": qty}
    it_name, it_email = owners.find_by_role("it & systems", "systems", "plant manager")
    qual_name, qual_email = owners.find_by_role("quality & compliance", "supplier quality")
    plant_name, plant_email = owners.find_by_role("plant manager", "it & systems")

    # 1. Receiving Scan Mismatch
    for doc in ctx.extracted_docs:
        if (doc.get("doc_type") or "").strip().lower() != "receiving_scan":
            continue
        ej = _loads_json(doc.get("extracted_json"), {})
        if not isinstance(ej, dict):
            continue
        for gr in _match_grs_for_doc(doc, ej, by_gr, by_dn, by_po):
            has_hw, eff_qty = _resolve_scan_qty_for_gr(ej, gr.get("material_id"))
            qty_rec = float(gr.get("qty_received") or 0.0)
            if not (has_hw or (eff_qty is not None and abs(qty_rec - eff_qty) > 1.0)):
                continue
            if eff_qty is not None and abs(qty_rec - eff_qty) <= 1.0:
                continue

            gr_no = str(gr.get("gr_number") or "").strip()
            mat = gr.get("material_id")
            sid = gr.get("supplier_id")
            delta = abs(qty_rec - eff_qty) if eff_qty is not None else 0.0
            eff_label = f"{eff_qty:,.0f}" if eff_qty is not None else "handwritten-correction"
            unit_eur = _component_unit_price_eur(ctx, mat, sid)
            impact_eur = round(delta * unit_eur, 2)
            loc, quote = _extract_quote(doc.get("verbatim_quotes_json"), ("qty", "hand", "cross", "sign", "8"))

            evidence = [
                _make_evidence(
                    doc["source_file"],
                    loc,
                    f"Handwritten delivery note ({gr.get('delivery_note') or gr_no})",
                    f"SAP MIGO GR {gr_no}: {qty_rec:,.0f} pcs",
                    f"Signed effective qty: {eff_qty:,.0f} pcs" if eff_qty is not None else "Handwritten correction detected",
                    quote or str(_pick(ej, "notes", "correction_note", default="Handwritten quantity correction on delivery scan")),
                    float(doc.get("confidence") or 0.95),
                ),
                _make_evidence(
                    gr["source_file"],
                    f"GR {gr_no} (row {gr['source_row']})",
                    "ERP Goods Receipt record",
                    f"{qty_rec:,.0f} pcs (ordered {float(gr.get('qty_ordered') or 0):,.0f})",
                    f"Remark: {gr.get('remark') or 'none'} / Inspector: {gr.get('inspector') or 'N/A'}",
                    f"PO {gr.get('po_number')} · {mat}",
                    1.0,
                ),
            ]
            options = [
                {
                    "id": "written_migo_reversal",
                    "label": f"Submit written SAP MIGO reversal/adjustment for GR {gr_no} ({qty_rec:,.0f} -> {eff_label} pcs)",
                    "cost_or_impact": f"Removes {delta:,.0f} pcs phantom stock (€{impact_eur:,.0f} valuation)",
                    "trade_off": "Requires written authorization from plant/procurement owner to IT/SAP.",
                    "recommended": True,
                },
                {
                    "id": "physical_cycle_count",
                    "label": f"Trigger physical bin cycle count on {mat} & disable EKPO-UEBTK unlimited overdelivery",
                    "cost_or_impact": "Prevents repeat 10x MIGO posting errors",
                    "trade_off": "Warehouse count takes 2-4 hours.",
                    "recommended": False,
                },
            ]

            cases.append(
                {
                    "case_id": f"scan_mismatch:{gr_no}",
                    "case_type": "erp_governance",
                    "severity": "critical" if delta >= 1000 or impact_eur >= 10000 else "high",
                    "title": f"Receiving Scan Mismatch: GR {gr_no} ({mat}) SAP {qty_rec:,.0f} vs. Scan {eff_label}",
                    "summary": (
                        f"Signed delivery scan {doc['source_file']} shows {eff_label} pcs received on GR {gr_no} ({mat}), "
                        f"whereas SAP posted {qty_rec:,.0f} pcs ({delta:,.0f} pcs variance, €{impact_eur:,.0f})."
                    ),
                    "supplier_id": sid,
                    "material_id": mat,
                    "po_number": gr.get("po_number"),
                    "impact_eur": impact_eur,
                    "impact_label": f"{delta:,.0f} pcs phantom stock (€{impact_eur:,.0f})",
                    "days_of_cover_erp": None,
                    "days_of_cover_true": None,
                    "owner_name": plant_name,
                    "owner_email": plant_email,
                    "recommended_action": options[0]["label"],
                    "options_json": json.dumps(options, ensure_ascii=False),
                    "evidence_json": json.dumps(evidence, ensure_ascii=False),
                    "autonomy_policy_key": "sap_correction",
                    "draft_to": plant_email or it_email,
                    "draft_subject": f"Written SAP Stock Correction Request: GR {gr_no} ({mat}) — {qty_rec:,.0f} vs {eff_label} pcs",
                    "draft_body": (
                        f"Hi {plant_name if plant_email else it_name},\n\n"
                        + (
                            f"Per audit governance, please provide written authorization for {it_name} to adjust SAP Goods Receipt {gr_no} (PO {gr.get('po_number')}, {mat}):\n"
                            if plant_email
                            else f"Per audit governance, SAP Goods Receipt {gr_no} (PO {gr.get('po_number')}, {mat}) requires written authorization to adjust:\n"
                        )
                        + f"- SAP posted quantity: {qty_rec:,.0f} pcs\n"
                        f"- Verified signed delivery note ({doc['source_file']}): {eff_label} pcs\n"
                        f"- Correction required: -{delta:,.0f} pcs (€{impact_eur:,.0f})\n\n"
                        f"Approval required from: {plant_name}\n\n"
                        f"Best regards,\nTakt Procurement Operations"
                    ),
                }
            )

    # 2. Failed-AQL Lot in Unrestricted Stock
    for doc in ctx.extracted_docs:
        if (doc.get("doc_type") or "").strip().lower() != "inspection_report":
            continue
        ej = _loads_json(doc.get("extracted_json"), {})
        if not isinstance(ej, dict):
            continue
        if _as_bool(_pick(ej, "aql_passed", "passed", "aql_result", "result")) is not False:
            continue
        gr_no = str(_pick(doc, "gr_number") or _pick(ej, "gr_number", "lot_number") or "").strip()
        batch = batch_by_gr.get(gr_no)
        if not batch or float(batch.get("quantity") or 0.0) <= 0:
            continue

        b_qty = float(batch["quantity"])
        mat = batch.get("material_id") or doc.get("material_id")
        gr = by_gr.get(gr_no, {})
        sid = doc.get("supplier_id") or gr.get("supplier_id")
        impact_eur = round(b_qty * _component_unit_price_eur(ctx, mat, sid), 2)
        loc, quote = _extract_quote(doc.get("verbatim_quotes_json"), ("aql", "fail", "leak", "reject"))

        evidence = [
            _make_evidence(
                doc["source_file"],
                loc,
                f"Failed AQL Inspection Report (GR {gr_no})",
                f"Stock batch {gr_no}: {b_qty:,.0f} pcs unrestricted",
                f"AQL FAILED ({_pick(ej, 'aql_summary', 'defect_summary', default='non-conforming lot')})",
                quote,
                float(doc.get("confidence") or 0.95),
            ),
            _make_evidence(
                batch["source_file"],
                f"row {batch['source_row']} (batch {gr_no})",
                "SAP Stock Snapshot",
                f"{b_qty:,.0f} pcs unrestricted",
                "Must be blocked / QM inspection stock (344/322)",
                f"Site {batch.get('site')}, material {mat}",
                1.0,
            ),
        ]
        options = [
            {
                "id": "block_qm_stock_and_retest",
                "label": f"Move batch {gr_no} ({b_qty:,.0f} pcs) from unrestricted to blocked/QM stock & order 100% retest",
                "cost_or_impact": "Eliminates quality escape & audit non-conformance",
                "trade_off": "Reduces usable buffer until replacement or signed concession.",
                "recommended": True,
            },
            {
                "id": "return_to_vendor_8d",
                "label": "Issue 8D / RTV chargeback to supplier & pull forward replacement lot",
                "cost_or_impact": f"Recovers €{impact_eur:,.0f} defective lot value",
                "trade_off": "Requires alternate supply if replacement lead time exceeds cover.",
                "recommended": False,
            },
        ]

        cases.append(
            {
                "case_id": f"aql_stock:{gr_no}",
                "case_type": "erp_governance",
                "severity": "critical",
                "title": f"Failed-AQL Lot in Unrestricted Stock: GR {gr_no} ({mat}, {b_qty:,.0f} pcs)",
                "summary": (
                    f"Batch {gr_no} ({b_qty:,.0f} pcs of {mat}) failed AQL inspection in {doc['source_file']} "
                    f"yet remains in SAP unrestricted stock (€{impact_eur:,.0f})."
                ),
                "supplier_id": sid,
                "material_id": mat,
                "po_number": gr.get("po_number") or doc.get("po_number"),
                "impact_eur": impact_eur,
                "impact_label": f"{b_qty:,.0f} pcs failed-AQL unrestricted (€{impact_eur:,.0f})",
                "days_of_cover_erp": None,
                "days_of_cover_true": None,
                "owner_name": qual_name,
                "owner_email": qual_email,
                "recommended_action": options[0]["label"],
                "options_json": json.dumps(options, ensure_ascii=False),
                "evidence_json": json.dumps(evidence, ensure_ascii=False),
                "autonomy_policy_key": "sap_correction",
                "draft_to": qual_email or it_email,
                "draft_subject": f"URGENT QM Block Request: Failed-AQL Batch {gr_no} ({mat}, {b_qty:,.0f} pcs)",
                "draft_body": (
                    f"Hi {qual_name if qual_email else it_name},\n\n"
                    f"Batch {gr_no} ({b_qty:,.0f} pcs of {mat}, €{impact_eur:,.0f}) failed AQL per {doc['source_file']}, "
                    f"but currently sits as unrestricted stock in SAP.\n\n"
                    + (
                        f"Please review and authorize IT/SAP ({it_name}) to execute movement type 344/322 to block this lot immediately.\n\n"
                        if qual_email
                        else f"Please execute movement type 344/322 to block this lot immediately upon authorization from Quality ({qual_name}).\n\n"
                    )
                    + f"Approval required from: {qual_name}\n\n"
                    f"Best regards,\nTakt Procurement Operations"
                ),
            }
        )

    # 3. Unordered Deliveries (no PO)
    unordered_rows = db.conn.execute(
        """
        SELECT * FROM goods_receipts
        WHERE COALESCE(TRIM(po_number), '') IN ('', '-')
        """
    ).fetchall()
    unord_groups: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    for r in unordered_rows:
        unord_groups[(r["supplier_id"] or "UNKNOWN", r["material_id"] or "UNKNOWN")].append(dict(r))

    for (sid, mat), grs in sorted(unord_groups.items()):
        total_qty = sum(float(g.get("qty_received") or 0.0) for g in grs)
        sup_name = ctx.suppliers.get(sid, {}).get("name") or sid
        owner_name, owner_email = owners.resolve_for_supplier(sid, prefer_buyer=True, escalate_on_vacancy=True)
        unit_eur = _component_unit_price_eur(ctx, mat, sid)
        impact_eur = round(total_qty * unit_eur, 2)
        gr_list = ", ".join(g["gr_number"] for g in grs[:5])
        evidence = [
            _make_evidence(
                g["source_file"],
                f"GR {g['gr_number']} (row {g['source_row']})",
                f"Unordered GR without PO ({g.get('delivery_note')})",
                "po_number = '-'",
                f"{float(g.get('qty_received') or 0):,.0f} pcs ({g.get('remark') or 'no remark'})",
                f"Date {g.get('gr_date')}, inspector {g.get('inspector') or 'N/A'}",
                1.0,
            )
            for g in grs[:3]
        ]
        # Attach matching receiving scan if extracted
        for g in grs:
            dn = (g.get("delivery_note") or "").strip()
            for d in ctx.extracted_docs:
                if (d.get("doc_type") or "").lower() == "receiving_scan" and dn and (dn in d.get("source_file", "") or d.get("delivery_note") == dn):
                    loc, quote = _extract_quote(d.get("verbatim_quotes_json"))
                    evidence.append(
                        _make_evidence(
                            d["source_file"],
                            loc,
                            f"Physical delivery scan ({dn})",
                            "No matching PO in SAP",
                            f"Received {float(g.get('qty_received') or 0):,.0f} pcs",
                            quote,
                            float(d.get("confidence") or 0.9),
                        )
                    )
                    break

        options = [
            {
                "id": "audit_and_block_unmatched_gr",
                "label": f"Audit {gr_list} with {sup_name} & receiving; create blanket PO or reject unauthorized shipments",
                "cost_or_impact": f"Closes unbilled/untracked receipt governance gap ({total_qty:,.0f} pcs)",
                "trade_off": "Needs buyer + receiving confirmation of whether material is free-of-charge or billed.",
                "recommended": True,
            },
            {
                "id": "enforce_po_gate_at_dock",
                "label": "Enforce mandatory PO check at receiving dock for non-BOM supplier items",
                "cost_or_impact": "Prevents future unapproved consumables bookings",
                "trade_off": "Requires dock instruction update.",
                "recommended": False,
            },
        ]

        cases.append(
            {
                "case_id": f"unordered_gr:{sid}:{mat}",
                "case_type": "erp_governance",
                "severity": "high" if len(grs) >= 2 or total_qty >= 10000 else "medium",
                "title": f"Unordered Deliveries Without PO: {sup_name} ({mat}, {total_qty:,.0f} pcs)",
                "summary": (
                    f"{len(grs)} goods receipt(s) ({gr_list}) from {sup_name} for {mat} totaling {total_qty:,.0f} pcs "
                    f"were booked with no Purchase Order (remark: '{grs[0].get('remark') or 'none'}')."
                ),
                "supplier_id": sid,
                "material_id": mat,
                "po_number": None,
                "impact_eur": impact_eur,
                "impact_label": f"{total_qty:,.0f} pcs across {len(grs)} GR(s) without PO",
                "days_of_cover_erp": None,
                "days_of_cover_true": None,
                "owner_name": owner_name,
                "owner_email": owner_email,
                "recommended_action": options[0]["label"],
                "options_json": json.dumps(options, ensure_ascii=False),
                "evidence_json": json.dumps(evidence, ensure_ascii=False),
                "autonomy_policy_key": "sap_correction",
                "draft_to": it_email or owner_email,
                "draft_subject": f"Governance Review: {len(grs)} Unordered Goods Receipts ({mat}, {sup_name})",
                "draft_body": (
                    f"Hi {it_name} and {owner_name},\n\n"
                    f"{len(grs)} goods receipt(s) ({gr_list}) from {sup_name} for {mat} ({total_qty:,.0f} pcs) were posted without a PO.\n"
                    f"Please confirm commercial terms with {sup_name} and either link a valid PO or reverse/reclassify the postings in SAP.\n\n"
                    f"Regards,\nTakt Governance Engine"
                ),
            }
        )

    # 4. Expired Conditional Release / Governance Deadlock
    for sid, sup in sorted(ctx.suppliers.items()):
        ct = ctx.contracts.get(sid, {})
        qual_status = (sup.get("qualification_status") or "").strip().lower()
        cond_date = _parse_date(ct.get("conditional_release_date"))
        if qual_status != "conditional" and not cond_date:
            continue
        limit_days = int(ct.get("conditional_days_limit") or ctx.conditional_days_limit or 90)
        elapsed_days = (ctx.as_of_date - cond_date).days if cond_date else (limit_days + 1)
        if qual_status != "conditional" and elapsed_days <= limit_days:
            continue
        if qual_status == "qualified" and cond_date and elapsed_days < 0:
            continue

        held_pos = [
            dict(r) for r in db.conn.execute(
                "SELECT * FROM purchase_orders WHERE supplier_id = ? AND LOWER(status) = 'awaiting_approval'",
                (sid,),
            ).fetchall()
        ]
        if qual_status == "qualified" and not held_pos and elapsed_days <= limit_days:
            continue
        is_expired = elapsed_days > limit_days
        if not is_expired and not held_pos:
            continue

        sup_name = sup.get("name") or sid
        sup_cat = sup.get("category") or ""
        cat_vacant = owners.is_category_lead_vacant(sup_cat)
        owner_name, owner_email = owners.resolve_for_supplier(sid, prefer_buyer=False, escalate_on_vacancy=True)

        held_eur = round(
            sum(_to_eur(float(p["quantity"] or 0) * float(p["unit_price"] or 0), p.get("currency"), ctx.fx_to_eur) for p in held_pos),
            2,
        )
        po_str = ", ".join(sorted({p["po_number"] for p in held_pos}))

        days_past_expiry = max(0, elapsed_days - limit_days) if is_expired else 0
        expiry_date_val = (cond_date + timedelta(days=limit_days)) if cond_date else None
        retro_days = ctx.retroactive_extension_days
        in_retro_window = bool(is_expired and retro_days and days_past_expiry <= retro_days)
        retro_remaining = (retro_days - days_past_expiry) if in_retro_window and retro_days is not None else None

        status_phrase = (
            f"Conditional release {cond_date or 'unspecified'} ({elapsed_days}d elapsed; expired {days_past_expiry}d ago)"
            if is_expired
            else f"Conditional qualification active ({len(held_pos)} POs awaiting_approval)"
        )
        evidence = [
            _make_evidence(
                sup.get("source_file") or "supplier_profile",
                f"supplier_id={sid}",
                f"Supplier qualification: {sup.get('qualification_status')}",
                status_phrase,
                (
                    f"Within {retro_days}d retroactive window ({retro_remaining}d left)"
                    if in_retro_window
                    else f"Max {limit_days}d limit {'exceeded' if is_expired else 'active'} ({len(held_pos)} POs awaiting_approval)"
                ),
                f"Blocked POs: {po_str or 'none'} (€{held_eur:,.0f})",
                1.0,
            )
        ]
        if ct.get("source_file"):
            loc, quote = _extract_quote(ct.get("verbatim_clauses_json"), ("conditional", "release", "ppap", "quality", "90"))
            evidence.append(
                _make_evidence(
                    ct["source_file"],
                    loc,
                    f"Conditional release terms ({ct.get('contract_no') or ''})",
                    f"{elapsed_days}d since {cond_date}" if cond_date else "Conditional status",
                    f"Release limit {limit_days}d" + (f" + {retro_days}d retro window" if retro_days else ""),
                    quote,
                    1.0,
                )
            )
        if cat_vacant:
            contacts_src = next((c.get("source_file") for c in ctx.contacts if c.get("source_file")), None) or "contacts"
            evidence.append(
                _make_evidence(
                    contacts_src,
                    f"Category Lead {sup_cat}",
                    "Signature Deadlock (Vacant Role)",
                    "Policy requires Category Lead + Supplier Quality Lead",
                    f"Category Lead {sup_cat} is VACANT",
                    f"Exception / interim approval escalates to {owner_name}.",
                    1.0,
                )
            )

        retro_label = (
            f"Execute retroactive conditional-release extension with {owner_name} + {qual_name} ({retro_remaining}d left in {retro_days}d window)"
            if in_retro_window
            else f"Escalate to {owner_name} for written exception & fast-track PPAP review with {qual_name}"
        )
        options = [
            {
                "id": "head_of_procurement_exception",
                "label": retro_label,
                "cost_or_impact": f"Unblocks €{held_eur:,.0f} ({len(held_pos)} held POs) under audit-compliant sign-off",
                "trade_off": "Requires formal Head of Procurement + Supplier Quality joint signature while Category Lead seat is vacant.",
                "recommended": True,
            },
            {
                "id": "shift_volume_to_qualified_backup",
                "label": f"Reallocate {po_str or 'volume'} to qualified secondary supplier",
                "cost_or_impact": "Eliminates conditional-supplier audit risk",
                "trade_off": "Higher unit cost or tool capacity check needed.",
                "recommended": False,
            },
        ]

        if is_expired:
            title_str = f"Governance Deadlock: {sup_name} conditional release expired ({days_past_expiry}d past {limit_days}d limit)"
            summary_str = (
                f"{sup_name} conditional release ({cond_date}) expired on {expiry_date_val} after {limit_days} days ({days_past_expiry}d past expiry"
                + (f", within {retro_days}d retroactive extension window with {retro_remaining}d remaining" if in_retro_window else "")
                + f"), holding {len(held_pos)} PO(s) ({po_str or 'none'}, €{held_eur:,.0f}) in awaiting_approval."
            )
        else:
            title_str = f"Governance Block: {sup_name} ({len(held_pos)} PO(s) awaiting approval)"
            summary_str = f"{sup_name} has {len(held_pos)} PO(s) ({po_str}, €{held_eur:,.0f}) held in awaiting_approval under conditional qualification."
        if cat_vacant:
            summary_str += f" Category Lead {sup_cat} is vacant, creating a dual-signature deadlock."

        cases.append(
            {
                "case_id": f"governance_block:{sid}",
                "case_type": "erp_governance",
                "severity": "critical" if (held_pos or cat_vacant) else "high",
                "title": title_str,
                "summary": summary_str,
                "supplier_id": sid,
                "material_id": held_pos[0].get("material_id") if held_pos else None,
                "po_number": held_pos[0].get("po_number") if held_pos else None,
                "impact_eur": held_eur,
                "impact_label": (
                    f"{len(held_pos)} POs blocked (€{held_eur:,.0f}) · {days_past_expiry}d/{retro_days}d retro window"
                    if in_retro_window
                    else f"{len(held_pos)} POs blocked (€{held_eur:,.0f}) · {elapsed_days}d/{limit_days}d"
                ),
                "days_of_cover_erp": None,
                "days_of_cover_true": None,
                "owner_name": owner_name,
                "owner_email": owner_email,
                "recommended_action": options[0]["label"],
                "options_json": json.dumps(options, ensure_ascii=False),
                "evidence_json": json.dumps(evidence, ensure_ascii=False),
                "autonomy_policy_key": "contract_renewal",
                "draft_to": owner_email,
                "draft_subject": f"ESCALATION: {sup_name} Conditional Release & {len(held_pos)} Blocked PO(s)",
                "draft_body": (
                    f"Hi {owner_name},\n\n"
                    f"{summary_str}\n"
                    + (f"Because Category Lead {sup_cat} is currently vacant, a dual signature with Supplier Quality Lead ({qual_name}) requires your interim joint sign-off.\n\n" if cat_vacant else "\n")
                    + f"Recommended action: {options[0]['label']}.\n\n"
                    f"Regards,\nTakt Governance Engine"
                ),
            }
        )

    # 5. Engineering Change Notice (ECN) Written Supplier Confirmation & Old-Revision Audit
    inbound_thread_rows = db.conn.execute(
        "SELECT case_id, from_email, body, parsed_update_json FROM email_threads WHERE direction = 'inbound'"
    ).fetchall()

    for doc in ctx.extracted_docs:
        if (doc.get("doc_type") or "").strip().lower() != "ecn":
            continue
        ej = _loads_json(doc.get("extracted_json"), {})
        if not isinstance(ej, dict):
            continue
        eff_date_str = str(_pick(ej, "effective_date") or doc.get("effective_date") or "").strip() or "upcoming effective date"
        eff_d = _parse_date(eff_date_str)
        ecn_loc, ecn_quote = _extract_quote(doc.get("verbatim_quotes_json"), ("rev", "ECN", "confirm", "effective", "written"))
        changes = ej["changes"] if isinstance(ej.get("changes"), list) else []

        for chg in changes:
            if not isinstance(chg, dict):
                continue
            ecn_id = str(chg.get("ecn_id") or "").strip()
            mat_id = str(chg.get("material_id") or "").strip()
            old_rev = str(chg.get("old_rev") or "").strip()
            new_rev = str(chg.get("new_rev") or "").strip()
            disp_txt = str(chg.get("disposition") or "").strip()
            reason_txt = str(chg.get("reason") or "").strip()
            if not ecn_id or not mat_id or not new_rev:
                continue

            mat_scs = [sc for sc in ctx.supplier_components if sc.get("component_id") == mat_id]
            for sc in mat_scs:
                sid = str(sc["supplier_id"])
                sup = ctx.suppliers.get(sid, {})
                sup_name = sup.get("name") or sid
                sup_contact, sup_email = owners.supplier_email(sid)
                owner_name, owner_email = owners.resolve_for_supplier(sid, prefer_buyer=True, escalate_on_vacancy=False)
                ct = ctx.contracts.get(sid, {})
                xref = _loads_json(ct.get("part_xref_json"), {})
                if not isinstance(xref, dict):
                    xref = {}
                sup_codes = [mat_id] + [str(k) for k, v in xref.items() if str(v).strip() == mat_id]

                confirmed_new = False
                stale_old_source: str | None = None
                new_rev_re = re.compile(rf"\b(?:rev(?:ision)?\.?\s*){re.escape(new_rev)}\b", re.I)
                old_rev_re = re.compile(rf"\b(?:rev(?:ision)?\.?\s*){re.escape(old_rev)}\b", re.I) if old_rev else None

                for sdoc in ctx.extracted_docs:
                    if sdoc.get("supplier_id") != sid:
                        continue
                    s_blob = f"{sdoc.get('extracted_json') or ''} {sdoc.get('verbatim_quotes_json') or ''}"
                    if not any(code.lower() in s_blob.lower() for code in sup_codes):
                        continue
                    if new_rev_re.search(s_blob):
                        confirmed_new = True
                        break
                    if old_rev_re and old_rev_re.search(s_blob) and stale_old_source is None:
                        stale_old_source = str(sdoc.get("source_file") or "")

                if not confirmed_new and sup_email:
                    for tr in inbound_thread_rows:
                        if str(tr["from_email"] or "").strip().lower() != sup_email.lower():
                            continue
                        t_body = str(tr["body"] or "")
                        t_parsed = _loads_json(tr["parsed_update_json"], {})
                        is_resolved_reply = isinstance(t_parsed, dict) and bool(t_parsed.get("resolves_case"))
                        if is_resolved_reply and (ecn_id.lower() in t_body.lower() or any(c.lower() in t_body.lower() for c in sup_codes)) and new_rev_re.search(t_body):
                            confirmed_new = True
                            break

                if confirmed_new:
                    continue

                open_po_rows = db.conn.execute(
                    """
                    SELECT po_number, quantity, unit_price, currency
                    FROM purchase_orders
                    WHERE supplier_id = ? AND material_id = ?
                      AND LOWER(COALESCE(status, '')) IN ('open', 'awaiting_approval')
                    """,
                    (sid, mat_id),
                ).fetchall()
                open_eur = round(
                    sum(_to_eur(float(p["quantity"] or 0) * float(p["unit_price"] or 0), p["currency"], ctx.fx_to_eur) for p in open_po_rows),
                    2,
                )
                po_list_str = ", ".join(sorted({p["po_number"] for p in open_po_rows}))

                evidence = [
                    _make_evidence(
                        doc["source_file"],
                        f"{ecn_id} · {ecn_loc}",
                        f"ECN Drawing Change ({mat_id}: Rev. {old_rev or '?'} -> Rev. {new_rev})",
                        f"Active supplier docs: {stale_old_source.rsplit('/', 1)[-1] + ' still quotes Rev. ' + old_rev if stale_old_source else 'No written Rev. ' + new_rev + ' confirmation'}",
                        f"New POs effective {eff_date_str} must build to Rev. {new_rev}",
                        ecn_quote or disp_txt or f"{ecn_id}: {mat_id} {old_rev}->{new_rev} ({reason_txt}).",
                        float(doc.get("confidence") or 0.95),
                    )
                ]
                if stale_old_source:
                    evidence.append(
                        _make_evidence(
                            stale_old_source,
                            f"material_id={mat_id}",
                            f"Stale Revision Reference (Rev. {old_rev})",
                            f"Quotes Rev. {old_rev}",
                            f"Must update to Rev. {new_rev} per {ecn_id}",
                            f"{sup_name} latest quotation/notice {stale_old_source} still references Rev. {old_rev}.",
                            1.0,
                        )
                    )

                days_to_eff = (eff_d - ctx.as_of_date).days if eff_d else None
                urgency_lbl = f"{days_to_eff}d to cutoff" if (days_to_eff is not None and days_to_eff >= 0) else f"effective {eff_date_str}"
                options = [
                    {
                        "id": "dispatch_ecn_written_confirmation",
                        "label": f"Send formal {ecn_id} package ({mat_id} Rev. {old_rev}->{new_rev}) to {sup_name} & require written confirmation before {eff_date_str}",
                        "cost_or_impact": f"Prevents obsolete-rev production / tooling surprises across {len(open_po_rows)} open POs (€{open_eur:,.0f})",
                        "trade_off": "Requires transmitting controlled Rev. drawing + assessing any tooling insert lead time.",
                        "recommended": True,
                    },
                    {
                        "id": "audit_open_po_runout",
                        "label": f"Verify pre-{eff_date_str} open POs ({po_list_str or 'none'}) under contract run-out & tooling rules",
                        "cost_or_impact": "Protects existing stock & in-transit lots from rejection",
                        "trade_off": "Does not authorize post-cutoff POs until supplier confirms Rev. " + new_rev + ".",
                        "recommended": False,
                    },
                ]

                cases.append(
                    {
                        "case_id": f"ecn_compliance:{ecn_id}:{sid}",
                        "case_type": "erp_governance",
                        "severity": "critical" if stale_old_source else "high",
                        "title": f"ECN Unconfirmed ({ecn_id}): {sup_name} {mat_id} Rev. {old_rev} -> Rev. {new_rev}",
                        "summary": (
                            f"{doc['source_file']} mandates {mat_id} move from Rev. {old_rev or '?'} to Rev. {new_rev} effective {eff_date_str} ({reason_txt}), "
                            f"but {sup_name} has not confirmed Rev. {new_rev} in writing"
                            + (f" — and {stale_old_source} still quotes Rev. {old_rev}" if stale_old_source else "")
                            + (f" ({len(open_po_rows)} open POs, €{open_eur:,.0f})." if open_po_rows else ".")
                        ),
                        "supplier_id": sid,
                        "material_id": mat_id,
                        "po_number": open_po_rows[0]["po_number"] if open_po_rows else None,
                        "impact_eur": open_eur,
                        "impact_label": f"Rev. {old_rev}->{new_rev} unconfirmed ({urgency_lbl})",
                        "days_of_cover_erp": None,
                        "days_of_cover_true": None,
                        "owner_name": owner_name,
                        "owner_email": owner_email,
                        "recommended_action": options[0]["label"],
                        "options_json": json.dumps(options, ensure_ascii=False),
                        "evidence_json": json.dumps(evidence, ensure_ascii=False),
                        "autonomy_policy_key": "key_account_chase",
                        "draft_to": sup_email or owner_email,
                        "draft_subject": f"ECN Notice {ecn_id}: {mat_id} Drawing Revision {old_rev} -> {new_rev} (Effective {eff_date_str})",
                        "draft_body": (
                            f"Dear {sup_contact},\n\n"
                            f"Engineering issued {ecn_id} moving {mat_id} from Rev. {old_rev or '?'} to Rev. {new_rev} effective {eff_date_str} ({reason_txt}). "
                            f"{disp_txt}\n\n"
                            + (f"Note: your recent document ({stale_old_source}) still references Rev. {old_rev}. " if stale_old_source else "")
                            + f"Please confirm Rev. {new_rev} receipt in writing, advise any tooling/lead-time or unit-price impact, and confirm cutover readiness before new POs issue.\n\n"
                            f"Best regards,\nProcurement Operations"
                        ),
                    }
                )

    return cases


# ---------------------------------------------------------------------------
# Persistence & Entry Point
# ---------------------------------------------------------------------------


def _persist_cases(db: TaktDB, detected: list[dict[str, Any]]) -> list[dict[str, Any]]:
    from backend.app.agents.progress import next_action

    now = utc_now_iso()
    existing_rows = {
        r["case_id"]: dict(r)
        for r in db.conn.execute(
            "SELECT case_id, status, supplier_id, po_number, owner_name, owner_email, draft_to, draft_subject, draft_body, evidence_json, recommended_action, created_at FROM cases"
        ).fetchall()
    }
    drafted_case_ids = {
        r["case_id"]
        for r in db.conn.execute("SELECT DISTINCT case_id FROM audit_log WHERE action = 'draft_generated' AND case_id IS NOT NULL").fetchall()
    }
    no_resend = {
        r["case_id"] for r in db.conn.execute(
            """SELECT t.case_id FROM email_threads t JOIN cases c ON c.case_id=t.case_id
               WHERE t.direction='inbound' AND lower(t.from_email)=lower(c.draft_to)
               AND json_valid(t.parsed_update_json)
               AND (json_extract(t.parsed_update_json,'$.do_not_follow_up')=1
                    OR json_extract(t.parsed_update_json,'$.do_not_resend')=1)"""
        )
    }
    escalated_case_ids = {
        r["case_id"]
        for r in db.conn.execute(
            "SELECT DISTINCT case_id FROM audit_log WHERE action IN ('auto_escalated_ooo', 'auto_redirected_recipient') AND case_id IS NOT NULL"
        ).fetchall()
    }
    placeholders = ",".join("?" for _ in ACTIVE_PRESERVED_STATUSES)
    detected_ids = {c["case_id"] for c in detected}
    auto_resolved_ids: list[str] = []
    # Reopen a sync closure if the signal returns. Explicit buyer decisions
    # and evidence-backed email resolutions take precedence over sync.
    sync_closed = {
        r["case_id"] for r in db.conn.execute(
            """SELECT case_id, action FROM audit_log
               WHERE id IN (SELECT MAX(id) FROM audit_log WHERE action IN
                 ('resolved_by_erp_sync','case_status_changed','reply_ingested','reopened_for_review','erp_disposition_verified')
                 GROUP BY case_id) AND action IN ('resolved_by_erp_sync','erp_disposition_verified')"""
        )
    }

    with db.conn:
        # An unsent commercial alert may also disappear during a partial import.
        # Preserve the review task until a buyer records the disposition.
        for cid, prior in existing_rows.items():
            if cid.startswith(REVIEW_REQUIRED) and prior["status"] == "open" and cid not in detected_ids:
                prior["status"] = "awaiting_approval"
                db.conn.execute(
                    "UPDATE cases SET status='awaiting_approval', updated_at=? WHERE case_id=?", (now, cid)
                )
        db.conn.execute(
            f"DELETE FROM cases WHERE status NOT IN ({placeholders})",
            ACTIVE_PRESERVED_STATUSES,
        )

        for cid, prev in existing_rows.items():
            if cid.startswith("governance_block:") and cid not in detected_ids and prev["po_number"]:
                # A recorded PO disposition is stronger evidence than a lost alert.
                disposition = db.conn.execute(
                    """SELECT po_line, status, note FROM purchase_orders
                       WHERE supplier_id=? AND po_number=? AND status IN ('cancelled','open','delivered')
                       AND (lower(note) LIKE '%approval declined%' OR lower(note) LIKE '%approved%')
                       AND NOT EXISTS (SELECT 1 FROM purchase_orders WHERE supplier_id=? AND status='awaiting_approval')
                       ORDER BY status='cancelled' DESC LIMIT 1""",
                    (prev["supplier_id"], prev["po_number"], prev["supplier_id"]),
                ).fetchone()
                if disposition and (cid in sync_closed or prev["status"] in AUTO_RESOLVABLE_SENT_STATUSES):
                    detail = f"PO {prev['po_number']} line {disposition['po_line']}: {disposition['status']} — {disposition['note']}"
                    if db.conn.execute("SELECT 1 FROM cases WHERE case_id=? AND status='resolved' AND summary=?", (cid, detail)).fetchone():
                        continue
                    db.conn.execute(
                        """UPDATE cases SET status='resolved',title=?,summary=?,recommended_action=?,
                           updated_at=? WHERE case_id=?""",
                        (f"ERP disposition recorded: {prev['po_number']}", detail,
                         "No outstanding approval holds for this supplier.", now, cid),
                    )
                    db.conn.execute(
                        "INSERT INTO audit_log(case_id,actor,action,details_json,timestamp) VALUES(?,?,?,?,?)",
                        (cid, "Takt Sync", "erp_disposition_verified", json.dumps({"reason": detail}), now),
                    )
                    continue
            if (prev["status"] == "resolved" and cid in sync_closed
                    and (cid in detected_ids or cid.startswith(REVIEW_REQUIRED))):
                prev["status"] = "awaiting_approval"
                db.conn.execute("UPDATE cases SET status=?, updated_at=? WHERE case_id=?", (prev["status"], now, cid))
                db.conn.execute(
                    "INSERT INTO audit_log(case_id,actor,action,details_json,timestamp) VALUES(?,?,?,?,?)",
                    (cid, "Takt Sync", "reopened_for_review",
                     json.dumps({"reason": "Returned signal or decision requiring explicit evidence"}), now),
                )
            if (prev["status"] in AUTO_RESOLVABLE_SENT_STATUSES and cid not in detected_ids
                    and not cid.startswith(REVIEW_REQUIRED)):
                db.conn.execute(
                    "UPDATE cases SET status = 'resolved', updated_at = ? WHERE case_id = ?",
                    (now, cid),
                )
                auto_resolved_ids.append(cid)

        for c in detected:
            cid = c["case_id"]
            prev = existing_rows.get(cid, {})
            if prev and prev["status"] in ACTIVE_PRESERVED_STATUSES:
                c["status"] = prev["status"]
                c["created_at"] = prev["created_at"]
                c["updated_at"] = now
                if prev.get("draft_body"):
                    c["draft_to"] = prev.get("draft_to") or c["draft_to"]
                    c["draft_subject"] = prev.get("draft_subject") or c["draft_subject"]
                    c["draft_body"] = prev["draft_body"]
                if cid in escalated_case_ids:
                    c["draft_to"] = prev.get("draft_to") or c["draft_to"]
                    c["owner_name"] = prev.get("owner_name") or c["owner_name"]
                    c["owner_email"] = prev.get("owner_email") or c["owner_email"]
                if cid in no_resend:
                    c["draft_body"] = ""
                    c["recommended_action"] = "Do not resend the schedule. Await the agreed response or review with the buyer."
                if prev["status"] in ("reply_received", "resolved") and cid not in no_resend:
                    c["recommended_action"] = prev.get("recommended_action") or c["recommended_action"]
                if cid not in no_resend:
                    c["recommended_action"] = next_action(db, c) or c["recommended_action"]
                prev_ev = _loads_json(prev.get("evidence_json"), [])
                new_ev = _loads_json(c["evidence_json"], [])
                reply_ev = [e for e in prev_ev if isinstance(e, dict) and str(e.get("source_file", "")).startswith("email:")]
                if reply_ev:
                    c["evidence_json"] = json.dumps(reply_ev + new_ev, ensure_ascii=False)
                c["draft_body"] = align_greeting(c["draft_body"], recipient_identity(db, c["draft_to"])[0])
                db.conn.execute(
                    """
                    UPDATE cases SET
                        case_type = ?, severity = ?, title = ?, summary = ?,
                        supplier_id = ?, material_id = ?, po_number = ?,
                        impact_eur = ?, impact_label = ?,
                        days_of_cover_erp = ?, days_of_cover_true = ?,
                        owner_name = ?, owner_email = ?, recommended_action = ?,
                        options_json = ?, evidence_json = ?, autonomy_policy_key = ?,
                        draft_to = ?, draft_subject = ?, draft_body = ?,
                        updated_at = ?
                    WHERE case_id = ?
                    """,
                    (
                        c["case_type"], c["severity"], c["title"], c["summary"],
                        c["supplier_id"], c["material_id"], c["po_number"],
                        c["impact_eur"], c["impact_label"],
                        c["days_of_cover_erp"], c["days_of_cover_true"],
                        c["owner_name"], c["owner_email"], c["recommended_action"],
                        c["options_json"], c["evidence_json"], c["autonomy_policy_key"],
                        c["draft_to"], c["draft_subject"], c["draft_body"],
                        now, cid,
                    ),
                )
            else:
                c["status"] = "open"
                c["created_at"] = now
                c["updated_at"] = now
                if prev and cid in drafted_case_ids and prev.get("draft_body"):
                    c["draft_to"] = prev.get("draft_to") or c["draft_to"]
                    c["draft_subject"] = prev.get("draft_subject") or c["draft_subject"]
                    c["draft_body"] = prev["draft_body"]
                if prev and cid in escalated_case_ids:
                    c["draft_to"] = prev.get("draft_to") or c["draft_to"]
                    c["owner_name"] = prev.get("owner_name") or c["owner_name"]
                    c["owner_email"] = prev.get("owner_email") or c["owner_email"]
                c["draft_body"] = align_greeting(c["draft_body"], recipient_identity(db, c["draft_to"])[0])
                db.conn.execute(
                    """
                    INSERT INTO cases (
                        case_id, case_type, severity, title, summary,
                        supplier_id, material_id, po_number,
                        impact_eur, impact_label, days_of_cover_erp, days_of_cover_true,
                        owner_name, owner_email, recommended_action,
                        options_json, evidence_json, autonomy_policy_key, status,
                        draft_to, draft_subject, draft_body, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        cid, c["case_type"], c["severity"], c["title"], c["summary"],
                        c["supplier_id"], c["material_id"], c["po_number"],
                        c["impact_eur"], c["impact_label"], c["days_of_cover_erp"], c["days_of_cover_true"],
                        c["owner_name"], c["owner_email"], c["recommended_action"],
                        c["options_json"], c["evidence_json"], c["autonomy_policy_key"], "open",
                        c["draft_to"], c["draft_subject"], c["draft_body"], now, now,
                    ),
                )

    for cid in auto_resolved_ids:
        db.log_audit(
            cid,
            "Takt Sync",
            "resolved_by_erp_sync",
            {"reason": "Condition no longer flagged after latest portal sync"},
        )

    sev_rank = {"critical": 0, "high": 1, "medium": 2}
    type_rank = {"line_stop_risk": 0, "erp_governance": 1, "execution_gap": 2, "commercial_leakage": 3}
    detected.sort(key=lambda x: (type_rank.get(x["case_type"], 9), sev_rank.get(x["severity"], 9), -(x["impact_eur"] or 0.0)))
    return detected


def run_detectors(db: TaktDB, fx_to_eur: dict[str, float] | None = None) -> list[dict[str, Any]]:
    """Run all 4 deterministic detectors over canonical SQL + extracted documents and persist cases."""
    fx = dict(DEFAULT_FX_TO_EUR)
    if fx_to_eur:
        fx.update(fx_to_eur)

    ctx = _load_context(db, fx)
    owners = _OwnerResolver(ctx)
    gr_indexes = _index_goods_receipts(db)

    all_cases: list[dict[str, Any]] = []
    all_cases.extend(_detect_line_stop_risk(db, ctx, owners, gr_indexes))
    all_cases.extend(_detect_execution_gap(db, ctx, owners))
    all_cases.extend(_detect_commercial_leakage(db, ctx, owners))
    all_cases.extend(_detect_erp_governance(db, ctx, owners, gr_indexes))

    return _persist_cases(db, all_cases)
