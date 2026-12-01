# Security & Privacy Policy

## Architectural Safeguards
**ClaimBack MCP** handles sensitive health insurance and hospital billing records and enforces strict technical boundaries:

- **Zero Autonomous Actions (HITL Gate):** Email escalation (`gmail.compose`) is hard-blocked (`BLOCKED_BY_HITL_GATE`) until explicit human review and approval.
- **Least-Privilege MCP Scopes:** Integrations are restricted to `drive.readonly`, `gmail.compose` (draft-only), and `calendar.events`.
- **Local PII Redaction:** Policyholder names and policy numbers are masked locally before any LLM structuring step.
- **No Committed Credentials:** OAuth tokens and API keys are loaded strictly via environment variables and excluded via `.gitignore`.

## Reporting a Vulnerability
If you discover a security or privacy issue in this repository, please open a private security advisory or contact **Team Diet Code** via the repository maintainers rather than posting sensitive payloads in public issues.
