"""Explicit supplier line responses, shared by writes and read projections.

No Inventory/Shipment values, no SQL engine and no JSON authority live here.
The canonical SupplierResponseLine remains the cumulative confirmation source.
"""
from __future__ import annotations
from dataclasses import dataclass
from datetime import date, datetime
from hashlib import sha256
import json
import re

MAX_BIGINT = 9223372036854775807

class ConfirmationValidationError(ValueError):
    pass

class ConfirmationConflictError(ConfirmationValidationError):
    pass

def exact_qty(value, label="Quantity", *, blank_zero=False, positive=False):
    if blank_zero and (value is None or str(value).strip() == ""):
        return 0
    if isinstance(value, bool) or not isinstance(value, (str, int)):
        raise ConfirmationValidationError(f"{label} must be a whole number.")
    raw = str(value).strip()
    if not re.fullmatch(r"[0-9]+", raw):
        raise ConfirmationValidationError(f"{label} must be a nonnegative whole number.")
    amount = int(raw)
    if amount > MAX_BIGINT or amount < (1 if positive else 0):
        raise ConfirmationValidationError(f"{label} is outside the supported range.")
    return amount

STATUS_LABELS = {"INACTIVE":"No Active Requirement", "WAITING":"Waiting for Confirmation", "PARTIALLY_CONFIRMED":"Partially Confirmed", "CONFIRMED":"Confirmed", "SHORTFALL":"Shortfall"}

def line_confirmation(ordered, confirmed, *, responded):
    """Classify one canonical line. Never infer an answer from a numeric zero."""
    ordered = exact_qty(ordered, "Effective Ordered Quantity")
    confirmed = exact_qty(confirmed, "Supplier Responded Quantity")
    if not isinstance(responded, bool):
        raise ConfirmationValidationError("Supplier response existence must be explicit.")
    code = "INACTIVE" if ordered == 0 else "WAITING" if not responded else "SHORTFALL" if confirmed < ordered else "CONFIRMED"
    additional = max(confirmed-ordered, 0) if responded else 0
    return {"status":code, "status_label":"Confirmed — Above Ordered Quantity" if code == "CONFIRMED" and additional else STATUS_LABELS[code], "ordered":ordered,
            "confirmed":confirmed, "responded":responded,
            "shortfall":max(ordered-confirmed,0) if responded else 0,
            "waiting":ordered if not responded else 0, "additional":additional}

def confirmation_summary(rows):
    counts = {"CONFIRMED":0,"SHORTFALL":0,"WAITING":0,"INACTIVE":0}
    accepted = zero = 0
    for row in rows:
        state = line_confirmation(row["ordered"], row["confirmed"], responded=row["responded"])
        counts[state["status"]] += 1
        if state["ordered"] > 0 and state["responded"]:
            accepted += int(state["confirmed"] > 0)
            zero += int(state["confirmed"] == 0)
    active = counts["CONFIRMED"] + counts["SHORTFALL"] + counts["WAITING"]
    answered = counts["CONFIRMED"] + counts["SHORTFALL"]
    code = "INACTIVE" if not active else "WAITING" if not answered else "PARTIALLY_CONFIRMED" if counts["WAITING"] else "SHORTFALL" if counts["SHORTFALL"] else "CONFIRMED"
    return {"status":code,"status_label":STATUS_LABELS[code],"active_lines":active,"answered_lines":answered,
            "confirmed_lines":counts["CONFIRMED"],"shortfall_lines":counts["SHORTFALL"],
            "waiting_lines":counts["WAITING"],"inactive_lines":counts["INACTIVE"],
            "accepted_lines":accepted,"fully_confirmed_lines":counts["CONFIRMED"],
            "zero_response_lines":zero,"awaiting_requester_lines":0,"unresolved_lines":counts["WAITING"]}

@dataclass(frozen=True)
class SupplierLineAnswer:
    line_id: int
    ordered: int
    before: int
    added: int
    after: int
    shortfall: int
    waiting: int = 0

def normalize_responses(rows):
    if not isinstance(rows,list) or not rows:
        raise ConfirmationValidationError("Enter a supplier response for at least one unanswered PO line.")
    result={};seen=set()
    for row in rows:
        if not isinstance(row,dict): raise ConfirmationValidationError("Invalid supplier response line.")
        line_id=exact_qty(row.get("purchase_order_line_id"),"PO Line ID",positive=True)
        if line_id in seen: raise ConfirmationValidationError("Each PO line may appear only once.")
        seen.add(line_id)
        if "confirm_now" in row and "responded_qty" not in row:
            raise ConfirmationValidationError("This form uses the previous confirmation rules. Reload the page; no response was saved.")
        raw=row.get("responded_qty")
        if raw is None or (isinstance(raw,str) and not raw.strip()): continue
        value=exact_qty(raw,"Supplier Responded Quantity")
        expected=exact_qty(row.get("expected_confirmed_qty"),"Previously Confirmed Quantity")
        ordered=exact_qty(row.get("expected_ordered_qty"),"Previously Ordered Quantity")
        answered=row.get("expected_response_recorded")
        if not isinstance(answered,bool): raise ConfirmationValidationError("Reload the PO to obtain its response state.")
        result[line_id]={"quantity":value,"expected":expected,"expected_ordered":ordered,"expected_responded":answered}
        if "eta" in row:
            result[line_id]["eta"] = response_eta(row.get("eta"))
        if "remarks" in row:
            remarks = str(row.get("remarks") or "").strip()
            if len(remarks) > 2000:
                raise ConfirmationValidationError("Line remarks must be at most 2,000 characters.")
            result[line_id]["remarks"] = remarks or None
    if not result: raise ConfirmationValidationError("Enter at least one response. Blank means unanswered; 0 means unable to supply.")
    return result

def plan_responses(current, proposed):
    if set(proposed)-set(current):raise ConfirmationValidationError("A selected line does not belong to this Purchase Order.")
    result=[]
    for line_id,row in proposed.items():
        ordered,before,answered=current[line_id]
        ordered=exact_qty(ordered,"Effective Ordered Quantity");before=exact_qty(before,"Previously Confirmed Quantity")
        if row["expected"]!=before or row["expected_ordered"]!=ordered or row["expected_responded"]!=answered:
            raise ConfirmationConflictError("This PO line changed after the form opened. Reload and review the current supplier response.")
        if answered:raise ConfirmationConflictError("This PO line already has a supplier response. This action only records unanswered lines; earlier answers were retained.")
        if before:raise ConfirmationConflictError("An unanswered line has an existing balance. A reviewed correction is required.")
        if ordered<=0:raise ConfirmationValidationError("An inactive PO line cannot receive a supplier response.")
        result.append(SupplierLineAnswer(line_id,ordered,before,row["quantity"],row["quantity"],max(ordered-row["quantity"],0)))
    return tuple(result)

def response_fingerprint(po_id,actor_id,proposed,supplier_reference,etd,remarks, *, correction=False, edit_reason=None):
    payload={"mode":"LINE_RESPONSE","po_id":str(po_id),"actor_id":str(actor_id),
             "lines":[[str(k),str(v["quantity"]),str(v["expected"]),str(v["expected_ordered"]),v["expected_responded"]] for k,v in sorted(proposed.items())],
             "supplier_reference":supplier_reference,"etd":str(etd),"remarks":remarks or ""}
    if any("eta" in row for row in proposed.values()):
        payload["line_etas"] = [[str(key),str(row["eta"]) if row["eta"] else None]
                                for key,row in sorted(proposed.items()) if "eta" in row]
    if any("remarks" in row for row in proposed.values()):
        payload["line_remarks"] = [[str(key), row.get("remarks")] for key,row in sorted(proposed.items()) if "remarks" in row]
    if correction:
        payload["mode"] = "LINE_CORRECTION"
        payload["edit_reason"] = edit_reason or ""
    return sha256(json.dumps(payload,sort_keys=True,separators=(",",":"),ensure_ascii=False).encode()).hexdigest()


def plan_corrections(current, proposed):
    """Explicitly selected, reviewed cumulative corrections on canonical lines."""
    if set(proposed) - set(current):
        raise ConfirmationValidationError("A selected line does not belong to this Purchase Order.")
    result = []
    for line_id, row in proposed.items():
        ordered, before, answered = current[line_id]
        ordered = exact_qty(ordered, "Effective Ordered Quantity")
        before = exact_qty(before, "Previously Confirmed Quantity")
        if row["expected"] != before or row["expected_ordered"] != ordered or row["expected_responded"] != answered:
            raise ConfirmationConflictError("This PO line changed after the form opened. Reload and review the current supplier response.")
        if ordered <= 0:
            raise ConfirmationValidationError("An inactive PO line cannot receive a supplier response.")
        after = exact_qty(row["quantity"], "Supplier Responded Quantity")
        result.append(SupplierLineAnswer(line_id, ordered, before, after - before, after, max(ordered-after, 0)))
    return tuple(result)

@dataclass(frozen=True)
class ConfirmationIncrement:
    line_id: int
    ordered: int
    before: int
    added: int
    after: int
    waiting: int

def normalize_increments(rows):
    if not isinstance(rows, list) or not rows:
        raise ConfirmationValidationError("Enter Confirm Now for at least one PO line.")
    result = {}
    for row in rows:
        if not isinstance(row, dict):
            raise ConfirmationValidationError("Invalid PO confirmation line.")
        line_id = exact_qty(row.get("purchase_order_line_id"), "PO Line ID", positive=True)
        if line_id in result:
            raise ConfirmationValidationError("Each PO line may appear only once.")
        delta = exact_qty(row.get("confirm_now"), "Confirm Now", blank_zero=True)
        # A stale form must not add to a different cumulative balance silently.
        expected = exact_qty(row.get("expected_confirmed_qty"), "Previously Confirmed Quantity")
        expected_ordered = exact_qty(row.get("expected_ordered_qty"), "Previously Ordered Quantity")
        result[line_id] = {"added":delta,"expected":expected,"expected_ordered":expected_ordered}
    if not any(row["added"] > 0 for row in result.values()):
        raise ConfirmationValidationError("At least one positive Confirm Now quantity is required.")
    return result

def plan_increments(current, proposed):
    """Validate ALL rows before any writes; absent or zero rows leave totals intact."""
    if set(proposed) - set(current):
        raise ConfirmationValidationError("A selected line does not belong to this Purchase Order.")
    result = []
    for line_id, row in proposed.items():
        delta = row["added"]
        if delta == 0:
            continue
        ordered, before = current[line_id]
        ordered = exact_qty(ordered, "Effective Ordered Quantity")
        before = exact_qty(before, "Cumulative Confirmed Quantity")
        if row["expected"] != before or row["expected_ordered"] != ordered:
            raise ConfirmationConflictError("This PO line changed after the form was opened. Reopen the PO and review the latest quantities; nothing was added.")
        if ordered <= 0:
            raise ConfirmationValidationError("An inactive PO line cannot receive a supplier response.")
        after = exact_qty(before + delta, "Cumulative Confirmed Quantity")
        result.append(ConfirmationIncrement(line_id,ordered,before,delta,after,max(ordered-after,0)))
    return tuple(result)

def request_fingerprint(po_id, actor_id, proposed, supplier_reference, etd, remarks):
    payload={"po_id":str(po_id),"actor_id":str(actor_id),"lines":[[str(k),str(v["added"]),str(v["expected"]),str(v["expected_ordered"])] for k,v in sorted(proposed.items())],
             "supplier_reference":supplier_reference,"etd":str(etd),"remarks":remarks or ""}
    return sha256(json.dumps(payload,sort_keys=True,separators=(",",":"),ensure_ascii=False).encode()).hexdigest()

def idempotency_key(value):
    key=str(value or "").strip()
    if not re.fullmatch(r"[A-Za-z0-9_-]{16,80}", key):
        raise ConfirmationValidationError("The confirmation token is missing or invalid. Reopen the PO before submitting.")
    return key


def response_eta(value, *, required=False):
    """A local supplier ETA is a real line date, independent of shipment ETD."""
    if value is None or str(value).strip() == "":
        if required:
            raise ConfirmationValidationError("Enter an ETA for each positive local Factory confirmation.")
        return None
    if isinstance(value, datetime):
        value = value.date()
    if isinstance(value, date):
        return value
    try:
        return date.fromisoformat(str(value).strip())
    except ValueError:
        raise ConfirmationValidationError("ETA must be a valid date.") from None
