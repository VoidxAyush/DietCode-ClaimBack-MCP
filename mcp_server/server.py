from datetime import datetime, timedelta, timezone

from fastmcp import FastMCP

from google_tools import (
    create_claim_sla_event,
    create_gmail_draft,
    find_and_read_drive_file,
)
from mcp_server.auditor import (
    build_gro_draft,
    build_sla_reminders,
    load_case,
    run_irdai_audit,
)

mcp = FastMCP("ClaimBack MCP")


@mcp.tool()
def drive_policy_fetcher(case_id: str = "CB-204", query: str = "Policy") -> dict:
    """Fetch policy metadata and multi-year continuous renewal history via read-only Google Drive MCP scope."""
    case = load_case(case_id)
    history = case["drive_policy_history"]
    result = {
        "case_id": case["case_id"],
        "insurer": case["policyholder"]["insurer"],
        "policy_number": case["policyholder"]["policy_number"],
        "source": history["source"],
        "initial_inception_date": history["initial_inception_date"],
        "initial_sum_insured_inr": history["initial_sum_insured_inr"],
        "total_continuous_years": len(history["continuous_renewals"]),
        "renewals": history["continuous_renewals"],
    }
    try:
        result["live_drive_file"] = find_and_read_drive_file(query)
    except Exception as exc:
        result["live_drive_file"] = {"mode": "offline_fallback", "error": str(exc)}
    return result


@mcp.tool()
def irdai_rule_auditor(case_id: str = "CB-204") -> dict:
    """Audit a health insurance claim and hospital bill against deterministic IRDAI 2024 rules and RapidFuzz duplicate detection."""
    report = run_irdai_audit(case_id)
    return report.model_dump()


@mcp.tool()
def gmail_draft_escalator(
    case_id: str = "CB-204",
    user_approved: bool = False,
    to_email: str = "test.dietcode@gmail.com",
) -> dict:
    """Save an editable GRO grievance draft in Gmail. Enforces strict HITL gate (zero autonomous sending)."""
    draft_data = build_gro_draft(case_id=case_id, user_approved=user_approved)
    result = dict(draft_data) if isinstance(draft_data, dict) else {"draft": draft_data}

    if not user_approved:
        result["live_gmail_draft"] = {
            "created": False,
            "reason": "HITL gate locked: user_approved must be True to create Gmail draft.",
        }
        return result

    subject = result.get("subject") or f"ClaimBack GRO Grievance Escalation - {case_id}"
    body_text = (
        result.get("body")
        or result.get("draft_body")
        or result.get("email_body")
        or str(result)
    )
    try:
        result["live_gmail_draft"] = create_gmail_draft(
            to_email=to_email,
            subject=subject,
            body_text=body_text,
        )
    except Exception as exc:
        result["live_gmail_draft"] = {"mode": "offline_fallback", "error": str(exc)}
    return result


@mcp.tool()
def calendar_sla_tracker(case_id: str = "CB-204", create_live_event: bool = True) -> dict:
    """Schedule 3-hour discharge, 14-day grievance resolution, and 30-day Ombudsman eligibility clocks via Calendar MCP."""
    sla_data = build_sla_reminders(case_id=case_id)
    result = dict(sla_data) if isinstance(sla_data, dict) else {"reminders": sla_data}

    if create_live_event:
        ist = timezone(timedelta(hours=5, minutes=30))
        sla_start = (datetime.now(ist) + timedelta(days=14)).replace(
            hour=10, minute=0, second=0, microsecond=0
        )
        sla_end = sla_start + timedelta(minutes=30)
        try:
            result["live_calendar_event"] = create_claim_sla_event(
                title=f"ClaimBack 14-Day IRDAI Grievance SLA ({case_id})",
                description=f"Follow up on GRO grievance escalation for case {case_id} before Ombudsman eligibility window.",
                start_iso=sla_start.isoformat(),
                end_iso=sla_end.isoformat(),
            )
        except Exception as exc:
            result["live_calendar_event"] = {"mode": "offline_fallback", "error": str(exc)}
    return result


if __name__ == "__main__":
    mcp.run()